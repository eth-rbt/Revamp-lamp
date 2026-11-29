import {Tracking, defaultRegion, emptyInput, inside} from "./tracking.js";
import {Ears, normalize} from "./audio.js";

const $ = id => document.getElementById(id);
const code = $("code");
let token = location.hash.slice(1);
let station = location.pathname.match(/^\/lamp\/(1[0-6]|[1-9])$/)?.[1];
// Run it locally can fill in the workshop link and kit code for someone who already has a lamp.
function carryLamp() {
  const link = document.querySelector('nav a[href^="/local"]');
  if (link) link.href = station && token ? `/local#${station}.${token}` : "/local";
}
carryLamp();
const OFF = {color: "#ffffff", brightness: 0};
const USES = ["hand", "body", "face", "objects", "scene", "sound", "speech", "weather", "stocks"];
const CAMERA_USES = ["hand", "body", "face", "objects", "scene"];
const PRIVATE = "Camera frames stay on this device.";
const SHARED = "A small camera snapshot goes to the AI model every couple of seconds while this behavior runs.";
const WRITERS = {claude: "Claude", openai: "GPT", template: "the offline templates"};
const feedback = (message, error = false) => {
  $("feedback").textContent = message;
  $("feedback").dataset.error = error;
};
const status = (message, error = false) => {
  $("gen-status").textContent = message;
  $("gen-status").dataset.error = error;
};

let starters = {};

// ---------- this browser's own session: its code and what it has asked for ----------
const store = {
  get(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;  // storage blocked: the session lasts until the tab closes
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {}
  },
};
const sessionId = store.get("revamp-session") ||
  [...crypto.getRandomValues(new Uint8Array(12))].map(byte => byte.toString(16).padStart(2, "0")).join("");
store.set("revamp-session", sessionId);
const memoryKey = "revamp-memory:" + location.pathname;
let memory = {code: "", versions: []};
try {
  const saved = JSON.parse(store.get(memoryKey) || "{}");
  memory = {
    code: typeof saved.code === "string" ? saved.code.slice(0, 12000) : "",
    versions: (Array.isArray(saved.versions) ? saved.versions : [])
      .filter(v => typeof v?.prompt === "string" && typeof v?.code === "string").slice(-12),
  };
} catch {}
function saveMemory() {
  // Starters are not worth remembering: a fresh visit loads one anyway.
  memory.code = Object.values(starters).includes(code.value) ? "" : code.value;
  store.set(memoryKey, JSON.stringify(memory));
}
function renderVersions() {
  const label = document.createElement("span");
  label.textContent = "History";
  const buttons = memory.versions.slice(-8).reverse().map(version => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = version.prompt.length > 30 ? version.prompt.slice(0, 29).trimEnd() + "…" : version.prompt;
    button.title = version.prompt;
    button.onclick = () => {
      if (generating) return;
      replaceCode(version.code);
      saveMemory();
      run();
    };
    return button;
  });
  $("versions").replaceChildren(label, ...buttons);
  $("versions").hidden = !buttons.length;
}
let history = [];
let previousCode = "";
let active = false;
let runId = 0;
let running = false;
let busy = false;
let runtimeReady = false;
let generating = false;
let lastPrompt = "";
let lastError = "";
let latest = {input: emptyInput(), started: performance.now()};
let frameStarted = 0;
let lastFrame = -Infinity;
let runStart = 0;
let lastTick = 0;
let lastState = "";
let socket;
let socketReady = false;
let groupLamps = 0;
let retry;
let sequence = 0;
let config = {title: "", lamps: 1, uses: ["hand"], weather: "", stocks: [], phrases: [], watch: []};
let feed = {weather: null, stocks: {}, error: ""};
let feedTimer;
let danceHeld = false;
let lookHeld = false;
let locating = null;
let starting = false;
// What the camera has recognised: object names and activities with the time each was last seen.
const sight = {seen: new Map(), doing: new Map(), scene: "", error: "", busy: false, off: false};
let simulatedDance = 0;
const receipts = new Map();

// ---------- sandboxed runtime ----------
const runtime = new MessageChannel();
$("runtime").addEventListener("load", () => {
  $("runtime").contentWindow.postMessage("revamp-runtime", "*", [runtime.port2]);
}, {once: true});
$("runtime").src = "/sandbox";

runtime.port1.onmessage = ({data}) => {
  if (data?.connected) {
    runtimeReady = true;
    return;
  }
  if (!active || data?.runId !== runId) return;
  if (typeof data?.error === "string") {
    lastError = data.error.slice(0, 200);
    stop(`Behavior error: ${lastError}`, true);
    $("fix").hidden = false;
    return;
  }
  if (data?.ready === true && !running) {
    running = true;
    runStart = lastTick = performance.now();
    applyConfig(data.config);
    $("run").disabled = false;
    feedback("Behavior running. " + hintFor(config));
    lookAround();
    return;
  }
  if (!running || !busy || !Array.isArray(data?.lights)) return;
  const lights = data.lights.filter(light => typeof light?.color === "string" &&
    /^#[0-9a-f]{6}$/i.test(light.color) && Number.isInteger(light.brightness) &&
    light.brightness >= 0 && light.brightness <= 100);
  if (!lights.length || lights.length !== data.lights.length) return;
  busy = false;
  const count = lampCount();
  displayAndSend(Array.from({length: count}, (_, i) => data.each ? lights[i] || OFF : lights[0]), frameStarted);
};

