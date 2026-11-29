const $ = id => document.getElementById(id);
const box = $("brief");
const note = $("note");
let original = box.defaultValue;

// Arriving from a lamp's Playground brings that lamp's link along. Trade it for the workshop link and
// kit code, and put them in the message, so nobody has to type or even see a code.
const [slot, token] = location.hash.slice(1).split(".");
if (slot && token) {
  history.replaceState(null, "", location.pathname);  // keep the lamp link out of the address bar
  try {
    const response = await fetch("/api/kit/invite", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({slot: Number(slot), token}),
    });
    if (response.ok) {
      const invite = await response.json();
      const mine = invite.lamps.length > 1 ? `Lamps ${invite.lamps[0]} to ${invite.lamps.at(-1)}` : `Lamp ${invite.lamps[0]}`;
      const manual = "I will enter the workshop link and kit code on that page myself, so never ask me for them.";
      if (original.includes(manual)) {
        box.value = original = original.replace(manual,
          `Before starting the studio, fetch the workshop's bulbs by running: python lamp.py workshop ${invite.link} ${invite.code}\n\n`
          + `My lamp is ${mine}. Remind me to tick it under "Which lamps do you want to use?" on that page.`);
        $("connect-how").textContent = `Nothing to type. The message in step 3 already holds this workshop's link and kit code, so your agent fetches the bulbs. On the local page, tick ${mine} and it lights up.`;
        $("connect-hint").textContent = "The workshop site lets go of your lamp while your laptop drives it, and takes it back when you stop.";
      }
    }
  } catch {}
}

function say(text, error = false) {
  note.textContent = text;
  note.dataset.error = error;
}

async function copy(text, field) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // No clipboard permission, or not a secure origin: fall back to a selection.
    const target = field || Object.assign(document.createElement("textarea"), {value: text});
    if (!field) document.body.append(target);
    target.select();
    const copied = document.execCommand("copy");
    if (!field) target.remove();
    return copied;
  }
}

$("copy").addEventListener("click", async () => {
  const copied = await copy(box.value, box);
  say(copied ? "Copied. Paste it as the first message to your agent."
    : "Copying is blocked here. The text is selected: copy it with your keyboard.", !copied);
});

$("reset").addEventListener("click", () => {
  box.value = original;
  say("Message restored.");
});

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const copied = await copy(button.previousElementSibling.textContent);
    button.textContent = copied ? "Copied" : "Select it";
    setTimeout(() => { button.textContent = "Copy"; }, 1600);
  });
}
