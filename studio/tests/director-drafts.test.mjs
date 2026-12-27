import test from "node:test";
import assert from "node:assert/strict";
import {shotHistory, unusedTakes, mountShotDrafts} from "../web/director-drafts.mjs";
import {directorLocale as locale} from "../web/director-i18n.mjs";

const take = (id, shotId = "a") => ({id, shotId, frames:120, first:{url:"first-" + id}});
const first = take("first"), last = take("last"), other = take("other","b");

test("changing the chosen take swaps drafts only in its own shot", () => {
  const saved = [last, other, first];
  assert.deepEqual(unusedTakes(saved, "a", last.id), [first]);
  assert.deepEqual(unusedTakes(saved, "a", first.id), [last]);
  assert.deepEqual(unusedTakes(saved, "b", other.id), []);
  assert.deepEqual(unusedTakes(saved, "a", null), [last, first]);
});

test("paging deduplicates results and keeps the previous page after a failed request", async () => {
  const paths = [];
  const history = shotHistory(async path => {
    paths.push(path);
    if (paths.length === 1) return {takes:[last,other], nextBefore:"last"};
    if (paths.length === 2) throw Error("offline");
    return {takes:[last, first]};
  });
  await history.load("a");
  assert.deepEqual(history.forShot("a"), [last]);
  assert.deepEqual(history.forShot("b"), []);
  await assert.rejects(history.load("a",true), /offline/);
  assert.equal(history.status, "failed");
  assert.equal(history.more, true);
  assert.deepEqual(history.forShot("a"), [last]);
  await history.load("a",true);
  assert.deepEqual(history.forShot("a"), [last,first]);
  assert.equal(history.more, false);
  assert.deepEqual(paths, ["director/takes?shot=a", "director/takes?shot=a&before=last", "director/takes?shot=a&before=last"]);
});

test("old responses and errors cannot leak across A → B → A or a plan reset", async () => {
  const pending = [];
  const history = shotHistory(() => new Promise((resolve,reject) => pending.push({resolve,reject})));
  const a = history.load("a"), b = history.load("b"), current = history.load("a");
  pending[2].resolve({takes:[last]});
  pending[0].resolve({takes:[first], nextBefore:"first"});
  pending[1].reject(Error("delayed"));
  await Promise.all([a,b,current]);
  assert.deepEqual(history.forShot("a"), [last]);
  assert.equal(history.status,"ready");
  assert.equal(history.more,false);
  const old = history.load("a");
  history.reset(null);
  pending[3].resolve({takes:[first]});
  await old;
  assert.deepEqual(history.forShot("a"), []);
  assert.equal(history.status,"idle");
});

class Element {
  children = [];
  dataset = {};
  hidden = true;
  append(...nodes) { this.children.push(...nodes); }
  setAttribute(name,value) { this[name] = value; }
  replaceChildren(...nodes) { this.children = nodes; }
  focus() {}
}

test("the localized gallery previews, returns, swaps, and isolates the next shot", async t => {
  const old = globalThis.document;
  globalThis.document = {createElement:() => new Element()};
  t.after(() => {
    if (old) globalThis.document = old;
    else delete globalThis.document;
    locale.setLocale("en",false);
  });
  const nodes = {}, $ = id => nodes[id] ??= new Element();
  const history = shotHistory(async () => ({takes:[last,first,other]}));
  const previews = [];
  let shot = "a", selected = last.id, viewed = last.id;
  const refresh = () => panel.render(shot,selected,viewed);
  const panel = mountShotDrafts({
    $, t:(key,vars)=>locale.text("director."+key,vars), locale:()=>locale.locale,
    mediaUrl:url=>url, history, refresh,
    preview:id=>{ previews.push(id); viewed=id ?? selected; refresh(); },
  });
  locale.setLocale("uk",false);
  await history.load(shot);
  refresh();
  const list = $("shot-draft-list");
  assert.equal($("shot-draft-count").textContent, "1");
  $("shot-drafts").onclick();
  const [card] = list.children;
  assert.equal(card.children[0].src, "first-first");
  assert.equal(card.children[1].textContent, "Генерація 1");
  card.onclick();
  assert.equal(card["aria-pressed"], "true");
  assert.equal($("shot-draft-back").hidden,false);
  $("shot-draft-back").onclick();
  assert.equal(card["aria-pressed"], "false");
  assert.deepEqual(previews,[first.id,null]);
  locale.setLocale("en",false);
  selected = viewed = first.id;
  refresh();
  assert.equal(list.children[0].children[1].textContent,"Generation 2");
  assert.equal(list.children[0].dataset.take,"last");
  shot = "b";
  selected = viewed = other.id;
  await history.load(shot);
  refresh();
  card.onclick();
  assert.deepEqual(previews,[first.id,null]);
  assert.equal($("shot-draft-panel").hidden,true);
  $("shot-drafts").onclick();
  assert.match($("shot-draft-message").textContent,/No drafts/);
  assert.equal(list.children.length,0);
});
