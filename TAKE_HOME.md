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

You need a laptop on the same Wi-Fi as the bulb and Python 3.11+. The rest
happens in your laptop's **terminal** — the app where you type commands.
Here's the whole thing, step by step. (Already have a coding agent and know
your way around a terminal? Skip to step 2.3.)

### Step 2.1 — Open a terminal

- **Mac:** press `Cmd + Space`, type `Terminal`, press Enter.
- **Windows:** press the Windows key, type `PowerShell`, press Enter.
- **Linux:** press `Ctrl + Alt + T`.

A window opens with a blinking cursor. That's it — you type a command,
press Enter, and wait for it to finish before typing the next one.

### Step 2.2 — Install a coding agent (skip if you already have one)

Pick one — any of them works, and each needs its own subscription/account.
Copy-paste the line for your computer into the terminal and press Enter:

- **Claude Code** — Mac/Linux/WSL:

  ```sh
  curl -fsSL https://claude.ai/install.sh | bash
  ```

  Windows PowerShell:

  ```powershell
  irm https://claude.ai/install.ps1 | iex
  ```

  Docs: https://code.claude.com/docs

- **Codex** — Mac/Linux:

  ```sh
  curl -fsSL https://chatgpt.com/codex/install.sh | sh
  ```

  (or `npm install -g @openai/codex` anywhere with Node.js.)
  Docs: https://developers.openai.com/codex

- **Cursor** (an editor app instead of terminal): download it from
  https://cursor.com/download, install, and sign in. In step 2.4 you'll
  open the `kit` folder in Cursor and use its built-in agent chat instead
  of typing `claude`/`codex`.

When the install finishes, close the terminal window and open a fresh one
(same as step 2.1) so it picks up the new command.

### Step 2.3 — Download the kit and go into its folder

In the terminal, type these two lines, one at a time, pressing Enter after
each:

```sh
git clone https://github.com/eth-rbt/Revamp-lamp.git
cd Revamp-lamp/kit
```

The first line downloads this repository into a folder called
`Revamp-lamp`. The second line (`cd` = "change directory") moves your
terminal inside the `kit` folder. Everything from here happens in that
folder — that's how the agent finds `AGENTS.md` and can reach your bulb
on your home network. (A cloud-only chat — a website with no access to
your laptop — can't reach the bulb.)

No `git`? On Mac, running the command offers to install it; on Windows,
get it from https://git-scm.com/download/win. Or download the repo as a
ZIP from the GitHub page (green **Code** button → **Download ZIP**), unzip
it, and `cd` into its `kit` folder.

### Step 2.4 — Start the coding agent and start typing

Still in the terminal, in the `kit` folder, start your agent:

```sh
claude
```

(or `codex` if you installed Codex; or open the `kit` folder in Cursor.)

The first time, it asks you to sign in — follow its prompts (Claude
account for Claude Code, ChatGPT account for Codex). Then you're in a chat
with the agent, right in the terminal. Start by typing something like:

> Read AGENTS.md, set the kit up, and start the local studio.

The agent installs what it needs and starts the studio. It may ask your
permission before running commands — that's normal; approve the ones that
look like setup.

### Step 2.5 — Sign in to AiDot on the studio page

Open the studio page in your browser: http://localhost:8765

Use the **"Or sign in to AiDot"** form and sign in with the AiDot account
you made in step 1. (Ignore the "Get the workshop's bulbs" form — that was
for the workshop room.) This downloads your bulb's local keys so your
laptop can drive it directly over your home network. After this one-time
sign-in, no cloud sits between your laptop and the bulb.

### Step 2.6 — Tell it what the lamp should do

Back in the terminal chat, just describe the behavior — "fade on when I
clap", "turn warm when I'm reading", "pulse with the music". The agent
edits `behavior.py`, the studio page shows the lamp, a description, and
the code, and the real bulb follows. Keep typing to change it; that's the
whole loop.

Prefer doing it by hand, no agent? In the `kit` folder:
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
