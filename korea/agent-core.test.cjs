const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const A=require("./agent-core.js");

const nodes=[
  {id:"person:self",type:"person",label:"나",branch:""},
  {id:"source:fhir:DiagnosticReport/path-1@v1",type:"source",label:"합성 병리 결과",branch:"hospital"},
  {id:"fact:fhir:DiagnosticReport/path-1@v1#path.conclusion#0",type:"fact",label:"합성 결론 첫 판",branch:"hospital"},
  {id:"source:fhir:DiagnosticReport/path-1",type:"source",label:"합성 병리 결과 정정본",branch:"hospital"},
  {id:"fact:fhir:DiagnosticReport/path-1#path.conclusion#0",type:"fact",label:"합성 결론 정정",branch:"hospital"},
  {id:"source:fhir:DocumentReference/prep-1",type:"source",label:"합성 장정결 안내문",branch:"hospital"},
  {id:"source:fhir:MedicationRequest/amox-1",type:"source",label:"합성별빛이비인후과 처방",branch:"medication"},
  {id:"fact:fhir:MedicationRequest/amox-1#med.ingredient#0",type:"fact",label:"아목시실린",branch:"medication"},
  {id:"fact:fhir:MedicationRequest/amox-1#med.product#0",type:"fact",label:"합성아목시실린캡슐",branch:"medication"},
  {id:"source:fhir:AllergyIntolerance/pen-1",type:"source",label:"합성 알레르기 기록",branch:"allergy"},
  {id:"fact:fhir:AllergyIntolerance/pen-1#allergy.substance#0",type:"fact",label:"페니실린계",branch:"allergy"},
  {id:"source:file:lab.txt#1",type:"source",label:"합성 실험 기록",branch:"lab"},
  {id:"episode:colorectal-1",type:"episode",label:"colorectal-1",branch:""},
];
const edges=[
  {src:"person:self",rel:"HAS",dst:"source:fhir:DiagnosticReport/path-1@v1"},
  {src:"source:fhir:DiagnosticReport/path-1@v1",rel:"ASSERTS",dst:"fact:fhir:DiagnosticReport/path-1@v1#path.conclusion#0"},
  {src:"person:self",rel:"HAS",dst:"source:fhir:DiagnosticReport/path-1"},
  {src:"source:fhir:DiagnosticReport/path-1",rel:"SUPERSEDES",dst:"source:fhir:DiagnosticReport/path-1@v1"},
  {src:"fact:fhir:MedicationRequest/amox-1#med.ingredient#0",rel:"MATCHES_ALLERGY",dst:"fact:fhir:AllergyIntolerance/pen-1#allergy.substance#0"},
  {src:"fact:fhir:MedicationRequest/amox-1#med.ingredient#0",rel:"MATCHES_ALLERGY",dst:"fact:fhir:AllergyIntolerance/pen-1#allergy.substance#0"},
  {src:"episode:colorectal-1",rel:"PART_OF_CASE",dst:"source:fhir:DiagnosticReport/path-1"},
];
const branches=[
  {branch:"hospital",count:2,latest_title:"합성 병리 결과 정정본",latest_day:"2026-11-27"},
  {branch:"medication",count:1,latest_title:"합성별빛이비인후과 처방",latest_day:"2026-11-12"},
  {branch:"allergy",count:1,latest_title:"합성 알레르기 기록",latest_day:""},
  {branch:"lab",count:1,latest_title:"합성 실험 기록",latest_day:"2026-01-02"},
];
const row=(event_id,at,type,decision)=>({event_id,at,type,decision:{event_id,decision:"silent",reason_code:"",gate:"agent",
  citations:[],card:null,kakao_draft:"",verified:false,approval:"",trace_id:"",...decision}});
