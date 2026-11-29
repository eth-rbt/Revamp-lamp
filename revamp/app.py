import asyncio
import base64
import binascii
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from reportlab.graphics import renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from starlette.websockets import WebSocketDisconnect

from .bulbs import Backend, Lamp, Light, OFF
from . import data, llm
from .generator import STARTERS

WEB = Path(__file__).resolve().parents[1] / "web"
LOAN_SECONDS = 15  # how long the server stays off a bulb after a local kit last asked for it
MAX_LAMPS = 16
MAX_ROW = 8  # one participant drives at most this many lamps
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
SHARED = 10  # how many browsers' worth of model calls one network address may make


def private_json(directory, filename, record):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = directory / (filename + ".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        json.dump(record, file, indent=2)
    temporary.replace(directory / filename)


class Registration(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    address: str = Field(default="", max_length=64)


class Assignment(BaseModel):
    participant: str = Field(min_length=1, max_length=60)
    lamps: int = Field(default=1, ge=1, le=MAX_ROW)


class Seating(BaseModel):
    open: bool


class Invite(BaseModel):
    slot: int = Field(ge=1, le=MAX_LAMPS)
    token: str = Field(min_length=1, max_length=128)


class Hold(BaseModel):
    code: str = Field(max_length=32)
    devices: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default=[], max_length=MAX_LAMPS)


class Claim(BaseModel):
    participant: str = Field(default="", max_length=60)


class Prompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=600)
    code: str = Field(default="", max_length=12000)
    error: str = Field(default="", max_length=300)
    history: list[Annotated[str, Field(max_length=600)]] = Field(default=[], max_length=8)


class Scene(BaseModel):
    image: str = Field(min_length=64, max_length=400_000, pattern=r"^[A-Za-z0-9+/]+={0,2}$")
    watch: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(default=[], max_length=6)


class Frame(BaseModel):
    seq: int = Field(ge=0, le=2**53 - 1, strict=True)
    lights: list[Light] = Field(min_length=1, max_length=MAX_ROW)


class Workshop:
    def __init__(self, mode, directory):
        self.backend = Backend(mode, directory)
        self.directory = directory
        self.filename = f"lamps-{mode}.json"
        self.records = {}
        self.lamps = {}
        self.assignments = {}
        self.connections = {}
        self.outboxes = {}
        self.open_seating = False
        # The kit code lets a participant's own laptop fetch the bulbs' local keys. It survives restarts.
        code_file = directory / "kit-code.json"
        if code_file.is_file():
            self.kit_code = json.loads(code_file.read_text())["code"]
        else:
            self.kit_code = "".join(secrets.choice(CODE_LETTERS) for _ in range(8))
            private_json(directory, "kit-code.json", {"code": self.kit_code})
        file = directory / self.filename
        if file.is_file():
            for slot, record in json.loads(file.read_text()).items():
                self.add(int(slot), record["id"], record["address"])
        elif mode == "sim":
            for slot in range(1, MAX_LAMPS + 1):
                self.add(slot, f"sim-{slot}", "Simulator")

    def dispatch(self, command, latency):
        outbox = self.outboxes.get(command.client)
        if outbox is not None and command.sequence is not None:
            outbox["ack"] = {"seq": command.sequence, "dispatchMs": latency}
            outbox["ready"].set()

    def add(self, slot, device_id, address):
        self.lamps[slot] = Lamp(self.backend.make(device_id, address), self.dispatch)
        self.records[slot] = {"id": device_id, "address": address}

    def taken(self, slot):
        """A lamp someone picked for themselves is free again once they have left."""
        group = self.assignments.get(slot)
        if slot in self.lamps and self.lamps[slot].lent:
            return True
        return bool(group) and not (group.get("self") and group["slots"][0] not in self.connections)

    def invalidate(self, slot):
        """End the assignment that includes this slot, across its whole row of lamps."""
        group = self.assignments.get(slot)
        slots = group["slots"] if group else [slot]
        owner = self.connections.pop(slots[0], None)
        if owner:
            asyncio.create_task(self.end_socket(owner[1]))
        for member in slots:
            self.assignments.pop(member, None)
            if member in self.lamps:
                if owner:
                    self.lamps[member].discard(owner[0])
                self.lamps[member].submit(OFF)

    @staticmethod
    async def end_socket(websocket):
        try:
            await websocket.close(4001, "Assignment ended")
        except (RuntimeError, WebSocketDisconnect):
            pass


