import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from reportlab.graphics import renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from starlette.websockets import WebSocketDisconnect

from .bulbs import Backend, Lamp, Light, OFF
from .generator import STARTERS, generate

WEB = Path(__file__).resolve().parents[1] / "web"
MAX_LAMPS = 8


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


class Prompt(BaseModel):
    prompt: str = Field(min_length=1, max_length=300)


class Frame(BaseModel):
    seq: int = Field(ge=0, le=2**53 - 1, strict=True)
    light: Light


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
        file = directory / self.filename
        if file.is_file():
            for slot, record in json.loads(file.read_text()).items():
                self.add(int(slot), record["id"], record["address"])
        elif mode == "sim":
            for slot in range(1, MAX_LAMPS + 1):
                self.add(slot, f"sim-{slot}", "Simulator")

    def dispatch(self, command, latency):
        outbox = self.outboxes.get(command.client)
        if outbox is not None:
            outbox["ack"] = {"seq": command.sequence, "dispatchMs": latency}
            outbox["ready"].set()

    def add(self, slot, device_id, address):
        self.lamps[slot] = Lamp(self.backend.make(device_id, address), self.dispatch)
        self.records[slot] = {"id": device_id, "address": address}

    def invalidate(self, slot):
        self.assignments.pop(slot, None)
        owner = self.connections.pop(slot, None)
        if owner:
            connection_id, websocket = owner
            self.lamps[slot].discard(connection_id)
            asyncio.create_task(self.end_socket(websocket))
        if slot in self.lamps:
            self.lamps[slot].submit(OFF)

    @staticmethod
    async def end_socket(websocket):
        try:
            await websocket.close(4001, "Assignment ended")
        except (RuntimeError, WebSocketDisconnect):
            pass


def create_app(mode=None, directory=None, host_key=None, origin=None):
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
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        if request.url.path in {"/", "/host"} or request.url.path.startswith("/lamp/"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
                f"connect-src 'self' {websocket_origin}; img-src 'self' blob:; media-src 'self' blob:; "
                "frame-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
            )
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"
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
        return bool(assignment and isinstance(token, str) and
                    secrets.compare_digest(token.encode(), assignment["token"].encode()))

    @app.get("/")
    @app.get("/lamp/{slot}")
    async def playground():
        return FileResponse(WEB / "index.html")

    @app.get("/host")
    async def dashboard():
        return FileResponse(WEB / "host.html")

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

    @app.post("/api/generate")
    async def generation(body: Prompt):
        try:
            return {"code": generate(body.prompt)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/host/lamps", dependencies=[Depends(host)])
    async def status():
        ws = workshop()
        return {"mode": mode, "origin": origin, "lamps": [
            {"slot": slot, **ws.records.get(slot, {}), "online": bool(lamp and lamp.bulb.online),
             "participant": ws.assignments.get(slot, {}).get("participant"),
             "connected": slot in ws.connections, "dispatchMs": lamp.latency if lamp else None,
             "error": lamp.error if lamp else None, "state": lamp.state if lamp else OFF}
            for slot in range(1, MAX_LAMPS + 1) for lamp in [ws.lamps.get(slot)]
        ]}

    @app.post("/api/host/discover", dependencies=[Depends(host)])
    async def discover():
        return await workshop().backend.discover()

    @app.put("/api/host/lamps/{slot}", dependencies=[Depends(host)])
    async def register(slot: int, body: Registration):
        ws = workshop()
        if not 1 <= slot <= MAX_LAMPS:
            raise HTTPException(404, "Lamp slots are numbered 1 through 8.")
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

    @app.post("/api/host/lamps/{slot}/test", dependencies=[Depends(host)])
    async def test_light(slot: int, light: Light):
        lamp = registered(slot)
        if slot in workshop().connections:
            raise HTTPException(409, "This lamp is in use.")
        lamp.submit(light)
        return {"queued": True}

    def link(slot):
        assignment = workshop().assignments.get(slot)
        if assignment is None:
            raise HTTPException(404, "Assign a participant first.")
        return f"{origin}/lamp/{slot}#{assignment['token']}"

    @app.put("/api/host/lamps/{slot}/assignment", dependencies=[Depends(host)])
    async def assign(slot: int, body: Assignment):
        registered(slot)
        name = body.participant.strip()
        if not name:
            raise HTTPException(422, "Enter a participant name.")
        ws = workshop()
        ws.invalidate(slot)
        ws.assignments[slot] = {"participant": name, "token": secrets.token_urlsafe(24)}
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
            lamp = registered(slot)
            ws.connections[slot] = (socket_id, websocket)
            outbox = {"ready": asyncio.Event(), "ack": None}
            ws.outboxes[socket_id] = outbox
            await websocket.send_json({"ready": True, "mode": mode})

            async def acknowledgments():
                while True:
                    await outbox["ready"].wait()
                    outbox["ready"].clear()
                    await websocket.send_json(outbox["ack"])

            sender = asyncio.create_task(acknowledgments())
            last_sequence = -1
            while ws.connections.get(slot, (None,))[0] == socket_id:
                raw = await websocket.receive_text()
                if len(raw) > 512:
                    await websocket.close(1009)
                    break
                try:
                    frame = Frame.model_validate_json(raw)
                except ValidationError:
                    await websocket.close(1008, "Invalid lamp command")
                    break
                if frame.seq > last_sequence and ws.connections.get(slot, (None,))[0] == socket_id:
                    last_sequence = frame.seq
                    lamp.submit(frame.light, socket_id, frame.seq)
        except (WebSocketDisconnect, RuntimeError, TimeoutError, ValueError, AttributeError):
            pass
        finally:
            if sender:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)
            ws.outboxes.pop(socket_id, None)
            if ws.connections.get(slot, (None,))[0] == socket_id:
                ws.connections.pop(slot)
                lamp.discard(socket_id)
                lamp.submit(OFF)

    return app


app = create_app()
