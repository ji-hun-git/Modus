const test=require("node:test");
const assert=require("node:assert/strict");
const C=require("./history-core.js");
const S=require("./personal-state.js");

const question="이 위내시경에서 어떤 소견이 있었고 조직검사 결과와 다음 계획은 뭐였어?";
const issuer="합성 은솔검진기관";
const caseNo="EGD-840";
const finding="내시경 소견: 위 전정부에 발적이 관찰되어 조직을 채취했다.";
const plan="후속 계획: 조직검사 보고서를 지참해 외래에서 내용을 확인하기로 했다.";
const histology="조직검사 결과: 제출된 위 조직에서 만성 염증 소견이 관찰되었다.";
const pending=/조직검사 결과 미확인/;
const confirmed=/조직검사 결과 확인/;
const notes=r=>r.notes.join("\n");
test("arrival of pathology leaves a question exclusively about the endoscopic impression current",()=>{
  const e=exam(),p=biopsy(),b=workspace(e);
  const find=()=>S.answer(b,"위내시경 당시 내시경 소견만 알려줘",e.id);
  const first=find();citations(first,e,[finding]);
  b.assets.push(p);
  assert.equal(S.signature(first),S.signature(find()));
  assert.ok(find().refs.every(f=>f.id===e.id));
});
test("a date-only query does not substitute the collection date for an unknown issue date",()=>{
  const e=exam(),p=biopsy(caseNo,{day:"2026-09-11",sourceDates:{sampled:"2026-09-11"}});
  const r=S.answer(workspace(e,p),"2026-09-12 당시 위내시경 조직검사 결과와 다음 계획은?",e.id);
  assert.match(notes(r),pending);
  assert.ok(r.refs.every(f=>f.id!==p.id));
});
const answer=(book,scope)=>S.answer(book,question,scope.id);
const workspace=(...assets)=>({...C.empty(),assets});

