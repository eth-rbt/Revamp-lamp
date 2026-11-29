import asyncio
import ctypes
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field


class Light(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(ge=0, le=100)


OFF = Light(color="#ffffff", brightness=0)
SIM_BULBS = 16


class Simulated:
    def __init__(self, delay=0.008):
        self.delay = delay
        self.state = OFF
        self.online = True

    async def maintain(self):
        pass

    async def send(self, light):
        await asyncio.sleep(self.delay)
        self.state = light

    async def release(self):
        pass

    async def close(self):
        self.online = False


def silence_vendor_logs():
    # Upstream logs protocol payloads containing the local password.
    for name in ("aidot.client", "aidot.device_client", "aidot.discover"):
        logging.getLogger(name).disabled = True


def harden():
    """Stop one dead bulb connection from freezing the whole program.

    The vendor's receive loop retries forever, without ever pausing, when a read fails with an error
    it does not expect (a network timeout, for one). Report those as a dropped connection instead,
    which the loop handles by resetting."""
    from aidot.device_client import DeviceClient

    if getattr(DeviceClient, "_revamp_hardened", False):
        return
    original = DeviceClient.receive_data

    async def receive_data(self):
        read = self.reader.readexactly

        async def readexactly(count):
            try:
                return await read(count)
            except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
                raise
            except Exception as problem:  # noqa: BLE001 - any other read failure means the link is gone
                raise ConnectionResetError(str(problem)) from None

        self.reader.readexactly = readexactly
        return await original(self)

    DeviceClient.receive_data = receive_data
    DeviceClient._revamp_hardened = True


class AiDot:
    def __init__(self, device, user_id, address):
        from aidot.device_client import DeviceClient

        silence_vendor_logs()
        harden()
        self.address = address
        # The workshop owns connection retries. Avoid the constructor's
        # implicit task and the library's independent reconnect scheduler.
        self.client = DeviceClient({**device, "properties": {}}, {"id": user_id}, None)

    @property
    def online(self):
        return self.client.connect_and_login

    async def maintain(self):
        if self.online:
            return
        if self.client.writer:
            await self.client.reset()
        try:
            async with asyncio.timeout(3):
                await self.client.connect(self.address)
        finally:
            if not self.online:
                await self.client.reset()

    async def send(self, light):
        from aidot.const import CONF_DIMMING, CONF_ON_OFF, CONF_RGBW

        attributes = {CONF_ON_OFF: int(light.brightness > 0)}
        if light.brightness:
            attributes.update({
                CONF_RGBW: ctypes.c_int32(int(light.color[1:], 16) << 8).value,
                CONF_DIMMING: light.brightness,
            })
        await self.client.send_dev_attr(attributes)
        if not self.online:
            raise ConnectionError("Bulb disconnected")

    async def release(self):
        """Drop the connection without giving the bulb up, so something else can drive it for a while."""
        if self.online or self.client.writer:
            await self.client.reset()

    async def close(self):
        await self.client.close()


class Backend:
    def __init__(self, mode, directory: Path):
        self.mode = mode
        self.directory = directory
        self.inventory = {}
        self.user_id = None
        self.addresses = {}
        if mode == "aidot":
            silence_vendor_logs()
            file = directory / "aidot.json"
            # With a saved account the first "Find my lightbulbs" creates the file.
            if file.is_file() or not self.account():
                self.load(json.loads(file.read_text()))
        elif mode != "sim":
            raise ValueError("REVAMP_BACKEND must be sim or aidot")

    @staticmethod
    def account():
        """The AiDot sign-in saved in the environment (.env), or None."""
        email, password = os.getenv("AIDOT_EMAIL"), os.getenv("AIDOT_PASSWORD")
        if not email or not password:
            return None
        return email, password, (os.getenv("AIDOT_COUNTRY") or "US").upper()[:2]

    def load(self, config):
        self.user_id = config["user_id"]
        self.inventory = {
            device["id"]: device for device in config["devices"]
            if device.get("password") and (device.get("aesKey") or [None])[0]
        }
        self.addresses = {
            device_id: ip for device_id, device in self.inventory.items()
            if (ip := (device.get("properties") or {}).get("ipAddress"))
        } | {device_id: ip for device_id, ip in self.addresses.items() if device_id in self.inventory}

    async def refresh(self):
        """Ask AiDot for the account's bulbs again, so newly paired ones show up without a restart."""
        from fastapi import HTTPException

        from .provision import fetch

        try:
            self.load(await fetch(*self.account(), directory=self.directory))
        except LookupError as problem:
            raise HTTPException(404, str(problem)) from None
        except Exception as problem:  # noqa: BLE001 - the vendor library raises many types
            raise HTTPException(502, f"AiDot refused the saved sign-in ({type(problem).__name__}). "
                                     "Check AIDOT_EMAIL and AIDOT_PASSWORD in .env.") from None

    async def discover(self):
        if self.mode == "sim":
            return [{"id": f"sim-{i}", "name": f"Simulated bulb {i}", "address": "Simulator"}
                    for i in range(1, SIM_BULBS + 1)]

        if self.account():
            await self.refresh()

        from aidot.discover import BroadcastProtocol

        def found(device_id, event):
            if device_id in self.inventory:
                self.addresses[device_id] = event["ipAddress"]

        transport, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: BroadcastProtocol(found, self.user_id),
            local_addr=("0.0.0.0", 0), allow_broadcast=True,
        )
        try:
            protocol.send_broadcast()
            await asyncio.sleep(1.2)
        finally:
            transport.close()
        return [
            {"id": device_id, "name": device.get("name") or device_id,
             "address": self.addresses.get(device_id), "model": device.get("modelId")}
            for device_id, device in self.inventory.items()
        ]

    def name(self, device_id):
        if self.mode == "sim":
            return "Simulated bulb " + device_id.rsplit("-", 1)[-1]
        return self.inventory.get(device_id, {}).get("name") or device_id

    def make(self, device_id, address):
        if self.mode == "sim":
            if device_id not in {f"sim-{i}" for i in range(1, SIM_BULBS + 1)}:
                raise ValueError("Unknown simulated bulb")
            return Simulated()
        if device_id not in self.inventory:
            raise ValueError("Device is absent from the local AiDot inventory")
        return AiDot(self.inventory[device_id], self.user_id, address)


