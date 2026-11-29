import asyncio
import json
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from revamp.app import create_app
from revamp.bulbs import Lamp, Light, Simulated
from revamp import llm
from revamp.generator import generate

HOST = {"Authorization": "Bearer host-test"}
ORIGIN = {"Origin": "http://localhost:8000"}
PURPLE = {"color": "#a36cff", "brightness": 72}


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app("sim", self.directory, "host-test", ORIGIN["Origin"], use_llm=False)))

    def assign(self, slot, lamps=1):
        response = self.client.put(f"/api/host/lamps/{slot}/assignment", headers=HOST,
                                   json={"participant": f"Participant {slot}", "lamps": lamps})
        self.assertEqual(response.status_code, 200)
        return response.json()["url"].split("#")[1]

    def connect(self, stack, slot, token):
        ws = stack.enter_context(self.client.websocket_connect(f"/ws/{slot}", headers=ORIGIN))
        ws.send_json({"token": token})
        self.assertTrue(ws.receive_json()["ready"])
        return ws

    def test_host_discovery_registration_and_qr(self):
        self.assertEqual(self.client.get("/api/host/lamps").status_code, 401)
        inventory = self.client.post("/api/host/discover", headers=HOST).json()
        self.assertEqual(len(inventory), 16)
        self.assertEqual(self.client.put("/api/host/lamps/2", headers=HOST,
                                        json={"device_id": "sim-1"}).status_code, 409)
        self.assertEqual(self.client.put("/api/host/lamps/2", headers=HOST,
                                        json={"device_id": "sim-2"}).status_code, 200)
        self.assertEqual(self.client.put("/api/host/lamps/2", headers=HOST,
                                        json={"device_id": "unknown"}).status_code, 422)
        self.assign(2)
        qr = self.client.get("/api/host/lamps/2/qr", headers=HOST)
        self.assertEqual(qr.status_code, 200)
        self.assertIn("<svg", qr.text)
        self.assertEqual(qr.headers["cache-control"], "no-store")

    def test_assignment_scope_exclusivity_and_rotation(self):
        token = self.assign(1)
        self.assign(2)
        for slot, origin, code in [(2, ORIGIN, 4001), (1, {"Origin": "https://other.test"}, 1008)]:
            with self.assertRaises(WebSocketDisconnect) as err:
                with self.client.websocket_connect(f"/ws/{slot}", headers=origin) as ws:
                    ws.send_json({"token": token})
                    ws.receive_json()
            self.assertEqual(err.exception.code, code)
        with ExitStack() as connections:
            first = self.connect(connections, 1, token)
            with self.assertRaises(WebSocketDisconnect) as err:
                self.connect(connections, 1, token)
            self.assertEqual(err.exception.code, 4002)
            self.assertEqual(self.client.post("/api/host/lamps/1/test", headers=HOST,
                                             json=PURPLE).status_code, 409)
            self.client.post("/api/host/session", headers=HOST)
            with self.assertRaises(WebSocketDisconnect) as err:
                first.receive_json()
            self.assertEqual(err.exception.code, 4001)
        self.assertEqual(self.client.get("/api/host/lamps/1/qr", headers=HOST).status_code, 404)

    def test_sixteen_lamps_dispatch_concurrently(self):
        with ExitStack() as connections:
            sockets = [self.connect(connections, slot, self.assign(slot)) for slot in range(1, 17)]
            for index, ws in enumerate(sockets, 1):
                ws.send_json({"seq": 1, "lights": [{"color": "#a36cff", "brightness": index * 5}]})
            dispatch_ms = []
            for ws in sockets:
                response = ws.receive_json()
                self.assertEqual(response["seq"], 1)
                dispatch_ms.append(response["dispatchMs"])
            for sequence in range(2, 14):
                for index, ws in enumerate(sockets, 1):
                    ws.send_json({"seq": sequence, "lights": [{
                        "color": "#a36cff", "brightness": index * 5 + sequence,
                    }]})
            for ws in sockets:
                while ws.receive_json()["seq"] < 13:
                    pass
            status = self.client.get("/api/host/lamps", headers=HOST).json()["lamps"]
            self.assertEqual([lamp["state"]["brightness"] for lamp in status], list(range(18, 94, 5)))
            self.assertTrue(all(lamp["connected"] for lamp in status))
            print(f"Sixteen-lamp simulated server dispatch: {min(dispatch_ms)}–{max(dispatch_ms)} ms")

    def test_invalid_command_is_rejected(self):
        with ExitStack() as connections:
            ws = self.connect(connections, 1, self.assign(1))
            ws.send_json({"seq": 1, "lights": [{**PURPLE, "brightness": 700}]})
            with self.assertRaises(WebSocketDisconnect) as err:
                ws.receive_json()
            self.assertEqual(err.exception.code, 1008)

    def test_generator_returns_editable_code_and_rejects_unsupported_prompts(self):
        self.assertIn('input.gesture === "Open_Palm"', generate("Glow blue when I open my palm"))
        self.assertIn('mix("#426dff", "#ff74bc", input.motion)', generate("Blend blue and pink as I move"))
        events = self.generate("Glow blue when I open my palm")
        self.assertEqual(events[-1]["source"], "template")
        self.assertIn("const config", events[0]["delta"])
        self.assertIn("error", self.generate("recite a poem")[-1])
        look = generate("Turn on when I look at the lamp")
        self.assertIn("input.lookingAt >= 0", look)
        self.assertIn('uses: ["face"]', look)
        self.assertIn('sees("book")', generate("Warm light while I am reading"))
        self.assertIn('sees("cell phone")', generate("Go red when my phone is out"))

    def test_run_locally_page_gives_the_steps_without_credentials(self):
        page = self.client.get("/local")
        self.assertEqual(page.status_code, 200)
        self.assertIn("script-src 'self'", page.headers["Content-Security-Policy"])
        for expected in ("git clone https://github.com/eth-rbt/Revamp-lamp.git", "claude.ai/install.sh",
                         "chatgpt.com/codex/install.sh", "Read AGENTS.md", "python studio.py", "Get the workshop’s bulbs", "kit code"):
            self.assertIn(expected, page.text)
        self.assertNotIn("host-test", page.text)
        self.assertIn('href="/local"', self.client.get("/").text)

    def test_local_kit_can_borrow_a_bulb_unless_someone_is_using_it(self):
        code = self.client.get("/api/host/lamps", headers=HOST).json()["kitCode"]
        self.assertEqual(self.client.post("/api/kit/hold", json={"code": "WRONG", "devices": ["sim-2"]}).status_code, 403)
        with ExitStack() as connections:
            self.connect(connections, 1, self.assign(1))
            reply = self.client.post("/api/kit/hold", json={"code": code, "devices": ["sim-1", "sim-2"]}).json()
            self.assertEqual(reply["held"], ["sim-2"])
            self.assertEqual(reply["refused"][0]["slot"], 1)
        lamps = self.client.get("/api/host/lamps", headers=HOST).json()["lamps"]
        self.assertEqual([lamp["lent"] for lamp in lamps[:3]], [False, True, False])
        # While it is lent the website leaves the bulb alone, and nobody can be given it.
        self.client.post("/api/host/lamps/2/test", headers=HOST, json={**PURPLE, "brightness": 50})
        self.assertEqual(self.client.app.state.workshop.lamps[2].pending, None)

    def test_kit_invite_needs_a_valid_lamp_link(self):
        token = self.assign(3)
        self.assertEqual(self.client.post("/api/kit/invite", json={"slot": 3, "token": "nope"}).status_code, 403)
        # Simulated workshops have no bulbs to hand out; a real one answers with the link and code.
        self.assertEqual(self.client.post("/api/kit/invite", json={"slot": 3, "token": token}).status_code, 404)

    def generate(self, prompt, **extra):
        response = self.client.post("/api/generate", json={"prompt": prompt, **extra})
        self.assertEqual(response.status_code, 200)
        return [json.loads(line) for line in response.text.splitlines()]

    def test_row_assignment_drives_several_lamps_with_one_link(self):
        token = self.assign(2, lamps=3)
        self.assertEqual(self.client.put("/api/host/lamps/3/assignment", headers=HOST,
                                         json={"participant": "Other"}).status_code, 409)
        self.assertEqual(self.client.put("/api/host/lamps/15/assignment", headers=HOST,
                                         json={"participant": "Too far", "lamps": 3}).status_code, 422)
        self.assertEqual(self.client.put("/api/host/lamps/5/assignment", headers=HOST,
                                         json={"participant": "Too many", "lamps": 9}).status_code, 422)
        with self.assertRaises(WebSocketDisconnect) as err:
            with self.client.websocket_connect("/ws/3", headers=ORIGIN) as ws:
                ws.send_json({"token": token})
                ws.receive_json()
        self.assertEqual(err.exception.code, 4001)
        with ExitStack() as connections:
            ws = connections.enter_context(self.client.websocket_connect("/ws/2", headers=ORIGIN))
            ws.send_json({"token": token})
            self.assertEqual(ws.receive_json()["lamps"], 3)
            ws.send_json({"seq": 1, "lights": [{**PURPLE, "brightness": level} for level in (10, 20, 30)]})
            self.assertEqual(ws.receive_json()["seq"], 1)
            ws.send_json({"seq": 2, "lights": [{**PURPLE, "brightness": level} for level in (11, 20, 31)]})
            self.assertEqual(ws.receive_json()["seq"], 2)
            for _ in range(40):
                lamps = self.client.get("/api/host/lamps", headers=HOST).json()["lamps"]
                if [lamp["state"]["brightness"] for lamp in lamps[1:4]] == [11, 20, 31]:
                    break
                ws.send_json({"seq": 3 + _, "lights": [{**PURPLE, "brightness": level} for level in (11, 20, 31)]})
                ws.receive_json()
            self.assertEqual([lamp["state"]["brightness"] for lamp in lamps[:5]], [0, 11, 20, 31, 0])
            self.assertEqual([lamp["row"] for lamp in lamps[1:4]], [[2, 3, 4]] * 3)
            self.assertTrue(all(lamp["connected"] for lamp in lamps[1:4]))
            self.assertEqual(self.client.delete("/api/host/lamps/4/assignment", headers=HOST).status_code, 200)
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        lamps = self.client.get("/api/host/lamps", headers=HOST).json()["lamps"]
        self.assertTrue(all(lamp["participant"] is None for lamp in lamps))

    def test_generation_streams_from_the_model_and_strips_fences(self):
        async def fake(text):
            self.assertIn("Request: fade", text)
            self.assertIn("Current code:", text)
            for chunk in ("``", "`js\n// Wave.\nconst config", " = {};\nfunction behavior() {}\n", "```\n"):
                yield chunk

        client = self.enterContext(TestClient(create_app("sim", self.directory, "host-test", ORIGIN["Origin"])))
        with patch.object(llm, "providers", lambda: [("claude", fake)]):
            response = client.post("/api/generate", json={"prompt": "fade", "code": "function behavior() {}"})
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual("".join(e.get("delta", "") for e in events),
                         "// Wave.\nconst config = {};\nfunction behavior() {}")
        self.assertEqual(events[-1]["source"], "claude")

    def test_generation_falls_back_when_a_provider_fails(self):
        async def broken(text):
            raise RuntimeError("no credit")
            yield

        async def backup(text):
            yield "function behavior() {}"

        client = self.enterContext(TestClient(create_app("sim", self.directory, "host-test", ORIGIN["Origin"])))
        with patch.object(llm, "providers", lambda: [("claude", broken), ("openai", backup)]):
            response = client.post("/api/generate", json={"prompt": "anything"})
        self.assertEqual(json.loads(response.text.splitlines()[-1])["source"], "openai")

    def test_generation_is_rate_limited_per_device(self):
        codes = [self.client.post("/api/generate", json={"prompt": "glow red"}).status_code for _ in range(8)]
        self.assertEqual(codes[:6], [200] * 6)
        self.assertEqual(codes[-1], 429)
        # Another browser on the same Wi-Fi address still has its own allowance.
        other = {"X-Revamp-Session": "abcdef0123456789"}
        codes = [self.client.post("/api/generate", json={"prompt": "glow red"}, headers=other).status_code
                 for _ in range(7)]
        self.assertEqual(codes, [200] * 6 + [429])

    def test_follow_up_requests_carry_the_session_history(self):
        text = llm.request_text("faster", "function behavior() {}", history=["glow red", "make it pulse"])
        self.assertLess(text.index("1. glow red"), text.index("2. make it pulse"))
        self.assertLess(text.index("2. make it pulse"), text.index("Request: faster"))
        self.assertNotIn("glow red", llm.request_text("faster", "", history=["glow red"]))
        self.assertEqual(self.client.post("/api/generate", json={
            "prompt": "glow red", "history": ["x"] * 9}).status_code, 422)

    def test_participants_pick_their_own_lamp_when_the_host_allows_it(self):
        self.assertEqual(self.client.get("/api/lamps").json(), {"open": False, "lamps": []})
        self.assertEqual(self.client.post("/api/lamps/3/claim", json={}).status_code, 403)
        self.assertEqual(self.client.post("/api/host/seating", json={"open": True}).status_code, 401)
        self.client.post("/api/host/seating", headers=HOST, json={"open": True})
        self.assign(2)
        lamps = self.client.get("/api/lamps").json()["lamps"]
        self.assertEqual(len(lamps), 16)
        self.assertEqual([lamp["slot"] for lamp in lamps if lamp["taken"]], [2])
        self.assertEqual(self.client.post("/api/lamps/2/claim", json={}).status_code, 409)
        token = self.client.post("/api/lamps/3/claim", json={"participant": "Ada"}).json()["token"]
        with ExitStack() as stack:
            self.connect(stack, 3, token)
            self.assertEqual(self.client.post("/api/lamps/3/claim", json={}).status_code, 409)
        # Once the person who picked it has left, the lamp can be picked again.
        from time import monotonic, sleep
        limit = monotonic() + 2
        while self.client.get("/api/lamps").json()["lamps"][2]["taken"] and monotonic() < limit:
            sleep(.02)
        self.assertEqual(self.client.post("/api/lamps/3/claim", json={}).status_code, 200)
        status = self.client.get("/api/host/lamps", headers=HOST).json()
        self.assertTrue(status["seating"])
        self.assertEqual(status["lamps"][2]["name"], "Simulated bulb 3")

    def test_register_all_fills_slots_in_name_order_and_kit_needs_the_code(self):
        self.assign(1)
        self.assertEqual(self.client.post("/api/host/register-all", headers=HOST).status_code, 409)
        self.client.post("/api/host/session", headers=HOST)
        self.client.put("/api/host/lamps/1", headers=HOST, json={"device_id": "sim-1"})
        result = self.client.post("/api/host/register-all", headers=HOST).json()
        self.assertEqual(result, {"registered": 16, "extra": 0, "unreachable": []})
        lamps = self.client.get("/api/host/lamps", headers=HOST).json()
        self.assertEqual([lamp["id"] for lamp in lamps["lamps"]], [f"sim-{i}" for i in range(1, 17)])
        self.assertRegex(lamps["kitCode"], r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertEqual(self.client.get("/api/kit/lamps?code=WRONG").status_code, 403)
        self.assertEqual(self.client.get("/api/kit/lamps?code=" + lamps["kitCode"].lower()).status_code, 404)
        self.assertEqual(self.client.get("/api/host/kit").status_code, 401)

    def test_scene_snapshots_are_validated_described_and_limited(self):
        import base64
        jpeg = base64.b64encode(b"\xff\xd8" + bytes(80)).decode()
        self.assertEqual(self.client.post("/api/scene", json={"image": jpeg}).status_code, 503)

        async def look(image, watch):
            self.assertEqual(watch, ["reading a book", "sleeping"])
            return {"summary": "a person reading", "seen": watch[:1]}

        client = self.enterContext(TestClient(create_app("sim", self.directory, "host-test", ORIGIN["Origin"])))
        with patch.object(llm, "look", look), patch.object(llm, "vision_ready", lambda: True):
            png = base64.b64encode(b"\x89PNG" + bytes(80)).decode()
            self.assertEqual(client.post("/api/scene", json={"image": png}).status_code, 422)
            self.assertEqual(client.post("/api/scene", json={"image": jpeg, "watch": ["x"] * 7}).status_code, 422)
            seen = client.post("/api/scene", json={
                "image": jpeg, "watch": ["Reading a book ", "sleeping", "reading a book"]})
            self.assertEqual(seen.json(), {"summary": "a person reading", "seen": ["reading a book"]})
            codes = [client.post("/api/scene", json={"image": jpeg}).status_code for _ in range(4)]
            self.assertEqual(codes[-1], 429)

    def test_data_endpoints_validate_and_report(self):
        async def weather(place):
            return {"place": place or "Boston", "tempC": 6.0, "condition": "cloudy"}

        async def quote(http, symbol):
            return {"price": 10.0, "changePercent": 1.5, "up": True}

        with patch("revamp.data.weather", weather), patch("revamp.data.quote", quote):
            self.assertEqual(self.client.get("/api/data/weather?place=Tokyo").json()["place"], "Tokyo")
            quotes = self.client.get("/api/data/stocks?symbols=zzta,ZZTB,drop%20table").json()
        self.assertEqual(sorted(quotes), ["ZZTA", "ZZTB"])
        self.assertEqual(self.client.get("/api/data/stocks?symbols=").status_code, 422)


class BufferTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_pending_command_wins_per_lamp(self):
        slow_seen = []
        fast_seen = []
        slow = Lamp(Simulated(delay=.12), lambda c, _: slow_seen.append(c.light.brightness))
        fast = Lamp(Simulated(), lambda c, _: fast_seen.append(c.light.brightness))
        try:
            slow.submit(Light(**{**PURPLE, "brightness": 10}))
            while slow.pending is not None:
                await asyncio.sleep(.002)
            for level in (20, 30, 40):
                slow.submit(Light(**{**PURPLE, "brightness": level}))
            fast.submit(Light(**PURPLE))
            await asyncio.sleep(.055)
            self.assertEqual(fast_seen, [72])
            self.assertEqual(slow_seen, [])
            await asyncio.sleep(.3)
            self.assertEqual(slow_seen, [10, 40])
        finally:
            await asyncio.gather(slow.close(), fast.close())


if __name__ == "__main__":
    unittest.main()
