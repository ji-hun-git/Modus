/* One owner, reusable sources, many questions. No network or persistence here. */
const HistoryCore = (() => {
  "use strict";
  const kinds = Object.freeze({
    dna: "DNA 검사 보고서", opinion: "의료진 소견 원문", medical: "의료 기록",
    public: "내 공공기관 자료", self: "내가 남긴 메모", reference: "공개 설명서 발췌"
  });
  const id = () => crypto.randomUUID();
  const now = () => new Date().toISOString();
  const dateNames = {sampled:"검체 채취일",visited:"진료일",issued:"발행일"};
  const sourceDateText = a => Object.entries(a.sourceDates || {}).map(([key,value]) => dateNames[key]+" "+value).join(" · ");
  function factDate(a,role) {
    const dates=a.sourceDates||{};
    if(role==="histology" && dates.issued)return {day:dates.issued,dateBasis:dateNames.issued};
    if(["screeningDate","bp","weight","waist"].includes(role)){
      const checkup=typeof CheckupHistory!=="undefined"?CheckupHistory:require("./checkup-history.js");
      const day=checkup.occurrence(a);
      return {day,dateBasis:!day?"시점 미상":role==="screeningDate"?"검진일":"측정 기록일"};
    }
    if(role==="previous")return {day:"",dateBasis:"이전 검사 시점 미상"};
    if(dates.sampled && ["lab","range","specimen","result"].includes(role))return {day:dates.sampled,dateBasis:dateNames.sampled};
    if(dates.visited)return {day:dates.visited,dateBasis:dateNames.visited};
    if(dates.issued)return {day:dates.issued,dateBasis:dateNames.issued};
    return {day:a.day,dateBasis:a.day?"기록 날짜":"시점 미상"};
  }
  const empty = () => ({version: 1, assets: [], topics: []});
  const normalize = text => text.normalize("NFKC").trim().toLowerCase();
  const tags = text => [...new Set(text.split(",").map(normalize).filter(Boolean))];
  const byDate = (a, b) => (a.day || "9999").localeCompare(b.day || "9999") || a.created.localeCompare(b.created);
  const sources = (book, topic) => book.assets.filter(a => topic.links.includes(a.id)).sort(byDate);
  const revised = (book, key) => book.assets.some(a => a.revises === key);
  function disputed(book, asset) {
    let cursor = asset;
    while (cursor?.revises) {
      if (book.assets.some(a => a.id !== cursor.id && a.revises === cursor.revises)) return true;
      cursor = book.assets.find(a => a.id === cursor.revises);
    }
    return false;
  }
  const passages = a => a.quote.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  function fields(a) {
    const result = new Map();
    for (const line of passages(a)) {
      const m = /^([^:：]{1,50})[:：]\s*(\S.*)$/u.exec(line);
      if (!m || result.has(m[1].trim())) return null;
      result.set(m[1].trim(),line);
    }
    return result;
  }
  function correspondingPassage(before,after,line) {
    const old = fields(before), next = fields(after);
    if (!old || !next) return "";
    const key = [...old].find(([,value]) => value === line)?.[0];
    return next.get(key) || "";
  }
  // Closed rewrites preserve all unmatched characters, including negation, tense and units.
  function wording(text) {
    let s = text.normalize("NFC").trim().replace(/[ \t]+/g," ").replace(/([가-힣])\.$/u,"$1");
    s = s.replace(/([가-힣]*)(?:하였습니다|하였다|했습니다)$/u,"$1했다")
      .replace(/되었습니다$|되었다$/u,"됐다")
      .replace(/(^|\s)두\s*번째(?=\s)/gu,"$1둘째");
    const place = /^([가-힣]+)[을를] 보관한 곳은 (첫째|둘째|셋째) 서랍이다$/u.exec(s);
    if (place) return JSON.stringify(["drawer",place[1],place[2]]);
    const stored = /^([가-힣]+)[은는] (첫째|둘째|셋째) 서랍에 보관했다$/u.exec(s);
    if (stored) return JSON.stringify(["drawer",stored[1],stored[2]]);
    return s;
  }
  function equivalentValue(a,b,question) {
    if (a === b) return true;
    if (/표기|소수점|자릿수|정밀도|유효숫자|띄어쓰기|원문 그대로/.test(question)) return false;
    if (wording(a) === wording(b)) return true;
    // Compare the printed magnitude only when both entire cells are simple quantities.
    const quantity = /^([<>≤≥]?)\s*(\d{1,12})(?:\.(\d{1,12}))?\s*(mg\/dL|mg\/L|g\/dL|mmol\/L|IU\/L|U\/L|mmHg|kg|cm|%)$/;
    const x = quantity.exec(a), y = quantity.exec(b);
    return !!x && !!y && x[1] === y[1] && x[2] === y[2] && x[4] === y[4] &&
      (x[3] || "").replace(/0+$/,"") === (y[3] || "").replace(/0+$/,"");
  }
  function adminClaim(line) {
    if (/^(출력 매수|사본 매수|인쇄 부수)[:：]\s*[1-9]\d?\s*(부|매)\.?$/.test(line)) return "copies";
    if (/^보관 (?:위치|장소)[:：]\s*(?:(?:기록지|결과지|사본)(?:는|은|를|을) )?(?:(?:첫째|둘째|셋째|두 번째) )?(?:서랍|서류함|봉투)(?:에 (?:넣었다|보관했다))?\.?$/.test(line)) return "storage";
    if (/^결과지를 받은 (?:날짜|날)(?:은|는) (?:기억(?:이 나지 |나지 )않는다|(?:1[0-2]|[1-9])월 (?:[12]\d|3[01]|[1-9])일이었다)\.?$/.test(line)) return "receipt";
    return "";
  }
  const adminSubjects = {copies:/매수|몇 (?:부|매)|몇 장|부수|인쇄|출력/,storage:/보관|저장|서랍|서류함|봉투|어디|위치/,receipt:/받|수령|전달|수신/};
  function unrelatedAdmin(line,focus) {
    const subject = adminClaim(line);
    return !!subject && !adminSubjects[subject].test(focus);
  }
  function sharedSubject(anchor,other) {
    const words = s => (s.match(/[가-힣A-Za-z0-9]+/g) || []).map(w => w.replace(/(?:으로|에서|에게|에는|은|는|이|가|을|를|와|과|의|에)$/,""))
      .filter(w => w.length >= 2 && !/^(?:상담|기록|결과|검사|자료|처음|방문|확인|이번|함께|했다|기재|검토)$/.test(w));
    const anchorWords = new Set(words(anchor));
    return words(other).some(w => anchorWords.has(w));
  }
  function separateMeasurement(key,other,previous,updated,anchor,question,before,after) {
    if (![before,after].every(a=>a.kind==="medical" && /^PDF \d+쪽 · (?:스캔|항목별) 판독$/.test(a.locator))) return false;
    if (/변화|추세|비교|차이|영향|원인|추이|증감|함께|대비|달라|추가|어떻게 변|오른|내린|나머지|모두|전체|다른|각각/.test(question)) return false;
    const quantity=/[:：]\s*[<>≤≥]?\s*\d+(?:\.\d+)?\s*(?:mg\/dL|g\/dL|IU\/L|U\/L|%|mmol\/L)$/;
    if (![anchor,previous,updated].every(s=>quantity.test(s))) return false;
    const name=k=>k.replace(/ 이전결과$/,"");
    if (!question.includes(name(key))) return false;
    if (name(key)!==name(other)) return !question.includes(name(other));
    if (key.endsWith(" 이전결과")) return /이전|지난/.test(question) && !/이번|현재/.test(question);
    return other.endsWith(" 이전결과") && /이번|현재/.test(question) && !/이전|지난/.test(question);
  }
  function samePassage(before, after, line, question) {
    if (!line) return "";
    if (before.issuer !== after.issuer || before.about !== after.about || before.sourceDates?.visited !== after.sourceDates?.visited ||
        before.sourceDates?.sampled !== after.sourceDates?.sampled ||
        JSON.stringify(before.medicine) !== JSON.stringify(after.medicine) ||
        JSON.stringify(before.unlistedMedicine) !== JSON.stringify(after.unlistedMedicine) ||
        (before.day !== after.day && !(before.sourceDates?.issued === before.day && after.sourceDates?.issued === after.day)))
      return "";
    if (before.quote === after.quote) return "정정본의 발췌 전체가 같습니다.";
    const focus = question+" "+line;
    const old = fields(before), next = fields(after);
    if (!old || !next) {
      const previous = passages(before), current = passages(after);
      if (previous.filter(s => s === line).length !== 1 || current.filter(s => s === line).length !== 1 ||
          new Set(previous).size !== previous.length || new Set(current).size !== current.length) return "";
      const changed = [...previous.filter(s => !current.includes(s)),...current.filter(s => !previous.includes(s))];
      return changed.length && changed.every(s => unrelatedAdmin(s,focus)) ? "연결한 원문은 같고 별도 행정 기록만 바뀌었습니다." : "";
    }
    const key = [...old].find(([,value]) => value === line)?.[0];
    if (!key || !next.has(key)) return "";
    const cell = s => s.slice(s.search(/[:：]/)+1).trim();
    if (!equivalentValue(cell(line),cell(next.get(key)),question)) return "";
    for (const [other,newLine] of next) {
      if (other === key || old.get(other) === newLine) continue;
      if (!old.has(other)) {
        if (!unrelatedAdmin(newLine,focus)) return "";
      } else if (separateMeasurement(key,other,old.get(other),newLine,line,question,before,after)) {
        continue;
      } else if (/(판독 보류|비고|추기|특이사항|정정 사유|참고|유의|추가 사항|기타)/.test(other) ||
          /위 (기재|내용|항목)|앞서|앞 항목|전술한|착오|철회|번복|취소|잘못 기재/.test(newLine) ||
          sharedSubject(line,newLine) ||
          (adminClaim(old.get(other)) && !unrelatedAdmin(newLine,focus))) return "";
    }
    for (const [other] of old) if (!next.has(other) && /판독 보류|비고|추기|특이사항|참고|유의|기타/.test(other)) return "";
    return next.get(key) === line ? "정정본에서도 연결한 항목의 문구가 유지됩니다." :
      "원문 표현이 바뀌었지만 같은 항목에서 확인한 내용은 같습니다.";
  }
  function answerState(book,q) {
    const before = book.assets.find(a => a.id === q.answer);
    if (!before) return {state:"open",reason:"아직 답변 근거를 연결하지 않았습니다.",after:[]};
    const children = new Map();
    for (const a of book.assets) if (a.revises) {
      if (!children.has(a.revises)) children.set(a.revises,[]);
      children.get(a.revises).push(a);
    }
    // Imported archives can contain a citation made before a sibling revision existed.
    let root = before, cursor = before;
    while (cursor.revises) {
      const parent = book.assets.find(a => a.id === cursor.revises);
      if (!parent) break;
      if (children.get(parent.id).length > 1) root = parent;
      cursor = parent;
    }
    const stack = [root], after = [];
    while (stack.length) {
      const a = stack.pop(), next = children.get(a.id);
      if (next) stack.push(...next); else after.push(a);
    }
    if (after.length > 1) return {state:"review",reason:"계보에 서로 다른 정정본이 있습니다.",after};
    if (after[0].id === before.id) return {state:"current",reason:"직접 연결한 답변 근거입니다.",after};
    const reason = samePassage(before,after[0],q.passage,q.text);
    if (reason) return {state:"current",reason,after};
    const newLine = q.passage && correspondingPassage(before,after[0],q.passage);
    return {state:"review",reason:newLine && newLine !== q.passage ? "이 질문에 연결한 항목의 원문이 바뀌었습니다." :
      q.passage ? "정정본에서 같은 근거가 유지되는지 다시 확인하세요." :
      "이전 기록은 자료 전체를 근거로 연결했습니다. 정정본의 근거 행을 선택하세요.",after};
  }
  const liveAnswer = (book,q) => answerState(book,q).state === "current";
  function addQuestion(topic,text) {
    const clean = text.trim();
    if (!clean) throw Error("확인할 질문을 입력하세요.");
    if (topic.questions.some(q => normalize(q.text).replace(/\s+/g," ") === normalize(clean).replace(/\s+/g," "))) return false;
    topic.questions.push({id:id(),text:clean,created:now(),answer:""}); return true;
  }

  function topic(question, keywords) {
    return {id: id(), question, tags: tags(keywords), created: now(), links: [], dismissed: [], questions: []};
  }
  function suggestion(book, concern, asset) {
    if (concern.links.includes(asset.id) || concern.dismissed.includes(asset.id)) return "";
    if (revised(book,asset.id) || asset.revises) return "";
    const linked = sources(book, concern);
    const parent = linked.find(a => a.id === asset.about || a.about === asset.id);
    if (parent) return "연결한 자료 「" + parent.title + "」와 함께 등록한 자료";
    const matches = asset.tags.filter(t => concern.tags.includes(t) || normalize(concern.question).includes(t));
    if (matches.length) return "질문과 겹치는 검색어 · " + matches.join(", ");
    const text = normalize([asset.title, asset.issuer, asset.quote].join(" "));
    const phrase = concern.tags.find(t => text.includes(t));
    if (phrase) return "자료의 제목·출처·발췌에 있는 검색어 · " + phrase;
    if (asset.kind === "dna" && /dna|유전자|유전체/i.test(concern.question)) return "질문에서 언급한 DNA 검사 종류와 일치";
    return "";
  }
  function analysis(book, concern) {
    const items = sources(book, concern).filter(a => !revised(book,a.id) && !disputed(book,a));
    const insights = [];
    for (const dna of items.filter(s => s.kind === "dna")) {
      const opinions = items.filter(s => s.kind === "opinion" && s.about === dna.id);
      const memories = items.filter(s => s.kind === "self" && s.about === dna.id);
      const later = opinions.filter(s => s.day).at(-1);
      insights.push({type: "test_and_opinion", title: "검사와 당시 설명",
        text: opinions.length ? "이 검사에 연결한 의료진 소견 원문을 함께 볼 수 있습니다." :
          sources(book,concern).some(a => a.kind === "opinion" && a.about === dna.id && (revised(book,a.id) || disputed(book,a))) ?
          "이 검사에 연결한 소견에 정정이 있어 확인이 필요합니다." :
          memories.length ? "검사에 관한 당시 기억이 있습니다. 이 고민에 연결한 의료진 소견 원문은 아직 없습니다." :
          "검사 원문이 있습니다. 이 고민에 연결한 당시 설명은 아직 없습니다.",
        refs: [dna, ...opinions, ...memories].map(s => s.id)});
      if (later) {
        const recent = items.filter(s => s.day > later.day && !["dna", "opinion"].includes(s.kind));
        if (recent.length) insights.push({title: "소견 작성 뒤에 생긴 기록",
          text: later.day + " 소견 이후 날짜의 자료가 " + recent.length + "건 있습니다. 다음 상담에서 함께 살펴볼 수 있습니다.",
          refs: [later.id, ...recent.map(s => s.id)]});
      }
    }
    if (!insights.length && items.length) {
      const dated = items.filter(s => s.day);
      const text = dated.length ? dated[0].day + "부터 " + dated.at(-1).day + "까지 날짜가 확인되는 기록 " + dated.length + "건이 있습니다." :
        "연결한 자료의 발생일이 알려지지 않아 순서를 정할 수 없습니다.";
      insights.push({title: "연결된 기록의 범위", text, refs: (dated.length ? dated : items).map(s => s.id)});
    }
    const undated = items.filter(s => !s.day);
    if (items.some(s => s.day) && undated.length) insights.push({title: "날짜를 확인할 자료",
      text: "발생일을 알 수 없어 시간순 비교에서 제외한 기록입니다.", refs: undated.map(s => s.id)});
    return insights;
  }
  function brief(book, concern) {
    const items = sources(book, concern);
    const find = key => book.assets.find(s => s.id === key);
    const lines = [concern.question, "", "연결한 기록"];
    for (const a of items) {
      lines.push((a.day || "발생일 미상") + " · " + kinds[a.kind] + " · " + a.title,
        ...(revised(book,a.id) ? ["이전 판본 · 정정 기록이 있습니다."] : []),
        ...(disputed(book,a) ? ["상충하는 정정본 · 원문 대조가 필요합니다."] : []),
        a.issuer + (a.locator ? " · " + a.locator : ""), ...(a.sourceDates ? [sourceDateText(a)] : []), a.quote, "");
    }
    for (const line of analysis(book, concern)) {
      lines.push(line.title, line.text, "근거 · " + line.refs.map(key => find(key).title).join(", "), "");
    }
    if (concern.questions.length) lines.push("상담에서 확인할 점");
    for (const q of concern.questions) {
      const answer = find(q.answer);
      const status = answerState(book,q);
      lines.push(q.text, answer ? (status.state === "review" ? "답변 근거 재검토 · " : "연결한 답변 · ") +
        answer.title + " · " + (q.passage || answer.quote) : "확인 대기");
      if (answer && status.after.some(a => a.id !== answer.id)) lines.push(status.reason,
        ...status.after.map(a => "대조 판본 · "+a.title+" · "+(a.locator || a.issuer)));
      lines.push("");
    }
    return lines.join("\n").trim();
  }
  function knownSources(book,t,day) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(Date.parse(day)) ||
        new Date(day).toISOString().slice(0,10) !== day) throw Error("기준 날짜를 확인하세요.");
    const end = Date.parse(day + "T23:59:59.999+09:00");
    const known = book.assets.filter(a => Date.parse(a.created) <= end && (!a.day || a.day <= day));
    const visible = known.filter(a => t.links.includes(a.id)).sort(byDate);
    const lines = [t.question, day + "까지 발생하고 보관한 자료 (한국 시간)", "현재 이 고민에 연결된 자료에서 조회했습니다.", ""];
    if (!visible.length) lines.push("이 기준일까지 보관한 원문을 찾지 못했습니다.");
    for (const a of visible) {
      const status = revised({assets:known},a.id) ? " · 당시 정정 기록 있음" : "";
      lines.push((a.day || "발생일 미상") + " · " + a.title + status,
        a.issuer + (a.locator ? " · " + a.locator : ""), ...(a.sourceDates ? [sourceDateText(a)] : []),
        a.quote, "보관 " + a.created, "");
    }
    return lines.join("\n").trim();
  }
  function example() {
    const book = empty();
    const a = (key, kind, day, title, issuer, quote, keywords, about = "") => ({
      id: key, kind, day, title, issuer, quote, tags: keywords, about, file: null, locator: "",
      created: "2026-12-02T00:00:00.000Z"
    });
    book.assets = [
      a("dna-2022", "dna", "2022-05-18", "처음 받은 DNA 검사 보고서", "가상 검사기관",
        "검사 항목 ‘카페인 대사’. 결과표와 검사 범위는 3쪽에 수록.", ["dna", "카페인"]),
      a("note-2022", "opinion", "2022-06-03", "검사 후 첫 상담 소견", "가상 상담기록",
        "당시 상담에서는 검사 범위를 설명했다. 수면 일지와 함께 검토한 기록은 없다.", ["dna"], "dna-2022"),
      a("diary", "self", "2026-11-24", "올가을 남긴 수면 메모", "직접 작성",
        "요즘 잠든 시각을 적기 시작했다. 다음 상담 때 예전 검사도 가져가고 싶다.", ["수면"]),
      a("claims", "public", "2026-11-26", "공공기관에서 확인한 진료 내역", "가상 본인 열람 내역",
        "11월 26일 외래 이용 내역 한 건. 상담 내용은 기재되지 않음.", ["상담"])
    ];
    book.assets[0].locator = "결과표 3쪽";
    const med = a("medicine-note","self","2026-11-28","약 봉투를 보고 남긴 메모","가상 본인 메모",
      "봉투에 두스카정이라고 적혀 있다. 그날 실제로 복용했는지는 기억이 나지 않는다.",["두스카정"]);
    med.medicine = {item:"200502014", status:"unknown"};
    book.assets.push(med);
    const first = topic("지난 DNA 검사와 수면 일지를 다음 상담에 가져가고 싶다", "dna, 수면, 상담");
    first.links.push("dna-2022", "note-2022", "diary");
    first.questions.push({id:id(), text:"지난 상담에서 어디까지 설명을 들었고, 이번에 새로 물어볼 점은 무엇일까?", answer:"", created:now()});
    const second = topic("기관별로 흩어진 상담 이력을 한 번에 돌아보고 싶다", "상담, dna");
    second.links.push("claims");
    book.topics.push(first, second);
    return book;
  }

  // Remove one record and every reference to it, so the space still validates afterwards.
  function removeAsset(book, removed) {
    const record = book.assets.find(s => s.id === removed);
    if (!record) return book;
    const affected = (book.answers || []).filter(q => q.scope === removed ||
      q.versions.some(v => v.refs.some(f => f.id === removed || f.root === removed))).map(q => q.id);
    book.assets = book.assets.filter(s => s.id !== removed);
    if (book.answers) book.answers = book.answers.filter(q => !affected.includes(q.id));
    if (book.actions) {
      book.actions = book.actions.filter(item => !affected.includes(item.answer));
      for (const item of book.actions) item.followups = item.followups.filter(k => k !== removed);
    }
    if (book.colonDecisions) book.colonDecisions = book.colonDecisions.filter(d => d.child !== removed && d.parent !== removed);
    for (const s of book.assets) if (s.revises === removed) { if (record.revises) s.revises = record.revises; else delete s.revises; }
    for (const s of book.assets) if (s.about === removed) s.about = "";
    for (const t of book.topics) {
      t.links = t.links.filter(k => k !== removed); t.dismissed = t.dismissed.filter(k => k !== removed);
      for (const q of t.questions) if (q.answer === removed) { q.answer = ""; delete q.passage; }
    }
    return book;
  }

  // A restored portable file is untrusted even after successful decryption.
  function validate(book) {
    const fail = () => { throw new Error("지원하지 않거나 손상된 모두스 기록입니다."); };
    const str = (s, max, required = false) => typeof s === "string" && s.length <= max && (!required || !!s.trim());
    const arr = (x, n) => Array.isArray(x) && x.length <= n;
    const identifier = x => str(x, 80, true) && /^[a-zA-Z0-9-]+$/.test(x);
    const ids = xs => new Set(xs).size === xs.length && xs.every(identifier);
    const date = s => /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s)) && new Date(s).toISOString().slice(0, 10) === s;
    const instant = s => str(s, 30, true) && /^\d{4}-\d{2}-\d{2}T/.test(s) && Number.isFinite(Date.parse(s));
    const keywords = x => arr(x, 30) && x.every(t => str(t, 80, true));
    if (!book || book.version !== 1 || !arr(book.assets, 1000) || !arr(book.topics, 200)) fail();
    if (!ids(book.assets.map(s => s.id)) || !ids(book.topics.map(t => t.id))) fail();
    if (book.resumeTopic !== undefined && !book.topics.some(t => t.id === book.resumeTopic)) fail();
    const keys = new Set(book.assets.map(s => s.id));
    const records = new Map(book.assets.map(s => [s.id,s]));
    if(book.colonDecisions!==undefined && (!arr(book.colonDecisions,1000) ||
        book.colonDecisions.some(d=>!d || !keys.has(d.child) || (d.parent!=="" && (!keys.has(d.parent) || d.parent===d.child)) || !instant(d.at)) ||
        new Set(book.colonDecisions.map(d=>d.child)).size!==book.colonDecisions.length))fail();
    let attachmentSize = 0;
    const received=new Set(),accessions=new Set();
    for (const s of book.assets) {
      if(s.healthwayMatch!==undefined && (!s.file || !s.healthway || !["owner","exact"].includes(s.healthwayMatch)))fail();
      if(s.healthway!==undefined){
        if(!arr(s.healthway,30) || !s.healthway.length || (s.subject||"self")!=="self" || !["medical","public","opinion"].includes(s.kind))fail();
        // Structure only. The match was decided when the owner imported it; re-running
        // matching heuristics here would lock owners out whenever those rules change.
        for(const resource of s.healthway){
          const identifier=resource?.identifier?.[0];
          if(!["Observation","Procedure","DiagnosticReport"].includes(resource?.resourceType) ||
             !identifier || !str(identifier.system,300,true) || !str(identifier.value,80,true) ||
             !/^[A-Za-z0-9.-]{1,64}$/.test(resource.id||""))fail();
          const key=resource.resourceType+"/"+resource.id;
          const accession=JSON.stringify([resource.resourceType,identifier.system,identifier.value]);
          if(received.has(key) || accessions.has(accession))fail();
          received.add(key);accessions.add(accession);
        }
      }
      if (s.subject!==undefined && !["self","family","other"].includes(s.subject)) fail();
      if (s.study!==undefined && !["","dtc","clinical","pgx","tumor","cancer"].includes(s.study)) fail();
      if (s.excerptModel !== undefined && !str(s.excerptModel,150,true)) fail();
      if (s.sourceDates !== undefined && (!s.sourceDates || typeof s.sourceDates !== "object" ||
          Array.isArray(s.sourceDates) || !Object.keys(s.sourceDates).length ||
          Object.entries(s.sourceDates).some(([key,value]) => !Object.hasOwn(dateNames,key) || !date(value)))) fail();
      if (s.revises !== undefined) {
        const path = new Set([s.id]);
        let cursor = s;
        while (cursor.revises !== undefined) {
          const parent = records.get(cursor.revises);
          if (!parent || path.has(parent.id) || parent.kind !== s.kind || parent.issuer !== s.issuer || (parent.subject||"self")!==(s.subject||"self") ||
              Date.parse(parent.created) > Date.parse(cursor.created)) fail();
          path.add(parent.id); cursor = parent;
        }
      }
      if (!Object.hasOwn(kinds, s.kind) || !str(s.day, 10) || (s.day && !date(s.day)) || !instant(s.created)
        || !str(s.title, 160, true) || !str(s.issuer, 180, true) || !str(s.quote, 12000, true)
        || !str(s.locator, 200) || !keywords(s.tags) || !(s.about === "" || (keys.has(s.about) && s.about !== s.id))) fail();
      if (s.medicine !== undefined && (s.kind !== "self" || !s.day ||
          typeof s.medicine?.item !== "string" || !/^\d{9}$/.test(s.medicine.item) ||
          !["current","past","unknown"].includes(s.medicine.status))) fail();
      if (s.unlistedMedicine !== undefined && (s.kind !== "self" || !s.day || s.medicine !== undefined ||
          !str(s.unlistedMedicine?.name,125,true) || !["current","past","unknown"].includes(s.unlistedMedicine.status))) fail();
      if (s.labelLookup !== undefined) {
        const r = s.labelLookup;
        if (s.kind !== "reference" || !r || !str(r.product,9,true) || !/^\d{9}$/.test(r.product) ||
            !str(r.against,32,true) || !/^(?:\d{9}|[a-z]{2,32})$/.test(r.against) ||
            r.product === r.against || !instant(r.retrieved) ||
            (r.fingerprint !== undefined && !/^[a-f0-9]{64}$/.test(r.fingerprint))) fail();
      }
      if (s.file !== null) {
        const f = s.file;
        if (!f || !str(f.name, 255, true) || !str(f.data, 12 * 1024 * 1024, true) ||
          !/^(?:[A-Za-z0-9+/]+={0,2})$/.test(f.data) || f.data.length % 4 || !/^[a-f0-9]{64}$/.test(f.hash)) fail();
        attachmentSize += f.data.length;
      }
    }
    if (attachmentSize > 32 * 1024 * 1024) throw new Error("첨부 원본의 합계가 보관 파일 한도(약 24 MB)를 넘습니다.");
    for (const t of book.topics) {
      if (t.state !== undefined && !["open","closed"].includes(t.state)) fail();
      if (t.delivery !== undefined && !["normal","quiet"].includes(t.delivery)) fail();
      if (t.localReview !== undefined && typeof t.localReview !== "boolean") fail();
      if (t.reviewLog !== undefined && (!arr(t.reviewLog,1000) || t.reviewLog.some(e => !e ||
          !str(e.key,100000,true) || !instant(e.at) || !str(e.note,250,true)) ||
          new Set(t.reviewLog.map(e => e.key)).size !== t.reviewLog.length)) fail();
      if (!str(t.question, 350, true) || !instant(t.created) || !keywords(t.tags) ||
        ![t.links,t.dismissed].every(list => arr(list, 1000) && ids(list) && list.every(k => keys.has(k))) ||
        t.links.some(k => t.dismissed.includes(k)) || !arr(t.questions, 200) || !ids(t.questions.map(q => q.id))) fail();
      for (const q of t.questions) if (!str(q.text, 500, true) || !instant(q.created) ||
        !(q.answer === "" || t.links.includes(q.answer)) ||
        (q.passage !== undefined && (!q.answer || !str(q.passage,12000,true) ||
          passages(records.get(q.answer)).filter(line => line === q.passage).length !== 1))) fail();
    }
    const sessions=book.answers ?? [], actions=book.actions ?? [];
    if (!arr(sessions,200)||!arr(actions,400)||!ids(sessions.map(s=>s.id))||!ids(actions.map(a=>a.id))) fail();
    const versions=new Map();
    for (const s of sessions) {
      if (!str(s.text,500,true)||!(s.scope===""||keys.has(s.scope))||!arr(s.versions,60)||!s.versions.length) fail();
      for (const v of s.versions) {
        if (!instant(v.at)||!arr(v.refs,500)||!arr(v.notes,40)||!v.notes.every(n=>str(n,700,true))) fail();
        for (const r of v.refs) {
          const source=records.get(r.id);
          if (!source||!keys.has(r.root)||!Number.isInteger(r.line)||r.line<1||passages(source)[r.line-1]!==r.quote||
              !["key","role","value","authority","study","subject","day","title","issuer","locator"].every(k=>str(r[k],12000))) fail();
          let ancestor=source;while(ancestor.revises)ancestor=records.get(ancestor.revises);
          const timing=factDate(source,r.role),legacyDay=source.sourceDates?.sampled||source.sourceDates?.visited||source.day;
          if(r.eventDay!==undefined || r.eventPlace!==undefined){
            const h=typeof CheckupHistory!=="undefined"?CheckupHistory:require("./checkup-history.js");
            if(r.eventDay!==h.occurrence(source) || (r.eventPlace!==undefined && r.eventPlace!==h.place(r,source)))fail();
          }
          if(r.root!==ancestor.id||r.title!==source.title||r.issuer!==source.issuer||
              (r.dateBasis===undefined?r.day!==legacyDay:(r.day!==timing.day||r.dateBasis!==timing.dateBasis))||
              r.authority!==(source.kind==="self"?"본인 기록":source.kind==="reference"?"공개 자료":"확인한 문서"))fail();
        }
      }
      if((s.seen!==undefined && !str(s.seen,300000)) || (s.publicStatus!==undefined && !str(s.publicStatus,1000)) ||
         (s.publicFailure!==undefined && typeof s.publicFailure!=="boolean")) fail();
      versions.set(s.id,s.versions.length);
    }
    for(const a of actions) if (!versions.has(a.answer)||!Number.isInteger(a.version)||a.version<0||a.version>=versions.get(a.answer)||
      !str(a.text,500,true)||!str(a.when,180)||!["내가 선택","의료진 기록","기관 문서"].includes(a.owner)||
      !["open","done"].includes(a.state)||!instant(a.created)||!arr(a.followups,200)||!ids(a.followups)||!a.followups.every(k=>keys.has(k))) fail();
    for(const a of actions) if(a.planRef && (a.owner==="내가 선택"||!sessions.find(s=>s.id===a.answer).versions[a.version].refs.some(f=>
      f.root===a.planRef.root&&f.line===a.planRef.line&&f.role==="plan"&&f.authority==="확인한 문서"&&f.value===a.text))) fail();
    return book;
  }
  return {wording, factDate, id, now, kinds, tags, empty, topic, sources, revised, disputed, passages, correspondingPassage, answerState, liveAnswer, addQuestion, suggestion, analysis, brief, sourceDateText, knownSources, example, removeAsset, validate};
})();
if (typeof module !== "undefined") module.exports = HistoryCore;
