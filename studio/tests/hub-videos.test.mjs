import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

const html = await readFile(new URL("../web/hub-videos.html", import.meta.url), "utf8");

class Element {
  value = "";
  checked = false;
  children = [];
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(name, callback) { this["on" + name] = callback; }
}

const done = () => new Promise(resolve => setImmediate(resolve));
async function setup(t, initial = {}, responses = {}) {
  const elements = new Map(Array.from(html.matchAll(/ id="([\w-]+)"/g), m => [m[1], new Element()]));
  const $ = id => { assert.ok(elements.has(id), id); return elements.get(id); };
  const labels = Object.fromEntries([...html.matchAll(/data-i18n="([^"]+)"/g)]
    .map(([, i18n]) => [i18n, {dataset:{i18n}}]));
  const calls = [], actions = [], dialogs = [];
  let poll, state = {state:"off", projects:[], remote:false, needsPackages:false, ...initial}, preview = false;
  const fakeWindow = new Element();
  fakeWindow.confirm = question => { dialogs.push(question); return dialogs.length > 1; };
  const fixtures = {
    window:fakeWindow, setInterval(fn, time) { assert.equal(time, 3500); poll = fn; },
    document:{getElementById:$, createElement:()=>new Element(), documentElement:{},
      addEventListener(name, callback) { this["on" + name] = callback; },
      querySelector:selector => $(selector.slice(1)),
      querySelectorAll:selector => selector === "[data-i18n]" ? Object.values(labels) : []},
    fetch:async (url, opts) => {
      if (url === "/api/projects") return {json:async () => ({projects:[{id:"sample", name:"Sample"}]})};
      assert.ok(url.startsWith("/api/hub-videos/"));
      assert.equal(opts.redirect, "error");
      assert.equal(opts.mode, "same-origin");
      assert.equal(opts.cache, "no-store");
      const body = JSON.parse(opts.body);
      calls.push(body);
      const action = url.split("/").at(-1);
      actions.push(action);
      let result = {ok:true};
      if (responses[action]) result = await responses[action](body, state);
      else if (action === "choices") result = {items:[{key:"take:one", title:"First", preview}]};
      else if (action === "protect" || action === "restore") preview = action === "protect";
      else if (action === "connect") {
        const requests = body.tracks ? [{project:"sample", projectName:"Sample", key:"track:one", title:"Music"}] : [];
        const {code,confirm,...grant} = body;
        result = state = {state:"online", id:"link", remote:false, needsPackages:false, ...grant, requests,
          origin:body.remote ? "https://simplibator.com" : "http://127.0.0.1:8211"};
      } else if (action === "disconnect") result = state = {state:"off", projects:[], remote:false, needsPackages:false};
      else if (action === "status") result = state;
      else if (action === "ack") state.requests = [];
      else throw Error(action);
      return {ok:true, json:async () => structuredClone(result)};
    },
  };
  for (const [key, value] of Object.entries(fixtures)) {
    const old = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, {configurable:true, value});
    t.after(() => old ? Object.defineProperty(globalThis, key, old) : delete globalThis[key]);
  }
  await import("../web/hub-videos.mjs?" + encodeURIComponent(t.name));
  await done();
  const language = value => {
    $("language-select").value = value;
    $("language-select").onchange();
  };
  return {$, labels, actions, calls, language, dialogs, poll};
}

