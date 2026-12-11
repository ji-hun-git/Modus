/* Pure helpers for the agent board: Korean labels, branch rows, typed links and evidence paths. No DOM. */
const AgentCore=(()=>{
  const BRANCHES=["hospital","checkup","medication","allergy","genetics","food","device","calendar","note"];
  const branchNames={hospital:"병원 기록",checkup:"건강검진",medication:"약",allergy:"알레르기",genetics:"유전자 검사",
    food:"식품 표시",device:"워치·기기",calendar:"일정",note:"규칙·메모"};
  const kinds={act:{label:"말함",tone:"act"},silent:{label:"침묵",tone:"silent"},hold:{label:"보류",tone:"hold"},ask:{label:"확인 요청",tone:"ask"}};
  // What an approval row says. An approved or edited memo is "sent" only when the outbox really sent it (sent_via).
  const approvals={pending:"승인 대기",sending:"보내는 중",rejected:"보내지 않음",send_unknown:"전송 여부 확인 필요",superseded:"근거가 바뀌어 보내지 않음"};
  const DRY_RUN_STATE="시험 모드라 보내지 않음";
  const answeredLabels={approved:["승인됨","보냄"],edited:["고쳐서 승인됨","고쳐서 보냄"]};
  const DRAFT_HEADING="카카오톡 나에게 보내기 초안 · 승인하면 이 글이 내 카카오톡으로 전송됩니다";
  const DRY_RUN_NOTE=" (지금은 시험 모드라 실제로 보내지 않습니다)";
  const reasons={first_import:"처음 가져온 기록",duplicate:"같은 기록 다시 받음",already_notified:"이미 알린 내용",resolved:"끝난 일",
    irrelevant_branch:"목표와 관계없는 기록",quiet_hours:"조용한 시간이라 보류",preference_off:"설정에 따라 알리지 않음",
    on_track:"예정대로 진행 중",allergy_match:"알레르기 기록과 겹침",document_mentions_medication:"문서가 복용약을 언급",
    deadline_near:"기한이 다가옴",new_result:"새 결과",correction:"정정본",unverified_output:"근거 확인 실패로 보류",
    preference_changed:"알림 설정 바뀜",no_decision:"에이전트가 판단을 내지 않아 보류",
    agent_error:"에이전트에 연결하지 못해 답하지 못했습니다",load_error:"원문을 읽지 못해 보류",
    instruction_line_present:"문서에 지시문 같은 줄 있음(인용 불가)",
    visit_prep:"방문 준비 메모",query_answer:"사진 속 메뉴 답",chat_answer:"대화 답",superseded:"보내지 않은 초안",digest:"저녁 묶음",agent_link:"기록 사이 연결 확인",
    appointment_found:"문서에서 일정을 찾음",split_vote:"판단이 갈려 보류"};
  const relations={SUPERSEDES:"정정함",PRECEDES:"다음 단계",MATCHES_ALLERGY:"알레르기와 겹침",MENTIONS_MEDICATION:"복용약 언급",DUPLICATE_OF:"같은 기록",
    PART_OF:"검진 건에 포함"};
  const episodeKinds={colorectal:"대장암 검진 건"};
  const eventTypes={import_history:"과거 기록 가져오기",source_arrived:"새 기록 도착",device_changes:"워치·기기 변경분",
    calendar_changed:"일정 변경",preference_changed:"설정 변경",approval:"발송 승인 응답",clock:"시각 확인",chat_message:"대화 메시지"};
  const gates={import:"처음 가져오기 관문",load:"원문 읽기 관문",dedupe:"중복 확인 관문",branch:"자료 종류 관문",
    preference:"알림 설정 관문",allergy:"알레르기 관문",episode:"검진 진행 관문",quiet_hours:"조용한 시간 관문",
    clock:"기한 확인 관문",notified:"이미 알림 관문",agent:"에이전트",verifier:"출력 검증",approval:"발송 승인",
    chat:"대화 답 관문",query:"사진 속 메뉴 관문"};
  // The visit-prep note's sections, the notification tier, an appointment proposal's state and the state of a menu or
  // label item. The item labels are the ones the phone text uses (korea/agent/glasses.py STATE_LABEL).
  const SECTIONS=[["schedule","일정"],["bring","챙길 것"],["ask_doctor","의사에게 물을 것"],["check","확인할 기록"]];
  const tiers={interrupt:"바로",digest:"저녁 묶음"};
  const proposalStates={pending:"승인 대기",approved:"기록에 들어감",rejected:"거절됨"};
  const itemStates={record_match:"기록과 겹침",may_contain:"혼입 표시",label_interaction:"약 설명서",instruction_window:"안내문 기간",
    agent_guess:"추정",instruction_suggests:"안내문 문장",unreadable:"읽지 못함",no_overlap_printed:"표시에서 겹침 못 찾음"};
  const MODEL_ITEM="에이전트 추정",MODEL_SENTENCE="에이전트 문장",MODEL_MARK="(에이전트 문장)";
  const REPLACED="이후 근거가 바뀌어 대체됨";
  const BARCODE_NOTE="바코드 조회 응답의 원재료 줄에는 알레르기 표시란과 혼입 문구가 없습니다.";
  const STRUCTURAL=new Set(["HAS","ASSERTS"]);
  // Codes come from stored records: look up own keys only, and show anything unknown as written.
  const text=value=>value===undefined||value===null?"":String(value);
  const named=(table,code)=>Object.hasOwn(table,text(code))?table[text(code)]:text(code);
  const list=value=>Array.isArray(value)?value:[];
  const object=value=>value&&typeof value==="object"&&!Array.isArray(value)?value:{};

  const reasonLabel=code=>named(reasons,code);
  const branchLabel=branch=>named(branchNames,branch);
  const relationLabel=rel=>named(relations,rel);
  const eventTypeLabel=type=>named(eventTypes,type);
  function approvalLabel(state,sentVia) {
    if(Object.hasOwn(answeredLabels,text(state))){
      const [plain,sent]=answeredLabels[text(state)];
      return sentVia==="kakao"?sent:sentVia==="dry_run"?plain+" · "+DRY_RUN_STATE:plain;
    }
    return named(approvals,state);
  }
  const draftHeading=sendMode=>DRAFT_HEADING+(sendMode==="dry_run"?DRY_RUN_NOTE:"");
  const decisionKind=kind=>Object.hasOwn(kinds,text(kind))?{...kinds[text(kind)]}:{label:text(kind),tone:"unknown"};
  const tierLabel=tier=>Object.hasOwn(tiers,text(tier))?tiers[text(tier)]:"";
  const proposalLabel=state=>named(proposalStates,state);
  const itemStateLabel=state=>named(itemStates,state);
  const gateLabel=gate=>!text(gate)?"":Object.hasOwn(gates,text(gate))?gates[text(gate)]:"규칙 관문 "+text(gate);

  // Event times are recorded in KST; the clock is shown as written and any other offset stays visible.
  function when(at) {
    const raw=text(at);
    const m=/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})?$/.exec(raw);
    if(!m)return {text:raw||"시각 미상",iso:""};
    const zone=!m[3]||m[3]==="+09:00"?"":m[3]==="Z"?" UTC":" "+m[3];
    return {text:m[1]+" "+m[2]+zone,iso:raw};
  }

  const previousVersion=id=>/@v\d+(?:#|$)/.test(text(id));
  function byBranch(nodes) {
    const groups=new Map();
    for(const node of list(nodes)){
      if(!node||!text(node.branch)||!["source","fact"].includes(node.type))continue;
      if(!groups.has(node.branch))groups.set(node.branch,{sources:[],facts:[],previous:[]});
      const group=groups.get(node.branch);
      (previousVersion(node.id)?group.previous:node.type==="source"?group.sources:group.facts).push(node);
    }
    return groups;
  }

  function treeRows(state) {
    const tree=state?.tree||{},groups=byBranch(tree.nodes);
    const reported=new Map(list(state?.branches).filter(b=>b&&text(b.branch)).map(b=>[b.branch,b]));
    const order=[...BRANCHES,...[...new Set([...reported.keys(),...groups.keys()])].filter(b=>!BRANCHES.includes(b))];
    const rows=order.map(branch=>{
      const group=groups.get(branch)||{sources:[],facts:[],previous:[]},b=reported.get(branch);
      return {branch,label:branchLabel(branch),count:b?Number(b.count)||0:group.sources.length,facts:group.facts.length,
        previous:group.previous.filter(n=>n.type==="source").length,latestTitle:text(b?.latest_title),latestDay:text(b?.latest_day)};
    });
    const sum=key=>rows.reduce((n,r)=>n+r[key],0);
    return {rows,total:{sources:sum("count"),facts:sum("facts"),links:links(tree).length}};
  }

  function nodeIndex(tree){return new Map(list(tree?.nodes).filter(n=>n&&n.id!==undefined).map(n=>[text(n.id),n]));}
  // Episode ids are "episode:<kind>:<anchor source id>"; the anchor's recorded day is added only when the tree has it.
  function episodeLabel(index,id) {
    const m=/^episode:([^:]*)(?::(.*))?$/.exec(id);
    const name=m&&Object.hasOwn(episodeKinds,m[1])?episodeKinds[m[1]]:"검진 건";
    const day=m&&m[2]?text(index.get("source:"+m[2])?.day):"";
    return day?name+" · "+day:name;
  }
  function describe(index,id) {
    if(text(id).startsWith("episode:"))return {id:text(id),label:episodeLabel(index,text(id)),branchLabel:"",previous:false};
    const node=index.get(text(id)),previous=previousVersion(id);
    const label=node?text(node.label)||text(id):text(id);
    return {id:text(id),label:previous?label+" (이전 판본)":label,branchLabel:node?branchLabel(node.branch):"",previous};
  }

  function links(tree) {
    const index=nodeIndex(tree),seen=new Set(),out=[];
    for(const e of list(tree?.edges)){
      if(!e||STRUCTURAL.has(e.rel))continue;
      const key=JSON.stringify([text(e.src),text(e.rel),text(e.dst)]);
      if(seen.has(key))continue;
      seen.add(key);
      out.push({rel:text(e.rel),label:relationLabel(e.rel),from:describe(index,e.src),to:describe(index,e.dst)});
    }
    return out;
  }

  // A row the output verifier refused: its text was never checked, so no quote, card or draft of it is shown.
  function refused(d) {
    return Boolean(d)&&d.verified!==true&&(text(d.gate)==="verifier"||text(d.reason_code)==="unverified_output");
  }

  // Event → cited source → the quote exactly as recorded. A citation outside the tree stays visible under its raw id.
  // For a refused row only the number of its citations is kept (unverified), never their text.
  function evidencePath(row,tree) {
    const index=nodeIndex(tree);
    const cites=list(row?.decision?.citations).filter(c=>c&&typeof c==="object");
    const event={id:text(row?.event_id),at:when(row?.at).text,typeLabel:eventTypeLabel(row?.type)};
    if(refused(row?.decision))return {event,steps:[],unverified:cites.length};
    const steps=cites.map(c=>{
      const node=index.get("source:"+text(c.source_id));
      return {sourceId:text(c.source_id),sourceLabel:node?text(node.label):text(c.source_id),
        branchLabel:node?branchLabel(node.branch):"",known:Boolean(node),quote:text(c.quote)};
    });
    return {event,steps,unverified:0};
  }

  const quotes=cites=>list(cites).filter(c=>c&&typeof c==="object").map(c=>({sourceId:text(c.source_id),quote:text(c.quote)}));

  // The 에이전트 문장 mark is stored in the text of model sentences; the board adds its tag only where it is not there.
  const modelTag=(origin,...shown)=>origin==="model"&&!shown.some(t=>text(t).includes(MODEL_MARK))?MODEL_SENTENCE:"";

  // A visit-prep note as four sections in the printed order; an item the model wrote carries the 에이전트 문장 tag
  // unless the item or the card body above it already carries the mark.
  function noteSections(note,body) {
    const items=list(note).filter(n=>n&&typeof n==="object");
    return SECTIONS.map(([section,label])=>({section,label,items:items.filter(n=>n.section===section).map(n=>({
      text:text(n.text),tag:modelTag(n.origin,n.text,body),citations:quotes(n.citations)}))}));
  }

  // An appointment the agent found: when and what, who decides it, how it will be told, and where the sentence is.
  // A proposal whose approval row is superseded keeps status "pending" in storage; it is shown as superseded only.
  // Every earlier record of such a proposal (`replaced`) reads as history, never as still waiting.
  function proposalView(proposal,tier,approval,replaced) {
    const p=object(proposal);
    if(!Object.keys(p).length)return null;
    const superseded=text(approval)==="superseded",history=replaced&&!superseded,status=superseded||history?"superseded":text(p.status);
    return {title:text(p.title),when:[text(p.day),text(p.time)].filter(Boolean).join(" "),status,
      statusLabel:superseded?approvalLabel("superseded"):history?REPLACED:proposalLabel(p.status),tier:text(tier),tierLabel:tierLabel(tier),citations:quotes([p.citation])};
  }

  // The items of a photo answer, each with its state label; the model's own estimates carry the 에이전트 추정 tag.
  function queryView(query) {
    const q=object(query);
    if(!Object.keys(q).length)return null;
    return {place:text(q.place),hud:list(q.hud).map(text),barcodeNote:q.barcode_note===true?BARCODE_NOTE:"",
      excluded:Number(q.excluded_instruction_lines)||0,unreadable:Number(q.unreadable_lines)||0,
      items:list(q.items).filter(i=>i&&typeof i==="object").map(i=>({name:text(i.name),state:text(i.state),stateLabel:itemStateLabel(i.state),
        basis:text(i.basis),nextStep:text(i.next_step),tag:i.origin==="model"?MODEL_ITEM:"",citations:quotes(i.citations)}))};
  }

  // What one chat reply shows: the card, the glasses lines (only when the reply went to glasses), the menu items or
  // the cited sentences. A held reply shows only that it was held, never its text.
  function replyView(decision) {
    const d=object(decision),chat=object(d.chat),shown=!refused(d)&&d.decision!=="hold";
    const card=shown&&d.card&&typeof d.card==="object"?{title:text(d.card.title),body:text(d.card.body),nextStep:text(d.card.next_step)}:null;
    const glasses=text(chat.device)==="glasses";
    return {device:glasses?"glasses":"phone",hud:glasses&&shown?list(chat.hud).map(text):[],card,query:shown?queryView(d.query):null,
      held:!shown,reasonLabel:reasonLabel(d.reason_code),
      answer:shown?list(chat.answer).filter(a=>a&&typeof a==="object").map(a=>({text:text(a.text),tag:modelTag(a.origin,a.text),
        citations:quotes(a.citations)})):[]};
  }

  // A conversation is titled from the person's first question, which only this page remembers (`sent`): never stored,
  // never sent. After a reload, or for a photo alone, it is "새 대화" with the time of its first turn.
  const TITLE_CHARS=24;
  function conversationTitle(turns,known) {
    for(const t of turns){
      const q=text(object(known[t.eventId]).text).replace(/\s+/g," ").trim();
      if(q)return q.length>TITLE_CHARS?q.slice(0,TITLE_CHARS)+"…":q;
    }
    const m=/^\d{4}-\d{2}-\d{2} (\d{2}:\d{2})/.exec(turns[0].at.text);
    return m?"새 대화 "+m[1]:"새 대화";
  }

  // Chat turns grouped by conversation, newest conversation first. The decision log keeps no question text (only the
  // reply), so the person's own words come from `sent` (event id -> {text,photo}) kept by this browser tab; after a
  // reload a past turn shows the reply alone.
  function conversations(state,sent) {
    const known=object(sent),byId=new Map();
    for(const r of list(state?.decisions)){
      if(!r||typeof r!=="object"||r.type!=="chat_message"||!r.decision||typeof r.decision!=="object"||!r.decision.chat)continue;
      const id=text(r.decision.chat.conversation_id);
      if(!id)continue;
      if(!byId.has(id))byId.set(id,{id,turns:[]});
      const own=Object.hasOwn(known,text(r.event_id))?object(known[r.event_id]):null;
      byId.get(id).turns.push({eventId:text(r.event_id),at:when(r.at),person:own?{text:text(own.text),photo:own.photo===true}:null,
        reply:replyView(r.decision)});
    }
    return [...byId.values()].map(c=>{
      const last=c.turns[c.turns.length-1];
      return {...c,last:last.at.text,title:conversationTitle(c.turns,known)};
    }).reverse();
  }

  function logEntries(state) {
    const rows=list(state?.decisions).filter(r=>r&&typeof r==="object");
    const subject=r=>text(r.decision?.event_id)||text(r.event_id);
    const lastIndex=new Map(rows.map((r,i)=>[subject(r),i]));
    const supersededSubjects=new Set(rows.filter(r=>text(r.decision?.approval)==="superseded").map(subject));
    return rows.map((r,i)=>{
      const d=r.decision&&typeof r.decision==="object"?r.decision:{},kind=decisionKind(d.decision),shown=!refused(d);
      const later=lastIndex.get(subject(r))>i;
      const card=shown&&d.card&&typeof d.card==="object"?{title:text(d.card.title),body:text(d.card.body),nextStep:text(d.card.next_step)}:null;
      const draft=shown&&(text(d.kakao_draft)||text(d.approval))?{text:text(d.kakao_draft),approval:text(d.approval),
        approvalLabel:approvalLabel(d.approval,d.sent_via),sendMode:text(state?.send_mode)}:null;
      // Only the latest record of a draft or a proposal still waiting can be answered; a superseded one never.
      const waiting=shown&&!supersededSubjects.has(subject(r))&&(text(d.approval)==="pending"||object(d.proposal).status==="pending");
      return {index:i,eventId:text(r.event_id),at:when(r.at),type:text(r.type),typeLabel:eventTypeLabel(r.type),
        kind:text(d.decision),kindLabel:kind.label,tone:kind.tone,reasonCode:text(d.reason_code),reasonLabel:reasonLabel(d.reason_code),
        gate:text(d.gate),gateLabel:gateLabel(d.gate),tier:text(d.tier),tierLabel:tierLabel(d.tier),
        note:shown&&list(d.note).length?noteSections(d.note,d.card?.body):null,proposal:shown?proposalView(d.proposal,d.tier,d.approval,supersededSubjects.has(subject(r))):null,
        target:subject(r)!==text(r.event_id)?subject(r):"",card,draft,ref:subject(r),
        verified:d.verified===true,compact:kind.tone==="silent",updatedLater:later,actionable:waiting&&!later,
        path:evidencePath(r,state?.tree)};
    }).reverse();
  }

  // Decisions as the replay's run.json counts them: one per processed event, an approval answer re-records its draft
  // and is not a new decision. Pending drafts and approval outcomes are read from each subject's latest record.
  // A chat answer is the person's own question answered, not a decision the agent made: it is not counted at all.
  const OUTCOMES=["approved","edited","rejected","send_unknown"];
  function tally(entries) {
    const out={total:0,act:0,silent:0,hold:0,ask:0,other:0,pending:0,approved:0,edited:0,rejected:0,send_unknown:0};
    for(const e of list(entries)){
      if(e.type==="chat_message")continue;
      if(e.type!=="approval"){
        out.total++;
        out[Object.hasOwn(kinds,e.kind)?e.kind:"other"]++;
      }
      const state=e.updatedLater?"":e.draft?.approval;
      if(state==="pending")out.pending++;
      if(OUTCOMES.includes(state))out[state]++;
    }
    return out;
  }

  // What the polite status line announces after a read: counts only, never record text.
  function statusText(state) {
    const sources=treeRows(state||{}).total.sources,decided=tally(logEntries(state)).total;
    if(!sources&&!decided)return "에이전트 기록이 아직 없습니다.";
    return "에이전트 기록을 읽었습니다. 원문 "+sources+"건, 판단 "+decided+"건.";
  }

  return {BRANCHES,SECTIONS,decisionKind,approvalLabel,draftHeading,tierLabel,proposalLabel,itemStateLabel,noteSections,proposalView,queryView,
    replyView,conversations,reasonLabel,branchLabel,relationLabel,eventTypeLabel,gateLabel,when,
    byBranch,treeRows,links,refused,evidencePath,logEntries,tally,statusText};
})();
if(typeof module!=="undefined")module.exports=AgentCore;
