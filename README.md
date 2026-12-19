# REVAMP Lamp

**Took a lamp home from the workshop? Start with [TAKE_HOME.md](TAKE_HOME.md)** — how to connect the bulb to your home Wi-Fi and run it from your laptop. The rest of this README is for running the workshop itself.

REVAMP Lamp is a creative technology workshop for turning movement, sound and live data into light. Up to sixteen participants can each use a phone or laptop to control an assigned lamp, or a row of lamps. They type what the lamp should do, an AI model writes a few lines of JavaScript while they watch, and the lamp starts responding right away. The code stays editable.

## Run the simulator

Use Python 3.12+, Node.js 20+, npm, and a shell with Bash and curl. Run these commands from the repository root on the host laptop. On Windows, use a native Python process for physical bulb discovery, since WSL networking may interfere with LAN broadcasts. The asset script can run in Git Bash.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build:runtime
./scripts/fetch-vision.sh
# Optional brand fonts (not in the repo; the UI falls back to Helvetica without them):
# copy PPNeueMontreal-{Regular,Medium}.ttf and PPNeueMontrealMono-{Regular,Medium}.otf into web/vendor/fonts/
cp .env.example .env   # then add ANTHROPIC_API_KEY (and optionally OPENAI_API_KEY)
python -m uvicorn revamp.app:app --env-file .env --host 127.0.0.1 --port 8000 --ws-max-size 4096
```

The initial asset setup downloads JavaScript, WebAssembly and model files. The workshop serves them from the host laptop. Once the files are installed, camera tracking, behavior execution, and simulated lamp control run without Internet access. Writing behaviors from a prompt, weather, stock prices and browser speech recognition need the Internet; without it, prompts fall back to a small set of offline templates. The vision asset step can be skipped for pointer-only practice.

1. Open `http://localhost:8000` for practice. Type a request or pick one under **Try**, then select **Pointer input** and move your pointer in the view to stand in for a hand.
2. Open `http://localhost:8000/host` and enter the host key printed in the terminal.
3. All sixteen simulator slots are pre-registered. Select **Test light** on a lamp, enter a participant name, and select **Assign & share**. To give one person several lamps, choose a row (for example “Row of 5: lamps 1–5”) before sharing; one link then drives the whole row.
4. Open the invitation link in another tab to exercise the full flow on the same laptop. To scan from a phone, configure trusted LAN HTTPS first.
5. In a participant tab, enable the camera or pointer input. Select **Calibrate region** and drag a rectangle to change the active area. If the camera is denied or unavailable, pointer input remains available.
6. Load a starter or generate a behavior from a prompt. Select **Run** to apply the current editor contents. **Stop** turns off the assigned lamp, **Undo** restores the last edit, and **Reset** reloads the hand-proximity starter and restores the default region.
7. Participants who want more than the site offers can open **Run it locally** (`/local`). It walks them through cloning the repository, starting their own coding agent in the [`kit`](kit) folder, and pasting one prompt. The kit drives the bulbs straight from their laptop, shows a local page with the lamps, a description of the behavior and its code, and explains how to add sound, voice, camera and other models. They need the AiDot login, which the page does not show. A bulb takes one connection at a time, so while a participant's local studio is driving a lamp the server lets go of it (the host dashboard shows **In local use**) and takes it back about 15 seconds after the studio stops.

## Configure trusted LAN HTTPS

Phones need a browser-trusted HTTPS origin to use the camera and a routable host address to reach the playground.

Quickest route: `brew install cloudflared`, then `./scripts/share.sh`. It opens a temporary public HTTPS link (a Cloudflare quick tunnel), starts the server with that link as its origin, and prints the participant and host addresses. The link changes on every start and anyone who has it can reach the server. For a LAN-only setup with your own domain, follow the steps below instead.

