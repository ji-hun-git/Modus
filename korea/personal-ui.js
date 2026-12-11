function personalWorkspace({el,group,button,field,options,showModal,book,commit,say,sourceDetails,addAsset,showAnswer,showLibrary,showToday}) {
  const S=PersonalState, C=HistoryCore;
  const stamp=(result)=>({...result,at:C.now()});
  async function publicEvidence(text) {
    if(!/약|복용|우유|음주|술|자몽|카페인/.test(text))return {results:[]};
    const records=S.medicines(S.extract(book()).filter(f=>f.subject==="self")).filter(f=>f.role==="taking");
    if(!records.length && !/정|캡슐/.test(text))return {results:[]};
    const response=await fetch("labels.json",{cache:"no-store"});
    if(!response.ok)throw Error("공식 설명서 조회 실패");
    const raw=await response.json(),catalog=Medicine.catalog(raw), results=[];
    const explicit=catalog.products.filter(p=>text.includes(p.name));
    const current=catalog.products.filter(p=>records.some(f=>f.key===p.name));
    const comparisons=[];
    for(const p of [...new Set([...explicit,...current])]) {
      for(const [k,t] of Object.entries(Medicine.terms))if(t.words.some(w=>text.includes(w)))comparisons.push([p,k,t.label]);
      for(const other of explicit)if(p.id!==other.id&&!comparisons.some(([s,id])=>s.id===other.id&&id===p.id))comparisons.push([p,other.id,other.name]);
    }
    for(const [p,against,label] of comparisons) {
      const match=Medicine.check(catalog,p.id,against),fingerprint=await Review.fingerprint(match);
      const old=book().assets.findLast(a=>a.labelLookup?.product===p.id&&a.labelLookup.against===against&&!C.revised(book(),a.id));
      if(old?.labelLookup.fingerprint===fingerprint)continue;
      results.push({id:C.id(),kind:"reference",issuer:"식품의약품안전처",title:p.name+" × "+label,day:catalog.retrieved.slice(0,10),created:C.now(),
        about:"",tags:[p.name],locator:"e약은요 · 품목 "+p.id,file:null,...(old?{revises:old.id}:{}),
        quote:Medicine.evidenceText(match,catalog),labelLookup:{product:p.id,against,retrieved:catalog.retrieved,fingerprint}});
    }
    const supported=[...new Set([...explicit,...current])].map(p=>p.name);
    const status=({unavailable:"갱신 실패 · 보관본 사용",snapshot:"보관본 사용",updated:"공개 자료 갱신 확인"})[raw.sync] || "갱신 상태 미확인";
    const message="식약처 e약은요 · "+status+" · 수집 "+catalog.retrieved.slice(0,10)+" · 지원 "+catalog.products.length+"품목. "+
      (comparisons.length?"대조한 품목 · "+[...new Set(comparisons.map(([p])=>p.name))].join(", "):
        supported.length?"확인한 품목 · "+supported.join(", ")+". 대조할 성분 또는 음식 표시를 확인해 주세요.":"입력한 제품을 지원 품목에서 확인하지 못했습니다.");
    return {results,message};
  }
  function pdfPage(asset,locator,label="해당 쪽 원본 열기"){
    return button(label,()=>{
      const url=URL.createObjectURL(new Blob([HistoryVault.bytes(asset.file.data)],{type:"application/pdf"}));
      const page=/PDF (\d+)쪽/.exec(locator)?.[1] || "1";
      window.open(url+"#page="+page,"_blank","noopener,noreferrer");setTimeout(()=>URL.revokeObjectURL(url),60000);
    });
  }
  function cite(f) {
    const asset=book().assets.find(a=>a.id===f.id), box=el("details");
    box.append(el("summary",f.title+" · "+(f.day||"시점 미상")+" · 발췌 "+f.line+"행"));
    box.append(el("p",f.quote,"quote"),el("p",[f.issuer,f.locator,f.authority,f.dateBasis&&[f.dateBasis,f.day].filter(Boolean).join(" ")].filter(Boolean).join(" · "),"meta"));
    if(asset?.file && /\.pdf$/i.test(asset.file.name))box.append(pdfPage(asset,f.locator));
    if(asset) box.append(sourceDetails(asset));
    return box;
  }
  function checkupSections(refs,showChange=true){
    const body=group("checkup-sections");
    for(const section of CheckupHistory.groups(book(),refs)){
      const box=group("checkup-group",el("h4",section.label));
      if(showChange && section.change)box.append(el("p",section.change,"checkup-change"));
      for(const row of section.rows){
        const {f}=row;
        const when=[row.day,row.clock,row.period,f.authority,f.authority==="확인한 문서"?f.issuer:"",f.disputed?"상충 판본":""].filter(Boolean).join(" · ");
        const entry=group("screening-entry",el("small",when),el("p",row.value),cite(f));
        if(!row.valid)entry.insertBefore(el("p",f.role==="bp"?"수축기·이완기 한 쌍과 단위를 확인해야 합니다.":"값과 단위를 확인해야 합니다.","form-note"),entry.lastElementChild);
        box.append(entry);
      }
      body.append(box);
    }
    return body;
  }
  function describe(result,question) {
    const body=group("answer-reading");
    if(result.notes[0]?.startsWith("대장검진")){
      body.append(el("p",result.notes[0],"case-status"));
      for(const note of result.notes.slice(1))body.append(el("p",note,"form-note"));
      for(const id of new Set(result.refs.map(f=>f.id))){
        const rows=result.refs.filter(f=>f.id===id),section=group("case-section",el("h4",rows[0].title));
        const basis=el("details","","case-basis");
        basis.append(el("summary","검사 건을 대조한 원문"));
        for(const f of rows){
          const target=f.role==="caseNumber"?basis:section;
          target.append(group("case-passage",el("p",f.quote),cite(f)));
        }
        if(basis.childElementCount>1)section.append(basis);
        body.append(section);
      }
      return body;
    }
    if(Endoscopy.isStatus(result.notes[0])){
      body.classList.add("endoscopy-answer");
      body.append(el("p",result.notes[0],"case-status"));
      for(const note of result.notes.slice(1))body.append(el("p",note,"form-note"));
      const sections=[["당시 내시경 소견",[]],["조직검사 원문",[]],["기록된 다음 계획",[]]];
      const sources=new Map(book().assets.map(a=>[a.id,a]));
      const identifiers=result.refs.filter(f=>f.role==="caseNumber");
      if(new Set(identifiers.map(f=>f.id)).size>1){
        const basis=el("details","","case-basis");
        basis.append(el("summary","두 문서를 연결한 근거"));
        for(const f of identifiers)basis.append(group("case-passage",el("p",f.quote),el("small",f.issuer),cite(f)));
        body.append(basis);
      }
      for(const f of result.refs){
        if(f.role==="caseNumber")continue;
        const index=f.role==="plan"?2:Endoscopy.kind(sources.get(f.id).quote)==="pathology"?1:0;
        sections[index][1].push(f);
      }
      for(const [label,refs] of sections){
        if(!refs.length)continue;
        const section=group("case-section",el("h4",label));
        for(const f of refs)section.append(group("case-passage",el("p",f.role==="excerpt"||f.role==="specimen"?f.quote:f.value),cite(f)));
        body.append(section);
      }
      if(!sections[2][1].length && result.refs.length)body.append(el("p","이 검사 건에서 확인한 후속 계획 문구는 없습니다.","form-note"));
      return body;
    }
    if(CheckupHistory.requested(question) && !/가족|어머니|아버지|자녀|부모/.test(question)){
      for(const note of result.notes)body.append(el("p",note));
      for(const f of result.refs.filter(f=>f.role==="screeningDate"))body.append(cite(f));
      const groups=result.refs.filter(f=>CheckupHistory.category(f));
      const dateKnown=f=>(f.eventDay??CheckupHistory.occurrence(book().assets.find(a=>a.id===f.id)))!=="";
      body.append(checkupSections(result.refs.filter(f=>!CheckupHistory.category(f)||dateKnown(f)),!result.notes.some(n=>n.startsWith("원문 일부 표시"))));
      const undated=groups.filter(f=>!dateKnown(f));
      if(undated.length){
        const extra=el("details");
        extra.append(el("summary","시점 미상 · 기간 비교에서 보류한 원문 "+undated.length+"건"),checkupSections(undated));
        body.append(extra);
      }
      if(result.refs.some(f=>f.role==="screeningDate") && result.refs.every(f=>f.role==="screeningDate") && !result.notes.some(n=>n.includes("서로 다르게")))
        body.append(el("p","이 기간에 연결할 측정·복약·수면 기록이 없습니다.","form-note"));
      return body;
    }
    const sections=S.reviewSections(question);
    const roles=new Set(sections.flatMap(key=>S.sectionRules[key].roles));
    const prioritize=sections.length>1 && result.refs.some(f=>roles.has(f.role));
    const extra=[],sourceHeads=[];
    let source;
    for(const f of result.refs) {
      if(source?.id!==f.id){
        source={id:f.id,heading:el("h4",f.title,"reading-source"),visible:false};
        sourceHeads.push(source);body.append(source.heading);
      }
      const caption=[S.captions[f.role] || "기록",S.studies[f.study],f.authority==="본인 기록"?"본인 기록":""].filter(Boolean).join(" · ");
      const row=group("item",el("small",caption+" · "+(f.day||"시점 미상")+(f.disputed?" · 상충 판본":"")),
        el("p",f.quote),cite(f));
      // Only fold supporting consultation prose, never another measured result.
      const qualified=/미확인|불명|보류|제한|불가|주의|위험|의심|상충|않|못|없|제외|금기/.test(f.quote);
      row.hidden=prioritize && f.role==="opinion" && !roles.has("opinion") && !f.disputed && !qualified;
      if(row.hidden)extra.push(row);else source.visible=true;
      body.append(row);
    }
    if(extra.length){
      const hiddenHeads=sourceHeads.filter(s=>!s.visible).map(s=>s.heading);
      hiddenHeads.forEach(h=>h.hidden=true);
      const label="그 밖의 원문 "+extra.length+"행";
      const toggle=button(label+" 펼치기",()=>{
        const expand=toggle.getAttribute("aria-expanded")==="false";
        for(const node of [...extra,...hiddenHeads])node.hidden=!expand;
        toggle.setAttribute("aria-expanded",String(expand));toggle.textContent=label+(expand?" 접기":" 펼치기");
      },"link-button");
      toggle.setAttribute("aria-expanded","false");body.append(toggle);
    }
    for(const note of result.notes) body.append(el("p",note,"form-note"));
    return body;
  }
  function ask(initialScope="",initialQuestion="") {
    showModal("내 기록에 물어보기","기록에서 답 찾기",root=>{
      const question=field(root,"무엇이 궁금한가요?","question","textarea",initialQuestion,true,500);
      question.placeholder="검사 결과는 어땠고, 상담에서 무엇을 하기로 했지?";
      const select=options(field(root,"찾아볼 자료","scope","select"),[["","관련된 내 기록 전체"],
        ...book().assets.filter(a=>!C.revised(book(),a.id)).map(a=>[a.id,a.title])]);
      if([...select.options].some(o=>o.value===initialScope))select.value=initialScope;
      root.append(el("p","검사를 선택하면 그 검사에 연결한 상담 메모도 함께 찾습니다.","form-note"));
    },async data=>{
      const text=data.get("question").trim(),scope=data.get("scope");
      const id=C.id();
      let evidence={results:[]},unavailable=false;
      try{evidence=await publicEvidence(text);}catch{unavailable=true;}
      commit(b=>{
        b.assets.push(...evidence.results);
        const result=S.answer(b,text,scope);
        if(result.refs.length>500) throw Error("자료 범위가 넓습니다. 검사나 항목을 지정해 주세요.");
        (b.answers??=[]).push({id,text,scope,versions:[stamp(result)],publicFailure:unavailable,publicStatus:evidence.message||""});
      });
      showAnswer(id);
      say("질문 당시의 기록과 설명을 보관했습니다.");
    });
  }
  function action(q,initialPlan=null) {
    const v=q.versions.at(-1), plans=v.refs.filter(f=>f.role==="plan" && f.authority==="확인한 문서");
    showModal("다음 행동 정하기","행동 저장",root=>{
      const origin=options(field(root,"행동의 출처","owner","select"),[["","내가 선택한 실천"],...plans.map((f,i)=>[String(i),f.title+" · "+f.value])]);
      const text=field(root,"무엇을 하기로 했나요?","action","textarea","",true,500);
      origin.onchange=()=>{text.readOnly=origin.value!=="";text.value=text.readOnly?plans[Number(origin.value)].value:"";};
      if(initialPlan){
        const index=plans.findIndex(f=>f.id===initialPlan.id && f.line===initialPlan.line && f.value===initialPlan.value);
        if(index<0)throw Error("현재 원문에서 이 계획을 다시 확인하세요.");
        origin.value=String(index);origin.onchange();
      }
      field(root,"언제까지 또는 어떤 조건에서","when","text","",false,180);
    },data=>{
      commit(b=>{
        if(initialPlan && !b.answers?.some(row=>row.id===q.id))(b.answers??=[]).push(q);
        const selected=data.get("owner")===""?null:plans[Number(data.get("owner"))];
        const source=b.assets.find(a=>a.id===selected?.id);
        const owner=selected?(source.kind==="opinion" || /의료진/.test(selected.key)?"의료진 기록":"기관 문서"):"내가 선택";
        (b.actions??=[]).push({id:C.id(),answer:q.id,version:q.versions.length-1,text:selected?selected.value:data.get("action").trim(),
          owner,...(selected?{planRef:{root:selected.root,line:selected.line}}:{}),
          when:data.get("when").trim(),state:"open",created:C.now(),followups:[]});
      });
      if(!initialPlan)showAnswer(q.id);
      say("다음 행동을 기록했습니다. 오늘에서 다시 볼 수 있습니다.");
    });
  }
  function follow(a) {
    showModal("실천과 관찰 남기기","후속 기록 저장",root=>{
      field(root,"관찰한 날짜","day","date",new Date().toLocaleDateString("sv-SE"),true);
      field(root,"무엇을 했고 무엇을 관찰했나요?","outcome","textarea","",true,480);
      options(field(root,"행동 상태","state","select"),[["open","진행 중"],["done","완료"]]);
    },data=>commit(b=>{
      const plan=b.actions.find(p=>p.id===a.id),id=C.id();
      b.assets.push({id,kind:"self",subject:"self",title:a.text.slice(0,130)+" · 후속 기록",day:data.get("day"),issuer:"직접 기록",
        created:C.now(),quote:"후속 기록: "+data.get("outcome").trim(),locator:"실천 기록",tags:[],about:"",file:null});
      plan.followups.push(id);plan.state=data.get("state");
    }));
  }
  function change(old,next) {
    const key=f=>S.signature({refs:[f],notes:[]});
    const before=new Set(old.refs.map(key)), after=new Set(next.refs.map(key));
    const pair=group("amendment-compare");
    function side(title,result,other,otherNotes){
      const panel=group("revision-side",el("strong",title));
      for(const f of result.refs.filter(f=>!other.has(key(f))))panel.append(el("p",f.quote),el("small",[f.title,f.locator,"발췌 "+f.line+"행"].filter(Boolean).join(" · ")));
      for(const note of result.notes.filter(text=>!otherNotes.includes(text)))panel.append(el("p",note));
      if(panel.childElementCount===1)panel.append(el("p","이쪽 판본에는 대응하는 문구가 없습니다."));
      pair.append(panel);
    }
    side("이전 원문",old,after,next.notes);side("현재 원문",next,before,old.notes);
    return pair;
  }
  function actionCard(a) {
    const q=book().answers.find(s=>s.id===a.answer),base=q.versions[a.version];
    // A plan explicitly adopted from an older, broader answer keeps its own source dependency.
    const next=S.answer(book(),q.text,q.scope,!!a.planRef);
    const card=group("item",el("h3",a.text),el("p",[a.owner,a.when,a.state==="done"?"완료":"진행 중"].filter(Boolean).join(" · ")),
      el("small","연결한 질문 · "+q.text));
    card.id="action-"+a.id;card.tabIndex=-1;
    const prior=a.planRef?base.refs.find(f=>f.root===a.planRef.root && f.line===a.planRef.line && f.role==="plan"):null;
    const candidates=prior?next.refs.filter(f=>f.root===prior.root && f.key===prior.key && f.role==="plan"):[];
    const same=candidates.filter(f=>f.value===prior?.value);
    const projected=same.length===1 && !same[0].disputed?same:candidates;
    const before=prior?{refs:[prior],notes:[]}:S.acceptedEvidence(book(),q,base),after=prior?{refs:projected,notes:[]}:next;
    if(S.signature(before)!==S.signature(after)){
      card.classList.add("action-review");
      card.append(el("p","행동 근거 다시 확인","report-result"),change(before,after));
      const choose=(ref)=>{
        commit(b=>{
          const s=b.answers.find(s=>s.id===q.id);
          const last=s.versions.at(-1);
          const containsPlan=!ref || last.refs.some(f=>f.id===ref.id && f.line===ref.line && f.value===ref.value && f.role==="plan");
          if(!containsPlan || S.signature(last)!==S.signature(next))s.versions.push(stamp(next));
          const item=b.actions.find(p=>p.id===a.id);
          if(ref){item.text=ref.value;item.planRef={root:ref.root,line:ref.line};}
          item.version=s.versions.length-1;
        });
        document.getElementById("action-"+a.id)?.focus();
        say(ref?"새 계획을 채택했습니다.":"행동의 근거를 확인했습니다.");
      };
      if(!prior)card.append(button("현재 근거로 행동 다시 확인",()=>choose(null)));
      else {
        if(candidates.some(f=>!f.disputed))card.append(el("p","계획을 채택하면 이 행동에 새 문구를 적용하고 연결된 질문의 현재 설명도 보관합니다.","form-note"));
        if(!candidates.length)card.append(el("p","이전 계획을 뒷받침하는 문구가 현재 판본에 없습니다. 후속 기록에 확인 결과를 남겨 주세요."));
        for(const f of candidates.filter(f=>!f.disputed))card.append(button("기록된 계획 채택 · "+f.value,()=>choose(f)));
      }
    }
    for(const id of a.followups){const f=book().assets.find(s=>s.id===id);card.append(el("p",f.day+" · "+f.quote),sourceDetails(f));}
    card.append(group("row-actions",button("실천과 관찰 남기기",()=>follow(a)),button("연결한 질문 열기",()=>showAnswer(q.id),"link-button")));return card;
  }
  function answerCard(q,onToday=false) {
    const old=S.acceptedEvidence(book(),q),current=S.answer(book(),q.text,q.scope),signature=S.signature(current),different=signature!==S.signature(old);
    const heading=el("h3",q.text);heading.id="answer-"+q.id;heading.tabIndex=-1;
    const card=group("block",heading);
    if(current.refs.length)card.append(el("p","근거 자료 "+new Set(current.refs.map(f=>f.id)).size+"건 · 원문 "+current.refs.length+"행","meta"));
    const actions=(book().actions||[]).filter(a=>a.answer===q.id);
    if(actions.length && !onToday){
      const saved=group("saved-action",el("strong","저장한 다음 행동"));
      for(const a of actions)saved.append(el("p",a.text+(a.when?" · "+a.when:"")));
      saved.append(button("오늘에서 보기",showToday,"link-button"));card.append(saved);
    }
    if(q.publicStatus)card.append(el("p",q.publicStatus,"meta"));
    if(q.publicFailure)card.append(el("p","당시 공식 설명서를 읽지 못했습니다. 보관한 개인 자료로 조회했습니다.","form-note"));
    if(/약|복용|우유|자몽|음주|카페인/.test(q.text)) card.append(button("공개 설명서 다시 확인",async()=>{
      try{const evidence=await publicEvidence(q.text);commit(b=>{b.assets.push(...evidence.results);const s=b.answers.find(s=>s.id===q.id);s.publicFailure=false;s.publicStatus=evidence.message||"";});say(evidence.message||"대조할 개인 약 정보가 없습니다.");}
      catch{say("공개 자료 확인 실패. 이전 설명과 출처를 유지했습니다.");}
    }));
    if(different) {
      card.append(el("p","새 기록으로 설명이 달라졌습니다.","report-result"),change(old,current));
      if(q.seen!==signature) card.append(button("변화 확인",()=>commit(b=>{b.answers.find(s=>s.id===q.id).seen=signature;})));
      card.append(button("현재 설명 채택",()=>{
        commit(b=>{const s=b.answers.find(s=>s.id===q.id);s.versions.push(stamp(current));delete s.seen;});
        const focus=onToday?(document.querySelector(".amendment-review > h2")||document.getElementById("deskTitle")):document.getElementById("answer-"+q.id);
        if(focus){focus.tabIndex=-1;focus.focus();}
        say("현재 설명을 채택했습니다.");
      }));
      if(onToday){card.append(button("질문과 원문 열기",()=>showAnswer(q.id),"link-button"));return card;}
    }
    card.append(describe(current,q.text));
    const history=el("details");history.append(el("summary","질문 당시 설명과 채택 이력"));
    for(const v of q.versions)history.append(el("p",v.at.slice(0,10)),describe(v,q.text));
    card.append(history);
    if(!different) card.append(button("다음 행동 정하기",()=>action(q),"primary"));
    if(current.refs.length) {
      const result=el("p");result.setAttribute("role","status");
      const opt=el("details"),sections=S.reviewSections(q.text),eligible=S.reviewCandidates(current.refs,q.text,sections);
      const extra=el("details"),quotes=group("model-citations");
      extra.append(el("summary","더 많은 원문에서 선택"));
      opt.append(el("summary","로컬 모델로 원문 검토"),el("p","이 기기의 모델에 보낼 원문을 선택하세요. 한 번에 12행까지 검토합니다."));
      const selections=eligible.map((f,i)=>{
        const label=el("label","","check"),input=el("input");input.type="checkbox";input.checked=i<12;
        input.onchange=()=>{quotes.replaceChildren();result.textContent="";};
        const description=el("span");description.append(el("span",f.quote,"review-line"),document.createElement("br"),el("small",f.title+" · "+f.locator+" · "+f.line+"행","review-source"));
        label.append(input,description);(i<12?opt:extra).append(label);return input;
      });
      if(eligible.length>12)opt.append(extra);
      const run=button("선택한 근거를 로컬 모델로 검토",async()=>{
        const refs=eligible.filter((_,i)=>selections[i].checked);
        quotes.replaceChildren();
        if(!refs.length){result.textContent="검토할 원문을 한 행 이상 선택하세요.";return;}
        if(refs.length>12){result.textContent="한 번에 12행까지 선택할 수 있습니다.";return;}
        const packet={question:q.text,lines:refs.map(f=>f.quote)};
        if(sections.length>=2)packet.sections=S.sectionIndices(refs,sections,q.text,current.refs);
        run.disabled=true;result.textContent="이 기기에서 근거를 확인하고 있습니다.";
        selections.forEach(input=>input.disabled=true);
        try{
          const r=await Device.request("/personal-evidence",{method:"POST",headers:{"Content-Type":"application/json"},
            body:JSON.stringify(packet)});
          if(r.status===429){result.textContent="다른 로컬 판독이 진행 중입니다. 잠시 후 다시 검토하세요.";return;}
          if(!r.ok)throw Error();
          const d=await r.json();
          result.textContent=d.model?d.model+" · 선택한 원문 "+d.indices.length+"행":"연결할 후보가 없어 모델을 호출하지 않았습니다.";
          const choices=d.sections||{all:d.indices};
          for(const [key,ids] of Object.entries(choices)){
            const section=group("model-section");
            if(key!=="all")section.append(el("strong",S.sectionRules[key].label));
            for(const i of ids)section.append(el("p",refs[i].quote),cite(refs[i]));
            if(!ids.length){
              const hasCandidate=key==="all" || packet.sections[key].length>0;
              const inRecords=key==="all" || S.sectionIndices(current.refs,[key],q.text)[key].length>0;
              section.append(el("p",hasCandidate?"모델이 직접 답하는 원문을 고르지 못했습니다.":
                inRecords?"이번에 선택한 원문에 이 항목의 후보가 없습니다.":"조회한 기록에서 이 항목의 근거를 찾지 못했습니다."));
            }
            quotes.append(section);
          }
        }catch{result.textContent="로컬 모델 검토 실패. 위에는 개인 기록에서 조회한 원문이 표시됩니다.";}
        finally{run.disabled=false;selections.forEach(input=>input.disabled=false);}
      });
      if(eligible.length)opt.append(run,result,quotes);
      else opt.append(el("p","한 행이 600자를 넘습니다. 짧은 원문 발췌를 추가하세요."));
      card.append(opt);
    }
    return card;
  }
  function questions() {
    const body=group("personal-stream",button("질문하기",()=>ask(),"primary"));
    if(!book().answers?.length) body.append(el("p","검사에서 확인된 내용과 당시 후속 계획을 함께 물어보세요."));
    for(const q of [...(book().answers||[])].reverse())body.append(answerCard(q));
    return body;
  }
  function recordDay() {
    showModal("측정·생활 기록하기","내 기록 저장",root=>{
      const meta=group("intake-meta");root.append(meta);
      field(meta,"기록한 날짜 (모르면 비워 두기)","eventDay","date");
      field(meta,"측정 시각 (선택)","clock","time");
      const measures=group("intake-group",el("h3","측정값"));root.append(measures);
      options(field(measures,"측정한 곳","place","select"),[["","장소 선택"],["집","집"],["검진기관","검진기관·병원"],["장소 미상","장소 미상"]]);
      const pairs=group("intake-meta");measures.append(pairs);
      for(const [name,label,step] of [["sys","수축기 혈압 (mmHg)","1"],["dia","이완기 혈압 (mmHg)","1"],["weight","체중 (kg)","0.01"],["waist","허리둘레 (cm)","0.01"]]){
        const n=field(pairs,label,name,"number");n.min=step;n.step=step;
      }
      const diary=group("intake-group",el("h3","복약과 수면"));root.append(diary);
      options(field(diary,"복약 기록 종류","medRole","select"),[["","선택"],...["복용 시작","현재 복용약","복용 중단","처방약"].map(s=>[s,s])]);
      field(diary,"약 이름","drug","text","",false,60);
      field(diary,"그날의 수면 기록","sleep","textarea","",false,450);
      root.append(el("p","확인한 항목만 적으세요. 이 화면에서 옮겨 적은 값은 본인 기록으로 보관합니다.","form-note"));
    },data=>{
      const get=k=>String(data.get(k)||"").trim();
      const [day,clock,place,sys,dia,weight,waist,med,drug,sleep]=["eventDay","clock","place","sys","dia","weight","waist","medRole","drug","sleep"].map(get);
      const measurements=!!(sys||dia||weight||waist);
      if(measurements&&!place)throw Error("측정한 곳을 선택하세요. 모르면 장소 미상을 선택할 수 있습니다.");
      if(!measurements && clock)throw Error("측정 시각을 남기려면 측정값도 입력하세요.");
      if(!!med!==!!drug)throw Error("복약 기록 종류와 약 이름을 함께 적어 주세요.");
      if(!measurements && !med && !sleep)throw Error("남길 측정값이나 복약·수면 기록을 입력하세요.");
      const lines=[],time=clock?" ("+clock+")":"";
      if(day)lines.push("기록일: "+day);
      if(sys||dia)lines.push(place+" 혈압: "+(sys||"미기록")+"/"+(dia||"미기록")+" mmHg"+time);
      if(weight)lines.push(place+" 체중: "+weight+" kg"+time);
      if(waist)lines.push(place+" 허리둘레: "+waist+" cm"+time);
      if(med)lines.push(med+": "+drug);
      if(sleep)lines.push("수면 기록: "+sleep.replace(/\s*\r?\n\s*/g," "));
      const title=[day,measurements?place+" 측정":null,med?"복약":null,sleep?"수면":null].filter(Boolean).join(" · ");
      commit(b=>b.assets.push({id:C.id(),kind:"self",subject:"self",title,issuer:"직접 기록",day,created:C.now(),
        quote:lines.join("\n"),locator:"직접 입력한 기록",tags:[],about:"",file:null}));
      say("측정·생활 기록을 저장했습니다.");
    });
  }
  function colonSources(node,facts,label){
    const source=group("revision-side",el("small",label),el("h4",node.a.title));
    if(node.generic)source.append(el("p","이 병리 원문에는 대장이라는 표기가 확인되지 않습니다. 선행 검사와 관련된 자료인지 직접 확인하세요.","form-note"));
    const rows=facts.filter(f=>f.id===node.a.id && ["caseNumber","specimen","opinion","result","histology","plan"].includes(f.role));
    for(const f of rows)source.append(el("p",f.quote));
    if(rows.length)source.append(cite(rows[0]));
    source.append(sourceDetails(node.a));
    return source;
  }
  function reviewColon(child,edge,facts){
    if(child.generic)facts=S.extract(book(),book(),true).filter(f=>f.subject==="self");
    showModal("두 원문 대조","연결 선택 저장",root=>{
      root.append(el("p","두 결과지에서 의뢰기관, 검사번호, 검체와 날짜를 확인하세요. 판단하기 어려우면 따로 보관할 수 있습니다.","form-note"));
      const select=options(field(root,"선행 검사 원문","parent","select"),[
        ["","선택하세요"],...edge.candidates.map(c=>[c.parent.a.id,c.parent.a.title+" · "+(c.parent.day||c.parent.a.issuer)]),
        ["hold","연결 보류 · 따로 보관"]]);
      select.required=true;
      const comparison=group("amendment-compare colon-comparison");
      const draw=()=>{
        const pair=edge.candidates.find(c=>c.parent.a.id===select.value);
        comparison.replaceChildren();
        if(pair)comparison.append(colonSources(pair.parent,facts,"선행 검사 원문"));
        comparison.append(colonSources(child,facts,"연결을 검토할 원문"));
      };
      select.value=edge.parent || (edge.held?"hold":"");
      select.addEventListener("change",draw);draw();root.append(comparison);
    },data=>{
      const id=data.get("parent");
      if(!id)throw Error("대조할 선행 원문이나 연결 보류를 선택하세요.");
      commit(b=>Colorectal.choose(b,child.a.id,id==="hold"?"":id));
      say(id==="hold"?"두 자료를 따로 보관했습니다.":"내가 확인한 연결을 보관했습니다.");
    });
  }
  let selectedScreening="";
  function colonHealth(episodes){
    const b=book(),facts=S.extract(b,b,true).filter(f=>f.subject==="self");
    return screeningCards({book:b,episodes,facts,el,group,button,sourceDetails,cite,pdfPage,showToday,
      selected:selectedScreening,onSelect:id=>{selectedScreening=id;},
      review:(node,edge)=>reviewColon(node,edge,facts),ask,add:()=>addAsset(),
      savePlan:(scope,plan)=>{
        const result=S.answer(b,Colorectal.question,scope);
        const q=b.answers?.find(a=>a.scope===scope && a.text===Colorectal.question &&
          S.signature(a.versions.at(-1))===S.signature(result)) ||
          {id:C.id(),text:Colorectal.question,scope,versions:[stamp(result)]};
        action(q,plan);
      }});
  }
  function highwayReview(){
    let ready=false,rows=[];
    showModal("건강정보 고속도로 수신 검토","검토한 기록 저장",root=>{
      const status=el("p","합성 응답을 읽는 중입니다.","form-note");
      status.setAttribute("role","status");root.append(status);
      MyHealthWay.receive().then(list=>{
        if(!status.isConnected)return;
        rows=list;const facts=S.extract(book());
        status.textContent="합성 응답 "+rows.length+"건을 받았습니다. 내 공간에 저장할 기록을 확인하세요.";
        for(const [i,row] of rows.entries()){
          const result=MyHealthWay.inspect(book(),row);
          const state={received:"이미 받은 기록",changed:"수신 원문 변경 · 보류",duplicate:"기존 PDF와 일치",review:"같은 기록인지 확인",new:"새 기록"}[result.state];
          const card=group("receive-row",el("small",state,"receipt-status"),el("h3",Colorectal.names[row.form.stage]),
            el("p",row.issuer+" · "+row.form.day+" "+row.day+(row.issued?" · 발행일 "+row.issued:"")),el("p",row.result||"결과 문구 없음","receipt-result"));
          const original=el("details","","fhir-original");
          original.append(el("summary","수신 원문 보기"),el("pre",JSON.stringify(row.raw,null,2)));card.append(original);
          const choices=[];
          for(const hit of result.candidates||[]){
            const doc=hit.asset;
            const comparison=el("details","","pdf-comparison");comparison.append(el("summary","보관한 PDF 대조 · "+doc.title),el("p",doc.quote,"quote"));
            const fact=facts.find(f=>f.id===doc.id);
            if(fact)comparison.append(cite(fact));
            comparison.append(sourceDetails(doc));card.append(comparison);
            if(!hit.conflict)choices.push([doc.id,"같은 기록 · "+doc.title]);
            else card.append(el("p","원문에 서로 다른 값이 있습니다. 별도 기록으로 보관하거나 보류하세요.","form-note"));
          }
          if(result.state==="received" || result.state==="changed"){
            card.append(el("p",result.asset.title+(result.state==="changed"?" · 이전 판본 보존":" · 다시 저장할 필요 없음")));
          }else{
            const select=options(field(card,"보관 방법","choice"+i,"select"),[
              ...choices,...(result.state==="duplicate"?[]:[["new","별도 기록으로 보관"]]),["hold","지금은 보류"]]);
            select.value=result.state==="duplicate"?choices[0][0]:result.state==="new"?"new":"hold";
          }
          root.append(card);
        }
        ready=true;
      }).catch(()=>{if(status.isConnected)status.textContent="합성 응답을 확인할 수 없습니다. 닫고 다시 시도하세요.";});
    },data=>{
      if(!ready)throw Error("수신한 기록을 확인한 뒤 저장하세요.");
      const counts={};
      commit(b=>{for(const [i,r] of rows.entries()){
        const outcome=MyHealthWay.save(b,r.raw,data.get("choice"+i)||"hold");
        counts[outcome]=(counts[outcome]||0)+1;
      }});
      say(Object.entries(counts).map(([key,count])=>key+" "+count+"건").join(" · "));
    });
  }
  function healthFront(latest){
    const heading=el("h2",latest?latest.title:"첫 검사 기록을 보관하세요");
    const ledger=group("health-ledger",el("small",latest?"최근 검사 기록":"검사 기록"),heading,
      el("p",latest?[latest.issuer,latest.day && (latest.sourceDates?.issued===latest.day?"발행일 ":"기록일 ")+latest.day].filter(Boolean).join(" · "):"결과지 한 장에서 시작해 상담 소견과 다음 검사를 이어 보세요."),
      group("row-actions",button("기록 추가",()=>addAsset(),"primary"),button("측정·생활 기록하기",recordDay)));
    if(latest)ledger.append(sourceDetails(latest));
    const channel=group("health-channel",el("small","승인 전 · 합성 데이터"),el("h2","건강정보 고속도로"),
      el("p","분변검사·내시경·병리 기록을 받아 보관한 PDF와 대조합니다."),button("합성 응답 받아보기",highwayReview));
    const snow=el("span","@%@@%%#%\n%#%#%#**\n#*#***++\n**+*++==\n+==-=--:\n--::-:..\n:.. .  .","channel-snow");
    snow.setAttribute("aria-hidden","true");channel.append(snow);
    return group("health-front",ledger,channel);
  }
  function health() {
    const assets=book().assets.filter(a=>["medical","public","dna"].includes(a.kind) && S.subjectOf(a)==="self" && !C.revised(book(),a.id));
    const latest=assets.sort((a,b)=>b.day.localeCompare(a.day)||b.created.localeCompare(a.created))[0];
    const body=group("personal-stream health-workspace");
    const all=S.extract(book()).filter(f=>f.subject==="self");
    const episodes=Colorectal.episodes(book()),colonIds=new Set();
    if(episodes.cases.length){
      for(const episode of episodes.cases)for(const n of [...episode.members,...episode.review])colonIds.add(n.a.id);
      const tools=group("folio-tools",button("측정·생활 기록하기",recordDay),button("건강정보 고속도로 합성 수신",highwayReview));
      body.append(colonHealth(episodes),tools);
      if(latest && !colonIds.has(latest.id))body.append(group("block",el("h3","최근 검사 기록"),el("p",latest.title),sourceDetails(latest)));
    }else body.append(healthFront(latest));
    const exams=Endoscopy.active(book()).filter(a=>Endoscopy.kind(a.quote)==="exam");
    if(exams.length){
      const section=el("section","","block endoscopy-cases");
      section.setAttribute("aria-label","위내시경 검사 기록");
      section.append(el("h2","위내시경 검사 기록"));
      for(const exam of exams){
        const result=Endoscopy.answer(book(),all,Endoscopy.question,exam.id);
        const day=Endoscopy.values(exam.quote,["검사일","시행일","내시경검사일"]);
        const id=Endoscopy.number(exam.quote,"exam");
        const row=group("case-index",el("h3",exam.title),el("p",[exam.issuer,day.length===1?"검사일 "+day[0]:"",id?"검사번호 "+id:""].filter(Boolean).join(" · "),"meta"),
          el("p",result.notes[0],"case-status"),button("이 검사에 물어보기",()=>ask(exam.id,Endoscopy.question)));
        section.append(row);
      }
      body.append(section);
    }
    const diary=group("block",el("h3","검진 이후의 기록"),button(CheckupHistory.question,()=>ask("",CheckupHistory.question)));
    const measurements=all.filter(f=>["bp","weight","waist"].includes(f.role));
    if(measurements.length){
      const records=el("details");records.append(el("summary","혈압·체중·허리둘레 원문 보기"),checkupSections(measurements));diary.append(records);
    }else diary.append(el("p","검진일이 적힌 결과지를 보관하고, 집에서 잰 값과 복약·수면 기록을 이어 적어 보세요.","form-note"));
    body.append(diary);
    const series=S.screeningHistory(book(),all), shown=new Set();
    const ranges=new Map(all.filter(f=>f.role==="range").map(f=>[f.id+"/"+f.line,f]));
    const history=group("block screening-history",el("h3","검진 수치 모아보기"));
    if(!series.size)history.append(el("p","검진표에서 확인한 공복혈당·혈색소·지질·간기능·크레아티닌 수치가 검사 항목별로 모입니다.","muted"));
    for(const [label,rows] of series){
      const list=el("details");
      list.append(el("summary",label+" · 결과 "+rows.length+"건"));
      for(const f of rows){
        shown.add(f);
        const item=group("screening-entry",el("small",(f.day||"시점 미상")+(f.day?" · "+f.dateBasis:"")),
          el("strong",f.value),el("p",f.issuer+(f.disputed?" · 상충 판본":"")),cite(f));
        const range=ranges.get(f.id+"/"+(f.line+1));
        if(range?.key===f.key+" 참고범위" && range.locator===f.locator)
          item.insertBefore(el("p","문서 참고범위 · "+range.value,"meta"),item.lastElementChild);
        list.append(item);
      }
      history.append(list);
    }
    if(series.size)body.append(history);
    const groups=[["복약 상태",S.medicines(all),"복용 여부 미확인"],["알레르기·식이 기록",all.filter(f=>["allergy","restriction"].includes(f.role)),"알레르기 확인 기록 없음"],
      ["검사와 당시 소견",all.filter(f=>!colonIds.has(f.id)&&!shown.has(f)&&["result","lab","opinion","specimen"].includes(f.role)),series.size?"그 밖에 확인한 검사·소견 기록 없음":"확인한 검사 기록 없음"],
      ["계획·생활·증상",all.filter(f=>!colonIds.has(f.id)&&["plan","life","condition"].includes(f.role)),"확인한 계획이나 관찰 없음"]];
    const unknown=el("details","","health-unknown");unknown.append(el("summary","아직 확인하지 않은 항목"));
    for(const [title,refs,empty] of groups) {
      const box=group("block",el("h3",title));
      if(!refs.length){
        if(!colonIds.size || !["검사와 당시 소견","계획·생활·증상"].includes(title))unknown.append(el("p",title+" · "+empty));
        continue;
      }
      for(const f of [...refs].sort((a,b)=>b.day.localeCompare(a.day)))box.append(el("p",S.captions[f.role]+" · "+f.value),cite(f));
      body.append(box);
    }
    if(unknown.childElementCount>1)body.append(unknown);
    return body;
  }
  function tasks() {
    const body=group("personal-stream");
    const pending=el("section","","amendment-review");
    pending.setAttribute("aria-label","정정 후 다시 확인할 내용");
    const saved=[];
    for(const a of [...(book().actions||[])].reverse()){
      const row=actionCard(a);
      if(row.classList.contains("action-review"))pending.append(row);
      else saved.push(row);
    }
    for(const q of book().answers||[]) {const next=S.answer(book(),q.text,q.scope),s=S.signature(next);
      if(s!==S.signature(S.acceptedEvidence(book(),q))&&s!==q.seen)pending.append(answerCard(q,true));}
    if(pending.children.length){pending.prepend(el("h2","다시 확인할 내용"));body.append(pending);}
    if(saved.length)body.append(el("h2","저장한 다음 행동"),...saved);
    if(!body.children.length && !book().topics.length) {
      const latest=book().answers?.at(-1);
      body.append(group("item",el("h2","다음에 할 일"),
        el("p",latest?"보관한 질문을 열어 다음 행동을 정하세요.":"보관한 자료에서 궁금한 점을 물어보세요."),
        latest?button("최근 질문 열기",()=>showAnswer(latest.id)):button("내 기록에 질문하기",()=>ask())));
    }
    return body;
  }
  function recent() {
    const index=group("resume-index",el("h2","최근 자료"));
    for(const a of [...book().assets].reverse().slice(0,3))index.append(group("resume-row",el("small",C.kinds[a.kind]),el("strong",a.title),sourceDetails(a)));
    if(!book().assets.length)index.append(el("p","아직 보관한 자료가 없습니다.","muted"));
    index.append(button("자료함 열기",showLibrary,"link-button"));
    return index;
  }
  return {ask,questions,health,tasks,recent,highwayReview};
}