// ---------- behavior config: what the code says it needs ----------
function cleanConfig(raw) {
  raw = raw && typeof raw === "object" ? raw : {};
  const text = (value, limit) => typeof value === "string" ? value.slice(0, limit) : "";
  const lamps = Number.isInteger(raw.lamps) ? Math.max(1, Math.min(8, raw.lamps)) : 1;
  return {
    title: text(raw.title, 40), lamps,
    uses: Array.isArray(raw.uses) ? USES.filter(use => raw.uses.includes(use)) : [],
    weather: text(raw.weather, 80),
    stocks: Array.isArray(raw.stocks) ? raw.stocks.filter(s => typeof s === "string").slice(0, 8)
      .map(s => s.toUpperCase().slice(0, 12)) : [],
    phrases: Array.isArray(raw.phrases) ? raw.phrases.filter(s => typeof s === "string").slice(0, 6)
      .map(s => s.slice(0, 40)) : [],
    watch: Array.isArray(raw.watch) ? raw.watch.filter(s => typeof s === "string" && s.trim()).slice(0, 6)
      .map(s => s.trim().slice(0, 60)) : [],
  };
}
const uses = name => config.uses.includes(name);
const usesCamera = () => CAMERA_USES.some(uses);
const privacy = () => uses("scene") ? SHARED : PRIVATE;
const lampCount = () => Math.max(config.lamps, groupLamps || 1);

function hintFor(c) {
  if (c.uses.includes("speech")) return c.phrases[0] ? `Say “${c.phrases[0]}”.` : "Say the phrase out loud.";
  if (c.uses.includes("scene") && c.watch[0]) return `Let the camera see you ${c.watch[0]}. It takes a few seconds to notice.`;
  if (c.uses.includes("objects")) return "Hold the object up where the camera can see it.";
  if (c.uses.includes("face")) return "Look at the lamp, then look away.";
  if (c.uses.includes("hand")) return "Move your hand in the camera view, or try pointer input.";
  if (c.uses.includes("body")) return "Step back so the camera can see your shoulders, then move.";
  if (c.uses.includes("sound")) return "Make some noise.";
  return "";
}

function applyConfig(raw) {
  const before = JSON.stringify([config.weather, config.stocks, config.uses]);
  config = cleanConfig(raw);
  $("behavior-title").textContent = config.title || "JavaScript";
  renderLamps();
  sight.off = false;
  sight.error = sight.scene = "";
  sight.doing.clear();
  syncTracker();
  if (!calibrating && !pointer && !locating) cameraHint(privacy());
  if (JSON.stringify([config.weather, config.stocks, config.uses]) !== before) loadFeed();
  renderNeeds();
}

async function loadFeed() {
  clearInterval(feedTimer);
  feed = {weather: null, stocks: {}, error: ""};
  if (!uses("weather") && !uses("stocks")) return;
  const wanted = config;
  const pull = async () => {
    try {
      if (wanted.uses.includes("weather")) {
        const response = await fetch("/api/data/weather?place=" + encodeURIComponent(wanted.weather));
        if (wanted !== config) return;
        if (response.ok) feed.weather = await response.json();
        else feed.error = (await response.json().catch(() => ({}))).detail || "Weather is unavailable.";
      }
      if (wanted.uses.includes("stocks")) {
        const symbols = wanted.stocks.length ? wanted.stocks : ["SPY"];
        const response = await fetch("/api/data/stocks?symbols=" + encodeURIComponent(symbols.join(",")));
        if (wanted !== config) return;
        if (response.ok) feed.stocks = await response.json();
        else feed.error = "Stock prices are unavailable.";
      }
    } catch {
      feed.error = "Live data could not be loaded. Check the host's Internet connection.";
    }
    if (wanted === config) renderNeeds();
  };
  await pull();
  feedTimer = setInterval(pull, 60000);
}

// Tell the tracker how many lamps there are and which models the behavior needs.
function syncTracker() {
  tracker.lamps = lampCount();
  tracker.zones = lampCount() > 1 ? lampCount() : 0;
  const wanted = ["hand", "body", "face", "objects"].filter(uses);
  if (locating) wanted.push("face");
  tracker.want(wanted.length ? wanted : ["hand", "body"]);
  tracker.draw();
}

function need(label, detail, state, button) {
  const item = document.createElement("div");
  item.className = "need";
  item.dataset.state = state;
  const name = document.createElement("strong");
  name.textContent = label;
  const text = document.createElement("span");
  text.textContent = detail;
  item.append(name, text);
  if (button) {
    const control = document.createElement("button");
    control.type = "button";
    control.textContent = button[0];
    control.onclick = button[1];
    item.append(control);
  }
  return item;
}

// One chip per lamp under the camera view: whether its position is known, and a way to set or clear it.
function renderSpots() {
  const count = lampCount();
  $("spots").replaceChildren(...Array.from({length: count}, (_, i) => {
    const placed = !!tracker.spots[i];
    const chip = document.createElement("div");
    chip.className = "spot";
    chip.dataset.placed = placed;
    const name = document.createElement("strong");
    name.textContent = `Lamp ${i + 1}`;
    const state = document.createElement("span");
    state.textContent = locating?.only === i ? "tap it in the view" : placed ? "in view · drag its ring to move" : "not placed";
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = placed ? "Remove" : "Place";
    button.setAttribute("aria-label", `${placed ? "Remove the position of" : "Place"} lamp ${i + 1}`);
    button.disabled = !!locating;
    button.onclick = placed ? () => removeSpot(i) : () => locateLamps(true, i);
    chip.append(name, state, button);
    return chip;
  }));
}

function removeSpot(i) {
  tracker.spots[i] = null;
  tracker.draw();
  renderNeeds();
  cameraHint(`Lamp ${i + 1} is no longer placed. Select Find lamps to detect it, or Place to tap where it is.`);
}

// With a real lamp and the camera both on, find the lamps once without being asked.
let autoLocated = false;
let liveMode = "";
function autoLocate() {
  if (autoLocated || locating || !socketReady || liveMode === "sim" || !$("camera").srcObject
    || tracker.spots.some(Boolean)) return;
  autoLocated = true;
  locateLamps();
}

