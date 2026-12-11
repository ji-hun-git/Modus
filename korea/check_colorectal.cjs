/* Exercise the production entry, two external reports, owner selection, and fresh-browser unlock. */
const assert=require("node:assert/strict");
const fs=require("node:fs/promises");
const {chromium}=require("playwright");
const {enter,profile,checkedBuild}=require("./test_workspace.cjs");
const {readText,fld,btn,add,accept}=require("./check_personal_cycle.cjs");
const K=require("./colorectal.js");
const url=process.env.MODUS_TEST_URL||"http://127.0.0.1:8046/demo.html";
const fit=["여울-분변.pdf","분변잠혈검사 결과지","발행기관: 합성 여울검진원","검진번호: Y-FIT-407","검사일: 2026-11-02","발행일: 2026-11-03","분변잠혈검사 결과: 양성"];
const scope=["가람-내시경.pdf","대장내시경 결과지","발행기관: 합성 가람내시경실","의뢰기관: 합성 여울검진원","관련 검진번호: Y-FIT-407","검사번호: G-CS-821","검사일: 2026-11-09","발행일: 2026-11-10","내시경 소견: 하행결장 병변에서 검체 한 개를 채취함.","후속 계획: 수탁기관의 결과지를 지참하기로 함."];
const second=["이음-별도내시경.pdf","대장내시경 결과지","발행기관: 합성 이음내시경실","관련 검진번호: OTHER-FIT","검사번호: E-CS-552","검사일: 2026-11-09","발행일: 2026-11-10","내시경 소견: 별도 검사에서 조직을 채취함."];
const matched=["수탁-번호있음.pdf","대장 조직검사 결과지","발행기관: 합성 누리수탁병리","의뢰기관: 합성 이음내시경실","관련 검사번호: E-CS-552","병리번호: NR-P-412","검체: 하행결장","검체 채취일: 2026-11-09","발행일: 2026-11-12","병리 결과: 별도 검사 검체에 대한 판독."];
const external=["수탁-번호없음.pdf","조직병리 보고서","발행기관: 합성 누리수탁병리","병리번호: NR-P-411","검체: 생검 조직","검체 채취일: 2026-11-09","발행일: 2026-11-13","병리 결과: 제출된 생검 조직에서 염증 소견.","후속 계획: 다음 방문에 판독지를 함께 검토하기로 함."];
async function pdf(browser,[name,...lines]){
  const p=await browser.newPage();
  try{
    await p.setContent('<html lang="ko"><style>body{font:16px "Malgun Gothic";padding:32px}</style><small>연구용 합성 문서</small>'+lines.map((s,i)=>i?"<p>"+s+"</p>":"<h1>"+s+"</h1>").join(""));
    return {name,mimeType:"application/pdf",buffer:await p.pdf({format:"A4"})};
  }finally{await p.close();}
}
function sourceIn(container,title){
  return container.locator(".folio-source").filter({has:container.page().getByText("원문 보기 · "+title,{exact:true})});
}
function caseFor(p,title){
  return p.locator(".screening-folio").filter({has:p.getByText("원문 보기 · "+title,{exact:true})});
}
function reviewFor(card,title){
  return card.locator(".folio-review").filter({hasText:title});
}
async function viewCase(p,title){
  const card=caseFor(p,title);
  if(!await card.isVisible())await p.getByLabel("검진 기록 선택").selectOption(await card.getAttribute("data-case"));
  await card.waitFor();return card;
}
async function run(){
  const options={channel:process.env.MODUS_BROWSER_CHANNEL||"msedge"};
  let browser=await chromium.launch(options);
  const who=profile(),errors=[],opened=[];
  async function open(width){
    const p=await browser.newPage({viewport:{width,height:854}});
    p.setDefaultTimeout(9000);p.on("pageerror",e=>errors.push(e.message));await p.goto(url);return p;
  }
  const saved=p=>p.locator("#savedState").filter({hasText:"기기에 저장됨"}).waitFor();
  const current=p=>p.locator("#deskContent .block").filter({has:p.getByRole("heading",{name:K.question,exact:true})});
  const latest=p=>current(p).locator(":scope > .answer-reading");
  async function upload(p,lines,first=false,code=""){
    if(first)await p.locator("#startAsset").click();else await add(p);
    await readText(p,await pdf(browser,lines));assert.equal(await fld(p,"kind").inputValue(),"medical");
    if(code){
      const catalog=p.locator("#editor details").filter({has:p.getByText(/공개 검사 항목과 대조 ·/)}).last();
      await catalog.locator(":scope > summary").click();
      assert.ok((await catalog.innerText()).includes(code));
    }
    await accept(p);await p.getByRole("region",{name:"대장검진 기록"}).waitFor();
  }
  async function openOriginal(p,container,title){
    const cite=container.locator("details").filter({has:p.locator("summary").filter({hasText:title+" ·"})}).last();
    await cite.locator(":scope > summary").click();
    const openedTab=p.context().waitForEvent("page");
    await btn(cite,"해당 쪽 원본 열기").click();
    const page=await openedTab;await page.waitForURL(/blob:.*#page=1/);await page.close();opened.push(title);
  }
  try{
    let p=await open(1240);const build=await checkedBuild(p);
    const response=await p.request.get(new URL("/test-catalog.json",url).href);
    assert.ok(response.ok());
    const {nhis}=await response.json();
    const direct=Array.isArray(nhis.colorectalRows);
    if(!direct){
      const snapshot=await (await p.request.get(new URL("/catalog-snapshot.json",url).href)).json();
      assert.equal(nhis.sha256,snapshot.nhis.sha256);assert.equal(nhis.edition,snapshot.nhis.edition);
    }
    const publicCatalog={channel:nhis.channel,status:nhis.status,retrieved:nhis.retrieved,sourceRows:nhis.sourceRows,sha256:nhis.sha256,
      mapping:direct?"8046 서버 응답":"공단 응답과 판본·해시가 같은 빌드 보관본"};
    await enter(p,who);
    await upload(p,fit,true,"D3201002");
    await btn(caseFor(p,fit[0]),"이 대장검진에 물어보기").click();
    await btn(p,"기록에서 답 찾기").click();await saved(p);
    await latest(p).getByText("대장검진 · 대장내시경 결과 미확인",{exact:true}).waitFor();
    await upload(p,scope,false,"D3207001");
    const scopeSource=sourceIn(caseFor(p,fit[0]),scope[0]);await scopeSource.locator(":scope > summary").click();
    await scopeSource.getByText("원문 기관·번호 일치",{exact:true}).waitFor();
    await upload(p,second);await upload(p,matched,false,"D3212001");
    assert.match(await caseFor(p,second[0]).innerText(),/수탁-번호있음/);
    await upload(p,external);
    await viewCase(p,fit[0]);
    await reviewFor(caseFor(p,fit[0]),external[0]).getByText("같은 검사인지 확인해 주세요",{exact:true}).waitFor();
    await p.locator("#askNav").click();
    await latest(p).getByText("대장검진 · 조직검사 결과 미확인",{exact:true}).waitFor();
    assert.ok(!(await latest(p).innerText()).includes(external[7]));
    await p.locator("#healthNav").click();await btn(reviewFor(caseFor(p,fit[0]),external[0]),"두 원문 대조").click();
    const select=fld(p,"parent");
    assert.equal(await select.inputValue(),"");assert.equal(await select.locator("option").count(),4);
    const candidate=select.locator("option").filter({hasText:scope[0]});
    await select.selectOption(await candidate.getAttribute("value"));
    const sides=p.locator("#editor .revision-side");assert.equal(await sides.count(),2);
    assert.match(await sides.nth(1).innerText(),/대장이라는 표기가 확인되지 않습니다/);
    for(const [i,source] of [scope,external].entries()){
      assert.ok((await sides.nth(i).innerText()).includes(source[2]));
      await openOriginal(p,sides.nth(i),source[0]);
    }
    await btn(p,"연결 선택 저장").click();await saved(p);
    await sourceIn(caseFor(p,fit[0]),external[0]).locator(":scope > summary").click();
    await sourceIn(caseFor(p,fit[0]),external[0]).getByText("내가 원문을 확인해 연결",{exact:true}).waitFor();
    await p.locator("#askNav").click();await latest(p).getByText("대장검진 · 조직검사 결과 확인",{exact:true}).waitFor();
    for(const line of [fit.at(-1),scope.at(-2),external.at(-2),external.at(-1)])assert.ok((await latest(p).innerText()).includes(line),line);
    assert.ok(!(await latest(p).innerText()).includes(matched.at(-1)));
    await btn(current(p),"현재 설명 채택").click();await saved(p);
    await browser.close();browser=await chromium.launch(options);p=await open(390);await checkedBuild(p);await enter(p,who,false);
    await p.locator("#healthNav").click();
    assert.ok((await caseFor(p,fit[0]).innerText()).includes(external[0]));
    assert.ok(!(await caseFor(p,fit[0]).innerText()).includes(matched[0]));
    await sourceIn(caseFor(p,fit[0]),external[0]).locator(":scope > summary").click();
    await sourceIn(caseFor(p,fit[0]),external[0]).getByText("내가 원문을 확인해 연결",{exact:true}).waitFor();
    await p.locator("#askNav").click();await latest(p).getByText("대장검진 · 조직검사 결과 확인",{exact:true}).waitFor();
    assert.ok((await latest(p).innerText()).includes(external.at(-1)));
    assert.equal(await btn(current(p),"현재 설명 채택").count(),0);
    const passage=latest(p).locator(".case-passage").filter({has:p.getByText(external.at(-2),{exact:true})}).first();
    await openOriginal(p,passage,external[0]);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(errors,[]);
    const receipt={at:new Date().toISOString(),synthetic:true,build,files:[fit,scope,second,matched,external].map(f=>f[0]),
      publicCatalog,publicCodesSeen:["D3201002","D3207001","D3212001"],automaticLinks:[[fit[0],scope[0]],[second[0],matched[0]]],
      candidatesForExternal:2,externalSiteUnspecified:true,ownerSelected:[scope[0],external[0]],separateResultExcluded:true,openedPdfPageOne:opened,
      statuses:["대장내시경 결과 미확인","조직검사 결과 미확인","조직검사 결과 확인"],freshProcessUnlocked:true,mobileWidth:390,browserErrors:errors};
    if(process.env.MODUS_COLON_RECEIPT)await fs.writeFile(process.env.MODUS_COLON_RECEIPT,JSON.stringify(receipt,null,2)+"\n");
    console.log(JSON.stringify(receipt));
  }finally{await browser.close();}
}
if(require.main===module)run().catch(e=>{console.error(e);process.exitCode=1;});
module.exports={pdf,sourceIn,caseFor,reviewFor,viewCase};
