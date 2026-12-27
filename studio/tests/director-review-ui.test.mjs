import test from "node:test";
import assert from "node:assert/strict";
import {qualityState,reviewRequest,reviewSummary} from "../web/director-review-ui.mjs";

const shot=(id,verdict="pending")=>({id,state:"ready",take:{id:"take-"+id,signature:"signature-"+id,sha256:"digest-"+id},
 quality:{state:verdict,record:verdict==="pending"?null:{id:"review-"+id,take:"take-"+id,signature:"signature-"+id,sha256:"digest-"+id,verdict,reasons:[],note:"",source:"manual"}}});
const context=()=>({busy:false,dirty:false,selected:"a",take:"take-a",state:{revision:"plan-1",review:{enabled:true,revision:"reviews-1"},shots:[shot("a"),shot("b","approved")]}});
const decision={shot:"a",take:"take-a",verdict:"approved",reasons:["identity"],note:"Matches the reference."};

test("enabling the review gate requires every current take while legacy behavior is preserved",()=>{
 const state=context().state;
 assert.equal(reviewSummary({...state,review:{enabled:false}}).assemblyAllowed,true);
 assert.equal(reviewSummary(state).assemblyAllowed,false);
 state.shots[0]=shot("a","approved");assert.equal(reviewSummary(state).assemblyAllowed,true);
 state.shots.push({id:"c",state:"pending",take:null,quality:{state:"missing",record:null}});
 assert.equal(reviewSummary(state).assemblyAllowed,false);assert.equal(reviewSummary(state).missing,1);
 assert.equal(reviewSummary({...state,shots:[]}).assemblyAllowed,false);
});

test("replacing or editing a take never inherits approval from its old receipt",()=>{
 const original=shot("a","approved");
 for(const replacement of [
  {...original,take:{...original.take,id:"new-take"}},
  {...original,take:{...original.take,signature:"new-signature"}},
  {...original,take:{...original.take,sha256:"changed-digest"}},
  {...original,take:{...original.take,sha256:undefined}},
  {...original,quality:{...original.quality,record:{...original.quality.record,sha256:undefined}}},
  {...original,take:{...original.take,sha256:undefined},quality:{...original.quality,record:{...original.quality.record,sha256:undefined}}},
  {...original,state:"edited"},
 ]){
  assert.equal(qualityState(replacement),"pending");
  assert.equal(reviewSummary({review:{enabled:true},shots:[replacement]}).assemblyAllowed,false);
 }
 assert.equal(qualityState(original),"approved");
});

test("rejected-only retry freezes the plan and review revisions without broadening the selected work",()=>{
 const ctx=context();ctx.state.shots[0]=shot("a","rejected");
 assert.deepEqual(reviewSummary(ctx.state),{missing:0,pending:0,approved:1,rejected:1,total:2,assemblyAllowed:false});
 const request=reviewRequest(ctx,"retry");
 assert.deepEqual(request,{expectedRevision:"plan-1",expectedReviewRevision:"reviews-1"});
 ctx.state.review.revision="reviews-2";
 assert.equal(request.expectedReviewRevision,"reviews-1");
 ctx.state.shots[0]=shot("a","approved");assert.throws(()=>reviewRequest(ctx,"retry"),/review_none_rejected/);
});

test("a review belongs only to the currently selected current take",()=>{
 const ctx=context();
 assert.deepEqual(reviewRequest(ctx,"verdict",decision),{expectedRevision:"plan-1",expectedReviewRevision:"reviews-1",...decision});
 for(const changed of [{take:"historical-take"},{selected:"b"},{busy:true},{dirty:true}])
  assert.throws(()=>reviewRequest({...ctx,...changed},"verdict",decision),/review_/);
 ctx.state.shots[0].state="edited";assert.throws(()=>reviewRequest(ctx,"verdict",decision),/review_regenerate_edited/);
});

test("mode changes are explicit and use the exact review revision",()=>{
 const ctx=context();
 assert.deepEqual(reviewRequest(ctx,"mode"),{expectedRevision:"plan-1",expectedReviewRevision:"reviews-1",enabled:false});
 ctx.state.review={enabled:false,revision:null};
 assert.deepEqual(reviewRequest(ctx,"mode"),{expectedRevision:"plan-1",expectedReviewRevision:null,enabled:true});
 assert.throws(()=>reviewRequest(ctx,"verdict",decision),/review_disabled/);
 ctx.state.revision=null;assert.throws(()=>reviewRequest(ctx,"mode"),/review_save_first/);
});

test("review notes and reason lists preserve user content without accepting unsupported decisions",()=>{
 const ctx=context();
 const body=reviewRequest(ctx,"verdict",{...decision,reasons:["identity","identity","motion"],note:"  Обличчя змінилося.  "});
 assert.deepEqual(body.reasons,["identity","motion"]);assert.equal(body.note,"Обличчя змінилося.");
 for(const changed of [{verdict:"automatic-pass"},{reasons:["age-estimate"]},{note:"x".repeat(2001)},{shot:"b"}])
  assert.throws(()=>reviewRequest(ctx,"verdict",{...decision,...changed}),/review_/);
});
