"""Prompt-to-behavior synthesis. Claude first, OpenAI second, local templates last."""
import asyncio
import json
import os
from time import monotonic

from .generator import generate as template

SYSTEM = """You write small JavaScript "behaviors" for a workshop where people control smart light bulbs with their hands, body, voice and live data. The person types what the lamp should do; your reply is loaded into an editor and run immediately.

Reply with JavaScript only. No markdown fences and no prose outside code comments.

Every reply has exactly this shape:

// One sentence telling the person what to do to see it work.
const config = {
  title: "Reach to glow",     // 2-5 words
  lamps: 1,                   // how many lamps the behavior is designed for, 1-8
  uses: ["hand"],             // inputs it reads: "hand", "body", "face", "objects", "scene", "sound", "speech", "weather", "stocks"
  // weather: "Tokyo",        // place name. Only with "weather"; omit to use the workshop's location
  // stocks: ["AAPL"],        // tickers, max 8. Only with "stocks"
  // phrases: ["lights on"],  // what it listens for. Only with "speech"
  // watch: ["reading a book"], // activities to recognise, max 6 short phrases. Only with "scene"
};
function behavior(input) {
  return { color: "#ffaa42", brightness: 80 };   // brightness 0-100
}

behavior(input) runs about 30 times a second in a sandbox. Top-level `let` variables keep their value between calls. Return one {color, brightness} to set every lamp the same, or an array with one entry per lamp, left to right.

input fields:
- time: seconds since the behavior started. dt: seconds since the previous call.
- lamps: how many lamps are in the row right now (at least config.lamps).
- handPresent, handInRegion: a hand is visible / inside the active region of the camera view.
- x, y: hand position in the mirrored camera view, 0-1 (x 0 is the person's left, y 0 is the top).
- proximity: 0 far to 1 close, from apparent hand size.
- pinch: 0 thumb and index touching to 1 wide open.
- motion: 0-1, how fast the hand (or body, if no hand) is moving right now.
- gesture: "Open_Palm", "Closed_Fist", "Thumb_Up", "Thumb_Down", "Victory", "Pointing_Up", "ILoveYou" or "None".
- nearLamp: index (0 is the leftmost) of the lamp the hand is at, or -1 with no hand in view. It follows the real lamp positions once the person has located their lamps with the camera; until then each lamp owns an equal slice of the view, left to right.
- lampSpots: one entry per lamp, {x, y} in the view once located, else null.
- facePresent: a face is visible. faceX, faceY: where it is in the view, 0-1. Needs "face".
- headYaw: -1 turned to the left of the view to 1 turned to the right. headPitch: -1 looking up to 1 looking down; above 0.25 the head is clearly bowed. eyesClosed: both eyes shut.
- lookingAt: index of the lamp the person's head is pointed at, -1 for none. Before the lamps are located, facing the camera counts as lamp 0. It follows the head, not the eyes, so lamps close together are hard to tell apart.
- objects: names of everyday things the camera recognises right now, from a fixed list that includes "person", "book", "cell phone", "laptop", "keyboard", "mouse", "remote", "cup", "bottle", "wine glass", "fork", "spoon", "bowl", "banana", "apple", "scissors", "teddy bear", "backpack", "umbrella", "clock", "chair", "cat", "dog". Needs "objects". Test with sees().
- scene: one short lower-case sentence from a vision model describing what the person is doing, refreshed every few seconds ("" until the first arrives). Needs "scene". Test activities with doing().
- posePresent, poseInRegion: the person's upper body is visible.
- dance: 0-1, sustained whole-body movement over the last couple of seconds. Above 0.35 the person is dancing.
- volume: 0-1 microphone loudness. clap: true for a moment after a sharp loud sound.
- speech: the most recent words heard, lower case ("" if none).
- weather: null while loading, else {place, tempC, tempF, condition, rainChance, windKph, isDay, highC, lowC}. condition is one of "clear", "cloudy", "fog", "rain", "snow", "storm". rainChance is 0-100.
- stocks: {} while loading, else keyed by ticker: {price, changePercent, up}. changePercent is the move since the previous close.

Helpers (already defined, do not redefine):
- mix(colorA, colorB, t): blend two hex colors, t 0-1.
- hsl(hue 0-360, saturation 0-100, lightness 0-100): returns a hex color.
- clamp(n, min = 0, max = 1). lerp(a, b, t).
- smooth(name, target, seconds): returns a value that glides toward target, taking about `seconds` to arrive. Each distinct name keeps its own state. Use it for anything "slow", "gradual" or "fading". Per-lamp values need per-lamp names, e.g. "lamp" + i.
- pulse(hz): 0-1 sine wave at hz cycles per second.
- heard(phrase, seconds = 3): true if the phrase was heard within the last `seconds`.
- sees(thing, seconds = 2): true if that object was recognised within the last `seconds`, e.g. sees("book").
- doing(activity, seconds = 8): true if the vision model's latest look (one every 2 seconds or so) reported that activity. The activity must be listed word for word in config.watch.

Conventions:
- Lamps are off (brightness 0) while nothing is happening, unless the request says otherwise.
- With several lamps in a row, the hand is at lamp i when input.nearLamp === i. If the person gave a number of lamps, set config.lamps to it. Do not also gate rows on handInRegion, so the outer lamps stay reachable.
- "When I look at the lamp": use "face" and input.lookingAt. One lamp is looked at when input.lookingAt >= 0; in a row, lamp i when input.lookingAt === i. Hold the result with smooth() so a glance away does not flicker.
- Recognising what the person is doing: "objects" is instant but only knows its fixed list; "scene" understands any activity but lags 2 to 4 seconds and sends a camera snapshot to the AI model. For an activity that involves a listed object, use both and accept either, e.g. reading is sees("book") || doing("reading a book") with uses: ["objects", "scene"] and watch: ["reading a book"]. For anything else use "scene" alone. Write watch phrases as plain activities ("drinking from a cup", "sleeping", "typing on a laptop") and fade with smooth() over a second or two.
- A phrase that should switch something on or off needs a top-level `let` that the phrase flips; heard() is only true for a few seconds.
- When the lamp should applaud, clap, cheer or celebrate, make it flicker quickly in warm colors using pulse().
- weather and stocks arrive a moment after start: while they are missing, breathe dim white with pulse(0.5).
- Stocks: green when up, red when down, brighter for bigger moves (a 3% move is full brightness). If no ticker is named use "SPY" for one lamp, or "SPY", "AAPL", "NVDA", "MSFT", "TSLA" one per lamp when they ask for several.
- Weather: pick colors a person would guess (warm amber for hot or clear, blue for rain or cold, white for snow, grey-violet for cloud) unless told otherwise.
- No fetch, DOM, timers, imports or console. Animate with input.time, pulse() and smooth().
- Keep it under 40 lines and easy for a beginner to edit: named constants for the numbers they are likely to change.
- If "Current code" is given and the request reads as a change to it, edit that code and keep what was not asked to change. Otherwise write a new behavior.
- "Earlier requests" is this person's history in this session. Use it to make sense of follow-ups such as "faster", "more like before" or "undo the last change". Do not redo earlier requests the current code no longer shows unless asked.
- If the request cannot be done with these inputs, build the closest thing and say what you substituted in the first comment."""

