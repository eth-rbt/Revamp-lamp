"""Local studio. Runs behavior.py on your lamps and shows it on a page on this laptop.

    python studio.py            # real bulbs from lamps.json, or one simulated lamp without it
    python studio.py --sim 5    # five simulated lamps, no bulbs needed

Open http://localhost:8765. Save behavior.py and the studio restarts it by itself.
"""
import argparse
import asyncio
import importlib.util
import inspect
import sys
import traceback
from pathlib import Path

from aiohttp import web

import lamp as kit

HERE = Path(__file__).resolve().parent
BEHAVIOR = HERE / "behavior.py"
PAGE = HERE / "page"


class Studio:
    def __init__(self, sim):
        self.sim = sim
        self.lamps = []
        self.simulated = True
        self.notice = ""
        self.task = None
        self.module = None
        self.source = ""
        self.error = ""
        self.finished = False
        self.version = 0
        self.seen = None

    async def connect(self):
        """Use the real bulbs when there are any, otherwise simulated ones the page can draw."""
        for lamp in self.lamps:
            await lamp.close()
        self.lamps, self.simulated, self.notice = [], True, ""
        if self.sim:
            self.notice = "Simulated lamps."
        elif not kit.FILE.is_file():
            self.notice = ("No bulbs yet: select Find my lightbulbs below." if kit.account() else
                           "No bulbs yet: enter the workshop link and kit code below to use the real ones.")
        elif len(kit.choices()) > 1 and kit.choices()[0]["chosen"] is None:
            self.notice = "Choose which lamp is yours below."
        elif not any(choice["chosen"] is not False for choice in kit.choices()):
            self.notice = "No lamp chosen. Choose which lamp is yours below."
        else:
            # Tell the workshop website to let go of these bulbs first, and give it a moment to do so.
            wanted = [choice["id"] for choice in kit.choices() if choice["chosen"] is not False]
            reply = await kit.hold(wanted)
            refused = [item["reason"] for item in (reply or {}).get("refused", [])]
            if reply and reply.get("held"):
                await asyncio.sleep(1.2)
            try:
                self.lamps = await kit.open_lamps()
            except Exception as problem:  # noqa: BLE001 - show any failure on the page
                self.notice = f"Could not reach the bulbs ({type(problem).__name__})."
            if self.lamps:
                self.simulated = False
                if refused:
                    self.notice = " ".join(refused) + " It will flicker until that person leaves."
                elif kit.SKIPPED:
                    self.notice = (f"Using {len(self.lamps)} of {len(self.lamps) + len(kit.SKIPPED)} chosen lamps. "
                                   f"No answer from: {', '.join(kit.SKIPPED)}. Are they switched on and on this Wi-Fi?")
            elif not self.notice:
                self.notice = "No bulb answered. Is this laptop on the same Wi-Fi as the bulbs?"
        if not self.lamps:
            self.lamps = [kit.SimLamp(f"Simulated {i + 1}") for i in range(self.sim or 1)]

    async def reconnect(self):
        await self.stop()
        await self.connect()
        await self.start()

    async def start(self):
        await self.stop()
        self.error, self.finished = "", False
        kit.note("")
        self.version += 1
        try:
            self.source = BEHAVIOR.read_text()
            # Built from a spec so tracebacks resolve, but compiled here so a stale bytecode cache is never used.
            module = importlib.util.module_from_spec(importlib.util.spec_from_file_location("behavior", BEHAVIOR))
            exec(compile(self.source, str(BEHAVIOR), "exec"), module.__dict__)
            if not inspect.iscoroutinefunction(getattr(module, "run", None)):
                raise TypeError("behavior.py needs: async def run(lamps)")
            self.module = module
        except Exception:  # noqa: BLE001 - whatever the file does wrong belongs on the page
            self.module, self.error = None, brief_error()
            return
        self.task = asyncio.create_task(self.guard(module))

    async def guard(self, module):
        try:
            await module.run(self.lamps)
            self.finished = True
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            self.error = brief_error()

    async def stop(self):
        task, self.task = self.task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for lamp in self.lamps:
            try:
                await lamp.off()
            except Exception:  # noqa: BLE001 - an unplugged bulb must not block a restart
                pass

    async def keep(self):
        """While real bulbs are in use here, keep asking the workshop website to stay off them."""
        while True:
            await asyncio.sleep(5)
            if not self.simulated:
                await kit.hold([lamp.id for lamp in self.lamps])

    async def watch(self):
        while True:
            try:
                stat = BEHAVIOR.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                signature = None
            if signature != self.seen:
                self.seen = signature
                try:
                    await self.start()
                except Exception:  # noqa: BLE001 - the watcher must outlive any one bad save
                    self.error = brief_error()
            await asyncio.sleep(0.3)

    def away(self):
        """Says so when a connected bulb has stopped answering. The behavior keeps running meanwhile."""
        gone = [lamp.name for lamp in self.lamps if not self.simulated and not lamp.online]
        return (f"Lamp {', '.join(gone)} stopped answering; trying again every 2 seconds. Something else may be "
                "using it, such as the workshop website: a bulb takes one connection at a time.") if gone else ""

    def state(self, have):
        module = self.module
        state = {
            "version": self.version,
            "running": bool(self.task and not self.task.done()),
            "finished": self.finished,
            "error": self.error,
            "note": kit.NOTE,
            "simulated": self.simulated,
            "notice": " ".join(filter(None, [self.away(), self.notice])),
            "signedIn": not self.sim and kit.FILE.is_file(),
            "account": bool(kit.account()),
            "choices": [] if self.sim else [{"id": c["id"], "name": c["name"], "chosen": bool(c["chosen"])}
                                            for c in kit.choices()],
            "lamps": [{"name": lamp.name, "online": bool(lamp.online),
                       "color": (getattr(lamp, "wanted", None) or lamp.sent or ("#ffffff", 0))[0],
                       "brightness": (getattr(lamp, "wanted", None) or lamp.sent or ("#ffffff", 0))[1]}
                      for lamp in self.lamps],
        }
        if have != self.version:
            state |= {
                "title": str(getattr(module, "TITLE", "") or "Behavior")[:60],
                "description": (getattr(module, "__doc__", "") or "").strip()[:600],
                "code": self.source,
            }
        return state