const prepQuote="아스피린을 복용 중이면 미리 의료진과 상의하세요.";
const decisions=[
  row("e00","2026-11-01T09:00:00+09:00","import_history",{reason_code:"first_import",gate:"first_import"}),
  row("e04","2026-11-10T09:10:00+09:00","source_arrived",{decision:"act",reason_code:"document_mentions_medication",
    citations:[{source_id:"fhir:DocumentReference/prep-1",quote:prepQuote},{source_id:"fhir:Unknown/x",quote:"  <b>원문 그대로</b>  "}],
    card:{title:"안내문이 복용약을 언급합니다",body:"안내문 원문을 옮깁니다.",next_step:"상담 질문 초안"},
    kakao_draft:"안내문이 아스피린을 언급합니다.",verified:true,approval:"pending"}),
  row("e05","2026-11-10T09:20:00+09:00","approval",{event_id:"e04",decision:"act",reason_code:"document_mentions_medication",
    kakao_draft:"안내문이 아스피린을 언급합니다.",verified:true,approval:"rejected"}),
  row("e11","2026-11-27T22:40:00+09:00","source_arrived",{decision:"hold",reason_code:"quiet_hours",gate:"quiet_hours"}),
  row("e99","2026-12-02T10:00:00Z","mystery",{decision:"maybe",reason_code:"brand_new_code"}),
];
const state={tree:{nodes,edges},decisions,branches};

test("decision, approval, reason, branch and relation labels are exact and unknown codes stay raw",()=>{
  assert.deepEqual(["act","silent","hold","ask"].map(k=>A.decisionKind(k).label),["말함","침묵","보류","확인 요청"]);
  assert.deepEqual(new Set(["act","silent","hold","ask"].map(k=>A.decisionKind(k).tone)).size,4);
  assert.deepEqual(A.decisionKind("maybe"),{label:"maybe",tone:"unknown"});
  assert.deepEqual(["pending","approved","edited","rejected","send_unknown","superseded",""].map(s=>A.approvalLabel(s)),
    ["승인 대기","승인됨","고쳐서 승인됨","보내지 않음","전송 여부 확인 필요","근거가 바뀌어 보내지 않음",""]);
  const reasons={first_import:"처음 가져온 기록",duplicate:"같은 기록 다시 받음",already_notified:"이미 알린 내용",resolved:"끝난 일",
    irrelevant_branch:"목표와 관계없는 기록",quiet_hours:"조용한 시간이라 보류",preference_off:"설정에 따라 알리지 않음",
    on_track:"예정대로 진행 중",allergy_match:"알레르기 기록과 겹침",document_mentions_medication:"문서가 복용약을 언급",
    deadline_near:"기한이 다가옴",new_result:"새 결과",correction:"정정본",unverified_output:"근거 확인 실패로 보류",
    preference_changed:"알림 설정 바뀜",no_decision:"에이전트가 판단을 내지 않아 보류",
    agent_error:"에이전트에 연결하지 못해 답하지 못했습니다",load_error:"원문을 읽지 못해 보류",
    instruction_line_present:"문서에 지시문 같은 줄 있음(인용 불가)"};
  for(const [code,label] of Object.entries(reasons))assert.equal(A.reasonLabel(code),label,code);
  assert.equal(A.reasonLabel("injection_ignored"),"injection_ignored");  // retired flag name: no label
  for(const raw of ["brand_new_code","constructor","__proto__","toString",""])assert.equal(A.reasonLabel(raw),raw);
  assert.equal(A.reasonLabel(undefined),"");
  assert.deepEqual(A.BRANCHES.map(A.branchLabel),["병원 기록","건강검진","약","알레르기","유전자 검사","식품 표시","워치·기기","일정","규칙·메모"]);
  assert.equal(A.branchLabel("lab"),"lab");assert.equal(A.branchLabel("hasOwnProperty"),"hasOwnProperty");
  assert.deepEqual(["SUPERSEDES","PRECEDES","MATCHES_ALLERGY","MENTIONS_MEDICATION","DUPLICATE_OF","PART_OF_CASE"].map(A.relationLabel),
    ["정정함","다음 단계","알레르기와 겹침","복용약 언급","같은 기록","PART_OF_CASE"]);
  assert.equal(A.decisionKind("constructor").label,"constructor");assert.equal(A.approvalLabel("valueOf"),"valueOf");
});

