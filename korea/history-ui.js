(() => {
  "use strict";
  const core = HistoryCore, vault = HistoryVault;
  const $ = id => document.getElementById(id);
  let personal = core.empty(), sample = null, inSample = false, changed = false;
  let view = "today", selected = "", search = "", modalSubmit = null, closeResources = null;
  let focusAfterSave = null;
  const book = () => inSample ? sample : personal;
  let writes=Promise.resolve(), storageError="", sequence=0;
  function persist() {
    const seq=++sequence, snapshot=personal;
    changed=true;
    writes=writes.then(async()=>{
      if(seq!==sequence)return;
      try{await Device.save(snapshot);if(seq===sequence){changed=false;storageError="";}}
      catch(err){storageError=err.message;changed=true;}
      storageStatus();
    });
  }
  function storageStatus() {
    $("savedState").textContent=inSample?"합성 자료로 체험 중":storageError?"기기 저장 실패":changed?"기기에 저장 중":Device.profile+" · 기기에 저장됨";
    $("storageHint").textContent=inSample?"예시와 내 기록은 따로 보관됩니다.":storageError || "다음에 공간 이름과 암호로 다시 열 수 있습니다. 암호화 파일은 별도 백업입니다.";
    $("retrySave").hidden=inSample||!storageError;
    $("saveAttention").hidden=inSample||!Device.profile||!storageError;
  }
  const current = () => book().topics.find(t => t.id === selected);
  const lookup = id => book().assets.find(a => a.id === id);
  const usesByBook = new WeakMap();
  let publicCatalog, publicUntil=0;
  function catalogForReport() {
    if (!publicCatalog || Date.now()>=publicUntil) {
      publicUntil=Date.now()+60000;
      publicCatalog=fetch("test-catalog.json",{credentials:"omit",referrerPolicy:"no-referrer",cache:"no-store"})
        .then(r => { if (!r.ok) throw Error(); return r.json(); })
        .then(async catalog=>{
          // Earlier 8046 servers serve the same verified CSV digest without the cancer rows.
          if(catalog.nhis && !Array.isArray(catalog.nhis.colorectalRows)){
            const response=await fetch("catalog-snapshot.json",{credentials:"omit",referrerPolicy:"no-referrer"}).catch(()=>null);
            const snapshot=response?.ok?await response.json():null;
            if(snapshot?.nhis?.sha256===catalog.nhis.sha256 && snapshot.nhis.edition===catalog.nhis.edition)
              catalog.nhis.colorectalRows=snapshot.nhis.colorectalRows;
          }
          return catalog;
        })
        .catch(e => { publicCatalog=null; throw e; });
    }
    return publicCatalog;
  }
  async function showReport(panel,text,kind,geometry=null) {
    const section=el("div"); panel.replaceChildren(section);
    if (geometry?.layout && !Colorectal.kind(text)) {
      const r=geometry.layout;
      section.append(el("strong",r.style+(geometry.ocr ? " · 스캔 OCR" : " · PDF 텍스트")));
      for (const row of r.evidence) section.append(el("p",row,"report-result"));
      if (r.held.length) note(section,"판독 보류 행은 원본에서 확인하세요.");
      if (geometry.crop && r.regions.length) {
        const inspect=el("details"), select=el("select"), preview=el("img"), verdict=el("p");
        inspect.append(el("summary","원본 행과 판독 비교"));
        select.setAttribute("aria-label","원본에서 확인할 행");
        options(select,r.regions.map((row,i)=>[String(i),row.label]));
        preview.style.maxWidth="100%"; preview.alt="선택한 스캔 행의 원본";
        const refresh=()=>{preview.src=geometry.crop(r.regions[Number(select.value)].box); verdict.textContent="";};
        select.addEventListener("change",refresh); refresh();
        const run=button("이 행을 로컬 시각 모델로 다시 읽기",async()=>{
          const selected=select.value; run.disabled=true; verdict.textContent="선택한 원본 행을 읽고 있습니다.";
          try {
            const reply=await Device.request("/report-row-reader",{method:"POST",headers:{"Content-Type":"application/json"},
              body:JSON.stringify({png:preview.src.split(",")[1]})});
            if (!reply.ok) throw Error();
            const result=await reply.json();
            if (selected===select.value) {
              const agreed=ReportLayout.agree(r.regions[Number(selected)].text,result.text);
              verdict.textContent=(agreed?"두 판독의 문자가 일치합니다.":"판독이 다릅니다. 원본 행을 확인하세요.")+
                " "+result.model+" · "+(result.text || "판독 보류");
            }
          } catch { if (selected===select.value) verdict.textContent="로컬 시각 모델을 사용할 수 없습니다."; }
          finally {run.disabled=false;}
        });
        verdict.setAttribute("role","status"); inspect.append(select,preview,run,verdict); section.append(inspect);
      }
      try {
        const catalog=await catalogForReport(), matches=ReportLayout.match(r,catalog);
        const source=r.kind==="dna"?"dtc":"nhis", data=catalog[source];
        const list=el("details"); list.append(el("summary","공개 검사 항목과 대조 · "+matches.filter(m=>m.codes.length).length+"개"));
        for (const m of matches) list.append(el("p",m.name+" · "+(m.codes.join(" / ") || "지원 목록에서 일치 항목 없음")));
        const link=el("a",data.channel+" · "+({checked:"공개 출처 조회",unavailable:"조회 실패 · 보관본"}[data.status] || "보관본")+" · "+data.retrieved.slice(0,10));
        link.href=ReportContext.links[source]; link.target="_blank"; link.rel="noopener noreferrer"; list.append(link); section.append(list);
      } catch { note(section,"공개 항목 목록을 읽지 못했습니다."); }
      return;
    }
    const form=geometry?.form || ReportContext.family(text);
    if (!form && !["dna","medical","public"].includes(kind)) return;
    const rows=form==="lab" && geometry ? ReportContext.labRows(geometry.items,geometry.view,geometry.rotation) : [];
    const guide=form || (kind==="dna" ? "dna" : "");
    if (guide) {
      const link=el("a",ReportContext.forms[guide]+(guide==="dna" ? " · 작성 안내" : " · 공식 서식"));
      link.href=ReportContext.links[guide]; link.target="_blank"; link.rel="noopener noreferrer"; section.append(link);
    }
    for (const r of rows.filter(r => r.value)) {
      section.append(el("p",r.name+" · 검사결과 "+r.value+" "+r.unit+
        (r.reference ? " · 같은 줄 참고치 "+r.reference : "")+" · 서식 분류코드 "+r.code,"report-result"));
    }
    if (form==="lab" && !rows.some(r => r.value)) note(section,"원문에서 값과 단위를 함께 확인할 수 있는 지원 결과 칸을 찾지 못했습니다.");
    try {
      const catalog=await catalogForReport();
      const report=ReportContext.describe(text,kind,catalog,rows,form);
      if (!report) return;
      const source=catalog[report.source];
      if (!report.matches.length) return;
      const list=el("details");
      list.append(el("summary","공개 검사 항목과 대조 · "+report.matches.length+"개"));
      for (const r of report.matches) list.append(el("p",r.name+" · "+r.codes));
      const status={checked:"공개 출처 조회",unavailable:"조회 실패 · 보관본",snapshot:"오프라인 보관본"};
      const sourceLink=el("a",source.channel+" · "+(status[source.status] || "보관본")+" · "+source.retrieved.slice(0,10));
      sourceLink.href=ReportContext.links[report.source]; sourceLink.target="_blank"; sourceLink.rel="noopener noreferrer"; list.append(sourceLink);
      if (source.edition) note(list,source.edition+" · 포털 메타데이터 수정 "+source.metadataUpdated);
      note(list,report.colorectal ? "공단 대장암 검진 항목명과 대조한 후보입니다. 판독 세트와 개인 결과는 발급 원문에서 확인하세요." : report.source==="nhis" ? "A·M 코드는 공단 청구포털의 일반검진 항목 후보입니다. 개인 측정값은 결과지의 검사결과 칸에서 확인합니다." :
        "공개 목록에서 대조한 항목 이름입니다. 개인의 결과 분류는 검사기관이 발급한 원문에서 확인합니다.");
      section.append(list);
    } catch { note(section,"공개 검사항목 자료를 읽지 못했습니다. 원본은 직접 확인할 수 있습니다."); }
  }
  async function reportPage(doc,n) {
    const page=await Intake.pageContents(doc,n);
    page.form=ReportContext.family(page.text);
    if(page.form==="lab"){
      const rows=ReportContext.labRows(page.items,page.view,page.rotation).filter(row=>row.value);
      page.labEvidence=rows.flatMap(r=>[r.name+": "+r.value+" "+r.unit,
        ...(r.reference?[r.name+" 참고범위: "+r.reference]:[])]);
    }
    if (!["lab","screening"].includes(page.form)) page.layout=ReportLayout.parse(ReportLayout.nativeWords(page));
    if (!page.form && n===2 && /혈액검사\s*결과는\s*검진기관별/.test(page.text) &&
      ReportContext.family(await Intake.pageText(doc,1))==="screening") page.form="screening";
    return page;
  }
  function usesOf(assetId) {
    const b = book();
    if (!usesByBook.has(b)) {
      const uses = new Map();
      for (const t of b.topics) for (const q of t.questions) {
        if (!q.answer) continue;
        const state = core.answerState(b,q);
        for (const key of new Set([q.answer,...state.after.map(a => a.id)])) {
          if (!uses.has(key)) uses.set(key,[]);
          uses.get(key).push([t,q,state]);
        }
      }
      usesByBook.set(b,uses);
    }
    return usesByBook.get(b).get(assetId) || [];
  }
  function focusHeading() {
    requestAnimationFrame(() => {
      if ($("editor").open) return;
      const heading = !$("gate").hidden ? $("gate").querySelector("h1") : $("desk").hidden ? $("welcome").querySelector("h1") : $("deskTitle");
      heading.tabIndex = -1;
      heading.focus({preventScroll:true});
      window.scrollTo(0,0);
    });
  }
  const say = s => { $("notice").textContent = s; };
  const el = (tag, value = "", cls = "") => {
    const node = document.createElement(tag);
    if (value !== "") node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  function button(text, handler, cls = "") {
    const node = el("button", text, cls); node.type = "button"; node.addEventListener("click", handler); return node;
  }
  function group(cls, ...nodes) {
    const result = el("div", "", cls); result.append(...nodes); return result;
  }
  function section(title, ...nodes) {
    return group("block", el("h3", title), ...nodes);
  }
  function commit(change) {
    if (!inSample&&!Device.profile) throw Error("먼저 개인 공간을 여세요.");
    const next = structuredClone(book());
    change(next);
    core.validate(next);
    if (inSample) sample = next;
    else { personal = next; persist(); }
    render();
  }
  function updateTopic(change) {
    commit(next => change(next.topics.find(t => t.id === selected)));
  }
  function render() {
    const locked=!inSample&&!Device.profile;
    $("gate").hidden=!locked;$("privateNav").hidden=locked;document.querySelector(".storage").hidden=locked;
    $("switchDemo").hidden=locked;
    if(locked){$("modeLabel").textContent="잠긴 공간";$("saveAttention").hidden=true;$("welcome").hidden=true;$("desk").hidden=true;$("deskContent").replaceChildren();return;}
    const b = book();
    if (!current()) selected = b.topics[0]?.id || "";
    const landing = (view === "topics" || view === "today") && !b.topics.length && (view === "topics" || (!b.assets.length&&!b.answers?.length));
    $("welcome").hidden = !landing; $("desk").hidden = landing;
    $("modeLabel").textContent = inSample ? "합성 사례" : "내 작업 공간";
    $("switchDemo").textContent = inSample ? "내 공간으로" : "합성 예시 보기";
    $("topicsNav").setAttribute("aria-current", view === "topics" ? "page" : "false");
    $("todayNav").setAttribute("aria-current", view === "today" ? "page" : "false");
    $("libraryNav").setAttribute("aria-current", view === "library" ? "page" : "false");
    $("medicineNav").setAttribute("aria-current", view === "medicine" ? "page" : "false");
    storageStatus();
    $("askNav").setAttribute("aria-current",view==="ask"?"page":"false");$("healthNav").setAttribute("aria-current",view==="health"?"page":"false");
    $("recoverSpace").disabled=inSample;$("lockSpace").disabled=inSample;
    $("saveVault").disabled = inSample || (!b.assets.length && !b.topics.length&&!b.answers?.length);
    $("openVault").disabled = inSample;
    if (landing) { $("deskContent").replaceChildren(); return; }
    $("deskLabel").textContent = inSample ? "합성 사례" : "내 작업 공간";
    $("deskTitle").textContent = view === "today" ? "오늘, 다시 볼 기록" : view === "topics" ? "내 고민" : view === "medicine" ? "약·음식 확인" : "내 자료함";
    if(view==="ask"||view==="health")$("deskTitle").textContent=view==="ask"?"내 기록에 물어보기":"내 건강";
    $("mainAdd").hidden = ["medicine","ask","health"].includes(view);
    $("mainAdd").textContent = view === "topics" ? "새 고민" : "자료 보관";
    let page;
    if(view==="today"){
      page=group("today-personal",intelligence.tasks());
      if(b.topics.length)page.append(today.page());
      else {page.classList.add("today-desk");page.append(intelligence.recent());}
    } else if(view==="ask")page=intelligence.questions();
    else if(view==="health")page=intelligence.health();
    else if(view==="medicine")page=medicine.page();
    else page=view==="topics"?topicPage():libraryPage();
    $("deskContent").replaceChildren(page);
  }
  function switchMode() {
    medicine.reset(); today.reset();
    inSample = !inSample;
    if (inSample && !sample) {
      sample = core.example();
      const prior = sample.assets.find(a => a.id === "note-2022");
      sample.assets.push({...prior,id:"opinion-amendment",revises:prior.id,day:"2026-12-02",created:"2026-12-02T12:00:00Z",
        title:"첫 상담 소견 정정본",quote:"당시 설명은 검사 범위에 한정했다. 카페인 섭취량이나 수면에 관한 개별 권고는 기록하지 않았다."});
    }
    selected = ""; view = "today"; search = ""; say(""); render(); focusHeading();
  }
  function showModal(title, submitText, build, submit) {
    $("fields").replaceChildren(); $("dialogTitle").textContent = title; $("formError").textContent = "";
    $("submitDialog").textContent = submitText; $("submitDialog").hidden = !submitText;
    $("submitDialog").disabled = false; modalSubmit = submit;
    build($("fields"));
    if (!$("editor").open) $("editor").showModal();
    $("fields").scrollTop = 0;
    $("fields").querySelector("input,textarea,select")?.focus({preventScroll:true});
  }
  function field(root, caption, name, type = "text", value = "", required = false, max = 350) {
    const label = el("label", "", "field");
    label.append(el("span", caption));
    const node = el(type === "textarea" ? "textarea" : type === "select" ? "select" : "input");
    if (node.tagName === "INPUT") node.type = type;
    node.name = name; node.required = required;
    if (["textarea", "text", "password"].includes(type)) node.maxLength = max;
    if (type !== "file") node.value = value;
    label.append(node); root.append(label); return node;
  }
  function options(select, pairs) {
    for (const [value, label] of pairs) select.add(new Option(label, value));
    return select;
  }
  function note(root, text) { root.append(el("p", text, "form-note")); }
  function check(root, text) {
    const label = el("label", "", "check"), input = el("input");
    input.type = "checkbox"; input.required = true; label.append(input, document.createTextNode(text)); root.append(label);
  }
  function openTopic(edit = false, initialAsset = null) {
    const t = edit ? current() : null;
    showModal(edit ? "고민 다듬기" : "추적할 고민", edit ? "수정 저장" : "추적 시작", root => {
      const q = field(root,"무엇을 알고 싶거나 해결하고 싶나요?","question","textarea",t?.question || "",true);
      q.placeholder = "전에 받은 유전자 검사를 이번 상담에서 어떻게 다시 활용할 수 있을까?";
      const keywords = field(root,"다시 찾을 검색어 (쉼표로 구분)","tags","text",(t?.tags || initialAsset?.tags || []).join(", "));
      keywords.placeholder = "DNA, 수면, 상담";
      if (edit) {
        options(field(root,"고민 상태","state","select"),[["open","추적 중"],["closed","마무리함"]]).value = t.state || "open";
        options(field(root,"오늘 화면의 변경 알림","delivery","select"),[["normal","관련 변화 표시"],["quiet","알림 쉬기"]]).value = t.delivery || "normal";
        options(field(root,"오늘 화면에서 새 변화를 검토하는 방법","localReview","select"),
          [["off","이 탭의 규칙으로 확인"],["on","이 탭에서 로컬 모델 자동 검토 허용"]]).value = t.localReview && today.allows(t.id) ? "on" : "off";
        note(root,"자동 검토를 선택하면 변경 종류와 연결·종료·알림·확인 여부만 로컬 모델로 전송합니다. 원문과 이름은 탭에 머뭅니다.");
      }
      note(root, "자료함에서 질문에 맞는 자료와 당시 소견을 찾아 연결 후보로 보여줍니다.");
    }, data => {
      const question = data.get("question").trim(), terms = data.get("tags");
      if (!question) throw Error("고민을 적어 주세요.");
      if (edit) {
        const useModel = data.get("localReview") === "on";
        updateTopic(item => { item.question = question; item.tags = core.tags(terms); item.state = data.get("state"); item.delivery = data.get("delivery"); item.localReview = useModel; });
        today.consent(t.id,useModel);
      }
      else {
        const item = core.topic(question, terms);
        if (initialAsset) item.links.push(initialAsset.id);
        selected = item.id; view = "topics";
        commit(next => next.topics.push(item));
      }
    });
  }
  function addAsset(target = "", about = "", previous = null) {
    let pendingRead = 0, pdfTask = null, pdf = null, lastFile = "";
    let selection = null, sourceDates = {};
    const releasePdf = () => {
      if (pdfTask) pdfTask.destroy().catch(() => {});
      pdfTask = null; pdf = null;
    };
    showModal(previous ? "정정본 보관" : "자료 보관", "검토한 자료 저장", root => {
      closeResources = () => { ++pendingRead; releasePdf(); };
      const original=group("intake-group",el("h3","원본과 발췌"));
      const meta=group("intake-meta");
      const information=group("intake-group",el("h3","자료 정보"),meta);
      const review=group("intake-group");
      root.append(original,information,review);
      note(original,"파일을 넣으면 읽은 원문이 아래에 나타납니다. 파일 없이 상담 메모를 직접 적어도 됩니다.");
      const file = field(original,"원본 파일 (선택, 최대 8 MB)","file","file");
      file.parentElement.classList.add("intake-file");
      file.accept = ".pdf,.txt,.csv,.png,.jpg,.jpeg";
      const pages = group("tools"), pdfStatus = el("p","","form-note");
      pdfStatus.setAttribute("role","status"); original.append(pages,pdfStatus);
      const pageNo = field(pages,"발췌할 PDF 쪽","page","number","1"); pageNo.min = 1; pages.hidden = true;
      const kind = options(field(meta,"자료 종류","kind","select"),Object.entries(core.kinds).filter(([k]) => k !== "reference"));
      kind.value = previous?.kind || "self"; kind.disabled = !!previous;
      const subject=options(field(meta,"누구의 기록인가요?","subject","select"),[["self","본인"],["family","가족"],["other","그 밖의 대상"]]);
      subject.value=previous?.subject || "self";subject.disabled=!!previous;
      const study=options(field(meta,"검사 범위","study","select"),[["","일반 기록·미확인"],...Object.entries(PersonalState.studies)]);
      study.value=previous?.study || "";
      const name = field(meta,"자료 이름","title","text","",true,160);
      const issuer = field(meta,"발행기관 또는 작성자","issuer","text",previous?.issuer || "",true,180);
      if (previous) { issuer.readOnly = true; note(information,"「" + previous.title + "」의 같은 발행자가 낸 정정본을 연결합니다. 이전 원문도 보존합니다."); }
      const day = field(meta,"발생일 또는 발행일 (모르면 비워 두기)","day","date");
      const quote = field(original,"다시 꺼내 쓸 원문 발췌 또는 내가 남길 메모","quote","textarea","",true,12000);
      const locator = field(original,"원문 위치 (쪽·항목·행 등)","locator","text","",false,200);
      const readerPanel = group("intake-reader"); original.append(readerPanel);
      const reportPanel = group("report-context"); original.append(reportPanel);
      const inferred = new Map(), touched = new Set();
      for (const node of [kind,issuer,day]) node.addEventListener("input",() => touched.add(node));
      let passages = [], pageVersion = 0;
      function classify(text){
        const reportKind=Endoscopy.kind(text);
        const isColon=!!Colorectal.kind(text);
        showColonLinkHint(isColon);
        const inferredStudy=PersonalState.study(text);
        if(inferredStudy) {suggestMetadata(study,inferredStudy);suggestMetadata(kind,["cancer","tumor"].includes(inferredStudy)?"medical":"dna","self");}
        if(!previous && /^(?:대상|대상자)\s*[:：]\s*(가족|부모|자녀)/m.test(text))suggestMetadata(subject,"family","self");
        const related=/^관련 검사번호\s*[:：]\s*([^\n]+)$/m.exec(text)?.[1]?.trim(), source=Intake.read(text).issuer;
        if(isColon){
          // Case links are reviewed in 내 건강 using both original documents.
          if(!about && !previous)suggestMetadata(root.querySelector("[name=about]"),"");
        }else if(reportKind==="pathology" && !about && !previous){
          const exams=Endoscopy.active(book(),subject.value).filter(a=>Endoscopy.kind(a.quote)==="exam" && !core.disputed(book(),a));
          const match=Endoscopy.parentFor({quote:text,issuer:source,subject:subject.value},exams);
          suggestMetadata(root.querySelector("[name=about]"),match?.id || "");
        }else if(!reportKind && related && source && !about && !previous){
          const matches=book().assets.filter(a=>a.issuer===source && PersonalState.subjectOf(a)===subject.value && !core.revised(book(),a.id) &&
            core.passages(a).some(s=>/^검사번호\s*[:：]/.test(s) && s.split(/[:：]/).slice(1).join(":").trim()===related));
          if(matches.length===1)suggestMetadata(root.querySelector("[name=about]"),matches[0].id);
        }
      }
      for(const n of [subject,study]) n.addEventListener("input",()=>touched.add(n));
      function suggestMetadata(node, value, initial = "") {
        if (touched.has(node) || node.readOnly || node.disabled) return;
        if (node.value === initial || node.value === inferred.get(node)) {
          node.value = value || initial;
          inferred.set(node,node.value);
        }
      }
      const writeMemo=button("기억한 내용을 직접 적기",()=>{
        kind.value="self";
        if(!issuer.value)suggestMetadata(issuer,"직접 기록");
        showReader();quote.focus();
        pdfStatus.textContent="내가 남긴 메모로 보관합니다. 작성자를 확인한 뒤 저장하세요.";
      },"link-button");
      writeMemo.hidden=!!previous;
      file.parentElement.after(writeMemo);
      function showReader() {
        readerPanel.replaceChildren(); selection = null;
        const task = Intake.tasks[kind.value];
        if (!task || !passages.length) return;
        const box = el("details"), msg = el("p","","form-note");
        box.append(el("summary","로컬 의료 모델로 근거 한 문장 찾기"));
        note(box,task === "result" ? "질문 · 이 검사에서 실제로 보고한 결과는?" : "질문 · 첫 상담에서 실제로 설명한 내용은?");
        note(box,"체크한 문장만 이 기기의 의료 모델에 보냅니다. 이름이나 보내고 싶지 않은 내용은 선택에서 빼세요.");
        const inputs = passages.map(line => {
          const label = el("label","","check"), input = el("input"); input.type = "checkbox"; input.checked = true;
          label.append(input,document.createTextNode(line)); box.append(label); return input;
        });
        msg.setAttribute("role","status"); const result = group("reader-result");
        const run = button("선택한 문장을 로컬 모델로 확인",async () => {
          const sent = passages.filter((_,i) => inputs[i].checked);
          result.replaceChildren();
          if (!sent.length) { msg.textContent = "보낼 문장을 한 개 이상 선택하세요."; return; }
          const before = quote.value;
          run.disabled = true; inputs.forEach(input => input.disabled = true);
          msg.textContent = "이 기기에서 원문을 대조하고 있습니다.";
          try {
            const res = await Device.request("/medical-excerpt",{method:"POST",credentials:"omit",referrerPolicy:"no-referrer",
              headers:{"Content-Type":"application/json"},body:JSON.stringify({task,passages:sent})});
            if (res.status === 429) { msg.textContent = "다른 원문을 대조하고 있습니다. 잠시 후 다시 눌러 주세요."; return; }
            if (!res.ok) throw Error();
            const data = await res.json();
            if (!box.isConnected) return;
            if (data.index === null) { msg.textContent = "로컬 모델이 직접 근거를 고르지 못했습니다. 필요한 원문을 직접 남길 수 있습니다."; return; }
            if (!Number.isInteger(data.index) || data.index < 0 || data.index >= sent.length || typeof data.model !== "string") throw Error();
            const sentence = sent[data.index];
            msg.textContent = "보관할 발췌로 쓸지 확인하세요. 사용 모델 · "+data.model;
            result.append(el("p",sentence,"quote"),button("이 문장을 발췌로 사용",() => {
              if (quote.value !== before) { msg.textContent = "발췌가 바뀌었습니다. 현재 내용을 확인하고 다시 실행하세요."; result.replaceChildren(); return; }
              quote.value = sentence; selection = {text:sentence,model:data.model};
              root.querySelector("input[type=checkbox][required]").checked = false;
              result.replaceChildren(); msg.textContent = "원문 한 문장을 발췌에 옮겼습니다.";
            }));
          } catch { if (box.isConnected) msg.textContent = "로컬 모델 응답을 받지 못했습니다. 직접 확인한 발췌로 계속할 수 있습니다."; }
          finally {run.disabled = false; inputs.forEach(input => input.disabled = false);}
        });
        for (const input of inputs) input.addEventListener("change",() => {result.replaceChildren();msg.textContent = "";});
        box.append(run,msg,result); readerPanel.append(box);
      }
      kind.addEventListener("change",showReader);
      quote.addEventListener("input",() => {selection = null;showColonLinkHint(!!Colorectal.kind(quote.value));});
      const related=options(field(information,"어떤 이전 자료에 관한 기록인가요?","about","select"),
        [["","별도 자료"], ...book().assets.map(a => [a.id, a.title])]);
      related.value=about; related.addEventListener("input",()=>touched.add(related));
      const colonHint=el("p","대장검진 자료는 보관한 뒤 두 원문을 대조해 연결할 수 있습니다.","form-note");
      information.append(colonHint);
      function showColonLinkHint(active){
        related.parentElement.hidden=active;
        colonHint.hidden=!active;
      }
      showColonLinkHint(false);
      const tags=el("details"); tags.append(el("summary","검색어 추가")); information.append(tags);
      field(tags,"찾기 위한 검색어 (쉼표로 구분)","tags","text");
      note(review, "기억을 바탕으로 적었다면 자료 종류에서 ‘내가 남긴 메모’를 선택하세요.");
      check(review,"자료의 출처와 발췌를 확인했습니다.");
      const readPage = async (scan=false) => {
        const turn = pendingRead, revision = ++pageVersion, n = Number(pageNo.value);
        const originalQuote = quote.value;
        if (!pdf || !Number.isInteger(n) || n < 1 || n > pdf.numPages) {
          pdfStatus.textContent = "PDF 안의 쪽 번호를 선택하세요."; return;
        }
        try {
          const geometry = scan===true ? await ReportLayout.scan(pdf,n) : await reportPage(pdf,n), text = geometry.text;
          if (turn !== pendingRead || revision !== pageVersion) return;
          if (quote.value !== originalQuote) { pdfStatus.textContent = "작성 중인 발췌를 유지했습니다. 이 쪽을 다시 읽을 수 있습니다."; return; }
          if (!text) { pdfStatus.textContent = "텍스트를 읽을 수 없습니다. 스캔 판독을 실행하거나 원본을 보고 직접 입력하세요."; return; }
          const evidence=Endoscopy.kind(text)||Colorectal.kind(text)?null:geometry.layout?.evidence || geometry.labEvidence;
          const structured=!!evidence?.length;
          quote.value = (structured ? evidence.join("\n") : text).slice(0,12000);
          locator.value = "PDF " + n + "쪽"+(geometry.ocr ? " · 스캔 판독" : structured ? " · 항목별 판독" : "");
          root.querySelector("input[type=checkbox][required]").checked = false;
          const parsed = Intake.read(text);
          classify(text);
          if (geometry.layout) suggestMetadata(kind,geometry.layout.kind,"self");
          else if (parsed.kind) suggestMetadata(kind,parsed.kind,"self");
          else if (geometry.form==="screening" && !parsed.conflicts.includes("자료 종류")) suggestMetadata(kind,"medical","self");
          if (parsed.issuer) suggestMetadata(issuer,parsed.issuer);
          if (parsed.day) suggestMetadata(day,parsed.day);
          if (parsed.conflicts.includes("자료 종류")) suggestMetadata(kind,"","self");
          if (parsed.conflicts.includes("발행기관")) suggestMetadata(issuer,"");
          if (parsed.conflicts.some(label => ["진료일","발행일"].includes(label)) && !parsed.day) suggestMetadata(day,"");
          sourceDates = parsed.dates;
          passages = parsed.passages; showReader();
          showReport(reportPanel,text,kind.value,geometry);
          pdfStatus.textContent = "원문을 읽었습니다. 자료 종류·기관·날짜와 발췌를 확인하세요. " + core.sourceDateText({sourceDates});
          if (geometry.labEvidence?.length) pdfStatus.textContent += "　결과 칸과 단위를 함께 읽은 검사항목을 발췌했습니다. 나머지 항목은 쪽 원본에서 확인하세요.";
          if (structured || geometry.ocr) pdfStatus.textContent += "　"+(geometry.ocr ? "OCR 판독입니다. " : "")+"쪽 원본과 판독 내용을 비교한 뒤 보관하세요.";
          if (parsed.conflicts.length) pdfStatus.textContent += "　서로 다른 값이 있어 직접 확인할 항목 · " + parsed.conflicts.join(", ");
        } catch { if (turn === pendingRead && revision===pageVersion) pdfStatus.textContent = "이 쪽을 읽지 못했습니다. 직접 발췌할 수 있습니다."; }
      };
      pages.append(button("이 쪽에서 텍스트 읽기",()=>readPage()),button("이 쪽 스캔 판독 · 내 기기",()=>readPage(true)));
      const allPages=button("여러 쪽의 텍스트 함께 읽기",async()=>{
        if(!pdf)return;
        const turn=pendingRead,revision=++pageVersion,original=quote.value;
        const parts=[];let size=0,limited=false;allPages.disabled=true;
        try{
          for(let n=1;n<=Math.min(30,pdf.numPages);n++){
            const g=await reportPage(pdf,n);
            if(turn!==pendingRead || revision!==pageVersion)return;
            const evidence=Endoscopy.kind(g.text)||Colorectal.kind(g.text)?null:g.layout?.evidence || g.labEvidence;
            const content=evidence?.length?evidence.join("\n"):g.text;
            const part="〔원문 "+n+"쪽〕\n"+(content.trim() || "판독 보류: "+n+"쪽에 텍스트가 없습니다. 쪽별 스캔 판독 필요");
            if(size+part.length+1>11700){limited=true;break;}
            parts.push(part);size+=part.length+1;
          }
          if(quote.value!==original)return;
          if(limited||pdf.numPages>30)parts.push("판독 범위: 전체 문서를 읽지 못했습니다. 남은 쪽은 개별 판독하세요.");
          quote.value=parts.join("\n");locator.value="PDF 여러 쪽 · 확인한 발췌";
          const parsed=Intake.read(quote.value);classify(quote.value);
          if(parsed.issuer)suggestMetadata(issuer,parsed.issuer);if(parsed.day)suggestMetadata(day,parsed.day);
          sourceDates=parsed.dates;passages=parsed.passages;showReader();reportPanel.replaceChildren();
          root.querySelector("input[type=checkbox][required]").checked=false;
          pdfStatus.textContent="쪽별 위치를 남겼습니다. 결과·단위·부정 표현과 미판독 쪽을 확인하세요.";
        }catch{if(turn===pendingRead)pdfStatus.textContent="문서 전체를 읽지 못했습니다. 필요한 쪽을 골라 다시 읽으세요.";}
        finally{allPages.disabled=false;}
      });
      pages.append(allPages);
      pageNo.addEventListener("input",() => { ++pageVersion; passages = []; showReader(); reportPanel.replaceChildren(); });
      file.addEventListener("change", async () => {
        const turn = ++pendingRead, f = file.files[0];
        writeMemo.hidden=!!previous || !!f;
        root.querySelector("input[type=checkbox][required]").checked = false;
        passages = []; sourceDates = {}; showReader(); reportPanel.replaceChildren();
        if (lastFile) {
          study.value=previous?.study || ""; subject.value=previous?.subject || "self";related.value=about;
          touched.clear(); inferred.clear();
          if (!previous) {kind.value = "self"; issuer.value = "";}
          day.value = "";
        }
        suggestMetadata(kind,"","self"); suggestMetadata(issuer,""); suggestMetadata(day,"");
        releasePdf(); pages.hidden = true; pageNo.value = "1"; pageNo.removeAttribute("max"); pdfStatus.textContent = "";
        if (lastFile) { quote.value = ""; locator.value = ""; if (name.value === lastFile) name.value = ""; }
        lastFile = f?.name || "";
        showColonLinkHint(false);
        if (!f) return;
        if (!name.value) name.value = f.name.slice(0,160);
        if (f.size > 8 * 1024 * 1024) { pdfStatus.textContent = "첨부 원본은 최대 8 MB까지 지원합니다."; return; }
        try {
          const raw = await f.arrayBuffer();
          if (turn !== pendingRead) return;
          if (/\.(txt|csv)$/i.test(f.name) && !quote.value) {
            let text;
            try { text = new TextDecoder("utf-8",{fatal:true}).decode(raw); }
            catch { text = new TextDecoder("euc-kr").decode(raw); }
            quote.value = text.slice(0,12000); pdfStatus.textContent = text.length>12000?"처음 12,000자만 읽었습니다. 원본에서 필요한 부분을 골라 보관하세요.":"텍스트를 읽었습니다. 보관할 발췌를 확인하세요.";
            const parsed=Intake.read(text);
            classify(text);if(parsed.issuer)suggestMetadata(issuer,parsed.issuer);if(parsed.day)suggestMetadata(day,parsed.day);sourceDates=parsed.dates;
            locator.value="텍스트 발췌";
            if (parsed.kind) suggestMetadata(kind,parsed.kind,"self");
            showReport(reportPanel,quote.value,kind.value);
          } else if (/\.(png|jpe?g)$/i.test(f.name)) {
            pdfStatus.textContent="사진을 첨부했습니다. 포장 전체와 잘린 표시를 확인하세요.";
            const read=button("사진에서 보이는 문구 읽기",async()=>{
              const before=quote.value;read.disabled=true;pdfStatus.textContent="이 기기에서 사진을 읽고 있습니다.";
              try {
                const geometry=await ReportLayout.photo(f);
                if(turn!==pendingRead || !root.isConnected)return;
                if(!geometry.text.trim()) throw Error();
                if(quote.value!==before){pdfStatus.textContent="작성 중인 발췌를 유지했습니다.";return;}
                quote.value=geometry.text.slice(0,11800)+"\n판독 범위: 사진에 보이는 부분만 확인";
                locator.value="사진 · 확인한 영역";classify(geometry.text);
                root.querySelector("input[type=checkbox][required]").checked=false;
                pdfStatus.textContent="부분 판독입니다. 숫자·부정 표현과 잘린 원재료·제조시설 표시를 원본에서 확인하세요.";
              }catch{if(turn===pendingRead)pdfStatus.textContent="사진을 판독하지 못했습니다. 전체 표시 사진을 다시 선택하거나 보이는 내용만 옮기세요.";}
              finally{read.disabled=false;}
            });
            reportPanel.append(read);
          } else if (/\.pdf$/i.test(f.name)) {
            const open = await Intake.pdfReader();
            if (turn !== pendingRead) return;
            pdfTask = open(raw);
            const doc = await pdfTask.promise;
            if (turn !== pendingRead) return;
            pdf = doc; pageNo.max = String(doc.numPages); pages.hidden = false;allPages.hidden=doc.numPages<2;
            pdfStatus.textContent = "총 " + doc.numPages + "쪽입니다. 필요한 쪽을 골라 읽으세요.";
            if (doc.numPages === 1 && !quote.value) await readPage();
          }
        } catch { if (turn === pendingRead) pdfStatus.textContent = "파일 텍스트를 읽지 못했습니다. 직접 확인한 발췌를 입력하세요."; }
      });
      const refs = el("details");
      refs.append(el("summary","내 공공·의료 자료는 어디에서 확인하나요?"));
      for (const [name, href] of [
        ["심평원 내 진료정보 열람","https://www.hira.or.kr/rb/diag/form.do?pgmid=HIRAA070001000600"],
        ["건강정보 고속도로 · 나의건강기록","https://www.myhealthway.go.kr/portal/"]]) {
        const link = el("a", name); link.href = href; link.target = "_blank"; link.rel = "noopener noreferrer";
        refs.append(group("form-note",link));
      }
      information.append(refs);
    }, async data => {
      const f = data.get("file"), file = f?.name ? await vault.attachment(f) : null;
      const item = {id:core.id(), kind:previous?.kind || data.get("kind"), day:data.get("day"), title:data.get("title").trim(),
        issuer:data.get("issuer").trim(), quote:data.get("quote").trim(), locator:data.get("locator").trim(),
        tags:core.tags(data.get("tags")), about:data.get("about"), created:core.now(), file};
      if(Colorectal.kind(item.quote))item.about="";
      if (previous) item.revises = previous.id;
      item.subject=previous?.subject || data.get("subject") || "self";item.study=data.get("study") || "";
      if (Object.keys(sourceDates).length) item.sourceDates = sourceDates;
      if (selection?.text === item.quote) item.excerptModel = selection.model;
      const duplicate = book().assets.find(a => (a.subject||"self")===item.subject && (a.study||"")===item.study && a.kind === item.kind && a.quote === item.quote && a.day === item.day &&
        a.issuer === item.issuer && (a.title === item.title || (file && a.file?.hash===file.hash)) && a.locator === item.locator && a.about === item.about && a.revises === item.revises &&
        a.tags.join(",") === item.tags.join(",") && (a.file?.hash || "") === (file?.hash || ""));
      commit(next => {
        if (!duplicate) next.assets.push(item);
        const t = next.topics.find(t => t.id === target), key = duplicate?.id || item.id;
        if (t && !t.links.includes(key)) { t.links.push(key); t.dismissed = t.dismissed.filter(k => k !== key); }
      });
      if (previous) {
        view="today";render();
        focusAfterSave=$("deskContent").querySelector(".amendment-review > h2") || $("deskTitle");
        focusAfterSave.tabIndex=-1;
      } else if(!target && PersonalState.subjectOf(item)==="self" && (Colorectal.kind(item.quote)||Colorectal.genericPath(item.quote)) &&
        Colorectal.graph(book()).nodes.some(n=>n.a.id===(duplicate||item).id)){
        openScreeningCard((duplicate||item).id);
      } else if (!target) { view = "library"; search = ""; render(); focusAfterSave=$("deskContent").querySelector(".continuation button") || $("mainAdd"); }
      say(duplicate ? "같은 자료가 이미 있어 기존 기록을 사용했습니다." : "검토한 자료를 보관했습니다.");
    });
  }
  function openScreeningCard(id){
    view="health";render();
    const key=CSS.escape(id), area=$("deskContent");
    const node=area.querySelector('.screening-folio:not([hidden]) [data-review="'+key+'"]') ||
      area.querySelector('[data-source="'+key+'"]') || area.querySelector('[data-review="'+key+'"]');
    const card=node?.closest(".screening-folio"),picker=area.querySelector(".folio-picker select");
    if(card && picker){picker.value=card.dataset.case;picker.dispatchEvent(new Event("change"));}
    const heading=card?.querySelector("h2") || $("deskTitle");
    heading.tabIndex=-1;
    if($("editor").open)focusAfterSave=heading;else heading.focus();
    heading.closest("article")?.scrollIntoView({block:"start"});
  }
  function sourceDetails(a) {
    const d = el("details"); d.append(el("summary","발췌와 출처 보기"),el("p",a.quote,"quote"));
    for(const resource of a.healthway||[]){
      const raw=el("details","","fhir-original");
      raw.append(el("summary","수신 원문 JSON · "+resource.resourceType),el("pre",JSON.stringify(resource,null,2)));
      if(a.healthwayMatch)d.append(el("p",a.healthwayMatch==="owner"?"두 원문을 직접 대조해 같은 기록으로 보관":"기관·검사번호·원문 항목 일치","meta"));
      d.append(raw);
    }
    d.append(el("p",a.issuer + (a.locator ? " · " + a.locator : "") + " · 등록 " + a.created.slice(0,10),"meta"));
    if (a.sourceDates) d.append(el("p",core.sourceDateText(a),"meta"));
    if (a.excerptModel) d.append(el("p","발췌 선택 도움 · " + a.excerptModel + " · 보관 시 원문 확인","meta"));
    const page = /^PDF ([1-9]\d{0,5})쪽(?: · (항목별 판독|스캔 판독))?$/.exec(a.locator);
    if (["medical","public","dna"].includes(a.kind)) {
      const panel=group("report-context");
      d.append(button("검사 원문과 공개 항목 다시 대조",async () => {
        if (!page || !a.file || !/\.pdf$/i.test(a.file.name)) return showReport(panel,a.quote,a.kind);
        let task;
        try {
          const raw=vault.bytes(a.file.data);
          if (await vault.checksum(raw)!==a.file.hash) throw Error();
          task=(await Intake.pdfReader())(raw);
          const doc=await task.promise;
          const geometry=page[2]==="스캔 판독" ? await ReportLayout.scan(doc,Number(page[1])) : await reportPage(doc,Number(page[1]));
          await showReport(panel,geometry.text,a.kind,geometry);
        } catch { panel.textContent="보관한 원본과 쪽을 확인할 수 없습니다."; }
        finally { if (task) await task.destroy(); }
      },"link-button"),panel);
    }
    if (page && !page[2] && a.file && /\.pdf$/i.test(a.file.name)) {
      const outcome = el("p","","form-note"); outcome.setAttribute("role","status");
      const context = group("source-context");
      const compare = button("보관한 PDF에서 이 문구 대조",async () => {
        compare.disabled = true; outcome.textContent = "첨부 원본을 다시 읽고 있습니다."; context.replaceChildren();
        try {
          const match = await Intake.verify(a,Number(page[1]));
          if (match.status === "found") {
            const rows = match.first === match.last ? match.first+"행" : match.first+"–"+match.last+"행";
            outcome.textContent = "보관본과 파일 지문 일치 · "+a.locator+" 추출 텍스트 "+rows+"에서 한 번 확인";
            if (match.before) context.append(el("p","앞 행 · "+match.before,"meta"));
            if (match.after) context.append(el("p","뒤 행 · "+match.after,"meta"));
          } else {
            const reason = {different:"첨부 파일의 지문이 저장 당시와 다릅니다.",ambiguous:"같은 문구가 이 쪽에 여러 번 있습니다.",
              missing:"이 쪽의 텍스트에서 발췌와 일치하는 전체 행을 찾지 못했습니다."};
            outcome.textContent = reason[match.status]+" 원본을 직접 확인하세요.";
          }
        } catch { outcome.textContent = "이 PDF를 다시 읽지 못했습니다. 원본을 직접 확인하세요."; }
        finally { compare.disabled = false; }
      },"link-button");
      d.append(compare,outcome,context);
    }
    if (a.revises) d.append(el("p","정정 대상 · " + lookup(a.revises).title,"meta"));
    if (a.unlistedMedicine) d.append(el("p","직접 기록한 제품명 · " + a.unlistedMedicine.name + " · 공식 품목 연결 미확인","meta"));
    const uses = usesOf(a.id);
    if (uses.length) {
      const prior = el("details"); prior.append(el("summary","이 자료로 답한 질문 " + uses.length + "건"));
      for (const [t,q,status] of uses) prior.append(group("item",el("small",t.question),
        el("p",q.text),el("small",status.state === "current" ? "답변 근거 연결됨" : "이전 답변 근거 · 재검토 필요")));
      d.append(prior);
    }
    if (a.kind !== "reference") d.append(button("이 원문의 정정본 보관",() => addAsset("",a.about,a),"link-button"));
    if (a.labelLookup) d.append(button("같은 항목을 현재 설명서에서 확인",() => {
      medicine.revisit(a, view === "topics" ? current()?.id : ""); view = "medicine"; render();
    },"link-button"));
    if (a.about) d.append(el("p","연결한 원자료 · " + lookup(a.about).title,"meta"));
    if (a.file) d.append(button("원본 파일 받기 · " + a.file.name, () => {
      vault.download(new Blob([vault.bytes(a.file.data)],{type:"application/octet-stream"}),a.file.name);
    },"link-button"));
    return d;
  }
  function sourceItem(a) {
    return group("item",el("small",(a.day || "발생일 미상") + "　" + core.kinds[a.kind] +
      (core.revised(book(),a.id) ? " · 이전 판본" : core.disputed(book(),a) ? " · 상충하는 정정본" : "") +
      (a.medicine ? " · " + Medicine.statuses[a.medicine.status] : "")),el("strong",a.title),sourceDetails(a));
  }
  function linkSource(t, asset) {
    selected = t.id;
    updateTopic(next => {
      if (!next.links.includes(asset.id)) next.links.push(asset.id);
      next.dismissed = next.dismissed.filter(k => k !== asset.id);
    });
  }
  function selectSource(title, assets, onPick, existing = "") {
    showModal(title,"연결",root => {
      options(field(root,"자료 선택","asset","select","",true),[["","연결할 자료 선택"],...assets.map(a => [a.id,
        a.title + " · " + (a.day || "날짜 미상") + " · " + core.kinds[a.kind] + (core.revised(book(),a.id) ? " · 이전 판본" : a.revises ? " · 정정본" : "")])]).value = assets.some(a => a.id === existing) ? existing : "";
    },data => onPick(lookup(data.get("asset"))));
  }
  function selectAnswer(q,assets) {
    showModal("이 질문의 답변 근거","연결",root => {
      note(root,q.text);
      const asset = options(field(root,"자료 선택","asset","select","",true),
        [["","연결할 자료 선택"],...assets.map(a => [a.id,a.title+" · "+(a.day || "날짜 미상")+" · "+a.issuer+
          " · "+core.kinds[a.kind]+(a.revises ? " · 정정본" : "")])]);
      const lines = field(root,"이 질문에 답하는 원문 행","passage","select","",true);
      function refresh() {
        const a = lookup(asset.value);
        lines.replaceChildren(new Option("근거 행 선택",""));
        if (!a) return;
        const all = core.passages(a);
        for (const line of new Set(all)) if (all.indexOf(line) === all.lastIndexOf(line)) lines.add(new Option(line,"line:"+line));
        lines.add(new Option("자료 전체를 근거로 사용","*"));
        if (a.id === q.answer && q.passage) lines.value = "line:"+q.passage;
        else if (all.length === 1) lines.selectedIndex = 1;
      }
      asset.value = assets.some(a => a.id === q.answer) ? q.answer : "";
      asset.onchange = refresh; refresh();
    },data => updateTopic(v => {
      const a = lookup(data.get("asset")), target = v.questions.find(x => x.id === q.id);
      target.answer = a.id;
      delete target.passage;
      if (data.get("passage") !== "*") target.passage = data.get("passage").slice(5);
      if (!v.links.includes(a.id)) v.links.push(a.id);
      v.dismissed = v.dismissed.filter(k => k !== a.id);
    }));
  }
  function viewBrief(t) {
    const text = core.brief(book(), t);
    showModal("상담 준비 메모","",root => {
      const until = field(root,"그날까지 보관한 자료만 보기 (선택, 한국 시간)","asOf","date");
      const preview = el("pre",text);
      until.onchange = () => { preview.textContent = until.value ? core.knownSources(book(),t,until.value) : text; };
      root.append(preview);
      root.append(button("메모를 텍스트 파일로 받기",() => vault.download(new Blob([preview.textContent],{type:"text/plain;charset=utf-8"}),"모두스-상담메모.txt")));
      note(root,"이 텍스트 파일은 상담에 가져갈 발췌와 질문을 담습니다.");
      if (!inSample) {
        root.append(button("다음에 이어 볼 기록 파일 저장",() => saveBook(t.id)));
        note(root,"원본 PDF와 질문을 다시 열려면 암호화된 .modus 파일을 보관하세요.");
      }
    },null);
  }
  function topicPage() {
    const t = current(), b = book(), side = group("side",el("h2","내 고민"));
    for (const item of b.topics) {
      const pick = button(item.question,() => { selected = item.id; render(); });
      pick.setAttribute("aria-pressed",String(item.id === t.id)); side.append(pick);
    }
    const items = core.sources(b,t);
    const feature = group("feature",el("h2",t.question),
      el("p","연결한 자료 " + items.length + "건　·　확인 대기 " + t.questions.filter(q => !core.liveAnswer(b,q)).length + "건","meta"));
    const content = group("body");
    const add = button(items.length ? "새 자료 연결" : "첫 원본 파일 추가",() => addAsset(t.id),items.length ? "" : "primary");
    const memo = button("상담 준비 메모",() => viewBrief(t),items.length ? "primary" : "");
    const tools = group("tools",...(items.length ? [memo,add] : [add,memo]),
      button("약·음식 근거 찾기",() => { medicine.fromTopic(t); view = "medicine"; render(); }),
      button("고민 다듬기",() => openTopic(true),"link-button"));
    content.append(tools);
    const candidates = b.assets.map(a => [a,core.suggestion(b,t,a)]).filter(([,why]) => why);
    if (candidates.length) {
      const list = section("다시 쓸 수 있는 자료");
      for (const [a,why] of candidates) {
        const row = sourceItem(a);
        row.append(el("p",why),group("row-actions",button("이 고민에 연결",() => linkSource(t,a)),
          button("이번엔 제외",() => updateTopic(v => v.dismissed.push(a.id)),"link-button")));
        list.append(row);
      }
      content.append(list);
    }
    const points = core.analysis(b,t);
    if (points.length) {
      const summary = section("기록을 함께 보면");
      for (const point of points) {
        const refs = el("details"); refs.append(el("summary","근거 " + point.refs.length + "건"));
        for (const key of point.refs) refs.append(sourceItem(lookup(key)));
        const row = group("item",el("strong",point.title),el("p",point.text));
        if (point.type === "test_and_opinion") {
          const excerpts = group("excerpts");
          for (const key of point.refs.slice(0, 3)) {
            const a = lookup(key);
            if (a.quote.length <= 180) excerpts.append(group("excerpt",el("small",core.kinds[a.kind] + "　" + (a.day || "날짜 미상")),el("p",a.quote)));
          }
          if (excerpts.childElementCount) row.append(excerpts);
        }
        row.append(refs); summary.append(row);
      }
      content.insertBefore(summary,tools.nextSibling);
    }
    const chronology = section("연결한 기록");
    if (!items.length) chronology.append(el("p","보관해 둔 자료를 연결하거나 새 자료를 추가하세요."));
    for (const a of items) {
      const row = sourceItem(a);
      row.append(group("row-actions",button(a.kind === "dna" ? "이 검사에 상담 기록 연결" : "관련 소견·메모 추가",() => addAsset(t.id,a.id)),
        button("이 고민에서 빼기",() => showModal("자료 연결 해제","연결 해제",root => {
          note(root,"「" + a.title + "」는 자료함에 남습니다. 이 자료로 답한 질문은 다시 확인 대기로 표시됩니다.");
        },() => updateTopic(v => {
          v.links = v.links.filter(k => k !== a.id);
          v.dismissed.push(a.id);
          for (const q of v.questions) if (q.answer === a.id) { q.answer = ""; delete q.passage; }
        })),"link-button")));
      chronology.append(row);
    }
    const unlinked = b.assets.filter(a => !t.links.includes(a.id));
    if (unlinked.length) chronology.append(button("자료함에서 직접 연결",() => selectSource("기존 자료 다시 쓰기",unlinked,a => linkSource(t,a))));
    content.append(chronology);
    const questions = section("다음에 확인할 점");
    for (const q of t.questions) {
      const answer = lookup(q.answer);
      const status = core.answerState(b,q), pending = status.state === "review";
      const row = group("item",el("small",pending ? "답변 근거 재검토" : answer ? "답변 연결됨" : "확인 대기"),el("strong",q.text));
      if (answer) {
        if (q.passage) row.append(el("p",q.passage,"quote"));
        row.append(el("p",status.reason,"meta"),sourceItem(answer));
        for (const a of status.after) if (a.id !== answer.id) row.append(sourceItem(a));
      }
      const answers = b.assets.filter(a => !core.revised(b,a.id) && !core.disputed(b,a));
      if (answers.length) row.append(button(q.answer ? "답변 자료 바꾸기" : "답변 자료 연결",() => selectAnswer(q,answers),"link-button"));
      questions.append(row);
    }
    questions.append(button("질문 적기",() => showModal("다음에 확인할 질문","질문 저장",
      root => field(root,"확인하고 싶은 내용","text","textarea","",true,500),
      data => updateTopic(v => { if (!core.addQuestion(v,data.get("text"))) say("같은 질문을 이미 보관했습니다."); }))));
    content.append(questions);
    if (t.reviewLog?.length) {
      const log = el("details","","review-history"); log.append(el("summary","확인한 변화 " + t.reviewLog.length + "건"));
      for (const e of t.reviewLog) log.append(el("p",e.at.slice(0,10) + "　" + e.note));
      content.append(log);
    }
    return group("desk-grid",side,group("sheet",feature,content));
  }
  function libraryPage() {
    const searchBox = el("input"); searchBox.type = "search"; searchBox.value = search;
    searchBox.placeholder = "자료 이름, 발췌, 기관, 검색어로 찾기"; searchBox.setAttribute("aria-label","자료 검색");
    const results = group("results");
    function filter() {
      const term = search.trim().normalize("NFKC").toLowerCase();
      const matches = book().assets.filter(a => [a.title,a.quote,a.issuer,core.kinds[a.kind],...a.tags]
        .some(v => v.normalize("NFKC").toLowerCase().includes(term)));
      results.replaceChildren(el("h2","보관한 자료 " + matches.length + "건"));
      if (!matches.length) results.append(el("p",term ? "일치하는 자료가 없습니다." : "검사 보고서, 소견, 공공기관에서 받은 내 자료와 메모를 보관하세요.","muted"));
      for (const a of matches) {
        const row = sourceItem(a), linked = book().topics.filter(t => t.links.includes(a.id));
        if (linked.length) row.append(el("small","다시 사용한 고민 · " + linked.map(t => t.question).join(" / ")));
        const available = book().topics.filter(t => !t.links.includes(a.id));
        const controls=group("record-tools");
        if(!core.revised(book(),a.id))controls.append(button("이 자료에 질문",()=>intelligence.ask(a.id)));
        controls.append(button("관련 소견·메모 추가",()=>addAsset("",a.id)));
        const manage=el("details");
        manage.append(el("summary","자료 관리"),button("이 자료로 새 고민 시작",() => openTopic(false,a)));
        if (available.length) manage.append(button("고민에 연결",() => {
          showModal("이 자료를 다시 쓸 고민","연결",root => {
            options(field(root,"고민 선택","topic","select"),available.map(t => [t.id,t.question]));
          },data => { selected = data.get("topic"); view = "topics"; linkSource(current(),a); });
        }));
        const affected=(book().answers||[]).filter(q=>q.scope===a.id||q.versions.some(v=>v.refs.some(f=>f.id===a.id||f.root===a.id))).map(q=>q.id);
        const affectedActions=(book().actions||[]).filter(item=>affected.includes(item.answer));
        manage.append(button("자료 지우기",() => showModal("자료함에서 지우기","자료 지우기",root => {
          note(root,"「" + a.title + "」와 첨부 원본을 열린 공간에서 지웁니다. 모든 고민에서 이 자료의 연결이 풀립니다. 이전에 받은 보관 파일은 별도로 관리하세요.");
          if(affected.length)check(root,"이 자료를 사용한 질문과 설명 이력 "+affected.length+"건, 거기에 연결된 행동 "+affectedActions.length+"건도 함께 지웁니다.");
          check(root,"자료와 첨부 원본을 이 공간에서 지웁니다.");
        },() => commit(next => {
          next.assets = next.assets.filter(s => s.id !== a.id);
          if(next.answers)next.answers=next.answers.filter(q=>!affected.includes(q.id));
          if(next.actions){next.actions=next.actions.filter(item=>!affected.includes(item.answer));for(const item of next.actions)item.followups=item.followups.filter(id=>id!==a.id);}
          for (const s of next.assets) if (s.revises === a.id) {if(a.revises)s.revises=a.revises;else delete s.revises;}
          for (const s of next.assets) if (s.about === a.id) s.about = "";
          for (const t of next.topics) {
            t.links = t.links.filter(k => k !== a.id); t.dismissed = t.dismissed.filter(k => k !== a.id);
            for (const q of t.questions) if (q.answer === a.id) { q.answer = ""; delete q.passage; }
          }
        })),"link-button"));
        controls.append(manage);row.append(controls);results.append(row);
      }
    }
    searchBox.addEventListener("input",() => { search = searchBox.value; filter(); });
    filter();
    const list=group("library",group("tools",searchBox),results);
    const last=book().assets.at(-1);
    if(!last || inSample || core.revised(book(),last.id))return list;
    const colonCase=Colorectal.kind(last.quote) || (Colorectal.genericPath(last.quote) && Colorectal.graph(book()).nodes.some(n=>n.a.id===last.id));
    if(colonCase && ["medical","public","opinion"].includes(last.kind) && PersonalState.subjectOf(last)==="self"){
      return group("library-view",group("continuation",group("",el("h2","대장검진 기록을 보관했습니다"),el("p",last.title)),
        button("대장검진 카드 열기",()=>openScreeningCard(last.id),"primary")),list);
    }
    const caseType=Endoscopy.kind(last.quote);
    if(caseType && ["medical","public","opinion"].includes(last.kind) && PersonalState.subjectOf(last)==="self"){
      const caseResult=PersonalState.answer(book(),Endoscopy.question,last.id);
      return group("library-view",group("continuation",group("",el("h2",caseResult.notes[0]),el("p",caseResult.notes[1]||last.title)),
        button("위내시경 검사 기록 보기",()=>{view="health";render();focusHeading();},"primary")),list);
    }
    const source=last.about && lookup(last.about);
    const addMemo=["dna","medical","public"].includes(last.kind) && !source;
    const title=source?"연결한 기록으로 무엇을 알아볼까요?":addMemo?"검사받을 때 들은 설명이 있나요?":"이 기록에서 무엇을 알아볼까요?";
    const controls=group("actions");
    if(addMemo)controls.append(button("상담 메모 연결",()=>addAsset("",last.id),"primary"));
    controls.append(button(source?"연결한 기록에 질문하기":"이 기록에 질문하기",()=>intelligence.ask(source?.id || last.id),addMemo?"":"primary"));
    return group("library-view",group("continuation",group("",el("h2",title),
      el("p",source?source.title+" / "+last.title:last.title)),controls),list);
  }
  $("form").addEventListener("submit",async e => {
    e.preventDefault(); if (!modalSubmit || $("submitDialog").disabled) return;
    $("submitDialog").disabled = true; $("closeDialog").disabled = true; $("formError").textContent = "";
    try { await modalSubmit(new FormData($("form"))); $("editor").close(); }
    catch(error) { $("formError").textContent = error.message || "처리하지 못했습니다."; }
    finally { $("submitDialog").disabled = false; $("closeDialog").disabled = false; }
  });
  $("editor").addEventListener("cancel",e => { if ($("submitDialog").disabled) e.preventDefault(); });
  $("editor").addEventListener("close",() => {
    closeResources?.(); closeResources = null; $("fields").replaceChildren(); modalSubmit = null;
    if(focusAfterSave?.isConnected)focusAfterSave.focus();
    focusAfterSave=null;
  });
  $("closeDialog").onclick = () => $("editor").close();
  $("mainAdd").onclick = () => view==="topics" ? openTopic() : addAsset();
  $("startTopic").onclick = () => openTopic(); $("startAsset").onclick = () => addAsset();
  $("startHealthImport").onclick=()=>{view="health";render();focusHeading();intelligence.highwayReview();};
  $("switchDemo").onclick = switchMode;
  $("topicsNav").onclick = () => { view = "topics"; render(); focusHeading(); };
  $("todayNav").onclick = $("brandHome").onclick = () => { view = "today"; say(""); render(); focusHeading(); };
  $("libraryNav").onclick = () => { view = "library"; render(); focusHeading(); };
  function showAnswer(id) {
    view="ask"; render();
    const heading=document.getElementById("answer-"+id);
    if($("editor").open)focusAfterSave=heading;
    else heading?.focus();
  }
  const intelligence=personalWorkspace({el,group,button,field,options,showModal,book,commit,say,sourceDetails,addAsset,showAnswer,
    showLibrary:()=>{view="library";render();focusHeading();},
    showToday:()=>{view="today";render();focusHeading();}});
  $("askNav").onclick=()=>{view="ask";render();focusHeading();};
  $("healthNav").onclick=()=>{view="health";render();focusHeading();};
  const medicine = medicineWorkspace({el,group,button,field,options,showModal,note,book,commit,sourceItem,say,
    openTopic(key) { selected = key; view = "topics"; render(); focusHeading(); }});
  const today = todayWorkspace({el,group,button,book,commit,say,
    openTopic(key) { selected = key; view = "topics"; render(); focusHeading(); }});
  $("medicineNav").onclick = $("startMedicine").onclick = () => { medicine.reset(); view = "medicine"; say(""); render(); focusHeading(); };
  function saveBook(resumeTopic = "") {
    showModal("암호화 파일로 저장","다운로드",root => {
    const pw = field(root,"파일을 열 암호 (8자 이상)","password","password","",true,200); pw.minLength = 8; pw.autocomplete = "new-password";
    field(root,"암호 다시 입력","again","password","",true,200).autocomplete = "new-password";
    note(root,"자료 원본과 고민을 한 파일에 담습니다. 이 암호는 복구할 수 없습니다.");
  }, async data => {
    if (data.get("password") !== data.get("again")) throw Error("두 암호가 다릅니다.");
    const archive = resumeTopic ? {...personal,resumeTopic} : personal;
    const encrypted = await vault.seal(archive,data.get("password"));
    vault.download(new Blob([encrypted],{type:"application/octet-stream"}),"나의-모두스.modus");
    render(); say("암호화 파일 다운로드를 요청했습니다. 다운로드 폴더에서 확인하세요.");
    });
  }
  $("saveVault").onclick = () => saveBook();
  $("openVault").onclick = () => showModal("기록 파일 열기","열기",root => {
    const file = field(root,"보관한 .modus 파일","vault","file","",true); file.accept = ".modus";
    field(root,"보관할 때 정한 암호","password","password","",true,200).autocomplete = "off";
    if (personal.topics.length || personal.assets.length || personal.answers?.length) check(root,"현재 열린 작업 공간을 이 파일로 교체합니다. 필요한 변경 사항은 먼저 저장했습니다.");
  },async data => {
    const f = data.get("vault");
    if (!f?.size || f.size > 48 * 1024 * 1024) throw Error("48 MB 이하의 모두스 파일을 선택하세요.");
    const restored = await vault.unseal(await f.text(),data.get("password"));
    selected = restored.resumeTopic || "";
    delete restored.resumeTopic;
    personal = restored; medicine.reset(); today.reset(); persist();
    view = selected ? "topics" : restored.topics.length ? "today" : "library";
    render(); say(selected ? "상담 메모를 준비하던 고민과 원본을 다시 열었습니다." : "내 기록을 열었습니다.");
  });
  window.addEventListener("beforeunload",e => { if (changed) { e.preventDefault(); e.returnValue = ""; } });
  function openSpace(create) {
    showModal(create?"개인 공간 만들기":"저장한 공간 열기",create?"공간 만들기":"잠금 해제",root=>{
      field(root,"공간 이름","profile","text","",true,48).autocomplete="username";
      const pw=field(root,"공간 암호 (8자 이상)","secret","password","",true,200);pw.minLength=8;pw.autocomplete=create?"new-password":"current-password";
      if(create){field(root,"암호 다시 입력","confirm","password","",true,200).autocomplete="new-password";note(root,"이름에는 문자·숫자·밑줄·붙임표를 사용할 수 있습니다. 암호 분실 시 복구할 수 없습니다.");}
      else options(field(root,"열 저장본","restore","select"),[["current","최근 저장본"],["previous","직전 저장본으로 복구"]]);
    },async d=>{
      const pw=d.get("secret"),name=d.get("profile").trim();
      if(create&&pw!==d.get("confirm"))throw Error("두 암호가 다릅니다.");
      personal=await Device.open(name,pw,create,d.get("restore")==="previous");changed=false;storageError="";selected=personal.resumeTopic||"";delete personal.resumeTopic;
      try{const r=await fetch("/record-terms.json");if(r.ok)PersonalState.setTerms(await r.json());}catch{/* Exact printed labels remain usable offline. */}
      render();say(create?"기기 저장을 시작했습니다.":"저장한 기록과 행동을 다시 열었습니다.");
      focusAfterSave=$("welcome").hidden?$("deskTitle"):$("startAsset");
      if(focusAfterSave===$("deskTitle"))focusAfterSave.tabIndex=-1;
    });
  }
  $("createSpace").onclick=()=>openSpace(true);$("unlockSpace").onclick=()=>openSpace(false);
  $("retrySave").onclick=()=>{storageError="";persist();storageStatus();};
  $("saveAttention").onclick=()=>$("retrySave").focus();
  $("lockSpace").onclick=()=>showModal("개인 공간 잠그기","잠그기",root=>{
    if(storageError)check(root,"저장되지 않은 변경을 백업했으며 이 탭에서 닫습니다.");
    else note(root,"저장을 마친 뒤 암호와 열린 자료를 이 탭에서 지웁니다.");
  },async d=>{
    const confirmed=$("fields").querySelector("input:checked");await writes;
    if(changed&&!confirmed)throw Error("저장하지 못했습니다. 암호화 백업을 받은 뒤 잠가 주세요.");
    try{await Device.lock();}finally{personal=core.empty();changed=false;storageError="";selected="";search="";view="today";medicine.reset();today.reset();say("");render();}
  });
  $("recoverSpace").onclick=()=>showModal("직전 기기 저장본 복구","이전 저장본 복구",root=>check(root,"현재 기록 대신 직전 저장본을 사용합니다."),async()=>{
    await writes;personal=await Device.previous();persist();selected="";medicine.reset();today.reset();render();
  });
  if (location.hash === "#medicine") view = "medicine";
  render();
})();
