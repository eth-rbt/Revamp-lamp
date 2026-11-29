"""Touch your light bulb where the laptop camera can see it, and every lamp changes to the next color together."""
import asyncio
import threading
import time
import urllib.request
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision

from lamp import note

TITLE = "Touch to change"

COLORS = ["#ff3b30", "#ff9500", "#ffe100", "#34c759", "#00c7be", "#0a84ff", "#af52de", "#ff2d92"]
BRIGHTNESS = 60        # how bright the lamps are, 0-100
CAMERA = 0             # 0 is the laptop's own camera
REACH = 1.4            # a hand this close counts as touching, in bulb widths (1 = exactly on the bulb)
WHITE = 235            # the bulb is whatever glares at least this white in the picture, 0-255
REMEMBER = 2.0         # seconds a bulb hidden behind a hand is still counted as being there
REST = 0.35            # seconds the hand must be away before the next touch counts

WIDTH = 640
MODEL = Path(__file__).with_name("hand_landmarker.task")
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/"
             "float16/1/hand_landmarker.task")
VIEW = Path(__file__).with_name("page") / "touch-view.jpg"   # http://localhost:8765/page/touch-view.jpg


class Eye:
    """Reads the camera and finds hands on a background thread, so the lamps never wait for it."""

    def __init__(self):
        self.frame, self.hands, self.count, self.error = None, [], 0, ""
        self.running = True
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        camera = tracker = None
        try:
            if not MODEL.is_file():
                urllib.request.urlretrieve(MODEL_URL, MODEL)
            tracker = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(MODEL)),
                running_mode=vision.RunningMode.VIDEO, num_hands=2,
                min_hand_detection_confidence=0.4, min_hand_presence_confidence=0.4))
            camera = cv2.VideoCapture(CAMERA)
            misses = 0
            while self.running:
                ok, frame = camera.read()
                if not ok:
                    misses += 1
                    if misses > 20:
                        raise RuntimeError("The camera gives no picture. Allow camera access for this terminal.")
                    time.sleep(0.1)
                    continue
                misses = 0
                frame = cv2.resize(frame, (WIDTH, round(WIDTH * frame.shape[0] / frame.shape[1])))
                picture = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                found = tracker.detect_for_video(picture, int(time.monotonic() * 1000))
                height, width = frame.shape[:2]
                self.hands = [[(point.x * width, point.y * height) for point in hand]
                              for hand in found.hand_landmarks]
                self.frame, self.count = frame, self.count + 1
        except Exception as problem:  # noqa: BLE001 - shown on the page by run()
            self.error = f"{type(problem).__name__}: {problem}"
        finally:
            if camera is not None:
                camera.release()
            if tracker is not None:
                tracker.close()

    async def fresh(self, frames=4):
        """A picture taken after this moment."""
        target = self.count + frames
        while self.count < target:
            if self.error:
                raise RuntimeError(self.error)
            await asyncio.sleep(0.03)
        return self.frame

    def close(self):
        self.running = False
        self.thread.join(timeout=2)


def glow(frame):
    """How bright each pixel is, whatever its color."""
    return frame.max(axis=2)


def find_bulb(frame):
    """The bulb is the one thing in the picture that burns out to pure white: its box, or None."""
    white = (frame.min(axis=2) > WHITE).astype(np.uint8)
    white = cv2.morphologyEx(white, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(white)
    spots = [(int(area), (int(x), int(y), int(w), int(h))) for x, y, w, h, area in stats[1:count]
             if 0.0004 < area / white.size < 0.25]
    return max(spots)[1] if spots else None


def touching(hands, box):
    x, y, w, h = box
    reach_x, reach_y = max(w * REACH / 2, w / 2 + 10), max(h * REACH / 2, h / 2 + 10)
    return any(abs(px - x - w / 2) < reach_x and abs(py - y - h / 2) < reach_y
               for hand in hands for px, py in hand)


def draw(frame, hands, box, touched):
    picture = frame.copy()
    if box:
        x, y, w, h = box
        cv2.rectangle(picture, (x, y), (x + w, y + h), (0, 255, 0) if touched else (255, 255, 255), 2)
    for hand in hands:
        for px, py in hand:
            cv2.circle(picture, (int(px), int(py)), 3, (0, 200, 255), -1)
    cv2.imwrite(str(VIEW), picture, [cv2.IMWRITE_JPEG_QUALITY, 70])


async def show(lamps, color):
    for lamp in lamps:
        await lamp.set(color, BRIGHTNESS)


async def run(lamps):
    eye = Eye()
    try:
        step = 0
        await show(lamps, COLORS[step])
        note("starting the camera")
        await eye.fresh()

        clock = time.monotonic
        box, box_at, away_since, armed, seen, drawn = None, 0.0, clock(), True, eye.count, 0.0
        while True:
            if eye.error:
                raise RuntimeError(eye.error)
            await asyncio.sleep(0.02)
            if eye.count == seen:
                continue
            seen, frame, hands, now = eye.count, eye.frame, eye.hands, clock()
            spot = find_bulb(frame)
            if spot:
                box, box_at = spot, now
            elif now - box_at > REMEMBER:
                box = None   # a bulb hidden by a hand is still there for a moment; after that it is gone
            touched = bool(box) and touching(hands, box)
            if touched:
                if armed:
                    step = (step + 1) % len(COLORS)
                    await show(lamps, COLORS[step])
                armed, away_since = False, now
            elif now - away_since > REST:
                armed = True
            if now - drawn > 0.3:
                drawn = now
                draw(frame, hands, box, touched)
            note(f"{'TOUCH' if touched else 'bulb in view' if box else 'no bulb in view: show it to the camera'}"
                 f" · {'hand in view' if hands else 'no hand'} · color {step + 1} of {len(COLORS)}")
    finally:
        eye.close()
