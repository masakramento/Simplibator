import assert from "node:assert/strict";
import { test } from "node:test";
import { mount } from "../web/telegram-setup.mjs";

class Element {
  constructor(tag) { this.tag = tag; }
  children = [];
  value = "";
  classList = { add() {}, remove() {} };
  setAttribute() {}
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  remove() { this.children = []; }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [
      ...(selector.split(",").includes(child.tag) ? [child] : []),
      ...child.querySelectorAll(selector),
    ]);
  }
}
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture(t, state = "new") {
  const calls = [], root = new Element("div");
  let done = false;
  const replies = {
    status: {state}, start: {state: "waiting", username: "Synthetic_bot", session: "session", challenge: "a".repeat(32)},
    verify: {state: "sent"}, finish: {state: "paired"}, cancel: {state: "new"},
  };
  const globals = {document: {createElement: tag => new Element(tag)}, fetch: async (url, opts) => {
    assert.equal(url, "./api/telegram-setup");
    assert.equal(opts.redirect, "error");
    const payload = JSON.parse(opts.body);
    assert.equal(payload.projectId, "legacy");
    calls.push(payload);
    return {ok: true, json: async () => replies[payload.action]};
  }};
  for (const [key, value] of Object.entries(globals)) {
    const prior = globalThis[key];
    globalThis[key] = value;
    t.after(() => prior === undefined ? delete globalThis[key] : globalThis[key] = prior);
  }
  return {calls, start(uk) { return mount(root, {uk, onDone: () => { done = true; }}); },
    find: tag => root.querySelectorAll(tag), done: () => done};
}

for (const uk of [false, true]) {
  test("Explicitly pair once and clear credentials " + (uk ? "UK" : "EN"), async t => {
    const f = fixture(t);
    const dispose = f.start(uk);
    await tick();
    const [password, consent] = f.find("input");
    const [start] = f.find("button");
    assert.match(start.textContent, uk ? /Перевірити/ : /Check/);
    assert.equal(password.type, "password");
    password.value = "synthetic";
    password.oninput();
    assert.equal(start.disabled, true);
    assert.deepEqual(f.calls.map(c => c.action), ["status"]);
    consent.checked = true;
    consent.onchange();
    start.onclick();
    assert.equal(password.value, "");
    await tick();
    assert.equal(f.find("a")[0].href, "https://t.me/Synthetic_bot?start=" + "a".repeat(32));
    await f.find("button")[0].onclick();
    const [code] = f.find("input");
    code.value = "01837264";
    code.oninput();
    f.find("button")[0].onclick();
    assert.equal(code.value, "");
    await tick();
    assert.deepEqual(f.calls.map(c => c.action), ["status", "start", "verify", "finish"]);
    assert.equal(f.calls[2].language, uk ? "uk" : "en");
    assert.ok(f.calls.slice(1).every(c => c.consent === true));
    assert.equal(f.done(), false);
    f.find("button")[0].onclick();
    assert.equal(f.done(), true);
    dispose();
    assert.equal(f.calls.length, 4);
  });
}

test("An existing profile needs only a local check", async t => {
  const f = fixture(t, "paired");
  const dispose = f.start(true);
  await tick();
  assert.equal(f.find("input").length, 0);
  assert.equal(f.find("a").length, 0);
  dispose();
  assert.deepEqual(f.calls.map(c => c.action), ["status"]);
});
