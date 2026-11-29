import asyncio
import json
import struct
import sys
import unittest
from pathlib import Path
from importlib.util import find_spec
from unittest.mock import patch

from revamp.bulbs import AiDot, Light

KIT = Path(__file__).resolve().parents[1] / "kit"


@unittest.skipUnless(find_spec("aidot"), "Install the optional AiDot requirements")
class AiDotProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_encrypted_login_and_two_updates_use_one_socket(self):
        from aidot.aes_utils import aes_decrypt_to_json, aes_encrypt

        key = b"test-key".ljust(16, b"\0")
        received = asyncio.Queue()
        completed = asyncio.Event()
        connections = 0

        async def fake_bulb(reader, writer):
            nonlocal connections
            connections += 1
            try:
                while True:
                    magic, kind, size = struct.unpack(">HHI", await reader.readexactly(8))
                    self.assertEqual(magic, 0x1EED)
                    data = aes_decrypt_to_json(await reader.readexactly(size), key)
                    await received.put((kind, data))
                    if data["method"] == "loginReq":
                        body = aes_encrypt(json.dumps({
                            "ack": {"code": 200}, "payload": {"ascNumber": 5}
                        }).encode(), key)
                        writer.write(struct.pack(">HHI", 0x1EED, 1, len(body)) + body)
                        await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()
                await writer.wait_closed()
                completed.set()

        async with await asyncio.start_server(fake_bulb, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            open_connection = asyncio.open_connection

            async def fake_port(address, requested_port):
                self.assertEqual(requested_port, 10000)
                return await open_connection(address, port)

            bulb = AiDot({
                "id": "test-device", "password": "device-test-password", "aesKey": ["test-key"],
                "modelId": "lk.WIFI-RGBWLight-D0006",
            }, "test-account", "127.0.0.1")
            try:
                with patch("aidot.device_client.asyncio.open_connection", side_effect=fake_port):
                    await bulb.maintain()
                    self.assertTrue(bulb.online)
                    await bulb.send(Light(color="#ff8800", brightness=64))
                    await bulb.maintain()
                    await bulb.send(Light(color="#ffffff", brightness=0))

                async with asyncio.timeout(2):
                    _, login = await received.get()
                    _, query = await received.get()
                    _, rgb = await received.get()
                    _, off = await received.get()
                self.assertEqual(login["method"], "loginReq")
                self.assertEqual(login["payload"]["userId"], "test-account")
                self.assertEqual(query["method"], "getDevAttrReq")
                self.assertEqual(rgb["method"], "setDevAttrReq")
                self.assertEqual(rgb["payload"]["attr"], {"RGBW": -7864320, "Dimming": 64, "OnOff": 1})
                self.assertEqual(off["payload"]["attr"], {"OnOff": 0})
                self.assertEqual(connections, 1)
            finally:
                await bulb.close()
                await asyncio.wait_for(completed.wait(), 2)


@unittest.skipUnless(find_spec("aidot"), "Install the optional AiDot requirements")
class KitTest(unittest.IsolatedAsyncioTestCase):
    async def test_kit_lamp_logs_in_and_sends_color_then_off(self):
        from aidot.aes_utils import aes_decrypt_to_json, aes_encrypt

        sys.path.insert(0, str(KIT))
        self.addCleanup(sys.path.remove, str(KIT))
        from lamp import Lamp

        key = b"test-key".ljust(16, b"\0")
        received = asyncio.Queue()

        async def fake_bulb(reader, writer):
            try:
                while True:
                    _, _, size = struct.unpack(">HHI", await reader.readexactly(8))
                    data = aes_decrypt_to_json(await reader.readexactly(size), key)
                    await received.put(data)
                    if data["method"] == "loginReq":
                        body = aes_encrypt(json.dumps({"ack": {"code": 200}, "payload": {"ascNumber": 5}}).encode(), key)
                        writer.write(struct.pack(">HHI", 0x1EED, 1, len(body)) + body)
                        await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()

        async with await asyncio.start_server(fake_bulb, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            open_connection = asyncio.open_connection
            lamp = Lamp({"id": "test-device", "name": "Desk", "password": "device-test-password",
                         "aesKey": ["test-key"], "address": "127.0.0.1"}, "test-account")
            try:
                async def fake_port(address, _):
                    return await open_connection(address, port)

                with patch("aidot.device_client.asyncio.open_connection", side_effect=fake_port):
                    await lamp.set("#ff8800", 64)
                    await lamp.set("#ff8800", 64)  # unchanged: not sent again
                    await lamp.off()
                async with asyncio.timeout(2):
                    sets = []
                    while len(sets) < 2:
                        message = await received.get()
                        if message["method"] == "setDevAttrReq":
                            sets.append(message["payload"]["attr"])
                self.assertEqual(sets, [{"RGBW": -7864320, "Dimming": 64, "OnOff": 1}, {"OnOff": 0}])
                self.assertEqual(lamp.name, "Desk")
            finally:
                await lamp.close()
