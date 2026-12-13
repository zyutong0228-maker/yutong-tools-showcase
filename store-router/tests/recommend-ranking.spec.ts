import { test, expect } from '@playwright/test';
import { recommendStores } from '../lib/recommend';
import allStores from '../data/stores.json';
import { Location, Store } from '../types/store';

const originalFetch = global.fetch;
const originalSetTimeout = global.setTimeout;

function locationNorthOf(origin: Location, km: number): Location {
  return {
    lat: origin.lat + km / 111,
    lng: origin.lng,
  };
}

function makeStore(id: string, name: string, location: Location): Store {
  return {
    id,
    name,
    address: `${name}地址`,
    nearbyReference: '',
    location,
  };
}

function makeTransitSteps(vehicle?: 'BUS' | 'SUBWAY' | 'RAIL', nested = false) {
  if (!vehicle) return [];
  if (nested) {
    return [
      {
        mode: 'TRANSFER',
        steps: [
          { mode: 'WALKING', duration: 3 },
          {
            mode: 'TRANSIT',
            duration: 10,
            lines: [{ vehicle }],
          },
          { mode: 'WALKING', duration: 2 },
        ],
      },
    ];
  }
  return [
    { mode: 'WALKING', duration: 3 },
    {
      mode: 'TRANSIT',
      duration: 10,
      lines: [{ vehicle }],
    },
    { mode: 'WALKING', duration: 2 },
  ];
}

function mockRoutes(durations: Record<string, number | null>) {
  global.fetch = (async (input: string | URL | Request) => {
    const url = new URL(input.toString());
    if (!url.pathname.includes('/direction/v1/')) {
      return Response.json({ status: 0, result: { location: { lat: 23, lng: 113 } } });
    }

    const to = url.searchParams.get('to') ?? '';
    const duration = durations[to];
    if (duration == null) {
      return Response.json({ status: 0, result: { routes: [] } });
    }

    return Response.json({
      status: 0,
      result: {
        routes: [
          {
            duration,
            distance: duration * 100,
            polyline: [],
          },
        ],
      },
    });
  }) as typeof fetch;
}

function mockRoutesByMode(options: {
  driving: Record<string, number | null>;
  transit: Record<
    string,
    { duration: number; vehicle?: 'BUS' | 'SUBWAY' | 'RAIL'; nested?: boolean } | null
  >;
  noSubway: Record<string, number | null>;
  calls: Array<{ api: string; to: string; policy: string | null }>;
}) {
  global.fetch = (async (input: string | URL | Request) => {
    const url = new URL(input.toString());
    if (!url.pathname.includes('/direction/v1/')) {
      return Response.json({ status: 0, result: { location: { lat: 23, lng: 113 } } });
    }

    const to = url.searchParams.get('to') ?? '';
    const policy = url.searchParams.get('policy');
    const api = url.pathname.includes('/driving/') ? 'driving' : 'transit';
    options.calls.push({ api, to, policy });

    let duration: number | null;
    let steps: ReturnType<typeof makeTransitSteps> = [];
    if (api === 'driving') {
      duration = options.driving[to];
    } else if (policy === 'LEAST_TIME,NO_SUBWAY') {
      duration = options.noSubway[to];
      steps = makeTransitSteps('BUS');
    } else {
      const route = options.transit[to];
      duration = route?.duration ?? null;
      steps = makeTransitSteps(route?.vehicle, route?.nested);
    }

    if (duration == null) {
      return Response.json({ status: 0, result: { routes: [] } });
    }

    return Response.json({
      status: 0,
      result: {
        routes: [
          {
            duration,
            distance: duration * 100,
            polyline: [],
            steps,
          },
        ],
      },
    });
  }) as typeof fetch;
}

function routeKey(location: Location): string {
  return `${location.lat},${location.lng}`;
}

test.beforeEach(() => {
  global.setTimeout = ((handler: TimerHandler, timeout?: number, ...args: unknown[]) =>
    originalSetTimeout(handler, timeout === 350 ? 0 : timeout, ...args)) as typeof setTimeout;
});

test.afterEach(() => {
  global.fetch = originalFetch;
  global.setTimeout = originalSetTimeout;
});

test('within 1.5 km uses straight distance before driving duration', async () => {
  const queryLocation = { lat: 23, lng: 113 };
  const closer = makeStore('closer', '800米门店', locationNorthOf(queryLocation, 0.8));
  const faster = makeStore('faster', '1.2公里门店', locationNorthOf(queryLocation, 1.2));
  mockRoutes({
    [routeKey(closer.location)]: 20,
    [routeKey(faster.location)]: 10,
  });

  const result = await recommendStores('测试位置', 'test-key', [closer, faster], queryLocation);

  expect(result.modes.comprehensive.top.id).toBe('closer');
});

