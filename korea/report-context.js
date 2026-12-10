/* Source identification and selected report cells, evaluated on this device. */
const ReportContext = (() => {
  const links = {
    screening:"https://www.law.go.kr/LSW/flDownload.do?bylClsCd=200203&flSeq=160922671",
    lab:"https://www.law.go.kr/LSW/flDownload.do?bylClsCd=200203&flSeq=160922919",
    dna:"https://www.nibp.kr/dtc/guidelines/detail?bbsOid=433",
    nhis:"https://www.data.go.kr/data/15133104/fileData.do",dtc:"https://nibp.kr/dtc/frt/frt40/frt401020"
  };
  // Reviewed name crosswalk for form 19. The D-code is printed on that form;
  // A/M codes belong to a separate NHIS vocabulary and do not identify a personal row.
  const assays = [
    ["D0002","혈색소","혈색소수치"],["D3022","공복혈당","공복혈당수치"],
    ["D2611","총콜레스테롤","총콜레스테롤수치"],["D2263","중성지방","중성지방수치"],
    ["D2613","고밀도콜레스테롤","HDL-콜레스테롤수치"],["D2614","저밀도콜레스테롤","LDL-콜레스테롤수치"],
    ["D2280","혈청크레아티닌","혈청크레아티닌수치"],["D1860","에이에스티(AST(SGOT))","AST(SGOT)수치"],
    ["D1850","에이엘티(ALT(SGPT))","ALT(SGPT)수치"],["D1890","감마지티피(γ-GTP)","감마지피티수치"]
  ];
  const compact = s => s.normalize("NFC").replace(/\s+/g,"");
  const aliases={
    "D2613":["HDL","HDL콜레스테롤","HDL-콜레스테롤"],"D2614":["LDL","LDL콜레스테롤","LDL-콜레스테롤"],
    "D1860":["AST","AST(SGOT)"],"D1850":["ALT","ALT(SGPT)"],"D1890":["γ-GTP","감마GTP","감마지티피"]
  };
  function assay(label) {
    const normalized=compact(label).toLowerCase();
    for(const [code,name,official] of assays){
      const other=Object.hasOwn(aliases,code)?aliases[code]:[];
      if([name,official,...other].some(s=>compact(s).toLowerCase()===normalized))return {name:other[0]||name,official};
    }
    return null;
  }
  function family(text) {
    const lines = text.split(/\r?\n/).map(compact);
    const families = [["lab","건강검진검체검사결과지"],["screening","일반건강검진결과통보서"]];
    const found = families.filter(([id,name]) => lines.includes(name) ||
      (id==="lab" && lines.some(s => s.includes("별지제19호서식")) && lines.some(s => s.includes(name)))).map(([id]) => id);
    if (lines.some(s => /^(?:DTC)?(?:DNA|유전자)검사(?:결과지|결과보고서|보고서)$/i.test(s))) found.push("dna");
    return found.length === 1 ? found[0] : "";
  }
  const forms = {lab:"건강검진 검체검사 결과지 · 별지 제19호",screening:"일반건강검진 결과통보서 · 별지 제6호",dna:"유전자검사 보고서"};
  function labRows(items,view,rotation) {
    if (rotation || view[0] !== 0 || view[1] !== 0 || Math.abs(view[2]-595)>1 || Math.abs(view[3]-841)>1) return [];
    const words = items.filter(w => w.str?.trim() && w.transform).map(w => ({
      s:w.str.trim(),x:w.transform[4],y:w.transform[5],end:w.transform[4]+w.width,
      horizontal:Math.abs(w.transform[1])<0.01 && Math.abs(w.transform[2])<0.01 && w.transform[0]>0
    }));
    const band = (left,right,y) => {
      const pieces = words.filter(w => Math.abs(w.y-y)<4 && w.x<right && w.end>left);
      if (pieces.some(w => !w.horizontal || w.x<left-0.3 || w.end>right+0.3)) return null;
      return pieces.sort((a,b) => a.x-b.x).map(w => w.s).join(" ").trim();
    };
    const header = words.find(w => compact(w.s)==="검사결과" && w.x>386 && w.x<430);
    if (!header || Math.abs(header.y-580)>4 || ![[346.85,386.07,"단위"],[438.12,465.95,"판정"],[465.95,548,"참고치"]]
      .every(([l,r,s]) => compact(band(l,r,header.y) || "")===s)) return [];
    const result = [];
    for (const [code,name,official] of assays) {
      const matches = words.filter(w => w.x<137.33 && w.s.includes(code) && w.y<header.y && w.y>400);
      if (matches.length !== 1) continue;
      const y=matches[0].y;
      if (compact(band(137.33,236.63,y) || "")!==name) continue;
      const value=band(386.07,438.12,y),unit=band(346.85,386.07,y),reference=band(465.95,548,y);
      const numeric = value && /^(?:[<>≤≥]\s*)?\d{1,8}(?:\.\d{1,8})?$/.test(value);
      const readable = numeric && /^(?:mg\/dL|g\/dL|IU\/L|U\/L)$/.test(unit);
      result.push({code,name,official,value:readable ? value : "",unit:readable ? unit : "",reference:reference || ""});
    }
    return result;
  }
  function describe(text,kind,catalog,rows=[],form=family(text)) {
    const colon=typeof Colorectal!=="undefined"?Colorectal:require("./colorectal.js");
    const stage=colon.kind(text);
    if(stage){
      const labels=text.split(/\r?\n/).map(s=>compact(s.split(/[:：]/)[0]));
      const qualitative=text.split(/\r?\n/).some(line=>/^(?:분변잠혈(?:반응)?검사결과|검사결과|결과)[:：](?:양성|음성)(?:$|[.(（])/.test(compact(line)));
      const codes=stage==="fit" && qualitative?["D3201002"]:
        stage==="scope" && labels.some(s=>/^(?:대장)?내시경(?:판독)?소견$|^판독소견$/.test(s))?["D3207001","D3208001","D3209001"]:
        stage==="path" && labels.some(s=>/^(?:병리결과|병리진단|조직검사결과|최종진단)$/.test(s))?["D3212001"]:[];
      return {source:"nhis",colorectal:true,rows:[],matches:(catalog.nhis.colorectalRows||[]).filter(r=>codes.includes(r.code)).map(r=>({name:r.name,codes:r.code}))};
    }
    if (form==="dna" || (!form && kind==="dna")) {
      const subject = compact(text);
      const matches = catalog.dtc.rows.filter(r => subject.includes(compact(r.name)));
      return {form:form || "dna",source:"dtc",matches:matches.map(r => ({name:r.name,codes:r.english})),rows:[]};
    }
    if (!form && kind!=="medical" && kind!=="public") return null;
    const labels = text.split(/\r?\n/).map(s => compact(s.split(/[:：\t,|]/)[0]));
    const cells = form==="screening" ? text.split(/\r?\n|[ \t]{2,}/).map(compact) : [];
    const matches = [];
    for (const [,name,official] of assays) {
      const heading = name.replace("(SGOT)","").replace("(SGPT)","").replace("γ-GTP","γGTP");
      const printed = cells.some(t => t.startsWith(heading+"("));
      if (!rows.some(r => r.name===name) && !labels.some(label=>assay(label)?.official===official) && !printed) continue;
      const codes = catalog.nhis.rows.filter(r => r.name===official).map(r => r.code);
      if (codes.length) matches.push({name,codes:codes.join(" / ")});
    }
    return form || matches.length ? {form,source:"nhis",matches,rows} : null;
  }
  return {links,family,forms,labRows,assay,describe};
})();
if (typeof module !== "undefined") module.exports = ReportContext;
