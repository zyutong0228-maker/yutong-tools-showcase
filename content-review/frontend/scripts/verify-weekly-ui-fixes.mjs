// Run only against isolated services seeded with two synthetic accounts (ids 1/2).
import { execFileSync } from 'node:child_process'

const url = process.env.WEEKLY_UI_TEST_URL
const cli = process.env.PWCLI
if (!url || !cli) throw new Error('Set WEEKLY_UI_TEST_URL and PWCLI; seed synthetic accounts 1 and 2')
const target = new URL(url)
if (!['127.0.0.1', 'localhost'].includes(target.hostname) || !target.port || ['5173', '8000'].includes(target.port)) {
  throw new Error('UI verification must use an isolated local port and synthetic database')
}
const session = `weekly-ui-fixes-${process.pid}`
function run(args) {
  const output = execFileSync(cli, ['--session', session, ...args], { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 })
  if (/### Error\b/.test(output)) throw new Error(output)
  return output
}
try {
  run(['open', `${target.origin}/weekly?account=1`])
  run(['snapshot'])
  process.stdout.write(run(['run-code', `async page => {
    const base = ${JSON.stringify(target.origin)};
    const check = (condition, message) => { if (!condition) throw new Error(message) };
    const menus = page.locator('.sr-menu[open]');
    const exportMenu = page.locator('.sr-menu > summary').filter({hasText:'导出周报'});
    const moreMenu = page.getByLabel('更多操作');
    const generate = page.getByRole('button',{name:'生成本地周报',exact:true});
    await generate.click();
    await page.waitForURL(/reportId=/);
    await page.getByRole('heading',{name:'本期内容表现',exact:true}).waitFor();
    const reportId = new URL(page.url()).searchParams.get('reportId');

    // D27: menus are exclusive, outside clicks/Escape close them, actions transfer ownership.
    await exportMenu.click();
    check(await menus.count()===1,'Export menu did not open');
    await moreMenu.click();
    check(await menus.count()===1 && await page.locator('.sr-more-menu[open]').count()===1,'Two menus open');
    await page.getByRole('heading',{name:'D25合成账号甲',exact:true}).click();
    check(await menus.count()===0,'Outside click left menu open');
    await exportMenu.click();
    await page.keyboard.press('Escape');
    check(await menus.count()===0,'Escape left menu open');
    await moreMenu.click();
    await page.getByRole('button',{name:'调整设置',exact:true}).click();
    const settings=page.getByRole('dialog',{name:'报告设置'});
    await settings.waitFor();
    check(await menus.count()===0,'Settings left menu open');
    await settings.getByRole('button',{name:'按设置重新生成本地版',exact:true}).click();
    const confirmation=page.getByRole('dialog',{name:'重新生成本地版？'});
    await confirmation.waitFor();
    check(await page.locator('dialog[open]').count()===0,'Settings overlaps confirmation');
    await confirmation.getByRole('button',{name:'取消',exact:true}).click();
    await exportMenu.click();
    await page.getByRole('button',{name:'导出 Markdown',exact:true}).click();
    await page.getByRole('heading',{name:'Markdown 文件已生成',exact:true}).waitFor();
    check(await menus.count()===0 && await page.locator('dialog[open]').count()===0,'Export overlaps another layer');
    await page.locator('.weekly-export-modal').getByRole('button',{name:'取消',exact:true}).click();
    await moreMenu.click();
    await page.getByRole('button',{name:'数据口径',exact:true}).click();
    await page.getByRole('dialog',{name:'数据口径',exact:true}).waitFor();
    check(await menus.count()===0,'Evidence left menu open');
    await page.keyboard.press('Escape');
    await page.getByRole('button',{name:'调整设置',exact:true}).click();
    await settings.waitFor();
    check(await page.locator('dialog[open]').count()===1,'Evidence overlaps settings');
    await page.keyboard.press('Escape');
    // Reopening after Esc must work; the native dialog and controlled owner agree.
    await page.getByRole('button',{name:'调整设置',exact:true}).click();
    await settings.waitFor();
    await settings.getByRole('button',{name:'关闭',exact:true}).click();

    // D26: restore the saved workbench, then back/forward without inserting the old id.
    await page.reload();
    await page.getByText('本地版 · 历史记录（只读）',{exact:true}).waitFor();
    await page.goBack();
    await generate.waitFor();
    check(!new URL(page.url()).searchParams.has('reportId'),'Back reinserted historical id');
    check(await page.getByText('本地版 · 历史记录（只读）',{exact:true}).count()===0,'Back retained read-only mode');
    await page.goForward();
    await page.getByText('本地版 · 历史记录（只读）',{exact:true}).waitFor();
    check(new URL(page.url()).searchParams.get('reportId')===reportId,'Forward restored wrong report');
    await page.goBack();
    await generate.waitFor();
    await generate.click();
    await page.waitForURL(/reportId=/);
    await page.getByRole('button',{name:'调整设置',exact:true}).waitFor();
    check(new URL(page.url()).searchParams.get('reportId')!==reportId,'New local generation retained old identity');

    // D25: history uses the account in the URL and keeps it through refresh/back.
    await page.getByRole('button',{name:'报告历史',exact:true}).click();
    const account=page.getByRole('combobox',{name:'账号筛选',exact:true});
    check(await account.inputValue()==='1','History ignored URL account');
    await page.locator('article').first().waitFor();
    check(!(await page.locator('article').allTextContents()).some(text=>text.includes('D25合成账号乙')),'History mixed accounts');
    await account.selectOption('2');
    await page.waitForURL(/account=2/);
    await page.reload();
    await account.waitFor();
    check(await account.inputValue()==='2','Refresh reset account filter');
    await page.locator('article').first().waitFor();
    check((await page.locator('article').allTextContents()).every(text=>text.includes('D25合成账号乙')),'Account filter failed');
    await page.getByRole('button',{name:'← 返回周报',exact:true}).click();
    await generate.waitFor();
    check(new URL(page.url()).pathname==='/weekly' && new URL(page.url()).searchParams.get('account')==='2','Return lost account');
    await page.goBack();
    await account.waitFor();
    check(await account.inputValue()==='2','Back lost history filter');
    return {D25:'passed',D26:'passed',D27:'passed',reportId};
  }`]))
} finally {
  run(['close'])
}
