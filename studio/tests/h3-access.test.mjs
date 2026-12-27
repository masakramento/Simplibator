import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { actionFor, mailLink } from "../web/h3-access.mjs";
import { locale } from "../web/h3-access-i18n.mjs";

test("local notice and draft only", () => {
  const page = readFileSync(new URL("../web/h3-access.html", import.meta.url), "utf8");
  for (const language of ["en", "uk"]) {
    locale.setLocale(language, false);
    for (const [,key] of page.matchAll(/data-i18n="([^"]+)"/g)) assert.ok(locale.text(key),key);
  }
  assert.match(page,/platform.minimax.io\/h3-license/);
  assert.doesNotMatch(page,/type="(password|file)"/);
  assert.match(mailLink({to:"api@minimax.io",subject:"Request",body:"My name"}),/^mailto:api@minimax.io/);
  const state = {projectId:"abc",pack:{digest:"revision"}};
  assert.throws(() => actionFor(state,"install"));
  assert.equal(actionFor(state,"install",true).consent,true);
});
