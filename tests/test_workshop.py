import asyncio
import tempfile
import unittest
from contextlib import ExitStack

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from revamp.app import create_app
from revamp.bulbs import Lamp, Light, Simulated
from revamp.generator import generate

HOST = {"Authorization": "Bearer host-test"}
ORIGIN = {"Origin": "http://localhost:8000"}
PURPLE = {"color": "#a36cff", "brightness": 72}


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app("sim", self.directory, "host-test", ORIGIN["Origin"])))

    def assign(self, slot):
        response = self.client.put(f"/api/host/lamps/{slot}/assignment", headers=HOST,
                                   json={"participant": f"Participant {slot}"})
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
        self.assertEqual(len(inventory), 8)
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

    def test_eight_lamps_dispatch_concurrently(self):
        with ExitStack() as connections:
            sockets = [self.connect(connections, slot, self.assign(slot)) for slot in range(1, 9)]
            for index, ws in enumerate(sockets, 1):
                ws.send_json({"seq": 1, "light": {"color": "#a36cff", "brightness": index * 10}})
            dispatch_ms = []
            for ws in sockets:
                response = ws.receive_json()
                self.assertEqual(response["seq"], 1)
                dispatch_ms.append(response["dispatchMs"])
            for sequence in range(2, 14):
                for index, ws in enumerate(sockets, 1):
                    ws.send_json({"seq": sequence, "light": {
                        "color": "#a36cff", "brightness": index * 10 + sequence - 10,
                    }})
            for ws in sockets:
                while ws.receive_json()["seq"] < 13:
                    pass
            status = self.client.get("/api/host/lamps", headers=HOST).json()["lamps"]
            self.assertEqual([lamp["state"]["brightness"] for lamp in status], list(range(13, 84, 10)))
            self.assertTrue(all(lamp["connected"] for lamp in status))
            print(f"Eight-lamp simulated server dispatch: {min(dispatch_ms)}–{max(dispatch_ms)} ms")

    def test_invalid_command_is_rejected(self):
        with ExitStack() as connections:
            ws = self.connect(connections, 1, self.assign(1))
            ws.send_json({"seq": 1, "light": {**PURPLE, "brightness": 700}})
            with self.assertRaises(WebSocketDisconnect) as err:
                ws.receive_json()
            self.assertEqual(err.exception.code, 1008)

    def test_generator_returns_editable_code_and_rejects_unsupported_prompts(self):
        self.assertIn('input.gesture === "Open_Palm"', generate("Glow blue when I open my palm"))
        self.assertIn('mix("#426dff", "#ff74bc", input.motion)', generate("Blend blue and pink as I move"))
        response = self.client.post("/api/generate", json={"prompt": "recite a poem"})
        self.assertEqual(response.status_code, 422)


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
