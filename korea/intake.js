/* A page remains the authority. Only fill unambiguous, explicitly labelled metadata. */
const Intake = (() => {
  const tasks = {dna:"result",opinion:"consult"};
  function parseDay(value) {
    // Printed dates often carry a weekday or a local clock time after the day; the day is what we keep.
    const m = /^(\d{4})(?:[-./]\s*|년\s*)(\d{1,2})(?:[-./]\s*|월\s*)(\d{1,2})(?:일|\.)?(?:\s*\(\s*[월화수목금토일]\s*\)|\s*[월화수목금토일]요일)?(?:\s+(?:오전|오후)?\s*\d{1,2}(?::\d{2}){1,2}|\s+(?:오전|오후)?\s*\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?)?$/.exec(value);
    if (!m) return "";
    const day = m[1]+"-"+m[2].padStart(2,"0")+"-"+m[3].padStart(2,"0");
    return Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0,10) === day ? day : "";
  }
  function read(text) {
    const lines = text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const conflicts = [];
    const get = (label,re) => {
      const values = [...new Set(lines.map(line => re.exec(line)?.[1]?.trim()).filter(Boolean))];
      if (values.length > 1) conflicts.push(label);
      return values.length === 1 ? values[0] : "";
    };
    const dna = lines.some(x => /^(?:DTC\s*)?(?:DNA|유전자)\s*검사\s*(?:결과지|결과보고서|보고서)$/i.test(x));
    const consult = lines.some(x => /^(?:외래\s*)?(?:초진\s*기록|첫\s*상담\s*기록|소견서)(?:지)?(?:\s*사본)?$/.test(x));
    const context = typeof ReportContext !== "undefined" ? ReportContext : require("./report-context.js");
    const endoscopy=typeof Endoscopy!=="undefined"?Endoscopy:require("./endoscopy.js");
    const colorectal=typeof Colorectal!=="undefined"?Colorectal:require("./colorectal.js");
    const medical = ["lab","screening"].includes(context.family(text)) || !!endoscopy.kind(text) || !!colorectal.kind(text);
    const kinds = [dna && "dna",consult && "opinion",medical && "medical"].filter(Boolean);
    const kind = kinds.length === 1 ? kinds[0] : "";
    if (kinds.length > 1) conflicts.push("자료 종류");
    const issuer = get("발행기관",/^(?:발행기관|발급기관)(?:\s*[:：]\s*|\s+)(.{1,180})$/);
    const dates = {};
    for (const [key,label,pattern] of [
      ["sampled","검체 채취일",/^검체\s*채취일(?:\s*[:：]\s*|\s+)(.+)$/],
      ["visited","진료일",/^진료일(?:\s*[:：]\s*|\s+)(.+)$/],
      ["issued","발행일",/^(?:발행일|발급일)(?:\s*[:：]\s*|\s+)(.+)$/]
    ]) {
      const value = parseDay(get(label,pattern));
      if (value) dates[key] = value;
    }
    const day = kind === "opinion" && conflicts.includes("진료일") ? "" : (kind === "opinion" && dates.visited) || dates.issued || "";
    const skip = /^(?:발행기관|발급기관|주소|성명|연락처|주민등록|생년월일|문서번호|환자번호|등록번호|가상의 |연습용|담당의\s*[:：])/;
    const passages = [...new Set(lines.filter(s => s.length >= 8 && s.length <= 300 && !skip.test(s) &&
      !/[\w.+-]+@[\w.-]+|\d{6}[- ]?\d{7}|01[016789][- ]?\d{3,4}[- ]?\d{4}/.test(s) &&
      /(?:[다함됨음임요][.!?。]?|[0-9]\s*(?:mg|g|mL|%))$/.test(s)))].slice(0,6);
    return {kind, issuer, day, dates, passages, conflicts};
  }
  async function pdfReader() {
    const lib = await import("./vendor/pdfjs/pdf.min.mjs");
    lib.GlobalWorkerOptions.workerSrc = new URL("vendor/pdfjs/pdf.worker.min.mjs",location.href).href;
    return raw => lib.getDocument({data:new Uint8Array(raw),isEvalSupported:false,enableXfa:false,
      useSystemFonts:false,useWasm:false,disableFontFace:true,useWorkerFetch:false});
  }
  async function pageContents(doc, n) {
    const page = await doc.getPage(n);
    const content = await page.getTextContent();
    const text = content.items.filter(i => typeof i.str === "string").map(i => i.str + (i.hasEOL ? "\n" : " ")).join("").trim();
    return {text,items:content.items,view:page.view,rotation:page.rotate};
  }
  async function pageText(doc,n) {
    return (await pageContents(doc,n)).text;
  }
  function locate(text, quote) {
    const lines = s => s.replace(/\r\n?/g,"\n").split("\n").map(line => line.trim().replace(/[ \t]+/g," "));
    if (!text.trim() || !quote.trim()) return {status:"missing"};
    const page = lines(text), wanted = lines(quote.trim());
    const matches = [];
    for (let i=0; i+wanted.length<=page.length; i++) {
      if (page[i] === wanted[0] && wanted.every((line,j) => line === page[i+j])) matches.push(i);
      if (matches.length > 1) return {status:"ambiguous"};
    }
    if (!matches.length) return {status:"missing"};
    const start = matches[0], last = start + wanted.length - 1;
    return {status:"found",first:start+1,last:last+1,before:page[start-1] || "",after:page[last+1] || ""};
  }
  async function verify(asset, n) {
    const raw = HistoryVault.bytes(asset.file.data);
    if (await HistoryVault.checksum(raw) !== asset.file.hash) return {status:"different"};
    const open = await pdfReader(), task = open(raw);
    try {
      const doc = await task.promise;
      return n > doc.numPages ? {status:"missing"} : locate(await pageText(doc,n),asset.quote);
    } finally { await task.destroy(); }
  }
  return {read,parseDay,tasks,pdfReader,pageText,pageContents,locate,verify};
})();
if (typeof module !== "undefined") module.exports = Intake;