function renderNeeds() {
  renderSpots();
  const items = [];
  const cameraOn = !!$("camera").srcObject;
  if (usesCamera()) {
    const what = ["hand", "body", "face", "objects"].filter(uses).concat(uses("scene") ? ["activity"] : []).join(" + ") + " tracking";
    const missing = ["face", "objects"].find(name => uses(name) && tracker.failed[name]);
    const loading = ["face", "objects"].find(name => uses(name) && !tracker.ready(name));
    items.push(cameraOn && missing ? need("Camera", `the ${missing} model is missing. Run ./scripts/fetch-vision.sh on the host`, "error")
      : cameraOn ? need("Camera", loading ? `loading the ${loading} model…` : what, loading ? "loading" : "ready")
      : starting ? need("Camera", "starting…", "loading")
        : pointer && uses("hand") ? need("Camera", "pointer stands in for your hand", "ready")
          : need("Camera", what, "todo", ["Enable camera", () => $("camera-toggle").click()]));
  }
  if (uses("scene")) {
    items.push(sight.error ? need("Activity", sight.error, "error")
      : need("Activity", (sight.scene || `watching for ${config.watch.join(", ") || "what you do"}`)
        + " · a camera snapshot goes to the AI model every couple of seconds",
      sight.scene ? "ready" : running && cameraOn ? "loading" : "todo"));
  }
  if (uses("face") || tracker.spots.some(Boolean)) {
    const found = tracker.spots.slice(0, lampCount()).filter(Boolean).length;
    items.push(need("Lamp positions", found ? `${found} of ${lampCount()} located in the view`
      : "not located, so facing the camera counts as looking", found ? "ready" : "todo",
    locating ? null : ["Find lamps", () => locateLamps()]));
  }
  if (uses("sound") || uses("speech")) {
    const what = [uses("speech") && "speech", uses("sound") && "loudness"].filter(Boolean).join(" + ");
    const ready = (!uses("sound") || ears.sound) && (!uses("speech") || ears.speech);
    items.push(ready ? need("Microphone", "listening for " + what, "ready")
      : need("Microphone", ears.error || what, ears.error ? "error" : "todo",
        ["Enable microphone", () => ears.start({sound: uses("sound"), speech: uses("speech")})]));
  }
  if (uses("weather")) {
    const w = feed.weather;
    items.push(w ? need("Weather", `${w.place} · ${Math.round(w.tempC)}°C ${w.condition}`, "ready")
      : need("Weather", feed.error || `loading ${config.weather || "local weather"}…`, feed.error ? "error" : "todo"));
  }
  if (uses("stocks")) {
    const quotes = Object.entries(feed.stocks);
    items.push(quotes.length
      ? need("Stocks", quotes.map(([symbol, q]) => `${symbol} ${q.up ? "+" : ""}${q.changePercent}%`).join(" · "), "ready")
      : need("Stocks", feed.error || `loading ${(config.stocks.length ? config.stocks : ["SPY"]).join(", ")}…`,
        feed.error ? "error" : "todo"));
  }
  const count = lampCount();
  if (count > 1) {
    const real = groupLamps || 0;
    items.push(need("Lamps", real >= count ? `${count} in a row` : real
      ? `${count} in a row · ${real} real, ${count - real} on screen only` : `${count} in a row · on screen until you join a station`,
    "ready"));
  }
  // A spinner over the camera view while a tracking model downloads and starts.
  const pending = ["face", "objects"].find(name => uses(name) && !tracker.ready(name) && !tracker.failed[name]);
  const note = starting ? "Starting the camera and loading hand tracking…"
    : cameraOn && pending ? `Loading the ${pending === "face" ? "face" : "object"} model. This takes a few seconds the first time.` : "";
  $("view-loading").hidden = !note;
  $("view-loading").lastElementChild.textContent = note;
  $("needs").replaceChildren(...items);
  $("needs").hidden = !items.length;
  $("say-form").hidden = !uses("speech");
  $("see-form").hidden = !uses("objects") && !uses("scene");
  // Behaviors that never look at the camera get the space back.
  $("camera-area").hidden = !!config.uses.length && !usesCamera() && !$("camera").srcObject;
  $("simulate").hidden = !((pointer || !$("camera").srcObject) && (uses("body") || uses("sound") || uses("face")));
  $("sim-look").hidden = !uses("face");
  $("sim-dance").hidden = !uses("body");
  $("sim-clap").hidden = !uses("sound");
}

// ---------- lamps ----------
function renderLamps() {
  const count = lampCount();
  const row = $("lamps");
  if (row.childElementCount !== count) {
    row.replaceChildren(...Array.from({length: count}, (_, i) => {
      const lamp = document.createElement("div");
      lamp.className = "bulb";
      lamp.setAttribute("role", "listitem");
      lamp.append(document.createElement("i"), document.createElement("small"));
      return lamp;
    }));
    lastState = "";
    show(Array(count).fill(OFF));
  }
  [...row.children].forEach((lamp, i) => {
    lamp.dataset.preview = !!station && i >= groupLamps;
  });
  row.dataset.count = count;
}

function show(lights) {
  [...$("lamps").children].forEach((lamp, i) => {
    const light = lights[i] || OFF;
    const glass = lamp.firstElementChild;
    glass.style.backgroundColor = light.brightness ? light.color : "";
    glass.style.opacity = light.brightness ? .35 + .65 * light.brightness / 100 : "";
    glass.style.boxShadow = light.brightness
      ? `0 0 ${Math.round(6 + light.brightness / 2.5)}px ${Math.round(light.brightness / 12)}px ${light.color}99` : "";
    lamp.lastElementChild.textContent = `${light.brightness}%`;
    lamp.dataset.color = light.color;
    lamp.dataset.brightness = light.brightness;
    lamp.setAttribute("aria-label", `Lamp ${i + 1}: ${light.brightness}% ${light.color}`);
  });
}

