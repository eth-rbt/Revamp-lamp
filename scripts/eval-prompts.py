"""Type the workshop's test prompts into the real page and check that the lamps respond.

Uses the live code writer, so it needs the keys in .env and Internet access:
    python scripts/eval-prompts.py [screenshot-directory]
"""
import os
import socket
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None


def lamps(page):
    return page.eval_on_selector_all("#lamps .bulb", "els => els.map(e => Number(e.dataset.brightness))")


def wait_for(page, check, seconds, what):
    limit = monotonic() + seconds
    seen = None
    while monotonic() < limit:
        seen = lamps(page)
        if check(seen):
            return seen
        sleep(.1)
    raise AssertionError(f"{what}; last lamp levels {seen}\n--- code ---\n{page.locator('#code').input_value()}")


def hover(page, x, y):
    box = page.locator("#view").bounding_box()
    page.mouse.move(box["x"] + box["width"] * x, box["y"] + box["height"] * y, steps=4)


def away(page):
    page.mouse.move(5, 5)


def reach(page):
    page.get_by_role("button", name="Pointer input").click()
    hover(page, .5, .5)
    hover(page, .5, .08)
    early = lamps(page)[0]
    full = wait_for(page, lambda l: l[0] >= 60, 6, "lamp did not come on when the hand got close")[0]
    assert early < full, f"lamp jumped on instead of fading ({early} then {full})"
    away(page)
    sleep(.25)
    assert lamps(page)[0] > 5, "lamp snapped off instead of fading"
    wait_for(page, lambda l: l[0] <= 5, 8, "lamp did not fade off after the hand left")


def five(page):
    expect(page.locator("#lamps .bulb")).to_have_count(5)
    page.get_by_role("button", name="Pointer input").click()
    for index in (2, 4, 0):
        hover(page, (index + .5) / 5, .5)
        others = lambda l: max(v for i, v in enumerate(l) if i != index)
        seen = wait_for(page, lambda l: l[index] >= 15 and l[index] > others(l) + 10,
                        5, f"lamp {index + 1} should respond to the hand over it")
        if seen[index] < 50:  # hover only highlights: a fist switches the lamp
            page.mouse.down()
            sleep(.3)
            page.mouse.up()
            wait_for(page, lambda l: l[index] >= 50, 4, f"a fist over lamp {index + 1} should switch it on")
            sleep(.3)  # let the behavior see the open hand between two fists
            page.mouse.down()
            sleep(.3)
            page.mouse.up()
            wait_for(page, lambda l: l[index] < 50, 4, f"a second fist over lamp {index + 1} should switch it off")


def dance(page):
    page.get_by_role("button", name="Pointer input").click()
    assert max(lamps(page)) <= 10, "lamp should be quiet before anyone dances"
    page.locator("#sim-dance").dispatch_event("pointerdown")
    seen = set()
    limit = monotonic() + 6
    while monotonic() < limit:
        seen.update(lamps(page))
        sleep(.03)
    page.locator("#sim-dance").dispatch_event("pointerup")
    assert max(seen) >= 50, f"lamp did not applaud the dancing {sorted(seen)}"
    assert len(seen) >= 3, f"applause should flicker, saw only {sorted(seen)}"
    wait_for(page, lambda l: max(l) <= 10, 8, "applause should end after the dancing stops")


def phrase(page):
    expect(page.locator("#say-form")).to_be_visible()
    assert max(lamps(page)) <= 5, "lamp should be off before the phrase"
    page.locator("#say").fill("okay lamp on please")
    page.get_by_role("button", name="Say it").click()
    wait_for(page, lambda l: l[0] >= 40, 4, "lamp did not light on “lamp on”")
    sleep(4)
    assert lamps(page)[0] >= 40, "lamp should stay on until told otherwise"
    page.locator("#say").fill("lamp off")
    page.get_by_role("button", name="Say it").click()
    wait_for(page, lambda l: l[0] <= 5, 5, "lamp did not turn off on “lamp off”")


