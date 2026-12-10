/* Pre-approval transport. All references are evidence strings; only the fixed local fixtures are fetched. */
const MyHealthWay=(()=>{
  const E=typeof Endoscopy!=="undefined"?Endoscopy:require("./endoscopy.js");
  const K=typeof Colorectal!=="undefined"?Colorectal:require("./colorectal.js");
  const C=typeof HistoryCore!=="undefined"?HistoryCore:require("./history-core.js");
  const base="https://modus-synthetic.example.invalid/fhir";
  const ig="https://hins.or.kr/fhir/MyHealthWay/StructureDefinition/myhealthway-";
  const edi="http://www.hl7korea.or.kr/CodeSystem/hira-edi-procedure";
  const requestDay="http://www.hl7korea.or.kr/fhir/krcore/StructureDefinition/krcore-testRequestDateTime";
  const forms={
    Observation:{stage:"fit",profile:"observation-laboratory",code:"D0319",status:"final",title:"분변잠혈검사 결과지",number:"검진번호",day:"검사일",dayKeys:["검사일","검진일"],result:"분변잠혈검사 결과",resultKeys:["분변잠혈검사결과","분변잠혈반응검사결과","검사결과","결과"],ids:["검진번호","분변검사번호","검사번호"]},
    Procedure:{stage:"scope",profile:"procedure",code:"E7660",status:"completed",title:"대장내시경 결과지",number:"검사번호",day:"검사일",dayKeys:["검사일","시행일","내시경검사일"],result:"내시경 소견",resultKeys:["내시경소견","대장내시경소견","판독소견"],ids:["검사번호","내시경검사번호","대장내시경번호"]},
    DiagnosticReport:{stage:"path",profile:"diagnosticreport-pathology",code:"C1561",status:"final",title:"조직병리 보고서",number:"병리번호",day:"검사 유효일",dayKeys:["검사유효일"],result:"병리 결과",resultKeys:["병리결과","병리진단","조직검사결과","최종진단"],ids:["병리번호","병리접수번호"]}
  };
  const fail=()=>{throw Error("지원하는 합성 검사 응답인지 원문 규격과 대상자를 확인하세요.");};
  const value=(v,max=350)=>typeof v==="string" && v.trim() && v.length<=max && !/[\u0000-\u001f\u007f]/.test(v)?v:fail();
  const has=(concept,system,code)=>concept?.coding?.some(c=>c.system===system && c.code===code);
  const calendar=d=>/^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10)===d;
  function date(s){
    if(typeof s!=="string" || !calendar(s.slice(0,10)))fail();
    if(s.length===10)return s;
    if(!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(s) || !Number.isFinite(Date.parse(s)))fail();
    return new Date(s).toLocaleDateString("sv-SE",{timeZone:"Asia/Seoul"});
  }
  function read(r){
    const type=r?.resourceType,form=Object.hasOwn(forms,type)?forms[type]:null;
    if(!form || JSON.stringify(r).length>20000 || !r.meta?.profile?.includes(ig+form.profile) || r.status!==form.status ||
       r.subject?.reference!=="Patient/synthetic-owner" || !/^Encounter\/[A-Za-z0-9.-]+$/.test(r.encounter?.reference) ||
       !/^[A-Za-z0-9.-]{1,64}$/.test(r.id||"") || r.identifier?.length!==1 || !has(r.code,edi,form.code) ||
       r.modifierExtension || r.implicitRules)fail();
    const identifier=r.identifier[0],issuer=value(identifier.assigner?.display,160),num=value(identifier.value,80);
    const org=identifier.assigner?.reference?.match(/^Organization\/([a-z0-9-]+)$/)?.[1];
    if(!org || identifier.system!==base+"/"+org+"/accession" || !/^[A-Za-z0-9._/-]+$/.test(num))fail();
    const day=date(type==="Procedure"?r.performedDateTime:r.effectiveDateTime);
    const issued=r.issued?date(r.issued):"";
    if(r.issued && r.issued.length===10)fail();
    let result="",sample="",sampleDay="";
    if(type==="Observation"){
      if(!issued || !r.category?.some(c=>has(c,"http://terminology.hl7.org/CodeSystem/observation-category","laboratory")) ||
         Object.keys(r).filter(k=>/^value[A-Z]/.test(k)).join()!=="valueString" || r.dataAbsentReason)fail();
      result=value(r.valueString);
    }else if(type==="Procedure"){
      if(r.note && r.note.length!==1)fail();
      if(r.note)result=value(r.note[0].text);
    }else{
      if(!r.category?.some(c=>has(c,"http://terminology.hl7.org/CodeSystem/v2-0074","PAT")) ||
         !r.category.some(c=>has(c,"http://snomed.info/sct","371528001")))fail();
      const orders=r.extension?.filter(e=>e.url===requestDay);
      if(orders?.length!==1)fail();
      date(orders[0].valueDateTime);
      result=value(r.conclusion);
      if(r.specimen){
        if(r.specimen.length!==1)fail();
        const samples=r.contained?.filter(s=>s.resourceType==="Specimen" && "#"+s.id===r.specimen[0].reference);
        if(samples?.length!==1 || samples[0].subject?.reference!==r.subject.reference)fail();
        sample=value(samples[0].type?.text);
        if(samples[0].collection?.collectedDateTime)sampleDay=date(samples[0].collection.collectedDateTime);
      }
    }
    const quote=[form.title,"발행기관: "+issuer,form.number+": "+num,form.day+": "+day,
      issued && "발행일: "+issued,sampleDay && "검체 채취일: "+sampleDay,sample && "검체: "+sample,result && form.result+": "+result].filter(Boolean).join("\n");
    return {raw:r,form,issuer,num,day,issued,result,sample,sampleDay,quote,key:type+"/"+r.id};
  }
  function parse(packet,type){
    if(packet?.resourceType!=="Bundle" || packet.type!=="searchset" || !Object.hasOwn(forms,type) || !Array.isArray(packet.entry) ||
        packet.entry.length>30 || packet.total!==packet.entry.length || packet.link?.some(l=>l.relation==="next"))fail();
    const rows=packet.entry.map(e=>{
      if(e.resource?.resourceType!==type || e.fullUrl!==base+"/"+type+"/"+e.resource.id || e.search?.mode!=="match")fail();
      return read(e.resource);
    });
    if(new Set(rows.map(r=>r.key)).size!==rows.length)fail();
    return rows;
  }
  async function receive(){
    const pages=await Promise.all(Object.keys(forms).map(async type=>{
      const response=await fetch("fixtures/myhealthway/"+type+".json",{credentials:"omit",referrerPolicy:"no-referrer",cache:"no-store",redirect:"error"});
      if(!response.ok)throw Error("합성 응답을 받지 못했습니다. 다시 시도하세요.");
      return parse(await response.json(),type);
    }));
    return pages.flat();
  }
  function canonical(x){
    if(Array.isArray(x))return x.map(canonical);
    if(x && typeof x==="object")return Object.fromEntries(Object.keys(x).sort().map(k=>[k,canonical(x[k])]));
    return x;
  }
  const same=(a,b)=>JSON.stringify(canonical(a))===JSON.stringify(canonical(b));
  function inspect(book,row){
    for(const asset of book.assets){
      const prior=(asset.healthway||[]).find(r=>r.resourceType===row.raw.resourceType &&
        (r.id===row.raw.id || (r.identifier[0].system===row.raw.identifier[0].system && r.identifier[0].value===row.num)));
      if(prior)return {state:same(prior,row.raw)?"received":"changed",asset};
    }
    const candidates=[];
    for(const a of E.active(book)){
      if(a.healthway?.some(r=>r.resourceType===row.raw.resourceType) || C.disputed(book,a) || !a.file?.name?.toLowerCase().endsWith(".pdf"))continue;
      const stage=K.kind(a.quote) || (K.genericPath(a.quote)?"path":"");
      if(stage!==row.form.stage)continue;
      const read=keys=>E.values(a.quote,keys);
      const intake=typeof Intake!=="undefined"?Intake:require("./intake.js");
      const dates=keys=>[...new Set(read(keys).map(s=>intake.parseDay(s)||s))];
      const known=values=>values.filter(s=>!/^(?:미기재|미상|미확인|불명|[-—]+)$/.test(s));
      const issuer=known(read(["발행기관","발급기관"])),ids=known(read(row.form.ids)),days=dates(row.form.dayKeys);
      if(ids.length && !ids.includes(row.num))continue;
      const sameId=ids.length===1 && ids[0]===row.num;
      const sameDay=days.length===1 && days[0]===row.day, sameIssuer=issuer.length===1 && issuer[0]===row.issuer;
      if(!sameId && !sameDay)continue;
      if(!sameIssuer && !(sameId && sameDay) && (issuer.length || a.issuer!==row.issuer))continue;
      const pairs=[[days,row.day],[dates(["발행일","발급일"]),row.issued],[read(row.form.resultKeys),row.result],
        [read(["검체","검체부위"]),row.sample],[dates(["검체채취일"]),row.sampleDay]];
      const conflict=(issuer.length>0 && !sameIssuer) || ids.length>1 ||
        pairs.some(([values,expected])=>expected && values.length && (values.length!==1 || values[0]!==expected));
      const exact=sameIssuer && sameId && !conflict && pairs.every(([values,expected])=>!expected || values.length===1 && values[0]===expected);
      candidates.push({asset:a,exact,conflict});
    }
    return {state:candidates.length===1 && candidates[0].exact?"duplicate":candidates.length?"review":"new",candidates};
  }
  function save(book,raw,choice){
    const row=read(raw),match=inspect(book,row);
    if(match.state==="received")return "이미 받음";
    if(choice==="hold" || match.state==="changed")return "보류";
    const selected=match.candidates?.find(c=>c.asset.id===choice && !c.conflict);
    if(selected){
      (selected.asset.healthway??=[]).push(raw);
      selected.asset.healthwayMatch=match.state==="duplicate"?"exact":"owner";
      return "원문 추가";
    }
    if(choice!=="new" || match.state==="duplicate")throw Error("현재 PDF와의 대조 결과를 다시 확인하세요.");
    const dates={};if(row.issued)dates.issued=row.issued;if(row.sampleDay)dates.sampled=row.sampleDay;
    book.assets.push({id:C.id(),kind:"medical",subject:"self",issuer:row.issuer,title:row.form.title+" · "+row.num,
      day:row.issued||row.day,quote:row.quote,locator:"건강정보 고속도로 합성 FHIR · "+row.key,
      ...(Object.keys(dates).length?{sourceDates:dates}:{}),healthway:[raw],created:C.now(),tags:[],about:"",file:null});
    return "기록 추가";
  }
  return {receive,parse,read,inspect,save};
})();
if(typeof module!=="undefined")module.exports=MyHealthWay;
