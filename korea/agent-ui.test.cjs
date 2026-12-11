const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const Board=require("./agent-ui.js");

// A small stand-in for the DOM: elements keep text as plain strings and never parse markup.
class FakeElement{
  constructor(doc,tag){Object.assign(this,{ownerDocument:doc,tagName:tag.toUpperCase(),children:[],attrs:{},className:"",hidden:false,dataset:{},own:"",listeners:{}});}
  set textContent(value){this.children=[];this.own=String(value);}
  get textContent(){return this.own+this.children.map(c=>c.textContent).join("");}
  append(...items){for(const item of items)this.children.push(typeof item==="string"?{textContent:item,children:[]}:item);}
  replaceChildren(...items){this.children=[];this.own="";this.append(...items);}
  setAttribute(name,value){this.attrs[name]=String(value);}
  getAttribute(name){return name in this.attrs?this.attrs[name]:null;}
  removeAttribute(name){delete this.attrs[name];}
  addEventListener(type,fn){this.listeners[type]=fn;}
  contains(node){return node===this||this.children.some(c=>c.contains?.(node));}
}
const doc={createElement:tag=>new FakeElement(doc,tag)};
const all=(node,pred,out=[])=>{for(const c of node.children||[]){if(c.tagName&&pred(c))out.push(c);all(c,pred,out);}return out;};
const byClass=(node,name)=>all(node,n=>n.className.split(" ").includes(name));
const flat=node=>node.textContent.replace(/\s+/g," ").trim();

const quote="아스피린을 복용 중이면 미리 의료진과 상의하세요.\n<img src=x onerror=alert(1)>";
const state={
  tree:{nodes:[{id:"person:self",type:"person",label:"나",branch:""},
    {id:"source:fhir:DocumentReference/prep-1",type:"source",label:"합성 장정결 안내문",branch:"hospital"},
    {id:"source:fhir:DocumentReference/prep-1@v1",type:"source",label:"합성 장정결 안내문",branch:"hospital"},
    {id:"fact:fhir:DocumentReference/prep-1#doc.mentions_medication#0",type:"fact",label:"아스피린",branch:"hospital"}],
  edges:[{src:"source:fhir:DocumentReference/prep-1",rel:"SUPERSEDES",dst:"source:fhir:DocumentReference/prep-1@v1"}]},
  branches:[{branch:"hospital",count:1,latest_title:"합성 장정결 안내문",latest_day:"2026-11-10"}],
  decisions:[
    {event_id:"e01",at:"2026-11-02T08:00:00+09:00",type:"device_changes",decision:{event_id:"e01",decision:"silent",reason_code:"irrelevant_branch",
      gate:"irrelevant_branch",citations:[],card:null,kakao_draft:"",verified:false,approval:"",trace_id:""}},
    {event_id:"e04",at:"2026-11-10T09:10:00+09:00",type:"source_arrived",decision:{event_id:"e04",decision:"act",reason_code:"document_mentions_medication",
      gate:"agent",citations:[{source_id:"fhir:DocumentReference/prep-1",quote}],card:{title:"안내문이 복용약을 언급합니다",body:"안내문 원문을 옮깁니다.",next_step:"상담 질문 초안"},
      kakao_draft:"안내문이 아스피린을 언급합니다.",verified:true,approval:"pending",trace_id:"t"}}]};

test("the board renders the tree card, connections and a newest-first log with silence on one line",()=>{
  const board=doc.createElement("section");
  Board.render(board,state);
  const headings=all(board,n=>/^H[23]$/.test(n.tagName)).map(flat);
  assert.ok(headings.includes("건강 트리")&&headings.includes("판단 기록"),headings.join("|"));
  const rows=byClass(board,"agent-branch");
  assert.equal(rows.length,9);
  assert.match(flat(rows[0]),/병원 기록.*1건.*합성 장정결 안내문.*2026-11-10/);
  assert.match(flat(rows[4]),/유전자 검사.*0건.*기록 없음/);
  assert.match(flat(byClass(board,"agent-link")[0]),/합성 장정결 안내문 → 정정함 → 합성 장정결 안내문 \(이전 판본\)/);
  const [list]=byClass(board,"agent-entries");
  assert.equal(list.getAttribute("reversed"),null);
  const entries=all(board,n=>n.tagName==="LI"&&/agent-(entry|quiet)/.test(n.className));
  assert.deepEqual(entries.map(e=>e.className.split(" ")[0]),["agent-entry","agent-quiet"]);
  const quiet=entries[1];
  assert.equal(all(quiet,()=>true).filter(n=>["P","DIV","BLOCKQUOTE","FIGURE"].includes(n.tagName)).length,0);
  assert.match(flat(quiet),/2026-11-02 08:00 · 워치·기기 변경분 · e01 · 침묵 · 목표와 관계없는 기록/);
  const spoke=entries[0];
  assert.equal(spoke.dataset.tone,"act");
  assert.match(flat(spoke),/말함.*문서가 복용약을 언급.*안내문이 복용약을 언급합니다.*상담 질문 초안.*승인 대기.*안내문이 아스피린을 언급합니다/);
  const [block]=all(spoke,n=>n.tagName==="BLOCKQUOTE");
  assert.equal(block.textContent,quote);
  assert.match(flat(byClass(spoke,"agent-path")[0]),/e04.*새 기록 도착.*합성 장정결 안내문.*병원 기록/);
  assert.match(flat(byClass(board,"agent-tally")[0]),/판단 2건.*말함 1.*침묵 1.*보류 0.*확인 요청 0.*승인 대기 1/);
  const times=all(board,n=>n.tagName==="TIME");
  assert.deepEqual(times.map(t=>t.dateTime),["2026-11-10T09:10:00+09:00","2026-11-02T08:00:00+09:00"]);
});

