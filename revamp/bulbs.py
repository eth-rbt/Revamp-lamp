import asyncio
import ctypes
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field


class Light(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    brightness: int = Field(ge=0, le=100)


OFF = Light(color="#ffffff", brightness=0)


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

    async def close(self):
        self.online = False


def silence_vendor_logs():
    # Upstream logs protocol payloads containing the local password.
    for name in ("aidot.client", "aidot.device_client", "aidot.discover"):
        logging.getLogger(name).disabled = True


class AiDot:
    def __init__(self, device, user_id, address):
        from aidot.device_client import DeviceClient

        silence_vendor_logs()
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

    async def close(self):
        await self.client.close()


class Backend:
    def __init__(self, mode, directory: Path):
        self.mode = mode
        self.inventory = {}
        self.user_id = None
        self.addresses = {}
        if mode == "aidot":
            silence_vendor_logs()
            config = json.loads((directory / "aidot.json").read_text())
            self.user_id = config["user_id"]
            self.inventory = {
                device["id"]: device for device in config["devices"]
                if device.get("password") and (device.get("aesKey") or [None])[0]
            }
            self.addresses = {
                device_id: ip for device_id, device in self.inventory.items()
                if (ip := (device.get("properties") or {}).get("ipAddress"))
            }
        elif mode != "sim":
            raise ValueError("REVAMP_BACKEND must be sim or aidot")

    async def discover(self):
        if self.mode == "sim":
            return [{"id": f"sim-{i}", "name": f"Simulated bulb {i}", "address": "Simulator"}
                    for i in range(1, 9)]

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

    def make(self, device_id, address):
        if self.mode == "sim":
            if device_id not in {f"sim-{i}" for i in range(1, 9)}:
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
        self.task = asyncio.create_task(self.run())

    def submit(self, light, client=None, sequence=None):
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