test("event times keep the printed KST clock and show any other offset",()=>{
  assert.deepEqual(A.when("2026-11-12T23:10:00+09:00"),{text:"2026-11-12 23:10",iso:"2026-11-12T23:10:00+09:00"});
  assert.equal(A.when("2026-12-02T10:00:00Z").text,"2026-12-02 10:00 UTC");
  assert.equal(A.when("2026-12-02T10:00:00-05:00").text,"2026-12-02 10:00 -05:00");
  assert.deepEqual(A.when("어제 저녁"),{text:"어제 저녁",iso:""});
  assert.deepEqual(A.when(undefined),{text:"시각 미상",iso:""});
});

test("nodes group by branch with current sources, their items and earlier versions apart",()=>{
  const groups=A.byBranch(nodes);
  assert.deepEqual([...groups.keys()],["hospital","medication","allergy","lab"]);
  const h=groups.get("hospital");
  assert.deepEqual(h.sources.map(n=>n.label),["합성 병리 결과 정정본","합성 장정결 안내문"]);
  assert.deepEqual(h.facts.map(n=>n.label),["합성 결론 정정"]);
  assert.deepEqual(h.previous.map(n=>n.label),["합성 병리 결과","합성 결론 첫 판"]);
  assert.equal(groups.get("medication").facts.length,2);
  assert.equal(A.byBranch(null).size,0);
});

test("the tree card lists every known branch in order, then unknown branches, with counts and the latest record",()=>{
  const {rows,total}=A.treeRows(state);
  assert.deepEqual(rows.map(r=>r.branch),[...A.BRANCHES,"lab"]);
  assert.deepEqual(rows[0],{branch:"hospital",label:"병원 기록",count:2,facts:1,previous:1,latestTitle:"합성 병리 결과 정정본",latestDay:"2026-11-27"});
  assert.deepEqual(rows.find(r=>r.branch==="genetics"),{branch:"genetics",label:"유전자 검사",count:0,facts:0,previous:0,latestTitle:"",latestDay:""});
  assert.equal(rows.at(-1).label,"lab");
  assert.deepEqual(total,{sources:5,facts:4,links:3});
  assert.deepEqual(A.treeRows({}).total,{sources:0,facts:0,links:0});
});

test("links show typed relations other than HAS and ASSERTS once each, in Korean, with earlier versions marked",()=>{
  const links=A.links(state.tree);
  assert.deepEqual(links.map(l=>[l.from.label,l.label,l.to.label]),[
    ["합성 병리 결과 정정본","정정함","합성 병리 결과 (이전 판본)"],
    ["아목시실린","알레르기와 겹침","페니실린계"],
    ["검진 건","PART_OF_CASE","합성 병리 결과 정정본"]]);
  assert.deepEqual([links[1].from.branchLabel,links[1].to.branchLabel],["약","알레르기"]);
  assert.equal(links[0].to.previous,true);
  const orphan=A.links({nodes:[],edges:[{src:"fact:a#k#0",rel:"PRECEDES",dst:"fact:b#k#0"}]});
  assert.deepEqual(orphan.map(l=>[l.from.label,l.label,l.to.label]),[["fact:a#k#0","다음 단계","fact:b#k#0"]]);
});