function connection(message, live = false) {
  $("connection").lastElementChild.textContent = message;
  $("connection").dataset.live = live;
}

function connect() {
  if (!station) return;
  $("station").textContent = `Lamp ${station}`;
  if (!token) {
    connection("Scan an active QR");
    return;
  }
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(`${protocol}//${location.host}/ws/${station}`);
  connection("Connecting…");
  socket.onopen = () => socket.send(JSON.stringify({token}));
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.ready) {
      socketReady = true;
      liveMode = message.mode;
      groupLamps = message.lamps || 1;
      setTimeout(autoLocate, 500);
      const last = Number(station) + groupLamps - 1;
      $("station").textContent = groupLamps > 1 ? `Lamps ${station}–${last}` : `Lamp ${station}`;
      connection(message.mode === "sim" ? "Simulator connected" : groupLamps > 1 ? "Lamps connected" : "Lamp connected", true);
      lastState = "";
      renderLamps();
      syncTracker();
      renderNeeds();
      return;
    }
    const started = receipts.get(message.seq);
    if (started !== undefined) {
      $("latency").textContent = `${Math.round(performance.now() - started)} ms feedback`;
      $("latency").title = `${message.dispatchMs} ms server dispatch. Physical light onset is not measured.`;
      for (const seq of receipts.keys()) {
        if (seq <= message.seq) receipts.delete(seq);
      }
    }
  };
  socket.onclose = ({code}) => {
    socketReady = false;
    receipts.clear();
    if (code === 4001) connection("Assignment ended");
    else if (code === 4002) connection("Lamp already in use");
    else {
      connection("Reconnecting…");
      if (!document.hidden) retry = setTimeout(connect, 1200);
    }
  };
}

// ---------- picking your own lamp, when the host allows it ----------
let pickKey = "";
async function offerLamps() {
  if (document.hidden) return;
  let offer = {open: false, lamps: []};
  try {
    offer = await (await fetch("/api/lamps")).json();
  } catch {}
  const pick = $("pick");
  pick.hidden = !offer.open;
  const key = JSON.stringify([offer, station]);
  if (key === pickKey || document.activeElement === pick) return;
  pickKey = key;
  pick.replaceChildren(new Option(station ? "Switch lamp…" : "Choose your lamp…", ""), ...offer.lamps.map(lamp => {
    const mine = String(lamp.slot) === station;
    const option = new Option(`Lamp ${lamp.slot} · ${lamp.name}` + (mine ? " (yours)" : lamp.taken ? " (in use)"
      : lamp.online ? "" : " (offline)"), lamp.slot);
    option.disabled = mine || lamp.taken;
    return option;
  }));
}
$("pick").onchange = async () => {
  const slot = $("pick").value;
  if (!slot) return;
  try {
    const response = await fetch(`/api/lamps/${slot}/claim`, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That lamp could not be picked.");
    clearTimeout(retry);
    if (socket) {
      socket.onclose = null;
      socket.close();
    }
    socketReady = false;
    groupLamps = 0;
    station = String(data.slot);
    token = data.token;
    window.history.replaceState(null, "", `/lamp/${station}#${token}`);
    carryLamp();
    connect();
  } catch (problem) {
    connection(problem.message);
  }
  $("pick").blur();
  pickKey = "";
  offerLamps();
};
offerLamps();
setInterval(offerLamps, 4000);

function displayAndSend(lights, started, force = false) {
  show(lights);
  if (!socketReady) {
    const age = performance.now() - started;
    if (!station) $("latency").textContent = age < 400 ? `${Math.round(age)} ms preview` : running ? "Running" : "Waiting for input";
    return;
  }
  const real = Array.from({length: groupLamps}, (_, i) => lights[i] || OFF);
  const state = JSON.stringify(real);
  if (!force && (state === lastState || socket.bufferedAmount > 1024)) return;
  lastState = state;
  receipts.set(++sequence, started);
  if (receipts.size > 64) receipts.delete(receipts.keys().next().value);
  socket.send(JSON.stringify({seq: sequence, lights: real}));
}

// ---------- run controls ----------
function stop(message = "Stopped. The lamp is off.", error = false) {
  active = running = busy = false;
  runtime.port1.postMessage({stop: true});
  $("run").disabled = false;
  $("stop").disabled = true;
  displayAndSend(Array(lampCount()).fill(OFF), performance.now(), true);
  feedback(message, error);
}

function run() {
  if (!runtimeReady) return feedback("The isolated runtime is still loading. Try again in a moment.", true);
  if (!code.value.trim()) return feedback("Describe a behavior or load a starter first.", true);
  active = true;
  running = busy = false;
  lastState = "";
  lastError = "";
  $("fix").hidden = true;
  $("run").disabled = true;
  $("stop").disabled = false;
  feedback("Starting behavior…");
  runtime.port1.postMessage({code: code.value, runId: ++runId});
}

function remember(value) {
  if (value === previousCode) return;
  history.push(previousCode);
  if (history.length > 100) history.shift();
  previousCode = value;
  $("undo").disabled = false;
  if (!generating) saveMemory();
}
function replaceCode(value) {
  remember(value);
  code.value = value;
}
code.addEventListener("beforeinput", event => {
  if (event.inputType === "historyUndo") {
    event.preventDefault();
    $("undo").click();
  }
});
code.addEventListener("input", () => remember(code.value));
$("undo").onclick = () => {
  if (!history.length) return;
  previousCode = code.value = history.pop();
  $("undo").disabled = history.length === 0;
  saveMemory();
  feedback("Last edit undone. Select Run to try this version.");
};
$("run").onclick = run;
$("stop").onclick = () => stop();
$("reset").onclick = () => {
  stop("Reset to the hand proximity starter.");
  memory.versions = [];
  replaceCode(starters.proximity || "");
  saveMemory();
  renderVersions();
  latest = {input: emptyInput(), started: performance.now()};
  tracker.region = {...defaultRegion};
  tracker.spots = [];
  applyConfig({lamps: 1, uses: ["hand"], title: "Reach to glow"});
};
document.querySelectorAll("[data-starter]").forEach(button => {
  button.onclick = () => {
    const starter = starters[button.dataset.starter];
    if (starter) {
      replaceCode(starter);
      feedback("Starter loaded. Select Run to try it.");
    }
  };
});

// ---------- prompt to code ----------
async function generate(prompt, error = "") {
  prompt = prompt.trim();
  if (generating || !prompt) return;
  generating = true;
  lastPrompt = prompt;
  if (active) stop("Writing a new behavior…");
  const before = code.value;
  const context = Object.values(starters).includes(before) ? "" : before;
  $("generate").disabled = code.readOnly = true;
  $("fix").hidden = true;
  $("prompt-form").dataset.busy = true;
  status(error ? "Fixing the behavior…" : "Writing your behavior…");
  let written = "";
  let done;
  try {
    const response = await fetch("/api/generate", {
      method: "POST", headers: {"Content-Type": "application/json", "X-Revamp-Session": sessionId},
      body: JSON.stringify({prompt, code: context, error,
        history: context ? memory.versions.slice(-6).map(version => version.prompt) : []}),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(typeof data.detail === "string" ? data.detail : "Describe the behavior in a sentence or two.");
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const {value, done: finished} = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), {stream: !finished});
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.error) throw new Error(event.error);
        if (event.delta) {
          written += event.delta;
          code.value = written;
          code.scrollTop = code.scrollHeight;
        }
        if (event.done) done = event;
      }
      if (finished) break;
    }
    if (!done || !written.trim()) throw new Error("The code writer did not finish. Select Generate to try again.");
    code.value = written.trim();
    code.scrollTop = 0;
    remember(code.value);
    // A fix replaces the version it repaired; anything else is a new step in the history.
    if (error && memory.versions.at(-1)?.prompt === prompt) memory.versions.pop();
    memory.versions = [...memory.versions, {prompt, code: code.value}].slice(-12);
    renderVersions();
    status(`Written by ${WRITERS[done.source] || "the code writer"} in ${(done.ms / 1000).toFixed(1)} s. ` +
      (done.source === "template" ? "The AI writer is offline, so this is a simple template." : "Ask for a change, or edit the code yourself."));
    run();
  } catch (problem) {
    code.value = before;
    status(problem.message || "The behavior could not be written.", true);
  } finally {
    generating = false;
    saveMemory();
    $("generate").disabled = code.readOnly = false;
    $("prompt-form").dataset.busy = false;
  }
}
$("prompt-form").onsubmit = event => {
  event.preventDefault();
  generate($("prompt").value);
};
$("prompt").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("prompt-form").requestSubmit();
  }
});
document.querySelectorAll("[data-idea]").forEach(button => {
  button.onclick = () => {
    $("prompt").value = button.dataset.idea;
    generate(button.dataset.idea);
  };
});
$("fix").onclick = () => generate(lastPrompt || "Fix this behavior so it runs.", lastError || "It did not run.");

