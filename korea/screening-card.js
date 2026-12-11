// A printed organ mark for the case cover. The shape is decorative and independent of the records.
function colonPrint() {
  const canvas=document.createElement("canvas");
  canvas.width=264;canvas.height=144;canvas.className="colon-print";canvas.setAttribute("aria-hidden","true");
  const ink=canvas.getContext("2d");
  if(!ink)return canvas;
  const mask=document.createElement("canvas");mask.width=264;mask.height=144;
  const pen=mask.getContext("2d");
  if(!pen)return canvas;
  const tube=new Path2D("M67 106 C56 119 42 112 45 98 C49 79 40 52 51 35 C61 18 78 24 92 30 C116 42 128 47 150 35 C167 25 181 15 198 25 C216 36 202 59 207 77 C211 98 204 116 185 111 C168 106 160 99 150 107 C141 115 149 126 145 135");
  pen.lineCap="round";pen.lineJoin="round";pen.lineWidth=22;pen.strokeStyle="#c7cdd4";pen.stroke(tube);
  pen.translate(-2,-4);pen.strokeStyle="#fafbfc";pen.lineWidth=12;pen.stroke(tube);
  pen.setTransform(1,0,0,1,0,0);
  pen.lineWidth=2;pen.strokeStyle="#596068";
  for(const [x,y,angle] of [[46,96,0],[46,81,0],[46,63,.12],[49,44,.38],[66,25,1.6],[86,28,1.95],
    [105,35,1.9],[124,40,1.55],[143,37,1.2],[164,28,1.15],[187,21,1.55],[205,38,2.85],
    [205,57,3.2],[206,78,3.1],[207,95,3.4],[192,110,4.85],[173,106,5.0],[151,108,4.2]]){
    pen.save();pen.translate(x,y);pen.rotate(angle);pen.beginPath();pen.moveTo(-8,-1);pen.quadraticCurveTo(0,4,7,0);pen.stroke();pen.restore();
  }
  const pixels=pen.getImageData(0,0,264,144).data;
  ink.font="5px Consolas, monospace";ink.textBaseline="top";
  const ramp=".:-=+*#%@";
  for(let y=0;y<144;y+=4)for(let x=0;x<264;x+=3){
    const i=(y*264+x)*4;
    if(pixels[i+3]<40)continue;
    const light=pixels[i]/255;
    const grain=((x*19+y*17+x*y)%13)/13;
    ink.fillStyle=light>.85?"#f2f4f6":"#a7afb8";
    ink.fillText(ramp[Math.min(8,Math.floor(light*6+grain*3))],x,y);
  }
  return canvas;
}