def create_app(mode=None, directory=None, host_key=None, origin=None, use_llm=True):
    mode = mode or os.getenv("REVAMP_BACKEND", "sim")
    directory = Path(directory or os.getenv("REVAMP_DATA", ".revamp"))
    host_key = host_key or os.getenv("REVAMP_HOST_KEY")
    origin = (origin or os.getenv("REVAMP_ORIGIN", "http://localhost:8000")).rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("REVAMP_ORIGIN must be an HTTP(S) origin without a path")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Network workshop origins require HTTPS")

    @asynccontextmanager
    async def lifespan(app):
        nonlocal host_key
        if not host_key:
            host_key = secrets.token_urlsafe(24)
            print(f"REVAMP temporary host key: {host_key}", flush=True)
        app.state.workshop = Workshop(mode, directory)
        try:
            yield
        finally:
            await asyncio.gather(*(lamp.close() for lamp in app.state.workshop.lamps.values()))

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    websocket_origin = ("wss" if parsed.scheme == "https" else "ws") + "://" + parsed.netloc

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=()"
        if request.url.path in {"/", "/host", "/local"} or request.url.path.startswith("/lamp/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
                f"connect-src 'self' {websocket_origin}; img-src 'self' blob:; media-src 'self' blob:; "
                "frame-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
            )
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"
        elif not request.url.path.startswith("/assets/vendor/"):
            # Revalidate pages' own scripts and styles so edits show on a normal refresh.
            response.headers["Cache-Control"] = "no-cache"
        return response

    def workshop():
        return app.state.workshop

    def host(authorization: Annotated[str, Header()] = ""):
        if not secrets.compare_digest(authorization.encode(), f"Bearer {host_key}".encode()):
            raise HTTPException(401, "Enter the host key shown in the terminal.")

    def registered(slot):
        lamp = workshop().lamps.get(slot)
        if lamp is None:
            raise HTTPException(404, "Register a bulb for this lamp first.")
        return lamp

    def participant(slot, token):
        assignment = workshop().assignments.get(slot)
        return bool(assignment and assignment["slots"][0] == slot and isinstance(token, str) and
                    secrets.compare_digest(token.encode(), assignment["token"].encode()))

    def limiter(burst, seconds, message):
        """Model calls cost money: allow each device a burst, refilling one every `seconds`."""
        recent = {}

        def left(key, size, refill, now):
            tokens, stamp = recent.get(key, (float(size), now))
            return min(float(size), tokens + (now - stamp) / refill)

        def throttle(request: Request):
            peer = request.client.host if request.client else "unknown"
            if peer in {"127.0.0.1", "::1"}:  # behind the local proxy or tunnel
                peer = request.headers.get("x-forwarded-for", peer).split(",")[0].strip()
            session = request.headers.get("x-revamp-session", "")
            if not (8 <= len(session) <= 64 and session.isalnum()):
                session = ""
            # A workshop shares one Wi-Fi address, so each browser gets its own allowance.
            # The address as a whole gets a larger one, so made-up session ids cannot lift the limit.
            now = monotonic()
            buckets = [((peer, session), burst, seconds), ((peer,), burst * SHARED, seconds / SHARED)]
            remaining = [left(*bucket, now) for bucket in buckets]
            if min(remaining) < 1:
                raise HTTPException(429, message)
            for (key, _, _), tokens in zip(buckets, remaining):
                recent[key] = (tokens - 1, now)
            while len(recent) > 4000:
                recent.pop(next(iter(recent)))
        return throttle

    throttle = limiter(6, 5, "Give it a few seconds, then generate again.")
    claiming = limiter(6, 5, "Give it a few seconds, then pick a lamp again.")
    guessing = limiter(5, 10, "Too many tries. Wait a minute, then check the kit code with your host.")
    holding = limiter(12, 1, "Too many hand-over requests. Wait a few seconds.")
    glance = limiter(4, 1, "Looking too often. The next snapshot will be read.")

    @app.get("/")
    @app.get("/lamp/{slot}")
    async def playground():
        return FileResponse(WEB / "index.html")

    @app.get("/host")
    async def dashboard():
        return FileResponse(WEB / "host.html")

    @app.get("/local")
    async def run_locally():
        return FileResponse(WEB / "local.html")

    sandbox_template = Path(__file__).with_name("sandbox.html").read_text()
    worker_file = WEB / "vendor" / "behavior-worker.js"
    worker_source = json.dumps(worker_file.read_text() if worker_file.is_file() else None).replace("<", "\\u003c")
    sandbox_html = sandbox_template.replace("WORKER_SOURCE_PLACEHOLDER", worker_source)

    @app.get("/sandbox")
    async def sandbox():
        return Response(sandbox_html, media_type="text/html", headers={
            "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; "
            "script-src 'unsafe-inline' 'wasm-unsafe-eval' 'unsafe-eval'; worker-src blob:; connect-src 'none'; "
            "form-action 'none'; base-uri 'none'"
        })

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.get("/api/starters")
    async def starters():
        return STARTERS

    @app.post("/api/generate", dependencies=[Depends(throttle)])
    async def generation(body: Prompt):
        async def lines():
            async for event in llm.synthesize(body.prompt, body.code, body.error, use_llm, body.history):
                yield json.dumps(event) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson",
                                 headers={"X-Accel-Buffering": "no"})

    @app.post("/api/scene", dependencies=[Depends(glance)])
    async def scene(body: Scene):
        """Describe one camera snapshot so behaviors can react to what the person is doing."""
        if not use_llm or not llm.vision_ready():
            raise HTTPException(503, "Activity detection needs ANTHROPIC_API_KEY on the host.")
        try:
            if not base64.b64decode(body.image, validate=True).startswith(b"\xff\xd8"):
                raise ValueError
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, "Send a JPEG snapshot.") from exc
        watch = list(dict.fromkeys(label.strip().lower() for label in body.watch if label.strip()))
        try:
            return await llm.look(body.image, watch)
        except Exception as exc:  # noqa: BLE001 - one missed glance is not worth more than a log line
            print(f"REVAMP scene failed: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            raise HTTPException(502, "The AI model could not read this snapshot.") from exc

    @app.get("/api/data/weather")
    async def weather(place: Annotated[str, Query(max_length=80)] = ""):
        try:
            return await data.weather(place)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "The weather service did not answer.") from exc

    @app.get("/api/data/stocks")
    async def stocks(symbols: Annotated[str, Query(max_length=120)] = ""):
        try:
            return await data.stocks(symbols.split(","))
        except LookupError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/host/lamps", dependencies=[Depends(host)])
    async def status():
        ws = workshop()
        return {"mode": mode, "origin": origin, "seating": ws.open_seating,
                "kitCode": f"{ws.kit_code[:4]}-{ws.kit_code[4:]}", "lamps": [
            {"slot": slot, **ws.records.get(slot, {}), "online": bool(lamp and lamp.bulb.online),
             "name": ws.backend.name(ws.records[slot]["id"]) if slot in ws.records else None,
             "participant": group.get("participant"), "row": group.get("slots", [slot]),
             "connected": group.get("slots", [slot])[0] in ws.connections,
             "lent": bool(lamp and lamp.lent),
             "dispatchMs": lamp.latency if lamp else None,
             "error": lamp.error if lamp else None, "state": lamp.state if lamp else OFF}
            for slot in range(1, MAX_LAMPS + 1)
            for lamp, group in [(ws.lamps.get(slot), ws.assignments.get(slot, {}))]
        ]}

    @app.post("/api/host/discover", dependencies=[Depends(host)])
    async def discover():
        return await workshop().backend.discover()

    @app.put("/api/host/lamps/{slot}", dependencies=[Depends(host)])
    async def register(slot: int, body: Registration):
        ws = workshop()
        if not 1 <= slot <= MAX_LAMPS:
            raise HTTPException(404, f"Lamp slots are numbered 1 through {MAX_LAMPS}.")
        if slot in ws.assignments:
            raise HTTPException(409, "Release the current assignment first.")
        if any(record["id"] == body.device_id and other != slot for other, record in ws.records.items()):
            raise HTTPException(409, "This bulb already belongs to another lamp.")
        address = "Simulator"
        if mode == "aidot":
            address = body.address or ws.backend.addresses.get(body.device_id)
            try:
                ip = IPv4Address(address)
                if not ip.is_private or ip.is_loopback or ip.is_unspecified:
                    raise ValueError
                address = str(ip)
            except ValueError as exc:
                raise HTTPException(422, "Enter the bulb’s private LAN IPv4 address.") from exc
        if mode == "aidot" and body.device_id not in ws.backend.inventory:
            raise HTTPException(422, "Provision this bulb with AiDot first.")
        record = {"id": body.device_id, "address": address}
        if ws.records.get(slot) == record:
            return {"ok": True}
        try:
            bulb = ws.backend.make(body.device_id, address)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        private_json(directory, ws.filename, {**ws.records, slot: record})
        previous = ws.lamps.get(slot)
        ws.lamps[slot] = Lamp(bulb, ws.dispatch)
        ws.records[slot] = record
        if previous:
            await previous.close()
        return {"ok": True}

    @app.post("/api/host/register-all", dependencies=[Depends(host)])
    async def register_all():
        """Put every bulb that answers into a slot, in name order, replacing the current layout."""
        ws = workshop()
        if ws.assignments:
            raise HTTPException(409, "Start a new session first, so no lamp is in use.")
        natural = lambda device: [int(part) if part.isdigit() else part.lower()
                                  for part in re.split(r"(\d+)", device["name"])]
        found = sorted(await ws.backend.discover(), key=natural)
        usable = []
        for device in found:
            try:
                ip = IPv4Address(device["address"]) if mode == "aidot" else None
                if ip is None or (ip.is_private and not ip.is_loopback and not ip.is_unspecified):
                    usable.append(device)
            except ValueError:
                pass
        chosen = usable[:MAX_LAMPS]
        records = {slot: {"id": device["id"], "address": device["address"]}
                   for slot, device in enumerate(chosen, 1)}
        private_json(directory, ws.filename, records)
        previous = list(ws.lamps.values())
        ws.lamps, ws.records = {}, {}
        for slot, record in records.items():
            ws.add(slot, record["id"], record["address"])
        await asyncio.gather(*(lamp.close() for lamp in previous))
        return {"registered": len(chosen), "extra": len(usable) - len(chosen),
                "unreachable": [device["name"] for device in found if device not in usable]}

    @app.post("/api/host/seating", dependencies=[Depends(host)])
    async def seating(body: Seating):
        workshop().open_seating = body.open
        return {"open": body.open}

    def kit_file():
        ws = workshop()
        if mode != "aidot":
            raise HTTPException(404, "This workshop is running simulated lamps, so there are no bulbs to hand out.")
        return {"user_id": ws.backend.user_id, "devices": [
            {key: value for key, value in ws.backend.inventory[record["id"]].items() if key != "properties"}
            | {"name": f"Lamp {slot} · {ws.backend.name(record['id'])}", "address": record["address"]}
            for slot, record in sorted(ws.records.items())]}

    @app.get("/api/host/kit", dependencies=[Depends(host)])
    async def kit_download():
        return Response(json.dumps(kit_file(), indent=2), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="lamps.json"'})

    @app.get("/api/kit/lamps", dependencies=[Depends(guessing)])
    async def kit_lamps(code: Annotated[str, Query(max_length=32)] = ""):
        """The bulbs' local keys for a participant's own laptop, in the kit's lamps.json format."""
        given = re.sub(r"[^A-Z0-9]", "", code.upper())
        if not secrets.compare_digest(given.encode(), workshop().kit_code.encode()):
            raise HTTPException(403, "That kit code is not right. Your host has the current one.")
        return kit_file()

    @app.post("/api/kit/invite", dependencies=[Depends(guessing)])
    async def kit_invite(body: Invite):
        """What a participant who already holds a lamp link needs to run that lamp from their own laptop."""
        if not participant(body.slot, body.token):
            raise HTTPException(403, "This lamp link is no longer valid.")
        if mode != "aidot":
            raise HTTPException(404, "This workshop is running simulated lamps.")
        ws = workshop()
        return {"link": origin, "code": f"{ws.kit_code[:4]}-{ws.kit_code[4:]}",
                "lamps": ws.assignments[body.slot]["slots"]}

    @app.post("/api/kit/hold", dependencies=[Depends(holding)])
    async def kit_hold(body: Hold):
        """A participant's own laptop is driving these bulbs. Let go of them for a short while; the
        laptop asks again every few seconds, so a bulb comes back by itself once the laptop stops."""
        ws = workshop()
        given = re.sub(r"[^A-Z0-9]", "", body.code.upper())
        if not secrets.compare_digest(given.encode(), ws.kit_code.encode()):
            raise HTTPException(403, "That kit code is not right. Your host has the current one.")
        held, refused = [], []
        for slot, record in sorted(ws.records.items()):
            if record["id"] not in body.devices:
                continue
            lamp = ws.lamps[slot]
            group = ws.assignments.get(slot)
            if group and group["slots"][0] in ws.connections and not lamp.lent:
                refused.append({"device": record["id"], "slot": slot,
                                "reason": f"Lamp {slot} is in use on the workshop website."})
                continue
            lamp.lend(LOAN_SECONDS)
            held.append(record["id"])
        return {"held": held, "refused": refused, "seconds": LOAN_SECONDS}

    @app.get("/api/lamps")
    async def choices():
        """Lamps a participant may pick for themselves, when the host has allowed it."""
        ws = workshop()
        if not ws.open_seating:
            return {"open": False, "lamps": []}
        return {"open": True, "lamps": [
            {"slot": slot, "name": ws.backend.name(record["id"]), "online": bool(ws.lamps[slot].bulb.online),
             "taken": ws.taken(slot)} for slot, record in sorted(ws.records.items())]}

    @app.post("/api/lamps/{slot}/claim", dependencies=[Depends(claiming)])
    async def claim(slot: int, body: Claim):
        ws = workshop()
        if not ws.open_seating:
            raise HTTPException(403, "Ask your host for a lamp link.")
        registered(slot)
        if ws.taken(slot):
            raise HTTPException(409, f"Lamp {slot} is in use. Pick another one.")
        ws.invalidate(slot)
        token = secrets.token_urlsafe(24)
        ws.assignments[slot] = {"participant": body.participant.strip() or "Picked by a participant",
                                "token": token, "slots": [slot], "self": True}
        return {"slot": slot, "token": token}

    @app.post("/api/host/lamps/{slot}/test", dependencies=[Depends(host)])
    async def test_light(slot: int, light: Light):
        lamp = registered(slot)
        group = workshop().assignments.get(slot)
        if group and group["slots"][0] in workshop().connections:
            raise HTTPException(409, "This lamp is in use.")
        lamp.submit(light)
        return {"queued": True}

    def link(slot):
        assignment = workshop().assignments.get(slot)
        if assignment is None:
            raise HTTPException(404, "Assign a participant first.")
        return f"{origin}/lamp/{assignment['slots'][0]}#{assignment['token']}"

    @app.put("/api/host/lamps/{slot}/assignment", dependencies=[Depends(host)])
    async def assign(slot: int, body: Assignment):
        registered(slot)
        name = body.participant.strip()
        if not name:
            raise HTTPException(422, "Enter a participant name.")
        ws = workshop()
        slots = list(range(slot, slot + body.lamps))
        for member in slots:
            if member not in ws.lamps:
                raise HTTPException(422, f"Register a bulb for lamp {member} before sharing this row.")
            other = ws.assignments.get(member)
            if other and other["slots"][0] != slot:
                raise HTTPException(409, f"Lamp {member} belongs to another participant. Release it first.")
        ws.invalidate(slot)
        group = {"participant": name, "token": secrets.token_urlsafe(24), "slots": slots}
        for member in slots:
            ws.assignments[member] = group
        return {"url": link(slot)}

    @app.get("/api/host/lamps/{slot}/assignment", dependencies=[Depends(host)])
    async def assignment(slot: int):
        return {"url": link(slot)}

    @app.get("/api/host/lamps/{slot}/qr", dependencies=[Depends(host)])
    async def qr(slot: int):
        widget = QrCodeWidget(link(slot))
        drawing = Drawing(widget.barWidth, widget.barHeight)
        drawing.add(widget)
        output = StringIO()
        renderSVG.drawToFile(drawing, output)
        return Response("<svg" + output.getvalue().split("<svg", 1)[1], media_type="image/svg+xml")

    @app.delete("/api/host/lamps/{slot}/assignment", dependencies=[Depends(host)])
    async def release(slot: int):
        registered(slot)
        workshop().invalidate(slot)
        return {"ok": True}

    @app.post("/api/host/session", dependencies=[Depends(host)])
    async def new_session():
        for slot in list(workshop().assignments):
            workshop().invalidate(slot)
        return {"ok": True}

    @app.websocket("/ws/{slot}")
    async def socket(websocket: WebSocket, slot: int):
        if websocket.headers.get("origin") != origin:
            await websocket.close(1008)
            return
        await websocket.accept()
        ws = workshop()
        socket_id = secrets.token_urlsafe(12)
        sender = None
        lamps = []
        try:
            try:
                hello = await asyncio.wait_for(websocket.receive_text(), 4)
                request = json.loads(hello) if len(hello) <= 256 else None
            except (TimeoutError, ValueError):
                request = None
            if not isinstance(request, dict) or not participant(slot, request.get("token")):
                await websocket.close(4001, "Assignment is invalid")
                return
            if slot in ws.connections:
                await websocket.close(4002, "Lamp already in use")
                return
            lamps = [registered(member) for member in ws.assignments[slot]["slots"]]
            ws.connections[slot] = (socket_id, websocket)
            outbox = {"ready": asyncio.Event(), "ack": None}
            ws.outboxes[socket_id] = outbox
            await websocket.send_json({"ready": True, "mode": mode, "lamps": len(lamps)})

            async def acknowledgments():
                while True:
                    await outbox["ready"].wait()
                    outbox["ready"].clear()
                    await websocket.send_json(outbox["ack"])

            sender = asyncio.create_task(acknowledgments())
            last_sequence = -1
            while ws.connections.get(slot, (None,))[0] == socket_id:
                raw = await websocket.receive_text()
                if len(raw) > 1024:
                    await websocket.close(1009)
                    break
                try:
                    frame = Frame.model_validate_json(raw)
                except ValidationError:
                    await websocket.close(1008, "Invalid lamp command")
                    break
                if frame.seq > last_sequence and ws.connections.get(slot, (None,))[0] == socket_id:
                    last_sequence = frame.seq
                    for index, (lamp, light) in enumerate(zip(lamps, frame.lights)):
                        if index == 0:
                            lamp.submit(light, socket_id, frame.seq)
                        elif lamp.pending is not None or lamp.state != light:
                            lamp.submit(light, socket_id)
        except (WebSocketDisconnect, RuntimeError, TimeoutError, ValueError, AttributeError):
            pass
        finally:
            # Free the lamp before anything that awaits: a cancelled handler never gets past an await.
            ws.outboxes.pop(socket_id, None)
            if ws.connections.get(slot, (None,))[0] == socket_id:
                ws.connections.pop(slot)
                for lamp in lamps:
                    lamp.discard(socket_id)
                    lamp.submit(OFF)
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)

    return app


app = create_app()
