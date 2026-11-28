"""One-time AiDot account bootstrap. The workshop server never imports this module."""
import asyncio
import getpass
import os
from pathlib import Path

from .app import private_json
from .bulbs import silence_vendor_logs


async def provision():
    import aiohttp
    from aidot.client import AidotClient

    silence_vendor_logs()
    username = input("AiDot account email: ").strip()
    password = getpass.getpass("AiDot password: ")
    country = input("Two-letter AiDot account country [US]: ").strip().upper() or "US"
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
                raise SystemExit("No owned lights with LAN credentials were returned.")
            path = Path(os.getenv("REVAMP_DATA", ".revamp"))
            private_json(path, "aidot.json", {"user_id": account["id"], "devices": devices})
            print(f"Saved LAN credentials for {len(devices)} lights in {path / 'aidot.json'}.")
        finally:
            await client.async_close()


if __name__ == "__main__":
    try:
        asyncio.run(provision())
    except Exception as exc:
        raise SystemExit(f"AiDot provisioning failed ({type(exc).__name__}).") from None
