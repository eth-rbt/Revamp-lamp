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
        lamp = host.locator("article").filter(has=host.get_by_role("heading", name="Lamp 1", exact=True))
        lamp.get_by_role("button", name="Test light").click()
        expect(lamp).to_contain_text("65% brightness")
        lamp.get_by_role("textbox").fill("Studio guest")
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

        page = context.new_page()
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(invite)
        expect(page.locator("#connection")).to_contain_text("Simulator connected")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_label("Describe what your lamp should do").fill("Glow blue when I open my palm")
        page.get_by_role("button", name="Generate").click()
        expect(page.locator("#feedback")).to_contain_text("Behavior generated")
        page.get_by_role("button", name="Undo").click()
        expect(page.locator("#code")).to_have_value(re.compile("hand closer"))
        page.get_by_role("button", name="Generate").click()
        expect(page.locator("#feedback")).to_contain_text("Behavior generated")
        page.get_by_role("button", name="Pointer input").click()
        view = page.locator("#view")
        view.scroll_into_view_if_needed()
        box = view.bounding_box()
        page.get_by_role("button", name="Calibrate region").click()
        box = view.bounding_box()
        page.mouse.move(box["x"] + box["width"] * .2, box["y"] + box["height"] * .2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * .8, box["y"] + box["height"] * .8)
        page.mouse.up()
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#feedback")).to_contain_text("Behavior running")
        view.hover()
        expect(page.locator("#brightness")).to_have_text("85% brightness")
        expect(page.locator("#color")).to_have_text("#426DFF")
        expect(page.locator("#latency")).to_contain_text("ms feedback")
        expect(lamp).to_contain_text("85% brightness")
        page.get_by_role("button", name="Stop").click()
        expect(lamp).to_contain_text("0% brightness")

        page.locator("#code").fill(
            'function behavior() { return {color: "#ff4455", '
            'brightness: typeof fetch === "undefined" && typeof postMessage === "undefined" ? 91 : 0}; }'
        )
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#brightness")).to_have_text("91% brightness")
        page.get_by_role("button", name="Stop").click()
        page.locator("#code").fill("function behavior() { while (true) {} }")
        page.get_by_role("button", name="Run").click()
        expect(page.locator("#feedback")).to_contain_text("time limit")
        page.get_by_role("button", name="Reset").click()
        expect(page.locator("#feedback")).to_contain_text("Reset")

        if engine == "chromium" and (ROOT / "web/vendor/gesture_recognizer.task").exists():
            page.get_by_role("button", name="Pointer input").click()
            page.get_by_role("button", name="Enable camera").click()
            expect(page.locator("#tracking")).to_have_text("Looking for movement", timeout=30000)
            page.get_by_role("button", name="Disable camera").click()
            expect(page.locator("#tracking")).to_have_text("Camera off")

        lamp.get_by_role("button", name="Release").click()
        expect(page.locator("#connection")).to_contain_text("Assignment ended")
        assert not outside, f"Unexpected external requests: {outside}"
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
                           "REVAMP_BACKEND": "sim", "REVAMP_DATA": directory},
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