test("one polite status line outlives each redraw and announces loading, the result and a failed read",async()=>{
  const board=doc.createElement("section"),nav=doc.createElement("button");
  nav.setAttribute("aria-current","page");board.hidden=true;
  const page={createElement:doc.createElement,getElementById:id=>({agentBoard:board,healthNav:nav})[id],activeElement:null};
  const replies=[];
  global.MutationObserver=class{observe(){}};
  global.Device={request:(url,options)=>{assert.equal(url,"/agent/state");assert.equal(options.method,"GET");return new Promise(resolve=>replies.push(resolve));}};
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  try{
    Board.start(page);
    assert.equal(board.hidden,false);
    const [status]=all(board,n=>n.getAttribute("role")==="status");
    assert.equal(status.getAttribute("aria-live"),"polite");
    assert.match(status.textContent,/읽는 중/);
    replies.shift()({ok:true,json:async()=>state});await settle();
    assert.equal(status.textContent,"에이전트 기록을 읽었습니다. 원문 1건, 판단 2건.");
    assert.equal(byClass(board,"agent-branch").length,9);
    const [again]=all(byClass(board,"agent-head")[0],n=>n.tagName==="BUTTON");
    again.listeners.click();
    replies.shift()({ok:false,status:503,json:async()=>({error:"agent_state_unavailable"})});await settle();
    assert.equal(all(board,n=>n.getAttribute("role")==="status")[0],status);
    assert.match(status.textContent,/읽지 못했습니다/);
    const [body]=byClass(board,"agent-body");
    assert.equal(body.getAttribute("aria-busy"),null);
    assert.equal(board.children.indexOf(status)>=0&&board.children.indexOf(body)>=0,true);
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("an empty tree and a failed read each say so plainly and offer a reread",()=>{
  let reloads=0;
  const board=doc.createElement("section");
  Board.render(board,{tree:{nodes:[],edges:[]},decisions:[],branches:[]},{reload:()=>reloads++});
  assert.match(flat(board),/아직 에이전트 기록이 없습니다/);
  assert.equal(byClass(board,"agent-branch").length,0);
  Board.message(board,"에이전트 기록을 읽지 못했습니다.",()=>reloads++);
  assert.match(flat(board),/에이전트 기록을 읽지 못했습니다/);
  const [again]=all(board,n=>n.tagName==="BUTTON");
  again.listeners.click();
  assert.equal(reloads,1);
});

test("the evidence path says checked only for a verified act; a refused output and an unspoken row say what they are",()=>{
  const cite=[{source_id:"fhir:DocumentReference/prep-1",quote:"합성 안내문 문장"}];
  const row=(id,decision)=>({event_id:id,at:"2026-11-10T09:10:00+09:00",type:"source_arrived",
    decision:{event_id:id,citations:cite,card:null,kakao_draft:"",approval:"",trace_id:"",...decision}});
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[
    row("a1",{decision:"act",reason_code:"new_result",gate:"agent",verified:true}),
    row("h1",{decision:"hold",reason_code:"unverified_output",gate:"verifier",verified:false}),
    row("s1",{decision:"silent",reason_code:"on_track",gate:"agent",verified:false})]});
  const heads=byClass(board,"agent-path-head").map(flat);
  assert.deepEqual(heads,["근거 경로 · 알리지 않은 판단 · 출력 검증 대상 아님","근거 경로 · 출력 검증 안 됨",
    "근거 경로 · 출력 검증 통과"]);
});

test("a held row the verifier refused renders no quote text, only the count of unchecked citations",()=>{
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[{event_id:"h2",at:"2026-11-10T09:10:00+09:00",type:"source_arrived",
    decision:{event_id:"h2",decision:"hold",reason_code:"unverified_output",gate:"verifier",verified:false,
      citations:[{source_id:"fhir:DocumentReference/prep-1",quote:"지어낸 인용 문장"}],
      card:{title:"카드 제목",body:"지어낸 인용 문장",next_step:"다음"},kakao_draft:"",approval:"",trace_id:""}}]});
  assert.doesNotMatch(flat(board),/지어낸 인용 문장|카드 제목/);
  assert.equal(all(board,n=>n.tagName==="BLOCKQUOTE").length,0);
  const [path]=byClass(board,"agent-path");
  assert.match(flat(path),/출력 검증 안 됨.*검증되지 않은 인용 1건/);
});

