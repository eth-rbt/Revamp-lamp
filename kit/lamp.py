"""Drive AiDot (Linkind) bulbs from Python on your own laptop. No web server involved.

    python lamp.py workshop LINK CODE   # once: get the bulbs from the workshop host (link and kit code)
    python lamp.py login    # or once: fetch the bulbs' local credentials from AiDot into lamps.json
    python lamp.py test     # find the bulbs on this Wi-Fi and flash each one
    python studio.py        # run behavior.py on the lamps, with a local page to watch it

In your own code:

    import asyncio
    from lamp import open_lamps

    async def main():
        lamps = await open_lamps()
        await lamps[0].set("#ff8800", 80)   # hex color, brightness 0-100
        await asyncio.sleep(2)
        await lamps[0].off()

    asyncio.run(main())
"""
import asyncio
import ctypes
import getpass
import json
import logging
import os
import sys
from pathlib import Path
from time import monotonic

FILE = Path(os.getenv("LAMPS_FILE", Path(__file__).with_name("lamps.json")))
MIN_INTERVAL = 0.04  # the bulbs keep up with about 25 updates a second


def quiet():
    # The vendor library logs protocol payloads that contain the bulb passwords.
    for name in ("aidot.client", "aidot.device_client", "aidot.discover"):
        logging.getLogger(name).disabled = True


def natural(device):
    """Sort key that reads numbers in names as numbers."""
    import re

    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", str(device.get("name") or device.get("id") or ""))]


def account():
    """The saved AiDot sign-in, if there is one: environment variables AIDOT_EMAIL and AIDOT_PASSWORD
    (and optionally AIDOT_COUNTRY), or an account.json next to this file. Never commit either."""
    saved = {}
    file = Path(__file__).with_name("account.json")
    if file.is_file():
        try:
            saved = json.loads(file.read_text())
        except ValueError:
            saved = {}
    email = os.getenv("AIDOT_EMAIL") or saved.get("email")
    password = os.getenv("AIDOT_PASSWORD") or saved.get("password")
    if not email or not password:
        return None
    return {"email": email, "password": password,
            "country": (os.getenv("AIDOT_COUNTRY") or saved.get("country") or "US").upper()[:2]}


def web(seconds):
    """An HTTPS session that trusts certifi's certificate list. A fresh Python on macOS or Windows
    often has no usable system list, and every secure connection then fails with a certificate error."""
    import ssl

    import aiohttp

    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        context = ssl.create_default_context()
    return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=seconds),
                                 connector=aiohttp.TCPConnector(ssl=context))


