"use strict";

const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const html = readFileSync(path.join(__dirname, "index.html"), "utf8");
const policy = html.match(/http-equiv="Content-Security-Policy" content="([^"]+)"/)[1];
assert.match(policy, /(?:^|; )default-src 'none'(?:;|$)/);
assert.match(policy, /(?:^|; )img-src data:(?:;|$)/);
assert.doesNotMatch(policy, /unsafe-|https?:/);
const [script, style] = ["script", "style"].map((tag) => {
  const blocks = [...html.matchAll(new RegExp("<" + tag + ">([\\s\\S]*?)</" + tag + ">", "g"))];
  assert.equal(blocks.length, 1, "one inline " + tag + " block");
  const contents = blocks[0][1];
  const hash = createHash("sha256").update(contents).digest("base64");
  assert.ok(policy.includes(tag + "-src 'sha256-" + hash + "'"), tag + " CSP hash matches");
  return contents;
});
assert.doesNotMatch(style, /@import|url\s*\(/i);
const markup = html.replace(script, "").replace(style, "");
assert.doesNotMatch(markup, /\s(?:on\w+|src|srcset|style|action)\s*=/i);
const links = [...markup.matchAll(/\shref="([^"]+)"/gi)].map((match) => match[1]);
assert.equal(links.length, 1);
assert.match(links[0], /^data:image\/gif;base64,/);
assert.doesNotMatch(script, /\b(?:fetch|XMLHttpRequest|indexedDB|localStorage|sessionStorage|sendBeacon|RTCPeerConnection)\b|new\s+WebSocket\b/);
assert.ok(Buffer.byteLength(html) < 30_000, "probe fits in one small HTML file");

class Element {
  constructor() {
    this.listeners = new Map();
    this.children = [];
    this.classList = { toggle: () => true, remove: () => {} };
  }
  addEventListener(type, callback) { this.listeners.set(type, callback); }
  append(...elements) { this.children.push(...elements); }
  getContext() { return null; }
}

const ids = new Map();
const callbacks = new Map();
let frameId = 0;
const document = Object.assign(new Element(), {
  createElement: () => new Element(),
  getElementById(id) {
    if (!ids.has(id)) ids.set(id, new Element());
    return ids.get(id);
  }
});
const context = vm.createContext({
  document,
  navigator: {},
  performance: { now: () => 120 },
  window: Object.assign(new Element(), {
    cancelAnimationFrame: (id) => callbacks.delete(id)
  }),
  requestAnimationFrame(callback) {
    callbacks.set(++frameId, callback);
    return frameId;
  },
  innerWidth: 800,
  innerHeight: 600,
  devicePixelRatio: 1,
  setTimeout,
  clearTimeout,
  AbortController
});

function evaluate(source) {
  return vm.runInContext(source, context, { filename: "index.html script" });
}

function nextFrame(timestamp) {
  const next = [...callbacks.entries()];
  callbacks.clear();
  for (const [, callback] of next) callback(timestamp);
}

async function main() {
  evaluate(script);
  assert.equal(ids.get("status").textContent, "Ready.");
  assert.match(ids.get("taps").textContent, /Event Timing · unavailable/);
  assert.match(evaluate("readHeap()"), /unavailable/);
  ids.get("tap").listeners.get("click")({ timeStamp: 100 });
  nextFrame(110);
  nextFrame(120);
  assert.match(ids.get("taps").textContent, /next-frame estimate \(1\).*p50 20\.00 ms/);
  assert.equal(evaluate("percentile([16, 8, 40, 12], 0.5)"), 12);
  assert.equal(evaluate("percentile([16, 8, 40, 12], 0.95)"), 40);

  // Zero-duration setup waits for two frames so the CSS change can get a paint opportunity.
  const setup = evaluate("frameRead(new AbortController().signal)");
  nextFrame(200);
  assert.equal(callbacks.size, 1);
  nextFrame(216);
  assert.equal((await setup).intervals[0], 16);

  const cssPacing = evaluate("frameRead(new AbortController().signal, 1000)");
  for (let frame = 0; frame < 240; frame += 1) nextFrame(300 + frame * 1000 / 240);
  assert.equal(callbacks.size, 1, "CSS sample keeps running until one second at 240 Hz");
  nextFrame(1300);
  assert.match(evaluate("frameStats")(await cssPacing), /^1\.00 s.*240\.00 FPS/);

  const idle = ids.get("idle").listeners.get("click")();
  for (let frame = 0; frame < 1200; frame += 1) nextFrame(1300 + frame * 1000 / 240);
  assert.equal(callbacks.size, 1, "idle sample keeps running until five seconds at 240 Hz");
  nextFrame(6300);
  await idle;
  assert.match(ids.get("frames").textContent, /^Idle frames · 5\.00 s.*240\.00 FPS/);
  assert.match(ids.get("frames").textContent, /Long tasks · unavailable/);

  const cancelled = ids.get("idle").listeners.get("click")();
  ids.get("clear").listeners.get("click")();
  await cancelled;
  assert.equal(ids.get("status").textContent, "Results cleared.");
  assert.equal(ids.get("frames").textContent, "");
  assert.equal(callbacks.size, 0);
  console.log("Probe checks passed (CSP, offline markup, tap fallback, frame sampling, cancellation).");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
