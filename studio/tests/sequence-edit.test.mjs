import test from "node:test";
import assert from "node:assert/strict";
import {channel,blank,validate,changeTempo,replace,clip,portion,removeRange} from "../web/sequence-edit.mjs";

test("replace only the selected instrument and interval",()=>{
  const song=blank("Fixture"),a=channel("piano","One"),b=channel("bass","Two");
  const first={at:0,duration:12,velocity:90,pitch:49};
  a.notes=[first];b.notes=[{...first}];song.tracks=[a,b];
  const before=structuredClone(b);
  replace(song,0,4,8,{tracks:[{name:"New",instrument:"piano",notes:[{...first,duration:4,pitch:67}]}]},false);
  assert.deepEqual(b,before);
  assert.deepEqual(a.notes.map(n=>[n.at,n.duration,n.pitch]),[[0,4,49],[8,4,49],[4,4,67]]);
  validate(song,new Map());
});
test("audio cut preserves the source and adjusts seconds at either side",()=>{
  const song=blank("Fixture"),a=channel("audio","Take");
  song.tracks=[a];a.clips=[clip("a",0,16)];
  const buffers=new Map([["a",{duration:8}],["b",{duration:3}]]);
  replace(song,0,4,10,{file:"b"},false,3);
  assert.deepEqual(a.clips.map(c=>[c.file,c.at,c.duration,c.offset]),[["a",0,4,0],["a",10,6,5],["b",4,6,0]]);
  changeTempo(song,90);validate(song,buffers);
  assert.equal(a.clips[2].duration,4.5);
  assert.equal(a.clips[1].offset,5);
  a.clips[2].duration=9;
  assert.throws(()=>validate(song,buffers),/source/);
});
test("range deletion preserves adjacent notes and an unrelated copy",()=>{
  const a=channel("lead","A");
  a.notes=[{at:4,duration:1,pitch:64,velocity:70}];
  const b=structuredClone(a);
  removeRange(a,0,4,110);assert.deepEqual(a,b);
  removeRange(a,4,5,110);assert.equal(a.notes.length,0);assert.equal(b.notes.length,1);
  assert.equal(portion(b.notes[0],6,9,110),null);
});
test("full composition resets only the current arrangement",()=>{
  const original=blank("Local");original.tracks=[channel("drums","D")];
  const draft=structuredClone(original);
  replace(draft,0,0,32,{file:"new"},true,16);
  assert.equal(draft.tracks[0].instrument,"audio");assert.equal(original.tracks[0].instrument,"drums");
  validate(draft,new Map([["new",{duration:16}]]));
});

test("allow only a small silent audio tail and never an empty source",()=>{
  const song=blank("Timing"),t=channel("audio","Voice");
  song.tracks=[t];
  const buffers=new Map([["source",{duration:1}]]);
  t.clips=[clip("source",0,2.01)];
  validate(song,buffers);
  t.clips[0].duration=2.012;
  assert.throws(()=>validate(song,buffers),/source/);
  t.clips[0].offset=1;
  t.clips[0].duration=.001;
  assert.throws(()=>validate(song,buffers),/source/);
});
