const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');const fs=require('node:fs/promises');
(async()=>{
 const base=process.env.PHASE5_URL||'http://127.0.0.1:5174';const browser=await chromium.launch({executablePath:process.env.BROWSER_EXECUTABLE});const context=await browser.newContext();const page=await context.newPage();
 await page.goto(base);await page.getByLabel('密码',{exact:true}).fill('fictional-owner-password');await page.locator('button[type=submit]').click();await page.getByTitle('退出登录').waitFor();
 let failed=false;await page.route('**/assets/NotesPage-*.js',route=>{if(!failed){failed=true;route.abort()}else route.continue()});
 await page.getByRole('button',{name:'内容库',exact:true}).click();await page.getByText('页面加载失败，请检查网络后重试。',{exact:true}).waitFor();assert.ok(failed);
 await page.unroute('**/assets/NotesPage-*.js');await page.getByRole('button',{name:'重新加载页面',exact:true}).click();await page.locator('.notes-page-v2').waitFor({timeout:6000});
 console.log('lazy retry recovered');
 await page.goto(base+'/import?account=1&tab=content');await page.locator('.import-textarea').fill('阶段5虚构未保存草稿');
 page.once('dialog',d=>d.dismiss());await page.getByRole('button',{name:'复盘看板',exact:true}).click();assert.ok(new URL(page.url()).pathname==='/import');assert.equal(await page.locator('.import-textarea').inputValue(),'阶段5虚构未保存草稿');
 await page.locator('.import-textarea').fill('');await page.getByRole('button',{name:'复盘看板',exact:true}).click();await page.waitForURL('**/dashboard**');await page.goBack();await page.waitForURL('**/import**');await page.goForward();await page.waitForURL('**/dashboard**');
 await page.goto(base+'/materials?account=1&note=1');await page.waitForURL('**/import**');
 const root=(await fs.readFile('/tmp/fupan-phase4-browser-root','utf8')).trim();const count=JSON.parse(await fs.readFile(root+'/calls.json','utf8')).length;
 await context.setOffline(true);await context.setOffline(false);await page.reload();await page.waitForTimeout(600);assert.equal(JSON.parse(await fs.readFile(root+'/calls.json','utf8')).length,count);
 console.log(JSON.stringify({lazyRetry:true,unsavedGuard:true,backForward:true,legacyRedirect:true,reconnectNoGeneration:true}));await browser.close();
})().catch(e=>{console.error(e);process.exit(1)})