// ---------- camera, pointer and microphone ----------
const ears = new Ears(() => renderNeeds());
const tracker = new Tracking($("camera"), $("overlay"), (input, started) => {
  if (!pointer) latest = {input, started};
  else {
    // The pointer only stands in for the hand: the camera still supplies the face and objects.
    const {facePresent, faceX, faceY, headYaw, headPitch, eyesClosed, lookingAt, objects} = input;
    latest = {...latest, input: {...latest.input, facePresent, faceX, faceY, headYaw, headPitch, eyesClosed, lookingAt, objects}};
  }
  for (const name of input.objects) sight.seen.set(normalize(name), started);
  $("tracking").textContent = input.gesture !== "None" ? input.gesture.replaceAll("_", " ") :
    input.handPresent ? "Hand tracked" : input.lookingAt >= 0 ? `Looking at lamp ${input.lookingAt + 1}` :
      input.facePresent ? "Face tracked" : input.posePresent ? "Pose tracked" : "Looking for movement";
}, message => {
  stopCamera();
  cameraHint(message, true);
}, () => renderNeeds());
let pointer = false;
let calibrating = false;
let anchor;
const cameraHint = (message, error = false) => {
  $("camera-hint").textContent = message;
  $("camera-hint").dataset.error = error;
};
function cameraButtons(enabled) {
  $("camera-empty").hidden = enabled || pointer || calibrating || !!locating || starting;
  $("camera-stop").hidden = !enabled;
  renderNeeds();
}
function stopCamera() {
  tracker.stop();
  cameraButtons(false);
  $("tracking").textContent = "Camera off";
  if (!pointer) latest = {input: emptyInput(), started: performance.now()};
}
$("camera-toggle").onclick = async () => {
  $("camera-toggle").disabled = true;
  starting = true;
  cameraButtons(false);
  $("tracking").textContent = "Loading tracking…";
  cameraHint("Allow camera access when prompted.");
  try {
    await tracker.start();
    cameraButtons(!!$("camera").srcObject);
    cameraHint(privacy());
    lookAround();
    setTimeout(autoLocate, 1500);  // give the camera a moment to settle its exposure
  } catch (error) {
    stopCamera();
    const message = error.name === "NotAllowedError" ? "Camera access was denied. Allow it in browser settings or try pointer input."
      : "Could not start tracking. Check camera permissions and install the local MediaPipe assets.";
    cameraHint(message, true);
  } finally {
    $("camera-toggle").disabled = false;
    starting = false;
    renderNeeds();
  }
};
$("camera-stop").onclick = stopCamera;

