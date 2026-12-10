/* Reviewed evidence is projected from immutable assets; questions never become observations. */
const PersonalState=(()=>{
  const Core=typeof HistoryCore!=="undefined"?HistoryCore:require("./history-core.js");
  const Checkups=typeof CheckupHistory!=="undefined"?CheckupHistory:require("./checkup-history.js");
  const Cases=typeof Endoscopy!=="undefined"?Endoscopy:require("./endoscopy.js");
  const Colon=typeof Colorectal!=="undefined"?Colorectal:require("./colorectal.js");
  const studies={dtc:"DTC 생활특성 검사",clinical:"임상 유전검사",pgx:"약물유전체 검사",tumor:"종양 유전체 검사",cancer:"암 관련 보고서"};
  const fields=[
    ["previous",/ 이전결과$/],["range",/ 참고범위$/],
    ["stopped",/^(복용 중단|복용 종료|중단한 약)$/],["taking",/^(현재 복용약|복용 시작|복용 중인 약)$/],
    ["prescribed",/^(처방약|처방|조제약|조제)$/],["dose",/^(용량|복용 일정|복용량)$/],
    ["allergy",/^(확인된 알레르기|알레르기|알레르기 확인|알레르기 반응|알레르기 의심|알레르기 미확인)$/],
    ["restriction",/^(불내증|식이 제한|선호)$/],["ingredient",/^(원재료|원재료 표시|함유 표시)$/],
    ["facility",/^(제조시설|제조시설 표시)$/],["partial",/^(미판독|판독 범위|판독 보류.*)$/],
    ["plan",/계획$|준비사항$|^조치사항$/],["opinion",/소견$|상담 설명$|의료진 설명$/],["specimen",/^(검체|검체 종류)$/],
    ["result",/^(검사결과|검사 결과|결과|기관 판정|병리 결과|판정|검사 소견)$/],
    ["condition",/^(진단|진단명|증상|관리 중인 문제)$/],["life",/^(생활 기록|수면 기록|관찰|실천 기록|후속 기록|관찰 결과|생활 목표)$/],
  ];
  function study(text) {
    const headline=text.split(/\r?\n/).map(s=>s.trim()).filter((s,i)=>i===0 || /^(?:검사\s*(?:종류|유형|명)|보고서명)\s*[:：]/.test(s) ||
      (i<8 && s.length<65 && !/[:：]/.test(s) && /(?:보고서|결과지|결과표|요약|카드)$/.test(s))).join(" ");
    if(/약물유전체|약물유전검사|\bPGx\b/i.test(headline)) return "pgx";
    if(/종양.{0,8}(유전체|패널|유전자)|체세포.{0,8}검사/.test(headline)) return "tumor";
    if(/임상\s*유전|생식세포|유전성.{0,5}검사/.test(headline)) return "clinical";
    if(/\bDTC\b|소비자 직접/i.test(headline)) return "dtc";
    if(/암.{0,7}(병리|보고서|검사)|병리.{0,6}보고서/.test(headline)) return "cancer";
    return "";
  }
  const clean=s=>s.toLowerCase().replace(/\s+/g,"");
  let terms={};
  function setTerms(value){terms=value?.terms || {};}
  function termMatch(label,question) {
    const all=Object.values(terms).find(aliases=>aliases.some(a=>clean(a)===clean(label)));
    return all?.some(a=>question.includes(clean(a)));
  }
  const keyOf=s=>clean(s);
  const sectionRules={
    result:{label:"검사 결과",roles:["result","lab","histology"],asked:/결과|확인됐|확인되었|보고값|측정값|판정|분류/},
    opinion:{label:"당시 소견",roles:["opinion"],asked:/소견|설명|해석/},
    plan:{label:"후속 계획",roles:["plan"],asked:/계획|하기로|준비|후속\s*조치|조치사항/},
    specimen:{label:"검체",roles:["specimen"],asked:/검체|어떤\s*조직|어느\s*조직/}
  };
  function reviewSections(question){
    return Object.keys(sectionRules).filter(key=>sectionRules[key].asked.test(question));
  }
  function sectionIndices(refs,sections,question="",context=refs){
    const q=clean(question);
    const namedResults=new Set(context.filter(f=>{
      if(!sectionRules.result.roles.includes(f.role) || !f.key || /^(결과|검사\s*결과|원문)$/.test(f.key))return false;
      return q.includes(clean(f.key)) || termMatch(f.key,q);
    }).map(f=>f.key));
    const narrow=namedResults.size>0 && !/전체|모든\s*항목|다른\s*항목/.test(question);
    return Object.fromEntries(sections.map(key=>[key,refs.flatMap((f,i)=>{
      const matches=sectionRules[key].roles.includes(f.role) && (key!=="result" || !narrow || namedResults.has(f.key));
      return matches?[i]:[];
    })]));
  }
  function reviewCandidates(refs,question,sections){
    const eligible=refs.filter(f=>f.quote.length<=600);
    if(eligible.length<=12 || sections.length<2)return eligible;
    const retrieval=typeof QuestionReview!=="undefined"?QuestionReview:require("./question-review.js");
    const ranking=retrieval.ranked(eligible.map(f=>({text:f.quote,f})),question).map(r=>r.f);
    const groups=sectionIndices(ranking,sections,question,refs);
    const pools=sections.map(key=>groups[key].map(i=>ranking[i]));
    const preferred=[];
    for(let i=0;i<12 && preferred.length<12;i++){
      for(const pool of pools)if(pool[i] && preferred.length<12)preferred.push(pool[i]);
    }
    return [...preferred,...ranking.filter(f=>!preferred.includes(f))];
  }
  const subjectOf=a=>a.subject || (/^(?:대상|대상자)\s*[:：]\s*(?:가족|부모|형제|자녀)/m.test(a.quote)?"family":"self");
  function extract(book,editions=book,colonEvidence=false) {
    const records=new Map(book.assets.map(a=>[a.id,a])), superseded=new Set(editions.assets.map(a=>a.revises).filter(Boolean)), facts=[];
    for (const a of editions.assets) {
      if(superseded.has(a.id)) continue;
      let root=a;while(root.revises) root=records.get(root.revises);
      const lines=Core.passages(a), type=a.study || study(a.title+"\n"+a.quote) || study(a.quote);
      const subject=subjectOf(a),caseKind=Cases.kind(a.quote),colonKind=Colon.kind(a.quote) || (colonEvidence && Colon.genericPath(a.quote)?"path":"");
      let locator=a.locator || "보관 발췌";
      const add=(role,index,key,value,who=subject)=>facts.push({id:a.id,root:root.id,about:a.about || "",subject:who,study:type,...Core.factDate(a,role),
        role,key,value,line:index+1,quote:lines[index],issuer:a.issuer,title:a.title,locator,
        authority:a.kind==="self"?"본인 기록":a.kind==="reference"?"공개 자료":"확인한 문서",disputed:Core.disputed(editions,a)});
      const medication=a.medicine || a.unlistedMedicine;
      if(medication) add(({current:"taking",past:"stopped",unknown:"medUnknown"})[medication.status],0,
        a.unlistedMedicine?.name || a.tags[0] || medication.item,lines[0]);
      let packaging="";
      for (const [i,line] of lines.entries()) {
        const marker=/^〔원문 (\d+)쪽〕$/.exec(line);
        if(marker){locator="PDF "+marker[1]+"쪽";continue;}
        if(line==="원재료·알레르기 표시" || line==="제조시설·혼입 가능성 표시") {packaging=line.startsWith("원재료")?"ingredient":"facility";continue;}
        if(packaging) {add(line==="기록 없음"?"partial":packaging,i,packaging,line);continue;}
        if(a.kind==="reference") {add("public",i,a.labelLookup?.product || a.title,line);continue;}
        const screening=Checkups.screeningLine(line);
        if(screening && ["medical","public"].includes(a.kind)){add("screeningDate",i,screening.key,screening.value);continue;}
        const measurement=Checkups.printedMeasurement(line);
        if(measurement){add(measurement.role,i,measurement.key,measurement.value);continue;}
        const m=/^([^:：]{1,64})[:：]\s*(.+)$/.exec(line);
        if(!m) {
          if(!medication && !/^(합성|연구용|※)/.test(line)) {
            const sentence=/(?:다|됨|함|음|임)[.!。]?$/.test(line);
            const role=sentence && /하기로|후속 계획/.test(line)?"plan":sentence && a.kind==="opinion"?"opinion":
              sentence && (type || a.kind==="dna") && /보고|분류|결과|확인/.test(line)?"result":"excerpt";
            add(role,i,"원문",line);
          }
          continue;
        }
        const [,label,v]=m, who=/^(가족|어머니|아버지|자녀)/.test(label)?"family":subject;
        const key=label.replace(/^(?:가족|어머니|아버지|자녀)\s*/,"").trim();
        const colonRole=Colon.role(colonKind,key,v);
        if(colonRole){add(colonRole,i,key,v,who);continue;}
        if(Cases.idKey(caseKind,key)){add("caseNumber",i,key,v,who);continue;}
        if(/^(자료 종류|발행기관|기관|발행일|발행일자|진료일|검체 채취일|대상|대상자|검사 종류|검사 유형|보고서명|검사번호|관련 검사번호)$/.test(key)) continue;
        let role=Checkups.kind(key) || fields.find(([,re])=>re.test(key))?.[0];
        if(caseKind==="pathology" && Cases.resultKey.test(key))role=Cases.notReported.test(v)?"excerpt":"histology";
        if(type==="cancer" && key==="조직학적 유형")role="result";
        if(!role && /^\s*[<>≤≥]?\s*\d+(?:\.\d+)?\s*(?:mg\/dL|g\/dL|mmol\/L|%|IU\/L|U\/L)$/i.test(v)) role="lab";
        if(!role) role=(type==="dtc" || a.kind==="dna") && !/출력|보관|주소|번호|서명|사본|키워드/.test(key)?"result":"excerpt";
        if(["taking","stopped","prescribed"].includes(role)) {
          // Only an unqualified product name can change active medication state.
          if(!/^[가-힣A-Za-z0-9][가-힣A-Za-z0-9 .-]{0,59}$/.test(v) || /미확인|모름|예정|가능|않|아님|없음|여부|문의|검토/.test(v)) role="medUnknown";
          add(role,i,v.trim(),v,who);
        } else add(role,i,key,v,who);
      }
    }
    return facts;
  }
  function medicines(facts,asOf=new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Seoul"})) {
    const rows=facts.filter(f=>(!f.day||f.day<=asOf)&&["taking","stopped","prescribed","medUnknown"].includes(f.role)), groups=new Map();
    for(const r of rows) {const k=keyOf(r.key);if(!groups.has(k)) groups.set(k,[]);groups.get(k).push(r);}
    return Array.from(groups.values()).flatMap(group=>{
      const actual=group.filter(r=>r.role!=="prescribed"), pool=actual.length?actual:group;
      const latest=pool.map(f=>f.day).sort().at(-1);
      return pool.filter(f=>!f.day || f.day===latest);
    });
  }
  const captions={taking:"복용 보고",stopped:"복용 중단",prescribed:"처방·조제 이력",medUnknown:"복용 여부 미확인",dose:"복용 정보",allergy:"알레르기 기록",restriction:"식이 제한·불내증",ingredient:"원재료",facility:"제조시설",partial:"판독 범위",plan:"후속 계획",opinion:"당시 소견",specimen:"검체",result:"보고 결과",condition:"진단·증상 기록",life:"실천·관찰",lab:"검사값",previous:"이전값",range:"참고범위",public:"공개 설명서",excerpt:"원문 발췌"};
  function geneticResultSources(book,question,scope) {
    const sections=reviewSections(question);
    if(sections.length!==1 || sections[0]!=="result" || /계획|상담|해석|조치|권고|복약|복용|알레르기|관찰|무엇을\s*해야/.test(question))return null;
    if(/함께|같이|각각|다른\s*검사|(?:와|과|랑|및)\s*(?:DNA|DTC|유전|건강검진|혈액검사|공복혈당|혈압|혈색소|콜레스테롤|크레아티닌)/i.test(question))return null;
    const reports=book.assets.filter(a=>a.kind==="dna" || ["dtc","pgx","clinical","tumor"].includes(a.study || study(a.quote)));
    if(!/DNA|DTC|PGx|유전/i.test(question) && !reports.some(a=>a.id===scope))return null;
    return new Set(reports.map(a=>a.id));
  }
  function findingRefs(refs,ids){
    return refs.filter(f=>ids.has(f.id) && ["result","lab","previous","range","specimen","partial"].includes(f.role));
  }
  function acceptedEvidence(book,q,snapshot=q.versions.at(-1)) {
    // Earlier builds also stored the linked consultation on a result-only question.
    // Compare like evidence while keeping its original snapshot available in history.
    const ids=geneticResultSources(book,q.text,q.scope);
    return ids?{refs:findingRefs(snapshot.refs,ids),notes:snapshot.notes}:snapshot;
  }
  function answer(book,question,scope="",includePlanContext=false) {
    const family=/가족|어머니|아버지|자녀|부모/.test(question);
    const cutoff=question.match(/(\d{4}-\d{2}-\d{2})\s*(?:당시|기준|까지)/)?.[1];
    if(Colon.requested(question,book.assets.find(a=>a.id===scope))){
      return Colon.answer(book,extract(book,Cases.issuedBy(book,cutoff),true),scope,family?"family":"self",cutoff);
    }
    if(/내시경/.test(question) || (scope && Cases.kind(book.assets.find(a=>a.id===scope)?.quote||"")) || /조직검사|병리\s*결과/.test(question)){
      const result=Cases.answer(book,extract(book,Cases.issuedBy(book,cutoff)),question,scope,family?"family":"self",cutoff);
      if(result)return result;
    }
    if(!family && Checkups.requested(question)){
      return Checkups.answer(book,extract(book),scope,cutoff||new Date().toLocaleDateString("sv-SE",{timeZone:"Asia/Seoul"}),question);
    }
    const all=extract(book).filter(f=>f.subject===(family?"family":"self") && (!cutoff || (f.day && f.day<=cutoff)));
    const asset=book.assets.find(a=>a.id===scope);
    let scopedRoot=asset;while(scopedRoot?.revises) scopedRoot=book.assets.find(a=>a.id===scopedRoot.revises);
    const familyIds=new Set(book.assets.filter(a=>{let r=a;while(r.revises) r=book.assets.find(s=>s.id===r.revises);return r.id===scopedRoot?.id;}).map(a=>a.id));
    const related=all.filter(f=>!scope || familyIds.has(f.id) || familyIds.has(f.about));
    const q=clean(question), notes=[], chosen=[];
    if(cutoff)notes.push(cutoff+"까지 발생일이 확인된 기록을 현재 보관한 판본에서 조회했습니다.");
    const food=/식품|음식|포장|먹어도|우유|원재료|제조시설|알레르기/.test(q);
    const med=/복용|처방|약물(?!유전)|약을|새약|현재약|약과|약이|약은|먹는약|두스카/.test(q);
    const report=/검사|검진|검체|판정|보고|소견|계획|진료|진단|확인됐|결과|암|유전|혈당|혈색소|콜레스테롤|혈압|dna|dtc|pgx|ldl|hba1c|egfr/i.test(q) || !!scope;
    const life=/생활|수면|실천|관찰|변화|증상|기록한/.test(q);
    const requested=study(question) || (/약물유전체|pgx/i.test(q)?"pgx":/종양/.test(q)?"tumor":/dtc/i.test(q)?"dtc":"");
    const resultSources=includePlanContext?null:geneticResultSources(book,question,scope);
    const medicationRows=medicines(all,cutoff);
    const named=medicationRows.filter(f=>q.includes(keyOf(f.key)));
    const meds=named.length && !/모두|전체|다른약|함께|병용/.test(q)?named:medicationRows;
    if(food) {
      chosen.push(...related.filter(f=>["allergy","restriction","ingredient","facility","partial"].includes(f.role)));
      if(!chosen.some(f=>f.role==="allergy" && !/미확인|의심|불명|모름|여부/.test(f.key+f.value))) notes.push("알레르기 확인 기록이 없습니다. 어떤 성분에 어떤 반응이 있었나요?");
      if(!chosen.some(f=>f.role==="ingredient") || chosen.some(f=>f.role==="partial")) notes.push("원재료 전체와 제품명을 읽을 수 있는 포장 면이 필요합니다.");
      const allergies=chosen.filter(f=>f.role==="allergy");
      for(const a of allergies) for(const f of chosen.filter(f=>["ingredient","facility"].includes(f.role))) {
        if(a.value.length>1 && clean(f.value).includes(clean(a.value))) notes.push(a.value+" 문구를 "+captions[f.role]+"에서 확인했습니다. 표시 전체의 부정·혼입 표현을 함께 확인하세요.");
      }
      if(related.some(f=>f.study==="dtc" && /유당/.test(f.key+f.value))) {
        chosen.push(...related.filter(f=>f.study==="dtc" && /유당/.test(f.key+f.value)));
        notes.push("유당 관련 결과는 검사기관의 특성 분류입니다. 우유 알레르기는 별도의 반응 기록이 필요합니다.");
      }
    }
    if(med) {
      chosen.push(...meds.filter(f=>!scope || related.includes(f)));
      if(!meds.length || meds.some(f=>!f.day || ["prescribed","medUnknown"].includes(f.role))) notes.push("실제 복용 여부와 마지막 확인 날짜를 확인해 주세요. 처방·조제만으로 현재 복용을 확정할 수 없습니다.");
      if(meds.some(f=>meds.some(g=>f!==g&&keyOf(f.key)===keyOf(g.key)&&f.role!==g.role))) notes.push("같은 약의 상태가 충돌하거나 시점이 불명확합니다.");
      if(/함께|상호작용|새약|먹어도|가능|안전/.test(q)) notes.push("개인별 병용 적합성·DUR 미평가. 두 품목의 정확한 이름, 성분과 용량을 확인하세요.");
      chosen.push(...related.filter(f=>f.role==="dose" && meds.some(m=>m.id===f.id)));
    }
    if(med || food) chosen.push(...related.filter(f=>{
      if(f.role!=="public")return false;
      const [p,other]=f.title.split(" × ");if(!other)return false;
      return (q.includes(clean(p))||meds.some(m=>m.role==="taking" && clean(p)===clean(m.key))) &&
        other.split(/\s*·\s*/).some(token=>q.includes(clean(token)));
    }));
    if(report) {
      let pool=related.filter(f=>["result","lab","opinion","specimen","plan","condition","previous","range"].includes(f.role));
      if(resultSources)pool=findingRefs(pool,resultSources);
      if(/수면/.test(q)&&!requested) pool=pool.filter(f=>/수면|잠|일지/.test(f.key+f.value));
      if(/계획/.test(q) && reviewSections(question).length===1 && !/검사|결과|확인|보고|소견/.test(q))pool=pool.filter(f=>f.role==="plan");
      if(requested) {
        const ids=new Set(book.assets.filter(a=>(a.study||study(a.title+"\n"+a.quote))===requested && subjectOf(a)===(family?"family":"self")).map(a=>a.id));
        pool=pool.filter(f=>f.study===requested || ids.has(f.about));
        if(requested==="tumor" && pool.length)notes.push("제출된 종양 검체에 대해 발행기관이 보고한 결과입니다. 유전성 여부는 별도 검사와 해석이 필요합니다.");
        if(requested==="pgx" && pool.length)notes.push("보고서에 적힌 약물유전체 결과와 설명입니다. 실제 복용약·용량 변경은 여기서 결정할 수 없습니다.");
      }
      // Resolve named catalog concepts even when this owner has no matching measurement.
      const concepts=Object.values(terms).filter(aliases=>aliases.some(a=>q.includes(clean(a))));
      if(concepts.length){
        const covered=new Set(),aliases=concepts.flat().map(clean).sort((a,b)=>b.length-a.length);
        const remainder=aliases.reduce((text,alias)=>text.replaceAll(alias," " ),q);
        for(const group of concepts){
          const rows=pool.filter(f=>sectionRules.result.roles.includes(f.role) && group.some(a=>clean(a)===clean(f.key)));
          rows.forEach(f=>covered.add(f.key));
          if(!rows.length)notes.push((group.find(a=>q.includes(clean(a)))||group[0])+" 항목의 결과를 이 범위의 기록에서 확인하지 못했습니다.");
        }
        if(!/전체|모든\s*항목|다른\s*항목/.test(question))pool=pool.filter(f=>{
          if(!sectionRules.result.roles.includes(f.role) && !["previous","range"].includes(f.role))return true;
          const key=f.key.replace(/ (참고범위|이전결과)$/,"");
          return covered.has(key) || remainder.includes(clean(key));
        });
      }
      const names=pool.filter(f=>["lab","result"].includes(f.role) && f.key.length>1 && (q.includes(clean(f.key)) || termMatch(f.key,q))).map(f=>f.key);
      if(names.length && !/계획|소견|전체/.test(q) && reviewSections(question).length<2) pool=pool.filter(f=>names.some(n=>f.key===n || f.key.startsWith(n+" ")));
      chosen.push(...pool);
      const used=new Set(pool.map(f=>f.id));
      const partial=related.filter(f=>f.role==="partial" && (used.has(f.id)||scope||requested&&f.study===requested));
      if(partial.length){chosen.push(...partial);notes.push("보고서에서 읽지 못한 부분이 있습니다. 표시한 원본 쪽을 다시 확인해 주세요.");}
      if(!pool.length) notes.push("해당 검사 결과나 당시 계획의 원문을 확인할 수 없습니다. 관련 보고서 또는 소견을 추가하세요.");
      if(/비교|차이|추세|지난/.test(q) && pool.some(f=>f.role==="lab")) {
        notes.push("날짜별 인쇄값입니다. 단위·검체·검사 조건과 기관별 참고범위를 함께 확인하세요.");
        const labs=pool.filter(f=>f.role==="lab").sort((a,b)=>a.day.localeCompare(b.day)), last=labs.at(-1);
        const previous=labs.filter(f=>f.key===last.key && f.day && last.day && f.day<last.day).at(-1);
        if(previous) {
          const parse=f=>/^(\d+(?:\.\d+)?)\s*(mg\/dL|g\/dL|mmol\/L|%|IU\/L|U\/L)$/.exec(f.value);
          const x=parse(previous),y=parse(last);
          const conditions=f=>{
            const source=book.assets.find(a=>a.id===f.id), lines=Core.passages(source);
            const values=["검체","검사 방법","검사 조건",f.key+" 참고범위"].map(label=>{
              const m=lines.map(line=>line.split(/\s*[:：]\s*/)).filter(([name])=>name===label);
              return m.length===1 && m[0].length===2 && m[0][1];
            });
            return values.every(Boolean)?JSON.stringify(values):null;
          };
          const baseline=conditions(previous);
          if(baseline && baseline===conditions(last)&&x&&y&&x[2]===y[2]&&previous.issuer===last.issuer&&!previous.disputed&&!last.disputed&&
            labs.filter(f=>f.key===last.key && [previous.day,last.day].includes(f.day)).length===2)
            notes.push(last.key+" · "+previous.day+" "+previous.value+" → "+last.day+" "+last.value+" (인쇄값 차이 "+Number((Number(y[1])-Number(x[1])).toFixed(8))+" "+y[2]+").");
          else notes.push("기관·단위·시점·검체·검사 조건·참고범위의 일치 여부를 확인할 수 없어 차이 계산을 보류했습니다.");
        }
      }
    }
    if(life && !requested && (!report || /생활|수면|실천|관찰|증상/.test(q))) {
      chosen.push(...related.filter(f=>["life","condition","plan","opinion"].includes(f.role) &&
        (!/수면/.test(q) || /수면|잠|일지/.test(f.key+f.value))));
      if(chosen.some(f=>f.role==="life")) notes.push("기록된 시점의 실천과 관찰입니다. 함께 변한 항목의 원인은 이 기록만으로 결정할 수 없습니다.");
    }
    if(!food&&!med&&!report&&!life) {
      const tokens=question.match(/[가-힣A-Za-z0-9]{2,}/g)||[];
      const matched=related.filter(f=>tokens.some(t=>f.quote.includes(t)));
      const retrieval=typeof QuestionReview!=="undefined"?QuestionReview:require("./question-review.js");
      chosen.push(...retrieval.ranked(matched.map(f=>({text:f.quote,f})),question).slice(0,6).map(r=>r.f));
    }
    const refs=[...new Set(resultSources?findingRefs(chosen,resultSources):chosen)].sort((a,b)=>a.day.localeCompare(b.day)||a.id.localeCompare(b.id)||a.line-b.line);
    if(!refs.length&&!notes.length) notes.push("이 질문에 연결할 확인된 기록을 찾지 못했습니다. 자료 종류나 항목명을 알려주세요.");
    if(refs.some(f=>f.disputed)) notes.push("서로 다른 정정본이 있습니다. 어느 판본을 적용할지 확인이 필요합니다.");
    return {refs,notes:[...new Set(notes)]};
  }
  function signature(result) {
    return JSON.stringify([result.refs.map(f=>JSON.stringify([f.root,f.role,f.subject,f.study,f.day,f.key,Core.wording(f.value),f.authority,f.disputed,
      ...(f.eventDay===undefined?[]:[f.eventDay,f.eventPlace||""])])).sort(),[...result.notes].sort()]);
  }
  function screeningHistory(book,facts=extract(book)){
    const context=typeof ReportContext!=="undefined"?ReportContext:require("./report-context.js");
    const documents=new Set(book.assets.filter(a=>a.kind==="medical"||a.kind==="public").map(a=>a.id));
    const groups=new Map();
    for(const f of facts){
      if(f.subject!=="self" || f.role!=="lab" || !documents.has(f.id))continue;
      const assay=context.assay(f.key);if(!assay)continue;
      if(!groups.has(assay.name))groups.set(assay.name,[]);
      groups.get(assay.name).push(f);
    }
    for(const rows of groups.values())rows.sort((a,b)=>(a.day||"9999").localeCompare(b.day||"9999") || a.line-b.line);
    return groups;
  }
  return {studies,captions,extract,medicines,answer,acceptedEvidence,screeningHistory,signature,study,subjectOf,setTerms,sectionRules,reviewSections,sectionIndices,reviewCandidates};
})();
if(typeof module!=="undefined")module.exports=PersonalState;