test("the optional relay grant applies to one link and is cleared after disconnect", async t => {
  for (const id of ["mobile", "tracks", "games"]) {
    const box = html.match(new RegExp('<input [^>]*id="' + id + '"[^>]*>'))[0];
    assert.match(box, /type="checkbox"/);
    assert.doesNotMatch(box, /checked|required/);
  }
  const {$, labels, calls, language} = await setup(t);
  assert.equal($("open").href, "http://127.0.0.1:8211/");
  assert.match(labels.pilot.textContent, /private Hub gateway.*mobile access off/);
  assert.match(labels.instructions.textContent, /Select projects.*on this PC.*Get PC code.*owner.*confirm downloads.*Link Studio PC/);
  assert.match(labels.mobile.textContent, /Encrypted transfers use the TURN relay/);
  assert.match(labels.noStems.textContent, /stems stay on this PC/);
  language("uk");
  assert.match(labels.pilot.textContent, /приватний шлюз.*вимкненим мобільним доступом/);
  assert.match(labels.instructions.textContent, /Вибери проєкти.*на цьому ПК.*Отримати код ПК.*owner.*підтвердь завантаження.*Підключити ПК зі Studio/);
  assert.match(labels.mobile.textContent, /Зашифровані файли.*через TURN/);
  for (const mobile of [true, false]) {
    assert.equal($("instructions").hidden, false);
    assert.equal($("mobile").checked, false);
    assert.equal($("extras").hidden, true);
    assert.equal($("tracks").checked || $("games").checked, false);
    $("all").onclick();
    $("account").value = mobile ? "owner" : "sample";
    $("code").value = "x".repeat(32);
    $("mobile").checked = mobile;
    $("link").oninput({target:$("mobile")});
    assert.equal($("extras").disabled, !mobile);
    assert.equal($("connect").disabled, true);
    $("consent").checked = true;
    $("link").oninput({target:$("consent")});
    $("link").onsubmit({preventDefault() {}});
    await done();
    assert.equal(calls.at(-1).account, mobile ? "owner" : "sample");
    assert.equal(calls.at(-1).confirm, true);
    assert.equal(calls.at(-1).mobile, mobile ? true : undefined);
    assert.equal(calls.at(-1).tracks, mobile ? false : undefined);
    assert.equal(calls.at(-1).games, mobile ? false : undefined);
    assert.deepEqual(calls.at(-1).projects, ["sample"]);
    assert.equal($("mobile").checked, false);
    assert.equal($("code").value, "");
    assert.equal($("instructions").hidden, true);
    assert.match($("session").textContent, mobile ? /на цьому ПК.*Отримати код телефона.*12-значний код.*5 хвилин/ : /напряму/);
    language("en");
    assert.match($("session").textContent, mobile ? /on this PC.*Get phone code.*12-digit code.*5 minutes/ : /directly/);
    if (!mobile) assert.doesNotMatch($("session").textContent, /phone code/);
    language("uk");
    $("stop").onclick();
    await done();
  }
});

test("preview limits are explicit, survive polling, and require confirmation to restore", async t => {
  const {$, labels, actions, calls, language, dialogs, poll} = await setup(t);
  assert.deepEqual(actions, ["status"]);
  $("project").value = "sample";
  await $("project").onchange();
  assert.deepEqual(calls.at(-1), {project:"sample"});
  assert.equal($("protect").disabled, true);
  $("video").value = "take:one";
  $("video").onchange();
  assert.deepEqual(actions, ["status","choices"]);
  assert.match(labels.previewHelp.textContent, /30 seconds/);
  assert.match(labels.previewNote.textContent, /cannot be recalled/);
  await $("protect").onclick();
  assert.equal(actions.at(-1), "protect");
  assert.deepEqual(calls.at(-1), {project:"sample", key:"take:one", confirm:true});
  assert.equal($("access").textContent, "Preview only");
  language("uk");
  assert.match(labels.previewNote.textContent, /відкликати неможливо/);
  assert.equal($("access").textContent, "Лише прев’ю");
  $("all").onclick();
  $("account").value = "owner";
  $("code").value = "x".repeat(32);
  $("mobile").checked = $("consent").checked = true;
  $("link").oninput({target:$("consent")});
  $("link").onsubmit({preventDefault() {}});
  await done();
  const options = $("video").children;
  await poll();
  assert.equal(actions.at(-1), "status");
  assert.equal($("video").children, options);
  assert.equal($("video").value, "take:one");
  assert.equal($("project").value, "sample");
  await $("restore").onclick();
  assert.match(dialogs[0], /оригінал.*First.*Sample/);
  assert.equal(actions.at(-1), "status");
  await $("restore").onclick();
  assert.equal(actions.at(-1), "restore");
  assert.deepEqual(calls.at(-1), {project:"sample", key:"take:one", confirm:true});
  assert.equal($("restore").hidden, true);
  await $("reload").onclick();
  assert.equal($("video").value, "take:one");
  assert.equal($("access").textContent, "Оригінал дозволено");
});

