/* Bounded Korean terminology and read-only evidence traversal. */
const Medicine = (() => {
  const sections = {intrcQesitm:"약·음식 상호작용", atpnWarnQesitm:"사용 전 경고", atpnQesitm:"사용상 주의사항"};
  const statuses = {current:"당시 복용 중", past:"당시 복용 종료", unknown:"복용 여부 미확인"};
  const terms = {
    milk:{label:"우유", type:"음식·음료", words:["우유"]},
    alcohol:{label:"술 · 알코올", type:"음식·음료", words:["음주","알코올"]},
    grapefruit:{label:"자몽", type:"음식·음료", words:["자몽"]},
    caffeine:{label:"카페인", type:"성분", words:["카페인"]},
    antacid:{label:"제산제", type:"약물군", words:["제산제"]},
    warfarin:{label:"와파린", type:"약 성분", words:["와파린"]},
    acetaminophen:{label:"아세트아미노펜", type:"약 성분", words:["아세트아미노펜"]}
  };
  const sourceUrl = id => "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=" + encodeURIComponent(id);
  function foodMentions(term, contents, facility) {
    const word = term.trim().normalize("NFKC").toLowerCase();
    if (!word) return [];
    return [["원재료·알레르기 표시",contents],["제조시설·혼입 가능성 표시",facility]].flatMap(([field,text]) =>
      text.split(/\r?\n/).filter(line => line.normalize("NFKC").toLowerCase().includes(word))
        .map(quote => ({field,quote})));
  }
  const isDay = s => typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s) &&
    Number.isFinite(Date.parse(s)) && new Date(s).toISOString().slice(0,10) === s;

  function catalog(data) {
    const nonempty = s => typeof s === "string" && s.trim().length > 0;
    if (data?.version !== 1 || !["xml","api"].includes(data.source) || !Number.isFinite(Date.parse(data.retrieved)) ||
        !Array.isArray(data.products) || !data.products.length || data.products.length > 100) throw Error("목록 형식 오류");
    const ids = new Set();
    for (const p of data.products) {
      if (!/^\d{9}$/.test(p.id) || ids.has(p.id) || !nonempty(p.name) || !nonempty(p.maker) ||
          !(p.updated === null || isDay(p.updated)) || !isDay(p.ingredientsChecked) || !Array.isArray(p.ingredients) ||
          !p.ingredients.length || !p.ingredients.every(nonempty) || !Object.keys(sections).every(k =>
            Array.isArray(p.sections?.[k]) && p.sections[k].every(nonempty))) throw Error("품목 자료 오류");
      ids.add(p.id);
    }
    return data;
  }
  function check(data, item, other) {
    const p = data.products.find(x => x.id === item);
    const second = data.products.find(x => x.id === other);
    const term = Object.hasOwn(terms, other) ? terms[other] : null;
    if (!p || (!term && !second) || p === second) return null;
    const needles = term ? term.words : second.ingredients;
    const hits = [];
    const documents = second ? [[p, needles], [second, p.ingredients]] : [[p, needles]];
    for (const [doc, words] of documents) {
      for (const [field, heading] of Object.entries(sections)) {
        for (const [index, quote] of doc.sections[field].entries()) {
          const found = words.filter(word => quote.includes(word));
          if (found.length) hits.push({id:doc.id, name:doc.name, updated:doc.updated, field, heading, index, quote, found});
        }
      }
    }
    const shared = second ? p.ingredients.filter(i => second.ingredients.includes(i)) : [];
    return {p, second, term, hits, shared, supported: hits.length > 0 || shared.length > 0};
  }
  function linkedRecords(book, result) {
    const ids = [result.p.id, result.second?.id];
    return book.assets.filter(a => a.medicine && ids.includes(a.medicine.item));
  }
  function evidenceText(result, data) {
    const lines = [result.p.name + " × " + (result.second?.name || result.term.label),
      "식약처 자료 수집 " + data.retrieved + " · " + (data.source === "api" ? "e약은요 API" : "공개 XML")];
    for (const p of [result.p, result.second].filter(Boolean)) {
      lines.push(p.name + " · 품목 " + p.id + " · 설명서 수정일 " + (p.updated || "미제공"), sourceUrl(p.id));
      if (result.second) lines.push("원료약품 및 분량 · 확인 " + p.ingredientsChecked + " · " + p.ingredients.join(", "));
    }
    if (result.shared.length) lines.push("두 품목에 기재된 공통 주성분 · " + result.shared.join(", "));
    for (const h of result.hits) lines.push(h.name + " · " + h.heading + "\n" + h.quote);
    if (!result.supported) lines.push("조회 범위에서 관련 문구를 찾지 못했습니다. 개인 적합성은 미확인입니다.");
    return lines.join("\n");
  }
  return {sections, statuses, terms, sourceUrl, catalog, check, linkedRecords, evidenceText, foodMentions};
})();
if (typeof module !== "undefined") module.exports = Medicine;