function interactionMode() {
  $("view").dataset.capture = pointer || calibrating || !!locating;
  $("calibrate").setAttribute("aria-pressed", calibrating);
  $("locate").setAttribute("aria-pressed", !!locating && !locating.byHand);
  $("place").setAttribute("aria-pressed", !!locating?.byHand);
  $("demo").setAttribute("aria-pressed", pointer);
  cameraButtons(!!$("camera").srcObject);
  if (locating) return;
  cameraHint(calibrating ? "Drag a rectangle inside the view to set the active region."
    : pointer ? "Move your pointer or drag a finger in the view. Up is closer, right opens the pinch, holding the mouse button makes a fist."
      : privacy());
}
$("calibrate").onclick = () => {
  calibrating = !calibrating;
  interactionMode();
};
$("demo").onclick = () => {
  pointer = !pointer;
  if (!pointer) latest = {input: emptyInput(), started: performance.now()};
  interactionMode();
};
const view = $("view");
// Which lamp ring is under the pointer, or -1.
function spotAt(event) {
  const p = tracker.point(event);
  const v = tracker.viewport();
  const reach = event.pointerType === "mouse" ? 18 : 28;
  let hit = -1;
  let nearest = reach;
  tracker.spots.slice(0, lampCount()).forEach((spot, i) => {
    if (!spot) return;
    const distance = Math.hypot((p.x - spot.x) * v.w, (p.y - spot.y) * v.h);
    if (distance < nearest) {
      nearest = distance;
      hit = i;
    }
  });
  return hit;
}
let dragging = -1;
// A finger that lands on a ring moves the ring, not the page.
view.addEventListener("touchstart", event => {
  const touch = event.touches[0];
  if (!locating && !calibrating && touch
    && spotAt({clientX: touch.clientX, clientY: touch.clientY, pointerType: "touch"}) >= 0) event.preventDefault();
}, {passive: false});
view.onpointerdown = event => {
  if (locating?.place) {
    const place = locating.place;
    locating.place = null;
    place(tracker.point(event));
    return;
  }
  if (!locating && !calibrating && (dragging = spotAt(event)) >= 0) {
    tracker.held = dragging;
    view.setPointerCapture(event.pointerId);
    view.onpointermove(event);
    return;
  }
  if (calibrating) {
    anchor = tracker.point(event);
    view.setPointerCapture(event.pointerId);
  }
  view.onpointermove(event);
};
view.addEventListener("pointerup", event => view.onpointermove(event));
view.onpointermove = event => {
  const p = tracker.point(event);
  if (dragging >= 0) {
    // A moved ring is where the person says the lamp is; the head direction saved with it no longer applies.
    tracker.spots[dragging] = {x: p.x, y: p.y};
    tracker.draw();
    return;
  }
  if (!locating && !calibrating) view.style.cursor = spotAt(event) >= 0 ? "grab" : "";
  if (calibrating && anchor) {
    if (Math.abs(anchor.x - p.x) > .035 && Math.abs(anchor.y - p.y) > .035) {
      tracker.region = {left: Math.min(anchor.x, p.x), top: Math.min(anchor.y, p.y),
        right: Math.max(anchor.x, p.x), bottom: Math.max(anchor.y, p.y)};
      tracker.draw();
    }
  } else if (pointer) {
    tracker.points = [p];
    tracker.draw();
    latest = {started: performance.now(), input: {...emptyInput(),
      handPresent: true, handInRegion: inside(p, tracker.region), x: p.x, y: p.y,
      proximity: 1 - p.y, pinch: p.x,
      gesture: event.pointerType === "mouse" && event.buttons & 1 ? "Closed_Fist" : "Open_Palm",
      motion: Math.min(1, 8 * Math.hypot(p.x - latest.input.x, p.y - latest.input.y)),
    }};
  }
};
function endPointer(event) {
  if (dragging >= 0) {
    if (event.type === "pointerleave") return;  // the pointer is captured; wait for the release
    cameraHint(`Lamp ${dragging + 1} moved.`);
    dragging = -1;
    tracker.held = -1;
    tracker.draw();
    renderNeeds();
    return;
  }
  if (anchor) {
    anchor = null;
    calibrating = false;
    interactionMode();
  }
  if (pointer && (event.type === "pointerleave" || event.pointerType !== "mouse")) {
    latest = {input: emptyInput(), started: performance.now()};
    tracker.points = [];
    tracker.draw();
  }
}
for (const type of ["pointerup", "pointercancel", "pointerleave"]) view.addEventListener(type, endPointer);

// Stand-ins for a dancing body, a clap and a spoken phrase, for laptops and rehearsals.
const hold = down => event => {
  danceHeld = down;
  try {
    if (down) event.currentTarget.setPointerCapture(event.pointerId);
  } catch {}
};
$("sim-dance").addEventListener("pointerdown", hold(true));
for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) $("sim-dance").addEventListener(type, hold(false));
$("sim-dance").addEventListener("keydown", event => {
  if (event.key === " " || event.key === "Enter") danceHeld = true;
});
$("sim-dance").addEventListener("keyup", () => danceHeld = false);
$("sim-look").addEventListener("pointerdown", event => {
  lookHeld = true;
  try {
    event.currentTarget.setPointerCapture(event.pointerId);
  } catch {}
});
for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) $("sim-look").addEventListener(type, () => lookHeld = false);
$("sim-look").addEventListener("keydown", event => {
  if (event.key === " " || event.key === "Enter") lookHeld = true;
});
$("sim-look").addEventListener("keyup", () => lookHeld = false);
$("sim-clap").onclick = () => ears.clap();
$("see-form").onsubmit = event => {
  event.preventDefault();
  // Typed stand-in for the camera: counts as seen, and as being done, for the next few seconds.
  const text = normalize($("see").value);
  const until = performance.now() + 4000;
  if (text) {
    sight.seen.set(text, until);
    sight.doing.set(text, until);
  }
  $("see").value = "";
};