function screeningCards({book,episodes,facts,el,group,button,sourceDetails,cite,pdfPage,review,ask,add,savePlan,showToday,selected,onSelect}) {
  const {cases,edges}=episodes;
  if(!cases.length)return null;
  const section=el("section","","screening-folios");
  section.setAttribute("aria-label","대장검진 기록");
  const index=new Map();
  for(const f of facts){
    if(f.subject!=="self")continue;
    if(!index.has(f.id))index.set(f.id,[]);
    index.get(f.id).push(f);
  }
  const rowsOf=n=>index.get(n.a.id)||[];
  const stages=Object.entries(Colorectal.names);
  const dated=day=>day?day.replace(/^(\d{4})-(\d{2})-(\d{2})$/,(_,y,m,d)=>y+"년 "+Number(m)+"월 "+Number(d)+"일"):"날짜 미확인";
  const caseId=cases.some(c=>c.root.a.id===selected)?selected:cases[0].root.a.id;
  const imprint=colonPrint();
  if(cases.length>1){
    const picker=el("select"),label=el("label","","folio-picker");
    for(const {root} of cases){
      const identity=[dated(root.day),root.issuer||root.a.issuer,root.own||root.a.title].filter(Boolean);
      picker.add(new Option(identity.join(" · "),root.a.id));
    }
    picker.value=caseId;
    picker.addEventListener("change",()=>{
      for(const card of section.querySelectorAll("article[data-case]")){
        card.hidden=card.dataset.case!==picker.value;
        if(!card.hidden)card.querySelector(".folio-head").append(imprint);
      }
      onSelect(picker.value);
    });
    label.append(el("span","검진 기록 선택"),picker);section.append(label);
  }
  function evidence(node,refs){
    const edge=edges.get(node.a.id),source=sourceDetails(node.a);
    source.classList.add("folio-source");
    source.querySelector("summary").textContent="원문 보기 · "+node.a.title;
    if(edge?.parent)source.append(el("p",edge.manual?"내가 원문을 확인해 연결":"원문 기관·번호 일치","meta"));
    if(edge?.candidates.length)source.append(button("두 원문 대조",()=>review(node,edge),"link-button"));
    if(node.a.file && /\.pdf$/i.test(node.a.file.name)){
      const pages=new Set(refs.map(f=>/^PDF \d+쪽/.exec(f.locator)?.[0]).filter(Boolean));
      for(const page of pages)source.append(pdfPage(node.a,page,page+" 열기"));
    }
    return source;
  }
  for(const entry of cases){
    const {root,members}=entry;
    const card=el("article","","screening-folio"),title=el("h2","대장검진");
    card.dataset.case=root.a.id;title.id="screening-"+root.a.id;card.setAttribute("aria-labelledby",title.id);
    card.hidden=root.a.id!==caseId;
    const issuer=root.issuer||root.a.issuer;
    const head=group("folio-head",group("folio-heading",el("p",dated(root.day)),title,el("p",issuer||"기관 미확인","folio-issuer")));
    if(!card.hidden)head.append(imprint);
    card.append(head);
    const route=el("ol","","folio-route");
    for(const [key,label] of stages){
      const stage=el("li","","folio-stage"),nodes=members.filter(n=>n.t===key);
      stage.dataset.stage=key;
      const heading=el("h3",label);
      stage.append(heading);
      if(!nodes.length){
        stage.classList.add("unfiled");
        const scopes=members.filter(n=>n.t==="scope");
        const noBiopsy=key==="path" && scopes.length && scopes.every(n=>n.noBiopsy && !HistoryCore.disputed(book,n.a));
        stage.append(el("p",noBiopsy?"내시경 원문에 미시행으로 기재":"연결된 결과지 없음","stage-empty"));
      }
      for(const n of nodes){
        const rows=rowsOf(n), disputed=HistoryCore.disputed(book,n.a);
        const results=rows.filter(f=>key==="path"?f.role==="histology" || (f.role==="result" && Endoscopy.resultKey.test(f.key)):
          key==="fit"?f.role==="result":["opinion","result"].includes(f.role));
        const record=group("folio-record");record.dataset.source=n.a.id;
        if(disputed)record.append(el("p","정정본 사이에 차이가 있어 원문 확인이 필요합니다.","stage-empty"));
        else if(results.length)for(const f of results)record.append(el("p",f.value,"stage-finding"));
        else record.append(el("p",key==="path"?"조직검사 결과 미확인":"결과 문구 미확인","stage-empty"));
        const when=key==="path"?(n.issued?"발행 "+n.issued:n.day && "채취 "+n.day):n.day;
        record.append(el("small",[when,n.issuer||n.a.issuer].filter(Boolean).join(" · ")),
          evidence(n,rows));
        stage.append(record);
      }
      route.append(stage);
    }
    card.append(route);
    for(const node of entry.review){
      const edge=edges.get(node.a.id),held=edge.held;
      const box=group("folio-review",group("",el("strong",held?"연결을 보류한 결과지":"같은 검사인지 확인해 주세요"),
        el("p",node.a.title+" · "+(node.issuer||node.a.issuer||"기관 미확인"))),
        button("두 원문 대조",()=>review(node,edge)));
      box.dataset.review=node.a.id;card.append(box);
    }
    const plans=members.flatMap(n=>rowsOf(n).filter(f=>f.role==="plan" && !f.disputed && f.authority==="확인한 문서"));
    const plan=group("folio-plan",el("h3","기록된 다음 계획"));
    if(!plans.length)plan.append(el("p","연결된 원문에서 후속 계획을 확인하지 못했습니다.","plan-empty"));
    for(const f of plans){
      const item=group("folio-plan-entry",el("p",f.value),cite(f));
      const saved=(book.actions||[]).some(a=>a.planRef?.root===f.root && a.planRef.line===f.line && a.text===f.value &&
        book.answers?.find(q=>q.id===a.answer)?.versions[a.version]?.refs.some(r=>r.id===f.id && r.line===f.line));
      if(saved)item.append(button("오늘에 저장한 행동",showToday,"plan-saved"));
      else if(f.value.length<=500 && !/^(?:계획\s*)?(?:없음|미정|미확인|미기재|미상|해당\s*없음|[-—]+)[.]?$/.test(f.value.trim()))
        item.append(button("내 행동에 저장",()=>savePlan(root.a.id,f)));
      plan.append(item);
    }
    card.append(plan,group("folio-foot",button("결과지 추가",add),button("이 대장검진에 물어보기",()=>ask(root.a.id,Colorectal.question),"link-button")));
    section.append(card);
  }
  return section;
}
