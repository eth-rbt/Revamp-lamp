"""Live data the sandboxed behaviors cannot fetch themselves: weather and stock quotes."""
import asyncio
import os
import re
from time import monotonic

import httpx2 as httpx

DEFAULT_PLACE = os.getenv("REVAMP_PLACE", "Boston")
SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,11}$")
_cache = {}
_locks = {}

# WMO weather interpretation codes, grouped into words a behavior can switch on.
CONDITIONS = (
    ((0, 1), "clear"), ((2, 3), "cloudy"), ((45, 48), "fog"),
    ((51, 67), "rain"), ((71, 77), "snow"), ((80, 82), "rain"),
    ((85, 86), "snow"), ((95, 99), "storm"),
)


def condition(code):
    return next((name for (low, high), name in CONDITIONS if low <= code <= high), "cloudy")


async def cached(key, seconds, load):
    hit = _cache.get(key)
    if hit and monotonic() - hit[0] < seconds:
        return hit[1]
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = _cache.get(key)
        if hit and monotonic() - hit[0] < seconds:
            return hit[1]
        try:
            value = await load()
        except Exception:
            if hit:  # serve stale data rather than blanking a running lamp
                return hit[1]
            raise
        _cache[key] = (monotonic(), value)
        if len(_cache) > 500:
            _cache.pop(next(iter(_cache)))
        return value


def client():
    return httpx.AsyncClient(timeout=8, headers={"User-Agent": "Mozilla/5.0 (workshop lamp server)"})


async def weather(place=""):
    place = (place or DEFAULT_PLACE).strip()[:80]

    async def load():
        async with client() as http:
            found = (await http.get("https://geocoding-api.open-meteo.com/v1/search", params={
                "name": place.split(",")[0].strip(), "count": 1, "language": "en",
            })).json().get("results")
            if not found:
                raise LookupError(f"Could not find a place called “{place}”.")
            spot = found[0]
            report = (await http.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": spot["latitude"], "longitude": spot["longitude"],
                "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto", "forecast_days": 1,
            })).json()
        now, day = report["current"], report["daily"]
        celsius = now["temperature_2m"]
        return {
            "place": spot["name"], "tempC": round(celsius, 1), "tempF": round(celsius * 9 / 5 + 32, 1),
            "condition": condition(now["weather_code"]),
            "rainChance": day["precipitation_probability_max"][0] or 0,
            "windKph": round(now["wind_speed_10m"], 1), "isDay": bool(now["is_day"]),
            "highC": day["temperature_2m_max"][0], "lowC": day["temperature_2m_min"][0],
        }

    return await cached(("weather", place.lower()), 600, load)


async def quote(http, symbol):
    try:
        meta = (await http.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"range": "1d", "interval": "1d"},
        )).json()["chart"]["result"][0]["meta"]
        price, previous = meta["regularMarketPrice"], meta.get("chartPreviousClose") or meta["previousClose"]
    except Exception:
        # Stooq has no previous close, so the move is measured from the day's open.
        row = (await http.get("https://stooq.com/q/l/", params={
            "s": symbol.lower() + ".us", "f": "sd2t2ohlcv", "h": "", "e": "csv",
        })).text.strip().splitlines()[1].split(",")
        previous, price = float(row[3]), float(row[6])
    change = (price - previous) / previous * 100
    return {"price": round(price, 2), "changePercent": round(change, 2), "up": change >= 0}


async def stocks(symbols):
    symbols = [s for s in dict.fromkeys(s.strip().upper() for s in symbols) if SYMBOL.match(s)][:8]
    if not symbols:
        raise LookupError("Name at least one ticker, such as AAPL.")

    async def one(symbol):
        async def load():
            async with client() as http:
                return await quote(http, symbol)
        try:
            return symbol, await cached(("stock", symbol), 60, load)
        except Exception:
            return symbol, None

    return {symbol: value for symbol, value in await asyncio.gather(*map(one, symbols)) if value}
