import variant from "@jitl/quickjs-singlefile-browser-release-sync";
import {newQuickJSWASMModuleFromVariant} from "quickjs-emscripten-core";

const engine = newQuickJSWASMModuleFromVariant(variant);
let vm;
let deadline = Infinity;

const library = `
let __in = {time: 0, dt: 0, heardLog: []};
const __smooth = Object.create(null);
function clamp(n, min = 0, max = 1) {
  n = Number(n);
  return Number.isFinite(n) ? Math.max(min, Math.min(max, n)) : min;
}
function lerp(a, b, t) { return a + (b - a) * clamp(t); }
function mix(a, b, ratio) {
  const t = clamp(ratio);
  return "#" + [1, 3, 5].map(i => {
    const start = parseInt(a.slice(i, i + 2), 16);
    const end = parseInt(b.slice(i, i + 2), 16);
    return Math.round(start + (end - start) * t).toString(16).padStart(2, "0");
  }).join("");
}
function hsl(h, s = 100, l = 50) {
  h = ((Number(h) % 360) + 360) % 360; s = clamp(s / 100); l = clamp(l / 100);
  const a = s * Math.min(l, 1 - l);
  const f = n => {
    const k = (n + h / 30) % 12;
    return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)))).toString(16).padStart(2, "0");
  };
  return "#" + f(0) + f(8) + f(4);
}
function smooth(name, target, seconds = 1) {
  target = Number(target);
  if (!Number.isFinite(target)) target = 0;
  const now = Number.isFinite(__smooth[name]) ? __smooth[name] : 0;
  const step = seconds > 0 ? 1 - Math.exp(-3 * __in.dt / seconds) : 1;
  return __smooth[name] = Math.abs(target - now) < 0.001 ? target : now + (target - now) * step;
}
function pulse(hz = 1) { return 0.5 + 0.5 * Math.sin(2 * Math.PI * hz * __in.time); }
function heard(phrase, seconds = 3) {
  const wanted = String(phrase).toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/ +/g, " ").trim();
  return !!wanted && __in.heardLog.some(entry => entry.age <= seconds && entry.text.includes(wanted));
}
const __norm = text => String(text).toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/ +/g, " ").trim();
const __logged = (log, text, seconds) => {
  const wanted = __norm(text);
  return !!wanted && (log || []).some(entry => entry.age <= seconds && entry.text.includes(wanted));
};
function sees(thing, seconds = 2) { return __logged(__in.seenLog, thing, seconds); }
function doing(activity, seconds = 8) { return __logged(__in.doingLog, activity, seconds); }
const __light = value => {
  if (!value || typeof value.color !== "string" || !/^#[0-9a-f]{6}$/i.test(value.color)) return null;
  const level = Number(value.brightness);
  if (!Number.isFinite(level)) return null;
  return {color: value.color.toLowerCase(), brightness: Math.round(Math.max(0, Math.min(100, level)))};
};
const __tick = input => {
  __in = input;
  const result = behavior(Object.freeze(input));
  const lights = (Array.isArray(result) ? result.slice(0, 8) : [result]).map(__light);
  if (!lights.length || lights.includes(null)) return "";
  return JSON.stringify({lights, each: Array.isArray(result)});
};
`;

function evaluate(source) {
  deadline = performance.now() + 24;
  const result = vm.evalCode(source, "behavior.js");
  if (result.error) {
    const late = performance.now() >= deadline;
    let detail;
    try {
      detail = vm.dump(result.error);
    } catch {}
    result.error.dispose();
    if (late) throw new Error("Behavior exceeded its time limit.");
    const text = detail && typeof detail.message === "string"
      ? `${detail.name || "Error"}: ${detail.message}` : "";
    throw new Error(text || "JavaScript could not run. Check the function and its syntax.");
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
      let config = {};
      try {
        config = JSON.parse(evaluate('typeof config === "object" && config ? JSON.stringify(config) : "{}"') || "{}");
      } catch {}
      self.postMessage({ready: true, config});
    } else {
      const output = evaluate(`__tick(${JSON.stringify(data.input)})`);
      if (!output) throw new Error("Return {color: \"#rrggbb\", brightness: 0-100}, or a list of them.");
      self.postMessage(JSON.parse(output));
    }
  } catch (error) {
    self.postMessage({error: String(error.message || error).slice(0, 180)});
  }
};
