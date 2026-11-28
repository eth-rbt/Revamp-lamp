import variant from "@jitl/quickjs-singlefile-browser-release-sync";
import {newQuickJSWASMModuleFromVariant} from "quickjs-emscripten-core";

const engine = newQuickJSWASMModuleFromVariant(variant);
let vm;
let deadline = Infinity;

const library = `
function mix(a, b, ratio) {
  const t = Math.max(0, Math.min(1, ratio));
  return "#" + [1, 3, 5].map(i => {
    const start = parseInt(a.slice(i, i + 2), 16);
    const end = parseInt(b.slice(i, i + 2), 16);
    return Math.round(start + (end - start) * t).toString(16).padStart(2, "0");
  }).join("");
}
const __tick = input => {
  const result = behavior(Object.freeze(input));
  if (!result || typeof result.color !== "string" ||
      !/^#[0-9a-f]{6}$/i.test(result.color) || !Number.isFinite(result.brightness)) {
    return "";
  }
  return JSON.stringify({
    color: result.color,
    brightness: Math.round(Math.max(0, Math.min(100, result.brightness)))
  });
};
`;

function evaluate(source) {
  deadline = performance.now() + 24;
  const result = vm.evalCode(source, "behavior.js");
  if (result.error) {
    result.error.dispose();
    throw new Error(performance.now() >= deadline
      ? "Behavior exceeded its time limit."
      : "JavaScript could not run. Check the function and its syntax.");
  }
  try {
    if (vm.typeof(result.value) === "string") return vm.getString(result.value);
  } finally {
    result.value.dispose();
  }
}

self.onmessage = async ({data}) => {
  try {
    if (typeof data.code === "string") {
      const module = await engine;
      vm = module.newContext();
      vm.runtime.setMemoryLimit(8 * 1024 * 1024);
      vm.runtime.setMaxStackSize(256 * 1024);
      vm.runtime.setInterruptHandler(() => performance.now() >= deadline);
      const kind = evaluate('"use strict";\n' + library + data.code + "\n;typeof behavior");
      if (kind !== "function") throw new Error("Define a behavior(input) function.");
      self.postMessage({ready: true});
    } else {
      const output = evaluate(`__tick(${JSON.stringify(data.input)})`);
      if (!output) throw new Error("Return a hex color and a numeric brightness.");
      self.postMessage({light: JSON.parse(output)});
    }
  } catch (error) {
    self.postMessage({error: String(error.message || error).slice(0, 180)});
  }
};