async def fetch(username, password, country="US"):
    """Ask the AiDot cloud for the local credentials of every light on the account, and save them."""
    import aiohttp
    from aidot.client import AidotClient

    quiet()
    async with web(20) as session:
        said = []
        post = session.post

        async def listening(url, **options):
            # The library drops AiDot's own explanation ("password incorrect", "account locked"). Keep it.
            response = await post(url, **options)
            if response.status >= 400:
                try:
                    said.append(str((await response.json(content_type=None)).get("desc") or ""))
                except Exception:  # noqa: BLE001 - an unreadable body just means no explanation
                    pass
            return response

        session.post = listening
        client = AidotClient(session, country_code=country, username=username, password=password)
        try:
            try:
                account = await client.async_post_login()
            except Exception as problem:  # noqa: BLE001 - the vendor library raises many types
                reason = next((text for text in said if text), "") or type(problem).__name__
                raise PermissionError(f"AiDot refused the sign-in: {reason}") from None
            devices = []
            for house in await client.async_get_houses():
                for item in await client.async_get_devices(house["id"]):
                    if item.get("type") == "light" and item.get("password") and (item.get("aesKey") or [None])[0]:
                        devices.append({key: item[key] for key in (
                            "id", "name", "mac", "modelId", "password", "aesKey", "simpleVersion"
                        ) if key in item} | {"address": (item.get("properties") or {}).get("ipAddress")})
        finally:
            await client.async_close()
    if not devices:
        raise LookupError("Signed in, but this AiDot account has no light bulbs yet. "
                          "Pair them in the AiDot app with this account, then try again.")
    kept = []
    if FILE.is_file():  # finding bulbs again must not forget which ones were picked
        try:
            kept = json.loads(FILE.read_text()).get("use")
        except ValueError:
            kept = None
    devices.sort(key=natural)  # "2" before "10", so lamps come out in the order they are labelled
    config = {"user_id": account["id"], "devices": devices}
    if kept:
        config["use"] = [device["id"] for device in devices if device["id"] in kept]
    with os.fdopen(os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        json.dump(config, file, indent=2)
    return len(devices)


async def fetch_workshop(link, code):
    """Get every workshop bulb's local credentials from the host's server, with the kit code, and save them."""
    import aiohttp

    link = link.strip().rstrip("/")
    if "://" not in link:
        link = "https://" + link
    link = link.split("/host")[0].split("/lamp/")[0]
    async with web(20) as session:
        async with session.get(link + "/api/kit/lamps", params={"code": code.strip()}) as response:
            reply = await response.json(content_type=None)
            if response.status != 200:
                raise LookupError(reply.get("detail") if isinstance(reply, dict) and isinstance(reply.get("detail"), str)
                                  else "The workshop did not hand over the bulbs.")
    if not reply.get("devices"):
        raise LookupError("The workshop has no bulbs registered yet.")
    with os.fdopen(os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        json.dump({"user_id": reply["user_id"], "devices": reply["devices"],
                   "workshop": {"link": link, "code": code.strip()}}, file, indent=2)
    return len(reply["devices"])


def workshop():
    """The workshop website these bulbs are also registered on, if known: {"link", "code"}.
    From the kit-code sign-in, or from "workshop" and "code" in account.json."""
    for file in (FILE, Path(__file__).with_name("account.json")):
        try:
            saved = json.loads(file.read_text())
        except (OSError, ValueError):
            continue
        found = saved.get("workshop")
        if isinstance(found, dict) and found.get("link") and found.get("code"):
            return {"link": str(found["link"]).rstrip("/"), "code": str(found["code"])}
    return None


async def hold(ids):
    """Ask the workshop website to let go of these bulbs: a bulb takes one connection at a time.
    The website keeps off for about 15 seconds per request, so call this every few seconds.
    Returns the website's reply, or None when there is no workshop or it cannot be reached."""
    import aiohttp

    where = workshop()
    if not where or not ids:
        return None
    try:
        async with web(4) as session:
            async with session.post(where["link"] + "/api/kit/hold",
                                    json={"code": where["code"], "devices": list(ids)}) as response:
                reply = await response.json(content_type=None)
                return reply if response.status == 200 and isinstance(reply, dict) else None
    except Exception:  # noqa: BLE001 - the website being away must never stop the local lamp
        return None


async def login():
    username = input("AiDot account email: ").strip()
    password = getpass.getpass("AiDot password: ")
    country = input("Two-letter account country [US]: ").strip().upper() or "US"
    try:
        count = await fetch(username, password, country)
    except (PermissionError, LookupError) as problem:
        raise SystemExit(f"{problem} Check the email, password and country.") from None
    except Exception as problem:  # noqa: BLE001 - the vendor library raises many types
        raise SystemExit(f"AiDot login failed ({type(problem).__name__}).") from None
    print(f"Saved {count} light(s) to {FILE}. Keep this file private.")


NOTE = ""
SKIPPED = []  # names of the chosen bulbs that did not answer the last time open_lamps() ran


def note(text):
    """Show one line of live text on the studio page, e.g. note(f"volume {level:.2f}")."""
    global NOTE
    NOTE = str(text)[:200]


class SimLamp:
    """Stands in for a bulb when none is connected. The studio page draws it."""
    online = True
    address = "simulated"

    def __init__(self, name):
        self.name = name
        self.sent = None

    async def set(self, color="#ffffff", brightness=100):
        self.sent = (color, round(max(0, min(100, brightness))))

    async def off(self):
        await self.set(brightness=0)

    async def close(self):
        pass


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


class Lamp:
    def __init__(self, device, user_id):
        from aidot.device_client import DeviceClient

        quiet()
        harden()
        self.id = device["id"]
        self.name = device.get("name") or device["id"]
        self.address = device.get("address")
        self.sent = None
        self.wanted = None
        self.stamp = 0.0
        self.retry = 0.0
        # Empty properties stop the library from opening its own background connection.
        self.client = DeviceClient(
            {key: value for key, value in device.items() if key != "address"} | {"properties": {}},
            {"id": user_id}, None)

    @property
    def online(self):
        return self.client.connect_and_login

    async def connect(self):
        if self.online:
            return
        if not self.address:
            raise ConnectionError(f"No address for {self.name}. Is it on this Wi-Fi?")
        if self.client.writer:
            await self.client.reset()
        try:
            async with asyncio.timeout(3):
                await self.client.connect(self.address)
        finally:
            if not self.online:
                await self.client.reset()
        if not self.online:
            raise ConnectionError(f"{self.name} at {self.address} did not accept the connection.")

    async def set(self, color="#ffffff", brightness=100):
        """Set a hex color and a brightness from 0 (off) to 100. Reconnects if the bulb dropped."""
        from aidot.const import CONF_DIMMING, CONF_ON_OFF, CONF_RGBW

        brightness = round(max(0, min(100, brightness)))
        self.wanted = (color, brightness)  # what the studio page shows, even while the bulb is away
        if (color, brightness) == self.sent and self.online:
            return
        if not self.online:
            # A bulb that dropped off must not stop the behavior: skip it and try again every 2 seconds.
            if monotonic() < self.retry:
                return
            try:
                await self.connect()
            except (ConnectionError, OSError, TimeoutError):
                self.sent, self.retry = None, monotonic() + 2
                return
        await asyncio.sleep(max(0, self.stamp + MIN_INTERVAL - monotonic()))
        attributes = {CONF_ON_OFF: int(brightness > 0)}
        if brightness:
            attributes |= {CONF_RGBW: ctypes.c_int32(int(color[1:], 16) << 8).value, CONF_DIMMING: brightness}
        try:
            await self.client.send_dev_attr(attributes)
        except (ConnectionError, OSError, TimeoutError):
            self.sent, self.retry = None, monotonic() + 2
            return
        if not self.online:  # the library swallows a failed write and just marks the link down
            self.sent, self.retry = None, monotonic() + 2
            return
        self.sent, self.stamp = (color, brightness), monotonic()

    async def off(self):
        await self.set(brightness=0)

    async def close(self):
        await self.client.close()


async def discover(user_id, seconds=1.2):
    """Broadcast on the local network and return {device id: current IP address}."""
    from aidot.discover import BroadcastProtocol

    found = {}
    transport, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: BroadcastProtocol(lambda device_id, event: found.update({device_id: event["ipAddress"]}), user_id),
        local_addr=("0.0.0.0", 0), allow_broadcast=True)
    try:
        protocol.send_broadcast()
        await asyncio.sleep(seconds)
    finally:
        transport.close()
    return found


async def open_lamps():
    """Connect to the bulbs in lamps.json that answer: the chosen ones, or all of them if none
    were chosen. Returns a list of Lamp, in file order."""
    if not FILE.is_file():
        raise FileNotFoundError(f"{FILE.name} is missing. Run: python lamp.py login")
    config = json.loads(FILE.read_text())
    quiet()
    addresses = await discover(config["user_id"])
    lamps = []
    SKIPPED.clear()
    for device in config["devices"]:
        if "use" in config and device["id"] not in config["use"]:
            continue
        lamp = Lamp(device | {"address": addresses.get(device["id"]) or device.get("address")}, config["user_id"])
        try:
            await lamp.connect()
            lamps.append(lamp)
        except (ConnectionError, OSError, TimeoutError) as problem:
            SKIPPED.append(lamp.name)
            print(f"Skipping {lamp.name}: {problem or type(problem).__name__}", file=sys.stderr)
    return lamps


def choices():
    """Every light on the account: [{"id", "name", "chosen"}]. chosen is None until a choice is saved."""
    if not FILE.is_file():
        return []
    config = json.loads(FILE.read_text())
    return [{"id": device["id"], "name": device.get("name") or device["id"],
             "chosen": device["id"] in config["use"] if "use" in config else None}
            for device in config["devices"]]


def choose(ids):
    """Remember which lights are yours, so a shared account does not hand you everyone's bulbs."""
    config = json.loads(FILE.read_text())
    config["use"] = [device["id"] for device in config["devices"] if device["id"] in set(ids)]
    with os.fdopen(os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        json.dump(config, file, indent=2)


async def test():
    lamps = await open_lamps()
    print(f"{len(lamps)} lamp(s) online.")
    for lamp in lamps:
        print(f"  {lamp.name} at {lamp.address}")
        for color in ("#ff0000", "#00ff00", "#0000ff"):
            await lamp.set(color, 60)
            await asyncio.sleep(0.5)
        await lamp.off()
        await lamp.close()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command not in ("login", "test", "workshop") or (command == "workshop" and len(sys.argv) != 4):
        raise SystemExit(__doc__)
    try:
        if command == "workshop":
            print(f"Saved {asyncio.run(fetch_workshop(sys.argv[2], sys.argv[3]))} light(s) to {FILE}. Keep this file private.")
        else:
            asyncio.run(login() if command == "login" else test())
    except (FileNotFoundError, LookupError) as problem:
        raise SystemExit(str(problem)) from None
    except OSError as problem:
        raise SystemExit(f"Could not reach the workshop ({type(problem).__name__}). Check the link.") from None
