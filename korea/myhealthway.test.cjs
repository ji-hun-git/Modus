const test=require("node:test"),assert=require("node:assert/strict");
const API=require("./myhealthway.js"),C=require("./history-core.js");
const packet=type=>structuredClone(require("./fixtures/myhealthway/"+type+".json"));
const fit=()=>API.parse(packet("Observation"),"Observation")[0];
function pdf(row,quote=row.quote,id="pdf"){
  return {id,title:"검사.pdf",kind:"medical",subject:"self",issuer:row.issuer,quote,created:C.now(),
    day:row.day,tags:[],about:"",locator:"PDF 1쪽",file:{data:"eA==",hash:"0".repeat(64),name:"검사.pdf"}};
}
test("three pinned search responses project distinct source dates and verbatim findings",()=>{
  const rows=["Observation","Procedure","DiagnosticReport"].map(t=>API.parse(packet(t),t)[0]);
  assert.equal(rows[0].result,"양성");assert.equal(rows[1].issued,"");
  assert.equal(rows[2].sampleDay,"2026-10-12");assert.equal(rows[2].issued,"2026-10-16");
  const b=C.empty();
  for(const r of rows)API.save(b,r.raw,"new");
  C.validate(b);
  for(const r of rows)assert.equal(API.save(b,r.raw,"new"),"이미 받음");
  assert.equal(b.assets.length,3);
});
test("existing PDF remains the primary source after a duplicate import and archive restore",()=>{
  const r=fit(),a=pdf(r),b={...C.empty(),assets:[a]};
  assert.equal(API.inspect(b,r).state,"duplicate");assert.throws(()=>API.save(b,r.raw,"new"));
  assert.equal(API.save(b,r.raw,a.id),"원문 추가");
  const restored=C.validate(JSON.parse(JSON.stringify(b)));
  assert.equal(restored.assets.length,1);assert.deepEqual(restored.assets[0].file,a.file);
  assert.equal(a.healthwayMatch,"exact");assert.equal(API.inspect(restored,r).state,"received");
  const changed=API.read({...r.raw,valueString:"음성"});
  assert.equal(API.inspect(b,changed).state,"changed");
  assert.equal(API.save(b,changed.raw,"new"),"보류");assert.equal(a.healthway[0].valueString,"양성");
  assert.equal(API.inspect(b,API.read({...r.raw,id:"new-logical-id"})).state,"changed");
});
test("missing accession or duplicate candidates require deliberate review, contradictory results cannot merge",()=>{
  const r=fit(),a=pdf(r,r.quote.replace("검진번호: FM-702","검진번호 미기재")),b={...C.empty(),assets:[a]};
  assert.equal(API.inspect(b,r).state,"review");assert.equal(API.save(b,r.raw,"hold"),"보류");
  assert.equal(a.healthway,undefined);API.save(b,r.raw,a.id);assert.equal(a.healthwayMatch,"owner");
  const conflict=pdf(r,r.quote.replace("양성","음성")),other={...C.empty(),assets:[conflict]};
  assert.ok(API.inspect(other,r).candidates[0].conflict);assert.throws(()=>API.save(other,r.raw,conflict.id));
  const twin={...C.empty(),assets:[pdf(r),pdf(r,r.quote,"pdf-two")]};assert.equal(API.inspect(twin,r).state,"review");
  const family={...C.empty(),assets:[{...pdf(r),subject:"family"}]};assert.equal(API.inspect(family,r).state,"new");
  const dated=pdf(r,r.quote.replace("2026-10-06","2026.10.06").replace("2026-10-07","2026년 10월 7일"));
  assert.equal(API.inspect({...C.empty(),assets:[dated]},r).state,"duplicate");
  const unprinted=pdf(r,r.quote.replace("발행기관: 합성 솔빛검진원","발행기관: 미기재"));
  assert.equal(API.inspect({...C.empty(),assets:[unprinted]},r).state,"review");
});
test("invalid, partial, cancelled or wrong-subject responses never enter personal memory",()=>{
  const b=packet("Observation");
  for(const mutate of [
    p=>p.total++,p=>p.link.push({relation:"next",url:"https://example.invalid"}),
    p=>p.entry[0].resource.subject.reference="Patient/other",
    p=>p.entry[0].resource.status="entered-in-error",p=>p.entry[0].resource.meta.profile=[],
    p=>p.entry[0].resource.effectiveDateTime="2026-02-30",
    p=>p.entry[0].resource.valueString="양성\n검사번호: 다른-번호",
    p=>p.entry[0].resource.code.coding[0].code="different",
    p=>p.entry[0].resource.modifierExtension=[{}],
    p=>p.entry[0].resource.valueBoolean=true
  ]){const copy=structuredClone(b);mutate(copy);assert.throws(()=>API.parse(copy,"Observation"));}
  const p=packet("DiagnosticReport");p.entry[0].resource.contained[0].subject.reference="Patient/other";
  assert.throws(()=>API.parse(p,"DiagnosticReport"));
});
test("a saved space still opens after the matching rules change in a later release",()=>{
  const r=fit(),a=pdf(r),b={...C.empty(),assets:[a]};
  API.save(b,r.raw,a.id);
  const scope=API.parse(packet("Procedure"),"Procedure")[0];
  API.save(b,scope.raw,"new");
  const saved=JSON.parse(JSON.stringify(b));
  const inspect=API.inspect,read=API.read;
  API.inspect=()=>({state:"review",candidates:[{asset:a,exact:false,conflict:true}]});
  API.read=()=>{throw Error("quote format changed");};
  try{assert.doesNotThrow(()=>C.validate(structuredClone(saved)));}
  finally{API.inspect=inspect;API.read=read;}
});
test("a stored resource attached twice is still rejected as a damaged space",()=>{
  const r=fit(),a=pdf(r),b={...C.empty(),assets:[a]};
  API.save(b,r.raw,a.id);
  const twin={...structuredClone(a),id:"pdf-two"};
  assert.throws(()=>C.validate({...structuredClone(b),assets:[structuredClone(a),twin]}));
});