MODEL = os.getenv("REVAMP_MODEL", "claude-sonnet-5-5")
VISION_MODEL = os.getenv("REVAMP_VISION_MODEL", MODEL)

LOOK = """You are the eyes of a light installation. You get one small webcam frame of a workshop participant and report what they are doing so a lamp can react.

summary: one short lower-case sentence, at most 12 words, saying what the person is doing right now ("a person reading a book at a desk"). If nobody is visible, describe the scene ("an empty chair").
seen: the activities from the list you were given that are clearly happening in this frame. Copy them exactly. Leave it empty when none apply or you are unsure; a book lying closed on the desk is not "reading a book".

Describe only what is visible. Never identify the person or guess who they are."""
OPENAI_MODEL = os.getenv("REVAMP_OPENAI_MODEL", "gpt-5.4-mini")
FIRST_TOKEN_SECONDS = float(os.getenv("REVAMP_FIRST_TOKEN_SECONDS", "12"))


def request_text(prompt, code=None, error=None, history=None):
    parts = []
    earlier = [item.strip()[:600] for item in (history or []) if item.strip()][-8:]
    if earlier and code and code.strip():
        parts.append("Earlier requests from this person, oldest first. The current code already reflects them:\n"
                     + "\n".join(f"{number}. {item}" for number, item in enumerate(earlier, 1)))
    parts.append(f"Request: {prompt.strip()}")
    if code and code.strip():
        parts.append("Current code:\n" + code.strip()[:6000])
    if error:
        parts.append("The current code failed with: " + error[:300] + "\nFix it.")
    return "\n\n".join(parts)


async def claude(text):
    import anthropic

    client = anthropic.AsyncAnthropic(max_retries=0, timeout=40)
    options = {}
    if not MODEL.startswith("claude-haiku"):
        # Opus/Sonnet/Fable can decline a request; let the API reroute it.
        options = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    async with client.beta.messages.stream(
        model=MODEL, max_tokens=4000, system=SYSTEM,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": text}], **options,
    ) as stream:
        async for chunk in stream.text_stream:
            yield chunk
        final = await stream.get_final_message()
        if final.stop_reason == "refusal":
            raise RuntimeError("The model declined this request")