test("the header shows decisions as run.json counts them, pending drafts and approval outcomes",()=>{
  const r=(id,type,subject,decision,approval)=>({event_id:id,at:"2026-11-10T09:10:00+09:00",type,decision:{event_id:subject,
    decision,reason_code:"allergy_match",gate:"agent",citations:[],card:null,kakao_draft:"",verified:decision==="act",approval,trace_id:""}});
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[r("e04","source_arrived","e04","act","pending"),r("e05","approval","e04","act","rejected"),
    r("e06","source_arrived","e06","act","pending"),r("e07","approval","e06","act","approved"),r("e09","source_arrived","e09","act","pending"),
    r("e10","source_arrived","e10","silent","")]});
  assert.equal(flat(byClass(board,"agent-tally")[0]),"판단 4건 · 말함 3 · 침묵 1 · 보류 0 · 확인 요청 0 · 승인 대기 1 · 승인 1 · 거절 1");
});

// ---- chat, visit-prep note and appointment asks -----------------------------------------------------------------
const cite=(quote="합성 안내문 문장")=>({source_id:"photo:chat-1",quote});
const chatRow=(id,conv,device,decision)=>({event_id:id,at:"2026-12-11T09:00:00+09:00",type:"chat_message",
  decision:{event_id:id,gate:"query",citations:[],kakao_draft:"",verified:true,approval:"",trace_id:"",tier:"",...decision,
    chat:{conversation_id:conv,device,hud:device==="glasses"?["⏳ 흑미 주먹밥 안내문 기간","? 김밥 추정","휴대폰에 메뉴 2개 정리"]:[],answer:[]}}});
const menu={place:"합성 분식",place_type:"restaurant",hud:["⏳ 흑미 주먹밥 안내문 기간","? 김밥 추정","휴대폰에 메뉴 2개 정리"],
  excluded_instruction_lines:1,unreadable_lines:2,barcode_note:true,items:[
    {name:"흑미 주먹밥",line:2,state:"instruction_window",citations:[cite("흑미 주먹밥 2,500")],basis:"<b>굵게</b> 안내문 기간 안",next_step:"약사에게 물어보기",origin:"code"},
    {name:"김밥",line:1,state:"agent_guess",citations:[],basis:"추정",next_step:"",origin:"model"}]};
const menuCard={title:"사진 속 메뉴: 합성 분식",body:"본문",next_step:"약사에게 물어보기"};

test("a glasses menu answer draws exactly its three lines in .agent-hud and one list item per menu item",()=>{
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[chatRow("chat-aa","c-1","glasses",{decision:"act",reason_code:"query_answer",card:menuCard,query:menu})]});
  const [hud]=byClass(panel.node,"agent-hud");
  assert.deepEqual(hud.children.map(c=>c.textContent),menu.hud);
  const items=all(byClass(panel.node,"agent-phone")[0],n=>n.tagName==="LI");
  assert.equal(items.length,2);
  assert.match(flat(items[0]),/^안내문 기간 흑미 주먹밥 <b>굵게<\/b> 안내문 기간 안 약사에게 물어보기/);
  assert.match(flat(items[1]),/추정 김밥.*에이전트 추정/);
  assert.equal(flat(items[0]).includes("에이전트 추정"),false);
  assert.equal(flat(items[0]).includes("<b>굵게</b> 안내문 기간 안"),true);
  assert.equal(all(panel.node,n=>n.tagName==="B").length,0);
  assert.match(flat(panel.node),/바코드 조회 응답의 원재료 줄에는 알레르기 표시란과 혼입 문구가 없습니다\./);
  assert.match(flat(panel.node),/지시문으로 보이는 줄 1개 제외/);
  assert.match(flat(panel.node),/읽을 수 없는 줄 2개/);
  assert.match(flat(panel.node),/사진 속 메뉴: 합성 분식.*다음 단계.*약사에게 물어보기/);
});

test("a phone reply has no glasses box, even if the row carries lines",()=>{
  const row=chatRow("chat-bb","c-2","phone",{decision:"act",reason_code:"query_answer",card:menuCard,query:menu});
  row.decision.chat.hud=menu.hud;
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[row]});
  assert.equal(byClass(panel.node,"agent-hud").length,0);
  assert.equal(all(byClass(panel.node,"agent-phone")[0],n=>n.tagName==="LI").length,2);
});

test("a text answer shows each cited sentence, tags the agent's own and shows a held reply without its text",()=>{
  const row=chatRow("chat-cc","c-3","phone",{decision:"act",reason_code:"chat_answer",gate:"chat",card:{title:"기록에서 찾은 내용",body:"b",next_step:""}});
  row.decision.chat.answer=[{text:"코드가 쓴 문장",origin:"code",citations:[cite("원문 한 줄")]},{text:"모델이 쓴 문장",origin:"model",citations:[]}];
  const held=chatRow("chat-dd","c-3","glasses",{decision:"hold",reason_code:"unverified_output",gate:"verifier",verified:false,
    card:{title:"지어낸 제목",body:"지어낸 본문",next_step:""}});
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[row,held]});
  const answer=all(byClass(panel.node,"agent-answer")[0],n=>n.tagName==="LI");
  assert.equal(answer.length,2);
  assert.match(flat(answer[1]),/모델이 쓴 문장.*에이전트 문장/);
  assert.equal(flat(answer[0]).includes("에이전트 문장"),false);
  assert.match(flat(byClass(panel.node,"agent-held")[0]),/보류/);
  assert.doesNotMatch(flat(panel.node),/지어낸/);
  assert.equal(byClass(panel.node,"agent-hud").length,0);
});