test("screening episodes read as a case named in Korean, with the FIT day only when the tree records it",()=>{
  assert.equal(A.relationLabel("PART_OF"),"검진 건에 포함");
  const fit="source:fhir:Observation/fit-1006",scope="source:fhir:Procedure/scope-1120";
  const tree={nodes:[{id:fit,type:"source",label:"분변잠혈검사 결과지",branch:"hospital",day:"2026-10-06"},
    {id:scope,type:"source",label:"대장내시경 결과지",branch:"hospital",day:""},
    {id:"episode:colorectal:fhir:Observation/fit-1006",type:"episode",label:"colorectal:fhir:Observation/fit-1006",branch:""}],
  edges:[{src:fit,rel:"PART_OF",dst:"episode:colorectal:fhir:Observation/fit-1006"},
    {src:scope,rel:"PART_OF",dst:"episode:colorectal:fhir:Procedure/scope-1120"},
    {src:scope,rel:"PART_OF",dst:"episode:colorectal:fhir:Observation/not-in-tree"},
    {src:scope,rel:"PART_OF",dst:"episode:gastric:fhir:Observation/fit-1006"},
    {src:scope,rel:"PART_OF",dst:"episode:odd"}]};
  assert.deepEqual(A.links(tree).map(l=>[l.from.label,l.label,l.to.label,l.to.branchLabel]),[
    ["분변잠혈검사 결과지","검진 건에 포함","대장암 검진 건 · 2026-10-06",""],
    ["대장내시경 결과지","검진 건에 포함","대장암 검진 건",""],
    ["대장내시경 결과지","검진 건에 포함","대장암 검진 건",""],
    ["대장내시경 결과지","검진 건에 포함","검진 건 · 2026-10-06",""],
    ["대장내시경 결과지","검진 건에 포함","검진 건",""]]);
});

test("the status line announces what was read without repeating record text",()=>{
  assert.equal(A.statusText(state),"에이전트 기록을 읽었습니다. 원문 5건, 판단 4건.");
  assert.equal(A.statusText({tree:{nodes:[],edges:[]},decisions:[],branches:[]}),"에이전트 기록이 아직 없습니다.");
  assert.equal(A.statusText(null),"에이전트 기록이 아직 없습니다.");
});

test("the evidence path goes event → cited source → exact quote and keeps unknown sources visible",()=>{
  const p=A.evidencePath(decisions[1],state.tree);
  assert.deepEqual(p.event,{id:"e04",at:"2026-11-10 09:10",typeLabel:"새 기록 도착"});
  assert.deepEqual(p.steps[0],{sourceId:"fhir:DocumentReference/prep-1",sourceLabel:"합성 장정결 안내문",branchLabel:"병원 기록",known:true,quote:prepQuote});
  assert.deepEqual(p.steps[1],{sourceId:"fhir:Unknown/x",sourceLabel:"fhir:Unknown/x",branchLabel:"",known:false,quote:"  <b>원문 그대로</b>  "});
  assert.deepEqual(A.evidencePath({event_id:"e1",at:"",type:"clock",decision:{}},state.tree).steps,[]);
});

test("the log is newest first, folds silence into compact lines and marks rows a later record replaced",()=>{
  const log=A.logEntries(state);
  assert.deepEqual(log.map(e=>e.eventId),["e99","e11","e05","e04","e00"]);
  const [unknown,held,rejected,spoke,quiet]=log;
  assert.deepEqual([quiet.compact,quiet.kindLabel,quiet.reasonLabel,quiet.typeLabel,quiet.at.text],
    [true,"침묵","처음 가져온 기록","과거 기록 가져오기","2026-11-01 09:00"]);
  assert.deepEqual([spoke.compact,spoke.tone,spoke.reasonLabel,spoke.draft.approvalLabel,spoke.updatedLater,spoke.target],
    [false,"act","문서가 복용약을 언급","승인 대기",true,""]);
  assert.deepEqual(spoke.card,{title:"안내문이 복용약을 언급합니다",body:"안내문 원문을 옮깁니다.",nextStep:"상담 질문 초안"});
  assert.equal(spoke.path.steps.length,2);assert.equal(spoke.verified,true);
  assert.deepEqual([rejected.target,rejected.draft.approvalLabel,rejected.updatedLater,rejected.typeLabel],["e04","보내지 않음",false,"발송 승인 응답"]);
  assert.deepEqual([held.kindLabel,held.reasonLabel,held.card,held.draft,held.gateLabel],["보류","조용한 시간이라 보류",null,null,"조용한 시간 관문"]);
  assert.equal(spoke.gateLabel,"에이전트");
  assert.deepEqual([unknown.kindLabel,unknown.tone,unknown.reasonLabel,unknown.typeLabel,unknown.compact],["maybe","unknown","brand_new_code","mystery",false]);
  assert.deepEqual(A.logEntries({decisions:"bad"}),[]);
  assert.deepEqual(A.logEntries(null),[]);
});