// ---------- finding the lamps in the camera view ----------
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

// The lamp is switched between red and blue, twice. It is the one compact patch whose tint flips
// with it every time. A person moving, the camera adjusting its exposure and the glow the lamp
// throws on clothes and walls all change brightness, but none of them flips tint the same way.
function lampSpot(shots) {
  if (shots.length < 4 || shots.some(shot => !shot)) return null;
  const [red1, blue1, red2, blue2] = shots.map(shot => shot.tint);
  const {width, height} = shots[0];
  const raw = new Float32Array(width * height);
  for (let i = 0; i < raw.length; i++) {
    raw[i] = Math.max(0, Math.min(red1[i] - blue1[i], red2[i] - blue2[i], red2[i] - blue1[i]));
  }
  // A light blur, so one noisy pixel cannot win.
  const flip = new Float32Array(raw.length);
  let peak = 0;
  let at = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let sum = 0;
      let cells = 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const xx = x + dx;
          const yy = y + dy;
          if (xx < 0 || yy < 0 || xx >= width || yy >= height) continue;
          sum += raw[yy * width + xx];
          cells++;
        }
      }
      const value = flip[y * width + x] = sum / cells;
      if (value > peak) {
        peak = value;
        at = y * width + x;
      }
    }
  }
  if (peak < 36) return null;
  // Grow outwards from the strongest pixel and take the middle of that one patch. The centre of a
  // lit bulb is washed out to white on camera, so the patch is often a ring: gaps of a few pixels
  // are bridged, and the middle of the ring is still the bulb.
  const floor = peak * .4;
  const seen = new Uint8Array(raw.length);
  const queue = [at];
  seen[at] = 1;
  let total = 0;
  let sumX = 0;
  let sumY = 0;
  let cells = 0;
  while (queue.length) {
    const i = queue.pop();
    const x = i % width;
    const y = Math.floor(i / width);
    total += flip[i];
    sumX += flip[i] * (x + .5);
    sumY += flip[i] * (y + .5);
    cells++;
    for (let dy = -2; dy <= 2; dy++) {
      for (let dx = -2; dx <= 2; dx++) {
        const xx = x + dx;
        const yy = y + dy;
        if (xx < 0 || yy < 0 || xx >= width || yy >= height) continue;
        const next = yy * width + xx;
        if (seen[next] || flip[next] < floor) continue;
        seen[next] = 1;
        queue.push(next);
      }
    }
  }
  // Tint flipping across a large part of the picture is the room being lit, not a lamp in view.
  if (cells > raw.length * .25) return null;
  return {x: 1 - sumX / total / width, y: sumY / total / height};
}

// byHand skips the camera detection; only limits the job to one lamp and leaves the others alone.
async function locateLamps(byHand = false, only = null) {
  if (locating) {
    locating.cancelled = true;
    locating.place?.(null);
    return;
  }
  const job = locating = {cancelled: false, place: null, byHand, only};
  const resume = active;
  if (active) stop("Finding your lamps…");
  const count = lampCount();
  const spots = only === null ? Array(count).fill(null) : Array.from({length: count}, (_, i) => i === only ? null : tracker.spots[i] || null);
  const light = (on, color = "#ffffff", brightness = 100) => displayAndSend(Array.from({length: count},
    (_, i) => i === on ? {color, brightness} : OFF), performance.now(), true);
  syncTracker();
  interactionMode();
  renderNeeds();
  // Real lamps in front of the camera: flash each one red and blue and watch for its tint to flip.
  // Dim on purpose, so the bulb keeps its color on camera and the exposure does not swing.
  for (let i = 0; !byHand && i < Math.min(count, groupLamps) && socketReady && $("camera").srcObject && !job.cancelled; i++) {
    cameraHint(`Finding lamp ${i + 1}. Keep still and look at it while it flashes red and blue.`);
    const shots = [];
    const heads = [];
    for (const color of ["#ff0000", "#0000ff", "#ff0000", "#0000ff"]) {
      if (job.cancelled) break;
      light(i, color, 35);
      await wait(650);
      shots.push(tracker.sample());
      if (tracker.face) heads.push(tracker.face);
    }
    const spot = !job.cancelled && lampSpot(shots);
    if (spot) {
      spots[i] = heads.length >= 2 ? {...spot, yaw: heads.reduce((sum, head) => sum + head.yaw, 0) / heads.length,
        pitch: heads.reduce((sum, head) => sum + head.pitch, 0) / heads.length} : spot;
    }
  }
  // Anything the camera could not find (or lamps that only exist on screen) is placed by hand.
  for (let i = 0; i < count && !job.cancelled; i++) {
    if (spots[i] || (only !== null && i !== only)) continue;
    light(i);
    cameraHint(`Tap where lamp ${i + 1} is in the view. It is the one lit white now. Select Find lamps again to skip the rest.`);
    const point = await new Promise(resolve => job.place = resolve);
    if (point) spots[i] = point;
  }
  light(-1);
  // Skipping partway keeps the positions that were already known.
  if (job.cancelled) spots.forEach((spot, i) => spots[i] = spot || tracker.spots[i] || null);
  tracker.spots = spots;
  locating = null;
  syncTracker();
  interactionMode();
  const found = spots.filter(Boolean).length;
  cameraHint(found ? `${found} of ${count} lamps located. Each ring marks a lamp: drag a ring to move it, or remove it below.`
    : "No lamps located.");
  renderNeeds();
  if (resume) run();
}
$("locate").onclick = () => locateLamps();
$("place").onclick = () => locateLamps(true);