const noteRow=(extra={})=>({event_id:"e20",at:"2026-12-11T08:00:00+09:00",type:"clock",decision:{event_id:"e20",decision:"act",reason_code:"visit_prep",
  gate:"agent",citations:[],card:{title:"내일 진료 준비",body:"본문",next_step:"챙기기"},kakao_draft:"",verified:true,approval:"",trace_id:"",tier:"interrupt",
  note:[{section:"schedule",citations:[cite("12월 12일 10:00 진료")],text:"12월 12일 10:00 진료",origin:"model"},
    {section:"bring",citations:[],text:"검진 결과지",origin:"code"},
    {section:"ask_doctor",citations:[],text:"이 약을 계속 먹어야 하나요?",origin:"model"},
    {section:"check",citations:[cite("처방 기록")],text:"<i>처방 기록</i>",origin:"code"}],...extra}});

test("a visit-prep entry renders its four sections, tags the agent's sentences and shows the tier",()=>{
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[noteRow()]});
  const [note]=byClass(board,"agent-note");
  assert.deepEqual(all(note,n=>n.tagName==="H4").map(flat),["일정","챙길 것","의사에게 물을 것","확인할 기록"]);
  const tags=byClass(note,"agent-tag").map(flat);
  assert.deepEqual(tags,["에이전트 문장","에이전트 문장"]);
  assert.equal(flat(note).includes("<i>처방 기록</i>"),true);
  assert.equal(flat(byClass(board,"agent-tier")[0]),"바로");
});

test("a note with no item in a section still prints that heading and says there is none",()=>{
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[noteRow({note:[{section:"bring",citations:[],text:"검진 결과지",origin:"code"}]})]});
  const [note]=byClass(board,"agent-note");
  assert.equal(all(note,n=>n.tagName==="H4").length,4);
  assert.equal(byClass(note,"agent-none").length,3);
});

test("an appointment ask shows 확인 요청, its tier and each proposal status",()=>{
  const ask=(status,tier)=>({event_id:"e30-"+status,at:"2026-12-11T09:00:00+09:00",type:"source_arrived",decision:{event_id:"e30-"+status,
    decision:"ask",reason_code:"appointment_found",gate:"agent",citations:[],card:null,kakao_draft:"",verified:true,approval:"",trace_id:"",tier,
    proposal:{day:"2026-12-18",time:"10:30",title:"합성 내과 외래",citation:cite("12월 18일 10:30 내과 외래"),status}}});
  const board=doc.createElement("section");
  Board.render(board,{...state,decisions:[ask("pending","digest"),ask("approved","digest"),ask("rejected","interrupt")]});
  const blocks=byClass(board,"agent-proposal");
  assert.equal(blocks.length,3);
  const text=blocks.map(flat);
  assert.match(text[2],/^확인 요청.*2026-12-18 10:30 · 합성 내과 외래.*저녁 묶음.*승인 대기.*12월 18일 10:30 내과 외래/);
  assert.match(text[1],/기록에 들어감/);
  assert.match(text[0],/바로.*거절됨/);
  assert.match(flat(byClass(board,"agent-verdict")[0]),/확인 요청/);
});

test("sending posts only the conversation, text, device and png, never a time, and shows both bubbles",async()=>{
  const sentBodies=[];
  const panel=Board.chatPanel(doc,{toPng:async file=>{assert.equal(file.name,"menu.jpg");return "UE5H";},send:async body=>{
    sentBodies.push(body);
    return {event_id:"chat-ee",at:"2026-12-11T09:05:00+09:00",decision:"act",reason_code:"query_answer",card:menuCard,query:menu,
      chat:{conversation_id:body.conversation_id,device:body.device,hud:menu.hud,answer:[]}};
  }});
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  const [pick]=all(panel.node,n=>n.tagName==="INPUT"),glasses=all(panel.node,n=>n.tagName==="BUTTON"&&n.dataset.device==="glasses")[0];
  glasses.listeners.click();
  assert.equal(glasses.getAttribute("aria-pressed"),"true");
  text.value="  여기서 뭐가 괜찮아?  ";
  pick.files=[{name:"menu.jpg"}];pick.listeners.change();
  await form.listeners.submit({preventDefault(){}});
  assert.equal(sentBodies.length,1);
  assert.deepEqual(Object.keys(sentBodies[0]).sort(),["conversation_id","device","png","text"]);
  assert.match(sentBodies[0].conversation_id,/^[A-Za-z0-9-]{1,40}$/);
  assert.equal(sentBodies[0].text,"여기서 뭐가 괜찮아?");
  assert.equal(sentBodies[0].device,"glasses");
  const bubbles=byClass(panel.node,"agent-bubble");
  assert.match(flat(bubbles[0]),/여기서 뭐가 괜찮아\?.*사진 1장/);
  assert.equal(byClass(bubbles[1],"agent-hud").length,1);
  assert.equal(text.value,"");
});

test("a failed send says why and keeps the draft",async()=>{
  const panel=Board.chatPanel(doc,{send:async()=>{throw Object.assign(Error("429"),{userMessage:"에이전트가 다른 요청을 처리 중입니다."});}});
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  text.value="질문";
  await form.listeners.submit({preventDefault(){}});
  assert.match(flat(byClass(panel.node,"agent-chat-error")[0]),/다른 요청을 처리 중/);
  assert.equal(text.value,"질문");
});

