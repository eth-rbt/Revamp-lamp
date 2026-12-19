# Take your lamp home

You took a REVAMP lamp home from the workshop. Here's how to run it at home.
There are two steps: connect the bulb to your home Wi-Fi, then run the local
kit on your laptop. Your own coding agent writes the behaviors.

## 1. Connect the lamp to your home Wi-Fi

The bulb is a Linkind A19 RGB smart bulb. At the workshop it was paired to
the workshop's AiDot account and Wi-Fi; at home it needs yours.

1. Install the **AiDot** app on your phone and make your own account.
2. Screw the bulb into a lamp at home and turn it on.
3. Reset the bulb so it forgets the workshop: flick the lamp switch
   **on and off 6 times** (about half a second to a second and a half
   between flicks), then turn it on again. The bulb cycles through colors —
   that means it's in pairing mode.
4. In the AiDot app, add the bulb as a new device and connect it to your
   home Wi-Fi.
   - The bulb only supports **2.4 GHz** Wi-Fi. If your router has separate
     2.4 GHz and 5 GHz networks, pick the 2.4 GHz one.
   - Your laptop and the bulb must end up on the **same home network**.
     Guest networks often block devices from seeing each other — avoid them.
5. Check you can turn the bulb on and off and change its color from the
   AiDot app. If that works, the hard part is done.

## 2. Run the kit on your laptop

You need a laptop on the same Wi-Fi as the bulb, Python 3.11+, and a coding
agent (Claude Code, Codex, Cursor, or similar).

**Don't have a coding agent yet?** Pick one — any of them works, and each
needs its own subscription/account:

- **Claude Code** (terminal): on macOS/Linux/WSL run
  `curl -fsSL https://claude.ai/install.sh | bash`; on Windows PowerShell run
  `irm https://claude.ai/install.ps1 | iex`. Then start it with `claude`
  and sign in. Docs: https://code.claude.com/docs
- **Codex** (terminal): on macOS/Linux run
  `curl -fsSL https://chatgpt.com/codex/install.sh | sh`
  (or `npm install -g @openai/codex`). Then start it with `codex` and sign
  in with your ChatGPT account. Docs: https://developers.openai.com/codex
- **Cursor** (editor app): download it from https://cursor.com/download,
  install, sign in, and open the `kit` folder in it. The agent chat is
  built in.

Whichever you pick, the important part is the same: start the agent
*inside the `kit` folder* so it can read `AGENTS.md` and drive the bulb
on your home network. A cloud-only chat (a website with no access to your
laptop) can't reach the bulb.

1. Clone this repository and open a terminal in the `kit` folder:

   ```sh
   git clone https://github.com/eth-rbt/Revamp-lamp.git
   cd Revamp-lamp/kit
   ```

2. Start your coding agent in that folder and ask it to read `AGENTS.md`,
   set the kit up, and start the local studio.

3. Open the studio page it gives you: http://localhost:8765

4. On that page, use the **"Or sign in to AiDot"** form and sign in with
   the AiDot account you made in step 1. (Ignore the "Get the workshop's
   bulbs" form — that was for the workshop room.) This downloads your
   bulb's local keys so your laptop can drive it directly over your home
   network. After this one-time sign-in, no cloud sits between your laptop
   and the bulb.

5. Tell your agent what the lamp should do — "fade on when I clap",
   "turn warm when I'm reading", "pulse with the music". It edits
   `behavior.py`, the studio page shows the lamp, a description, and the
   code, and the real bulb follows.

Prefer doing it by hand? In the `kit` folder:
`pip install -r requirements.txt`, then `python studio.py`.
Add `--sim 3` to try things with simulated lamps and no bulb nearby.

## Troubleshooting

- **The bulb doesn't show up in the AiDot app / won't pair.** Reset it
  again (flick on/off 6 times, then on — look for the color cycle), make
  sure your phone is on your 2.4 GHz Wi-Fi, and keep the phone near the
  bulb while pairing.
- **Studio page says "No bulb answered."** Your laptop and the bulb are on
  different networks, a VPN is on, or your Wi-Fi isolates clients (common
  on guest networks). Put both on the same home network, turn the VPN off,
  and run `python lamp.py test` in the `kit` folder to see which bulbs
  respond.
- **AiDot sign-in fails in the studio.** Check the email, password, and
  the two-letter country of your AiDot account. Use the same account the
  bulb is paired to in the app.
- **Studio page says "Studio not running."** Start it again:
  `python studio.py` in the `kit` folder.
- **The bulb works in the app but not from the laptop.** The bulb takes
  one connection at a time. Close the AiDot app (or just wait a few
  seconds) and try again.

## Going further

`kit/AGENTS.md` explains how behaviors work and how to give the lamp
senses — microphone, camera, weather, stocks, and more. Your coding agent
reads it automatically; you can too.
