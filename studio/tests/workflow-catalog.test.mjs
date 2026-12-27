import test from "node:test";
import assert from "node:assert/strict";
import {catalog,forMachine,fits,projectPath,shotList} from "../web/workflow-catalog.mjs";
import {existsSync} from "node:fs";

test("the complete catalog uses local targets and bilingual descriptions",()=>{
  assert.equal(new Set(catalog.map(x=>x.id)).size,catalog.length);
  for(const entry of catalog){
    for(const pair of [entry.title,entry.detail])assert.ok(pair[0] && pair[1] && pair[0]!==pair[1]);
    if(entry.target){
      const url=new URL(entry.target,"https://localhost/p/f0/");
      assert.equal(url.origin,"https://localhost");
      assert.ok(url.pathname.startsWith("/p/f0/"));
      assert.ok(existsSync(new URL("../web/"+(url.pathname.split("/").pop()||"index.html"),import.meta.url)));
    }else if(entry.id!=="package")assert.ok(entry.slots.length && entry.requirements.includes("ffmpeg"));
  }
});

test("no engines, light graphics and optional installed extensions",()=>{
  const base={tier:"light",tools:[],models:[]};
  const empty=forMachine(base);
  assert.ok(empty.find(x=>x.id==="phone").missing.includes("ffmpeg"));
  assert.ok(!empty.some(x=>x.id==="night"||x.id==="delivery"));
  base.tools.push({id:"godot",present:true});
  assert.equal(forMachine(base)[0].id,"game");
  assert.equal(forMachine(base,{night:true},["ltx-take","game"])[0].id,"game");
  assert.ok(forMachine(base,{night:true}).some(x=>x.id==="night"));
});

test("scoped paths and project kinds",()=>{
  const a={id:"e".repeat(32),kind:"film"};
  assert.equal(projectPath(a),"/p/"+a.id+"/");
  assert.ok(!fits(catalog.find(x=>x.id==="game"),a));
  assert.ok(fits(catalog.find(x=>x.id==="assemble"),a));
  assert.ok(!projectPath({id:"/test",kind:"game"}));
});

test("a local timed draft stays within Director bounds",()=>{
  assert.equal(shotList("Hello\n\nWorld",5),"00:00-00:05 | Hello\n00:05-00:10 | World");
  assert.throws(()=>shotList("a\n".repeat(76),8));
  assert.throws(()=>shotList("a\n".repeat(145),1));
  assert.throws(()=>shotList("",5));
  assert.throws(()=>shotList("a",1.3));
});

test("publisher preview uses local project videos and describes both clip lengths",()=>{
  const entry=catalog.find(row=>row.id==="publisher-preview");
  assert.deepEqual(entry.slots,["video","video"]);
  assert.deepEqual(entry.requirements,["ffmpeg"]);
  assert.equal(entry.target,null);
  for(const kind of ["game","film"])assert.ok(fits(entry,{id:"a".repeat(32),kind}));
  assert.match(entry.detail[0],/silent.*30 fps.*8 seconds.*6 seconds/);
  assert.match(entry.detail[1],/без звуку.*30 кадрів.*8 секунд.*6 секунд/);
  assert.deepEqual(forMachine({tools:[],models:[]}).find(x=>x.id===entry.id).missing,["ffmpeg"]);
});

test("publisher audio cut keeps complete local clips with their own tracks",()=>{
  const entry=catalog.find(row=>row.id==="publisher-preview-audio");
  assert.deepEqual(entry.slots,["video","video"]);
  assert.deepEqual(entry.requirements,["ffmpeg"]);
  assert.equal(entry.target,null);
  for(const kind of ["game","film"])assert.ok(fits(entry,{id:"a".repeat(32),kind}));
  assert.match(entry.detail[0],/2–6 MP4.*original speed.*30 fps.*48 kHz stereo/);
  assert.match(entry.detail[1],/2–6.*MP4.*швидкості.*30 кадрів.*стерео 48 кГц/);
});

test("the ending workflow takes two project videos and requires local FFmpeg",()=>{
  const entry=catalog.find(row=>row.id==="replace-ending");
  assert.deepEqual(entry.slots,["video","video"]);
  assert.deepEqual(entry.requirements,["ffmpeg"]);
  assert.equal(entry.target,null);
  assert.ok(fits(entry,{id:"a".repeat(32),kind:"film"}));
  assert.match(entry.detail[0],/without re-encoding/);
  assert.match(entry.detail[1],/без перекодування/);
});
