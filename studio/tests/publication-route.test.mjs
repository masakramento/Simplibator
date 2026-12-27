import {test} from "node:test";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {publishingCatalog} from "../web/publishing-i18n.mjs";
import {submitPublication} from "../web/publication-route.mjs";

const post={projectId:"abc",confirmed:true,telegramReview:true};

test("ready videos request Telegram approval by default in both languages", async()=>{
  const html=await readFile(new URL("../web/publishing.html",import.meta.url),"utf8");
  assert.match(html,/<input[^>]+id="telegram-review" checked/);
  for(const lang of ["en","uk"]){
    for(const key of ["reviewChoice","reviewSend","reviewConsent","reviewOK",
       ...["sending","waiting","approved","rejected","expired","canceled","blocked","uncertain","queued"].map(s=>"review_"+s)])
      assert.ok(publishingCatalog[lang][key]?.trim(),lang+" "+key);
  }
});

test("a review error never submits directly",async()=>{
  const sent=[];
  const fail=async (path,body)=>{sent.push([path,body]);throw Error("offline");};
  await assert.rejects(submitPublication(fail,post),/offline/);
  assert.deepEqual(sent,[["publishing/review",post]]);
  for(const invalid of [{confirmed:false},{telegramReview:undefined},{projectId:""}])
    await assert.rejects(submitPublication(fail,{...post,...invalid}),TypeError);
  assert.equal(sent.length,1);
});

test("explicit manual flow remains a separate request",async()=>{
  const record=async (path)=>path;
  assert.equal(await submitPublication(record,post),"publishing/review");
  assert.equal(await submitPublication(record,{...post,telegramReview:false}),"publishing/submit");
});
