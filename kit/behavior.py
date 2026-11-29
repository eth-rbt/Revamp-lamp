"""The lamp breathes a warm light, slowly brighter and dimmer. Tell your agent what it should do instead."""
import asyncio
import math

TITLE = "Warm breath"

COLOR = "#ffaa42"
SECONDS_PER_BREATH = 4
DIMMEST, BRIGHTEST = 10, 90


async def run(lamps):
    clock = asyncio.get_running_loop().time
    start = clock()
    while True:
        wave = 0.5 - 0.5 * math.cos(2 * math.pi * (clock() - start) / SECONDS_PER_BREATH)
        for lamp in lamps:
            await lamp.set(COLOR, DIMMEST + (BRIGHTEST - DIMMEST) * wave)
        await asyncio.sleep(0.04)
