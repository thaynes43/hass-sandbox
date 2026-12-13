"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { setTimeout: delay } = require("node:timers/promises");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

const source = path.join(__dirname, "index.html");
const html = readFileSync(source, "utf8");
const policy = html.match(/http-equiv="Content-Security-Policy" content="([^"]+)"/)[1];
const hostedUrl = "https://panel-probe.invalid/probe.html";
const fileUrl = pathToFileURL(source).href;
const expectedTitle = "Wall Panel E0 Diagnostic · OP1015";

async function waitForText(page, id, expected, timeout = 5000) {
  const output = page.locator("#" + id);
  const deadline = performance.now() + timeout;
  let text = "";
  for (let remaining = timeout; remaining > 0; remaining = deadline - performance.now()) {
    text = (await output.textContent({ timeout: remaining })) ?? "";
    if (expected.test(text)) return;
    await delay(Math.max(0, Math.min(200, deadline - performance.now())));
  }
  assert.match(text, expected, "#" + id + " did not show the expected output within " + timeout + " ms");
}

async function testPage(browser, url, test) {
  const hosted = url === hostedUrl;
  const context = await browser.newContext({
    offline: !hosted,
    serviceWorkers: "block",
    hasTouch: true,
    viewport: { width: 1000, height: 800 }
  });
  const traffic = [];
  const errors = [];
  try {
    await context.route("**/*", async (route) => {
      const request = route.request();
      if (hosted && request.url() === hostedUrl && request.isNavigationRequest()) {
        await route.fulfill({
          body: html,
          headers: {
            "content-type": "text/html; charset=utf-8",
            "content-security-policy": policy + "; frame-ancestors 'none'"
          }
        });
      } else if (!hosted && request.url() === fileUrl && request.isNavigationRequest()) {
        await route.continue();
      } else {
        traffic.push(request.url());
        await route.abort();
      }
    });
    await context.routeWebSocket(/.*/, (socket) => {
      traffic.push(socket.url());
      return socket.close();
    });
    if (!hosted) {
      await context.addInitScript(() => {
        Object.defineProperty(window, "PerformanceObserver", { value: undefined });
        Object.defineProperty(performance, "memory", { value: undefined });
        HTMLCanvasElement.prototype.getContext = () => null;
      });
    }

    const page = await context.newPage();
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => {
      if (request.url() !== url || !request.isNavigationRequest()) traffic.push(request.url());
    });
    await page.goto(url, { waitUntil: "load" });
    assert.equal(await page.title(), expectedTitle);
    await waitForText(page, "status", /^Ready\.$/);
    await test(page);
    assert.deepEqual(traffic, [], "only the fixture document may load");
    assert.deepEqual(errors, [], "page JavaScript errors");
  } finally {
    await context.close();
  }
}

