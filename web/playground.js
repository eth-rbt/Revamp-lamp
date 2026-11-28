import {Tracking, defaultRegion, emptyInput, inside} from "./tracking.js";

const $ = id => document.getElementById(id);
const code = $("code");
const token = location.hash.slice(1);
const station = location.pathname.match(/^\/lamp\/([1-8])$/)?.[1];
const feedback = (message, error = false) => {
  $("feedback").textContent = message;
  $("feedback").dataset.error = error;
};
let starters = {};
let history = [];
let previousCode = "";
let active = false;
let runId = 0;
let running = false;
let busy = false;
let runtimeReady = false;
let latest = {input: emptyInput(), started: performance.now()};
let frameStarted = 0;
let lastFrame = -Infinity;
let lastState = "";
let socket;
let socketReady = false;
let retry;
let sequence = 0;
const receipts = new Map();
const off = {color: "#ffffff", brightness: 0};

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
    stop(`Behavior error: ${data.error.slice(0, 200)}`, true);
    return;
  }
  if (data?.ready === true && !running) {
    running = true;
    $("run").disabled = false;
    feedback("Behavior running. Move in the camera region or try pointer input.");
    return;
  }
  if (!running || !busy) return;
  const {color, brightness} = data?.light || {};
  if (typeof color !== "string" || !/^#[0-9a-f]{6}$/i.test(color) ||
      !Number.isInteger(brightness) || brightness < 0 || brightness > 100) return;
  busy = false;
  displayAndSend({color, brightness}, frameStarted);
};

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
      connection(message.mode === "sim" ? "Simulator connected" : "Lamp connected", true);
      lastState = "";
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

function displayAndSend(light, started, force = false) {
  const state = `${light.color}:${light.brightness}`;
  $("swatch").style.backgroundColor = light.brightness ? light.color : "#dedbe4";
  $("swatch").style.boxShadow = light.brightness
    ? `0 0 ${Math.round(light.brightness / 4)}px ${light.color}88` : "";
  $("color").textContent = light.color.toUpperCase();
  $("brightness").textContent = `${light.brightness}% brightness`;
  if (!socketReady) {
    if (!station) $("latency").textContent = `${Math.round(performance.now() - started)} ms preview`;
    return;
  }
  if (!force && (state === lastState || socket.bufferedAmount > 512)) return;
  lastState = state;
  receipts.set(++sequence, started);
  if (receipts.size > 64) receipts.delete(receipts.keys().next().value);
  socket.send(JSON.stringify({seq: sequence, light}));
}

function stop(message = "Stopped. The lamp is off.", error = false) {
  active = running = busy = false;
  runtime.port1.postMessage({stop: true});
  $("run").disabled = false;
  $("stop").disabled = true;
  displayAndSend(off, performance.now(), true);
  feedback(message, error);
}

function remember(value) {
  if (value === previousCode) return;
  history.push(previousCode);
  if (history.length > 100) history.shift();
  previousCode = value;
  $("undo").disabled = false;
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
  feedback("Last edit undone. Select Run to try this version.");
};
$("run").onclick = () => {
  if (!runtimeReady) return feedback("The isolated runtime is still loading. Try again in a moment.", true);
  if (!code.value.trim()) return feedback("Load a starter or enter a behavior first.", true);
  active = true;
  running = busy = false;
  lastState = "";
  $("run").disabled = true;
  $("stop").disabled = false;
  feedback("Starting behavior…");
  runtime.port1.postMessage({code: code.value, runId: ++runId});
};
$("stop").onclick = () => stop();
$("reset").onclick = () => {
  stop("Reset to the hand proximity starter.");
  replaceCode(starters.proximity || "");
  latest = {input: emptyInput(), started: performance.now()};
  tracker.region = {...defaultRegion};
  tracker.draw();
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

$("prompt-form").onsubmit = async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  try {
    const response = await fetch("/api/generate", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({prompt: $("prompt").value}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Enter a short description.");
    replaceCode(data.code);
    feedback("Behavior generated. Edit the code or select Run to try it.");
  } catch (error) {
    feedback(error.message, true);
  } finally {
    button.disabled = false;
  }
};

const tracker = new Tracking($("camera"), $("overlay"), (input, started) => {
  if (!pointer) latest = {input, started};
  $("tracking").textContent = input.gesture !== "None" ? input.gesture.replaceAll("_", " ") :
    input.handPresent ? "Hand tracked" : input.posePresent ? "Pose tracked" : "Looking for movement";
}, message => {
  stopCamera();
  cameraHint(message, true);
});
let pointer = false;
let calibrating = false;
let anchor;
const cameraHint = (message, error = false) => {
  $("camera-hint").textContent = message;
  $("camera-hint").dataset.error = error;
};
function cameraButtons(enabled) {
  $("camera-empty").hidden = enabled || pointer || calibrating;
  $("camera-stop").hidden = !enabled;
}
function stopCamera() {
  tracker.stop();
  cameraButtons(false);
  $("tracking").textContent = "Camera off";
  if (!pointer) latest = {input: emptyInput(), started: performance.now()};
}
$("camera-toggle").onclick = async () => {
  $("camera-toggle").disabled = true;
  $("tracking").textContent = "Loading tracking…";
  cameraHint("Allow camera access when prompted.");
  try {
    await tracker.start();
    cameraButtons(!!$("camera").srcObject);
    cameraHint("Camera frames stay on this device.");
  } catch (error) {
    stopCamera();
    const message = error.name === "NotAllowedError" ? "Camera access was denied. Allow it in browser settings or try pointer input."
      : "Could not start tracking. Check camera permissions and install the local MediaPipe assets.";
    cameraHint(message, true);
  } finally {
    $("camera-toggle").disabled = false;
  }
};
$("camera-stop").onclick = stopCamera;

function interactionMode() {
  $("view").dataset.capture = pointer || calibrating;
  $("calibrate").setAttribute("aria-pressed", calibrating);
  $("demo").setAttribute("aria-pressed", pointer);
  cameraButtons(!!$("camera").srcObject);
  cameraHint(calibrating ? "Drag a rectangle inside the view to set the active region."
    : pointer ? "Move your pointer or drag a finger in the region. Move upward for proximity and right for pinch."
      : "Camera frames stay on this device.");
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
view.onpointerdown = event => {
  if (calibrating) {
    anchor = tracker.point(event);
    view.setPointerCapture(event.pointerId);
  }
  view.onpointermove(event);
};
view.onpointermove = event => {
  const p = tracker.point(event);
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
      proximity: 1 - p.y, pinch: p.x, gesture: "Open_Palm",
      motion: Math.min(1, 8 * Math.hypot(p.x - latest.input.x, p.y - latest.input.y)),
    }};
  }
};
function endPointer(event) {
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

function animate(time) {
  if (running && !busy && time - lastFrame >= 33) {
    busy = true;
    lastFrame = time;
    frameStarted = latest.started;
    runtime.port1.postMessage({input: latest.input});
  }
  requestAnimationFrame(animate);
}
requestAnimationFrame(animate);
fetch("/api/starters").then(response => response.json()).then(data => {
  starters = data;
  if (!code.value) previousCode = code.value = data.proximity;
}).catch(() => feedback("Could not load starter behaviors. Reload to try again.", true));
connect();
function suspend() {
  stopCamera();
  if (active) stop();
  clearTimeout(retry);
  socket?.close();
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) suspend();
  else if (station && token && (!socket || socket.readyState >= WebSocket.CLOSING)) connect();
});
window.addEventListener("pagehide", suspend);
