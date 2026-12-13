import { test, expect } from '@playwright/test';
import { getPlaceCandidates } from '../lib/place-candidates';

const originalFetch = global.fetch;

test.afterEach(() => {
  global.fetch = originalFetch;
});

test('place candidates use Guangzhou search first for typeahead speed', async () => {
  const calls: Array<{ api: string; region: string; pageSize: string | null }> = [];

  global.fetch = (async (input: string | URL | Request) => {
    const url = new URL(input.toString());
    const boundary = url.searchParams.get('boundary') ?? '';
    const region = boundary.match(/region\((.*?),0\)/)?.[1] ?? '';
    calls.push({
      api: 'search',
      region,
      pageSize: url.searchParams.get('page_size'),
    });

    return Response.json({
      status: 0,
      message: 'Success',
      count: 2,
      data: [
        {
          id: 'gz-wanda',
          title: '广州白云万达广场',
          address: '广东省广州市白云区云城东路501号',
          location: { lat: 23.172521, lng: 113.266779 },
          nearestStoreName: '不应透出',
        },
        {
          id: 'py-wanda',
          title: '广州番禺万达广场',
          address: '广东省广州市番禺区迎宾大道',
          location: { lat: 23.00692, lng: 113.349196 },
          nearestStoreDistanceMeters: 1000,
        },
      ],
    });
  }) as typeof fetch;

  const candidates = await getPlaceCandidates('万达广场', 'test-key');

  expect(candidates).toEqual([
    {
      id: 'gz-wanda',
      title: '广州白云万达广场',
      address: '广东省广州市白云区云城东路501号',
      location: { lat: 23.172521, lng: 113.266779 },
    },
    {
      id: 'py-wanda',
      title: '广州番禺万达广场',
      address: '广东省广州市番禺区迎宾大道',
      location: { lat: 23.00692, lng: 113.349196 },
    },
  ]);
  expect(calls).toEqual([
    { api: 'search', region: '广州', pageSize: '8' },
  ]);
});

test('place candidates keep same title with different addresses and remove true duplicates', async () => {
  global.fetch = (async (input: string | URL | Request) => {
    const url = new URL(input.toString());
    if (url.pathname.endsWith('/search')) {
      return Response.json({ status: 0, message: 'Success', data: [] });
    }

    return Response.json({
      status: 0,
      message: 'Success',
      data: [
        {
          id: 'wanda-a',
          title: '万达广场',
          address: '地址 A',
          location: { lat: 23.1, lng: 113.1 },
        },
        {
          id: 'wanda-b',
          title: '万达广场',
          address: '地址 B',
          location: { lat: 23.2, lng: 113.2 },
        },
        {
          id: 'wanda-duplicate',
          title: '万达广场',
          address: '地址 A',
          location: { lat: 23.1, lng: 113.1 },
        },
      ],
    });
  }) as typeof fetch;

  const candidates = await getPlaceCandidates('万达广场', 'test-key');

  expect(candidates).toEqual([
    {
      id: 'wanda-a',
      title: '万达广场',
      address: '地址 A',
      location: { lat: 23.1, lng: 113.1 },
    },
    {
      id: 'wanda-b',
      title: '万达广场',
      address: '地址 B',
      location: { lat: 23.2, lng: 113.2 },
    },
  ]);
});

test('place candidates prioritize full query matches and remove loose results when exact matches exist', async () => {
  global.fetch = (async (input: string | URL | Request) => {
    const url = new URL(input.toString());
    if (url.pathname.endsWith('/suggestion')) {
      return Response.json({ status: 0, message: 'Success', data: [] });
    }

    const data = [
      {
        id: 'loose-wanling',
        title: '万菱广场',
        address: '广东省广州市越秀区解放南路',
        location: { lat: 23.12, lng: 113.26 },
      },
      {
        id: 'addr-match',
        title: '购物中心',
        address: '广东省广州市白云区万达广场旁',
        location: { lat: 23.17, lng: 113.26 },
      },
      {
        id: 'title-match',
        title: '广州白云万达广场',
        address: '广东省广州市白云区云城东路501号',
        location: { lat: 23.172521, lng: 113.266779 },
      },
      {
        id: 'loose-wanjia',
        title: '万家百货',
        address: '广东省广州市天河区',
        location: { lat: 23.13, lng: 113.33 },
      },
    ];

    return Response.json({ status: 0, message: 'Success', count: data.length, data });
  }) as typeof fetch;

  const candidates = await getPlaceCandidates('万达广场', 'test-key');

  expect(candidates.map((candidate) => candidate.title)).toEqual([
    '广州白云万达广场',
    '购物中心',
  ]);
  expect(candidates.some((candidate) => candidate.title === '万菱广场')).toBe(false);
  expect(candidates.some((candidate) => candidate.title === '万家百货')).toBe(false);
});
