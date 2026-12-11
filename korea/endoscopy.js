/* Case membership is derived from the current reviewed originals each time a question is opened. */
const Endoscopy=(()=>{
  const C=typeof HistoryCore!=="undefined"?HistoryCore:require("./history-core.js");
  const question="이 위내시경에서 어떤 소견이 있었고 조직검사 결과와 다음 계획은 뭐였어?";
  const pending="조직검사 결과 미확인",confirmed="조직검사 결과 확인",conflict="조직검사 결과 대조 필요";
  const examTitle=/^(?:위내시경|위장내시경|상부위장관내시경)(?:검사)?(?:결과지|결과보고서|결과표|소견서)$/;
  const pathTitle=/^(?:위(?:장)?(?:내시경)?조직검사|조직검사|조직병리(?:검사)?|병리(?:조직)?검사|병리)(?:결과지|결과보고서|보고서|결과표)$/;
  const resultKey=/^(?:병리\s*(?:결과|진단)|(?:조직|조직병리)\s*검사\s*결과|조직\s*진단|최종\s*진단)$/;
  const notReported=/미\s*(?:확인|보고|도착|수신|수령|발행|기재|정|완료|시행)|대기|보류|(?:판독|검사|분석|작성|진행)\s*중|(?:추후|추가)\s*(?:통보|보고|확인)|(?:결과|판독)(?:가|는|를|이)?\s*(?:아직\s*)?(?:나오지|받지|도착하지|확인되지|보고되지|통보되지)|예정|^의뢰|^(?:결과\s*)?(?:없음|불명|미상|[-–—])$/;
  const lines=text=>text.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  function kind(text){
    const titles=lines(text).map(s=>s.replace(/^(?:보고서명|문서명)\s*[:：]\s*/,"").replace(/\s+/g,""));
    const exam=titles.some(s=>examTitle.test(s)),path=titles.some(s=>pathTitle.test(s));
    return exam===path?"":exam?"exam":"pathology";
  }
  function values(text,labels){
    const found=[];
    for(const line of lines(text)){
      const m=/^([^:：]+)[:：]\s*(.+)$/.exec(line);
      if(m && labels.includes(m[1].replace(/\s+/g,"")))found.push(m[2].trim());
    }
    return [...new Set(found)];
  }
  function number(text,type){
    const keys=idLabels[type];
    const ids=values(text,keys);
    const missing=/^(?:미상|미기재|미확인|미발급|미부여|미입력|미정|해당없음|없음|불명|unknown|pending|none|null|n\/?a)$/i;
    return ids.length===1 && !missing.test(ids[0]) && /^[\p{L}0-9][\p{L}0-9._/-]{0,79}$/u.test(ids[0])?ids[0]:"";
  }
  const idLabels={exam:["검사번호","내시경검사번호"],pathology:["관련검사번호","원검사번호","의뢰검사번호","내시경검사번호"]};
  const idKey=(type,key)=>idLabels[type]?.includes(key.replace(/\s+/g,""));
  const owner=a=>a.subject || (/^(?:대상|대상자)\s*[:：]\s*(?:가족|부모|형제|자녀)/m.test(a.quote)?"family":"self");
  const official=a=>["medical","public","opinion"].includes(a.kind);
  function issuedBy(book,until){
    if(!until)return book;
    return {...book,assets:book.assets.filter(a=>{
      const intake=typeof Intake!=="undefined"?Intake:require("./intake.js");
      const printed=values(a.quote,["발행일","발급일"]);
      const issued=printed.length===1?intake.parseDay(printed[0]):!printed.length?a.sourceDates?.issued:"";
      return issued && issued<=until;
    })};
  }
  function active(book,subject="self"){
    const revised=new Set(book.assets.map(a=>a.revises));
    return book.assets.filter(a=>official(a) && owner(a)===subject && !revised.has(a.id));
  }
  function parentFor(path,exams){
    const id=number(path.quote,"pathology");
    if(!id || !path.issuer.trim() || /^(미상|미확인|불명)$/.test(path.issuer))return null;
    const matches=exams.filter(a=>a.issuer===path.issuer && owner(a)===owner(path) && number(a.quote,"exam")===id);
    if(matches.length!==1)return null;
    const exam=matches[0];
    const days=values(exam.quote,["검사일","시행일","내시경검사일"]);
    const sampled=values(path.quote,["검체채취일","채취일"]);
    const intake=typeof Intake!=="undefined"?Intake:require("./intake.js");
    const issued=values(path.quote,["발행일","발급일"]);
    const issuedDay=intake.parseDay(issued[0]||path.sourceDates?.issued||"");
    const examDay=intake.parseDay(days[0]||exam.sourceDates?.visited||"");
    if(days.length>1 || sampled.length>1 || issued.length>1 || (examDay && issuedDay && issuedDay<examDay))return null;
    if(days.length && sampled.length && (!intake.parseDay(days[0]) || intake.parseDay(days[0])!==intake.parseDay(sampled[0])))return null;
    const sites=values(path.quote,["검체","검체부위","채취부위"]);
    if(sites.some(s=>/대장|결장|직장|자궁|유방|갑상선|전립선|폐조직|\b(?:colon|colonic|rectal|rectum)\b/i.test(s)))return null;
    return exam;
  }
  function root(book,id){
    let a=book.assets.find(a=>a.id===id);
    while(a?.revises)a=book.assets.find(s=>s.id===a.revises);
    return a?.id;
  }
  const isStatus=s=>[pending,confirmed,conflict].includes(s);
  function answer(book,facts,text,scope,subject="self",until=""){
    const editions=issuedBy(book,until);
    const sources=active(editions,subject),scoped=book.assets.find(a=>a.id===scope);
    const explicit=/위\s*(?:장\s*)?내시경|상부\s*위장관\s*내시경/.test(text);
    const contextual=scoped && kind(scoped.quote) && /소견|무엇|결과|계획|확인|하기로|조직검사/.test(text);
    const biopsyOnly=!scope && /^(?:(?:내|그|이번|그때|당시)\s*)?(?:조직\s*검사|생검)\s*(?:의\s*)?결과/.test(text) && sources.some(a=>kind(a.quote)==="exam");
    if(!explicit && !contextual && !biopsyOnly)return null;
    const exams=sources.filter(a=>kind(a.quote)==="exam");
    const rootId=root(book,scope);
    const selected=scoped && kind(scoped.quote)==="pathology"?parentFor(scoped,exams):null;
    const choices=scope?exams.filter(a=>selected?a.id===selected.id:root(book,a.id)===rootId):exams;
    if(choices.length!==1)return {refs:[],notes:[pending,choices.length?"검사가 여러 건입니다. 내 건강에서 확인할 위내시경을 선택하세요.":scoped && kind(scoped.quote)==="pathology"?"이 조직검사와 일치하는 위내시경을 특정할 수 없습니다. 대상·기관·관련 검사번호와 날짜를 확인하세요.":"검사 건을 확인할 위내시경 결과지가 필요합니다."]};
    const exam=choices[0],id=number(exam.quote,"exam");
    const unique=id && exams.filter(a=>a.issuer===exam.issuer && number(a.quote,"exam")===id).length===1 && !C.disputed(editions,exam);
    const reports=unique?sources.filter(a=>kind(a.quote)==="pathology" && parentFor(a,[exam])):[];
    const reportIds=new Set(reports.map(a=>a.id));
    const refs=facts.filter(f=>f.subject===subject &&
      (f.id===exam.id?["caseNumber","opinion","plan","result"].includes(f.role) || /^(?:조직검사|생검)(?:\s*(?:시행|여부))?$/.test(f.key):
       reportIds.has(f.id) && (resultKey.test(f.key) || ["caseNumber","specimen","plan","opinion"].includes(f.role))));
    if(/내시경\s*소견|당시\s*소견/.test(text) && !/조직|병리|생검|계획|결과|하기로|다음/.test(text)){
      const findings=refs.filter(f=>f.id===exam.id && ["opinion","result"].includes(f.role));
      return {refs:findings,notes:findings.length?[]:["이 내시경 원문에서 소견 문구를 확인할 수 없습니다."]};
    }
    const results=refs.filter(f=>reportIds.has(f.id) && resultKey.test(f.key) && !notReported.test(f.value));
    const separate=new Map();
    for(const f of results){if(!separate.has(f.id))separate.set(f.id,[]);separate.get(f.id).push(f.value);}
    const differs=new Set([...separate.values()].map(v=>JSON.stringify(v.sort()))).size>1;
    const noBiopsy=reports.length && values(exam.quote,["조직검사","조직검사시행","조직검사여부","생검","생검여부"])
      .some(s=>/^(?:미시행|미실시|미채취|시행하지\s*않|실시하지\s*않|채취하지\s*않|안\s*함|없음)/.test(s));
    const status=noBiopsy || differs || reports.some(a=>C.disputed(editions,a))?conflict:results.length?confirmed:pending;
    const notes=[status];
    if(!id)notes.push("내시경 원문에서 검사번호를 확인할 수 없어 병리 결과 연결을 보류했습니다.");
    else if(!unique)notes.push("같은 검사번호의 자료가 겹치거나 정정본이 상충합니다. 원문을 확인하세요.");
    else if(noBiopsy)notes.push("내시경에는 조직검사를 하지 않았다고 적혀 있지만 같은 검사번호의 병리 보고서가 있습니다. 두 원문을 대조하세요.");
    else if(status===conflict)notes.push("연결된 병리 보고서의 결과를 함께 표시합니다. 적용할 판본을 확인하세요.");
    else if(status===pending)notes.push(reports.length?"연결한 병리 보고서에서 발행된 결과 문구를 확인할 수 없습니다.":"같은 기관과 검사번호가 적힌 조직검사 결과지를 보관하면 여기에 연결됩니다.");
    if(until)notes.push(until+"까지 발행된 것으로 기록된 원문을 조회했습니다.");
    return {refs,notes};
  }
  return {question,pending,confirmed,conflict,isStatus,kind,number,idKey,values,issuedBy,active,parentFor,resultKey,notReported,answer};
})();
if(typeof module!=="undefined")module.exports=Endoscopy;
