const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');const assert=require('node:assert/strict');const fs=require('node:fs/promises');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.BROWSER_EXECUTABLE});const context=await browser.newContext({acceptDownloads:true});const page=await context.newPage();page.setDefaultTimeout(10000); const base=process.env.PHASE5_URL||'http://127.0.0.1:5174';const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base);await page.getByLabel('密码',{exact:true}).fill('fictional-owner-password');await page.locator('button[type=submit]').click();await page.getByTitle('退出登录').waitFor();
 await page.goto(base+'/import?account=1&tab=content');const text=(await fs.readFile('tests/fixtures/import_text_with_location.txt','utf8')).replace('07-21 广东','2026-09-02').replace('fixture20260721',Date.now().toString(16).padStart(24,'0'));await page.locator('.import-textarea').fill(text);const response=page.waitForResponse(r=>r.url().includes('/api/import/text/preview'));await page.getByRole('button',{name:'解析预览',exact:true}).click();assert.equal((await (await response).json()).summary.insert_count,1);await page.getByRole('button',{name:'确认导入',exact:true}).waitFor();assert.ok(await page.getByRole('button',{name:'确认导入',exact:true}).isDisabled());
 await page.getByLabel('已核对，确认导入',{exact:true}).check();assert.ok(await page.getByRole('button',{name:'确认导入',exact:true}).isEnabled());await page.getByRole('button',{name:'确认导入',exact:true}).click();await page.getByText(/确认导入完成：/).waitFor();
 await page.locator('.import-recent-table').waitFor();assert.ok((await page.locator('.import-recent-table tbody tr').count())>1);
 // The five preview outcomes must remain distinct; review-only input cannot confirm.
 await page.goto(base+'/import?account=1&tab=content');
 const actions=['insert','update','skip','review','error'];
 const preview={account:{id:1,name:'虚构账号'},summary:{total_count:5,insert_count:1,update_count:1,skip_count:1,review_count:1,error_count:1},items:actions.map((planned_action,i)=>({row_number:i+1,title:'动作样本'+i,planned_action,publish_date:'2026-09-02',date_status:'valid',cover_status:'empty',warnings:[],field_errors:[]}))};
 await page.route('**/api/import/text/preview',route=>route.fulfill({json:preview}));
 await page.locator('.import-textarea').fill(text);
 await page.getByRole('button',{name:'解析预览',exact:true}).click();
 await page.locator('.import-row-status').first().waitFor();
 assert.deepEqual(await page.locator('.import-row-status').allTextContents(),['新增','更新','跳过','待确认','异常']);
 assert.deepEqual(await page.locator('.import-stat-value').allTextContents(),Array(5).fill('1 条'));
 preview.summary={total_count:1,review_count:1};preview.items=[preview.items[3]];
 await page.getByRole('button',{name:'重新上传',exact:true}).click();
 await page.locator('.import-textarea').fill(text);await page.getByRole('button',{name:'解析预览',exact:true}).click();
 await page.locator('.import-preview-empty-error').waitFor();assert.equal(await page.getByRole('button',{name:'确认导入',exact:true}).count(),0);
 await page.unroute('**/api/import/text/preview');
 // Old frozen v1 snapshot is read and exported without a new generation command.
 const golden=JSON.parse(await fs.readFile('tests/fixtures/weekly_report_golden.json','utf8')).find(x=>x.id!=='empty');const report={...golden.create,...golden.complete,reportId:'11111111-1111-4111-8111-111111111111',status:'completed'};
 await page.route('**/api/reports/'+report.reportId+'?*',route=>route.fulfill({json:{report}}));await page.goto(base+'/reports/'+report.reportId);await page.getByRole('button',{name:'导出 Markdown',exact:true}).waitFor();const downloading=page.waitForEvent('download');await page.getByRole('button',{name:'导出 Markdown',exact:true}).click();assert.equal(await fs.readFile(await(await downloading).path(),'utf8'),report.contentSnapshot.markdown);
 assert.equal(errors.length,0,errors.join('\n'));console.log(JSON.stringify({realSyntheticPreviewConfirm:true,uncheckedBlocked:true,recentImportsRefresh:true,v1SnapshotDownload:true,fiveActions:true,reviewOnlyBlocked:true,errors}));await browser.close();
})().catch(e=>{console.error(e);process.exit(1)})
