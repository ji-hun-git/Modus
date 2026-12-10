/* Link reviewed documents across institutions using the identifiers printed on each edition. */
const Colorectal=(()=>{
  const E=typeof Endoscopy!=="undefined"?Endoscopy:require("./endoscopy.js");
  const C=typeof HistoryCore!=="undefined"?HistoryCore:require("./history-core.js");
  const question="이 대장검진에서 분변잠혈검사, 대장내시경 소견, 조직검사 결과와 다음 계획은 어떻게 기록됐어?";
  const names={fit:"분변잠혈검사",scope:"대장내시경",path:"조직검사"};
  const preceding={scope:"fit",path:"scope"};
  const issuing=["발행기관","발급기관"], referring=["의뢰기관","의뢰기관명","의뢰병원","원검사기관","검체의뢰기관"];
  const own={fit:["검진번호","분변검사번호","검사번호"],scope:["내시경검사번호","대장내시경번호","검사번호"]};
  const related={scope:["관련검진번호","선행분변검사번호","관련분변검사번호"],path:["관련검사번호","의뢰검사번호","원검사번호","관련내시경번호","내시경검사번호"]};
  const specimen=["검체","검체부위","채취부위"], scopeDay=["내시경검사일","검사일","시행일"];
  const sites=/대장|결장|직장|맹장|\b(?:colonic|colon|rectum|rectal|sigmoid|cecum)\b/i;
  const otherSite=/위장|위체부|위전정부|위각|위저부|십이지장|식도|유방|자궁|폐조직|전립선|갑상선|gastric|stomach/i;
  const blank=/^(?:미상|미기재|미확인|불명|없음|해당없음|미정|미부여|미발급|unknown|pending|none|null|n\/?a|[-—]+)$/i;
  const fitTitle=/^(?:분변잠혈(?:반응)?검사|대변잠혈검사)(?:결과지|결과통보서|결과보고서|결과표)$/;
  const scopeTitle=/^(?:대장내시경|하부위장관내시경)(?:검사)?(?:결과지|결과통보서|결과보고서|결과표|소견서|보고서)$/;
  const pathTitle=/^(?:대장|결장|직장)(?:내시경)?(?:조직(?:병리)?(?:검사)?|병리)(?:결과지|결과보고서|결과표|보고서)$/;
  const upperTitle=/^(?:위(?:장)?(?:내시경|조직검사)|상부위장관내시경).*(?:결과지|결과보고서|보고서|결과표|소견서)$/;
  const titlesOf=text=>text.split(/\r?\n/).map(s=>s.trim().replace(/^(?:보고서명|문서명)\s*[:：]\s*/,"").replace(/\s+/g,""));
  function kind(text){
    const titles=titlesOf(text);
    if(titles.some(s=>upperTitle.test(s)))return "";
    const parts=E.values(text,specimen);
    const fit=titles.some(s=>fitTitle.test(s)) || (titles.some(s=>/^대장암검진결과통보서$/.test(s)) && E.values(text,["분변잠혈검사결과","분변잠혈반응검사결과"]).length>0);
    const scope=titles.some(s=>scopeTitle.test(s));
    const ordered=E.values(text,["의뢰검사명","시술명","관련검사명"]);
    const path=titles.some(s=>pathTitle.test(s)) || (E.kind(text)==="pathology" &&
      (parts.some(s=>sites.test(s)) || ordered.some(s=>/대장\s*내시경/.test(s))));
    return [fit,scope,path].filter(Boolean).length===1?(fit?"fit":scope?"scope":"path"):"";
  }
  function genericPath(text){
    if(E.kind(text)!=="pathology" || titlesOf(text).some(s=>upperTitle.test(s)))return false;
    const unspecified=/^(?:생검(?:조직)?|검체|조직(?:검사|생검)?|조직병리검사|생검검체|조직검체|내시경생검|미상|미기재|미확인|biopsy|tissue|n\/?a|[-—]+)$/i;
    return E.values(text,[...specimen,"의뢰검사명","시술명","관련검사명"]).every(s=>unspecified.test(s.replace(/\s+/g,"")));
  }
  const validId=s=>!blank.test(s.replace(/\s/g,"")) && /^[\p{L}0-9][\p{L}0-9._/-]{0,79}$/u.test(s);
  function field(text,labels,parse){
    const rows=E.values(text,labels);
    if(!rows.length || (rows.length===1 && blank.test(rows[0].replace(/\s/g,""))))return "";
    return rows.length===1?parse(rows[0])||null:null;
  }
  const id=s=>validId(s)?s:"";
  const institution=s=>s.normalize("NFKC").replace(/\s+/g," ").trim();
  // Printed institution names vary only in spacing and character width between documents.
  const org=s=>s.normalize("NFKC").replace(/\s+/g,"").toLowerCase();
  const sameOrg=(x,y)=>org(x)===org(y);
  // A pathology report without its sampling date is only auto-linked when issued soon after the colonoscopy.
  const pathologyIssueWindow=90;
  const daysBetween=(from,to)=>(Date.parse(to)-Date.parse(from))/864e5;
  const date=s=>(typeof Intake!=="undefined"?Intake:require("./intake.js")).parseDay(s);
  function segments(parts){
    const text=parts.join(" ").replace(/\s+/g,"");
    const known=[/맹장|cecum/i,/상행결장|ascendingcolon/i,/횡행결장|transversecolon/i,
      /하행결장|descendingcolon/i,/에스(?:상)?결장|구불결장|S상결장|sigmoid/i,/직장|rectum|rectal/i];
    return known.flatMap((pattern,i)=>pattern.test(text)?[i]:[]);
  }
  function describe(a){
    const known=kind(a.quote);
    const generic=!known && genericPath(a.quote);
    const t=generic?"path":known;
    const get=(labels,convert)=>field(a.quote,labels,convert);
    const dayKeys=t==="fit"?["검사일","검진일","분변검사일"]:t==="scope"?scopeDay:["검체채취일","채취일"];
    return {a,t,generic,own:own[t]?get(own[t],id):"",related:related[t]?get(related[t],id):"",issuer:get(issuing,institution),
      referrer:get(referring,institution),day:get(dayKeys,date),issued:get(["발행일","발급일"],date),
      specimen:E.values(a.quote,specimen),noBiopsy:t==="scope" && E.values(a.quote,["조직검사","조직검사여부","생검","생검여부"])
        .some(s=>/^(?:미시행|미실시|미채취|시행하지\s*않|채취하지\s*않|안\s*함|없음)/.test(s))};
  }
  function evidence(parent,child){
    if(parent.t!==preceding[child.t])return "";
    const p=parent,c=child;
    if([p.issuer,p.own,p.day,c.referrer,c.issuer,c.related,c.day,c.issued].includes(null))return "";
    if(p.own && c.related && p.own!==c.related)return "";
    if(c.referrer && p.issuer && !sameOrg(c.referrer,p.issuer))return "";
    if(c.t==="path"){
      if(p.noBiopsy || c.specimen.some(s=>otherSite.test(s.replace(/\s+/g,""))))return "";
      if(c.day && p.day && c.day!==p.day)return "";
      const left=segments(p.specimen),right=segments(c.specimen);
      if(left.length && right.length && right.some(site=>!left.includes(site)))return "";
    }
    if(p.day && ((c.issued && c.issued<p.day) || (c.day && c.day<p.day)))return "";
    if(c.generic && !(c.related && p.own===c.related || c.day && p.day===c.day || c.referrer && p.issuer && sameOrg(p.issuer,c.referrer)))return "";
    if(c.t==="path" && !c.day && !(c.issued && p.day && daysBetween(p.day,c.issued)<=pathologyIssueWindow))return "review";
    if(!c.generic && p.own && p.own===c.related && p.issuer && sameOrg(c.referrer || c.issuer,p.issuer))return "exact";
    return "review";
  }
  function graph(book,subject="self",until=""){
    const edition=E.issuedBy(book,until);
    const nodes=E.active(edition,subject).map(describe).filter(n=>n.t);
    const edges=new Map();
    for(const child of nodes.filter(n=>preceding[n.t])){
      const candidates=[];
      for(const parent of nodes.filter(n=>n.t===preceding[child.t])){
        const basis=evidence(parent,child);
        if(basis && !C.disputed(edition,child.a) && !C.disputed(edition,parent.a))candidates.push({parent,basis});
      }
      const decision=(book.colonDecisions||[]).find(d=>d.child===child.a.id &&
        (!until || new Date(d.at).toLocaleDateString("sv-SE",{timeZone:"Asia/Seoul"})<=until));
      const exact=candidates.filter(c=>c.basis==="exact");
      const selected=decision?candidates.find(c=>c.parent.a.id===decision.parent):exact.length===1?exact[0]:null;
      edges.set(child.a.id,{candidates,parent:selected?.parent.a.id||"",manual:!!decision,held:!!decision && !selected});
    }
    return {nodes:nodes.filter(n=>!n.generic || edges.get(n.a.id)?.candidates.length),edges};
  }
  function choose(book,child,parent){
    const edge=graph(book).edges.get(child);
    if(!edge || (parent && !edge.candidates.some(c=>c.parent.a.id===parent)))throw Error("원문 또는 판본이 달라졌습니다. 두 자료를 다시 확인하세요.");
    book.colonDecisions=(book.colonDecisions||[]).filter(d=>d.child!==child);
    book.colonDecisions.push({child,parent,at:C.now()});
  }
  function role(t,key,value){
    if(!t)return "";
    const k=key.replace(/\s+/g,"");
    if([...(own[t]||[]),...(related[t]||[]),...issuing,...referring,"병리번호","검체번호","검사일","검진일","시행일","내시경검사일","채취일","검체채취일","발행일","발급일"].includes(k))return "caseNumber";
    if(t==="path" && E.resultKey.test(key))return E.notReported.test(value)?"excerpt":"histology";
    if(t==="fit" && /^(?:분변|대변)잠혈(?:반응)?검사(?:결과|수치)$/.test(k))return "result";
    if(t==="scope" && /^(?:조직검사|생검)(?:시행|여부)?$/.test(k))return "opinion";
    if(specimen.includes(k))return "specimen";
    return "";
  }
  const requested=(text,scoped)=>/대장\s*(?:암\s*)?(?:검진|내시경|조직|검사)|분변\s*잠혈/.test(text) ||
    (!!scoped && !!kind(scoped.quote) && /결과|소견|검사\s*건|계획|확인|조직/.test(text));
  function answer(book,facts,scope,subject,until){
    const {nodes,edges}=graph(book,subject,until);
    function anchor(n){const parent=edges.get(n.a.id)?.parent;return parent?anchor(nodes.find(p=>p.a.id===parent)):n;}
    let selected=nodes.find(n=>n.a.id===scope);
    if(scope && !selected){
      const descendants=nodes.filter(n=>{let a=n.a;while(a?.revises){if(a.revises===scope)return true;a=book.assets.find(p=>p.id===a.revises);}return false;});
      if(descendants.length===1)selected=descendants[0];
    }
    const roots=nodes.filter(n=>!edges.get(n.a.id)?.parent);
    const root=selected?anchor(selected):!scope && roots.length===1?roots[0]:null;
    if(!root)return {refs:[],notes:["대장검진 검사 건 선택",nodes.length?"내 건강에서 확인할 검사 건을 골라 주세요.":"해당 시점에 확인할 대장검진 기록이 없습니다."]};
    const members=nodes.filter(n=>anchor(n)===root && (!selected || selected.t==="fit" || n===root ||
      (selected.t==="scope" ? n===selected || edges.get(n.a.id)?.parent===selected.a.id :
        n===selected || n.a.id===edges.get(selected.a.id)?.parent)))
      .sort((a,b)=>Object.keys(names).indexOf(a.t)-Object.keys(names).indexOf(b.t));
    const refs=members.flatMap(n=>facts.filter(f=>f.id===n.a.id && f.subject===subject && ["caseNumber","result","opinion","histology","plan","specimen"].includes(f.role)));
    const path=members.filter(n=>n.t==="path"),results=refs.filter(f=>path.some(p=>p.a.id===f.id) && ["histology","result"].includes(f.role) && !E.notReported.test(f.value));
    const conflict=members.some(n=>C.disputed(E.issuedBy(book,until),n.a));
    const status=conflict?"정정 원문 대조 필요":!members.some(n=>n.t==="scope") && !path.length?"대장내시경 결과 미확인":results.length?"조직검사 결과 확인":"조직검사 결과 미확인";
    const notes=["대장검진 · "+status];
    if(root.t!=="fit")notes.push("선행 "+(root.t==="scope"?"분변잠혈검사":"대장내시경")+"와의 연결 미확인");
    const linked=members.filter(n=>edges.get(n.a.id)?.parent);
    for(const n of linked.slice(0,35)){
      const edge=edges.get(n.a.id),parent=nodes.find(p=>p.a.id===edge.parent);
      notes.push(parent.a.title+" → "+n.a.title+" · "+(edge.manual?"내가 원문을 확인해 연결":"원문 기관·번호 일치"));
    }
    if(linked.length>35)notes.push("연결 근거 요약은 35건까지 표시합니다. 내 건강에서 각 원문을 대조할 수 있습니다.");
    if(until)notes.push(until+"까지 발행된 원문 기준");
    return {refs,notes};
  }
  function episodes(book){
    const {nodes,edges}=graph(book), byId=new Map(nodes.map(n=>[n.a.id,n]));
    const cases=new Map();
    function rootOf(node){
      const parent=edges.get(node.a.id)?.parent;
      return parent?rootOf(byId.get(parent)):node;
    }
    for(const node of nodes){
      const root=rootOf(node),edge=edges.get(root.a.id);
      // Unassigned pathology is available to compare, outside every confirmed case.
      if(root.t==="path" && edge?.candidates.length)continue;
      if(!cases.has(root.a.id))cases.set(root.a.id,{root,members:[],review:[]});
      cases.get(root.a.id).members.push(node);
    }
    for(const node of nodes){
      const edge=edges.get(node.a.id);
      if(edge?.parent || !edge?.candidates.length)continue;
      const roots=new Set(edge.candidates.map(c=>rootOf(c.parent).a.id));
      for(const id of roots)cases.get(id)?.review.push(node);
    }
    const recent=c=>c.members.reduce((last,n)=>[last,n.issued||"",n.day||""].sort().at(-1),"");
    return {edges,cases:[...cases.values()].sort((a,b)=>recent(b).localeCompare(recent(a)) ||
      Number(b.root.t==="fit")-Number(a.root.t==="fit"))};
  }
  return {kind,genericPath,names,question,graph,episodes,choose,role,requested,answer};
})();
if(typeof module!=="undefined")module.exports=Colorectal;
