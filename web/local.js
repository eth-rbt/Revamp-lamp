const $ = id => document.getElementById(id);
const box = $("brief");
const note = $("note");
const original = box.defaultValue;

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
