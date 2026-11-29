"""Exercise the host and participant flow using a real headless browser."""
import os
import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
KEY = "revamp-browser-smoke"


def smoke(server, engine):
    with sync_playwright() as playwright:
        if engine == "chromium":
            options = {
                "args": ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
                "executable_path": os.getenv("CHROMIUM_EXECUTABLE"),
            }
        else:
            options = {}
        browser = getattr(playwright, engine).launch(**options)
        context = browser.new_context(viewport={"width": 1360, "height": 900})
        host = context.new_page()
        outside = []

        def protect(route):
            if route.request.url.startswith((server + "/", "blob:")):
                route.continue_()
            else:
                outside.append(route.request.url)
                route.abort()

        context.route("**/*", protect)
        host.goto(server + "/host")
        host.get_by_label("Host key").fill(KEY)
        host.get_by_role("button", name="Unlock dashboard").click()
        def card(number):
            return host.locator("article").filter(has=host.get_by_role("heading", name=f"Lamp {number}", exact=True))

        def bulbs():
            return page.eval_on_selector_all("#lamps .bulb", "els => els.map(e => Number(e.dataset.brightness))")

        def bulbs_become(expected, seconds=5):
            limit = monotonic() + seconds
            while bulbs() != expected:
                if monotonic() >= limit:
                    raise AssertionError(f"Lamps showed {bulbs()}, expected {expected}")
                sleep(.05)

        host.once("dialog", lambda dialog: dialog.accept())
        host.get_by_role("button", name="Register all bulbs").click()
        expect(host.locator("#host-message")).to_contain_text("16 bulbs registered")
        expect(card(16)).to_contain_text("Simulated bulb 16")
        lamp = card(1)
        lamp.get_by_role("button", name="Test light").click()
        expect(lamp).to_contain_text("65% brightness")
        lamp.get_by_role("textbox").fill("Studio guest")
        lamp.get_by_role("combobox").select_option("3")
        lamp.get_by_role("button", name="Assign & share").click()
        dialog = host.get_by_role("dialog")
        expect(dialog).to_be_visible()
        image = dialog.get_by_role("img")
        expect(image).to_be_visible()
        limit = monotonic() + 5
        while not host.evaluate("document.querySelector('#qr').naturalWidth > 0"):
            if monotonic() >= limit:
                raise AssertionError(f"The QR image did not load. External requests: {outside}")
            sleep(.05)
        invite = dialog.get_by_role("link").get_attribute("href")
        dialog.get_by_role("button", name="Close sharing dialog").click()
        expect(card(3)).to_contain_text("Studio guest · lamps 1–3")

        page = context.new_page()
        failures = []
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(invite)
        expect(page.locator("#connection")).to_contain_text("Simulator connected")
        expect(page.locator("#station")).to_have_text("Lamps 1–3")
        expect(page.locator("#lamps .bulb")).to_have_count(3)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        prompt = page.get_by_label("Describe what your lamp should do")
        prompt.fill("Glow blue when I open my palm")
        page.get_by_role("button", name="Generate").click()
        expect(page.locator("#gen-status")).to_contain_text("Written by the offline templates")
        expect(page.locator("#feedback")).to_contain_text("Behavior running")
        page.get_by_role("button", name="Undo").click()
        expect(page.locator("#code")).to_have_value(re.compile("hand closer"))
        prompt.press("Enter")
        expect(page.locator("#feedback")).to_contain_text("Behavior running")
        expect(page.locator("#code")).to_have_value(re.compile("Open_Palm"))
        page.get_by_role("button", name="Pointer input").click()
        view = page.locator("#view")
        view.scroll_into_view_if_needed()
        page.get_by_role("button", name="Calibrate region").click()
        box = view.bounding_box()
        page.mouse.move(box["x"] + box["width"] * .2, box["y"] + box["height"] * .2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * .8, box["y"] + box["height"] * .8)
        page.mouse.up()
        view.hover()
        bulbs_become([85, 85, 85])  # one light for the whole row
        assert page.locator("#lamps .bulb").first.get_attribute("data-color") == "#426dff"
        expect(page.locator("#latency")).to_contain_text("ms feedback")
        for number in (1, 2, 3):
            expect(card(number)).to_contain_text("85% brightness")
        page.get_by_role("button", name="Stop").click()
        expect(card(2)).to_contain_text("0% brightness")

        page.locator("#code").fill(
            'const config = {title: "Isolated", lamps: 2, uses: ["speech"]};\n'
            'function behavior() { return [{color: "#ff4455", '
            'brightness: typeof fetch === "undefined" && typeof postMessage === "undefined" ? 91 : 0},'
            ' {color: hsl(120, 100, 50), brightness: smooth("x", 12, 0)}]; }'
        )
        page.get_by_role("button", name="Run").click()
        bulbs_become([91, 12, 0])
        expect(page.locator("#behavior-title")).to_have_text("Isolated")
        expect(page.locator("#camera-area")).to_be_hidden()
        expect(card(2)).to_contain_text("12% brightness")
        expect(card(4)).not_to_contain_text("12% brightness")
        page.get_by_role("button", name="Stop").click()
        page.locator("#code").fill("function behavior() { while (true) {} }")
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#feedback")).to_contain_text("time limit")
        expect(page.get_by_role("button", name="Fix with AI")).to_be_visible()
        page.locator("#code").fill("function behavior() { return missing.value; }")
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#feedback")).to_contain_text("'missing' is not defined")
        page.locator("#code").fill(
            'const config = {uses: ["speech", "body", "sound"]};\n'
            'function behavior(input) {\n'
            ' return {color: "#ffffff", brightness: heard("lamp on", 1) ? 70 : input.clap ? 55 : input.dance > .35 ? 40 : 0}; }'
        )
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#needs")).to_contain_text("Microphone")
        page.locator("#say").fill("Lamp, ON!")
        page.get_by_role("button", name="Say it").click()
        bulbs_become([70, 70, 70])
        bulbs_become([0, 0, 0])
        page.get_by_role("button", name="Clap").click()
        bulbs_become([55, 55, 55])
        bulbs_become([0, 0, 0])
        page.locator("#sim-dance").dispatch_event("pointerdown")
        bulbs_become([40, 40, 40])
        page.locator("#sim-dance").dispatch_event("pointerup")
        bulbs_become([0, 0, 0])

        # Looking at a lamp, recognised objects, and lamps placed in the camera view.
        page.locator("#code").fill(
            'const config = {lamps: 3, uses: ["hand", "face", "objects", "scene"], watch: ["reading a book"]};\n'
            'function behavior(input) {\n'
            ' const level = input.lookingAt === 0 ? 60 : sees("book") ? 30 : doing("reading a book") ? 20 : 0;\n'
            ' return [0, 1, 2].map(i => ({color: "#ffffff", brightness: input.nearLamp === i ? 45 : level})); }'
        )
        page.mouse.move(2, 2)
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#needs")).to_contain_text("Lamp positions")
        expect(page.locator("#needs")).to_contain_text("watching for reading a book")
        expect(page.locator("#needs")).to_contain_text("snapshot goes to the AI model")
        bulbs_become([0, 0, 0])
        page.locator("#sim-look").dispatch_event("pointerdown")
        bulbs_become([60, 60, 60])
        page.locator("#sim-look").dispatch_event("pointerup")
        bulbs_become([0, 0, 0])
        page.locator("#see").fill("Book")
        page.get_by_role("button", name="Show it").click()
        bulbs_become([30, 30, 30])
        bulbs_become([0, 0, 0], 9)
        page.locator("#see").fill("reading a book!")
        page.get_by_role("button", name="Show it").click()
        bulbs_become([30, 30, 30])
        page.get_by_role("button", name="Find lamps").first.click()
        view.scroll_into_view_if_needed()
        box = view.bounding_box()
        for number, across in ((1, .2), (2, .5), (3, .8)):
            expect(page.locator("#camera-hint")).to_contain_text(f"Tap where lamp {number} is")
            bulbs_become([100 if lamp == number else 0 for lamp in (1, 2, 3)])
            page.mouse.click(box["x"] + box["width"] * across, box["y"] + box["height"] * .5)
        expect(page.locator("#camera-hint")).to_contain_text("3 of 3 lamps located")
        expect(page.locator("#needs")).to_contain_text("3 of 3 located")
        page.mouse.move(box["x"] + box["width"] * .52, box["y"] + box["height"] * .55)
        bulbs_become([0, 45, 0], 12)
        page.mouse.move(box["x"] + box["width"] * .5, box["y"] + box["height"] * .08)
        bulbs_become([0, 0, 0])
        page.mouse.move(2, 2)
        page.get_by_role("button", name="Reset").click()
        expect(page.locator("#feedback")).to_contain_text("Reset")
        expect(page.locator("#camera-area")).to_be_visible()

        if engine == "chromium" and (ROOT / "web/vendor/gesture_recognizer.task").exists():
            page.get_by_role("button", name="Pointer input").click()
            page.get_by_role("button", name="Enable camera", exact=True).first.click()
            expect(page.locator("#tracking")).to_have_text("Looking for movement", timeout=30000)
            page.locator("#code").fill(
                'const config = {uses: ["face", "objects"]};\n'
                'function behavior(input) { return {color: "#ffffff", brightness: input.lookingAt >= 0 || sees("book") ? 50 : 0}; }'
            )
            page.get_by_role("button", name="Run").click()
            expect(page.locator("#needs")).to_contain_text("face + objects tracking", timeout=30000)
            sleep(1.5)  # let both models run on a few frames
            expect(page.locator("#tracking")).to_have_text("Looking for movement")
            expect(page.locator("#camera-hint")).to_have_attribute("data-error", "false")
            # Blink-and-watch lamp finding runs against the camera, then hands over to tapping.
            page.get_by_role("button", name="Find lamps").first.click()
            expect(page.locator("#camera-hint")).to_contain_text("Finding lamp 1")
            expect(page.locator("#camera-hint")).to_contain_text(re.compile("Tap where lamp|lamps located"), timeout=30000)
            if "Tap where" in page.locator("#camera-hint").text_content():
                page.locator("#locate").click()
            expect(page.locator("#camera-hint")).to_contain_text(re.compile("located"))
            page.get_by_role("button", name="Disable camera").click()
            expect(page.locator("#tracking")).to_have_text("Camera off")

        card(2).get_by_role("button", name="Release").click()
        expect(page.locator("#connection")).to_contain_text("Assignment ended")
        expect(card(1)).to_contain_text("Unassigned")
        # With the host's say-so, a participant picks a free lamp on the playground page.
        walk = context.new_page()
        walk.on("pageerror", lambda error: failures.append(str(error)))
        walk.goto(server + "/")
        expect(walk.locator("#pick")).to_be_hidden()
        host.get_by_role("button", name="Let people pick their lamp").click()
        expect(walk.locator("#pick")).to_be_visible(timeout=8000)
        walk.locator("#pick").select_option("5")
        expect(walk.locator("#connection")).to_contain_text("Simulator connected")
        expect(walk.locator("#station")).to_have_text("Lamp 5")
        expect(card(5)).to_contain_text("Picked by a participant")
        walk.locator("#pick").select_option("9")
        expect(walk.locator("#station")).to_have_text("Lamp 9")
        expect(card(9)).to_contain_text("Connected")
        assert not outside, f"Unexpected external requests: {outside}"
        assert not failures, f"Page errors: {failures}"
        browser.close()


def main():
    engine = sys.argv[1] if len(sys.argv) > 1 else "chromium"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "revamp.app:app", "--port", str(port),
             "--no-access-log", "--ws-max-size", "4096"],
            cwd=ROOT, env={**os.environ, "REVAMP_ORIGIN": server, "REVAMP_HOST_KEY": KEY,
                           "REVAMP_BACKEND": "sim", "REVAMP_DATA": directory,
                           "ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""},
        )
        try:
            for _ in range(100):
                try:
                    with urlopen(server, timeout=1):
                        break
                except OSError:
                    if process.poll() is not None:
                        raise
                    sleep(.05)
            else:
                raise RuntimeError("Workshop server did not start")
            smoke(server, engine)
            print(f"{engine} participant and host smoke test passed")
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
