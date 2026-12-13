import { test, expect, type Page } from '@playwright/test';
import emptyCandidates from './fixtures/place-candidates-empty.json';
import { successFixture } from './fixtures/resolve-recommend';
import { PlaceCandidate } from '@/types/store';

const MULTI_QUERY = '万达广场';
const EMPTY_QUERY = '示例未命中地址999号';
const WAN_QUERY = '万';
const WANDA_QUERY = '万达';
const multipleCandidates: { candidates: Array<PlaceCandidate & Record<string, unknown>> } = {
  candidates: [
    {
      id: 'wanda-gz',
      title: '万达广场',
      address: '广东省广州市白云区云城东路',
      location: { lat: 23.18, lng: 113.27 },
      nearestStoreName: '不应显示的门店',
      nearestStoreDistanceMeters: 1200,
      category: '购物',
    },
    {
      id: 'wanda-fs',
      title: '万达广场',
      address: '广东省佛山市南海区桂城街道',
      location: { lat: 23.03, lng: 113.13 },
      nearestStoreName: '也不应显示',
      nearestStoreDistanceMeters: 1500,
      category: '商场',
    },
  ],
};

function attachLogs(page: Page) {
  const logs: string[] = [];
  page.on('console', (msg) => logs.push(`[${msg.type()}] ${msg.text()}`));
  page.on('pageerror', (err) => logs.push(`[pageerror] ${err.message}`));
  return logs;
}

