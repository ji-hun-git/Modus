/* Source dependencies only. A newer date by itself never replaces a record. */
const Review = (() => {
  function policy(s) {
    if (s.closed || s.quiet || s.seen || !s.linked || s.change === "none") return "silent";
    if (s.change === "unknown") return "defer";
    if (s.change === "conflict") return "ask";
    return "act";
  }
  function revisions(book, topic) {
    const events = [];
    const answered = topic.questions.filter(q => q.answer);
    const assets = new Map(book.assets.map(a => [a.id,a]));
    function family(id) {
      while (assets.get(id)?.revises) id = assets.get(id).revises;
      return id;
    }
    const covered = new Set(answered.map(q => family(q.answer)));
    if (answered.length) {
      const core = typeof HistoryCore !== "undefined" ? HistoryCore : require("./history-core.js");
      for (const question of answered) {
        const {state,reason,after} = core.answerState(book,question);
        if (state !== "review") continue;
        const before = book.assets.find(a => a.id === question.answer);
        const key = ["q",question.id,before.id,...after.map(a => a.id).sort()].join(":");
        events.push({key,before,after,question,reason,change:after.length > 1 ? "conflict" : "correction"});
      }
    }
    const children = new Map();
    for (const a of book.assets.filter(a => a.revises)) {
      if (!children.has(a.revises)) children.set(a.revises,[]);
      children.get(a.revises).push(a);
    }
    for (const before of book.assets.filter(a => a.kind !== "reference" && topic.links.includes(a.id))) {
      if (covered.has(family(before.id))) continue;
      const next = children.get(before.id);
      if (!next?.length) continue;
      if (next.length === 1 && topic.links.includes(next[0].id) && children.has(next[0].id)) continue;
      const after = [], stack = [...next];
      while (stack.length) {
        const a = stack.pop(), later = children.get(a.id);
        if (later) stack.push(...later); else after.push(a);
      }
      if (after.length === 1 && after[0].quote.trim() === before.quote.trim() && after[0].day === before.day &&
          after[0].locator === before.locator && JSON.stringify(after[0].medicine) === JSON.stringify(before.medicine)) continue;
      const key = "r:" + before.id + ":" + after.map(a => a.id).sort().join(":");
      events.push({key,before,after,change:after.length > 1 ? "conflict" : "correction"});
    }
    return events;
  }
  function flags(t, e) {
    return {change:e?.change || "none",linked:!!e,closed:t.state === "closed",quiet:t.delivery === "quiet",
      seen:(t.reviewLog || []).some(x => x.key === e?.key)};
  }
  function paragraphKey(result) {
    // Excludes retrieval time and unrelated paragraphs from the identity.
    return JSON.stringify([result.p.id,result.second?.id || "", result.shared.slice().sort(),
      result.hits.map(h => [h.id,h.field,h.quote.normalize("NFC").replace(/\s+/g," ").trim()])
        .sort((a,b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))]);
  }
  async function fingerprint(result) {
    const bytes = await crypto.subtle.digest("SHA-256",new TextEncoder().encode(paragraphKey(result)));
    return Array.from(new Uint8Array(bytes),b => b.toString(16).padStart(2,"0")).join("");
  }
  async function publicEvents(book, t, catalog, med) {
    const events = [];
    for (const a of book.assets.filter(a => a.labelLookup && t.links.includes(a.id) && !book.assets.some(next => next.revises === a.id && t.links.includes(next.id)))) {
      const saved = a.labelLookup;
      const result = med.check(catalog,saved.product,saved.against);
      if (!result || !saved.fingerprint || catalog.sync !== "updated" ||
          Date.parse(catalog.retrieved) < Date.parse(saved.retrieved)) {
        events.push({key:"u:" + a.id,before:a,after:[],change:"unknown"}); continue;
      }
      const digest = await fingerprint(result);
      if (digest !== saved.fingerprint) events.push({key:"p:" + a.id + ":" + digest,before:a,after:[],
        change:"public",text:med.evidenceText(result,catalog),fingerprint:digest,retrieved:catalog.retrieved});
    }
    return events;
  }
  return {policy,revisions,flags,fingerprint,publicEvents};
})();
if (typeof module !== "undefined") module.exports = Review;