@dataclass
class Command:
    light: Light
    queued: float
    client: str | None
    sequence: int | None


class Lamp:
    def __init__(self, bulb, on_dispatch):
        self.bulb = bulb
        self.on_dispatch = on_dispatch
        self.pending = None
        self.changed = asyncio.Event()
        self.state = OFF
        self.latency = None
        self.error = None
        self.last_sent = float("-inf")
        self.lent_until = float("-inf")
        self.task = asyncio.create_task(self.run())

    @property
    def lent(self):
        """A participant's own laptop is driving this bulb. A bulb takes one connection at a time."""
        return monotonic() < self.lent_until

    def lend(self, seconds):
        self.lent_until = monotonic() + seconds
        self.changed.set()  # wake the loop so it lets go now

    def submit(self, light, client=None, sequence=None):
        if self.lent:
            return
        self.pending = Command(light, monotonic(), client, sequence)
        self.changed.set()

    def discard(self, client):
        if self.pending and self.pending.client == client:
            self.pending = None
            self.changed.clear()

    async def run(self):
        while True:
            command = None
            try:
                if self.lent:
                    await self.bulb.release()
                    self.pending, self.error = None, None
                    self.changed.clear()
                    await asyncio.sleep(0.5)
                    continue
                await self.bulb.maintain()
                if not self.bulb.online:
                    raise ConnectionError("Bulb offline")
                try:
                    await asyncio.wait_for(self.changed.wait(), 1)
                except TimeoutError:
                    continue
                await asyncio.sleep(max(0, self.last_sent + 0.04 - monotonic()))
                command, self.pending = self.pending, None
                self.changed.clear()
                if command is None:
                    continue
                async with asyncio.timeout(0.8):
                    await self.bulb.send(command.light)
                self.last_sent = monotonic()
                self.state = command.light
                self.latency = round((self.last_sent - command.queued) * 1000, 1)
                self.error = None
                self.on_dispatch(command, self.latency)
            except Exception as exc:
                self.error = type(exc).__name__
                if command is not None and self.pending is None:
                    self.pending = command
                    self.changed.set()
                await asyncio.sleep(0.75)

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        await self.bulb.close()
