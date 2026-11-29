const $ = id => document.getElementById(id);
let version = -1;
let busy = false;

function drawLamps(lamps) {
  const row = $("lamps");
  if (row.childElementCount !== lamps.length) {
    row.replaceChildren(...lamps.map(() => {
      const bulb = document.createElement("div");
      bulb.className = "bulb";
      bulb.setAttribute("role", "listitem");
      bulb.append(document.createElement("i"), document.createElement("small"));
      return bulb;
    }));
    row.dataset.count = lamps.length;
  }
  lamps.forEach((lamp, i) => {
    const bulb = row.children[i];
    const glass = bulb.firstElementChild;
    const on = lamp.brightness > 0;
    glass.style.backgroundColor = on ? lamp.color : "";
    glass.style.opacity = on ? .35 + .65 * lamp.brightness / 100 : "";
    glass.style.boxShadow = on
      ? `0 0 ${Math.round(6 + lamp.brightness / 2.5)}px ${Math.round(lamp.brightness / 12)}px ${lamp.color}99` : "";
    bulb.lastElementChild.textContent = `${lamp.brightness}%`;
    bulb.dataset.online = lamp.online;
    bulb.dataset.brightness = lamp.brightness;
    bulb.title = lamp.name;
    bulb.setAttribute("aria-label", `${lamp.name}: ${lamp.brightness}% ${lamp.color}`);
  });
}

let choiceKey = "";
function drawChoices(choices) {
  $("choose").hidden = choices.length < 2;
  const key = JSON.stringify(choices);
  if (key === choiceKey) return;   // keep ticks the person is in the middle of making
  choiceKey = key;
  $("choices").replaceChildren(...choices.map(choice => {
    const label = document.createElement("label");
    const box = Object.assign(document.createElement("input"), {type: "checkbox", value: choice.id, checked: choice.chosen});
    label.append(box, choice.name);
    return label;
  }));
}

// The connect instructions: which steps are behind us, and which one is next.
function drawGuide(state, forced) {
  const real = state.lamps.filter(() => !state.simulated);
  const live = real.length > 0 && state.lamps.every(lamp => lamp.online);
  const picked = state.signedIn && (state.choices.length === 1 || state.choices.some(choice => choice.chosen));
  const done = {power: live, keys: state.signedIn, pick: picked, live};
  $("guide-steps").hidden = forced || live;
  $("guide-done").hidden = !(forced || live);
  $("guide-heading").textContent = live ? "Light bulb connected" : "Connect your light bulb";
  $("guide-done").textContent = forced ? "Running with simulated lamps. Start the studio without --sim to connect a real bulb."
    : `This page is driving ${real.length === 1 ? "your real bulb" : `your ${real.length} real bulbs`}. Close this page’s program to hand ${real.length === 1 ? "it" : "them"} back.`;
  $("guide-keys").innerHTML = state.account
    ? "Select <em>Find my lightbulbs</em> below. It signs in with the AiDot account saved on this laptop."
    : "Fill in <em>Get the workshop’s bulbs</em> below with the workshop link and the kit code. Your host has both. No host? Use <em>Or sign in to AiDot</em> with the account the bulb is paired to.";
  let next = true;
  for (const step of $("guide-steps").children) {
    const finished = done[step.dataset.step];
    // Step 1 cannot be checked from here, so it reads as the thing to do until the bulb answers.
    step.dataset.state = finished ? "done" : next || step.dataset.step === "power" ? "now" : "todo";
    if (!finished && step.dataset.step !== "power") next = false;
  }
}

function setStatus(text, live, error = false) {
  const status = $("status");
  status.lastElementChild.textContent = text;
  status.dataset.live = live;
  status.dataset.error = error;
}

function draw(state) {
  if (state.version !== version && "code" in state) {
    version = state.version;
    $("title").firstChild.textContent = state.title;
    $("description").textContent = state.description || "No description yet. The first line of behavior.py, in triple quotes, shows here.";
    $("code").textContent = state.code;
    document.title = `${state.title} · REVAMP Lamp`;
  }
  drawLamps(state.lamps);
  $("note").textContent = state.note;
  $("notice").textContent = state.notice;
  $("mode").textContent = state.simulated ? "Simulated" : `${state.lamps.length} bulb${state.lamps.length === 1 ? "" : "s"}`;
  $("error").hidden = !state.error;
  $("error").textContent = state.error;
  const forced = state.notice.startsWith("Simulated");
  $("find").hidden = !state.account || forced;
  $("login").hidden = $("workshop").hidden = state.signedIn || state.account || forced;
  drawChoices(state.choices);
  drawGuide(state, forced);
  $("stop").disabled = !state.running;
  if (state.error) setStatus("Error", false, true);
  else if (state.running) setStatus("Running", true);
  else setStatus(state.finished ? "Finished" : "Stopped", false);
}

async function poll() {
  if (!busy) {
    try {
      const response = await fetch(`/state?have=${version}`);
      draw(await response.json());
    } catch {
      setStatus("Studio not running", false, true);
    }
  }
  setTimeout(poll, document.hidden ? 1000 : 100);
}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {}),
  });
  return response.json();
}

$("run").addEventListener("click", () => post("/run"));
$("stop").addEventListener("click", () => post("/stop"));

$("choose").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  try {
    await post("/lamps", {ids: [...$("choices").querySelectorAll("input:checked")].map(box => box.value)});
  } finally {
    button.disabled = false;
  }
});

for (const [id, path, waiting] of [["find", "/find", "Asking AiDot for your bulbs…"],
  ["login", "/login", "Asking AiDot for your bulbs…"],
  ["workshop", "/workshop", "Asking the workshop for its bulbs…"]]) $(id).addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  const hint = form.querySelector(".hint");
  button.disabled = busy = true;
  hint.textContent = waiting;
  hint.classList.remove("error");
  try {
    const reply = await post(path, Object.fromEntries(new FormData(form)));
    if (reply.error) throw new Error(reply.error);
    form.reset();
    if (id === "find") hint.textContent = `Found ${reply.count} bulb${reply.count === 1 ? "" : "s"} on the account.`;
  } catch (problem) {
    hint.textContent = problem.message || "Sign-in failed.";
    hint.classList.add("error");
  } finally {
    button.disabled = busy = false;
  }
});

poll();