test("only explicit mobile extras are sent and acknowledging a stem request transfers no files", async t => {
  const {$, calls, actions, poll} = await setup(t);
  $("all").onclick();
  $("account").value = "owner";
  $("code").value = "x".repeat(32);
  const toggle = (id, value) => {
    $(id).checked = value;
    $("link").oninput({target:$(id)});
  };
  toggle("mobile", true);
  toggle("games", true);
  toggle("mobile", false);
  assert.equal($("games").checked, false);
  toggle("mobile", true);
  toggle("consent", true);
  toggle("tracks", true);
  assert.equal($("connect").disabled, true);
  toggle("consent", true);
  $("link").onsubmit({preventDefault() {}});
  await done();
  assert.equal(calls.at(-1).tracks, true);
  assert.equal(calls.at(-1).games, false);
  assert.equal($("tracks").checked, false);
  assert.match($("permissions").textContent, /Finished soundtracks/);
  assert.doesNotMatch($("permissions").textContent, /Images/);
  assert.equal($("requests").hidden, false);
  const [detail, button] = $("requestList").children[0].children;
  assert.deepEqual(detail.children.map(node => node.textContent), ["Music", "Sample"]);
  await button.onclick();
  assert.deepEqual(actions, ["status", "connect", "ack"]);
  assert.deepEqual(calls.at(-1), {id:"link", project:"sample", key:"track:one"});
  await poll();
  assert.equal($("requests").hidden, true);
});

const site = "https://simplibator.com";
const address = site + "/#phone=" + "A".repeat(43);
const invitation = {url:address, code:"001234", expiresIn:600, mailed:true};
const remote = {state:"online", remote:true, mobile:true, origin:site, id:"example", projects:["sample"]};
const submit = {preventDefault() {}};

test("a verified website link requires a ticket, explicit project consent and optional package preparation", async t => {
  let complete;
  const {$, calls, actions, language} = await setup(t, {needsPackages:true}, {
    prepare: () => new Promise(resolve => { complete = resolve; }),
    invite: () => invitation
  });
  assert.deepEqual(actions, ["status"]);
  assert.equal($("install").hidden, false);
  assert.equal($("website").hidden, false);
  const agree = () => {
    $("webConsent").checked = true;
    $("website").oninput({target:$("webConsent")});
  };
  $("ticket").value = "Q".repeat(32);
  $("all").onclick();
  agree();
  assert.equal($("join").disabled, true);
  const installing = $("prepare").onclick();
  assert.equal($("prepare").disabled, true);
  assert.deepEqual(calls.at(-1), {confirm:true});
  await $("website").onsubmit(submit);
  assert.deepEqual(actions, ["status", "prepare"]);
  complete({ok:true});
  await installing;
  assert.equal($("install").hidden, true);
  assert.equal($("join").disabled, true);
  $("ticket").value = "!".repeat(32);
  agree();
  assert.equal($("join").disabled, true);
  $("ticket").value = "Q".repeat(32);
  agree();
  $("webTracks").checked = true;
  $("website").oninput({target:$("webTracks")});
  assert.equal($("webConsent").checked, false);
  agree();
  $("all").onclick();
  agree();
  assert.equal($("join").disabled, true);
  $("all").onclick();
  assert.equal($("webConsent").checked, false);
  agree();
  await $("website").onsubmit(submit);
  assert.deepEqual(actions, ["status", "prepare", "connect"]);
  assert.deepEqual(calls.at(-1), {projects:["sample"], account:"owner", code:"Q".repeat(32), confirm:true,
    mobile:true, remote:true, tracks:true, games:false});
  assert.equal($("ticket").value, "");
  assert.equal($("website").hidden, true);
  assert.equal($("pilotPanel").hidden, true);
  assert.equal($("phone").hidden, false);
  assert.equal($("invitation").hidden, true);
  await $("invite").onclick();
  assert.deepEqual(calls.at(-1), {confirm:true, id:"link"});
  assert.equal($("digits").textContent, "001234");
  assert.equal($("address").textContent, address);
  assert.equal($("fallback").open, true); // Simulated browser without canvas.
  assert.match($("mail").textContent, /accepted/);
  language("uk");
  assert.match($("mail").textContent, /прийняв/);
  await $("stop").onclick();
  assert.deepEqual(calls.at(-1), {id:"link"});
  assert.equal($("address").textContent + $("digits").textContent, "");
  assert.equal($("invitation").hidden, true);
  assert.equal($("webTracks").checked, false);
});

