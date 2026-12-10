const {test}=require("node:test");
const assert=require("node:assert/strict");
const C=require("./history-core.js"), S=require("./personal-state.js"), K=require("./colorectal.js");
const R=require("./report-context.js"), catalog=require("./test-catalog.json");
const doc=(id,title,issuer,lines)=>({id,title,issuer,subject:"self",quote:[title,"발행기관: "+issuer,...lines].join("\n"),
  day:"",created:C.now(),locator:"PDF 1쪽",kind:"medical",file:null,tags:[],about:""});
const fit=doc("fit","분변잠혈검사 결과지","합성 강변",["검진번호: FIT-91","검사일: 2026-08-10","분변잠혈검사 결과: 양성"]);
const exam=doc("exam","대장내시경 결과지","합성 물결",["검사번호: END-17","관련 검진번호: FIT-91","의뢰기관: 합성 강변","검사일: 2026-08-18","내시경 소견: 하행결장 조직을 채취했다."]);
const path=doc("path","병리 보고서","합성 외부수탁실",["병리번호: LAB-92","검체: 하행결장","검체 채취일: 2026-08-18","관련 검사번호: END-17","의뢰기관: 합성 물결","발행일: 2026-08-23","병리 결과: 제출 조직에 염증 소견.","후속 계획: 외래에서 원문을 확인하기로 했다."]);
const book=(...assets)=>({...C.empty(),assets});
const answer=b=>S.answer(b,K.question,fit.id);
const change=(a,from,to)=>({...a,quote:a.quote.replace(from,to)});
test("cross-institution identifiers support both edges with verbatim evidence in any import order",()=>{
  for(const sources of [[fit,exam,path],[path,exam,fit]]){
    const b=book(...sources),r=answer(b);
    assert.equal(r.notes[0],"대장검진 · 조직검사 결과 확인");
    assert.equal(r.notes.filter(s=>s.includes("기관·번호 일치")).length,2);
    for(const a of sources)assert.ok(r.refs.some(f=>f.id===a.id && f.quote.includes("기관: ")));
    assert.ok(r.refs.some(f=>f.id===path.id && f.role==="histology"));
    for(const f of r.refs)assert.equal(C.passages(sources.find(a=>a.id===f.id))[f.line-1],f.quote);
  }
});
test("external pathology with only a lab accession stays outside the case until reviewed, holds persist",()=>{
  const ambiguous=change(change(path,"관련 검사번호: END-17","병리 접수번호: END-17"),"의뢰기관: 합성 물결","의뢰기관: 미기재");
  const b=book(fit,exam,ambiguous);
  assert.equal(K.graph(b).edges.get("path").parent,"");
  assert.ok(!answer(b).refs.some(f=>f.id==="path"));
  K.choose(b,"path","exam");
  const reopened=C.validate(JSON.parse(JSON.stringify(b)));
  assert.ok(answer(reopened).notes.some(s=>s.includes("내가 원문을 확인해 연결")));
  assert.ok(answer(reopened).refs.some(f=>f.role==="histology"));
  K.choose(reopened,"path","");
  assert.ok(!answer(C.validate(reopened)).refs.some(f=>f.id==="path"));
  assert.throws(()=>C.validate({...b,colonDecisions:[{child:"absent",parent:"exam",at:C.now()}]}));
});
test("an explicit mismatch is never an owner-link candidate, even with a stale selection",()=>{
  for(const mismatch of [change(path,"END-17","END-18"),change(path,"합성 물결","다른 기관"),
    change(path,"08-18","08-09"),change(path,"08-23","08-01"),change(path,"하행결장","위 전정부"),
    change(path,"END-17","END-17\n관련 검사번호: END-18"),{...path,subject:"family"}]){
    const b=book(fit,exam,mismatch);b.colonDecisions=[{child:"path",parent:"exam",at:C.now()}];
    assert.ok(!answer(b).refs.some(f=>f.id==="path"));assert.throws(()=>K.choose(b,"path","exam"));
  }
});
test("duplicate identifiers require selection, and revised editions require a fresh manual decision",()=>{
  const b=book(fit,exam,{...exam,id:"duplicate"},path);
  assert.equal(K.graph(b).edges.get("path").candidates.length,2);assert.equal(K.graph(b).edges.get("path").parent,"");
  K.choose(b,"path","duplicate");
  assert.equal(K.graph(b).edges.get("path").parent,"duplicate");
  const newPath={...change(path,"END-17","미기재"),id:"new-path",revises:"path"};
  b.assets.push(newPath);assert.equal(K.graph(b).edges.get("new-path").parent,"");
  assert.ok(!answer(b).refs.some(f=>f.id==="new-path"||f.id==="path"));
});
test("a pending or undated pathology does not assert a result at an earlier cutoff",()=>{
  const pending=change(path,"제출 조직에 염증 소견.","결과 대기");
  assert.equal(answer(book(fit,exam,pending)).notes[0],"대장검진 · 조직검사 결과 미확인");
  const b=book(change(fit,"검진번호:","발행일: 2026-08-11\n검진번호:"),change(exam,"검사번호:","발행일: 2026-08-19\n검사번호:"),path);
  assert.equal(S.answer(b,"2026-08-20 당시 대장검진 결과",fit.id).notes[0],"대장검진 · 조직검사 결과 미확인");
});
test("public vocabulary matches the printed item and keeps the reading sets as candidates",()=>{
  for(const [d,expected] of [[fit,["D3201002"]],[exam,["D3207001","D3208001","D3209001"]],[path,["D3212001"]]]){
    assert.deepEqual(R.describe(d.quote,"medical",catalog).matches.map(r=>r.codes),expected);
  }
  assert.equal(R.describe(change(fit,"분변잠혈검사 결과: 양성","검사 일정: 미정").quote,"medical",catalog).matches.length,0);
});
test("stated different collection sites and procedures with no biopsy cannot be linked",()=>{
  for(const extra of ["검체 부위: 상행결장","생검 여부: 미시행"]){
    const b=book(fit,{...exam,quote:exam.quote+"\n"+extra},path);
    assert.equal(K.graph(b).edges.get("path").candidates.length,0);
    assert.throws(()=>K.choose(b,"path","exam"));
    assert.equal(answer(b).notes[0],"대장검진 · 조직검사 결과 미확인");
  }
});
test("a question scoped to one of two colonoscopies uses only that branch of a FIT episode",()=>{
  const other={...change(exam,"END-17","END-18"),id:"second"};
  const b=book(fit,exam,other,path);
  const r=S.answer(b,K.question,other.id);
  assert.deepEqual([...new Set(r.refs.map(f=>f.id))],["fit","second"]);
  assert.equal(r.notes[0],"대장검진 · 조직검사 결과 미확인");
});
test("an unlocalized external report with a matching accession or collection day requires owner review",()=>{
  const unlocalized=change(path,"검체: 하행결장","검체: 생검 조직");
  const b=book(fit,exam,unlocalized);
  const edge=K.graph(b).edges.get("path");
  assert.equal(edge.parent,"");assert.equal(edge.candidates[0].basis,"review");
  assert.ok(!answer(b).refs.some(f=>f.id==="path"));
  K.choose(b,"path","exam");
  assert.ok(answer(b).refs.some(f=>f.id==="path" && f.quote==="병리번호: LAB-92"));
  assert.ok(!K.graph(book(fit,exam,change(unlocalized,"생검 조직","위 전정부"))).nodes.some(n=>n.a.id==="path"));
});
test("case cards share the review candidate, and only the chosen case gains the pathology and its plan",()=>{
  const extra={...change(change(exam,"FIT-91","FIT-00"),"END-17","END-23"),id:"extra"};
  const outside=change(change(path,"관련 검사번호: END-17","관련 검사번호: 미기재"),"검체: 하행결장","검체: 생검 조직");
  const b=book(outside,extra,fit,exam,{...path,id:"family",subject:"family"});
  const cards=()=>K.episodes(b).cases;
  assert.equal(cards().length,2);
  assert.ok(cards().every(c=>c.review.some(n=>n.a.id==="path") && c.members.every(n=>n.t!=="path")));
  K.choose(b,"path","");
  assert.ok(cards().every(c=>c.review.length===1));
  K.choose(b,"path","exam");
  const restored=K.episodes(C.validate(JSON.parse(JSON.stringify(b)))).cases;
  assert.deepEqual(restored.find(c=>c.root.a.id==="fit").members.map(n=>n.a.id).sort(),["exam","fit","path"]);
  assert.deepEqual(restored.find(c=>c.root.a.id==="extra").members.map(n=>n.a.id),["extra"]);
  assert.ok(restored.every(c=>!c.review.length));
});
test("institution names that differ only in spacing or width still link the same case",()=>{
  const spaced=change(exam,"의뢰기관: 합성 강변","의뢰기관: 합성강변");
  assert.equal(K.graph(book(fit,spaced,path)).edges.get("exam").parent,"fit");
  const wide=change(path,"의뢰기관: 합성 물결","의뢰기관: 합성　물결");
  assert.equal(K.graph(book(fit,exam,wide)).edges.get("path").parent,"exam");
});
test("printed dates followed by a time or weekday keep both links",()=>{
  const timed=change(exam,"검사일: 2026-08-18","검사일: 2026-08-18 10:30");
  const weekday=change(path,"검체 채취일: 2026-08-18","검체 채취일: 2026.08.18(화)");
  const g=K.graph(book(fit,timed,weekday));
  assert.equal(g.edges.get("exam").parent,"fit");
  assert.equal(g.edges.get("path").parent,"exam");
});
test("pathology without a sampling date is not auto-linked to a colonoscopy years earlier",()=>{
  const old=change(change(exam,"검사일: 2026-08-18","검사일: 2024-03-02"),"관련 검진번호: FIT-91","관련 검진번호: 미기재");
  const undated=change(change(path,"검체 채취일: 2026-08-18\n",""),"발행일: 2026-08-23","발행일: 2026-09-01");
  const edge=K.graph(book(old,undated)).edges.get("path");
  assert.equal(edge.parent,"");
  assert.ok(edge.candidates.length && edge.candidates.every(c=>c.basis==="review"));
  const prompt=change(path,"검체 채취일: 2026-08-18\n","");
  assert.equal(K.graph(book(fit,exam,prompt)).edges.get("path").parent,"exam");
});
test("deleting a record that the owner linked by hand keeps the space valid",()=>{
  const ambiguous=change(change(path,"관련 검사번호: END-17","병리 접수번호: END-17"),"의뢰기관: 합성 물결","의뢰기관: 미기재");
  for(const removed of ["exam","path"]){
    const b=book(fit,exam,ambiguous);
    K.choose(b,"path","exam");
    C.removeAsset(b,removed);
    assert.ok(!b.assets.some(a=>a.id===removed));
    assert.ok(!(b.colonDecisions||[]).some(d=>d.child===removed || d.parent===removed));
    assert.doesNotThrow(()=>C.validate(JSON.parse(JSON.stringify(b))));
  }
});