async function normalProbe(page) {
  await page.getByText("Engine capabilities", { exact: true }).click();
  const facts = await page.locator("#capabilities").innerText();
  assert.match(facts, /User agent\s+[\s\S]*Chrome\/134\./);
  assert.match(facts, /Viewport \(CSS px\) \/ pixel ratio\s+1000 × 800 \/ 1/);
  for (const label of ["hardwareConcurrency", "Device memory", "WebGL renderer",
    "ES2022", "WebSocket constructor", "CSS size containers", "lifecycle event interfaces"]) {
    assert.ok(facts.includes(label), "missing " + label);
  }
  assert.match(facts, /Event Timing observer\s+Available/);
  assert.match(facts, /Long task observer\s+Available/);
  await page.getByRole("button", { name: "Watch engine events", exact: true }).click();
  assert.match(await page.locator("#events").innerText(), /Watching · online 0 · offline 0 · visibilitychange 0/);
  await page.getByRole("button", { name: "Stop watching engine events" }).click();

  for (let i = 0; i < 8; i += 1) await page.locator("#tap").tap();
  await waitForText(page, "taps", /next-frame estimate \(8\).*p95 \d+\.\d+ ms/);
  const taps = await page.locator("#taps").innerText();
  assert.match(taps, /Event Timing click to paint|no click entries yet/);

  await page.getByRole("button", { name: "Sample idle frames" }).click();
  await waitForText(page, "frames", /Long tasks · \d+ · \d+\.\d+ per minute/, 9000);
  await page.getByRole("button", { name: "Run CPU calibration" }).click();
  await waitForText(page, "calibration", /CPU v1 · 65536 iterations per trial · [1-5] \/ 5 trials · checksum \d+/);
  await page.getByRole("button", { name: "Compare CSS features" }).click();
  await waitForText(page, "effects", /Eight stacked layers · apply to following frame/, 25000);
  const css = await page.locator("#effects").innerText();
  for (const label of ["Plain control", "Backdrop blur", "Filter blur", "Static box shadow",
    "Animated box shadow", "Rounded clipping", "Gradient", "Transform animation",
    "Opacity animation", "Eight stacked layers"]) {
    assert.match(css, new RegExp(label + " · (?:apply to following frame \\d|unsupported)"));
  }
  assert.match(css, /Plain control · apply to following frame \d+\.\d+ ms · pacing \d+\.\d+ s/);
  await page.getByRole("button", { name: "Read JS heap" }).click();
  assert.match(await page.locator("#memory").innerText(), /Used JS heap · \d+ bytes/);

  console.log("Desktop Chromium 134 · hosted fixture with restrictive CSP");
  for (const id of ["capabilities", "taps", "frames", "calibration", "effects", "memory", "events"]) {
    console.log((await page.locator("#" + id).innerText()).trim());
  }
  await page.getByRole("button", { name: "Clear results" }).click();
  assert.equal(await page.locator("#effects").innerText(), "");
  assert.match(await page.locator("#taps").innerText(), /Tap samples 0 \/ 30/);
}

async function eventTimingProbe(page) {
  const session = await page.context().newCDPSession(page);
  try {
    await session.send("Debugger.enable");
    const target = page.locator("#tap");
    await target.evaluate((element) => {
      element.addEventListener("click", () => {
        debugger;
      }, { once: true });
    });
    const paused = new Promise((resolve) => session.once("Debugger.paused", resolve));
    const resumed = Promise.race([
      paused,
      delay(5000, undefined, { ref: false }).then(() => {
        throw new Error("The Event Timing test click did not pause.");
      })
    ]).then(async () => {
      // Pause this single real click long enough to cross the observer threshold.
      await delay(64);
      await session.send("Debugger.resume");
    });
    await Promise.all([resumed, target.tap({ timeout: 5000 })]);
  } finally {
    await session.detach();
  }

  const stats = "p50 \\d+\\.\\d+ ms · p95 \\d+\\.\\d+ ms";
  await waitForText(page, "taps", new RegExp([
    "Event Timing click to paint \\(1\\) · " + stats,
    "Event Timing input delay · " + stats,
    "Event Timing processing · " + stats
  ].join("\n")));
  console.log("Desktop Chromium 134 · one tap delayed in the debugger to verify Event Timing delivery");
  const text = await page.locator("#taps").innerText();
  console.log(text.split("\n").filter((line) => line.startsWith("Event Timing ")).join("\n"));
}

async function fallbackProbe(page) {
  await page.locator("#tap").tap();
  await waitForText(page, "taps", /next-frame estimate \(1\).*p95 \d+\.\d+ ms/);
  assert.match(await page.locator("#taps").innerText(), /Event Timing · unavailable/);
  await page.getByRole("button", { name: "Sample idle frames" }).click();
  await waitForText(page, "frames", /Long tasks · unavailable/, 9000);
  await page.getByRole("button", { name: "Read JS heap" }).click();
  assert.match(await page.locator("#memory").innerText(), /Used JS heap · unavailable/);
  await page.getByText("Engine capabilities", { exact: true }).click();
  assert.match(await page.locator("#capabilities").innerText(), /WebGL renderer\s+Unavailable/);
  console.log("Offline file fixture · Event Timing, long task, heap and WebGL fallbacks passed");
}

async function main() {
  const browser = await chromium.launch({
    args: ["--mute-audio", "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
  });
  try {
    assert.match(browser.version(), /^134\./, "use a locally installed Chromium 134");
    console.log("Chromium " + browser.version());
    await testPage(browser, hostedUrl, async (page) => {
      await normalProbe(page);
      await eventTimingProbe(page);
    });
    await testPage(browser, fileUrl, fallbackProbe);
    console.log("No additional requests or WebSockets in either fixture.");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
