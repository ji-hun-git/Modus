/* Start on a small screen, import through the visible file input, and reopen in a new browser process. */
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const path=require("node:path");
const {createHash}=require("node:crypto");
const {chromium}=require("playwright");
const {enter,profile,checkedBuild}=require("./test_workspace.cjs");
const {readText,fld,btn,accept}=require("./check_personal_cycle.cjs");
const {pdf,caseFor,sourceIn,reviewFor,viewCase}=require("./check_colorectal.cjs");
const url=process.env.MODUS_TEST_URL||"http://127.0.0.1:8046/demo.html";
const site="합성 소담검진원", clinic="합성 온결내시경실";
const fit=["소담-분변.pdf","분변잠혈검사 결과지","발행기관: "+site,"검진번호: SD-314","검사일: 2026-11-04","분변잠혈검사 결과: 양성"];
const scope=["온결-내시경.pdf","대장내시경 결과지","발행기관: "+clinic,"의뢰기관: "+site,"관련 검진번호: SD-314","검사번호: OG-316","검사일: 2026-11-11","내시경 소견: 횡행결장에서 조직 한 점을 채취함."];
const other=["은재-내시경.pdf","대장내시경 결과지","발행기관: 합성 은재의원","관련 검진번호: EJ-129","검사번호: EJ-491","검사일: 2026-11-11","내시경 소견: 별도 검사에서 조직을 채취함.","후속 계획: 은재의원에 기록을 제출하기로 함."];
const finding="제출된 검체에서 염증 소견을 관찰함.",plan="다음 외래에 내시경 사진과 병리 결과지를 지참하기로 함.";
const lab=["참솔-병리.pdf","조직병리 보고서","발행기관: 합성 참솔병리실","병리번호: CS-150","검체 채취일: 2026-11-11","검체: 생검 조직","발행일: 2026-11-17","병리 결과: "+finding,"후속 계획: "+plan];
const viewport={width:390,height:844};
async function run(){
  const who=profile(),errors=[],opened=[],opts={channel:process.env.MODUS_BROWSER_CHANNEL||"msedge"};
  const dir=process.env.MODUS_CARD_OUTPUT;
  if(dir)await fs.mkdir(dir,{recursive:true});
  let browser=await chromium.launch(opts);
  const open=async create=>{
    const p=await browser.newPage({viewport,isMobile:true,hasTouch:true,deviceScaleFactor:1});
    p.setDefaultTimeout(10000);p.on("pageerror",e=>errors.push(e.message));
    await p.goto(url);await enter(p,who,create);return p;
  };
  const saved=p=>p.locator("#savedState").filter({hasText:"기기에 저장됨"}).waitFor();
  async function capture(p,file){
    if(dir)await p.getByRole("region",{name:"대장검진 기록"}).screenshot({path:path.join(dir,file),animations:"disabled"});
  }
  async function seePage(p,container,label){
    const openedTab=p.context().waitForEvent("page");await btn(container,label).click();
    const tab=await openedTab;await tab.waitForURL(/blob:.*#page=1/);await tab.close();
  }
  try{
    let p=await open(true);const build=await checkedBuild(p);
    const css=await p.locator("link[rel=stylesheet]").last().getAttribute("href");
    const bytes=await (await p.request.get(new URL(css,url).href)).body();
    const cssSha256=createHash("sha256").update(bytes).digest("hex");
    assert.equal(cssSha256,createHash("sha256").update(await fs.readFile(path.join(__dirname,"dist",css))).digest("hex"));
    const target=()=>caseFor(p,fit[0]);
    for(const lines of [fit,scope,other,lab]){
      if(lines===fit)await p.locator("#startAsset").tap();else await btn(await viewCase(p,fit[0]),"결과지 추가").tap();
      await readText(p,await pdf(browser,lines));await accept(p);
      await p.getByRole("region",{name:"대장검진 기록"}).waitFor();
      if(lines===fit){
        assert.equal(await target().locator(".unfiled").count(),2);
        await target().getByText("연결된 원문에서 후속 계획을 확인하지 못했습니다.").waitFor();
      }
    }
    assert.equal(await p.locator(".screening-folio").count(),2);
    const pending=()=>reviewFor(target(),lab[0]);
    assert.ok(!(await target().innerText()).includes(plan));assert.ok(!(await target().innerText()).includes(finding));
    await capture(p,"mobile-review.jpg");
    await btn(pending(),"두 원문 대조").tap();
    let select=fld(p,"parent");assert.equal(await select.inputValue(),"");
    assert.equal(await select.locator("option").count(),4);
    await select.selectOption("hold");await btn(p,"연결 선택 저장").tap();await saved(p);
    await pending().getByText("연결을 보류한 결과지").waitFor();
    await btn(pending(),"두 원문 대조").tap();select=fld(p,"parent");assert.equal(await select.inputValue(),"hold");
    await select.selectOption(await select.locator("option").filter({hasText:scope[0]}).getAttribute("value"));
    const sides=p.locator("#editor .revision-side");
    for(const [i,source] of [scope,lab].entries()){
      const link=sides.nth(i).locator(":scope > details").first();
      await link.locator(":scope > summary").tap();await seePage(p,link,"해당 쪽 원본 열기");opened.push(source[0]);
    }
    await btn(p,"연결 선택 저장").tap();await saved(p);
    assert.equal(await target().locator(".folio-review").count(),0);
    assert.equal(await target().locator(".stage-finding").count(),3);
    assert.ok((await target().innerText()).includes(finding));assert.ok(!(await (await viewCase(p,other[0])).innerText()).includes(finding));
    await viewCase(p,fit[0]);assert.equal(await p.locator(".screening-folio:visible").count(),1);
    await btn(target(),"내 행동에 저장").tap();assert.equal(await fld(p,"action").inputValue(),plan);
    await btn(p,"행동 저장").tap();await saved(p);await target().getByText("오늘에 저장한 행동").waitFor();
    await browser.close();browser=await chromium.launch(opts);p=await open(false);
    assert.deepEqual(await checkedBuild(p),build);
    await p.locator("#healthNav").tap();await btn(target(),"오늘에 저장한 행동").tap();await p.getByText(plan,{exact:true}).first().waitFor();
    await p.locator("#healthNav").tap();await target().getByText("오늘에 저장한 행동").waitFor();
    assert.deepEqual(await target().locator(".stage-finding").allTextContents(),["양성","횡행결장에서 조직 한 점을 채취함.",finding]);
    assert.equal(await target().locator(".folio-plan-entry > p").textContent(),plan);
    assert.equal(await target().locator(".folio-source").count(),3);
    assert.ok(!(await target().innerText()).includes(other.at(-1).split(": ")[1]));
    await target().evaluate(n=>n.scrollIntoView({block:"start"}));
    await capture(p,"mobile.jpg");
    for(const width of [320,390,1140]){
      await p.setViewportSize({width,height:width>400?770:844});
      assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),String(width));
    }
    await target().evaluate(n=>n.scrollIntoView({block:"start"}));await capture(p,"desktop.jpg");
    await p.setViewportSize(viewport);const source=sourceIn(target(),lab[0]);await source.locator(":scope > summary").tap();
    await source.getByText("내가 원문을 확인해 연결").waitFor();await seePage(p,source,"PDF 1쪽 열기");opened.push(lab[0]);
    assert.deepEqual(errors,[]);
    const receipt={build,css,cssSha256,at:new Date().toISOString(),synthetic:true,firstVisit:viewport,touch:true,
      documents:[fit,scope,other,lab].map(d=>d[0]),candidateCount:2,heldBeforeChoosing:true,openedPdfPageOne:opened,
      confirmedStages:3,separateCaseExcluded:true,savedPlan:plan,freshBrowserUnlocked:true,checkedWidths:[320,390,1140],pageErrors:errors};
    if(dir)await fs.writeFile(path.join(dir,"receipt.json"),JSON.stringify(receipt,null,2)+"\n");
    console.log(JSON.stringify(receipt));
  }finally{await browser.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
