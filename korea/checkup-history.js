/* A longitudinal question uses event dates and the reviewed lines of the same owner. */
const CheckupHistory = (() => {
  const question = "지난 검진 이후 뭐가 달라졌어?";
  const requested = text => /(?:검진|건강검사)\s*(?:(?:받은|받고|한)\s*)?(?:이후|후|뒤|부터)/.test(text) &&
    /달라|변화|바뀌|변했|변한|어땠|어떻게|정리|비교|기록|늘었|줄었|올랐|내렸/.test(text) &&
    !/혈당|콜레스테롤|혈색소|간수치|크레아티닌|검사\s*결과|DNA|DTC|유전자|알레르기|먹어도/i.test(text);
  const visit = /^(?:측정일|관찰일|기록일|복용일)$/;
  const pressure = /^(수축기\s*혈압|이완기\s*혈압|혈압)$/;
  const metric = /^(?:(검진기관|검진센터|검진|병원|기관|가정|집|장소 미상)\s*)?(혈압|수축기\s*혈압|이완기\s*혈압|몸무게|체중|허리\s*둘레)$/;
  const medicine = new Set(["stopped","taking","prescribed","medUnknown","dose"]);
  const institutional = a => ["medical","public"].includes(a.kind);
  const iso = value => {
    const m=/^(\d{4})(?:[-./]\s*|년\s*)(\d{1,2})(?:[-./]\s*|월\s*)(\d{1,2})(?:일|\.)?$/.exec(value.trim());
    if(!m)return "";
    const day=m[1]+"-"+m[2].padStart(2,"0")+"-"+m[3].padStart(2,"0");
    return Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0,10)===day?day:"";
  };
  function screeningLine(line){
    const m=/^((?:(?:일반)?건강\s*)?검진\s*(?:일자|날짜|일))(?:\s*[:：]\s*|\s+)(.+)$/.exec(line);
    return m && iso(m[2])?{key:m[1],value:m[2]}:null;
  }
  function kind(key){
    const match=metric.exec(key);
    if(!match)return "";
    if(pressure.test(match[2]))return "bp";
    return /허리/.test(match[2])?"waist":"weight";
  }
  function printedMeasurement(line){
    // Read a single labelled measurement. Separate systolic and diastolic lines are never paired.
    const m=/^((?:(?:검진기관|검진센터|가정|병원|검진|기관|집)\s*)?(?:수축기\s*혈압|이완기\s*혈압|혈압|체중|몸무게|허리\s*둘레))\s*(?:\((mmHg|kg|cm)\))?(?:\s*[:：]\s*|\s+)(\d+(?:\.\d+)?(?:\s*\/\s*\d+)?)(?:\s*(mmHg|kg|cm))?(\s*\(\d{2}:\d{2}\))?$/i.exec(line);
    if(!m || !(m[2]||m[4]) || (m[2] && m[4] && m[2].toLowerCase()!==m[4].toLowerCase()))return null;
    return {role:kind(m[1]),key:m[1],value:m[3]+" "+(m[4]||m[2])+(m[5]||"")};
  }
  function category(f){
    if(["bp","weight","waist"].includes(f.role))return f.role;
    if(medicine.has(f.role))return "medicine";
    if(["life","plan","opinion"].includes(f.role) && /수면|취침|기상|잠든|잠들|불면/.test(f.quote))return "sleep";
    return "";
  }
  function place(f,a){
    const name=metric.exec(f.key)?.[1];
    if(name)return /가정|집/.test(name)?"집":name==="장소 미상"?name:"검진기관·병원";
    const lines=a.quote.split(/\r?\n/).map(s=>s.trim());
    const settings=new Set(lines.flatMap(s=>{
      const m=/^측정\s*(?:장소|환경)\s*[:：]\s*(.+)$/.exec(s);
      return !m?[]:[/^(?:집|가정|자택)$/.test(m[1])?"집":/^(?:검진기관|검진센터|의료기관|병원|의원)$/.test(m[1])?"검진기관·병원":"장소 미상"];
    }));
    if(settings.size)return settings.size===1?[...settings][0]:"장소 미상";
    // A mixed note can quote readings taken elsewhere, regardless of its issuer.
    const report=lines.some(line=>/^(?:일반)?건강검진\s*결과\s*(?:통보서|표|지)$/.test(line));
    return institutional(a) && report && !/가정|자택|집에서|집\s*(?:혈압|체중|허리)/.test(a.quote)?"검진기관·병원":"장소 미상";
  }
  function occurrence(a) {
    const found=new Set();
    for(const line of a.quote.split(/\r?\n/)){
      const anchor=screeningLine(line.trim());
      const m=/^([^:：]+)[:：]\s*(.+)$/.exec(line.trim());
      if(anchor)found.add(iso(anchor.value));
      else if(m && visit.test(m[1].trim()))found.add(iso(m[2]));
    }
    if(found.size)return found.size===1?[...found][0]:"";
    if(a.sourceDates?.visited)return a.sourceDates.visited;
    return a.kind==="self" && !a.sourceDates?.issued?a.day:"";
  }
  function reading(f) {
    const time=/\s*\(([01]\d|2[0-3]):([0-5]\d)\)$/.exec(f.value);
    const value=time?f.value.slice(0,time.index).trim():f.value.trim();
    const clock=time?time[1]+":"+time[2]:"";
    if(f.role==="bp"){
      const pair=/^(\d{1,3})\s*\/\s*(\d{1,3})\s*mmHg$/i.exec(value);
      return {value,clock,valid:!!pair && Number(pair[1])>Number(pair[2]) && Number(pair[2])>0 && !/수축기|이완기/.test(f.key)};
    }
    const scalar=/^(\d+(?:\.\d+)?)\s*(kg|cm)$/i.exec(value);
    const valid=!!scalar && Number(scalar[1])>0 && scalar[2].toLowerCase()===(f.role==="weight"?"kg":"cm");
    return {value,clock,valid,number:valid?Number(scalar[1]):null};
  }
  function answer(book,facts,scope,until,text) {
    const assets=new Map(book.assets.map(a=>[a.id,a]));
    const own=facts.filter(f=>f.subject==="self" && assets.get(f.id).kind!=="reference");
    let scoped=assets.get(scope);
    while(scoped?.revises)scoped=assets.get(scoped.revises);
    const scopeRoot=scoped?.id;
    const anchors=own.filter(f=>f.role==="screeningDate" && institutional(assets.get(f.id)) &&
      (!scope || f.root===scopeRoot) && iso(f.value)<=until);
    const day=anchors.map(f=>iso(f.value)).sort().at(-1);
    if(!day)return {refs:[],notes:[scope?"선택한 자료에서 기준 검진일을 확인할 수 없습니다. 검진일이 적힌 결과지를 선택하세요.":"검진일이 적힌 본인 검진 결과지를 보관하세요. 발행일만으로는 비교를 시작할 수 없습니다."]};
    const baseline=anchors.filter(f=>iso(f.value)===day);
    if(baseline.some(f=>f.disputed || !occurrence(assets.get(f.id))))return {refs:baseline.slice(0,500),notes:["검진일이 서로 다르게 기록되어 기준일을 정할 수 없습니다. 원문과 정정본을 확인하세요."]};
    const eventDays=new Map([...assets.values()].map(a=>[a.id,occurrence(a)]));
    const filters=[["bp",/혈압/],["weight",/체중|몸무게/],["waist",/허리\s*둘레/],["medicine",/복약|복용|처방|약(?!간)/],["sleep",/수면|취침|기상/]];
    const wanted=new Set(filters.filter(([,re])=>re.test(text)).map(([name])=>name));
    const rows=own.filter(f=>category(f) && (!wanted.size || wanted.has(category(f)))).filter(f=>{
      const event=eventDays.get(f.id);
      return !event || (event>=day && event<=until);
    });
    const notes=[day+" 검진을 기준으로 확인했습니다. 검진 당일의 기록은 이후 날짜와 구분했습니다."];
    const projected=rows.map(f=>({...f,eventDay:eventDays.get(f.id),...(
      ["bp","weight","waist"].includes(f.role)?{eventPlace:place(f,assets.get(f.id))}:{})}));
    const all=[...baseline,...projected];
    if(all.length<=500)return {refs:all,notes};
    // The saved-answer format holds 500 source lines. Keep each topic represented
    // and disclose the limit; the original records remain in the library.
    const pools=new Map();
    for(const f of projected){
      const key=[category(f),f.eventPlace||"",f.eventDay?"dated":"undated"].join("/");
      if(!pools.has(key))pools.set(key,[]);
      pools.get(key).push(f);
    }
    for(const pool of pools.values())pool.sort((a,b)=>a.eventDay.localeCompare(b.eventDay)||a.id.localeCompare(b.id)||a.line-b.line);
    const selected=baseline.slice(0,Math.max(1,500-pools.size*2));
    for(let round=0;selected.length<500;round++){
      let added=false;
      for(const pool of pools.values()){
        if(round>=pool.length)continue;
        const offset=Math.floor(round/2);
        selected.push(round%2?pool[offset]:pool[pool.length-1-offset]);added=true;
        if(selected.length===500)break;
      }
      if(!added)break;
    }
    notes.push("원문 일부 표시 · "+all.length+"개 근거 중 "+selected.length+"개를 보관했습니다. 항목별로 오래된 기록과 최근 기록을 골랐습니다. 전체 원문은 자료함에서 볼 수 있습니다.");
    return {refs:selected,notes};
  }
  const captions={bp:"혈압",weight:"체중",waist:"허리둘레",medicine:"복약",sleep:"수면"};
  function groups(book,refs) {
    const sources=new Map(book.assets.map(a=>[a.id,a]));
    const anchor=refs.find(f=>f.role==="screeningDate");
    const baseline=anchor?iso(anchor.value):"";
    const groups=new Map();
    for(const f of refs){
      const type=category(f);
      if(!type)continue;
      const a=sources.get(f.id),day=f.eventDay??occurrence(a);
      const measured=["bp","weight","waist"].includes(type);
      const where=measured?(f.eventPlace??place(f,a)):"";
      const label=[captions[type],where].filter(Boolean).join(" · ");
      const group=groups.get(label)||{type,label,rows:[]};
      const value=measured?reading(f):{value:f.quote,clock:"",valid:true};
      group.rows.push({f,day,period:!day?"시점 미상":day===baseline?"검진 당일":"",...value});
      groups.set(label,group);
    }
    for(const group of groups.values()){
      group.rows.sort((a,b)=>(a.day||"9999").localeCompare(b.day||"9999") || a.clock.localeCompare(b.clock) || a.f.line-b.f.line);
      const dated=group.rows.filter(r=>r.day);
      const first=dated[0],last=dated.at(-1);
      if(!first || first.day===last.day)continue;
      if(["sleep","medicine"].includes(group.type) && !first.f.disputed && !last.f.disputed && group.rows.filter(r=>r.day===first.day||r.day===last.day).length===2){
        if((group.type==="sleep" && first.f.role===last.f.role) || (group.type==="medicine" && first.f.key===last.f.key))group.change=first.day+" "+first.value+" → "+last.day+" "+last.value;
      }
      if(!["weight","waist"].includes(group.type) || group.label.endsWith("장소 미상"))continue;
      if(group.label.endsWith("검진기관·병원") && [first,last].some(r=>r.f.authority==="본인 기록"))continue;
      const endpoints=dated.filter(r=>r.day===first.day||r.day===last.day);
      if(endpoints.length!==2 || endpoints.some(r=>!r.valid||r.f.disputed) || first.f.issuer!==last.f.issuer)continue;
      const diff=Number((last.number-first.number).toFixed(4));
      group.change=first.day+" "+first.value+" → "+last.day+" "+last.value+" · 기록값 차이 "+(diff>0?"+":"")+diff+(group.type==="weight"?" kg":" cm");
    }
    return [...groups.values()];
  }
  return {question,requested,screeningLine,printedMeasurement,occurrence,place,kind,category,captions,answer,groups};
})();
if(typeof module!=="undefined")module.exports=CheckupHistory;