function document(title,day,lines,options={}){
  return {id:C.id(),title,day,sourceDates:{issued:day},quote:[title,...lines].join("\n"),
    kind:"medical",issuer,created:C.now(),subject:"self",tags:[],about:"",locator:"PDF 1쪽",file:null,...options};
}
function exam(number=caseNo,options={}){
  return document("위내시경 결과지","2026-09-11",["검사번호: "+number,"검사일: 2026-09-11",finding,plan],options);
}
function biopsy(number=caseNo,options={},result=histology){
  const lines=[...(number?["관련 검사번호: "+number]:[]),"검체: 위 전정부",result];
  return document("조직병리 결과지","2026-09-15",lines,options);
}
function citations(r,source,lines){
  for(const quote of lines){
    const ref=r.refs.find(f=>f.id===source.id && f.quote===quote);
    assert.ok(ref,quote);
    assert.equal(C.passages(source)[ref.line-1],quote);
    assert.equal(ref.locator,"PDF 1쪽");
  }
}
test("a missing number printed on both forms cannot connect them",()=>{
  const e=exam("미발급"),p=biopsy("미발급");
  const r=answer(workspace(e,p),e);
  assert.match(notes(r),pending);assert.ok(r.refs.every(f=>f.id!==p.id));
});
test("an explicit absence of biopsy on the endoscopy does not silently confirm another report",()=>{
  const e=exam(),p=biopsy();e.quote+="\n조직검사: 시행하지 않음";
  const r=answer(workspace(e,p),e);
  assert.doesNotMatch(notes(r),confirmed);assert.match(notes(r),/대조 필요/);
  citations(r,e,["조직검사: 시행하지 않음"]);
});
test("an endoscopy alone retains the impression and next plan while its biopsy result is unknown",()=>{
  const e=exam(),r=answer(workspace(e),e);
  citations(r,e,[finding,plan]);
  assert.match(notes(r),pending);
  assert.doesNotMatch(notes(r),/음성|미시행|정상/);
});
test("the later matching pathology supplies its source and report date even when imported before the procedure",()=>{
  const e=exam(),p=biopsy();
  for(const records of [[e,p],[p,e]]){
    const b=workspace(...records),r=answer(b,e);
    assert.match(notes(r),confirmed);assert.doesNotMatch(notes(r),pending);
    citations(r,e,[finding,plan]);citations(r,p,[histology]);
    assert.equal(r.refs.find(f=>f.quote===histology).day,"2026-09-15");
  }
});
test("another encounter, issuer or person cannot satisfy the question even with an old about pointer",()=>{
  const e=exam();
  for(const unrelated of [
    biopsy("EGD-841",{about:e.id}),biopsy(caseNo,{issuer:"다른 합성기관",about:e.id}),
    biopsy(caseNo,{subject:"family",about:e.id}),biopsy("",{about:e.id}),
    biopsy(caseNo,{kind:"self",about:e.id})]){
    const r=answer(workspace(e,unrelated),e);
    assert.ok(r.refs.every(f=>f.id!==unrelated.id),"unrelated source leaked: "+unrelated.quote);
    assert.match(notes(r),pending);
  }
});
test("duplicate procedure identities prevent a shared accession number attaching to either procedure",()=>{
  const first=exam(),second=exam(),p=biopsy();
  for(const scope of [first,second]){
    const r=answer(workspace(first,second,p),scope);
    assert.match(notes(r),pending);
    assert.ok(r.refs.every(f=>f.id!==p.id));
  }
});
test("even an identical accession cannot override an impossible issue date or an explicitly different organ",()=>{
  const e=exam();
  const early=biopsy(caseNo,{day:"2026-09-07",sourceDates:{issued:"2026-09-07"}});
  early.quote+="\n발행일: 2026-09-07";
  const colon=biopsy();
  colon.quote=colon.quote.replace("검체: 위 전정부","검체: S상결장");
  for(const unrelated of [early,colon]){
    const r=answer(workspace(e,unrelated),e);
    assert.match(notes(r),pending);
    assert.ok(r.refs.every(f=>f.id!==unrelated.id));
  }
});
test("a received form saying the result is pending does not promote it to a confirmed biopsy",()=>{
  const e=exam();
  for(const statement of ["판독 중","결과 미수령","결과가 아직 나오지 않았습니다."]){
    const p=biopsy(caseNo,{},"조직검사 결과: "+statement),r=answer(workspace(e,p),e);
    assert.match(notes(r),pending,statement);assert.doesNotMatch(notes(r),confirmed);
  }
});
test("a printed negative finding is an available result with its own exact quotation",()=>{
  const e=exam(),line="조직검사 결과: 제출된 위 조직에서 악성 세포는 관찰되지 않았다.";
  const p=biopsy(caseNo,{},line),r=answer(workspace(e,p),e);
  assert.match(notes(r),confirmed);assert.doesNotMatch(notes(r),pending);
  citations(r,p,[line]);
});
test("new pathology and its correction re-open only the concerned case and preserve the source of earlier answers",()=>{
  const e=exam(),other=exam("EGD-960"),p=biopsy(),b=workspace(e,other);
  const before=answer(b,e),independent=answer(b,other);
  const session={id:C.id(),text:question,scope:e.id,versions:[{...before,at:C.now()}]};
  b.answers=[session];
  b.assets.push(p);
  const received=answer(b,e);
  assert.notEqual(S.signature(before),S.signature(received));
  session.versions.push({...received,at:C.now()});
  const correctedLine="조직검사 결과: 제출된 위 조직에서 활동성 염증 소견이 관찰되었다.";
  const corrected=biopsy(caseNo,{revises:p.id},correctedLine);
  b.assets.push(corrected);
  const next=answer(b,e);
  citations(next,corrected,[correctedLine]);
  assert.ok(next.refs.every(f=>f.id!==p.id));
  assert.equal(S.signature(answer(b,other)),S.signature(independent));
  const restored=C.validate(JSON.parse(JSON.stringify(b)));
  assert.match(notes(restored.answers[0].versions[0]),pending);
  citations(restored.answers[0].versions[1],p,[histology]);
  citations(answer(restored,e),corrected,[correctedLine]);
});
test("a dated question selects the report in effect then even after a later corrected report arrives",()=>{
  const e=exam(),p=biopsy(),b=workspace(e,p);
  const asOf=day=>S.answer(b,day+" 당시 위내시경 조직검사 결과와 다음 계획은?",e.id);
  const changedLine="조직검사 결과: 제출된 위 조직에서 정정된 기관 소견을 확인했다.";
  const next=biopsy(caseNo,{revises:p.id,day:"2026-09-20",sourceDates:{issued:"2026-09-20"}},changedLine);
  const original=asOf("2026-09-17");
  assert.match(notes(original),confirmed);citations(original,p,[histology]);
  b.assets.push(next);
  assert.match(notes(asOf("2026-09-14")),pending);
  const historical=asOf("2026-09-17");
  assert.equal(S.signature(historical),S.signature(original));
  assert.ok(historical.refs.every(f=>f.id!==next.id));
  const corrected=asOf("2026-09-20");
  citations(corrected,next,[changedLine]);assert.ok(corrected.refs.every(f=>f.id!==p.id));
});
