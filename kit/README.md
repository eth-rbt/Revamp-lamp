# Lamp kit

Drive the workshop's light bulbs — or your own bulb at home — from your own laptop, with your own coding agent, without the workshop website. Taking a lamp home? See [TAKE_HOME.md](../TAKE_HOME.md) first for connecting the bulb to your home Wi-Fi and your own AiDot account.

1. Clone the repository and open a terminal in this `kit` folder, on a laptop that is on the same Wi-Fi as the bulb.
2. Start your coding agent here (Claude Code, Codex, Cursor or similar).
3. Ask it to read `AGENTS.md`, set the kit up and start the local studio. Then tell it what the lamp should do.

The studio is a page on your laptop (http://localhost:8765) that shows the lamps, a description of the current behavior and its code. Your agent edits `behavior.py`; the page follows.

By hand: `pip install -r requirements.txt`, then `python studio.py` (add `--sim 3` to try it with simulated lamps).