test.describe('地点候选选择', () => {
  test('连续输入会持续请求并更新为当前关键词相关候选', async ({ page }) => {
    const requestedQueries: string[] = [];

    await page.route('**/api/place-candidates', async (route, request) => {
      const body = JSON.parse(request.postData() || '{}');
      requestedQueries.push(body.query);
      const candidatesByQuery: Record<string, typeof multipleCandidates> = {
        [WAN_QUERY]: {
          candidates: [
            {
              id: 'wanling',
              title: '万菱广场',
              address: '广东省广州市越秀区解放南路',
              location: { lat: 23.12, lng: 113.26 },
            },
          ],
        },
        [WANDA_QUERY]: {
          candidates: [
            {
              id: 'wanda-search',
              title: '广州白云万达广场',
              address: '广东省广州市白云区云城东路501号',
              location: { lat: 23.172521, lng: 113.266779 },
            },
          ],
        },
        [MULTI_QUERY]: multipleCandidates,
      };

      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(candidatesByQuery[body.query] ?? emptyCandidates),
      });
    });

    await page.goto('/');
    const input = page.locator('#address');

    await input.fill(WAN_QUERY);
    await expect(page.locator('text=万菱广场')).toBeVisible({ timeout: 10000 });
    await expect.poll(() => requestedQueries).toContain(WAN_QUERY);

    await input.fill(WANDA_QUERY);
    await expect(page.locator('text=广州白云万达广场')).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=万菱广场')).toHaveCount(0);
    await expect.poll(() => requestedQueries).toContain(WANDA_QUERY);

    await input.fill(MULTI_QUERY);
    await expect(page.locator('text=广东省广州市白云区云城东路')).toBeVisible({ timeout: 10000 });
    await expect.poll(() => requestedQueries).toContain(MULTI_QUERY);
  });

  test('旧候选响应不能覆盖当前输入结果', async ({ page }) => {
    await page.route('**/api/place-candidates', async (route, request) => {
      const body = JSON.parse(request.postData() || '{}');
      if (body.query === WAN_QUERY) {
        await new Promise((resolve) => setTimeout(resolve, 700));
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            candidates: [
              {
                id: 'late-wan',
                title: '万菱广场',
                address: '广东省广州市越秀区解放南路',
                location: { lat: 23.12, lng: 113.26 },
              },
            ],
          }),
        });
        return;
      }

      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(multipleCandidates),
      });
    });

    await page.goto('/');
    const input = page.locator('#address');

    await input.fill(WAN_QUERY);
    await input.fill(MULTI_QUERY);

    await expect(page.locator('text=广东省广州市白云区云城东路')).toBeVisible({ timeout: 10000 });
    await page.waitForTimeout(900);
    await expect(page.locator('text=万菱广场')).toHaveCount(0);
    await expect(page.locator('text=广东省广州市白云区云城东路')).toBeVisible();
  });

  test('输入模糊地点会自动请求候选，候选下拉只显示地点名和地址', async ({ page }) => {
    const logs = attachLogs(page);
    let candidateRequested = false;
    let recommendRequested = false;
    const capturedRecommendBody: {
      current: { query?: string; selectedLocation?: { lat: number; lng: number }; travelMode?: string } | null;
    } = { current: null };

    await page.route('**/api/place-candidates', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(MULTI_QUERY);
      candidateRequested = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(multipleCandidates),
      });
    });

    await page.route('**/api/recommend', async (route, request) => {
      expect(request.method()).toBe('POST');
      recommendRequested = true;
      capturedRecommendBody.current = JSON.parse(request.postData() || '{}');
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });

    await page.goto('/');
    await page.locator('#address').fill(MULTI_QUERY);

    await expect(page.locator('text=万达广场').first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator('text=广东省广州市白云区云城东路')).toBeVisible();
    await expect(page.locator('text=广东省佛山市南海区桂城街道')).toBeVisible();
    await expect(page.locator('text=不应显示的门店')).toHaveCount(0);
    await expect(page.locator('text=也不应显示')).toHaveCount(0);
    await expect(page.locator('text=到最近门店距离')).toHaveCount(0);
    await expect(page.locator('text=购物')).toHaveCount(0);

    expect(candidateRequested).toBe(true);
    expect(recommendRequested).toBe(false);

    await page.locator('text=广东省广州市白云区云城东路').click();

    await expect(page.locator('#address')).toHaveValue(multipleCandidates.candidates[0].title);
    await expect(page.locator('#address')).not.toHaveValue(/广东省广州市白云区云城东路/);
    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole('heading', { name: '测试开车推荐店' })).toBeVisible();
    await expect(page.getByText(successFixture.modes.comprehensive.copyText)).toBeVisible();
    expect(recommendRequested).toBe(true);
    expect(capturedRecommendBody.current?.selectedLocation).toEqual(multipleCandidates.candidates[0].location);
    expect(capturedRecommendBody.current?.travelMode).toBeUndefined();

    console.log('typeahead select logs:\n' + logs.join('\n'));
  });

  test('触发查询时已有多个候选也会直接搜索当前输入', async ({ page }) => {
    let recommendRequested = false;
    await page.route('**/api/place-candidates', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(multipleCandidates),
      });
    });
    await page.route('**/api/recommend', async (route) => {
      recommendRequested = true;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });

    await page.goto('/');
    await page.locator('#address').fill(MULTI_QUERY);
    await expect(page.locator('text=广东省广州市白云区云城东路')).toBeVisible({ timeout: 10000 });

    await page.locator('#address').press('Enter');

    expect(recommendRequested).toBe(true);
    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });
  });

  test('搜索只请求一次推荐，切换结果区出行方式不再请求后端', async ({ page }) => {
    const recommendBodies: Array<Record<string, unknown>> = [];

    await page.route('**/api/place-candidates', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(emptyCandidates),
      });
    });
    await page.route('**/api/recommend', async (route, request) => {
      recommendBodies.push(JSON.parse(request.postData() || '{}'));
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });

    await page.goto('/');
    await expect(page.getByRole('button', { name: '开车' })).toHaveCount(0);
    await page.locator('#address').fill(EMPTY_QUERY);
    await page.locator('[data-search-button="true"]').click();

    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });
    expect(recommendBodies).toHaveLength(1);
    expect(recommendBodies[0].travelMode).toBeUndefined();

    await page.getByRole('button', { name: '开车' }).click();
    await expect(page.getByRole('heading', { name: '测试开车推荐店' })).toBeVisible();
    await expect(page.locator('text=正在解析地址并计算路线时间')).toHaveCount(0);
    expect(recommendBodies).toHaveLength(1);

    await page.getByRole('button', { name: '公交' }).click();
    await expect(page.getByRole('heading', { name: '测试公交推荐店' })).toBeVisible();
    expect(recommendBodies).toHaveLength(1);

    await page.getByRole('button', { name: '地铁' }).click();
    await expect(page.getByRole('heading', { name: '测试地铁推荐店' })).toBeVisible();
    expect(recommendBodies).toHaveLength(1);
  });

  test('候选接口失败时 fallback 到 /api/recommend 并显示推荐', async ({ page }) => {
    const logs = attachLogs(page);
    await page.route('**/api/place-candidates', async (route) => {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ error: '服务器内部错误' }),
      });
    });
    await page.route('**/api/recommend', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(MULTI_QUERY);
      expect(body.selectedLocation).toBeUndefined();
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });

    await page.goto('/');
    const candidateResponse = page.waitForResponse('**/api/place-candidates');
    await page.locator('#address').fill(MULTI_QUERY);
    await candidateResponse;
    await expect(page.locator('text=候选查询失败')).toHaveCount(0);
    await expect(page.locator('text=未找到候选')).toHaveCount(0);
    await expect(page.locator('text=正在查找候选')).toHaveCount(0);
    await page.locator('[data-search-button="true"]').click();

    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });

    console.log('candidate error fallback logs:\n' + logs.join('\n'));
  });

  test('候选为空时 fallback 到 /api/recommend 并显示推荐', async ({ page }) => {
    const logs = attachLogs(page);
    await page.route('**/api/place-candidates', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(EMPTY_QUERY);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(emptyCandidates),
      });
    });
    await page.route('**/api/recommend', async (route, request) => {
      expect(request.method()).toBe('POST');
      const body = JSON.parse(request.postData() || '{}');
      expect(body.query).toBe(EMPTY_QUERY);
      expect(body.selectedLocation).toBeUndefined();
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(successFixture),
      });
    });

    await page.goto('/');
    const candidateResponse = page.waitForResponse('**/api/place-candidates');
    await page.locator('#address').fill(EMPTY_QUERY);
    await candidateResponse;
    await expect(page.locator('text=未找到候选')).toHaveCount(0);
    await expect(page.locator('text=候选查询失败')).toHaveCount(0);
    await expect(page.locator('text=正在查找候选')).toHaveCount(0);
    await page.locator('[data-search-button="true"]').click();

    await expect(page.getByRole('heading', { name: '测试第一推荐店' })).toBeVisible({ timeout: 10000 });

    console.log('empty candidate fallback logs:\n' + logs.join('\n'));
  });
});
