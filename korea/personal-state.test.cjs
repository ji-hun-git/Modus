const test=require("node:test"),assert=require("node:assert/strict");
const C=require("./history-core.js"),S=require("./personal-state.js");
const book=(...assets)=>({...C.empty(),assets});
function doc(quote,parts={}){
  return {id:C.id(),kind:"medical",title:"합성 기록",issuer:"합성 한빛기관",day:"2026-10-03",created:C.now(),
    locator:"검토한 원문",quote,subject:"self",tags:[],about:"",file:null,...parts};
}
const notes=r=>r.notes.join("\n");
const values=r=>r.refs.map(f=>f.value);
test("screening review uses the performed date, keeps sources distinct, and projects only relevant owner events",()=>{
  const H=require("./checkup-history.js");
  const exam=doc("일반건강검진 결과통보서\n검진일: 2025-04-09\n혈압: 139/86 mmHg\n체중: 72 kg",{sourceDates:{issued:"2025-05-05"}});
  const medication=doc("기록일: 2025-04-12\n복용 중단: 연습정",{sourceDates:{issued:"2025-04-25"}});
  const before=doc("기록일: 2025-04-08\n집 혈압: 100/60 mmHg",{kind:"self"});
  const home=doc("기록일: 2025-04-09\n집 혈압: 118/74 mmHg\n집 수축기 혈압: 126 mmHg",{kind:"self"});
  const mixed=doc("측정일: 2025-04-10\n측정 장소: 자택\n혈압: 119/75 mmHg");
  const ambiguous=doc("혈압: 125/78 mmHg",{sourceDates:{issued:"2025-04-25"}});
  const family=doc("기록일: 2025-04-11\n집 체중: 55 kg",{subject:"family"});
  const future=doc("검진일: 2099-01-01\n체중: 72 kg");
  const b=book(family,before,future,mixed,exam,ambiguous,medication,home);
  const r=S.answer(b,H.question);checkSource(b,r);
  assert.deepEqual(r.refs.filter(f=>[family.id,before.id,future.id].includes(f.id)),[]);
  assert.equal(r.refs.find(f=>f.id===ambiguous.id).eventDay,"");
  const bp=H.groups(b,r.refs);
  assert.deepEqual(bp.find(g=>g.label==="혈압 · 검진기관·병원").rows.map(r=>r.value),["139/86 mmHg"]);
  assert.deepEqual(bp.find(g=>g.label==="혈압 · 집").rows.map(r=>r.valid),[true,false,true]);
  assert.equal(r.refs.find(f=>f.id===medication.id).eventDay,"2025-04-12");
  const q={id:C.id(),text:H.question,scope:"",versions:[{...r,at:C.now()}]};b.answers=[q];
  C.validate(b);
  const changed=doc(medication.quote.replace("04-12","04-13"),{revises:medication.id,sourceDates:medication.sourceDates});
  b.assets.push(changed);
  assert.notEqual(S.signature(S.answer(b,H.question)),S.signature(r));C.validate(b);
  assert.ok(S.answer(b,"검진 이후 체중은 어떻게 변했어?").refs.every(f=>["screeningDate","weight"].includes(f.role)));
  assert.equal(S.answer(book(ambiguous),H.question).refs.length,0);
  assert.equal(S.answer(b,"2025-04-08 기준 지난 검진 이후 뭐가 달라졌어?").refs.length,0);
  assert.equal(H.requested("지난 검진 이후 공복혈당 비교해 줘"),false);
  b.assets.push(doc("검진일: 2025-04-10",{revises:exam.id}),doc("검진일: 2025-04-14",{revises:exam.id}));
  assert.match(notes(S.answer(b,H.question)),/기준일을 정할 수 없/);
});
test("long screening histories fit an encrypted answer and disclose partial coverage",()=>{
  const H=require("./checkup-history.js"),rows=Array.from({length:510},(_,i)=>"집 체중: "+(60+i/100)+" kg");
  const b=book(doc("검진일: 2025-01-01"),doc("기록일: 2025-01-02\n"+rows.join("\n")+"\n수면 기록: 취침 일지",{kind:"self"}));
  const r=S.answer(b,H.question);assert.equal(r.refs.length,500);assert.match(notes(r),/일부 표시/);
  assert.ok(r.refs.some(f=>f.role==="life"));assert.equal(new Set(r.refs.map(f=>f.id+"/"+f.line)).size,500);
  b.answers=[{id:C.id(),text:H.question,scope:"",versions:[{...r,at:C.now()}]}];C.validate(b);
});
function checkSource(b,r){for(const f of r.refs)assert.equal(C.passages(b.assets.find(a=>a.id===f.id))[f.line-1],f.quote);}
test("A01–A02 actual use, stop and past prescription follow dated evidence",()=>{
  const rx=doc("처방약: 연습정"),taken=doc("현재 복용약: 연습정",{day:"2026-10-10"}),stop=doc("복용 중단: 연습정",{day:"2026-11-11"});
  const b=book(rx);
  assert.deepEqual(S.answer(b,"현재 복용약?").refs.map(f=>f.role),["prescribed"]);
  assert.match(notes(S.answer(b,"현재 복용약?")),/현재 복용을 확정할 수 없습니다/);
  b.assets.push(stop,taken);
  assert.deepEqual(S.answer(b,"현재 복용약?").refs.map(f=>f.id),[stop.id]);
  assert.deepEqual(S.answer(b,"2026-11-01 당시 복용약?").refs.map(f=>f.id),[taken.id]);
  assert.equal(b.assets.length,3);
  b.assets.push(doc("현재 복용약: 연습정",{day:stop.day}));
  assert.match(notes(S.answer(b,"현재 복용약?")),/충돌/);
});
test("A03–A06 unknown allergies, conditional questions, DTC and family retain their scope",()=>{
  const b=book(doc("유당 분해: 보통",{kind:"dna",study:"dtc"}),doc("가족 진단: 합성 진단명"));
  const before=JSON.stringify(b),r=S.answer(b,"만약 우유 알레르기가 있다면?");
  assert.match(notes(r),/확인 기록이 없습니다/);assert.match(notes(r),/별도의 반응 기록/);
  assert.deepEqual(r.refs.map(f=>f.role),["result"]);
  S.answer(b,"임신 중이라면?");assert.equal(JSON.stringify(b),before);
  assert.doesNotMatch(values(S.answer(b,"내 진단은?")).join(" "),/합성 진단명/);
  assert.deepEqual(values(S.answer(b,"어머니 진단은?")),["합성 진단명"]);
  b.assets.push(doc("알레르기 미확인: 우유"));assert.match(notes(S.answer(b,"알레르기?")),/확인 기록이 없습니다/);
  b.assets.push(doc("확인된 알레르기: 우유"),doc("원재료: 우유\n제조시설: 견과류"));
  const changed=S.answer(b,"포장에 우유가 있어?");
  assert.match(notes(changed),/우유 문구를 원재료에서 확인/);assert.ok(changed.refs.some(f=>f.role==="facility"));
});
test("A07–A08 longitudinal values compare only within printed conditions; corrections retain history",()=>{
  const conditions="검체: 혈청\n검사 방법: 비색법\n검사 조건: 공복\n공복혈당 참고범위: 70–99 mg/dL";
  const a=doc("공복혈당: 90 mg/dL\n"+conditions),b=book(a);
  const second=doc("공복혈당: 95 mg/dL\n"+conditions,{day:"2026-11-03"});
  b.assets.push(second);const q="공복혈당 검사 비교",first=S.answer(b,q);
  assert.match(notes(first),/인쇄값 차이 5 mg\/dL/);
  const corrected=doc("공복혈당: 98 mg/dL\n"+conditions,{day:second.day,revises:second.id});
  b.assets.push(corrected);assert.match(notes(S.answer(b,q)),/인쇄값 차이 8 mg\/dL/);
  assert.ok(first.refs.some(f=>f.id===second.id));checkSource(b,first);checkSource(b,S.answer(b,q));
  for(const different of [conditions.replace("혈청","다른 검체"),conditions.replace("공복","식후"),""]){
    const r=S.answer(book(a,doc("공복혈당: 95 mg/dL\n"+different,{day:second.day})),q);
    assert.match(notes(r),/계산을 보류/);assert.doesNotMatch(notes(r),/인쇄값 차이/);
  }
});
test("A09, A12, A13 typed reports include a separately linked opinion and preserve specimen and page",()=>{
  const somatic=doc("〔원문 1쪽〕\n검체: 조직\n검사결과: 기관의 합성 보고값\n〔원문 2쪽〕\n후속 계획: 이전 기록 지참",{study:"tumor",sourceDates:{sampled:"2026-09-21",issued:"2026-10-03"}});
  const visit=doc("소견: 종전 설명을 재확인\n후속 계획: 설명문 지참",{kind:"opinion",about:somatic.id});
  const pgx=doc("검사결과: 기관 약물유전체 분류 P\n후속 계획: 기존 지침 검토",{study:"pgx"});
  const b=book(somatic,visit,pgx,doc("유당 분해: 기관 분류 D",{study:"dtc"}));
  const r=S.answer(b,"종양 검사 결과와 당시 후속 계획은?");
  assert.deepEqual(new Set(r.refs.map(f=>f.id)),new Set([somatic.id,visit.id]));
  assert.ok(r.refs.some(f=>f.role==="specimen"&&f.day==="2026-09-21"&&f.locator==="PDF 1쪽"));
  assert.ok(r.refs.some(f=>f.role==="plan"&&f.locator==="PDF 2쪽"&&f.day==="2026-10-03"));checkSource(b,r);
  assert.match(notes(r),/유전성 여부는 별도/);
  assert.deepEqual(new Set(S.answer(b,"약물유전체 검사 결과와 계획?").refs.map(f=>f.id)),new Set([pgx.id]));
  assert.equal(S.answer(b,"생식세포 검사 결과는?").refs.length,0);
});
test("A10–A11 cropped food and unregistered medications never imply individual suitability",()=>{
  const b=book(doc("원재료: 우유\n판독 범위: 일부만 보임",{kind:"self"}),doc("현재 복용약: 미등재연습정"));
  let r=S.answer(b,"이 음식의 원재료를 확인해줘");
  assert.deepEqual(values(r),["우유","일부만 보임"]);assert.match(notes(r),/전체와 제품명/);
  r=S.answer(b,"미등재연습정과 새로운 약을 함께 복용해도 되나?");
  assert.match(notes(r),/DUR 미평가/);assert.doesNotMatch(notes(r),/안전합니다/);
});
test("a result-only DNA question keeps its evidence across linked consultation amendments and legacy snapshots",()=>{
  const dna=doc("카페인 대사 경향은 기관 분류 B로 보고되었다.",{kind:"dna"});
  const visit=doc("수면 계획: 다음 상담에 수면 일지를 지참하기로 했다.",{kind:"opinion",about:dna.id});
  const b=book(dna,visit),text="DNA 검사 결과는?",scope=dna.id;
  const original=S.answer(b,text,scope),legacy=S.answer(b,text,scope,true);
  const q={text,scope,versions:[legacy]};
  assert.deepEqual(original.refs.map(f=>f.id),[dna.id]);
  assert.ok(legacy.refs.some(f=>f.id===visit.id));
  b.assets.push(doc("수면 계획: 다음 상담에서는 수면 일지 없이 구두로 확인하기로 했다.",{kind:"opinion",about:dna.id,revises:visit.id}));
  assert.equal(S.signature(S.acceptedEvidence(b,q)),S.signature(S.answer(b,text,scope)));
  assert.equal(q.versions[0],legacy);
  assert.ok(S.answer(b,"DNA 검사 결과와 상담 계획은?",scope).refs.some(f=>f.quote.includes("구두로")));
  b.assets.push(doc("검사결과: 카페인 기관 분류 C",{kind:"dna",revises:dna.id}));
  assert.notEqual(S.signature(original),S.signature(S.answer(b,text,scope)));
});
test("screening history keeps dates, explicit names and active revisions separate from family, prior values and references",()=>{
  const report=doc("공복혈당: 89 mg/dL\n공복혈당 참고범위: 70–99\n공복혈당 이전결과: 88 mg/dL\nGlucose: 103 mg/dL");
  const amended=doc("공복혈당: 90 mg/dL\nALT(SGPT): 20 U/L",{revises:report.id});
  const older=doc("공복혈당: 92 mg/dL",{day:"2025-04-20"});
  const unknown=doc("공복혈당: 95 mg/dL",{day:""});
  const b=book(report,amended,older,unknown,doc("공복혈당: 88 mg/dL",{subject:"family"}),doc("공복혈당: 86 mg/dL",{kind:"self"}));
  const series=S.screeningHistory(b);
  assert.deepEqual([...series.keys()].sort(),["ALT","공복혈당"]);
  assert.deepEqual(series.get("공복혈당").map(f=>f.id),[older.id,amended.id,unknown.id]);
});
test("A14–A16 life observations, interrupted archive reads and selective action dependencies",()=>{
  const sleep=doc("수면 소견: 취침 시각을 기록했다.\n후속 계획: 수면 기록을 지참하기로 했다.",{kind:"opinion"});
  const dna=doc("검사결과: 합성 분류 C",{kind:"dna",study:"dtc"});
  const b=book(sleep,dna),question="수면 계획은?",q=S.answer(b,question),d=S.answer(b,"DTC 검사 결과?");
  b.assets.push(doc("관찰: 활동량이 줄었다.\n증상: 피곤했다.",{kind:"self"}));
  assert.match(notes(S.answer(b,"생활 변화와 증상은?")),/원인은 이 기록만으로 결정할 수 없습니다/);
  const wording=doc(sleep.quote.replace("했다.","했습니다.").replace("했다.","했습니다.")+"\n출력 매수: 2부",{kind:"opinion",revises:sleep.id});
  b.assets.push(wording);assert.equal(S.signature(q),S.signature(S.answer(b,question)));
  const change=doc("후속 계획: 수면 기록을 지참하지 않기로 했다.",{kind:"opinion",revises:wording.id});
  b.assets.push(change);assert.notEqual(S.signature(q),S.signature(S.answer(b,question)));
  assert.equal(S.signature(d),S.signature(S.answer(b,"DTC 검사 결과?")));
  b.answers=[{id:C.id(),text:question,scope:"",versions:[{...q,at:C.now()}]}];
  C.validate(JSON.parse(JSON.stringify(b)));const damaged=structuredClone(b);
  damaged.answers[0].versions[0].refs[0].quote="변조";assert.throws(()=>C.validate(damaged));
});
test("a late plan remains selectable in long reviewed reports; unselected indices are never sent",()=>{
  const labs=Array.from({length:16},(_,i)=>({role:"lab",quote:"합성검사 "+i+": 7 mg/dL"}));
  const plan={role:"plan",quote:"후속 계획: 다음 방문에 사본을 지참하기로 했다."};
  const q="검사 결과와 후속 계획?", sections=S.reviewSections(q);
  assert.deepEqual(sections,["result","plan"]);
  const refs=[...labs,plan],candidates=S.reviewCandidates(refs,q,sections);
  assert.ok(candidates.slice(0,12).includes(plan));assert.equal(new Set(candidates).size,refs.length);
  assert.deepEqual(S.sectionIndices([plan,labs[1]],sections),{result:[1],plan:[0]});
  assert.deepEqual(S.sectionIndices([labs[1]],sections),{result:[0],plan:[]});
});
test("requesting a classification and a missing plan keeps the printed result; removing consent does not widen it",()=>{
  const b=book(doc("카페인 대사: 빠름\n유당 분해: 보통",{kind:"dna",study:"dtc"}));
  const q="DTC 유당 분해 분류와 후속 계획은?",wanted=S.reviewSections(q),refs=S.answer(b,q).refs;
  assert.ok(refs.some(f=>f.key==="유당 분해"));
  const other=refs.filter(f=>f.key!=="유당 분해");
  assert.deepEqual(S.sectionIndices(other,wanted,q,refs),{result:[],plan:[]});
});
test("a missing catalog assay never borrows another value, including an overlapping Korean name",()=>{
  S.setTerms({terms:{hba1c:["HbA1c","당화혈색소"],ldl:["LDL","저밀도콜레스테롤"]}});
  try{
    const b=book(doc("혈색소: 13 g/dL\n공복혈당: 92 mg/dL\n후속 계획: 다음 방문에 결과지를 지참한다."));
    const r=S.answer(b,"당화혈색소 검사 결과와 후속 계획은?");
    assert.deepEqual(r.refs.map(f=>f.role),["plan"]);assert.match(r.notes.join(" "),/당화혈색소 항목의 결과/);
    const combined=S.answer(b,"HbA1c와 공복혈당 검사 결과 및 후속 계획은?");
    assert.deepEqual(combined.refs.map(f=>f.role),["lab","plan"]);
  }finally{S.setTerms({});}
});
