/* Bind visually adjacent cells to printed headers. Both PDF.js and OCR use top-down coordinates. */
const ReportLayout = (() => {
  const compact = s => s.normalize("NFC").replace(/\s+/g,"");
  const labels = {검사명:"name",검사항목:"name",항목:"name",항목명:"name",결과:"value",검사결과:"value",현재결과:"value",
    나의결과:"category",결과등급:"category",단위:"unit",참고치:"range",참고범위:"range",이전결과:"previous"};
  const valuePattern = /^(?:[<>≤≥]\s*)?\d{1,8}(?:\.\d{1,8})?$/;
  const units = new Set(["mg/dL","g/dL","IU/L","U/L","%","mmol/L"]);
  function nativeWords(page) {
    if (page.rotation || !page.view) return [];
    return page.items.filter(i => i.str?.trim() && i.transform && i.transform[0]>0 &&
      Math.abs(i.transform[1])+Math.abs(i.transform[2])<0.02).map(i => ({
      s:i.str.trim(),x:i.transform[4],y:page.view[3]-i.transform[5]-i.height/2,w:i.width,h:i.height,confidence:100}));
  }
  function lines(words) {
    const rows=[];
    for (const word of [...words].sort((a,b)=>a.y-b.y || a.x-b.x)) {
      const row=rows.at(-1);
      if (row && Math.abs(row[0].y-word.y)<Math.max(2,.55*Math.min(row[0].h,word.h))) row.push(word);
      else rows.push([word]);
    }
    return rows.map(row => row.sort((a,b)=>a.x-b.x));
  }
  const join = words => words.map(w=>w.s).join(" ").trim();
  const usable = words => words.length && words.every(w=>w.s && w.confidence>=55);

  function parse(words) {
    const rows=lines(words), text=rows.map(join).join("\n");
    const dna=rows.some(row=>/(?:유전자|DNA)검사/.test(compact(join(row))));
    let columns, style="", pending=null, active=false;
    const observations=[], notes=[], held=[], regions=[];
    const box=row=>[Math.min(...row.map(w=>w.x)),Math.min(...row.map(w=>w.y-w.h/2)),
      Math.max(...row.map(w=>w.x+w.w)),Math.max(...row.map(w=>w.y+w.h/2))];
    function region(row,label) { regions.push({label,box:box(row),text:join(row)}); }
    function hold(row) { held.push(join(row) || "읽을 수 없는 행"); region(row,"판독 보류 · "+held.at(-1)); }
    function observe(name,value,unit,range,prior,row) {
      observations.push({name,value,unit,range,prior,box:box(row)});
      region(row,name);
    }
    for (const row of rows) {
      const types=row.map(w=>Object.hasOwn(labels,compact(w.s)) ? labels[compact(w.s)] : undefined);
      if (types.includes("name") && (types.includes("value") || types.includes("category"))) {
        active=true;
        const valid=usable(row) && types.every(Boolean) && new Set(types).size===types.length &&
          (dna ? types.includes("category") && !types.includes("value") : types.includes("unit") && types.includes("value") && !types.includes("category"));
        columns=valid ? row.map((w,i)=>({x:w.x,type:types[i]})) : null;
        style=valid ? (dna ? "유전자검사 항목 요약표" : "병원 검사표") : style;
        if (!valid) hold(row);
        continue;
      }
      if (dna && !columns && ["name","category"].includes(types[0]) && row.length>=2) {
        active=true; style="유전자검사 항목별 상세"; const rest=row.slice(1);
        if (types[0]==="name") {
          if (pending) hold(pending);
          pending=usable(row) ? row : null;
          if (!pending) hold(row);
        } else {
          if (pending && usable(row)) observe(join(pending.slice(1)),join(rest),"","","",[...pending,...row]);
          else { if (pending) hold(pending); hold(row); }
          pending=null;
        }
        continue;
      }
      if (pending) {hold(pending);pending=null;}
      if (!active) {
        const line=join(row);
        if (/^[^:：]{1,30}(?:소견|추기|비고|정정|유의사항|특이사항)\s*[:：]|^(?:소견|추기|비고|정정|유의사항|특이사항)\s*[:：]/.test(line)) {
          if (usable(row)) {notes.push(line);region(row,line.split(/[:：]/)[0]);} else hold(row);
        }
        continue;
      }
      if (/^[^:：]{1,30}[:：]\s*\S/.test(join(row))) {
        if (usable(row)) { notes.push(join(row)); region(row,join(row).split(/[:：]/)[0]); } else hold(row);
        continue;
      }
      if (!columns) { hold(row); continue; }
      const cells=Object.fromEntries(columns.map(c=>[c.type,[]]));
      let valid=true;
      for (const w of row) {
        const col=columns.findLastIndex(c=>w.x >= c.x-w.h*.9);
        if (col<0 || (columns[col+1] && w.x+w.w>columns[col+1].x-w.h*.5)) {valid=false; break;}
        cells[columns[col].type].push(w);
      }
      const get=key=>join(cells[key] || []);
      if (!valid || !usable(row) || !get("name") ||
          (dna ? !get("category") : !valuePattern.test(get("value")) || !units.has(get("unit"))) ||
          (get("previous") && !valuePattern.test(get("previous")))) {hold(row); continue;}
      observe(get("name"),get(dna?"category":"value"),get("unit"),get("range"),get("previous"),row);
    }
    if (pending) hold(pending);
    if (!style) return null;
    const evidence=[];
    for (const r of observations) {
      evidence.push(r.name+": "+[r.value,r.unit].filter(Boolean).join(" "));
      if (r.prior) evidence.push(r.name+" 이전결과: "+r.prior+" "+r.unit);
      if (r.range) evidence.push(r.name+" 참고범위: "+r.range);
    }
    evidence.push(...notes,...held.map((line,i)=>"판독 보류 "+(i+1)+": "+line));
    return {style,kind:dna?"dna":"medical",observations,notes,held,evidence,text,regions};
  }
  function match(report,catalog) {
    const source=report.kind==="dna"?"dtc":"nhis";
    const context=typeof ReportContext!=="undefined"?ReportContext:require("./report-context.js");
    return report.observations.map(({name})=>{
      const lookup=source==="dtc"?compact(name):context.assay(name)?.official;
      const hits=catalog[source].rows.filter(r=>lookup && compact(r.name)===lookup);
      return {name,source,codes:hits.map(r=>r.code || r.english)};
    });
  }
  function agree(ocr,vision) {return !!vision.trim() && compact(ocr)===compact(vision);}
  async function scan(doc,n) {
    const page=await doc.getPage(n), base=page.getViewport({scale:1});
    const scale=Math.min(2.65,Math.sqrt(3900000/(base.width*base.height)),3100/Math.max(base.width,base.height));
    const vp=page.getViewport({scale}), canvas=document.createElement("canvas");
    canvas.width=Math.ceil(vp.width); canvas.height=Math.ceil(vp.height);
    await page.render({canvasContext:canvas.getContext("2d"),viewport:vp}).promise;
    return readCanvas(canvas);
  }
  async function photo(file) {
    const bitmap=await createImageBitmap(file);
    try {
      const scale=Math.min(1,3100/Math.max(bitmap.width,bitmap.height),Math.sqrt(3900000/(bitmap.width*bitmap.height)));
      const canvas=document.createElement("canvas");canvas.width=Math.max(1,Math.ceil(bitmap.width*scale));canvas.height=Math.max(1,Math.ceil(bitmap.height*scale));
      const ctx=canvas.getContext("2d");ctx.fillStyle="white";ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);return await readCanvas(canvas);
    }finally{bitmap.close();}
  }
  async function readCanvas(canvas) {
    const png=canvas.toDataURL("image/png").split(",")[1];
    const reply=await Device.request("/report-ocr",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({png})});
    if (!reply.ok) throw new Error("Local OCR unavailable");
    const ocr=await reply.json(), layout=parse(ocr.words);
    function crop([left,top,right,bottom]) {
      const x=Math.max(0,Math.floor(left)-10), y=Math.max(0,Math.floor(top)-10);
      const c=document.createElement("canvas"); c.width=Math.min(canvas.width-x,Math.ceil(right)-x+10);
      c.height=Math.min(canvas.height-y,Math.ceil(bottom)-y+10);
      c.getContext("2d").drawImage(canvas,x,y,c.width,c.height,0,0,c.width,c.height);
      return c.toDataURL("image/png");
    }
    return {text:lines(ocr.words).map(join).join("\n"),layout,method:ocr.method,items:[],ocr:true,crop};
  }
  return {parse,nativeWords,match,scan,agree,photo};
})();
if (typeof module!=="undefined") module.exports=ReportLayout;