test("the tally counts each processed decision once, pending drafts and approval outcomes by their latest record",()=>{
  const none={approved:0,edited:0,rejected:0,send_unknown:0};
  assert.deepEqual(A.tally(A.logEntries(state)),{total:4,act:1,silent:1,hold:1,ask:0,other:1,pending:0,...none,rejected:1});
  assert.deepEqual(A.tally(A.logEntries({decisions:decisions.slice(0,2)})),{total:2,act:1,silent:1,hold:0,ask:0,other:0,pending:1,...none});
});

test("the header counts match the replay's run.json: approval answers are not counted as new decisions",()=>{
  // [trigger event, type, subject, decision, reason, approval] shaped like the template replay's 16 recorded rows
  const replay=[["e00","import_history","e00","silent","first_import",""],["e01","device_changes","e01","silent","irrelevant_branch",""],
    ["e02","source_arrived","e02","silent","duplicate",""],["e03","calendar_changed","e03","silent","on_track",""],
    ["e04","source_arrived","e04","act","document_mentions_medication","pending"],["e05","approval","e04","act","document_mentions_medication","rejected"],
    ["e06","source_arrived","e06","act","allergy_match","pending"],["e07","approval","e06","act","allergy_match","approved"],
    ["e08","source_arrived","e08","silent","preference_off",""],["e09","source_arrived","e09","act","allergy_match","pending"],
    ["e10","source_arrived","e10","silent","on_track",""],["e11","source_arrived","e11","hold","quiet_hours",""],
    ["e12","clock","e11","act","new_result","pending"],["e12","clock","e12","silent","on_track",""],
    ["e13","source_arrived","e13","act","correction","pending"],["e14","source_arrived","e14","silent","duplicate",""]]
    .map(([id,type,subject,decision,reason_code,approval],i)=>({...row(id,"2026-11-"+String(10+i).padStart(2,"0")+"T09:00:00+09:00",type,
      {event_id:subject,decision,reason_code,approval,verified:decision==="act"})}));
  assert.deepEqual(A.tally(A.logEntries({decisions:replay})),
    {total:14,act:5,silent:8,hold:1,ask:0,other:0,pending:3,approved:1,edited:0,rejected:1,send_unknown:0});
  assert.equal(A.statusText({tree:{nodes,edges},decisions:replay}),"에이전트 기록을 읽었습니다. 원문 5건, 판단 14건.");
});

test("a row the verifier refused carries no quote text, only how many citations it had",()=>{
  const refused=row("e20","2026-11-20T09:00:00+09:00","source_arrived",{decision:"hold",reason_code:"unverified_output",gate:"verifier",
    citations:[{source_id:"fhir:DocumentReference/prep-1",quote:prepQuote},{source_id:"fhir:Unknown/x",quote:"지어낸 문장"}],
    card:{title:"남은 카드",body:prepQuote,next_step:"질문"},kakao_draft:"메모 "+prepQuote});
  const p=A.evidencePath(refused,state.tree);
  assert.deepEqual([p.steps,p.unverified],[[],2]);
  const [entry]=A.logEntries({tree:state.tree,decisions:[refused]});
  assert.deepEqual([entry.card,entry.draft,entry.path.unverified],[null,null,2]);
  assert.doesNotMatch(JSON.stringify(entry),/아스피린|지어낸/);
  assert.equal(A.evidencePath(decisions[1],state.tree).unverified,0);
});