test("the workspace may send chat messages to the local agent and the chat code builds no markup",()=>{
  const device=fs.readFileSync(path.join(__dirname,"device.js"),"utf8");
  assert.match(device,/report-ocr\|agent\\\/chat\|review-proposal/);
});

// ---- approvals, locked state, chat polish -----------------------------------------------------------------------
const deviceCalls=[];
const withDevice=async(respond,run)=>{
  global.Device={request:async(path,options)=>{deviceCalls.push({path,options});return respond(path,options);}};
  try{return await run();}finally{delete global.Device;deviceCalls.length=0;}
};
const waitingState=(extra={})=>({...state,send_mode:"dry_run",decisions:[state.decisions[1]],...extra});

test("an approved draft in dry-run mode never says it was sent and the draft says where it would go",()=>{
  const answered={...state.decisions[1],decision:{...state.decisions[1].decision,approval:"approved",sent_via:"dry_run"}};
  const board=doc.createElement("section");
  Board.render(board,{...state,send_mode:"dry_run",decisions:[answered]});
  assert.equal(flat(board).includes("보냄"),false);
  assert.match(flat(byClass(board,"agent-approval")[0]),/^승인됨 · 시험 모드라 보내지 않음$/);
  assert.equal(flat(byClass(board,"agent-draft-head")[0]).startsWith("카카오톡 나에게 보내기 초안 · 승인하면 이 글이 내 카카오톡으로 전송됩니다 (지금은 시험 모드라 실제로 보내지 않습니다)"),true);
  assert.equal(byClass(board,"agent-actions").length,0);  // answered: nothing left to approve
  const live=doc.createElement("section");
  Board.render(live,{...state,send_mode:"",decisions:[{...answered,decision:{...answered.decision,sent_via:"kakao"}}]});
  assert.match(flat(byClass(live,"agent-approval")[0]),/^보냄$/);
  assert.equal(flat(byClass(live,"agent-draft-head")[0]).includes("시험 모드"),false);
});

test("a pending draft shows 승인 and 거절, which post the exact body through the workspace request and then reread",async()=>{
  let reloads=0;
  const board=doc.createElement("section");
  await withDevice(async()=>({ok:true,status:200,json:async()=>({approval:"approved",sent_via:"dry_run",card:null})}),async()=>{
    Board.render(board,waitingState(),{reload:()=>reloads++});
    const [box]=byClass(board,"agent-actions");
    const buttons=all(box,n=>n.tagName==="BUTTON");
    assert.deepEqual(buttons.map(flat),["승인","거절"]);
    assert.equal(buttons.every(b=>b.getAttribute("type")==="button"||b.type==="button"),true);
    await buttons[0].listeners.click();
    await buttons[1].listeners.click();
    assert.deepEqual(deviceCalls.map(c=>[c.path,c.options.method,c.options.headers["Content-Type"],JSON.parse(c.options.body)]),
      [["/agent/approve","POST","application/json",{event_ref:"e04",choice:"approve"}],
       ["/agent/approve","POST","application/json",{event_ref:"e04",choice:"reject"}]]);
    assert.deepEqual(Object.keys(JSON.parse(deviceCalls[0].options.body)),["event_ref","choice"]);  // never a time
    assert.equal(reloads,2);
  });
});

test("a refused approval says why on the row and switches its buttons off; a network failure lets the person retry",async()=>{
  let reloads=0;
  const board=doc.createElement("section");
  await withDevice(async()=>({ok:false,status:409}),async()=>{
    Board.render(board,waitingState(),{reload:()=>reloads++});
    const [approve]=all(byClass(board,"agent-actions")[0],n=>n.tagName==="BUTTON");
    await approve.listeners.click();
    assert.match(flat(byClass(board,"agent-action-error")[0]),/이미 답했거나 근거가 바뀐 항목/);
    assert.equal(byClass(board,"agent-action-error")[0].getAttribute("role"),"alert");
    assert.deepEqual(all(byClass(board,"agent-actions")[0],n=>n.tagName==="BUTTON").map(b=>b.disabled),[true,true]);  // no longer waiting
    assert.equal(reloads,0);
  });
  await withDevice(async()=>{throw Error("network");},async()=>{
    const again=doc.createElement("section");
    Board.render(again,waitingState());
    const buttons=all(byClass(again,"agent-actions")[0],n=>n.tagName==="BUTTON");
    await buttons[0].listeners.click();
    assert.match(flat(byClass(again,"agent-action-error")[0]),/보내지 못했습니다/);
    assert.deepEqual(buttons.map(b=>b.disabled),[false,false]);  // nothing was answered: try again
  });
});

