# REVAMP Lamp

REVAMP Lamp is a creative technology workshop for turning movement into light. Eight participants can each use a phone or laptop to control an assigned lamp. They can start from an example, describe a behavior in plain language, or experiment directly with a few lines of JavaScript.

## Run the simulator

Use Python 3.12+, Node.js 20+, npm, and a shell with Bash and curl. Run these commands from the repository root on the host laptop. On Windows, use a native Python process for physical bulb discovery, since WSL networking may interfere with LAN broadcasts. The asset script can run in Git Bash.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build:runtime
./scripts/fetch-vision.sh
python -m uvicorn revamp.app:app --host 127.0.0.1 --port 8000 --ws-max-size 4096
```

The initial asset setup downloads JavaScript, WebAssembly and model files. The workshop serves them from the host laptop. Once the files are installed, camera tracking, prompt generation, behavior execution, and simulated lamp control run without Internet access. The vision asset step can be skipped for pointer-only practice.

1. Open `http://localhost:8000` for practice. Select **Pointer input**, then **Run**, and move your pointer within the dashed rectangle.
2. Open `http://localhost:8000/host` and enter the host key printed in the terminal.
3. All eight simulator slots are pre-registered. Select **Test light** on a lamp, enter a participant name, and select **Assign & share**.
4. Open the invitation link in another tab to exercise the full flow on the same laptop. To scan from a phone, configure trusted LAN HTTPS first.
5. In a participant tab, enable the camera or pointer input. Select **Calibrate region** and drag a rectangle to change the active area. If the camera is denied or unavailable, pointer input remains available.
6. Load a starter or generate a behavior from a prompt. Select **Run** to apply the current editor contents. **Stop** turns off the assigned lamp, **Undo** restores the last edit, and **Reset** reloads the hand-proximity starter and restores the default region.

## Configure trusted LAN HTTPS

Phones need a browser-trusted HTTPS origin to use the camera and a routable host address to reach the playground.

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

Use Linkind A19 RGB bulbs that the AiDot account exposes through its Wi-Fi LAN protocol. A19 is the bulb shape. Confirm the SKU and firmware with a single known-good bulb before equipping all eight stations. AiDot ecosystem branding or Matter support alone does not establish compatibility with the vendor TCP protocol.

