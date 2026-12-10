const test=require("node:test"),assert=require("node:assert/strict");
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
  global.fetch=url=>{assert.equal(url,"/agent/state");return new Promise(resolve=>replies.push(resolve));};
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
    const [again]=all(board,n=>n.tagName==="BUTTON");
    again.listeners.click();
    replies.shift()({ok:false,status:503,json:async()=>({error:"agent_state_unavailable"})});await settle();
    assert.equal(all(board,n=>n.getAttribute("role")==="status")[0],status);
    assert.match(status.textContent,/읽지 못했습니다/);
    const [body]=byClass(board,"agent-body");
    assert.equal(body.getAttribute("aria-busy"),null);
    assert.equal(board.children.indexOf(status)>=0&&board.children.indexOf(body)>=0,true);
  }finally{delete global.MutationObserver;delete global.fetch;}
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