test("the board is wired after the existing workspace scripts and never parses record text as HTML",()=>{
  const html=fs.readFileSync(path.join(__dirname,"demo.html"),"utf8");
  const scripts=[...html.matchAll(/<script defer src="([\w-]+\.js)"><\/script>/g)].map(m=>m[1]);
  assert.deepEqual(scripts.slice(-3),["history-ui.js","agent-core.js","agent-ui.js"]);
  const desk=html.slice(html.indexOf('<section id="desk"'),html.indexOf("</section>",html.indexOf('id="deskContent"'))+10);
  assert.match(desk,/<div id="deskContent"><\/div><section id="agentBoard"[^>]*hidden[^>]*><\/section>/);
  const ui=fs.readFileSync(path.join(__dirname,"agent-ui.js"),"utf8");
  assert.doesNotMatch(ui,/innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|createContextualFragment/);
  assert.match(ui,/Device\.request\("\/agent\/state"/);
  assert.doesNotMatch(ui,/fetch\("\/agent\/state"/);  // the state needs the workspace token, which only Device.request adds
});

test("every gate the pipeline records has a Korean label; an unknown gate stays visible as a code",()=>{
  const gates={import:"처음 가져오기 관문",load:"원문 읽기 관문",dedupe:"중복 확인 관문",branch:"자료 종류 관문",
    preference:"알림 설정 관문",allergy:"알레르기 관문",episode:"검진 진행 관문",quiet_hours:"조용한 시간 관문",
    clock:"기한 확인 관문",notified:"이미 알림 관문",agent:"에이전트",verifier:"출력 검증",approval:"발송 승인"};
  for(const [gate,label] of Object.entries(gates)){
    assert.equal(A.gateLabel(gate),label,gate);
    assert.doesNotMatch(A.gateLabel(gate),/[a-z_]/,gate);
  }
  assert.equal(A.gateLabel("brand_new"),"규칙 관문 brand_new");
  assert.equal(A.gateLabel("constructor"),"규칙 관문 constructor");
  assert.equal(A.gateLabel(""),"");
});

// ---- approvals on the board, chat bookkeeping, titles ----------------------------------------------------------
test("approval labels say what really happened: a dry run is not a send",()=>{
  assert.equal(A.approvalLabel("approved","dry_run"),"승인됨 · 시험 모드라 보내지 않음");
  assert.equal(A.approvalLabel("approved","kakao"),"보냄");
  assert.equal(A.approvalLabel("approved"),"승인됨");  // an older row that never said how: no claim that it left
  assert.equal(A.approvalLabel("edited","dry_run"),"고쳐서 승인됨 · 시험 모드라 보내지 않음");
  assert.equal(A.approvalLabel("edited","kakao"),"고쳐서 보냄");
  assert.equal(A.approvalLabel("sending"),"보내는 중");
  assert.equal(A.approvalLabel("send_unknown"),"전송 여부 확인 필요");
  assert.equal(A.approvalLabel("superseded"),"근거가 바뀌어 보내지 않음");
  assert.equal(A.approvalLabel("approved","constructor"),"승인됨");
});

test("the draft heading names KakaoTalk 나에게 보내기 and adds the dry-run note only in dry-run mode",()=>{
  const head="카카오톡 나에게 보내기 초안 · 승인하면 이 글이 내 카카오톡으로 전송됩니다";
  assert.equal(A.draftHeading("kakao"),head);
  assert.equal(A.draftHeading(""),head);
  assert.equal(A.draftHeading("dry_run"),head+" (지금은 시험 모드라 실제로 보내지 않습니다)");
  const draftRow=row("e04","2026-11-10T09:10:00+09:00","source_arrived",{decision:"act",verified:true,approval:"approved",kakao_draft:"메모",sent_via:"dry_run"});
  const [entry]=A.logEntries({decisions:[draftRow],send_mode:"dry_run"});
  assert.deepEqual([entry.draft.approvalLabel,entry.draft.sendMode],["승인됨 · 시험 모드라 보내지 않음","dry_run"]);
});

test("a draft or a proposal still waiting can be answered; an answered, replaced or superseded one cannot",()=>{
  const prop=status=>({day:"2026-12-18",time:"10:30",title:"합성 내과 외래",citation:{source_id:"photo:chat-1",quote:"12월 18일 10:30"},status});
  const waiting=(id,extra)=>row(id,"2026-11-10T09:10:00+09:00","source_arrived",{decision:"ask",verified:true,...extra});
  const log=A.logEntries({decisions:[
    waiting("d1",{kakao_draft:"메모",approval:"pending"}),
    waiting("d2",{kakao_draft:"메모",approval:"pending"}),
    row("a2","2026-11-10T09:20:00+09:00","approval",{event_id:"d2",verified:true,kakao_draft:"메모",approval:"approved",sent_via:"dry_run"}),
    waiting("p1",{reason_code:"appointment_found",proposal:prop("pending")}),
    waiting("p2",{reason_code:"appointment_found",proposal:prop("pending")}),
    row("a3","2026-11-10T09:21:00+09:00","approval",{event_id:"p2",verified:true,approval:"superseded",proposal:prop("pending")}),
    waiting("p3",{reason_code:"appointment_found",proposal:prop("approved")}),
    row("c1","2026-11-10T09:30:00+09:00","chat_message",{decision:"act",verified:true,chat:{conversation_id:"c-1",device:"phone",answer:[]}})]});
  const by=id=>log.find(e=>e.eventId===id);
  assert.deepEqual(["d1","d2","a2","p1","p2","a3","p3","c1"].map(id=>by(id).actionable),[true,false,false,true,false,false,false,false]);
  assert.equal(by("d1").ref,"d1");assert.equal(by("p1").ref,"p1");
  // a proposal whose approval row is superseded still says "pending" in storage: the board shows only the superseded label
  assert.equal(by("a3").proposal.statusLabel,"근거가 바뀌어 보내지 않음");
  assert.equal(by("a3").proposal.status,"superseded");
  assert.equal(by("p1").proposal.statusLabel,"승인 대기");
  // every earlier record of that proposal reads as history too: no 승인 대기 and no buttons
  assert.equal(by("p2").proposal.statusLabel,"이후 근거가 바뀌어 대체됨");
  assert.equal(by("p2").proposal.status,"superseded");
  assert.equal(by("p3").proposal.statusLabel,"기록에 들어감");
  assert.doesNotMatch(JSON.stringify([by("a3").proposal,by("a3").draft]),/승인 대기/);
});

test("the tally leaves chat answers out of every count",()=>{
  const chat=row("c1","2026-12-11T09:00:00+09:00","chat_message",{decision:"act",reason_code:"chat_answer",verified:true,
    chat:{conversation_id:"c-1",device:"phone",answer:[]}});
  const held=row("c2","2026-12-11T09:05:00+09:00","chat_message",{decision:"hold",reason_code:"agent_error",chat:{conversation_id:"c-1",device:"phone",answer:[]}});
  const t=A.tally(A.logEntries({decisions:[decisions[1],chat,held]}));
  assert.deepEqual([t.total,t.act,t.hold],[1,1,0]);
  assert.deepEqual(A.tally(A.logEntries({decisions:[chat,held]})),{total:0,act:0,silent:0,hold:0,ask:0,other:0,pending:0,approved:0,edited:0,rejected:0,send_unknown:0});
  assert.equal(A.statusText({tree:{nodes,edges},decisions:[chat]}),"에이전트 기록을 읽었습니다. 원문 5건, 판단 0건.");
});

test("a model connection failure in chat is named plainly",()=>{
  assert.equal(A.reasonLabel("agent_error"),"에이전트에 연결하지 못해 답하지 못했습니다");
});

test("the 에이전트 문장 mark is shown once: the board's tag only where the stored text lacks it",()=>{
  const mark=" (에이전트 문장)";
  const chat=row("c3","2026-12-11T09:00:00+09:00","chat_message",{decision:"act",reason_code:"chat_answer",verified:true,
    card:{title:"기록에서 찾은 내용",body:"모델이 쓴 문장"+mark+"\n코드가 쓴 문장",next_step:""},
    chat:{conversation_id:"c-1",device:"phone",answer:[{text:"모델이 쓴 문장",origin:"model",citations:[]},
      {text:"코드가 쓴 문장",origin:"code",citations:[]},{text:"이미 표시된 문장"+mark,origin:"model",citations:[]}]}});
  const view=A.replyView(chat.decision);
  assert.deepEqual(view.answer.map(a=>a.tag),["에이전트 문장","","" ]);
  const prep=row("e20","2026-12-11T08:00:00+09:00","clock",{decision:"act",reason_code:"visit_prep",verified:true,
    card:{title:"내일 진료 준비",body:"일정 문장"+mark,next_step:""},
    note:[{section:"schedule",citations:[],text:"일정 문장",origin:"model"},{section:"bring",citations:[],text:"코드 문장",origin:"code"}]});
  const [entry]=A.logEntries({decisions:[prep]});
  assert.deepEqual(entry.note.flatMap(s=>s.items.map(i=>i.tag)),["",""]);  // the body already carries the mark
  const [bare]=A.logEntries({decisions:[{...prep,decision:{...prep.decision,card:{title:"t",body:"일정 문장",next_step:""}}}]});
  assert.deepEqual(bare.note.flatMap(s=>s.items.map(i=>i.tag)),["에이전트 문장",""]);
});

test("a conversation is titled from the person's first question kept in this page, else 새 대화 and its time",()=>{
  const turn=(id,at,conv,title)=>({event_id:id,at,type:"chat_message",decision:{event_id:id,decision:"act",reason_code:"chat_answer",
    card:{title,body:"",next_step:""},chat:{conversation_id:conv,device:"phone",answer:[]}}});
  const state={decisions:[turn("chat-1","2026-12-11T09:05:00+09:00","c-1","기록에서 찾은 내용"),turn("chat-2","2026-12-11T09:10:00+09:00","c-1","기록에서 찾은 내용"),
    turn("chat-3","2026-12-11T10:20:00+09:00","c-2","기록에서 찾은 내용")]};
  const sent={"chat-1":{text:"내 알레르기 기록이 뭐였지?",photo:false},"chat-2":{text:"두 번째 질문",photo:false}};
  const [second,first]=A.conversations(state,sent);
  assert.deepEqual([first.id,first.title],["c-1","내 알레르기 기록이 뭐였지?"]);
  assert.deepEqual([second.id,second.title],["c-2","새 대화 10:20"]);  // after a reload the question is gone
  const long=A.conversations({decisions:[state.decisions[0]]},{"chat-1":{text:"가".repeat(60),photo:false}})[0];
  assert.equal(long.title,"가".repeat(24)+"…");
  assert.equal(A.conversations({decisions:[state.decisions[0]]},{"chat-1":{text:"",photo:true}})[0].title,"새 대화 09:05");
  assert.equal(A.conversations({decisions:[{...state.decisions[0],at:"어제"}]},{})[0].title,"새 대화");
});

test("a chat photo's appointment proposal still waiting can be answered on the board",()=>{
  const prop=status=>({day:"2026-12-18",time:"10:30",title:"합성 내과 외래",citation:{source_id:"photo:chat-1",quote:"12월 18일 10:30"},status});
  const chatAsk=(id,status)=>row(id,"2026-12-11T09:00:00+09:00","chat_message",{decision:"ask",reason_code:"appointment_found",verified:true,
    proposal:prop(status),chat:{conversation_id:"c-1",device:"phone",answer:[]}});
  const log=A.logEntries({decisions:[chatAsk("chat-1","pending"),chatAsk("chat-2","approved")]});
  assert.deepEqual(log.map(e=>[e.eventId,e.actionable,e.ref]),[["chat-2",false,"chat-2"],["chat-1",true,"chat-1"]]);
});
