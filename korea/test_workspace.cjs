/* Open an isolated synthetic workspace with the same controls as an owner. */
const {randomUUID,randomBytes,createHash}=require("node:crypto");
const fs=require("node:fs/promises");
const path=require("node:path");
function profile(){return {name:"qa-"+randomUUID(),secret:randomBytes(18).toString("hex")};}
async function enter(page,who=profile(),create=true) {
  await page.locator(create?"#createSpace":"#unlockSpace").click();
  await page.locator("[name=profile]").fill(who.name);
  await page.locator("[name=secret]").fill(who.secret);
  if(create)await page.locator("[name=confirm]").fill(who.secret);
  await page.locator("#submitDialog").click();
  await page.locator("#editor").waitFor({state:"hidden"});await page.locator("#gate").waitFor({state:"hidden"});
  return who;
}
// Bind a production browser run to the bytes actually served to that browser.
async function checkedBuild(page) {
  const scripts=await page.locator("script[src]").evaluateAll(nodes=>nodes.map(n=>n.getAttribute("src")));
  if(scripts.length!==1 || !/^workspace-[0-9a-f]{16}\.js$/.test(scripts[0]))
    throw Error("Expected the Korean build. Start korea.serve with --built.");
  const name=scripts[0],response=await page.request.get(new URL(name,page.url()).href);
  const digest=bytes=>createHash("sha256").update(bytes).digest("hex");
  const sha256=digest(await response.body());
  if(!response.ok() || name!==`workspace-${sha256.slice(0,16)}.js` ||
     sha256!==digest(await fs.readFile(path.join(__dirname,"dist",name))))
    throw Error("The served Korean workspace differs from the local build.");
  return {name,sha256};
}
module.exports={enter,profile,checkedBuild};