test('beyond 1.5 km uses driving duration before straight distance', async () => {
  const queryLocation = { lat: 23, lng: 113 };
  const closer = makeStore('closer', '2公里门店', locationNorthOf(queryLocation, 2));
  const faster = makeStore('faster', '2.5公里门店', locationNorthOf(queryLocation, 2.5));
  mockRoutes({
    [routeKey(closer.location)]: 20,
    [routeKey(faster.location)]: 10,
  });

  const result = await recommendStores('测试位置', 'test-key', [closer, faster], queryLocation);

  expect(result.modes.comprehensive.top.id).toBe('faster');
});

test('within 300 meters stays first even when driving is missing', async () => {
  const queryLocation = { lat: 23, lng: 113 };
  const ultraClose = makeStore('ultra-close', '250米门店', locationNorthOf(queryLocation, 0.25));
  const faster = makeStore('faster', '700米门店', locationNorthOf(queryLocation, 0.7));
  mockRoutes({
    [routeKey(ultraClose.location)]: null,
    [routeKey(faster.location)]: 5,
  });

  const result = await recommendStores('测试位置', 'test-key', [ultraClose, faster], queryLocation);

  expect(result.modes.comprehensive.top.id).toBe('ultra-close');
});

test('beyond 1.5 km falls back to straight distance when driving is missing', async () => {
  const queryLocation = { lat: 23, lng: 113 };
  const closer = makeStore('closer', '2公里门店', locationNorthOf(queryLocation, 2));
  const farther = makeStore('farther', '2.5公里门店', locationNorthOf(queryLocation, 2.5));
  mockRoutes({
    [routeKey(closer.location)]: null,
    [routeKey(farther.location)]: null,
  });

  const result = await recommendStores('测试位置', 'test-key', [closer, farther], queryLocation);

  expect(result.modes.comprehensive.top.id).toBe('closer');
});

test('one recommendation run returns all mode rankings using no-subway bus and strict subway routes', async () => {
  const queryLocation = { lat: 23, lng: 113 };
  const driveFast = makeStore('drive-fast', '开车快门店', locationNorthOf(queryLocation, 4));
  const busFast = makeStore('bus-fast', '公交快门店', locationNorthOf(queryLocation, 5));
  const subwayFast = makeStore('subway-fast', '地铁快门店', locationNorthOf(queryLocation, 6));
  const noSubwayRoute = makeStore('no-subway', '无地铁门店', locationNorthOf(queryLocation, 3));
  const stores = [driveFast, busFast, subwayFast, noSubwayRoute];
  const calls: Array<{ api: string; to: string; policy: string | null }> = [];

  mockRoutesByMode({
    calls,
    driving: {
      [routeKey(driveFast.location)]: 8,
      [routeKey(busFast.location)]: 18,
      [routeKey(subwayFast.location)]: 16,
      [routeKey(noSubwayRoute.location)]: 14,
    },
    noSubway: {
      [routeKey(driveFast.location)]: 35,
      [routeKey(busFast.location)]: 12,
      [routeKey(subwayFast.location)]: 28,
      [routeKey(noSubwayRoute.location)]: 20,
    },
    transit: {
      [routeKey(driveFast.location)]: { duration: 24, vehicle: 'SUBWAY' },
      [routeKey(busFast.location)]: { duration: 22, vehicle: 'BUS' },
      [routeKey(subwayFast.location)]: { duration: 10, vehicle: 'SUBWAY', nested: true },
      [routeKey(noSubwayRoute.location)]: { duration: 9, vehicle: 'BUS' },
    },
  });

  const result = await recommendStores('测试位置', 'test-key', stores, queryLocation);

  expect(result.stores).toHaveLength(4);
  expect(result.modes.driving.top.id).toBe('drive-fast');
  expect(result.modes.bus.top.id).toBe('bus-fast');
  expect(result.modes.subway.top.id).toBe('subway-fast');
  expect(result.modes.subway.alternatives[0].id).toBe('drive-fast');
  expect(result.modes.bus.top.busNoSubwayDurationMinutes).toBe(12);
  expect(result.modes.subway.top.subwayDurationMinutes).toBe(10);
  expect(result.stores.find((store) => store.id === 'no-subway')?.subwayDurationMinutes).toBeNull();
  expect(calls.filter((call) => call.policy === 'LEAST_TIME,NO_SUBWAY')).toHaveLength(stores.length);
});

test('core verified addresses keep their nearest target store with selected locations', async () => {
  const stores = allStores as Store[];
  const cases = [
    { query: '越秀公园示例地址', storeId: 'demo-yuexiu-park' },
    { query: '北京路示例地址', storeId: 'demo-beijing-road' },
    { query: '署前路示例地址', storeId: 'demo-dongshankou' },
    { query: '花城大道示例地址', storeId: 'demo-zhujiang' },
    { query: '天河路示例地址', storeId: 'demo-tianhe' },
  ];

  for (const item of cases) {
    const target = stores.find((store) => store.id === item.storeId);
    expect(target).toBeDefined();
    mockRoutes(Object.fromEntries(stores.map((store) => [routeKey(store.location), 10])));

    const result = await recommendStores(item.query, 'test-key', stores, target!.location);

    expect(result.modes.comprehensive.top.id).toBe(item.storeId);
  }
});