// ---------- activity recognition by the vision model ----------
async function lookAround() {
  if (!running || !uses("scene") || sight.busy || sight.off || document.hidden || locating) return;
  const image = tracker.snapshot();
  if (!image) return;
  const wanted = config;
  sight.busy = true;
  try {
    const response = await fetch("/api/scene", {
      method: "POST", headers: {"Content-Type": "application/json", "X-Revamp-Session": sessionId},
      body: JSON.stringify({image, watch: config.watch}),
    });
    if (wanted !== config) return;
    if (response.ok) {
      const result = await response.json();
      const now = performance.now();
      sight.scene = result.summary || "";
      sight.error = "";
      // Each look replaces the last: an activity that has stopped switches off right away.
      for (const label of config.watch) sight.doing.delete(normalize(label));
      for (const label of result.seen || []) sight.doing.set(normalize(label), now);
    } else if (response.status !== 429) {
      sight.error = (await response.json().catch(() => ({}))).detail || "Activity detection is unavailable.";
      sight.off = response.status === 503;
    }
  } catch {
    sight.error = "Activity detection could not reach the host.";
  } finally {
    sight.busy = false;
  }
  if (wanted === config) renderNeeds();
  // Look again as soon as this answer is in, so the lamp follows within a couple of seconds.
  clearTimeout(sight.next);
  sight.next = setTimeout(lookAround, 600);
}
setInterval(() => {
  if (!sight.busy) lookAround();
}, 3000);

function nearLamp(input, count) {
  if (!input.handPresent) return -1;
  const spots = tracker.spots.slice(0, count);
  if (!spots.some(Boolean)) return Math.min(count - 1, Math.floor(input.x * count));
  let best = -1;
  let nearest = .2;
  spots.forEach((spot, i) => {
    const gap = spot ? Math.hypot(spot.x - input.x, spot.y - input.y) : Infinity;
    if (gap < nearest) {
      best = i;
      nearest = gap;
    }
  });
  return best;
}
const sightLog = (log, now) => {
  for (const [text, at] of log) if (now - at > 12000) log.delete(text);
  return [...log].map(([text, at]) => ({text, age: Math.max(0, (now - at) / 1000)}));
};
$("say-form").onsubmit = event => {
  event.preventDefault();
  ears.say($("say").value);
  $("say").value = "";
};

// ---------- main loop ----------
const number = value => Number(value).toFixed(2);
let lastSignals = 0;
function showSignals(input, now) {
  if (now - lastSignals < 180) return;
  lastSignals = now;
  const parts = [];
  if (uses("hand")) {
    parts.push(input.handPresent ? `hand x ${number(input.x)} · closeness ${number(input.proximity)} · pinch ${number(input.pinch)}`
      + (input.gesture !== "None" ? ` · ${input.gesture.replaceAll("_", " ")}` : "") : "no hand in view");
  }
  if (uses("face")) {
    parts.push(!input.facePresent ? "no face in view" : (input.lookingAt >= 0 ? `looking at lamp ${input.lookingAt + 1}` : "looking away")
      + ` · head ${number(input.headYaw)}, ${number(input.headPitch)}` + (input.eyesClosed ? " · eyes closed" : ""));
  }
  if (uses("objects")) parts.push(input.seenLog.some(entry => entry.age < 2)
    ? "sees " + input.seenLog.filter(entry => entry.age < 2).map(entry => entry.text).join(", ") : "nothing recognised");
  if (uses("scene")) parts.push(input.scene ? `scene: ${input.scene}` : "waiting for the first look…");
  if (uses("body")) parts.push(`dance ${number(input.dance)}`);
  if (uses("sound")) parts.push(`volume ${number(input.volume)}${input.clap ? " · clap!" : ""}`);
  if (uses("speech")) parts.push(input.speech ? `heard “${input.speech}”` : "listening…");
  $("signals").textContent = running ? parts.join("  |  ") : "";
}

function animate(time) {
  if (running && !busy && time - lastFrame >= 33) {
    busy = true;
    lastFrame = time;
    frameStarted = latest.started;
    const now = performance.now();
    simulatedDance += ((danceHeld ? 1 : 0) - simulatedDance) * (danceHeld ? .12 : .06);
    const input = {
      ...latest.input, ...ears.state(now),
      time: (now - runStart) / 1000, dt: Math.min(.25, Math.max(0, (now - lastTick) / 1000)),
      lamps: lampCount(), weather: feed.weather, stocks: feed.stocks,
      lampSpots: Array.from({length: lampCount()}, (_, i) => {
        const spot = tracker.spots[i];
        return spot ? {x: spot.x, y: spot.y} : null;
      }),
      scene: sight.scene, seenLog: sightLog(sight.seen, now), doingLog: sightLog(sight.doing, now),
    };
    input.nearLamp = nearLamp(input, input.lamps);
    if (lookHeld) {
      input.facePresent = true;
      input.lookingAt = 0;
    }
    if (simulatedDance > .01) {
      input.dance = Math.max(input.dance, Math.round(simulatedDance * 1000) / 1000);
      input.posePresent = input.poseInRegion = true;
    }
    lastTick = now;
    showSignals(input, now);
    runtime.port1.postMessage({input});
  }
  requestAnimationFrame(animate);
}

renderLamps();
renderNeeds();
renderVersions();
if (memory.code) {
  previousCode = code.value = memory.code;
  feedback("Picked up where you left off. Select Run to start it, or ask for a change.");
}
requestAnimationFrame(animate);
fetch("/api/starters").then(response => response.json()).then(data => {
  starters = data;
  if (!code.value) previousCode = code.value = data.proximity;
}).catch(() => feedback("Could not load starter behaviors. Reload to try again.", true));
connect();
function suspend() {
  stopCamera();
  ears.stop();
  if (active) stop();
  clearTimeout(retry);
  socket?.close();
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) suspend();
  else if (station && token && (!socket || socket.readyState >= WebSocket.CLOSING)) connect();
});
window.addEventListener("pagehide", suspend);
