"""One-time AiDot account bootstrap. The workshop server never imports this module."""
import asyncio
import getpass
import os
from pathlib import Path

from .app import private_json
from .bulbs import silence_vendor_logs


async def fetch(username, password, country="US", directory=None):
    """Sign in to AiDot, save every owned light's LAN credentials, and return the saved record."""
    import aiohttp
    from aidot.client import AidotClient

    silence_vendor_logs()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        client = AidotClient(session, country_code=country, username=username, password=password)
        try:
            account = await client.async_post_login()
            devices = []
            for house in await client.async_get_houses():
                if house.get("isOwner") is False:
                    continue
                for item in await client.async_get_devices(house["id"]):
                    if item.get("type") == "light" and item.get("password") and (item.get("aesKey") or [None])[0]:
                        devices.append({key: item[key] for key in (
                            "id", "name", "mac", "modelId", "password", "aesKey", "simpleVersion"
                        ) if key in item} | {
                            "properties": {"ipAddress": (item.get("properties") or {}).get("ipAddress")}
                        })
            if not devices:
                raise LookupError("Signed in, but this AiDot account has no light bulbs yet. "
                                  "Pair them in the AiDot app with this account, then try again.")
            record = {"user_id": account["id"], "devices": devices}
            private_json(Path(directory or os.getenv("REVAMP_DATA", ".revamp")), "aidot.json", record)
            return record
        finally:
            await client.async_close()


async def provision():
    username = input("AiDot account email: ").strip()
    password = getpass.getpass("AiDot password: ")
    country = input("Two-letter AiDot account country [US]: ").strip().upper() or "US"
    try:
        record = await fetch(username, password, country)
    except LookupError as problem:
        raise SystemExit(str(problem)) from None
    print(f"Saved LAN credentials for {len(record['devices'])} lights in "
          f"{Path(os.getenv('REVAMP_DATA', '.revamp')) / 'aidot.json'}.")


if __name__ == "__main__":
    try:
        asyncio.run(provision())
    except Exception as exc:
        raise SystemExit(f"AiDot provisioning failed ({type(exc).__name__}).") from None