test("failed preparation cannot grant access or silently retry", async t => {
  const {$, actions} = await setup(t, {needsPackages:true}, {prepare: () => ({ok:false})});
  await $("prepare").onclick();
  $("ticket").value = "Q".repeat(32);
  $("all").onclick();
  $("webConsent").checked = true;
  $("website").oninput({target:$("webConsent")});
  await $("website").onsubmit(submit);
  assert.equal($("install").hidden, false);
  assert.equal($("join").disabled, true);
  assert.deepEqual(actions, ["status", "prepare"]);
});

test("an existing private pilot stays connected with its own local controls", async t => {
  const {$, actions, poll} = await setup(t, {...remote, remote:false, origin:"http://127.0.0.1:8211"});
  assert.equal($("pilotPanel").hidden, false);
  assert.equal($("pilotPanel").open, true);
  assert.equal($("website").hidden, true);
  assert.equal($("projects").children[0].children[0].disabled, true);
  assert.equal($("projects").children[0].children[0].checked, true);
  $("ticket").value = "a".repeat(32);
  $("webConsent").checked = true;
  await $("website").onsubmit(submit);
  await $("invite").onclick();
  await poll();
  assert.deepEqual(actions, ["status", "status"]);
  assert.equal($("phone").hidden, true);
});

test("late replies, hidden tabs, expiry, changed links and malformed codes never expose an invitation", async t => {
  let finish, next = remote, payload;
  const {$, poll} = await setup(t, remote, {
    invite: () => payload || new Promise(resolve => { finish = resolve; }),
    status: () => next
  });
  const clean = () => {
    assert.equal($("digits").textContent + $("address").textContent + $("expires").textContent, "");
    assert.equal($("qr").width, 0);
    assert.equal($("invitation").hidden, true);
  };
  const pending = $("invite").onclick();
  $("hide").onclick();
  finish(invitation);
  await pending;
  clean();
  for (const bad of [{url:address+"?q"}, {url:address.replace(".com",".com.example")}, {code:"ABCDEF"},
      {expiresIn:601}, {mailed:"yes"}]) {
    payload = {...invitation,...bad};
    await $("invite").onclick();
    clean();
  }
  payload = {...invitation, mailed:false};
  await $("invite").onclick();
  assert.match($("mail").textContent, /wasn’t confirmed/);
  document.hidden = true;
  document.onvisibilitychange();
  clean();
  document.hidden = false;
  const now = Date.now();
  let elapsed = 0;
  t.mock.method(Date, "now", () => now + elapsed);
  await $("invite").onclick();
  assert.match($("expires").textContent, /10:00$/);
  elapsed = 600000;
  await poll();
  clean();
  assert.match($("mail").textContent, /expired/);
  await $("invite").onclick();
  next = {...remote, id:"another"};
  await poll();
  clean();
  next = {...remote, origin:site+".example"};
  await poll();
  assert.equal($("phone").hidden, true);
});

test("local QR pixels match a fixture independently decoded with jsQR 1.4.0", async () => {
  const {createHash} = await import("node:crypto");
  const {drawInvitation} = await import("../web/join-phone.mjs");
  let rgba;
  const canvas = {getContext() {
    const {width, height} = this;
    rgba = new Uint8ClampedArray(width * height * 4);
    return {fillRect(x, y, w, h) {
      for (let j=y; j<y+h; j++) for (let i=x; i<x+w; i++) {
        const start = (j*width+i)*4;
        rgba.fill(this.fillStyle === "#fff" ? 255 : 0, start, start+3);
        rgba[start+3] = 255;
      }
    }};
  }};
  drawInvitation(canvas, address);
  assert.equal(canvas.width, 245);
  assert.equal(createHash("sha256").update(rgba).digest("hex"),
    "72123be236a18ea96ad6398671620534cd7def2f9b6111a5d0d8df745a64dc33");
});
