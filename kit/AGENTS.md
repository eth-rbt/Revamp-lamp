# Lamp kit: instructions for a coding agent

You are helping someone make a smart light bulb react to the world. This folder is everything you need. Ignore the rest of the repository: it is a workshop website, and the person has chosen to work here, on their own laptop, instead.

## What the hardware is

- A Linkind A19 RGB Wi-Fi bulb (one or several), paired to an AiDot account. AiDot is the vendor's phone app and cloud.
- After a one-time sign-in, the bulb is driven directly over the local network (TCP port 10000). No cloud and no website sit in between.
- The program must run on a computer on the same Wi-Fi as the bulb. A cloud sandbox cannot reach it.

## Setup

```sh
python -m venv .venv && source .venv/bin/activate   # Python 3.11+; on Windows: .venv\Scripts\activate
pip install -r requirements.txt
python studio.py        # leave it running in the background
```

Then give the person the link: http://localhost:8765. That page is the local studio. It shows:

1. the lamps, live (simulated ones until real bulbs are connected),
2. the title and plain-language description of the current behavior,
3. the code of `behavior.py`, read only.

The page has no prompt box. The person talks to you, in this chat, and watches the page.

**Connecting real bulbs.** While no bulbs are connected, the page shows a "Get the workshop's bulbs" form. The person enters the workshop link and the kit code, both shown by the host; the studio fetches every workshop bulb's local keys from the host's server into `lamps.json` (`python lamp.py workshop LINK CODE` does the same). The file holds every lamp in the room, up to 16, named "Lamp 3 · …" after the number on each station, so the page then asks "Which lamp is yours?" and only the ticked lamps are used. Someone with their own bulbs at home can use the "Or sign in to AiDot" form instead (`python lamp.py login`). Never ask for the kit code or an AiDot password in chat, and never print, commit or paste `lamps.json`. `python lamp.py test` flashes every chosen bulb.

`python studio.py --sim 3` runs with three simulated lamps, for trying ideas with no bulb nearby.

**Sharing a bulb with the workshop website.** A bulb takes one connection at a time. When the bulbs came from the workshop link and kit code, the studio tells the website to let go of the chosen lamps and keeps asking every few seconds; the website takes them back about 15 seconds after the studio stops. If the page says a lamp "is in use on the workshop website", someone is using it there and it will flicker until they leave.

## The loop

1. The person says what the lamp should do.
2. You edit `behavior.py`. The studio notices the save and restarts the behavior within a second. Do not restart the studio.
3. You tell them, in one sentence, what to do to see it work.

If the page shows an error, it is the last error from `behavior.py` with its line number. Fix the file. You can read the same state from `curl -s localhost:8765/state`.

## behavior.py

```python
"""Clap once to switch the lamp on, clap again to switch it off."""   # shown on the page; say what to DO
import asyncio
from lamp import note

TITLE = "Clap switch"       # 2-5 words, shown as the page heading

COLOR = "#ffaa42"           # numbers and colors worth tuning go here, named

async def run(lamps):       # lamps: list of connected lamps, left to right
    while True:
        for lamp in lamps:
            await lamp.set(COLOR, 80)      # hex color, brightness 0-100 (0 is off)
        note("waiting for a clap")         # one line of live text under the lamps
        await asyncio.sleep(0.04)
```

- `await lamp.set(color, brightness)` reconnects on its own and never sends more than about 25 updates a second, so calling it in a loop is fine. Also `await lamp.off()`, `lamp.name`, `lamp.online`.
- `run` must be `async` and should loop forever. The studio cancels it on every save and turns the lamps off, so release microphones, cameras and threads in a `try/finally`.
- Never block the event loop: put audio capture, camera reads and model calls in `asyncio.to_thread(...)` or a background task, and keep `await asyncio.sleep(...)` in the loop. A blocked loop freezes the page.
- Keep the first line of the file (the description) true every time you change the behavior. It is how the person knows what to try.
- Use `note(...)` to show what the lamp is sensing (volume, the last words heard, what the camera saw). It makes tuning much easier.
- Smooth changes look better than jumps: ease brightness toward its target a little each frame.
- Helper modules can sit next to `behavior.py`. Read `lamp.py` and `studio.py` before changing them; they are short.

## Giving the lamp senses

The bulb only takes a color and a brightness. Anything that can become those two numbers can drive it. Add packages to `requirements.txt` and install them as you need them. Common routes:

| Input | Easy way to start |
| --- | --- |
| Microphone loudness, claps, beat | `sounddevice` + `numpy`: read short blocks, take the RMS |
| Spoken words, offline | `faster-whisper` or `vosk` on microphone audio |
| Voice conversation | A realtime speech model API over a websocket; map its events to light |
| Hands, face, body | `mediapipe` + `opencv-python` on the webcam |
| "What is the person doing?" | Send a small webcam frame every few seconds to a vision model, such as the Claude API |
| Music | Audio loopback into the loudness route, or the player's own API |
| Weather, stocks, calendars, anything online | `httpx` against a public API, polled every minute or so |
| Phone control | Add a route to `studio.py` that sets a variable the behavior reads |

Model API keys go in environment variables, never in files that get committed. Microphone and camera access need the operating system's permission for the terminal app; tell the person when that prompt is coming, and that they may have to restart the terminal after granting it.

## When something does not work

- Page says "No bulb answered": the laptop and the bulbs are on different networks, a VPN is on, or the Wi-Fi isolates clients. `python lamp.py test` shows which bulbs respond.
- Sign-in fails: check the email, the password and the two-letter country of the account.
- Page says "Studio not running": start `python studio.py` again.