def vision_ready():
    return bool(os.getenv("ANTHROPIC_API_KEY"))


async def look(image, watch):
    """Ask Claude what one JPEG frame (base64) shows. Returns {"summary", "seen"}."""
    import anthropic

    client = anthropic.AsyncAnthropic(max_retries=0, timeout=20)
    options = {}
    if not VISION_MODEL.startswith("claude-haiku"):
        options = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    # Speed matters more than deliberation here: answer without a thinking pass where the model allows.
    if VISION_MODEL.startswith("claude-haiku"):
        options["thinking"] = {"type": "disabled"}
    elif VISION_MODEL.startswith("claude-sonnet-5-5"):
        options["thinking"] = {"type": "between_tools"}
    items = {"type": "string", "enum": watch} if watch else {"type": "string"}
    listed = "\n".join(f"- {label}" for label in watch) or "(none: leave seen empty)"
    response = await client.beta.messages.create(
        model=VISION_MODEL, max_tokens=1000, system=LOOK,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": {
            "type": "object", "additionalProperties": False, "required": ["seen", "summary"],
            "properties": {"seen": {"type": "array", "items": items}, "summary": {"type": "string"}},
        }}},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
            {"type": "text", "text": "Activities to check for:\n" + listed},
        ]}], **options,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined this frame")
    reply = json.loads(next(block.text for block in response.content if block.type == "text"))
    return {"summary": str(reply.get("summary", ""))[:120].lower(),
            "seen": [label for label in watch if label in reply.get("seen", [])]}


async def openai(text):
    from openai import AsyncOpenAI

    client = AsyncOpenAI(max_retries=0, timeout=40)
    stream = await client.chat.completions.create(
        model=OPENAI_MODEL, stream=True,
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
    )
    async for event in stream:
        if event.choices and event.choices[0].delta.content:
            yield event.choices[0].delta.content


def providers():
    found = []
    if os.getenv("ANTHROPIC_API_KEY"):
        found.append(("claude", claude))
    if os.getenv("OPENAI_API_KEY"):
        found.append(("openai", openai))
    return found


class Unfenced:
    """Drop a Markdown code fence if the model adds one despite instructions."""

    def __init__(self):
        self.head = ""
        self.started = False
        self.tail = ""

    def feed(self, chunk):
        if not self.started:
            self.head += chunk
            stripped = self.head.lstrip()
            if stripped.startswith("```"):
                if "\n" not in stripped:
                    return ""
                chunk = stripped.split("\n", 1)[1]
            elif len(stripped) < 3 and "```".startswith(stripped):
                return ""
            else:
                chunk = stripped
            self.started = True
        # Hold back a possible closing fence.
        text = self.tail + chunk
        keep = len(text) - len(text.rstrip("`\n \t"))
        self.tail = text[len(text) - keep:] if keep else ""
        return text[:len(text) - keep] if keep else text

    def finish(self):
        return self.tail.replace("```", "").rstrip() + "\n" if self.tail.strip("`\n \t") else ""


async def synthesize(prompt, code=None, error=None, enabled=True, history=None):
    """Yield events: {"delta"}, then {"done", "source", "ms", "firstMs"} or {"error"}."""
    started = monotonic()
    text = request_text(prompt, code, error, history)
    for name, provider in (providers() if enabled else []):
        sent = False
        first = None
        clean = Unfenced()
        chunks = provider(text)
        try:
            iterator = chunks.__aiter__()
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        iterator.__anext__(), None if sent else FIRST_TOKEN_SECONDS)
                except StopAsyncIteration:
                    break
                out = clean.feed(chunk)
                if out:
                    if first is None:
                        first = round((monotonic() - started) * 1000)
                    sent = True
                    yield {"delta": out}
            if not sent:
                raise RuntimeError("Empty reply")
            yield {"done": True, "source": name, "firstMs": first,
                   "ms": round((monotonic() - started) * 1000)}
            return
        except Exception as exc:  # noqa: BLE001 - any provider failure falls through
            print(f"REVAMP generation via {name} failed: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
            if sent:
                yield {"error": "The code writer stopped midway. Select Generate to try again."}
                return
        finally:
            await chunks.aclose()
    try:
        yield {"delta": template(prompt)}
        yield {"done": True, "source": "template", "firstMs": 0,
               "ms": round((monotonic() - started) * 1000)}
    except ValueError as exc:
        yield {"error": str(exc)}