def brief_error():
    """The error in one line, plus where in behavior.py it happened."""
    kind, problem, trace = sys.exc_info()
    if isinstance(problem, SyntaxError) and problem.filename == str(BEHAVIOR):
        return f"SyntaxError: {problem.msg} (behavior.py line {problem.lineno})"[:400]
    lines = [frame.lineno for frame in traceback.extract_tb(trace) if frame.filename == str(BEHAVIOR)]
    where = f" (behavior.py line {lines[-1]})" if lines else ""
    return f"{kind.__name__}: {problem}{where}"[:400]


def local(request):
    """Only this laptop's own page may change things."""
    origin = request.headers.get("Origin")
    return origin is None or origin in {f"http://{name}:{request.app['port']}" for name in ("localhost", "127.0.0.1")}


def build(studio, port):
    app = web.Application()
    app["port"] = port
    routes = web.RouteTableDef()

    @routes.get("/")
    async def index(request):
        return web.FileResponse(PAGE / "index.html")

    @routes.get("/state")
    async def state(request):
        have = request.query.get("have", "")
        return web.json_response(studio.state(int(have) if have.isdigit() else -1),
                                 headers={"Cache-Control": "no-store"})

    @routes.post("/run")
    async def run(request):
        if not local(request):
            raise web.HTTPForbidden()
        await studio.start()
        return web.json_response({"ok": True})

    @routes.post("/stop")
    async def stop(request):
        if not local(request):
            raise web.HTTPForbidden()
        await studio.stop()
        return web.json_response({"ok": True})

    @routes.post("/login")
    async def login(request):
        if not local(request):
            raise web.HTTPForbidden()
        body = await request.json()
        try:
            await kit.fetch(str(body.get("email", "")).strip(), str(body.get("password", "")),
                            (str(body.get("country", "")).strip().upper() or "US")[:2])
        except (LookupError, PermissionError) as problem:
            return web.json_response({"error": str(problem)}, status=422)
        except Exception as problem:  # noqa: BLE001 - the vendor library raises many types
            return web.json_response(
                {"error": f"AiDot did not accept that login ({type(problem).__name__}). Check the email, password and country."},
                status=422)
        studio.sim = 0
        await studio.reconnect()
        return web.json_response({"ok": True})

    @routes.post("/find")
    async def find(request):
        """One click: sign in with the saved AiDot account and list its bulbs."""
        saved = kit.account()
        if not local(request) or not saved:
            raise web.HTTPForbidden()
        try:
            count = await kit.fetch(saved["email"], saved["password"], saved["country"])
        except (LookupError, PermissionError) as problem:
            return web.json_response({"error": str(problem)}, status=422)
        except Exception as problem:  # noqa: BLE001 - the vendor library raises many types
            return web.json_response({"error": f"Could not reach AiDot ({type(problem).__name__})."}, status=422)
        studio.sim = 0
        await studio.reconnect()
        return web.json_response({"ok": True, "count": count})

    @routes.post("/workshop")
    async def workshop(request):
        if not local(request):
            raise web.HTTPForbidden()
        body = await request.json()
        try:
            await kit.fetch_workshop(str(body.get("link", "")), str(body.get("code", "")))
        except LookupError as problem:
            return web.json_response({"error": str(problem)}, status=422)
        except Exception as problem:  # noqa: BLE001 - a wrong link fails in many ways
            return web.json_response(
                {"error": f"Could not reach the workshop ({type(problem).__name__}). Check the link."}, status=422)
        studio.sim = 0
        await studio.reconnect()
        return web.json_response({"ok": True})

    @routes.post("/lamps")
    async def lamps(request):
        if not local(request) or not kit.FILE.is_file():
            raise web.HTTPForbidden()
        body = await request.json()
        kit.choose([str(item) for item in body.get("ids", [])][:16])
        await studio.reconnect()
        return web.json_response({"ok": True})

    app.add_routes(routes)
    app.router.add_static("/page", PAGE)

    async def lifecycle(app):
        await studio.connect()
        watcher = asyncio.create_task(studio.watch())
        keeper = asyncio.create_task(studio.keep())
        yield
        watcher.cancel()
        keeper.cancel()
        await asyncio.gather(watcher, keeper, return_exceptions=True)
        await studio.stop()
        for lamp in studio.lamps:
            await lamp.close()

    app.cleanup_ctx.append(lifecycle)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run behavior.py on your lamps with a local page.")
    parser.add_argument("--sim", type=int, nargs="?", const=1, default=0, metavar="N",
                        help="use N simulated lamps (1-8) instead of real bulbs")
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    print(f"Studio: http://localhost:{options.port}  (Ctrl-C to stop)")
    web.run_app(build(Studio(max(0, min(8, options.sim))), options.port),
                host="127.0.0.1", port=options.port, print=None)
