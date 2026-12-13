// Run against a separately seeded synthetic database; never the formal ports.
import { execFileSync } from 'node:child_process'
const url = process.env.SINGLE_LOCAL_PILOT_URL
const api = process.env.SINGLE_LOCAL_PILOT_API
const cli = process.env.PWCLI
if (!url || !api || !cli) throw new Error('Set SINGLE_LOCAL_PILOT_URL, SINGLE_LOCAL_PILOT_API and PWCLI')
if (['8000','5173'].includes(new URL(url).port) || ['8000','5173'].includes(new URL(api).port)) throw new Error('Pilot verification must use isolated ports and a synthetic database')
const session = `single-local-pilot-${process.pid}`
function run(args) {
  const output = execFileSync(cli,['--session',session,...args],{encoding:'utf8',maxBuffer:8*1024*1024})
  if (/### Error\b/.test(output)) throw new Error(output)
  return output
}
try {
  run(['open',url])
  run(['snapshot'])
  const evidence = run(['run-code',`async page => {
    const base = ${JSON.stringify(url)};
    const api = ${JSON.stringify(api)};
    const check = (value,message) => { if (!value) throw new Error(message) };
    const details = async id => (await (await page.request.get(api+'/api/reports/'+id)).json()).report;
    await page.getByRole('button',{name:'生成本地周报',exact:true}).click();
    await page.waitForURL(/reportId=/);
    await page.getByRole('heading',{name:'本期内容表现',exact:true}).waitFor();
    const firstId = await page.locator('[data-report-id]').getAttribute('data-report-id');
    const first = await details(firstId);
    check(first.contentSnapshot.report.allNotes.length>0,'Missing complete article snapshot');
    await page.getByLabel('更多操作').click();
    await page.getByRole('button',{name:'编辑报告',exact:true}).click();
    await page.getByRole('textbox',{name:'本期复盘',exact:true}).fill('合成试点编辑：只修改文字。');
    await page.getByRole('button',{name:'完成并保存',exact:true}).click();
    await page.waitForFunction(id=>document.querySelector('[data-report-id]')?.dataset.reportId!==id,firstId);
    const editedId=await page.locator('[data-report-id]').getAttribute('data-report-id');
    const edited=await details(editedId);
    check(edited.sourceReportId===firstId,'Missing source relation');
    check(edited.contentSnapshot.markdown.includes('合成试点编辑'),'Edited export lost');
    check(!(await details(firstId)).contentSnapshot.markdown.includes('合成试点编辑'),'Old snapshot changed');
    await page.reload();
    await page.getByRole('heading',{name:'本期内容表现',exact:true}).waitFor();
    check((await page.locator('main').innerText()).includes('合成试点编辑'),'Refresh lost edit');
    await page.context().grantPermissions(['clipboard-read','clipboard-write']);
    await page.getByLabel('更多操作').click();
    await page.getByRole('button',{name:'复制报告',exact:true}).click();
    const copied=await page.evaluate(()=>navigator.clipboard.readText());
    check(copied.includes('合成试点编辑')&&copied.includes('本期全部'),'Copy lost articles or edits');
    await page.getByLabel('更多操作').click();
    await page.locator('summary').filter({hasText:'导出周报'}).click();
    await page.getByRole('button',{name:'导出 Markdown',exact:true}).click();
    const downloadPromise=page.waitForEvent('download');
    await page.getByRole('button',{name:'下载 Markdown',exact:true}).click();
    const download=await downloadPromise;
    check((await download.failure())===null,'Markdown download failed');

    // Server commits, response is lost: retry must recover the same report.
    let lostId=''; let attempts=[];
    const generatePattern='**/api/reports/single-local/generate';
    await page.route(generatePattern,async route=>{
      attempts.push(route.request().postDataJSON());
      if (!lostId) {
        const response=await route.fetch(); const result=await response.json();
        check(result.saved,'Synthetic server failed to save'); lostId=result.report.reportId;
        await route.abort('failed');
      } else await route.continue();
    });
    await page.goto(base);
    await page.getByRole('button',{name:'生成本地周报',exact:true}).click();
    await page.getByRole('button',{name:'重新保存',exact:true}).waitFor();
    await page.getByRole('button',{name:'重新保存',exact:true}).click();
    await page.waitForURL(/reportId=/);
    check((await page.locator('[data-report-id]').getAttribute('data-report-id'))===lostId,'Retry created a different report');
    check(attempts.length===2&&attempts[0].requestId===attempts[1].requestId&&attempts[1].retry,'Retry identity lost');
    await page.unroute(generatePattern);

    // Known persistence failure returns an unsaved document, then saves on retry.
    let pendingId='';
    await page.route(generatePattern,async route=>{
      const response=await route.fetch(); const result=await response.json();
      if (!pendingId) {
        pendingId=result.report.reportId;
        await route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({...result,saved:false,error:{code:'report_save_failed',message:'合成保存失败，请重试'}})});
      } else await route.fulfill({response});
    });
    await page.goto(base);
    await page.getByRole('button',{name:'生成本地周报',exact:true}).click();
    await page.getByRole('button',{name:'重新保存',exact:true}).waitFor();
    await page.getByRole('heading',{name:'本期内容表现',exact:true}).waitFor();
    check((await page.locator('[data-report-id]').getAttribute('data-report-id'))==='','Unsaved result incorrectly linked to history');
    await page.getByRole('button',{name:'调整设置',exact:true}).click();
    await page.getByRole('dialog',{name:'报告设置'}).getByRole('button',{name:'近一月',exact:true}).click();
    await page.getByRole('dialog',{name:'报告设置'}).getByRole('button',{name:'关闭',exact:true}).click();
    await page.getByRole('button',{name:'重新保存',exact:true}).waitFor();
    await page.getByRole('button',{name:'重新保存',exact:true}).click();
    await page.waitForURL(/reportId=/);
    check((await page.locator('[data-report-id]').getAttribute('data-report-id'))===pendingId,'Save retry changed identity');
    await page.unroute(generatePattern);
    return {generation:'passed',editAndRefresh:'passed',copyAndDownload:'passed',responseLostRetry:'passed',unsavedResultRetry:'passed'};
  }`])
  process.stdout.write(evidence)
} finally {
  run(['close'])
}
