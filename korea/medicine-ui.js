function medicineWorkspace(ui) {
  const {el, group, button, field, options, showModal, note, book, commit, sourceItem, openTopic, say} = ui;
  const med = Medicine, core = HistoryCore;
  let data = null, item = "", other = "", tab = "medicine", originTopic = "";

  function reset() { item = ""; other = ""; tab = "medicine"; originTopic = ""; }
  function fromTopic(topic) {
    reset(); originTopic = topic.id;
    const ids = new Set(book().assets.filter(a => a.medicine && topic.links.includes(a.id)).map(a => a.medicine.item));
    if (ids.size === 1) [item] = ids;
  }
  function revisit(a, topicId) {
    reset(); originTopic = topicId || "";
    item = a.labelLookup.product; other = a.labelLookup.against;
  }
  function publicLink(p) {
    const a = el("a", "식약처 원문 ↗");
    a.href = med.sourceUrl(p.id); a.target = "_blank"; a.rel = "noopener noreferrer";
    return a;
  }
  function productLine(p) { return p.name + " · " + p.maker + " · " + p.id; }

  function recordProduct() {
    if (!data) return;
    showModal("내 약 기록 남기기","기록 보관",root => {
      const product = options(field(root,"약 봉투와 대조한 제품","item","select","",true),
        [["","제품 선택"],...data.products.map(p => [p.id, productLine(p)]),["unlisted","목록에 없는 제품 직접 기록"]]);
      product.value = item;
      const free = field(root,"약 봉투에 적힌 제품명·함량·제형","unlistedName","text","",false,125);
      function toggle() { free.parentElement.hidden = product.value !== "unlisted"; free.required = !free.parentElement.hidden; }
      product.onchange = toggle; toggle();
      field(root,"복용 여부를 확인한 날짜","day","date","",true);
      options(field(root,"그 날짜의 상태","status","select"),Object.entries(med.statuses)).value = "unknown";
      options(field(root,"대조한 내 자료 (선택)","about","select"),
        [["","직접 확인"],...book().assets.filter(a => a.kind !== "reference").map(a => [a.id,a.title])]);
      field(root,"어디에서 무엇을 확인했나요?","quote","textarea","",true,2000);
      note(root,"처방전이나 영수증만 있다면 복용 여부를 미확인으로 남길 수 있습니다.");
    },form => {
      const p = data.products.find(p => p.id === form.get("item"));
      const name = p?.name || String(form.get("unlistedName") || "").trim();
      if (!name) throw Error("봉투의 제품명을 적어 주세요.");
      const status = form.get("status"), day = form.get("day");
      const asset = {id:core.id(),kind:"self",day,created:core.now(),title:name + " · " + med.statuses[status],
        issuer:"직접 기록",quote:form.get("quote").trim(),locator:"",about:form.get("about"),
        tags:[name.slice(0,80)],file:null};
      if (p) { asset.medicine = {item:p.id,status}; item = p.id; }
      else { asset.unlistedMedicine = {name,status}; item = ""; }
      commit(b => b.assets.push(asset));
      say(p ? "날짜와 복용 상태를 자료함에 보관했습니다." : "제품명과 복용 상태를 보관했습니다. 이 제품의 공식 설명서 연결은 미확인입니다.");
    });
  }

  function saveResult(result) {
    const label = result.second?.name || result.term.label;
    const title = result.p.name + "과 " + label + "에 관해 확인하고 싶다";
    const originals = med.linkedRecords(book(),result);
    showModal("내 고민에 근거 남기기","근거와 질문 보관",root => {
      options(field(root,"어느 고민에 남길까요?","topic","select"),
        [["","새 고민 만들기"],...book().topics.map(t => [t.id,t.question])]).value = originTopic;
      field(root,"약사나 의료진에게 확인하고 싶은 점","question","textarea",title,true,350);
      if (originals.length) note(root,"함께 연결할 내 기록 · " + originals.map(a => a.day + " " + a.title).join(" / "));
      note(root,"조회한 날짜, 설명서 판본과 근거 문구를 함께 보관합니다.");
    }, async form => {
      const question = form.get("question").trim();
      const text = med.evidenceText(result,data);
      const fingerprint = await Review.fingerprint(result);
      if (!question) throw Error("확인할 점을 입력하세요.");
      const key = form.get("topic") || core.id();
      commit(b => {
        let t = b.topics.find(t => t.id === key);
        if (!t) { t = core.topic(question, result.p.name + "," + label); t.id = key; b.topics.push(t); }
        let a = b.assets.find(a => a.kind === "reference" && a.quote === text);
        if (!a) {
          a = {id:core.id(),kind:"reference",day:data.retrieved.slice(0,10),created:core.now(),
            title:result.p.name + " × " + label,issuer:"식품의약품안전처",quote:text,
            locator:"e약은요 · 품목 " + [result.p.id,result.second?.id].filter(Boolean).join(" / "),about:"",
            tags:[result.p.name,label],file:null,labelLookup:{product:result.p.id,against:other,retrieved:data.retrieved,fingerprint}};
          b.assets.push(a);
        }
        const ids = [a.id,...originals.map(a => a.id)];
        t.links = [...new Set([...t.links,...ids])];
        t.dismissed = t.dismissed.filter(id => !ids.includes(id));
        core.addQuestion(t,question);
      });
      openTopic(key);
      say("질문과 조회 당시의 근거를 연결했습니다.");
    });
  }

  function results(result) {
    const panel = group("sheet label-output");
    const header = group("feature",el("h2",result.p.name + " × " + (result.second?.name || result.term.label)));
    const body = group("body");
    if (result.second) {
      body.append(el("h3","두 약에 적힌 주성분"),el("p",result.shared.length ?
        "공통 주성분 · " + result.shared.join(", ") : "두 원료표에서 같은 이름의 주성분을 찾지 못했습니다."));
      for (const p of [result.p,result.second]) body.append(group("item",el("strong",p.name),
        el("p",p.ingredients.join(" · ")),el("small","원료표 확인 " + p.ingredientsChecked),publicLink(p)));
    }
    body.append(el("h3","설명서에서 확인한 문구"));
    if (!result.hits.length) body.append(el("p","조회한 세 항목에서 관련 표현을 찾지 못했습니다. 함께 먹거나 복용해도 되는지는 미확인입니다.","quote"));
    for (const hit of result.hits) {
      const p = hit.id === result.p.id ? result.p : result.second;
      body.append(group("item",el("small",hit.name + " · " + hit.heading),el("p",hit.quote,"quote"),
        group("label-cite",el("small","수정일 " + (hit.updated || "미제공") + " · 찾은 표현 ‘" + hit.found.join(", ") + "’"),publicLink(p))));
    }
    if (!result.hits.length) body.append(publicLink(result.p));
    const records = med.linkedRecords(book(),result);
    body.append(el("h3","이 약에 연결한 내 기록"));
    if (!records.length) body.append(el("p","연결한 복용 기록이 없습니다. 약 봉투를 보고 확인한 날짜와 복용 여부를 남길 수 있습니다.","muted"));
    for (const a of records) body.append(sourceItem(a));
    body.append(group("actions",button("내 고민에 근거 남기기",() => saveResult(result),"primary"),
      button("내 약 기록 남기기",recordProduct)));
    panel.append(header,body); return panel;
  }

  function productPage() {
    const root = group("label-page");
    const info = el("p","공개 품목 목록을 불러오는 중입니다.","muted");
    root.append(info); info.setAttribute("role","status");
    function draw() {
      if (!root.isConnected) return;
      const pane = group("label-controls");
      const list = [["","약 봉투에 적힌 제품 선택"],...data.products.map(p => [p.id,productLine(p)])];
      const use = options(field(pane,"확인할 제품","product","select"),list);
      use.value = item;
      const peer = options(field(pane,"함께 확인할 음식·성분 또는 다른 제품","against","select"),
        [["","함께 확인할 항목 선택"],...Object.entries(med.terms).map(([id,t]) => [id,t.type + " · " + t.label]),
        ...data.products.filter(p => p.id !== item).map(p => [p.id,"다른 제품 · " + p.name + " · " + p.id])]);
      peer.value = other;
      const sample = button("두스카정과 우유로 조회",() => { item = "200502014"; other = "milk"; draw(); },"link-button");
      const saved = book().assets.filter(a => a.medicine && data.products.some(p => p.id === a.medicine.item));
      pane.append(group("actions",sample,button("내 약 기록 남기기",recordProduct,"link-button")));
      if (saved.length) {
        const choices = group("chips");
        for (const a of saved) choices.append(button(a.day + " · " + a.title,() => {
          item = a.medicine.item; if (other === item) other = ""; draw();
        }));
        pane.append(el("h3","내 기록에서 제품 선택"),choices);
      }
      const source = data.source === "api" ? "e약은요 API" : "식약처 공개 XML";
      const sync = data.sync === "unavailable" ? "자동 갱신 실패 · 보관 중인 판본 사용" :
        data.sync === "updated" ? "자동 갱신 연결됨" : "오프라인 보관본";
      pane.append(el("p",source + " · 수집 " + data.retrieved.slice(0,10) + " · " + sync,"label-stamp"));
      const result = med.check(data,item,other);
      const explanation = group("sheet label-guide",el("h2","약 봉투와 식탁 사이"),
        el("p","같은 브랜드에도 다른 성분과 제형이 있습니다. 포장의 제품명과 품목을 고르면 식약처 설명서에서 함께 확인할 문장을 찾아드립니다."),
        el("p","제품 두 개를 고르면 원료표의 공통 주성분도 볼 수 있습니다. 개인의 복용 가능 여부는 복용 중인 다른 약과 알레르기까지 확인해야 합니다.","muted"),
        el("small","현재 수록한 국내 일반의약품 " + data.products.length + "개 · 식약처 e약은요"));
      root.replaceChildren(pane,result ? results(result) : explanation);
      use.onchange = () => { item = use.value; if (other === item) other = ""; draw(); root.querySelector('[name="against"]').focus(); };
      peer.onchange = () => { other = peer.value; draw(); root.querySelector('[name="against"]').focus(); };
    }
    (async () => {
      try {
        const response = await fetch("labels.json",{credentials:"omit",cache:"no-store",referrerPolicy:"no-referrer"});
        if (!response.ok) throw Error();
        const next = med.catalog(await response.json());
        if (!root.isConnected) return;
        data = next; draw();
      } catch {
        if (!root.isConnected) return;
        info.textContent = "식약처 품목 목록을 열지 못했습니다. 약·음식 확인 탭을 다시 열어 주세요.";
      }
    })();
    return root;
  }
  function foodPage() {
    const panel = group("label-controls"), output = group("sheet label-guide",el("h2","포장지에 어떻게 적혀 있나요?"),
      el("p","관심 있는 성분이 원재료에 적혀 있는지, 같은 제조시설에 관한 문구에만 등장하는지 나누어 살펴보세요. 입력한 원문은 이 탭에서만 대조합니다."));
    const name = field(panel,"식품명","foodName","text","",true,120);
    const term = field(panel,"내가 확인하려는 표시 단어","foodTerm","text","",true,60);
    term.placeholder = "예: 우유";
    const contents = field(panel,"포장의 원재료·알레르기 표시 원문","contents","textarea","",false,2500);
    const facility = field(panel,"같은 제조시설·혼입 가능성에 관한 표시","facility","textarea","",false,2000);
    const origins = options(field(panel,"이 단어를 확인하게 된 내 자료 (선택)","origin","select"),
      [["","직접 선택"],...book().assets.filter(a => a.kind !== "reference").map(a => [a.id,a.title])]);
    const guide = el("a","식약처 알레르기 표시 안내 ↗");
    guide.href = "https://www.foodsafetykorea.go.kr/portal/board/boardDetail.do?bbs_no=bbs001&menu_grp=MENU_NEW01&menu_no=3120&ntctxt_no=1091412";
    guide.target = "_blank"; guide.rel = "noopener noreferrer";
    function inspect() {
      const word = term.value.trim(), food = name.value.trim();
      if (!food || !word || !(contents.value.trim() || facility.value.trim())) {
        say("식품명, 확인하려는 단어와 한 곳 이상의 표시 원문을 입력하세요."); return;
      }
      say("");
      const hits = med.foodMentions(word,contents.value,facility.value);
      const body = group("body",el("h3",hits.length ? "선택한 단어가 있는 줄" : "입력한 표시에서 이 단어를 찾지 못했습니다."));
      for (const h of hits) body.append(group("item",el("small",h.field),el("p",h.quote,"quote")));
      body.append(el("p","입력한 글자와 일치하는 줄만 보여줍니다. ‘무첨가’ 같은 표현은 문장 전체를 읽어야 하며, 적합성이나 알레르기 유무는 이 비교로 판정할 수 없습니다.","muted"),guide);
      const origin = origins.value;
      const raw = "내가 확인한 단어 · " + word + "\n원재료·알레르기 표시\n" + (contents.value || "기록 없음") +
        "\n제조시설·혼입 가능성 표시\n" + (facility.value || "기록 없음");
      body.append(group("actions",button("내 고민에 포장 표시 남기기",() => {
        const t = core.topic(food + "의 ‘" + word + "’ 표시를 확인하고 싶다",word);
        const a = {id:core.id(),kind:"self",day:"",created:core.now(),title:food + " 포장 표시",issuer:"내가 옮긴 제품 포장",
          quote:raw,locator:"제품 포장",tags:[word],about:origin,file:null};
        const target = originTopic || t.id;
        commit(b => {
          b.assets.push(a);
          let dest = b.topics.find(q => q.id === target);
          if (!dest) { dest = t; b.topics.push(t); }
          dest.links.push(a.id);
          if (origin && !dest.links.includes(origin)) dest.links.push(origin);
          dest.dismissed = dest.dismissed.filter(id => !dest.links.includes(id));
          core.addQuestion(dest,food + "의 ‘" + word + "’ 표시를 내 상황에서 어떻게 해석하면 될까?");
        }); openTopic(target);
        say("포장 원문과 다음에 확인할 질문을 보관했습니다.");
      },"primary")));
      output.className = "sheet label-output";
      output.replaceChildren(group("feature",el("h2",food + " × " + word)),body);
    }
    for (const node of [name,term,contents,facility,origins]) node.addEventListener("input",() => {
      output.className = "sheet label-guide"; output.replaceChildren(el("h2","바뀐 포장 표시를 다시 대조하세요."));
    });
    panel.append(button("포장 표시 대조",inspect,"primary"));
    return group("label-page",panel,output);
  }
  function page() {
    const container = group("checker"), tabs = group("label-tabs"), area = group("checker-content");
    const controls = [["medicine","약 설명서"],["food","식품 포장 표시"]].map(([id,title]) => {
      const control = button(title,() => { tab = id; say(""); draw(); });
      tabs.append(control); return [id,control];
    });
    function draw() {
      for (const [id,control] of controls) control.setAttribute("aria-pressed",String(id === tab));
      area.replaceChildren(tab === "medicine" ? productPage() : foodPage());
    }
    container.append(tabs,area); draw(); return container;
  }
  return {page,reset,fromTopic,revisit};
}
