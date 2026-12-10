/* Retrieval is read-only. Both experimental arms use this same ranker and input budget. */
const QuestionReview = (() => {
  const core = typeof HistoryCore !== "undefined" ? HistoryCore : require("./history-core.js");
  function tokens(text) {
    const words = text.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
    return words.flatMap(word => [word,...Array.from({length:Math.max(0,word.length-1)},(_,i) => "~"+word.slice(i,i+2))]);
  }
  function ranked(rows,query) {
    const terms = rows.map(r => tokens(r.text)), average = terms.reduce((n,t) => n+t.length,0)/(terms.length || 1);
    const unique = new Set(tokens(query));
    const scores = rows.map(() => 0);
    for (const word of unique) {
      const freq = terms.map(t => t.filter(w => w === word).length);
      const n = freq.filter(Boolean).length, idf = Math.log(1+(rows.length-n+0.5)/(n+0.5));
      freq.forEach((f,i) => { if (f) scores[i] += idf*f*2.2/(f+1.2*(0.25+0.75*terms[i].length/average)); });
    }
    return rows.map((row,i) => ({row,score:scores[i]})).sort((a,b) => b.score-a.score).map(r => r.row);
  }
  function pool(book,q,allCurrent=false) {
    const original = book.assets.find(a => a.id === q.answer);
    if (!original || !q.passage || q.passage.length > 600) return null;
    const index = new Map(book.assets.map((a,i) => [a.id,i+1]));
    const chain = asset => {
      const ids = [index.get(asset.id)];
      while (asset.revises) {
        asset = book.assets[index.get(asset.revises)-1]; ids.unshift(index.get(asset.id));
      }
      return ids;
    };
    const latest = allCurrent ? book.assets.filter(a => !core.revised(book,a.id)) : core.answerState(book,q).after;
    const rows = latest.flatMap(a => core.passages(a).filter(text => text.length <= 600).map(text => ({lineage:chain(a),text})));
    const excerpts = ranked(rows,q.text+" "+q.passage);
    if (!excerpts.length) return null;
    return {question:q.text,original:index.get(original.id),anchor:q.passage,excerpts};
  }
  function packet(book,q,allCurrent=false) {
    const result=pool(book,q,allCurrent);
    if (!result) return null;
    result.excerpts=result.excerpts.slice(0,4);
    return result.excerpts.some(row=>row.lineage.length>32) ? null : result;
  }
  return {packet,pool,ranked};
})();
if (typeof module !== "undefined") module.exports = QuestionReview;
