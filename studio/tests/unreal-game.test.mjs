import test from "node:test";
import assert from "node:assert/strict";
import {catalog,selection,showUnrealExport} from "../web/unreal-game.mjs";

const id = "a".repeat(32), prefix = "/p/"+id;
const saved = {asset:"b".repeat(32), version:"c".repeat(32),
  rig:{id:"d".repeat(32),model:prefix+"/media/"+"e".repeat(32)+"/rest.glb",skin:true,mesh:true}};

test("only pinned characters in the selected project are eligible",()=>{
  assert.equal(selection(prefix,saved,"desktop").rigVersion,"e".repeat(32));
  for (const other of ["","/p/"+"f".repeat(32)]) assert.throws(()=>selection(other,saved,"desktop"));
  assert.throws(()=>selection(prefix,{...saved,version:null},"desktop"));
  assert.throws(()=>selection(prefix,saved,"web"));
  assert.throws(()=>selection(prefix,{...saved,rig:{...saved.rig,skin:false}},"mobile"));
  assert.deepEqual(Object.keys(catalog.en).sort(),Object.keys(catalog.uk).sort());
});

class Node {
  constructor(tag){this.tag=tag;this.children=[];this.isConnected=true;}
  append(...items){this.children.push(...items)}
  setAttribute(name,value){this[name]=value}
  remove(){this.isConnected=false}
  get valueAsNumber(){return Number(this.value)}
  checkValidity(){return this.valueAsNumber>=this.min&&this.valueAsNumber<=this.max}
}

test("game dialog saves selection, carries settings, and never starts export for Film",async t=>{
  globalThis.document={createElement:tag=>new Node(tag)};
  t.after(()=>delete globalThis.document);
  const a=new Node("div"), b=new Node("div"), downloads=[], calls=[];
  const request = async (path,body) => {
    if(path==="project")return {project:{id,kind:"game"},unrealGameExport:true};
    assert.equal(path,"unreal-game");
    calls.push(body);
    return {url:"bound.zip",character:{joints:2,seconds:1}};
  };
  await showUnrealExport(a,prefix,request,async()=>saved,x=>downloads.push(x));
  await showUnrealExport(b,prefix,async()=>({project:{id,kind:"film"}}));
  assert.equal(b.children[0].isConnected,false);
  const old = new Node("div");
  await showUnrealExport(old,prefix,async()=>({project:{id,kind:"game"}}));
  assert.equal(old.children[0].isConnected,false);
  const [, ,label,details,desktop,mobile]=a.children[0].children;
  await desktop.onclick();
  assert.equal(calls[0].profile,"desktop");
  assert.deepEqual(calls[0].settings,{});
  const box=label.children[0];
  box.checked=true;box.onchange();
  assert.equal(details.hidden,false);
  details.children[1].children[1].value=300;
  await mobile.onclick();
  assert.equal(calls[1].profile,"mobile");
  assert.equal(calls[1].settings.walk_speed,300);
  assert.equal(calls[1].rig,saved.rig.id);
  assert.equal(calls[1].projectId,id);
  assert.equal(calls[1].playable,true);
  details.children[1].children[1].value=800;
  await mobile.onclick();
  assert.equal(calls.length,2);
  assert.equal(downloads.length,2);
});