test("a proposal still waiting offers the buttons; a superseded one shows only the superseded label and none",()=>{
  const prop={day:"2026-12-18",time:"10:30",title:"합성 내과 외래",citation:cite("12월 18일 10:30 내과 외래"),status:"pending"};
  const ask=(id,at,type,extra)=>({event_id:id,at,type,decision:{event_id:"e30",decision:"ask",reason_code:"appointment_found",gate:"agent",citations:[],
    card:null,kakao_draft:"",verified:true,approval:"",trace_id:"",tier:"digest",proposal:prop,...extra}});
  const waiting=doc.createElement("section");
  Board.render(waiting,{...state,decisions:[ask("e30","2026-12-11T09:00:00+09:00","source_arrived",{})]});
  assert.deepEqual(all(byClass(waiting,"agent-actions")[0],n=>n.tagName==="BUTTON").map(flat),["승인","거절"]);
  const gone=doc.createElement("section");
  Board.render(gone,{...state,decisions:[ask("e30","2026-12-11T09:00:00+09:00","source_arrived",{}),
    ask("a1","2026-12-11T09:10:00+09:00","approval",{approval:"superseded"})]});
  assert.equal(byClass(gone,"agent-actions").length,0);
  const [newest,earlier]=byClass(gone,"agent-proposal");  // the log is newest first
  assert.equal(flat(newest).includes("승인 대기"),false);
  assert.equal(flat(earlier).includes("승인 대기"),false);  // the earlier record reads as history too
  assert.match(flat(byClass(newest,"agent-proposal-status")[0]),/^근거가 바뀌어 보내지 않음$/);
  assert.equal(byClass(newest,"agent-proposal-status")[0].dataset.status,"superseded");
});

test("a chat answer with two items shows each quote once and not the body that repeats them",()=>{
  const row=chatRow("chat-q1","c-9","phone",{decision:"act",reason_code:"chat_answer",gate:"chat",
    card:{title:"기록에서 찾은 내용",body:"첫 줄 인용문\n둘째 줄 인용문",next_step:""}});
  row.decision.chat.answer=[{text:"코드가 쓴 문장",origin:"code",citations:[cite("첫 줄 인용문")]},
    {text:"모델이 쓴 문장 (에이전트 문장)",origin:"model",citations:[cite("둘째 줄 인용문")]}];
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[row]});
  const quotes=all(panel.node,n=>n.tagName==="BLOCKQUOTE").map(n=>n.textContent);
  assert.deepEqual(quotes,["첫 줄 인용문","둘째 줄 인용문"]);
  assert.equal(byClass(panel.node,"agent-reply-body").length,0);
  assert.equal((flat(panel.node).match(/둘째 줄 인용문/g)||[]).length,1);
  assert.equal((flat(panel.node).match(/에이전트 문장/g)||[]).length,1);  // the stored text carries it: no second tag
});

test("the chat answer shows the 에이전트 문장 mark exactly once, beside the model item only",()=>{
  const row=chatRow("chat-q2","c-9","phone",{decision:"act",reason_code:"chat_answer",gate:"chat",
    card:{title:"기록에서 찾은 내용",body:"모델 문장 (에이전트 문장)\n코드 문장",next_step:""}});
  row.decision.chat.answer=[{text:"모델 문장",origin:"model",citations:[cite("모델 줄")]},{text:"코드 문장",origin:"code",citations:[cite("코드 줄")]}];
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[row]});
  assert.equal((flat(panel.node).match(/에이전트 문장/g)||[]).length,1);
  const [model,code]=all(byClass(panel.node,"agent-answer")[0],n=>n.tagName==="LI");
  assert.match(flat(model),/모델 문장.*에이전트 문장/);
  assert.equal(flat(code).includes("에이전트 문장"),false);
});

test("the glasses box is a labelled group",()=>{
  const panel=Board.chatPanel(doc,{send:async()=>{}});
  panel.update({decisions:[chatRow("chat-g1","c-1","glasses",{decision:"act",reason_code:"query_answer",card:menuCard,query:menu})]});
  const [hud]=byClass(panel.node,"agent-hud");
  assert.equal(hud.getAttribute("role"),"group");
  assert.equal(hud.getAttribute("aria-label"),"글래스 화면");
});

test("a redraw does not re-announce the thread: only a new reply is announced, in its own live region",async()=>{
  const panel=Board.chatPanel(doc,{send:async body=>({event_id:"chat-n1",at:"2026-12-11T09:05:00+09:00",decision:"act",reason_code:"chat_answer",
    card:{title:"기록에서 찾은 내용",body:"b",next_step:""},query:null,chat:{conversation_id:body.conversation_id,device:"phone",hud:[],
      answer:[{text:"새 답변 문장",origin:"code",citations:[]}]}})});
  const [thread]=byClass(panel.node,"agent-thread"),[live]=byClass(panel.node,"agent-chat-announce");
  assert.equal(thread.getAttribute("aria-live"),null);
  assert.equal(live.getAttribute("role"),"status");assert.equal(live.getAttribute("aria-live"),"polite");
  panel.update({decisions:[chatRow("chat-old","c-1","phone",{decision:"act",reason_code:"chat_answer",card:{title:"지난 답",body:"",next_step:""}})]});
  panel.update({decisions:[chatRow("chat-old","c-1","phone",{decision:"act",reason_code:"chat_answer",card:{title:"지난 답",body:"",next_step:""}})]});
  assert.equal(live.textContent,"");  // reading the state again announces nothing
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  text.value="질문";
  await form.listeners.submit({preventDefault(){}});
  assert.match(live.textContent,/기록에서 찾은 내용.*새 답변 문장/);
  assert.equal(all(thread,n=>n.getAttribute&&n.getAttribute("aria-live")!==null).length,0);
});

