/* The agent board on 내 건강: the local agent's health tree and decision log, read-only.
   Record text is untrusted, so it only ever becomes text nodes. */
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
  const INTRO="이 기기의 에이전트가 남긴 기록을 읽기만 합니다. 내 작업 공간과 따로 보관됩니다.";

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

  // Card, message draft and evidence path, each only when the decision recorded one.
  function details(el,entry) {
    const parts=[];
    if(entry.card){
      const card=el("div","","agent-card"),next=el("p","","agent-next");
      next.append(el("strong","다음 단계"),el("span",entry.card.nextStep||"기록 없음"));
      card.append(el("h4",entry.card.title||"제목 없음"),el("p",entry.card.body),next);
      parts.push(card);
    }
    if(entry.draft){
      const draft=el("div","","agent-draft"),line=el("p","","agent-draft-head");
      line.append(el("span","카카오톡 초안"));
      if(entry.draft.approvalLabel){
        const state=el("strong",entry.draft.approvalLabel,"agent-approval");
        state.dataset.approval=entry.draft.approval;
        line.append(state);
      }
      draft.append(line);
      if(entry.draft.text)draft.append(el("p",entry.draft.text,"agent-draft-text"));
      parts.push(draft);
    }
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

  function quietLine(el,entry) {
    const item=el("li","","agent-quiet");
    item.dataset.tone=entry.tone;
    item.append(stamp(el,entry),el("span"," · "+[entry.typeLabel,entry.eventId,entry.target&&"대상 이벤트 "+entry.target].filter(Boolean).join(" · ")+" · "),
      el("strong",entry.kindLabel),el("span"," · "+(entry.reasonLabel||"사유 기록 없음")+(entry.updatedLater?" · 뒤에 다시 기록됨":"")));
    const extra=details(el,entry);
    if(extra.length){
      const more=el("details");
      more.append(el("summary","기록된 근거 보기"),...extra);
      item.append(more);
    }
    return item;
  }

  function fullEntry(el,entry) {
    const item=el("li","","agent-entry");
    item.dataset.tone=entry.tone;
    const meta=el("p","","agent-entry-meta");
    meta.append(stamp(el,entry),el("span"," · "+[entry.typeLabel,entry.eventId,entry.target&&"대상 이벤트 "+entry.target,entry.updatedLater&&"뒤에 다시 기록됨"].filter(Boolean).join(" · ")));
    const verdict=el("p","","agent-verdict");
    verdict.append(el("strong",entry.kindLabel,"agent-kind"),el("span",entry.reasonLabel||"사유 기록 없음","agent-reason"));
    if(entry.gateLabel)verdict.append(el("span","결정 · "+entry.gateLabel,"agent-gate"));
    item.append(meta,verdict,...details(el,entry));
    return item;
  }

  function logCard(el,state) {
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
    for(const entry of entries)list.append(entry.compact?quietLine(el,entry):fullEntry(el,entry));
    card.append(list);
    return card;
  }

  function render(board,state,{reload}={}) {
    const el=maker(board.ownerDocument);
    state=state&&typeof state==="object"?state:{};
    if(!Core.treeRows(state).total.sources&&!Core.logEntries(state).length)
      return board.replaceChildren(head(el,reload),el("p","아직 에이전트 기록이 없습니다. 에이전트가 기록을 가져와 판단하면 여기에 가지별 기록과 판단이 나타납니다.","agent-empty"));
    const panels=el("div","","agent-panels");
    panels.append(treeCard(el,state),logCard(el,state));
    board.replaceChildren(head(el,reload),panels);
  }

  const FAILED="에이전트 기록을 읽지 못했습니다. 로컬 서버가 켜져 있는지 확인한 뒤 다시 읽어 주세요.";

  // Shown with the 내 건강 tab; read again each time the tab opens or on request.
  // The status line is created once and never redrawn, so screen readers announce each change to it.
  function start(doc) {
    const board=doc.getElementById("agentBoard"),nav=doc.getElementById("healthNav");
    if(!board||!nav)return;
    const el=maker(doc),status=el("p","","agent-status"),body=el("div","","agent-body");
    status.setAttribute("role","status");status.setAttribute("aria-live","polite");
    board.replaceChildren(status,body);
    let shown=false,request=0;
    async function load() {
      const seq=++request,refocus=board.contains(doc.activeElement);
      body.setAttribute("aria-busy","true");
      status.textContent="에이전트 기록을 읽는 중입니다.";
      try{
        const response=await fetch("/agent/state",{credentials:"same-origin",cache:"no-store",referrerPolicy:"no-referrer"});
        if(!response.ok)throw Error(String(response.status));
        const state=await response.json();
        if(seq===request){render(body,state,{reload:load});status.textContent=Core.statusText(state);}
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
      board.hidden=!on;
      if(on&&!shown)load();
      shown=on;
    }
    new MutationObserver(sync).observe(nav,{attributes:true,attributeFilter:["aria-current"]});
    sync();
  }
  if(typeof document!=="undefined"&&typeof window!=="undefined")start(document);
  return {render,message,start};
})();
if(typeof module!=="undefined")module.exports=AgentBoard;
