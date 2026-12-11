/* The agent board on 내 건강: the local agent's health tree and decision log, and a chat with the agent.
   Record text and the agent's replies are untrusted, so they only ever become text nodes. */
const AgentBoard=(()=>{
  "use strict";
  const Core=typeof AgentCore!=="undefined"?AgentCore:require("./agent-core.js");
  const maker=doc=>(tag,text="",cls="")=>{
    const node=doc.createElement(tag);
    if(text)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  };
  const TITLE="개인 건강 에이전트";
  const INTRO="이 기기의 에이전트가 남긴 기록을 보여 줍니다. 승인을 기다리는 항목에는 승인·거절 버튼이 있습니다. 내 작업 공간과 따로 보관됩니다.";
  const LOCKED="내 작업 공간을 먼저 열어 주세요. 열기 전에는 에이전트 기록을 볼 수 없습니다.";
  const NETWORK="보내지 못했습니다. 로컬 서버가 켜져 있는지 확인해 주세요.";
  const APPROVE_FAILED={400:"보낼 수 없는 답입니다.",401:LOCKED,404:"이 항목을 찾지 못했습니다. 다시 읽기로 기록을 확인해 주세요.",
    409:"이미 답했거나 근거가 바뀐 항목입니다. 다시 읽기로 기록을 확인해 주세요.",429:"에이전트가 다른 요청을 처리 중입니다. 잠시 뒤에 다시 눌러 주세요.",
    503:"에이전트를 지금 쓸 수 없습니다."};

  function head(el,reload) {
    const top=el("div","","agent-head"),copy=el("div");
    copy.append(el("h2",TITLE),el("p",INTRO,"agent-intro"));
    top.append(copy);
    if(reload){
      const again=el("button","다시 읽기");again.type="button";
      again.addEventListener("click",()=>reload());
      top.append(again);
    }
    return top;
  }

  function message(board,text,reload) {
    const el=maker(board.ownerDocument);
    board.replaceChildren(head(el,reload),el("p",text,"agent-empty"));
  }

  function treeCard(el,state) {
    const {rows,total}=Core.treeRows(state),links=Core.links(state.tree);
    const card=el("section","","agent-tree");
    card.append(el("h3","건강 트리"),el("p","원문 "+total.sources+"건 · 항목 "+total.facts+"개 · 연결 "+total.links+"개","agent-total"));
    const list=el("ul","","agent-branches");
    for(const r of rows){
      const item=el("li","","agent-branch");
      item.dataset.empty=String(!r.count);
      const latest=!r.count?"기록 없음":[r.latestTitle||"제목 없음",r.latestDay||"날짜 미상",r.previous?"이전 판본 "+r.previous+"건":""].filter(Boolean).join(" · ");
      item.append(el("span",r.label,"agent-branch-name"),el("span",r.count+"건"+(r.facts?" · 항목 "+r.facts+"개":""),"agent-branch-count"),
        el("span",latest,"agent-branch-latest"));
      list.append(item);
    }
    card.append(list);
    if(links.length){
      const linked=el("ul","","agent-links");
      for(const l of links){
        const item=el("li","","agent-link"),arrow=()=>{const a=el("span"," → ","agent-arrow");a.setAttribute("aria-hidden","true");return a;};
        item.append(el("span",l.from.label),arrow(),el("span",l.label,"agent-rel"),arrow(),el("span",l.to.label));
        linked.append(item);
      }
      card.append(el("h4","연결","agent-subhead"),linked);
    }
    return card;
  }

  function stamp(el,entry) {
    const time=el("time",entry.at.text);
    if(entry.at.iso)time.dateTime=entry.at.iso;
    return time;
  }

  const citeBlocks=(el,cites)=>cites.filter(c=>c.quote).map(c=>el("blockquote",c.quote,"agent-cite"));
  const tag=(el,label)=>label?el("span",label,"agent-tag"):null;

  // An appointment the agent found in a document: it enters the record only after the person approves it.
  function proposalBlock(el,p) {
    const box=el("div","","agent-proposal"),line=el("p","","agent-proposal-head");
    line.append(el("strong","확인 요청"),el("span",[p.when,p.title].filter(Boolean).join(" · ")));
    if(p.tierLabel)line.append(el("span",p.tierLabel,"agent-tier"));
    const state=el("strong",p.statusLabel,"agent-proposal-status");
    state.dataset.status=p.status;
    line.append(state);
    box.append(line,...citeBlocks(el,p.citations));
    return box;
  }

  // The visit-prep note: always its four sections; the agent's own sentences are tagged.
  function noteBlock(el,sections) {
    const box=el("div","","agent-note");
    for(const section of sections){
      const part=el("section","","agent-note-section"),list=el("ul");
      part.dataset.section=section.section;
      part.append(el("h4",section.label));
      for(const item of section.items){
        const li=el("li","","agent-note-item");
        li.append(el("span",item.text));
        const t=tag(el,item.tag);
        if(t)li.append(" ",t);
        li.append(...citeBlocks(el,item.citations));
        list.append(li);
      }
      part.append(section.items.length?list:el("p","항목 없음","agent-none"));
      box.append(part);
    }
    return box;
  }

  // The person's answer to a draft or an appointment the agent asked about: posted through the workspace request,
  // which adds the token. The server stamps the time; the body is only the event and the choice.
  async function sendApproval(ref,choice) {
    if(typeof Device==="undefined")throw Object.assign(Error("no device"),{userMessage:LOCKED});
    let response;
    try{
      response=await Device.request("/agent/approve",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({event_ref:ref,choice})});
    }catch{throw Object.assign(Error("network"),{userMessage:NETWORK});}
    if(!response.ok)throw Object.assign(Error(String(response.status)),{status:response.status,userMessage:APPROVE_FAILED[response.status]||"처리하지 못했습니다."});
    return response.json();
  }

  function actionsBlock(el,entry,reload) {
    const box=el("div","","agent-actions"),problem=el("p","","agent-action-error");
    problem.setAttribute("role","alert");
    const buttons=[["approve","승인"],["reject","거절"]].map(([choice,label])=>{
      const b=el("button",label);b.type="button";b.dataset.choice=choice;
      b.addEventListener("click",async()=>{
        for(const x of buttons)x.disabled=true;
        problem.textContent="";
        try{
          await sendApproval(entry.ref,choice);
        }catch(err){
          problem.textContent=err&&err.userMessage||NETWORK;
          // a refusal means the row is no longer waiting: its buttons stay off until the record is read again
          if(!err||(err.status!==404&&err.status!==409))for(const x of buttons)x.disabled=false;
          return;
        }
        if(reload)reload();
      });
      return b;
    });
    box.append(...buttons,problem);
    return box;
  }

  // Card, message draft and evidence path, each only when the decision recorded one.
  function details(el,entry,reload) {
    const parts=[];
    if(entry.card){
      const card=el("div","","agent-card"),next=el("p","","agent-next");
      next.append(el("strong","다음 단계"),el("span",entry.card.nextStep||"기록 없음"));
      card.append(el("h4",entry.card.title||"제목 없음"),el("p",entry.card.body),next);
      parts.push(card);
    }
    if(entry.proposal)parts.push(proposalBlock(el,entry.proposal));
    if(entry.note)parts.push(noteBlock(el,entry.note));
    if(entry.draft){
      const draft=el("div","","agent-draft"),line=el("p","","agent-draft-head");
      line.append(el("span",Core.draftHeading(entry.draft.sendMode)));
      if(entry.draft.approvalLabel){
        const state=el("strong",entry.draft.approvalLabel,"agent-approval");
        state.dataset.approval=entry.draft.approval;
        line.append(state);
      }
      draft.append(line);
      if(entry.draft.text)draft.append(el("p",entry.draft.text,"agent-draft-text"));
      parts.push(draft);
    }
    if(entry.actionable)parts.push(actionsBlock(el,entry,reload));
    if(entry.path.steps.length||entry.path.unverified){
      const path=el("div","","agent-path"),steps=el("ol");
      // Only an act/ask is checked by the output verifier; a silent or held row was never shown, so it is not "failed".
      const checked=entry.verified?"출력 검증 통과":entry.gate==="verifier"||["act","ask"].includes(entry.tone)?"출력 검증 안 됨"
        :"알리지 않은 판단 · 출력 검증 대상 아님";
      path.append(el("p","근거 경로 · "+checked,"agent-path-head"));
      const {event}=entry.path;
      steps.append(el("li","이벤트 "+[event.id,event.typeLabel,event.at].filter(Boolean).join(" · "),"agent-step"));
      for(const step of entry.path.steps){
        const item=el("li","","agent-step"),figure=el("figure");
        figure.append(el("figcaption",[step.sourceLabel,step.branchLabel||(step.known?"":"트리에 없는 원문")].filter(Boolean).join(" · ")),
          el("blockquote",step.quote));
        item.append(figure);steps.append(item);
      }
      if(entry.path.unverified)steps.append(el("li","검증되지 않은 인용 "+entry.path.unverified+"건 · 원문 문장은 표시하지 않습니다","agent-step"));
      path.append(steps);
      parts.push(path);
    }
    return parts;
  }

  function quietLine(el,entry,reload) {
    const item=el("li","","agent-quiet");
    item.dataset.tone=entry.tone;
    item.append(stamp(el,entry),el("span"," · "+[entry.typeLabel,entry.eventId,entry.target&&"대상 이벤트 "+entry.target].filter(Boolean).join(" · ")+" · "),
      el("strong",entry.kindLabel),el("span"," · "+(entry.reasonLabel||"사유 기록 없음")+(entry.updatedLater?" · 뒤에 다시 기록됨":"")));
    const extra=details(el,entry,reload);
    if(extra.length){
      const more=el("details");
      more.append(el("summary","기록된 근거 보기"),...extra);
      item.append(more);
    }
    return item;
  }

  function fullEntry(el,entry,reload) {
    const item=el("li","","agent-entry");
    item.dataset.tone=entry.tone;
    const meta=el("p","","agent-entry-meta");
    meta.append(stamp(el,entry),el("span"," · "+[entry.typeLabel,entry.eventId,entry.target&&"대상 이벤트 "+entry.target,entry.updatedLater&&"뒤에 다시 기록됨"].filter(Boolean).join(" · ")));
    const verdict=el("p","","agent-verdict");
    verdict.append(el("strong",entry.kindLabel,"agent-kind"),el("span",entry.reasonLabel||"사유 기록 없음","agent-reason"));
    if(entry.tierLabel&&!entry.proposal)verdict.append(el("span",entry.tierLabel,"agent-tier"));
    if(entry.gateLabel)verdict.append(el("span","결정 · "+entry.gateLabel,"agent-gate"));
    item.append(meta,verdict,...details(el,entry,reload));
    return item;
  }

  function logCard(el,state,reload) {
    const entries=Core.logEntries(state),t=Core.tally(entries);
    const card=el("section","","agent-log");
    const counts=["판단 "+t.total+"건","말함 "+t.act,"침묵 "+t.silent,"보류 "+t.hold,"확인 요청 "+t.ask];
    if(t.other)counts.push("기타 "+t.other);
    counts.push("승인 대기 "+t.pending,"승인 "+t.approved);
    if(t.edited)counts.push("고쳐서 승인 "+t.edited);
    counts.push("거절 "+t.rejected);
    if(t.send_unknown)counts.push("전송 확인 필요 "+t.send_unknown);
    card.append(el("h3","판단 기록"),el("p",counts.join(" · "),"agent-tally"));
    const list=el("ol","","agent-entries");
    for(const entry of entries)list.append(entry.compact?quietLine(el,entry,reload):fullEntry(el,entry,reload));
    card.append(list);
    return card;
  }

  function render(board,state,{reload}={}) {
    const el=maker(board.ownerDocument);
    state=state&&typeof state==="object"?state:{};
    if(!Core.treeRows(state).total.sources&&!Core.logEntries(state).length)
      return board.replaceChildren(head(el,reload),el("p","아직 에이전트 기록이 없습니다. 에이전트가 기록을 가져와 판단하면 여기에 가지별 기록과 판단이 나타납니다.","agent-empty"));
    const panels=el("div","","agent-panels");
    panels.append(treeCard(el,state),logCard(el,state,reload));
    board.replaceChildren(head(el,reload),panels);
  }


  // ---- chat -----------------------------------------------------------------------------------------------------
  const DEVICES=[["phone","휴대폰"],["glasses","글래스"]];
  const MAX_SIDE=1600;

  function agentBubble(el,view) {
    const bubble=el("div","","agent-bubble agent-bubble-agent");
    if(view.hud.length){  // the glasses view: exactly the lines the pipeline wrote, drawn above the reply
      const hud=el("div","","agent-hud");
      hud.setAttribute("role","group");hud.setAttribute("aria-label","글래스 화면");
      for(const line of view.hud)hud.append(el("p",line,"agent-hud-line"));
      bubble.append(hud);
    }
    if(view.held){
      bubble.append(el("p","답을 보여 주지 않고 보류했습니다 · "+view.reasonLabel,"agent-held"));
      return bubble;
    }
    const {card,query}=view;
    if(card){
      bubble.append(el("h4",card.title,"agent-reply-title"));
      // The body repeats the cited items below it, so a body with items would print every quote twice.
      if(card.body&&card.body!==card.title&&!query&&!view.answer.length)bubble.append(el("p",card.body,"agent-reply-body"));
    }
    if(query){
      const items=el("ul","","agent-phone");
      for(const item of query.items){
        const li=el("li","","agent-menu-item"),state=el("span",item.stateLabel,"agent-state");
        state.dataset.state=item.state;
        li.append(state," ",el("strong",item.name),el("span"," "+item.basis));
        const t=tag(el,item.tag);
        if(t)li.append(" ",t);
        if(item.nextStep)li.append(" ",el("span",item.nextStep,"agent-item-next"));
        li.append(...citeBlocks(el,item.citations));
        items.append(li);
      }
      bubble.append(items);
      for(const note of [query.barcodeNote,query.excluded?"지시문으로 보이는 줄 "+query.excluded+"개 제외":"",
        query.unreadable?"읽을 수 없는 줄 "+query.unreadable+"개":""])
        if(note)bubble.append(el("p",note,"agent-reply-note"));
    }
    if(view.answer.length){
      const answer=el("ul","","agent-answer");
      for(const a of view.answer){
        const li=el("li","","agent-answer-item");
        li.append(el("span",a.text));
        const t=tag(el,a.tag);
        if(t)li.append(" ",t);
        li.append(...citeBlocks(el,a.citations));
        answer.append(li);
      }
      bubble.append(answer);
    }
    if(card?.nextStep){
      const next=el("p","","agent-next");
      next.append(el("strong","다음 단계"),el("span",card.nextStep));
      bubble.append(next);
    }
    return bubble;
  }

  function personBubble(el,person) {
    const bubble=el("div","","agent-bubble agent-bubble-person");
    if(person.text)bubble.append(el("p",person.text));
    if(person.photo)bubble.append(el("p","사진 1장","agent-photo-note"));
    return bubble;
  }

  function newConversationId() {
    const c=globalThis.crypto;
    return "c-"+(c?.randomUUID?c.randomUUID().replaceAll("-","").slice(0,8):Date.now().toString(36));
  }

  // A photo becomes one PNG (longest side at most 1600 px) in the page; nothing else about it leaves the browser.
  async function photoToPng(file) {
    const image=await createImageBitmap(file),scale=Math.min(1,MAX_SIDE/Math.max(image.width,image.height));
    const canvas=document.createElement("canvas");
    canvas.width=Math.max(1,Math.round(image.width*scale));canvas.height=Math.max(1,Math.round(image.height*scale));
    canvas.getContext("2d").drawImage(image,0,0,canvas.width,canvas.height);
    image.close?.();
    return canvas.toDataURL("image/png").split(",")[1];
  }

  const SEND_FAILED={400:"보낼 수 없는 내용입니다. 글자 수와 사진을 확인해 주세요.",401:"내 공간을 먼저 열어 주세요.",
    429:"에이전트가 다른 요청을 처리 중입니다. 잠시 뒤에 다시 보내 주세요.",503:"에이전트를 지금 쓸 수 없습니다."};

  // The chat form is built once, so a draft survives every redraw of the conversation list and thread.
  // The workspace session (Device counts it; the token itself never leaves Device). Page-local chat state is only ever
  // drawn under the session it was made in.
  const deviceSession=()=>typeof Device!=="undefined"&&typeof Device.session==="number"?Device.session:0;

  function chatPanel(doc,{send,toPng=photoToPng,onSent,session=()=>0}={}) {
    const el=maker(doc),root=el("section","","agent-chat");
    let made=session();
    const ui={selected:"",chosen:false,device:"phone",busy:false,file:null},fresh=[],sent={};
    let last={decisions:[]};
    const list=el("ul","","agent-conversations"),thread=el("div","","agent-thread");
    // The thread is redrawn from the record; only a reply that has just arrived is announced, in its own region.
    const announce=el("p","","agent-chat-announce");
    announce.setAttribute("role","status");announce.setAttribute("aria-live","polite");
    const form=el("form","","agent-chat-form"),box=el("textarea","","agent-chat-text");
    box.maxLength=500;box.rows=2;box.value="";box.setAttribute("aria-label","에이전트에게 물어볼 내용");
    box.setAttribute("placeholder","기록에 대해 물어보거나 사진을 보내세요");
    const pick=el("input","","agent-chat-photo");pick.type="file";pick.accept="image/*";pick.setAttribute("aria-label","사진 고르기");
    const picked=el("span","","agent-chat-picked"),toggle=el("div","","agent-device"),submit=el("button","보내기");
    submit.type="submit";
    toggle.setAttribute("role","group");toggle.setAttribute("aria-label","보낸 기기");
    const buttons=DEVICES.map(([id,label])=>{
      const b=el("button",label);b.type="button";b.dataset.device=id;
      b.addEventListener("click",()=>{ui.device=id;sync();});
      return b;
    });
    toggle.append(...buttons);
    const problem=el("p","","agent-chat-error");problem.setAttribute("role","alert");
    form.append(box,el("div","","agent-chat-row"),problem);
    form.children[1].append(pick,picked,toggle,submit);
    const fresher=el("button","새 대화");fresher.type="button";
    fresher.addEventListener("click",()=>{ui.selected=newConversationId();ui.chosen=true;draw();});
    const side=el("div","","agent-chat-side");
    side.append(fresher,list);
    const head=el("div","","agent-chat-head");
    head.append(el("h3","에이전트와 대화"),el("p","물어본 내용은 기록에 있는 문장으로만 답합니다. 진단이나 치료 안내는 하지 않습니다.","agent-intro"));
    const main=el("div","","agent-chat-main");
    main.append(thread,announce,form);
    const body=el("div","","agent-chat-body");
    body.append(side,main);
    root.append(head,body);

    function sync() {
      for(const b of buttons)b.setAttribute("aria-pressed",String(b.dataset.device===ui.device));
      picked.textContent=ui.file?"사진 1장 선택됨":"";
      submit.disabled=ui.busy;
    }
    // Everything this page remembers for the workspace it was made under: replies, questions, selection, announcement, draft.
    function clear() {
      last={decisions:[]};fresh.length=0;
      for(const id of Object.keys(sent))delete sent[id];
      ui.selected="";ui.chosen=false;announce.textContent="";
      box.value="";ui.file=null;pick.value="";
      made=session();
    }
    function draw() {
      if(session()!==made)clear();  // no path can draw state made in another session
      const all=Core.conversations({decisions:[...last.decisions,...fresh.filter(f=>!last.decisions.some(r=>r.event_id===f.event_id))]},sent);
      // Until the person picks one, the newest conversation is open; with none yet, a new one waits for the first message.
      if(!ui.chosen)ui.selected=all[0]?.id||ui.selected||newConversationId();
      list.replaceChildren(...all.map(c=>{
        const li=el("li"),b=el("button",c.title+" · "+c.last);b.type="button";
        b.setAttribute("aria-current",String(c.id===ui.selected));
        b.addEventListener("click",()=>{ui.selected=c.id;ui.chosen=true;draw();});
        li.append(b);return li;
      }));
      const open=all.find(c=>c.id===ui.selected);
      thread.replaceChildren(...(open?open.turns.flatMap(t=>[t.person&&personBubble(el,t.person),agentBubble(el,t.reply)].filter(Boolean))
        :[el("p","아직 이 대화에 메시지가 없습니다.","agent-empty")]));
      sync();
    }
    pick.addEventListener("change",()=>{ui.file=pick.files&&pick.files[0]||null;sync();});
    form.addEventListener("submit",async event=>{
      event.preventDefault?.();
      const text=box.value.trim();
      if(ui.busy||(!text&&!ui.file))return;
      ui.busy=true;ui.chosen=true;problem.textContent="";sync();
      const message={conversation_id:ui.selected,text,device:ui.device},photo=Boolean(ui.file),at=session();
      try{
        if(photo)message.png=await toPng(ui.file);
        const reply=await send(message);
        if(at!==session()||at!==made){draw();return;}  // the workspace changed while it was answering: that reply is not for this one
        const row={event_id:reply.event_id,at:reply.at,type:"chat_message",
          decision:{decision:reply.decision,reason_code:reply.reason_code,card:reply.card,chat:reply.chat,query:reply.query}};
        fresh.push(row);sent[reply.event_id]={text,photo};
        const said=Core.replyView(row.decision);
        announce.textContent="에이전트 답: "+(said.held?"답을 보여 주지 않고 보류했습니다":[said.card?.title,...said.answer.map(a=>a.text)].filter(Boolean).join(" · "));
        box.value="";ui.file=null;pick.value="";
        draw();
        if(onSent)onSent();
      }catch(err){
        problem.textContent=err&&err.userMessage||"보내지 못했습니다. 로컬 서버가 켜져 있는지 확인해 주세요.";
      }finally{ui.busy=false;sync();}
    });
    draw();
    // A locked workspace keeps nothing of the last one: not its rows, nor this page's replies and the questions asked.
    function reset() {
      clear();
      draw();
    }
    return {node:root,update(state){last={decisions:Array.isArray(state?.decisions)?state.decisions:[]};draw();},reset};
  }

  async function sendChat(message) {
    if(typeof Device==="undefined")throw Object.assign(Error("no device"),{userMessage:SEND_FAILED[401]});
    let response;
    try{
      response=await Device.request("/agent/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(message)});
    }catch{throw Object.assign(Error("network"),{userMessage:"보내지 못했습니다. 로컬 서버가 켜져 있는지 확인해 주세요."});}
    if(!response.ok)throw Object.assign(Error(String(response.status)),{userMessage:SEND_FAILED[response.status]||"에이전트가 답하지 못했습니다."});
    return response.json();
  }

  const FAILED="에이전트 기록을 읽지 못했습니다. 로컬 서버가 켜져 있는지 확인한 뒤 다시 읽어 주세요.";

  // Shown with the 내 건강 tab; read again each time the tab opens or on request.
  // The status line is created once and never redrawn, so screen readers announce each change to it.
  function start(doc) {
    const board=doc.getElementById("agentBoard"),nav=doc.getElementById("healthNav");
    if(!board||!nav)return;
    const el=maker(doc),status=el("p","","agent-status"),body=el("div","","agent-body");
    status.setAttribute("role","status");status.setAttribute("aria-live","polite");
    const chat=chatPanel(doc,{send:sendChat,onSent:()=>load(),session:deviceSession});
    board.replaceChildren(status,chat.node,body);
    let shown=false,request=0;
    // Page-local chat state (this page's replies and the questions asked) belongs to the workspace it was made under.
    // Device.session changes with every unlock and lock; the token itself never leaves Device.
    const sessionNow=deviceSession;
    let made=sessionNow();
    function owned() {
      const now=sessionNow();
      if(now===made)return true;
      made=now;chat.reset();
      return false;
    }
    async function load() {
      owned();
      const seq=++request,at=made,refocus=board.contains(doc.activeElement);
      body.setAttribute("aria-busy","true");
      status.textContent="에이전트 기록을 읽는 중입니다.";
      try{
        // The record is as closed as the workspace: the request adds the token, and a locked workspace gets no state.
        const response=typeof Device==="undefined"?{ok:false,status:401}:await Device.request("/agent/state",{method:"GET"});
        if(at!==sessionNow()){owned();return load();}  // the workspace changed while reading: that answer is not for this one
        if(response.status===401){
          if(seq===request){chat.reset();message(body,LOCKED,load);status.textContent=LOCKED;}
          return;
        }
        if(!response.ok)throw Error(String(response.status));
        const state=await response.json();
        if(at!==sessionNow()){owned();return load();}  // and again: the workspace may have changed while the body was read
        if(seq===request){render(body,state,{reload:load});chat.update(state);status.textContent=Core.statusText(state);}
      }catch{
        if(seq===request){message(body,FAILED,load);status.textContent=FAILED;}
      }finally{
        if(seq===request){
          body.removeAttribute("aria-busy");
          if(refocus)body.querySelector(".agent-head button")?.focus();  // the reread button was replaced
        }
      }
    }
    function sync() {
      const on=nav.getAttribute("aria-current")==="page";
      if(on)owned();  // before anything of the last workspace can be drawn
      board.hidden=!on;
      if(on&&!shown)load();
      shown=on;
    }
    new MutationObserver(sync).observe(nav,{attributes:true,attributeFilter:["aria-current"]});
    sync();
  }
  if(typeof document!=="undefined"&&typeof window!=="undefined")start(document);
  return {render,message,start,chatPanel,agentBubble};
})();
if(typeof module!=="undefined")module.exports=AgentBoard;
