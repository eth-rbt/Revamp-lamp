import re

COLORS = {
    "amber": "#ffaa42", "blue": "#426dff", "green": "#49df86",
    "red": "#ff4258", "pink": "#ff74bc", "purple": "#a36cff",
    "cyan": "#36dcff", "orange": "#ff823c", "white": "#ffffff",
    "yellow": "#ffe45c", "teal": "#2cd4bd",
}

STARTERS = {
    "proximity": """// Move your hand closer to the camera to make the lamp brighter.
const config = { title: "Reach to glow", lamps: 1, uses: ["hand"] };

const COLOR = "#a36cff";
const FADE_SECONDS = 0.6;

function behavior(input) {
  const target = input.handInRegion ? input.proximity * 100 : 0;
  return { color: COLOR, brightness: smooth("glow", target, FADE_SECONDS) };
}""",
    "pinch": """// Open your thumb and index finger to turn up the light.
const config = { title: "Pinch dimmer", lamps: 1, uses: ["hand"] };

function behavior(input) {
  return {
    color: "#ffaa42",
    brightness: input.handInRegion ? input.pinch * 100 : 0
  };
}""",
    "movement": """// Move your hand or shoulders to mix two colors.
const config = { title: "Motion colors", lamps: 1, uses: ["hand", "body"] };

function behavior(input) {
  return {
    color: mix("#426dff", "#ff74bc", smooth("blend", input.motion, 0.4)),
    brightness: input.handInRegion || input.poseInRegion ? 85 : 0
  };
}""",
}

RULES = (
    (r"look\w*|gaze|glance|stare|facing", "look"),
    (r"read\w*|book|phone|cup|laptop|bottle", "object"),
    (r"pinch|thumb|finger", "pinch"),
    (r"close|closer|near|proximity|distance|far", "proximity"),
    (r"mov\w*|speed|dance|shoulder|body|pose", "movement"),
    (r"palm|fist|thumbs up|peace|victory|gesture", "gesture"),
    (r"left|right|position", "position"),
)

GESTURES = (
    (r"fist", "Closed_Fist"), (r"palm", "Open_Palm"),
    (r"thumbs? up", "Thumb_Up"), (r"peace|victory", "Victory"),
)


def generate(prompt: str) -> str:
    words = prompt.lower()
    colors = [COLORS.get(match, match) for match in re.findall(
        r"#[0-9a-f]{6}\b|\b(?:" + "|".join(COLORS) + r")\b", words
    )]
    mode = next((mode for pattern, mode in RULES if re.search(
        r"\b(?:" + pattern + r")\b", words
    )), None)
    gesture = next((name for pattern, name in GESTURES if re.search(pattern, words)), None)
    if gesture:
        mode = "gesture"
    if mode is None and not colors:
        raise ValueError("Try describing a color and an input such as pinch, hand distance, movement or open palm.")
    color = colors[0] if colors else "#a36cff"
    second = colors[1] if len(colors) > 1 else "#ff74bc"
    percentage = re.search(r"\b(\d{1,3})\s*%", words)
    level = min(100, int(percentage[1])) if percentage else 85
    factor = "input.pinch" if mode == "pinch" else "input.proximity"
    if mode == "pinch" and re.search(r"(pinch.*bright|bright.*pinch)", words):
        factor = "1 - input.pinch"
    active = "input.handInRegion"
    brightness = str(level)
    expression = f'"{color}"'
    if mode in ("pinch", "proximity"):
        brightness = f"({factor}) * {level}"
    elif mode == "movement":
        active = "input.handInRegion || input.poseInRegion"
        expression = f'mix("{color}", "{second}", input.motion)'
    elif mode == "position":
        expression = f'mix("{color}", "{second}", input.x)'
    elif mode == "gesture":
        active = f'input.handInRegion && input.gesture === "{gesture or "Open_Palm"}"'
    elif mode == "look":
        active = "input.lookingAt >= 0"
    elif mode == "object":
        thing = re.search(r"\b(phone|cup|laptop|bottle)\b", words)
        active = f'sees("{"cell phone" if thing and thing[1] == "phone" else thing[1] if thing else "book"}")'
    elif mode is None:
        active = "true"
    uses = {"movement": '"hand", "body"', "look": '"face"', "object": '"objects"', None: ""}.get(mode, '"hand"')
    return (
        "// Edit the values below, then select Run to try your changes.\n"
        f'const config = {{ title: "Template behavior", lamps: 1, uses: [{uses}] }};\n\n'
        "function behavior(input) {\n"
        f"  return {{ color: {expression}, brightness: ({active}) ? {brightness} : 0 }};\n"
        "}"
    )