1. Reserve a LAN IP for the host laptop, for example `192.168.1.20`. Connect it, the bulbs, and participants to a workshop network that permits local client traffic. Join 2.4 GHz-compatible Wi-Fi when provisioning bulbs that require it.
2. Use a public DNS zone you control, such as `example.com`. Configure your LAN resolver to resolve `lamp.example.com` to the host’s reserved LAN IP and ensure participant devices use that resolver. Check for Secure DNS, VPNs, Private Relay, guest isolation and DNS rebinding protection if phones resolve or route differently. Public DNS must be able to publish the ACME challenge TXT record. The host need only be reachable from the workshop network.
3. Install Caddy with the Cloudflare DNS provider. The included Caddyfile uses Cloudflare. If your zone uses another provider, build with its Caddy DNS module and change the `tls` block. [Cloudflare DNS module](https://github.com/caddy-dns/cloudflare)

   ```sh
   xcaddy build --with github.com/caddy-dns/cloudflare
   ./caddy list-modules | rg dns.providers.cloudflare
   ```

4. Copy `.env.example` to `.env`, restrict the file to your account, and edit it. Set `REVAMP_DOMAIN=lamp.example.com`, `REVAMP_ORIGIN=https://lamp.example.com`, and a long `REVAMP_HOST_KEY` generated with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Put a Cloudflare API token scoped to the zone in `CLOUDFLARE_API_TOKEN`, with Zone Read and DNS Edit permissions. Keep the token and Caddy's certificate storage private.
5. In one terminal, start FastAPI with the configured origin. Run one Uvicorn worker so the in-memory session and exclusive bulb assignments are shared.

   ```sh
   source .venv/bin/activate
   python -m uvicorn revamp.app:app --env-file .env --host 127.0.0.1 --port 8000 --ws-max-size 4096
   ```

6. In another terminal, load the same variables and start Caddy. On systems that restrict port 443 to privileged services, use the OS Caddy service with its environment file or grant the Caddy binary permission to bind that port.

   ```sh
   set -a
   source ./.env
   set +a
   ./caddy validate --config Caddyfile
   ./caddy run --config Caddyfile
   ```

7. Allow inbound TCP 443 on the host firewall for the workshop network. DNS-01 enrollment and renewal require outbound Internet access to the DNS API and certificate authority. The app itself does not require WAN access after enrollment and provisioning. From a phone on the workshop Wi-Fi, open `https://lamp.example.com`, verify certificate trust, join a real invitation, and grant camera permission.

Keep the host key private. Use **Start new session** to invalidate every invitation and disconnect participants. **Release** does the same for one lamp. A server restart expires invitations and leaves bulb registrations on disk. A QR is a bearer credential for one lamp until its assignment ends, and the server accepts one active participant connection per lamp.

## Switch to AiDot lamps

### Verify the model and provision once

Use Linkind A19 RGB bulbs that the AiDot account exposes through its Wi-Fi LAN protocol. A19 is the bulb shape. Confirm the SKU and firmware with a single known-good bulb before equipping all sixteen stations. AiDot ecosystem branding or Matter support alone does not establish compatibility with the vendor TCP protocol.

The [AiDot-maintained python-AiDot library](https://github.com/AiDot-Development-Team/python-AiDot/tree/0df6e4df1153e88241e505235b5d0cbe99dc64db) is pinned to commit `0df6e4df1153e88241e505235b5d0cbe99dc64db` (0.3.59). Source review confirmed encrypted discovery broadcasts to UDP 6666 and authenticated persistent TCP on port 10000. The automated protocol test installs the pinned package and verifies encrypted login, RGB/dimming, and power control against a local TCP stand-in. It establishes adapter compatibility with the library. In-field compatibility depends on the actual hardware and firmware.

1. Pair bulbs to the AiDot account in the vendor app and verify each is working there. Use the owning account.
2. Install the optional dependencies and run provisioning. This step makes outbound requests to AiDot to retrieve LAN credentials. The account password is entered interactively. The resulting file contains the local account ID, lamp credentials and minimal metadata.

   ```sh
   python -m pip install -r requirements-aidot.txt
   python -m revamp.provision
   ```

   If you configured a custom `REVAMP_DATA`, export the same value for provisioning and workshop runtime. Default storage is `.revamp/aidot.json` with an owner-only file mode on POSIX. Review inherited permissions when using an existing directory or Windows.

3. Set `REVAMP_BACKEND=aidot` in `.env` and restart FastAPI. To skip step 2 and pick up newly paired bulbs without a restart, also set `AIDOT_EMAIL` and `AIDOT_PASSWORD` (and `AIDOT_COUNTRY` if not US) in `.env`: **Find my lightbulbs** and **Register all bulbs** then sign in to AiDot themselves each time.
4. In the host dashboard select **Register all bulbs**. Every bulb that answers goes into lamps 1 to 16 in name order (Bulb 2 before Bulb 10), and bulbs that did not answer are listed. To place one bulb by hand, select **Find my lightbulbs**, choose a provisioned bulb and a slot, then register it. Discovery refreshes known devices using UDP broadcast when the laptop and bulbs share a broadcast domain. If a device does not answer, use its current LAN IPv4 from the router's lease table. Reserve a DHCP address per bulb to avoid needing to update the slot.
5. Confirm **Online**, use **Test light** and **Turn off**, then label the physical station. Repeat for all sixteen bulbs and run the workshop rehearsal below.
6. To skip handing out sixteen QR codes, select **Let people pick their lamp**. The playground page then shows a **Choose your lamp** list, and a participant takes any free lamp by its number. A lamp picked this way is free again when that person leaves; **Release** still ends any assignment.
7. People who run the kit on their own laptop (see **Run it locally**) need the bulbs' local keys. The dashboard shows a **kit code**; they type it with the workshop link into their local studio page, which downloads all registered bulbs as `lamps.json`, named by lamp number. **Download lamps.json** gives the host the same file to hand over directly. The code and the file let anyone on the workshop Wi-Fi drive the bulbs, so share them only with participants. The code is stored in the data directory and stays the same across restarts.

The server imports only the LAN discovery and device client at runtime. A registered device keeps its TCP connection open and retries when offline. Each lamp has an independent, bounded queue containing only its newest pending value. An in-flight write can finish before the latest value dispatches. Each bulb is capped at approximately 25 writes per second. Hand, body, face and object tracking run in the participant browser, and those camera pixels and landmarks stay there. The one exception is a behavior that uses `scene`: while it runs, the page sends a small JPEG snapshot (256 pixels wide) to FastAPI every couple of seconds, and the server forwards it to the model provider to recognise what the person is doing. The page says so next to the lamps whenever such a behavior is loaded. Validated color and brightness commands also reach FastAPI, along with the text of each request for a behavior and the code being edited, which the server forwards to the model provider.

## Write a behavior

Participants describe the behavior in their own words. The server sends the request to Claude (`REVAMP_MODEL`, default `claude-sonnet-5-5`), falls back to OpenAI if a key is set and Claude fails, and falls back again to offline phrase templates. Code streams into the editor and runs when it is complete, typically in 2 to 5 seconds. A follow-up request such as “make it purple” edits the current code. If a behavior throws, **Fix with AI** sends the error back to the model. Each device may generate 6 times in a burst, then once every 5 seconds.

Prompts that were rehearsed end to end:

- “When I move my hand closer to the camera, the lamp slowly turns on, and slowly turns off when I pull away”
- “There are 5 lamps in a row. Hovering my hand over a lamp decides which one turns on and off”
- “When you see me dancing, applaud me with the lamp”
- “When you hear me say lamp on, light up. Turn off when I say lamp off”
- “Show me the stocks of today” and “Show me the weather of today”
- “When I look at the lamp it turns on, and off when I look away”
- “Turn on a warm light when I'm reading a book”

Every behavior starts with a `config` that says what it uses. The page reads it to show what the behavior needs (camera, microphone, weather, stocks, number of lamps), asks for the matching permission, and loads the data.

```js
// Move your hand closer to fade the lamp on.
const config = { title: "Reach to glow", lamps: 1, uses: ["hand"] };

function behavior(input) {
  const target = input.handPresent ? input.proximity * 100 : 0;
  return { color: "#ffaa42", brightness: smooth("glow", target, 1.5) };
}
```

`uses` may list `hand`, `body`, `face`, `objects`, `scene`, `sound`, `speech`, `weather` and `stocks`. Add `weather: "Tokyo"` or `stocks: ["AAPL", "NVDA"]` to choose the place or tickers, and `watch: ["reading a book"]` to name up to six activities for `scene`. `behavior` runs about 30 times a second and returns one `{color, brightness}` for every lamp, or a list with one entry per lamp from left to right. Top-level `let` variables keep their value between calls.

| Input | Meaning |
| --- | --- |
| `handPresent`, `posePresent` | A hand or both shoulders are detected |
| `handInRegion`, `poseInRegion` | Tracked hand or midpoint between shoulders inside the drawn rectangle |
| `x`, `y` | Mirrored, normalized position from 0 to 1 |
| `proximity` | Approximate distance inferred from apparent hand size, from 0 to 1 |
| `pinch` | Thumb-to-index distance relative to palm size, from 0 to 1 |
| `motion` | Position change over time, normalized from 0 to 1 |
| `gesture` | MediaPipe gesture name such as `Open_Palm`, `Closed_Fist`, or `None` |
| `dance` | Sustained whole-body movement over the last second or two, from 0 to 1 |
| `nearLamp` | Index of the lamp the hand is at, or -1. Uses the located lamp positions, or equal slices of the view before lamps are located |
| `lampSpots` | Per lamp, `{x, y}` in the view once located, else `null` |
| `facePresent`, `faceX`, `faceY` | A face is detected, and where (`face`) |
| `headYaw`, `headPitch`, `eyesClosed` | Head turn from -1 (left of the view) to 1, head tilt from -1 (up) to 1 (down), and both eyes shut |
| `lookingAt` | Index of the lamp the head points at, or -1. Before lamps are located, facing the camera counts as lamp 0 |
| `objects` | Names of recognised everyday objects such as `book`, `cell phone`, `cup` or `laptop` (`objects`). Use `sees("book")` |
| `scene` | A short sentence from the vision model about what the person is doing (`scene`). Use `doing("reading a book")` with the same phrase in `watch` |
| `volume`, `clap` | Microphone loudness from 0 to 1, and a short pulse after a sharp sound |
| `speech` | The most recent words heard. Use `heard("phrase")` to test for one |
| `weather` | `{place, tempC, tempF, condition, rainChance, windKph, isDay, highC, lowC}` or `null` while loading |
| `stocks` | Per ticker `{price, changePercent, up}`, measured from the previous close |
| `time`, `dt`, `lamps` | Seconds since start, seconds since the last call, lamps in the row |

Helpers: `mix(a, b, t)`, `hsl(h, s, l)`, `clamp`, `lerp`, `smooth(name, target, seconds)` for gradual changes, `pulse(hz)`, `heard(phrase, seconds)`, `sees(thing, seconds)` and `doing(activity, seconds)`.

### Lamps, looking and activities

**Find lamps** teaches the camera where each lamp is. With real lamps in view it switches them on and off one at a time and marks the spot that brightens, and it asks the person to look at each lamp while it blinks so it can remember that head direction. Lamps it cannot see, and the on-screen lamps in practice mode, are placed by tapping the view. Run it again whenever the camera or a lamp moves. Located lamps replace the equal slices of the view for `nearLamp`.

`lookingAt` follows the head, not the eyes. It separates "facing lamp 2" from "facing away" but not two lamps that sit close together.

`objects` uses MediaPipe's EfficientDet-Lite0 detector with the 80 COCO categories. It is instant and offline but only knows that list, and small or partly hidden objects are missed. `scene` asks the model (`REVAMP_VISION_MODEL`, default `REVAMP_MODEL`) about a snapshot roughly every 2 seconds, without a thinking pass on Sonnet 5.5 and Haiku, so it understands any activity but lags by roughly 2 to 4 seconds and needs `ANTHROPIC_API_KEY` and the Internet. Each device may send four snapshots in a burst, then one every second. A spinner covers the camera view while a tracking model loads. The face and object models load only when a behavior uses them, and hand or body tracking pauses while they run unless the behavior uses those too.

**Hold to look at the lamp** and **Type what the camera should see** stand in for a face, an object and an activity on devices without a usable camera.

Weather comes from Open-Meteo and stock prices from Yahoo Finance (Stooq as backup), fetched by the host laptop and cached, because behaviors themselves have no network access. Speech uses the browser's own recognition, which in Chrome sends audio to Google; a text box under the lamps lets anyone type a phrase instead. **Pointer input**, **Hold to dance** and **Clap** stand in for a hand, a dancing body and a clap on devices without a usable camera or microphone.

**Run** evaluates code in a disposable QuickJS WASM runtime inside a Worker and opaque iframe. The runtime exposes no DOM, camera, storage, network, or credentials. It has a memory limit, a stack limit and a per-evaluation deadline. The browser caps runtime requests to one in flight and the app validates the result again before sending it. Host authorization and per-lamp invitations are enforced separately on the server. Use a trusted workshop network and avoid sharing the host key.

## Tests and workshop rehearsal

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
python -m playwright install chromium webkit
python scripts/smoke-browser.py chromium
python scripts/smoke-browser.py webkit
python scripts/eval-prompts.py   # live: types the rehearsed prompts into the page and checks the lamps
```

The optional AiDot test runs when `requirements-aidot.txt` is installed. The Chromium smoke test uses a fake camera to exercise MediaPipe model initialization when assets are present. The WebKit smoke test exercises the pointer and editor flow. Desktop browser emulation and WebKit do not reproduce mobile camera hardware or iOS Safari’s permission handling. On Linux, install browser system dependencies first or use an existing Chromium with `CHROMIUM_EXECUTABLE=/path/to/chromium`.

The target is sub-100 ms from movement to visible bulb response. Browser **feedback** measures the local input sample to the server’s dispatch receipt, including tracking computation after sampling and the return trip. Host **dispatch** measures server queue time through completion of the adapter write. Neither metric observes camera capture delay or the first visible bulb change. AiDot dispatch means completion of the host TCP write path. Firmware might apply a transition or throttle updates. Simulation adds an 8 ms artificial write delay.

Before the workshop, verify these on the actual hardware:

- Confirm SKU, firmware, vendor account provisioning, discovered or manually entered LAN IP, and trusted HTTPS on one iPhone in Safari and one Android phone in Chrome. Permit camera use in the browser rather than a QR scanner’s embedded web view.
- Verify the colors and dimming, including power-off and recovery after cycling a bulb, ending a session, disconnecting a participant, and leaving the tab.
- Run all sixteen phones together on the intended network. Check for client isolation, roaming, local DNS issues, and a fallback to pointer input on slower phones. Verify the workflow after WAN disconnection with the certificate already issued.
- Record a real hand movement and bulb together using an external high-frame-rate camera. Count frames between stimulus and first visible response over repeated trials with all sixteen stations active. Report median and 95th percentile. This is the measurement that verifies the physical latency target.

## Local data

| Setting | Default | Purpose |
| --- | --- | --- |
| `REVAMP_BACKEND` | `sim` | Use `aidot` for physical bulbs |
| `REVAMP_ORIGIN` | `http://localhost:8000` | Exact browser origin for QR links and WebSocket checks |
| `REVAMP_DATA` | `.revamp` | Registry and optional AiDot credentials |
| `REVAMP_HOST_KEY` | Random each startup | Host dashboard key |
| `REVAMP_DOMAIN` | Unset | Caddy DNS hostname |
| `CLOUDFLARE_API_TOKEN` | Unset | Caddy DNS-01 credential |
| `ANTHROPIC_API_KEY` | Unset | Writes behaviors from prompts |
| `OPENAI_API_KEY` | Unset | Optional backup writer |
| `REVAMP_MODEL` | `claude-sonnet-5-5` | Claude model; `claude-haiku-5-5` is faster, `claude-opus-5-5` slower |
| `REVAMP_VISION_MODEL` | `REVAMP_MODEL` | Claude model that reads camera snapshots for `scene` behaviors |
| `REVAMP_PLACE` | `Boston` | Weather location when a request names none |

Keep `.env`, the entire data directory, and Caddy private keys out of Git and shared screenshots. The server stores bulb-to-slot mappings on disk. Participant names and invitation tokens live in memory during the session. Camera frames are never recorded by the app.
