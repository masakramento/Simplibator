import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";

class Element {
  children = [];
  value = "";
  dataset = {};
  classList = {toggle() {}};
  get childElementCount() { return this.children.length; }
  append(...nodes) { this.children.push(...nodes); }
  removeAttribute(name) { delete this[name]; }
  replaceChildren(...nodes) {
    this.children = nodes;
    if (nodes[0] instanceof Option) this.value = nodes[0].value;
  }
  querySelectorAll(selector) {
    assert.equal(selector, "input");
    return this.children.map(node => node.children[0]);
  }
  addEventListener(name, callback) { this["on" + name] = callback; }
}

test("desktop selection, locale, upload framing, pairing refresh and stop", async t => {
  const html = await readFile(new URL("../web/phone.html", import.meta.url), "utf8");
  const elements = new Map(Array.from(html.matchAll(/ id="([\w-]+)"/g), m => [m[1], new Element()]));
  const $ = id => { assert.ok(elements.has(id), id); return elements.get(id); };
  const id = "a".repeat(32), prefix = "/p/" + id;
  const videos = ["One", "Two"].map((name, i) => ({name, kind:"take", key:"take:" + i, format:"mp4"}));
  const host = "192.168.1.2", calls = [], timers = [];
  let session = null;
  const overrides = {
    location:{pathname: prefix + "/phone.html"}, window:new Element(),
    document:{getElementById:$, createElement:()=>new Element(), documentElement:{},
      querySelector:selector => $(selector.slice(1)), querySelectorAll:() => []},
    Option:class {constructor(_, value) {this.value = value;}},
    setInterval:fn => timers.push(fn),
    fetch:async (url, options) => {
      assert.ok(url.startsWith(prefix + "/api/phone/"));
      const action = url.split("/").pop();
      calls.push({action, body:options.body});
      if (action === "start" || action === "files") {
        session = {pin:"12345678", seconds:899, videos:[videos[1]], id:"transfer"};
      }
      if (action === "stop") session = null;
      const list = {videos, hosts:[host], project:{name:"Test", id}};
      return {ok:true, json:async () => action === "list" ? list : {session}};
    },
  };
  for (const [key, value] of Object.entries(overrides)) {
    const old = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, {configurable:true, value});
    t.after(() => old ? Object.defineProperty(globalThis, key, old) : delete globalThis[key]);
  }
  await import("../web/phone.mjs");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal($("start").disabled, true);
  assert.equal($("videos").childElementCount, 2);
  const second = $("videos").querySelectorAll("input")[1];
  second.checked = true;
  second.onchange();
  $("language-select").value = "uk";
  $("language-select").onchange();
  assert.equal($("start").disabled, false);
  assert.match($("start").textContent, /Відкрити/);
  assert.equal($("videos").querySelectorAll("input")[1].checked, true);
  await $("start").onclick();
  assert.deepEqual(JSON.parse(calls.at(-1).body), {keys:["take:1"], host});
  assert.equal($("pin").textContent, "1234 5678");
  assert.equal($("videos").childElementCount, 1);
  session = {...session, paired:true, pin:null};
  await timers[1]();
  assert.equal($("pin").textContent, "");
  assert.equal($("invite").hidden, true);
  await $("stop").onclick();
  assert.deepEqual(JSON.parse(calls.at(-1).body), {id:"transfer"});
  assert.equal($("start").disabled, true);
  const bytes = "0123456789abcdefghijk";
  $("files").files = [new File([bytes], "Відео.mp4")];
  $("files").onchange();
  assert.equal($("start").disabled, false);
  assert.equal($("videos").childElementCount, 1);
  await $("start").onclick();
  assert.equal(calls.at(-1).action, "files");
  const [line, file] = (await calls.at(-1).body.text()).split("\n");
  assert.deepEqual(JSON.parse(line), {host, files:[{name:"Відео.mp4",bytes:bytes.length}]});
  assert.equal(file, bytes);
  session = null;
  await timers[1]();
  assert.equal($("active").hidden, true);
  assert.equal($("start").disabled, true);
});