The [AiDot-maintained python-AiDot library](https://github.com/AiDot-Development-Team/python-AiDot/tree/0df6e4df1153e88241e505235b5d0cbe99dc64db) is pinned to commit `0df6e4df1153e88241e505235b5d0cbe99dc64db` (0.3.59). Source review confirmed encrypted discovery broadcasts to UDP 6666 and authenticated persistent TCP on port 10000. The automated protocol test installs the pinned package and verifies encrypted login, RGB/dimming, and power control against a local TCP stand-in. It establishes adapter compatibility with the library. In-field compatibility depends on the actual hardware and firmware.

1. Pair bulbs to the AiDot account in the vendor app and verify each is working there. Use the owning account.
2. Install the optional dependencies and run provisioning. This step makes outbound requests to AiDot to retrieve LAN credentials. The account password is entered interactively. The resulting file contains the local account ID, lamp credentials and minimal metadata.

   ```sh
   python -m pip install -r requirements-aidot.txt
   python -m revamp.provision
   ```

   If you configured a custom `REVAMP_DATA`, export the same value for provisioning and workshop runtime. Default storage is `.revamp/aidot.json` with an owner-only file mode on POSIX. Review inherited permissions when using an existing directory or Windows.

3. Set `REVAMP_BACKEND=aidot` in `.env` and restart FastAPI.
4. In the host dashboard select **Discover bulbs**. Choose a provisioned bulb and a slot, then register it. Discovery refreshes known devices using UDP broadcast when the laptop and bulbs share a broadcast domain. If a device does not answer, use its current LAN IPv4 from the router's lease table. Reserve a DHCP address per bulb to avoid needing to update the slot.
5. Confirm **Online**, use **Test light** and **Turn off**, then label the physical station. Repeat for all eight bulbs and run the workshop rehearsal below.

The server imports only the LAN discovery and device client at runtime. A registered device keeps its TCP connection open and retries when offline. Each lamp has an independent, bounded queue containing only its newest pending value. An in-flight write can finish before the latest value dispatches. Each bulb is capped at approximately 25 writes per second. Camera pixels and landmarks stay in the participant browser. Only validated color and brightness commands reach FastAPI.

## Write a behavior

The local generator recognizes LED colors or hex codes, brightness percentages, pinch, hand distance, movement, horizontal position, and a few named gestures such as open palm and closed fist. It is a deterministic phrase-to-template generator. Start with one interaction per prompt, for example:

- “Glow blue when I open my palm”
- “Blend blue and pink as I move”
- “Make the red light brighter when I pinch”
- “Glow amber at 45%”

The editable function receives a single input and returns a hex color and brightness from 0 to 100.

```js
function behavior(input) {
  const color = mix("#426dff", "#ff74bc", input.motion);
  return { color, brightness: input.handInRegion ? input.proximity * 100 : 0 };
}
```

| Input | Meaning |
| --- | --- |
| `handPresent`, `posePresent` | A hand or both shoulders are detected |
| `handInRegion`, `poseInRegion` | Tracked hand or midpoint between shoulders inside the drawn rectangle |
| `x`, `y` | Mirrored, normalized position from 0 to 1 |
| `proximity` | Approximate distance inferred from apparent hand size, from 0 to 1 |
| `pinch` | Thumb-to-index distance relative to palm size, from 0 to 1 |
| `motion` | Position change over time, normalized from 0 to 1 |
| `gesture` | MediaPipe gesture name such as `Open_Palm`, `Closed_Fist`, or `None` |

**Run** evaluates code in a disposable QuickJS WASM runtime inside a Worker and opaque iframe. The runtime exposes no DOM, camera, storage, network, or credentials. It has a memory limit, a stack limit and a per-evaluation deadline. The browser caps runtime requests to one in flight and the app validates the result again before sending it. Host authorization and per-lamp invitations are enforced separately on the server. Use a trusted workshop network and avoid sharing the host key.

## Tests and workshop rehearsal

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
python -m playwright install chromium webkit
python scripts/smoke-browser.py chromium
python scripts/smoke-browser.py webkit
```

The optional AiDot test runs when `requirements-aidot.txt` is installed. The Chromium smoke test uses a fake camera to exercise MediaPipe model initialization when assets are present. The WebKit smoke test exercises the pointer and editor flow. Desktop browser emulation and WebKit do not reproduce mobile camera hardware or iOS Safari’s permission handling. On Linux, install browser system dependencies first or use an existing Chromium with `CHROMIUM_EXECUTABLE=/path/to/chromium`.

The target is sub-100 ms from movement to visible bulb response. Browser **feedback** measures the local input sample to the server’s dispatch receipt, including tracking computation after sampling and the return trip. Host **dispatch** measures server queue time through completion of the adapter write. Neither metric observes camera capture delay or the first visible bulb change. AiDot dispatch means completion of the host TCP write path. Firmware might apply a transition or throttle updates. Simulation adds an 8 ms artificial write delay.

Before the workshop, verify these on the actual hardware:

- Confirm SKU, firmware, vendor account provisioning, discovered or manually entered LAN IP, and trusted HTTPS on one iPhone in Safari and one Android phone in Chrome. Permit camera use in the browser rather than a QR scanner’s embedded web view.
- Verify the colors and dimming, including power-off and recovery after cycling a bulb, ending a session, disconnecting a participant, and leaving the tab.
- Run all eight phones together on the intended network. Check for client isolation, roaming, local DNS issues, and a fallback to pointer input on slower phones. Verify the workflow after WAN disconnection with the certificate already issued.
- Record a real hand movement and bulb together using an external high-frame-rate camera. Count frames between stimulus and first visible response over repeated trials with all eight stations active. Report median and 95th percentile. This is the measurement that verifies the physical latency target.

## Local data

| Setting | Default | Purpose |
| --- | --- | --- |
| `REVAMP_BACKEND` | `sim` | Use `aidot` for physical bulbs |
| `REVAMP_ORIGIN` | `http://localhost:8000` | Exact browser origin for QR links and WebSocket checks |
| `REVAMP_DATA` | `.revamp` | Registry and optional AiDot credentials |
| `REVAMP_HOST_KEY` | Random each startup | Host dashboard key |
| `REVAMP_DOMAIN` | Unset | Caddy DNS hostname |
| `CLOUDFLARE_API_TOKEN` | Unset | Caddy DNS-01 credential |

Keep `.env`, the entire data directory, and Caddy private keys out of Git and shared screenshots. The server stores bulb-to-slot mappings on disk. Participant names and invitation tokens live in memory during the session. Camera frames are never recorded by the app.