def stocks(page):
    expect(page.locator("#needs")).to_contain_text("%", timeout=15000)
    wait_for(page, lambda l: max(l) >= 10, 6, "lamp did not show the stock move")


def weather(page):
    expect(page.locator("#needs")).to_contain_text("°C", timeout=15000)
    wait_for(page, lambda l: max(l) >= 10, 6, "lamp did not show the weather")


def look(page):
    assert max(lamps(page)) <= 5, "lamp should be off before anyone looks at it"
    page.locator("#sim-look").dispatch_event("pointerdown")
    wait_for(page, lambda l: l[0] >= 40, 6, "lamp did not come on when looked at")
    page.locator("#sim-look").dispatch_event("pointerup")
    wait_for(page, lambda l: l[0] <= 5, 10, "lamp did not go off after looking away")


def reading(page):
    expect(page.locator("#see-form")).to_be_visible()
    assert max(lamps(page)) <= 5, "lamp should be off before the book appears"
    page.locator("#see").fill("reading a book")
    page.get_by_role("button", name="Show it").click()
    wait_for(page, lambda l: l[0] >= 30, 6, "lamp did not light for reading")
    wait_for(page, lambda l: l[0] <= 5, 25, "lamp did not go off after the reading stopped")


CASES = [
    ("reach", "When I move my hand closer to a light bulb through the camera, the light bulb should slowly turn on and slowly turn off.", reach),
    ("five", "When there are 5 light bulbs in a series, I should be able to hover my hand over light bulbs and then decide which one turns on and off.", five),
    ("dance", "when you see me dancing, as in you're applauding", dance),
    ("phrase", "when you hear the phrase lamp on, light up. turn off when you hear lamp off", phrase),
    ("stocks", "show me the stocks of today", stocks),
    ("weather", "show me the weather of today", weather),
    ("look", "when I look at the light bulb it turns on, and off when I look away", look),
    ("reading", "turn on a warm light when I'm reading a book", reading),
]


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "revamp.app:app", "--env-file", ".env", "--port", str(port),
         "--no-access-log", "--ws-max-size", "4096"],
        cwd=ROOT, env={**os.environ, "REVAMP_ORIGIN": server, "REVAMP_BACKEND": "sim"},
    )
    failures = 0
    try:
        for _ in range(100):
            try:
                with urlopen(server, timeout=1):
                    break
            except OSError:
                sleep(.05)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
            only = os.getenv("ONLY", "").split(",") if os.getenv("ONLY") else None
            for name, prompt, check in CASES:
                if only and name not in only:
                    continue
                # A fresh context per case: the page remembers its code and requests between visits.
                page = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                try:
                    page.goto(server)
                    page.locator("#prompt").fill(prompt)
                    started = monotonic()
                    page.get_by_role("button", name="Generate").click()
                    expect(page.locator("#gen-status")).to_contain_text("Written by", timeout=40000)
                    wrote = monotonic() - started
                    expect(page.locator("#feedback")).to_contain_text("Behavior running", timeout=5000)
                    writer = page.locator("#gen-status").inner_text().split(".")[0]
                    check(page)
                    assert not errors, errors
                    expect(page.locator("#feedback")).to_contain_text("Behavior running")
                    print(f"PASS {name:8} {wrote:4.1f}s  {writer}  “{page.locator('#behavior-title').inner_text()}”", flush=True)
                except Exception as problem:  # noqa: BLE001
                    failures += 1
                    print(f"FAIL {name}: {str(problem)[:1500]}", flush=True)
                if SHOTS:
                    SHOTS.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=SHOTS / f"{name}.png", full_page=True)
                page.close()
                sleep(5)  # stay inside the per-device generation allowance
            browser.close()
    finally:
        process.terminate()
        process.wait(timeout=10)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
