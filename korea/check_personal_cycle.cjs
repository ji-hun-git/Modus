/* Complete owner journey in Edge with actual file inputs, encrypted autosave and fresh tabs. */
const assert=require("node:assert/strict");
const path=require("node:path");
const fs=require("node:fs/promises");
const {chromium}=require("playwright");
const {enter,profile,checkedBuild}=require("./test_workspace.cjs");
const {createHash}=require("node:crypto");
const built=process.argv.includes("--built");
const url=process.env.MODUS_TEST_URL||`http://127.0.0.1:${built?8046:8045}/demo.html`;
const btn=(p,name)=>p.getByRole("button",{name,exact:true});
const fld=(p,name)=>p.locator("#fields [name="+name+"]");
const fixtures=path.join(__dirname,"fixtures");
const tumor="합성-종양검사-두쪽.pdf",opinion="합성-종양검사-경과소견.txt";
const reportQ="종양 검사에서 무엇이 확인됐고 당시 어떤 후속 계획이 기록됐어?";
const dnaQ="DTC 검사에서 어떤 결과가 보고됐어?";
const card=(p,q)=>p.locator("#deskContent .block").filter({has:p.getByRole("heading",{name:q,exact:true})});
const saved=p=>p.waitForFunction(()=>document.querySelector("#savedState").textContent.includes("기기에 저장됨"));
async function submit(p){
  await p.locator("#submitDialog").click();
  await p.waitForFunction(()=>!document.querySelector("#editor").open||document.querySelector("#formError").textContent);
  assert.equal(await p.locator("#formError").innerText(),"");
}
async function add(p){await p.locator("#libraryNav").click();await p.locator("#mainAdd").click();}
async function accept(p){await p.getByLabel("자료의 출처와 발췌를 확인했습니다.").check();await submit(p);await saved(p);}
async function readText(p,input){
  await fld(p,"file").setInputFiles(input);
  await p.waitForFunction(()=>document.querySelector("[name=quote]").value.length>0);
}
function txt(name,text){return {name,mimeType:"text/plain",buffer:Buffer.from(text)};}
async function ask(p,q){
  await p.locator("#askNav").click();await btn(p,"질문하기").click();await fld(p,"question").fill(q);
  await submit(p);await saved(p);return card(p,q);
}
async function run(){
  const browser=await chromium.launch({channel:process.env.MODUS_BROWSER_CHANNEL||"msedge"});
  const receipt={at:new Date().toISOString(),scope:"synthetic",files:{},public:{},steps:[]},errors=[];
  for(const file of ["personal-state.js","personal-ui.js","history-core.js","history-ui.js","device.js","device_store.py","serve.py","check_personal_cycle.cjs",
    "fixtures/"+tumor,"fixtures/"+opinion]){
    receipt.files[file]=createHash("sha256").update(await fs.readFile(path.join(__dirname,file))).digest("hex");
  }
  const fresh=async(width=1100)=>{
    const p=await browser.newPage({viewport:{width,height:844}});p.setDefaultTimeout(12000);
    p.on("pageerror",e=>errors.push(e.message));await p.goto(url);return p;
  };
  const who=profile();
  try{
    let p=await fresh();
    if(built)receipt.build=await checkedBuild(p);
    await enter(p,who);
    await add(p);await fld(p,"file").setInputFiles(path.join(fixtures,tumor));
    await btn(p,"여러 쪽의 텍스트 함께 읽기").click();
    await p.waitForFunction(()=>document.querySelector("[name=quote]").value.includes("〔원문 2쪽〕"));
    assert.equal(await fld(p,"study").inputValue(),"tumor");
    assert.equal(await fld(p,"issuer").inputValue(),"합성 새봄 검사센터");
    await accept(p);
    for(let i=0;i<2;i++){
      await add(p);await readText(p,path.join(fixtures,opinion));
      assert.ok(await fld(p,"about").inputValue(),"unambiguous report number linked");
      await accept(p);
    }
    await p.getByRole("heading",{name:"보관한 자료 2건",exact:true}).waitFor();
    receipt.steps.push("two-page report, linked consultation, duplicate suppressed");
    await add(p);await readText(p,txt("합성-DTC.txt","DTC DNA 검사 보고서\n발행기관: 합성 연구기관\n발행일: 2026-11-06\n검사 종류: DTC 생활특성 검사\n유당 분해: 합성 기관 분류 보통"));
    assert.equal(await fld(p,"study").inputValue(),"dtc");await accept(p);
    let dna=await ask(p,dnaQ);assert.match(await dna.locator(".answer-reading").first().innerText(),/유당 분해/);
    const r=await ask(p,reportQ),facts=r.locator(".answer-reading").first();
    assert.match(await facts.innerText(),/기관의 합성 분류 B군/);assert.match(await facts.innerText(),/수면 일지/);
    assert.match(await facts.textContent(),/PDF 1쪽/);assert.match(await facts.textContent(),/PDF 2쪽/);
    assert.doesNotMatch(await facts.innerText(),/유당 분해/);
    receipt.steps.push("unscoped question cited both documents and both PDF pages; DTC remained separate");
    if(process.argv.includes("--model")){
      await r.getByText("로컬 모델로 원문 검토",{exact:true}).click();
      const reply=p.waitForResponse(x=>x.url().endsWith("/personal-evidence"),{timeout:150000});
      await btn(r,"선택한 근거를 로컬 모델로 검토").click();
      const res=await reply;receipt.model={status:res.status()};
      if(res.ok()){const model=await res.json(),packet=res.request().postDataJSON();
        assert.ok(Array.isArray(model.indices));
        receipt.model={...receipt.model,...model,question:packet.question,selectedQuotes:model.indices.map(i=>packet.lines[i])};
        if(!receipt.model.selectedQuotes.some(line=>line.startsWith("검사결과:"))){
          await r.locator(".model-section").filter({has:p.getByText("검사 결과",{exact:true})}).getByText(/모델이 직접 답하는 원문을 고르지 못했습니다/).waitFor();receipt.model.missingResultDisclosed=true;
        }}
      else await r.getByText(/로컬 모델 검토 실패|다른 로컬 판독/).waitFor();
      await p.route("**/personal-evidence",route=>route.fulfill({status:503,body:""}));
      await btn(r,"선택한 근거를 로컬 모델로 검토").click();await r.getByText(/로컬 모델 검토 실패/).waitFor();
      assert.match(await facts.innerText(),/합성 분류 B군/);receipt.steps.push("forced model failure retained direct evidence");
      await p.unroute("**/personal-evidence");
    }
    await btn(r,"다음 행동 정하기").click();
    const plan=fld(p,"owner").locator("option").filter({hasText:"수면 일지"});await fld(p,"owner").selectOption(await plan.getAttribute("value"));
    assert.equal(await fld(p,"action").getAttribute("readonly"),"");
    await fld(p,"when").fill("다음 방문 전");await submit(p);await saved(p);
    await p.locator("#todayNav").click();await btn(p,"실천과 관찰 남기기").click();await fld(p,"outcome").fill("이틀 동안 취침 시각을 적었다.");
    await fld(p,"day").fill("2026-12-02");await submit(p);await saved(p);
    assert.match(await p.locator("#deskContent").innerText(),/이틀 동안 취침 시각/);
    await p.locator("#healthNav").click();assert.match(await p.locator("#deskContent").innerText(),/이틀 동안 취침 시각/);
    await p.locator("#askNav").click();assert.equal(await btn(card(p,reportQ),"변화 확인").count(),0);
    await p.locator("#libraryNav").click();
    const source=p.locator("#deskContent .item").filter({has:p.getByText(opinion,{exact:true})}).first();
    await source.locator("summary").first().click();await btn(source,"이 원문의 정정본 보관").click();
    await readText(p,txt("합성-경과소견-정정.txt",(await fs.readFile(path.join(fixtures,opinion),"utf8")).replace("수면 일지를 작성하기로 했다.","수면 일지를 제출하지 않기로 했다.")));
    await accept(p);
    await p.locator("#askNav").click();dna=card(p,dnaQ);
    assert.equal(await btn(dna,"변화 확인").count(),0);
    assert.match(await card(p,reportQ).locator(".revision-side").first().innerText(),/후속 계획.+수면 일지를 작성/);
    await btn(card(p,reportQ),"변화 확인").click();await saved(p);
    await btn(card(p,reportQ),"현재 설명 채택").click();await saved(p);
    await p.locator("#todayNav").click();assert.match(await p.locator("#deskContent").innerText(),/행동 근거 다시 확인/);
    receipt.steps.push("action and observation saved; correction changed linked report answer and action, DTC answer unchanged");
    await p.close();p=await fresh(390);
    assert.equal(await p.locator("#privateNav").isVisible(),false);
    await p.locator("#unlockSpace").focus();await p.keyboard.press("Enter");await fld(p,"profile").fill(who.name);await fld(p,"secret").fill("incorrect-fixture-password");
    await p.locator("#submitDialog").click();await p.getByText(/공간 이름과 암호를 확인하거나/).waitFor();await p.locator("#closeDialog").click();
    await enter(p,who,false);await p.locator("#todayNav").click();
    assert.match(await p.locator("#deskContent").innerText(),/취침 시각/);
    assert.match(await p.locator("#deskContent").innerText(),/행동 근거 다시 확인/);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(process.env.MODUS_SCREENSHOT)await p.screenshot({path:process.env.MODUS_SCREENSHOT});
    await p.getByRole("button",{name:/기록된 계획 채택 · .*제출하지 않기로/}).click();await saved(p);
    assert.match(await p.locator(".personal-stream h3").first().innerText(),/제출하지 않기로/);
    assert.doesNotMatch(await p.locator(".personal-stream").innerText(),/행동 근거 다시 확인/);
    await p.locator("#askNav").click();
    assert.equal(await btn(card(p,dnaQ),"변화 확인").count(),0);
    await card(p,reportQ).getByText("질문 당시 설명과 채택 이력",{exact:true}).click();
    assert.match(await card(p,reportQ).innerText(),/작성하기로 했다/);assert.match(await card(p,reportQ).innerText(),/제출하지 않기로 했다/);
    receipt.steps.push("fresh 390px tab, incorrect password rejected, both answer versions and action restored");
    await add(p);await readText(p,txt("복약 메모.txt","발행기관: 직접 기록\n발행일: 2026-12-01\n현재 복용약: 두스카정"));await accept(p);
    const pub=p.waitForResponse(x=>x.url().endsWith("/labels.json"));
    const m=await ask(p,"현재 복용약 두스카정과 우유를 함께 먹어도 되는지 어떤 문구가 있어?");
    const data=await(await pub).json();
    assert.match(await m.locator(".answer-reading").first().textContent(),/식품의약품안전처/);
    assert.match(await m.locator(".answer-reading").first().textContent(),/DUR 미평가/);
    receipt.public={type:data.source,sync:data.sync,retrieved:data.retrieved,products:data.products.length};
    if(data.sync==="unavailable")assert.match(await m.innerText(),/갱신 실패 · 보관본 사용/);
    await p.route("**/labels.json",route=>route.fulfill({status:503,body:""}));
    await btn(m,"공개 설명서 다시 확인").click();await p.getByText(/공개 자료 확인 실패/).waitFor();await p.unroute("**/labels.json");
    await add(p);await fld(p,"file").setInputFiles({name:"한도-검증.txt",mimeType:"text/plain",buffer:Buffer.alloc(8*1024*1024+1)});
    await p.getByText("첨부 원본은 최대 8 MB까지 지원합니다.").waitFor();assert.equal(await fld(p,"quote").inputValue(),"");await p.locator("#closeDialog").click();
    const cropped=await p.evaluate(()=>{const canvas=document.createElement("canvas");canvas.width=820;canvas.height=140;
      const c=canvas.getContext("2d");c.fillStyle="white";c.fillRect(0,0,820,140);c.fillStyle="black";c.font="48px Malgun Gothic";c.fillText("원재료: 우유",30,85);return canvas.toDataURL("image/png").split(",")[1];});
    await add(p);await fld(p,"file").setInputFiles({name:"포장-일부.png",mimeType:"image/png",buffer:Buffer.from(cropped,"base64")});
    await btn(p,"사진에서 보이는 문구 읽기").click();
    await p.waitForFunction(()=>document.querySelector("[name=quote]").value.includes("부분만 확인"),{},{timeout:45000});
    receipt.photo=(await fld(p,"quote").inputValue()).trim();await fld(p,"issuer").fill("직접 촬영");await accept(p);
    const food=await ask(p,"이 식품 포장에서 무엇을 더 확인해야 해?");
    assert.match(await food.innerText(),/원재료 전체와 제품명/);
    await add(p);await fld(p,"file").setInputFiles({name:"재판독.png",mimeType:"image/png",buffer:Buffer.from(cropped,"base64")});
    await p.route("**/report-ocr",route=>route.fulfill({status:503,body:""}));
    await btn(p,"사진에서 보이는 문구 읽기").click();await p.getByText(/사진을 판독하지 못했습니다/).waitFor();
    assert.equal(await fld(p,"quote").inputValue(),"");await p.locator("#closeDialog").click();await p.unroute("**/report-ocr");
    await p.locator("#openVault").click();await fld(p,"vault").setInputFiles(txt("손상된-백업.modus",'{"format":"modus-private-v1","data":"broken"}'));
    await fld(p,"password").fill(who.secret);await p.locator("#fields input[required][type=checkbox]").check();
    await p.locator("#submitDialog").click();await p.getByText(/열 수 없습니다. 보관 파일과 암호/).waitFor();await p.locator("#closeDialog").click();
    await p.locator("#askNav").click();assert.match(await food.innerText(),/원재료 전체와 제품명/);
    await p.route("**/device/save",route=>route.fulfill({status:503,body:""}));
    await add(p);await readText(p,txt("실패-재시도.txt","발행기관: 직접 기록\n관찰: 저장 재시도 연습"));
    await p.getByLabel("자료의 출처와 발췌를 확인했습니다.").check();await submit(p);
    await p.getByText("기기 저장 실패",{exact:true}).waitFor();
    const other=await fresh();await enter(other,who,false);await other.locator("#libraryNav").click();assert.doesNotMatch(await other.locator("#deskContent").innerText(),/실패-재시도/);
    await p.unroute("**/device/save");await p.locator("#retrySave").click();await saved(p);
    await add(other);await readText(other,txt("충돌-연습.txt","발행기관: 직접 기록\n생활 기록: 동시 저장 연습"));
    await other.getByLabel("자료의 출처와 발췌를 확인했습니다.").check();await submit(other);
    await other.locator("#storageHint").getByText(/다른 창에서 저장/).waitFor();
    const recovered=await fresh();await enter(recovered,who,false);await recovered.locator("#libraryNav").click();
    assert.match(await recovered.locator("#deskContent").innerText(),/실패-재시도/);
    assert.doesNotMatch(await recovered.locator("#deskContent").innerText(),/충돌-연습/);
    receipt.steps.push("plan adoption retained the observation; cropped PNG OCR; file limit and forced OCR/public failures displayed; damaged archive rejected");
    receipt.steps.push("interrupted save retained last commit, retry and concurrent writer conflict verified");
    assert.deepEqual(errors,[]);receipt.browserErrors=errors;
    if(process.env.MODUS_PERSONAL_RECEIPT)await fs.writeFile(process.env.MODUS_PERSONAL_RECEIPT,JSON.stringify(receipt,null,2)+"\n");
    console.log(JSON.stringify(receipt));
  }finally{await browser.close();}
}
if(require.main===module)run().catch(e=>{console.error(e);process.exitCode=1;});
module.exports={add,accept,ask,readText,txt,fld,btn};