test("conversations are listed by the person's first question while this page remembers it",async()=>{
  const panel=Board.chatPanel(doc,{send:async body=>({event_id:"chat-t1",at:"2026-12-11T09:05:00+09:00",decision:"act",reason_code:"chat_answer",
    card:{title:"기록에서 찾은 내용",body:"",next_step:""},query:null,chat:{conversation_id:body.conversation_id,device:"phone",hud:[],answer:[]}})});
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  text.value="내 알레르기 기록이 뭐였지?";
  await form.listeners.submit({preventDefault(){}});
  const [list]=byClass(panel.node,"agent-conversations");
  assert.match(flat(list),/^내 알레르기 기록이 뭐였지\? · 2026-12-11 09:05/);
  assert.equal(flat(list).includes("기록에서 찾은 내용"),false);
});

test("without a workspace token the board shows its locked state instead of the record",async()=>{
  const board=doc.createElement("section"),nav=doc.createElement("button");
  nav.setAttribute("aria-current","page");board.hidden=true;
  const page={createElement:doc.createElement,getElementById:id=>({agentBoard:board,healthNav:nav})[id],activeElement:null};
  global.MutationObserver=class{observe(){}};
  global.fetch=()=>{throw Error("the state must not be fetched without the token");};
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  try{
    await withDevice(async()=>({ok:false,status:401}),async()=>{
      Board.start(page);await settle();
      assert.deepEqual(deviceCalls.map(c=>c.path),["/agent/state"]);
      assert.equal(deviceCalls[0].options.method,"GET");
      assert.match(flat(board),/내 작업 공간을 먼저 열어 주세요/);
      const [status]=all(board,n=>n.getAttribute("role")==="status");
      assert.match(status.textContent,/작업 공간을 먼저 열어/);
      assert.equal(byClass(board,"agent-branch").length,0);
    });
  }finally{delete global.MutationObserver;delete global.fetch;}
});

test("the workspace may read the agent state and answer approvals through its own request",()=>{
  const device=fs.readFileSync(path.join(__dirname,"device.js"),"utf8");
  assert.match(device,/agent\\\/state/);
  assert.match(device,/agent\\\/approve/);
});

test("a locked read clears the conversation, the page-local questions and the announcement",async()=>{
  const board=doc.createElement("section"),nav=doc.createElement("button");
  nav.setAttribute("aria-current","page");board.hidden=true;
  const page={createElement:doc.createElement,getElementById:id=>({agentBoard:board,healthNav:nav})[id],activeElement:null};
  global.MutationObserver=class{observe(){}};
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  const answers=[{ok:true,status:200,json:async()=>({...state,decisions:[chatRow("chat-k1","c-1","phone",{decision:"act",reason_code:"chat_answer",
    card:{title:"지난 답변 제목",body:"",next_step:""}})]})},{ok:false,status:401}];
  try{
    await withDevice(async()=>answers.shift(),async()=>{
      Board.start(page);await settle();
      assert.equal(all(byClass(board,"agent-conversations")[0],n=>n.tagName==="BUTTON").length,1);
      assert.equal(byClass(board,"agent-bubble").length>0,true);
      const [again]=all(byClass(board,"agent-head")[0],n=>n.tagName==="BUTTON");
      again.listeners.click();await settle();
      assert.match(flat(board),/내 작업 공간을 먼저 열어 주세요/);
      assert.equal(all(byClass(board,"agent-conversations")[0],n=>n.tagName==="BUTTON").length,0);
      assert.equal(byClass(board,"agent-bubble").length,0);
      assert.doesNotMatch(flat(board),/지난 답변 제목/);
    });
  }finally{delete global.MutationObserver;}
});

test("resetting the chat panel forgets what this page remembered",async()=>{
  const panel=Board.chatPanel(doc,{send:async body=>({event_id:"chat-r1",at:"2026-12-11T09:05:00+09:00",decision:"act",reason_code:"chat_answer",
    card:{title:"기록에서 찾은 내용",body:"",next_step:""},query:null,chat:{conversation_id:body.conversation_id,device:"phone",hud:[],answer:[]}})});
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  text.value="비밀 질문";
  await form.listeners.submit({preventDefault(){}});
  assert.match(flat(panel.node),/비밀 질문/);
  panel.reset();
  assert.doesNotMatch(flat(panel.node),/비밀 질문|기록에서 찾은 내용/);
  assert.equal(byClass(panel.node,"agent-bubble").length,0);
  assert.equal(byClass(panel.node,"agent-chat-announce")[0].textContent,"");
});

