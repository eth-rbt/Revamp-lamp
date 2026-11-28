const $ = id => document.getElementById(id);
let key = sessionStorage.getItem("revamp-host") || "";
let inventory = [];
let qrUrl;
let authenticated = false;
let refreshVersion = 0;
const cards = new Map();

function message(text, error = false) {
  $("host-message").textContent = text;
  $("host-message").dataset.error = error;
}
async function request(path, method = "GET", body) {
  const response = await fetch("/api/host" + path, {
    method,
    headers: {Authorization: "Bearer " + key, ...(body ? {"Content-Type": "application/json"} : {})},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    if (response.status === 401) lock();
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "The host request could not be completed.");
  }
  return path.endsWith("/qr") ? response.blob() : response.json();
}

function lock() {
  key = "";
  authenticated = false;
  refreshVersion++;
  sessionStorage.removeItem("revamp-host");
  $("unlock").hidden = false;
  $("controls").hidden = true;
  $("register").hidden = true;
  $("backend").dataset.live = false;
  $("backend").lastElementChild.textContent = "Locked";
  $("share").close();
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function action(text, callback) {
  const button = element("button", text);
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    try {
      await callback();
    } catch (error) {
      message(error.message, true);
    } finally {
      button.disabled = false;
    }
  };
  return button;
}

async function share(slot, url) {
  const svg = await request(`/lamps/${slot}/qr`);
  if (qrUrl) URL.revokeObjectURL(qrUrl);
  qrUrl = URL.createObjectURL(svg);
  $("qr").src = qrUrl;
  $("share-title").textContent = `Share lamp ${slot}`;
  $("invite").href = url;
  $("invite").textContent = url;
  $("share").showModal();
}

$("share").addEventListener("close", () => {
  if (qrUrl) URL.revokeObjectURL(qrUrl);
  qrUrl = undefined;
  $("qr").removeAttribute("src");
  $("invite").removeAttribute("href");
  $("invite").textContent = "";
});
$("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText($("invite").href);
    $("copy").textContent = "Copied";
    setTimeout(() => $("copy").textContent = "Copy link", 1000);
  } catch {
    $("invite").focus();
  }
};

function makeCard(slot) {
  const base = `/lamps/${slot}`;
  const card = element("article", null, "card");
  const heading = element("div", null, "card-heading");
  const status = element("span", null, "chip");
  heading.append(element("h2", `Lamp ${slot}`), status);
  const device = element("p");
  const telemetry = element("p");
  const owner = element("p");
  const name = element("input");
  name.placeholder = "Participant name";
  name.setAttribute("aria-label", `Participant name for lamp ${slot}`);
  name.maxLength = 60;
  const tools = element("div", null, "host-tools");
  const test = action("Test light", async () => {
    await request(base + "/test", "POST", {color: "#a36cff", brightness: 65});
    message(`Test light queued for lamp ${slot}.`);
    await refresh();
  });
  const off = action("Turn off", async () => {
    await request(base + "/test", "POST", {color: "#ffffff", brightness: 0});
    await refresh();
  });
  const assign = action("Assign & share", async () => {
    const participant = name.value.trim();
    if (!participant) {
      name.focus();
      throw new Error("Enter a participant name.");
    }
    const data = await request(base + "/assignment", "PUT", {participant});
    name.value = "";
    await refresh();
    await share(slot, data.url);
  });
  const qr = action("Show QR", async () => {
    const data = await request(base + "/assignment");
    await share(slot, data.url);
  });
  const release = action("Release", async () => {
    await request(base + "/assignment", "DELETE");
    await refresh();
  });
  tools.append(test, off, assign, qr, release);
  card.append(heading, device, telemetry, owner, name, tools);
  $("lamps").append(card);
  return {status, device, telemetry, owner, name, test, off, assign, qr, release};
}

function updateCard(lamp) {
  if (!cards.has(lamp.slot)) cards.set(lamp.slot, makeCard(lamp.slot));
  const c = cards.get(lamp.slot);
  const registered = Boolean(lamp.id);
  c.status.textContent = lamp.online ? "Online" : registered ? "Offline" : "Unregistered";
  c.device.textContent = registered ? `${lamp.id} · ${lamp.address}` : "Discover and register a bulb to use this slot.";
  c.telemetry.textContent = lamp.error ? `Dispatch error · ${lamp.error}`
    : lamp.dispatchMs == null ? "No dispatch timing yet"
      : `${lamp.dispatchMs} ms dispatch · ${lamp.state.brightness}% brightness`;
  c.telemetry.hidden = !registered;
  c.owner.textContent = lamp.participant ? `${lamp.participant} · ${lamp.connected ? "Connected" : "Waiting to join"}` : "Unassigned";
  c.owner.hidden = !registered;
  c.name.hidden = c.assign.hidden = !registered || Boolean(lamp.participant);
  c.test.hidden = c.off.hidden = !registered || lamp.connected;
  c.qr.hidden = c.release.hidden = !lamp.participant;
}

async function refresh() {
  const version = ++refreshVersion;
  const status = await request("/lamps");
  if (version !== refreshVersion) return;
  authenticated = true;
  $("unlock").hidden = true;
  $("controls").hidden = false;
  $("backend").dataset.live = true;
  $("backend").lastElementChild.textContent = status.mode === "sim" ? "Simulation" : "AiDot LAN";
  $("address-label").hidden = status.mode === "sim";
  status.lamps.forEach(updateCard);
}

$("unlock").onsubmit = async event => {
  event.preventDefault();
  key = $("key").value;
  try {
    await refresh();
    sessionStorage.setItem("revamp-host", key);
    $("key").value = "";
    message("");
  } catch (error) {
    message(error.message, true);
  }
};
$("lock").onclick = () => {
  lock();
  message("");
};
$("discover").onclick = async () => {
  $("discover").disabled = true;
  message("Looking for workshop bulbs…");
  try {
    inventory = await request("/discover", "POST");
    $("device").replaceChildren(...inventory.map(device =>
      new Option(`${device.name}${device.address ? " · " + device.address : ""}`, device.id)));
    $("register").hidden = !inventory.length;
    $("device").onchange();
    message(inventory.length ? `Found ${inventory.length} bulb records.` : "No provisioned bulbs were found.");
  } catch (error) {
    message(error.message, true);
  } finally {
    $("discover").disabled = false;
  }
};
$("device").onchange = () => {
  const address = inventory.find(item => item.id === $("device").value)?.address;
  $("address").value = address === "Simulator" ? "" : address || "";
};
$("slot").replaceChildren(...Array.from({length: 8}, (_, i) => new Option(`Lamp ${i + 1}`, i + 1)));
$("register").onsubmit = async event => {
  event.preventDefault();
  try {
    await request(`/lamps/${$("slot").value}`, "PUT", {
      device_id: $("device").value, address: $("address").value.trim(),
    });
    await refresh();
    message("Bulb registered.");
  } catch (error) {
    message(error.message, true);
  }
};
$("session").onclick = async () => {
  if (!window.confirm("Start a new session and end every current lamp assignment?")) return;
  try {
    await request("/session", "POST");
    await refresh();
    message("New session started. Previous QR codes have expired.");
  } catch (error) {
    message(error.message, true);
  }
};

if (key) refresh().catch(error => message(error.message, true));
setInterval(() => {
  if (authenticated && !document.hidden) refresh().catch(error => message(error.message, true));
}, 1200);
