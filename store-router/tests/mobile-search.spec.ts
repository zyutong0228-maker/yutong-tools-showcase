import { test, expect, type Page } from '@playwright/test';
import { successFixture } from './fixtures/resolve-recommend';
import emptyCandidates from './fixtures/place-candidates-empty.json';

const SEARCH_QUERY = '越秀公园';

async function setupMock(page: Page) {
  await page.route('**/api/place-candidates', async (route, request) => {
    expect(request.method()).toBe('POST');
    const body = JSON.parse(request.postData() || '{}');
    expect(body.query).toBe(SEARCH_QUERY);
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(emptyCandidates),
    });
  });

  await page.route('**/api/recommend', async (route, request) => {
    expect(request.method()).toBe('POST');
    const body = JSON.parse(request.postData() || '{}');
    expect(body.query).toBe(SEARCH_QUERY);
    expect(body.selectedLocation).toBeUndefined();
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(successFixture),
    });
  });
}

function attachLogs(page: Page) {
  const logs: string[] = [];
  page.on('console', (msg) => {
    logs.push(`[${msg.type()}] ${msg.text()}`);
  });
  page.on('pageerror', (err) => {
    logs.push(`[pageerror] ${err.message}`);
  });
  page.on('requestfailed', (req) => {
    logs.push(`[requestfailed] ${req.method()} ${req.url()} ${req.failure()?.errorText ?? ''}`);
  });
  return logs;
}

test.describe('门店推荐搜索', () => {
  test('桌面端点击查询能发起请求并渲染结果', async ({ page }) => {
    const logs = attachLogs(page);
    await setupMock(page);
    await page.goto('/');

    const urlBefore = page.url();

    const input = page.locator('#address');
    await input.fill(SEARCH_QUERY);
    await expect(input).toHaveValue(SEARCH_QUERY);

    const button = page.locator('[data-search-button="true"]');
    await expect(button).toBeVisible();
    await expect(button).toBeEnabled();

    await button.click();

    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole('heading', { name: '测试开车推荐店' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '其他备选' })).toBeVisible();

    expect(page.url()).toBe(urlBefore);
    console.log('desktop logs:\n' + logs.join('\n'));
  });

  test('移动端点击查询能发起请求并渲染结果', async ({ page }) => {
    const logs = attachLogs(page);
    await setupMock(page);
    await page.goto('/');

    const input = page.locator('#address');
    await input.fill(SEARCH_QUERY);
    await expect(input).toHaveValue(SEARCH_QUERY);

    const button = page.locator('[data-search-button="true"]');
    await button.click();

    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole('heading', { name: '测试开车推荐店' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '其他备选' })).toBeVisible();
    console.log('mobile logs:\n' + logs.join('\n'));
  });

  test('接口返回错误时显示明确错误', async ({ page }) => {
    const logs = attachLogs(page);
    await page.route('**/api/place-candidates', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(SEARCH_QUERY);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(emptyCandidates),
      });
    });

    await page.route('**/api/recommend', async (route) => {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ error: '服务器内部错误' }),
      });
    });

    await page.goto('/');
    await page.locator('#address').fill(SEARCH_QUERY);
    await page.locator('[data-search-button="true"]').click();

    await expect(page.locator('text=服务器内部错误')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('[data-search-button="true"]')).toBeEnabled();
    console.log('error logs:\n' + logs.join('\n'));
  });

  test('loading 最终会结束', async ({ page }) => {
    const logs = attachLogs(page);
    await page.route('**/api/place-candidates', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(SEARCH_QUERY);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(emptyCandidates),
      });
    });

    await page.route('**/api/recommend', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(SEARCH_QUERY);
      expect(body.selectedLocation).toBeUndefined();
      await new Promise((resolve) => setTimeout(resolve, 1200));
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });
    await page.goto('/');

    const button = page.locator('[data-search-button="true"]');
    await page.locator('#address').fill(SEARCH_QUERY);
    await expect(page.locator('#address')).toHaveValue(SEARCH_QUERY);
    await button.click();

    await expect(button).toHaveText('正在查询…', { timeout: 5000 });
    await expect(button).toHaveText('查询推荐门店', { timeout: 15000 });
    console.log('loading logs:\n' + logs.join('\n'));
  });
});
