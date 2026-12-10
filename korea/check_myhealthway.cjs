const assert=require("node:assert/strict"),fs=require("node:fs/promises"),path=require("node:path");
const {chromium}=require("playwright");
const {enter,profile,checkedBuild}=require("./test_workspace.cjs");
const {readText,fld,btn,add,accept}=require("./check_personal_cycle.cjs");
const {pdf,caseFor,sourceIn,reviewFor,viewCase}=require("./check_colorectal.cjs");
const K=require("./colorectal.js");
const url=process.env.MODUS_TEST_URL||"http://127.0.0.1:8046/demo.html";
const fit=["솔빛-검진.pdf","분변잠혈검사 결과지","발행기관: 합성 솔빛검진원","검진번호: FM-702","검사일: 2026-10-06","발행일: 2026-10-07","분변잠혈검사 결과: 양성"];
const scope=["달빛-내시경.pdf","대장내시경 결과지","발행기관: 합성 달빛내시경실","관련 검진번호: FM-702","의뢰기관: 합성 솔빛검진원","검사일: 2026-10-12","내시경 소견: 하행결장에서 조직 한 점을 채취함."];
const other=["해솔-별도건.pdf","대장내시경 결과지","발행기관: 합성 해솔검진원","관련 검진번호: OTHER-FIT","검사번호: OTHER-331","검사일: 2026-10-12","내시경 소견: 별도 건에서 기록한 소견."];
async function run(){
  const options={channel:process.env.MODUS_BROWSER_CHANNEL||"msedge"},who=profile(),errors=[],requests=[];
  const saved=p=>p.locator("#savedState").filter({hasText:"기기에 저장됨"}).waitFor();
  const cases=p=>p.getByRole("region",{name:"대장검진 기록"});
  const records=p=>cases(p).evaluate(region=>new Set(Array.from(region.querySelectorAll("[data-source],[data-review]"),n=>n.dataset.source||n.dataset.review)).size);
  const pathTitle="조직병리 보고서 · PX-511",conclusion="제출된 조직에서 만성 염증 소견을 관찰함.";
  let browser=await chromium.launch(options);
  async function open(width,create){
    const p=await browser.newPage({viewport:{width,height:850}});p.setDefaultTimeout(9000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.url().includes("/fixtures/myhealthway/"))requests.push([r.url(),r.status()]);});
    await p.goto(url);await enter(p,who,create);return p;
  }
  async function receive(p){
    await btn(p,"건강정보 고속도로 합성 수신").click();await p.locator(".receive-row").nth(2).waitFor();return p.locator(".receive-row");
  }
  async function acceptImport(p){await btn(p,"검토한 기록 저장").click();await p.locator("#editor").waitFor({state:"hidden"});await saved(p);}
  async function proofPdf(p,container){
    const citation=container.locator("details").filter({has:p.getByRole("button",{name:"해당 쪽 원본 열기",includeHidden:true})}).last();
    await citation.locator(":scope > summary").click();
    const openTab=p.context().waitForEvent("page");await btn(citation,"해당 쪽 원본 열기").click();
    const source=await openTab;await source.waitForURL(/blob:.*#page=1/);await source.close();
  }
  const images=process.env.MODUS_MHW_IMAGES;
  async function capture(p,name){if(images){await fs.mkdir(images,{recursive:true});await p.screenshot({path:path.join(images,name),animations:"disabled"});}}
  try{
    let p=await open(1280,true);const build=await checkedBuild(p);
    await btn(p,"건강정보 고속도로 · 합성 수신").click();await p.locator(".receive-row").nth(2).waitFor();
    await btn(p,"닫기").click();assert.equal(await cases(p).count(),0);
    for(const lines of [fit,scope,other]){
      await add(p);
      await readText(p,await pdf(browser,lines));await accept(p);
    }
    await p.locator("#healthNav").click();
    let rows=await receive(p);
    assert.deepEqual(await rows.locator(".receipt-status").allTextContents(),["기존 PDF와 일치","같은 기록인지 확인","새 기록"]);
    assert.equal(await fld(p,"choice1").inputValue(),"hold");
    await capture(p,"04-review.jpg");
    await acceptImport(p);
    assert.equal(await records(p),4);
    rows=await receive(p);
    assert.deepEqual(await rows.locator(".receipt-status").allTextContents(),["이미 받은 기록","같은 기록인지 확인","이미 받은 기록"]);
    const uncertain=rows.nth(1);await uncertain.getByText("수신 원문 보기",{exact:true}).click();
    assert.match(await uncertain.locator("pre").innerText(),/SC-208/);
    await uncertain.getByText("수신 원문 보기",{exact:true}).click();
    const comparison=uncertain.locator(".pdf-comparison");
    await comparison.locator(":scope > summary").click();assert.ok((await comparison.innerText()).includes(scope.at(-1)));
    await proofPdf(p,comparison);
    await fld(p,"choice1").selectOption({label:"같은 기록 · "+scope[0]});await acceptImport(p);
    assert.equal(await records(p),4);
    assert.ok(!(await (await viewCase(p,fit[0])).innerText()).includes(conclusion));
    await btn(reviewFor(caseFor(p,fit[0]),pathTitle),"두 원문 대조").click();
    const select=fld(p,"parent");assert.equal(await select.inputValue(),"");
    assert.equal(await select.locator("option").count(),4);
    await select.selectOption(await select.locator("option").filter({hasText:scope[0]}).getAttribute("value"));
    const sides=p.locator("#editor .revision-side");
    assert.ok((await sides.nth(1).innerText()).includes(conclusion));
    const raw=sides.nth(1).locator(":scope > details").last();await raw.locator(":scope > summary").click();
    await raw.getByText("수신 원문 JSON · DiagnosticReport",{exact:true}).click();
    assert.ok((await raw.locator("pre").innerText()).includes(conclusion));await raw.locator(":scope > summary").click();
    await select.evaluate(el=>el.closest("#fields").scrollTo(0,0));await capture(p,"05-compare.jpg");
    await btn(p,"연결 선택 저장").click();await saved(p);
    await btn(caseFor(p,fit[0]),"이 대장검진에 물어보기").click();await btn(p,"기록에서 답 찾기").click();await saved(p);
    const answer=p=>p.locator("#deskContent .block").filter({has:p.getByRole("heading",{name:K.question,exact:true})}).locator(":scope > .answer-reading");
    await answer(p).getByText("대장검진 · 조직검사 결과 확인",{exact:true}).waitFor();
    assert.ok((await answer(p).innerText()).includes(conclusion));assert.ok(!(await answer(p).innerText()).includes(other.at(-1)));
    await browser.close();browser=await chromium.launch(options);p=await open(390,false);await checkedBuild(p);
    await p.locator("#healthNav").click();assert.equal(await records(p),4);
    assert.ok((await caseFor(p,fit[0]).innerText()).includes(pathTitle));
    const stored=sourceIn(caseFor(p,fit[0]),scope[0]);await stored.locator("summary").first().click();
    await stored.getByText("두 원문을 직접 대조해 같은 기록으로 보관",{exact:true}).waitFor();
    await stored.getByText("수신 원문 JSON · Procedure",{exact:true}).click();assert.match(await stored.locator("pre").innerText(),/SC-208/);
    rows=await receive(p);assert.deepEqual(await rows.locator(".receipt-status").allTextContents(),Array(3).fill("이미 받은 기록"));
    await acceptImport(p);assert.equal(await records(p),4);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await cases(p).evaluate(el=>el.scrollIntoView({block:"start"}));await capture(p,"06-reopened-mobile.jpg");
    await p.locator("#askNav").click();assert.ok((await answer(p).innerText()).includes(conclusion));assert.deepEqual(errors,[]);
    assert.equal(requests.length,12);assert.ok(requests.every(([u,s])=>new URL(u).origin===new URL(url).origin && s===200));
    const receipt={build,at:new Date().toISOString(),synthetic:true,initialPdfs:3,localFhirResponses:3,
      cancelledFirstPreviewSaved:0,identifierMatch:1,manualSameRecord:1,newPathology:1,caseCandidates:2,afterFirstSave:4,afterReview:4,afterRepeat:4,
      sourcePdfPageOpened:1,originalResourceTypesInspected:["Procedure","DiagnosticReport"],otherCaseExcluded:true,
      reopenedBrowser:true,mobileWidth:390,pageErrors:errors};
    if(process.env.MODUS_MHW_RECEIPT)await fs.writeFile(process.env.MODUS_MHW_RECEIPT,JSON.stringify(receipt,null,2)+"\n");
    console.log(JSON.stringify(receipt));
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