// ---- page-local chat state belongs to the workspace it was made under (R108) ------------------------------------
function sessionBoard(){
  const board=doc.createElement("section"),nav=doc.createElement("button");
  nav.setAttribute("aria-current","page");board.hidden=true;
  const page={createElement:doc.createElement,getElementById:id=>({agentBoard:board,healthNav:nav})[id],activeElement:null};
  const device={session:1,pending:[],chatPending:[],request:async(path,options)=>{
    if(path==="/agent/chat"){
      const body=JSON.parse(options.body);
      const answer={ok:true,status:200,json:async()=>({event_id:"chat-a1",at:"2026-12-11T09:05:00+09:00",decision:"act",reason_code:"chat_answer",
        card:{title:"A의 답변 제목",body:"",next_step:""},query:null,chat:{conversation_id:body.conversation_id,device:"phone",hud:[],answer:[]}})};
      if(device.holdChat)return new Promise(resolve=>device.chatPending.push(()=>resolve(answer)));  // a reply still in flight
      return answer;
    }
    if(device.locked)return new Promise(resolve=>device.pending.push(resolve));
    return {ok:true,status:200,json:async()=>({...state,decisions:[]})};
  }};
  let observed=()=>{};
  global.MutationObserver=class{constructor(cb){observed=cb;}observe(){}};
  global.Device=device;
  const go=on=>{nav.setAttribute("aria-current",on?"page":"");observed();};
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  return {board,page,device,go,settle};
}
const askAsA=async(board,settle)=>{
  const [form]=all(board,n=>n.tagName==="FORM"),[text]=all(board,n=>n.tagName==="TEXTAREA");
  text.value="A의 비밀 질문";
  await form.listeners.submit({preventDefault(){}});await settle();
  assert.match(flat(board),/A의 비밀 질문/);assert.match(flat(board),/A의 답변 제목/);
};
const noTraceOfA=board=>{
  assert.doesNotMatch(flat(board),/A의 비밀 질문|A의 답변 제목/);
  assert.equal(byClass(board,"agent-bubble").length,0);
  assert.equal(all(byClass(board,"agent-conversations")[0],n=>n.tagName==="BUTTON").length,0);
  assert.equal(byClass(board,"agent-chat-announce")[0].textContent,"");
};

test("another workspace opened after a lock never sees the last workspace's page-local questions, even for one frame",async()=>{
  const {board,page,device,go,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    await askAsA(board,settle);
    device.session=2;go(false);             // A locks
    device.session=3;go(true);              // B unlocks and opens 내 건강: the read is not back yet
    noTraceOfA(board);
    await settle();                         // B's own state arrives (200)
    noTraceOfA(board);
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("reopening while locked draws none of the last workspace's content before the 401 returns",async()=>{
  const {board,page,device,go,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    await askAsA(board,settle);
    device.session=2;device.locked=true;go(false);
    go(true);                               // the 401 has not returned yet
    noTraceOfA(board);
    device.pending.shift()({ok:false,status:401});await settle();
    noTraceOfA(board);
    assert.match(flat(board),/내 작업 공간을 먼저 열어 주세요/);
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("under one workspace, leaving and reopening 내 건강 keeps the page-local turns",async()=>{
  const {board,page,go,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    await askAsA(board,settle);
    go(false);go(true);await settle();
    assert.match(flat(board),/A의 비밀 질문/);assert.match(flat(board),/A의 답변 제목/);
    assert.equal(flat(board).includes("token"),false);
  }finally{delete global.MutationObserver;delete global.Device;}
});

const sendAsA=(board,settle)=>{
  const [form]=all(board,n=>n.tagName==="FORM"),[text]=all(board,n=>n.tagName==="TEXTAREA");
  text.value="A의 비밀 질문";
  return form.listeners.submit({preventDefault(){}});
};

test("a reply in flight across a lock and another workspace's unlock is dropped, not drawn into it",async()=>{
  const {board,page,device,go,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    device.holdChat=true;
    const sending=sendAsA(board,settle);await settle();
    device.session=2;go(false);device.session=3;go(true);await settle();   // A locks, B unlocks and opens 내 건강
    device.chatPending.shift()();await sending;await settle();
    noTraceOfA(board);
    assert.equal(all(board,n=>n.tagName==="TEXTAREA")[0].value,"");        // A's unsent-looking draft is gone too
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("a reply that returns after a lock alone draws nothing and the locked message shows",async()=>{
  const {board,page,device,go,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    device.holdChat=true;
    const sending=sendAsA(board,settle);await settle();
    device.session=2;device.locked=true;go(false);go(true);
    device.pending.shift()({ok:false,status:401});await settle();
    device.chatPending.shift()();await sending;await settle();
    noTraceOfA(board);
    assert.match(flat(board),/내 작업 공간을 먼저 열어 주세요/);
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("in one session a reply that resolves late is still drawn",async()=>{
  const {board,page,device,settle}=sessionBoard();
  try{
    Board.start(page);await settle();
    device.holdChat=true;
    const sending=sendAsA(board,settle);await settle();
    device.chatPending.shift()();await sending;await settle();
    assert.match(flat(board),/A의 비밀 질문/);assert.match(flat(board),/A의 답변 제목/);
    assert.match(byClass(board,"agent-chat-announce")[0].textContent,/A의 답변 제목/);
  }finally{delete global.MutationObserver;delete global.Device;}
});

test("the chat panel never draws page-local state made in another session, whatever calls draw",async()=>{
  let session=1;
  const panel=Board.chatPanel(doc,{session:()=>session,send:async body=>({event_id:"chat-s1",at:"2026-12-11T09:05:00+09:00",decision:"act",
    reason_code:"chat_answer",card:{title:"A의 답변 제목",body:"",next_step:""},query:null,chat:{conversation_id:body.conversation_id,device:"phone",hud:[],answer:[]}})});
  const [form]=all(panel.node,n=>n.tagName==="FORM"),[text]=all(panel.node,n=>n.tagName==="TEXTAREA");
  text.value="A의 비밀 질문";
  await form.listeners.submit({preventDefault(){}});
  assert.match(flat(panel.node),/A의 비밀 질문/);
  session=2;
  panel.update({decisions:[]});
  assert.doesNotMatch(flat(panel.node),/A의 비밀 질문|A의 답변 제목/);
});
