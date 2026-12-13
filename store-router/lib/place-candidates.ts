import { PlaceCandidate } from '@/types/store';

const SUGGESTION_URL = 'https://apis.map.qq.com/ws/place/v1/suggestion';
const SEARCH_URL = 'https://apis.map.qq.com/ws/place/v1/search';

interface TencentPlaceData {
  id: string;
  title: string;
  address: string;
  location: { lat: number; lng: number };
}

interface TencentPlaceResponse {
  status: number;
  message?: string;
  request_id?: string;
  data?: TencentPlaceData[];
}

const PRIMARY_REGION = '广州';
const FALLBACK_REGIONS = ['广东', '全国'];
const MAX_CANDIDATES = 8;

async function fetchSuggestion(
  query: string,
  key: string,
  region: string
): Promise<TencentPlaceData[]> {
  const url = new URL(SUGGESTION_URL);
  url.searchParams.set('keyword', query);
  url.searchParams.set('region', region);
  url.searchParams.set('region_fix', '1');
  url.searchParams.set('page_size', String(MAX_CANDIDATES));
  url.searchParams.set('page_index', '1');
  url.searchParams.set('key', key);

  const response = await fetch(url.toString());
  const data = (await response.json()) as TencentPlaceResponse;

  if (data.status !== 0) {
    console.error(
      `[Tencent API] suggestion | region=${region} | status=${data.status} | message=${data.message ?? 'none'} | request_id=${data.request_id ?? 'none'}`
    );
    return [];
  }

  return data.data ?? [];
}

async function fetchSearch(
  query: string,
  key: string,
  region: string
): Promise<TencentPlaceData[]> {
  const url = new URL(SEARCH_URL);
  url.searchParams.set('keyword', query);
  url.searchParams.set('boundary', `region(${region},0)`);
  url.searchParams.set('page_size', String(MAX_CANDIDATES));
  url.searchParams.set('page_index', '1');
  url.searchParams.set('key', key);

  const response = await fetch(url.toString());
  const data = (await response.json()) as TencentPlaceResponse;

  if (data.status !== 0) {
    console.error(
      `[Tencent API] place_search | region=${region} | status=${data.status} | message=${data.message ?? 'none'} | request_id=${data.request_id ?? 'none'}`
    );
    return [];
  }

  return data.data ?? [];
}

function isValidPlace(raw: TencentPlaceData): boolean {
  return (
    Boolean(raw.id) &&
    Boolean(raw.title) &&
    Boolean(raw.address) &&
    Number.isFinite(raw.location?.lat) &&
    Number.isFinite(raw.location?.lng)
  );
}

function candidateKey(raw: TencentPlaceData): string {
  return [
    raw.title.trim(),
    raw.address.trim(),
    raw.location.lat.toFixed(6),
    raw.location.lng.toFixed(6),
  ].join('|');
}

function toPlaceCandidate(raw: TencentPlaceData): PlaceCandidate {
  return {
    id: raw.id,
    title: raw.title,
    address: raw.address,
    location: { lat: raw.location.lat, lng: raw.location.lng },
  };
}

function compactText(value: string): string {
  return value.replace(/\s+/g, '').toLowerCase();
}

function looseIncludes(text: string, query: string): boolean {
  let cursor = 0;
  for (const char of query) {
    cursor = text.indexOf(char, cursor);
    if (cursor === -1) return false;
    cursor += char.length;
  }
  return true;
}

function relevanceScore(candidate: PlaceCandidate, query: string): number {
  const rawQuery = query.trim().toLowerCase();
  const compactQuery = compactText(query);
  const title = candidate.title.toLowerCase();
  const address = candidate.address.toLowerCase();
  const compactTitle = compactText(candidate.title);
  const compactAddress = compactText(candidate.address);

  if (title.includes(rawQuery)) return 0;
  if (address.includes(rawQuery)) return 1;
  if (compactTitle.includes(compactQuery)) return 2;
  if (compactAddress.includes(compactQuery)) return 3;
  if (looseIncludes(compactTitle, compactQuery)) return 10;
  if (looseIncludes(compactAddress, compactQuery)) return 11;
  return 99;
}

export async function getPlaceCandidates(
  query: string,
  key: string
): Promise<PlaceCandidate[]> {
  const primaryList = await fetchSearch(query, key, PRIMARY_REGION);
  const rawList = primaryList.length > 0
    ? primaryList
    : (
        await Promise.allSettled(
          FALLBACK_REGIONS.flatMap((region) => [
            fetchSearch(query, key, region),
            fetchSuggestion(query, key, region),
          ])
        )
      ).flatMap((response) => (response.status === 'fulfilled' ? response.value : []));
  const seen = new Set<string>();
  const candidates: PlaceCandidate[] = [];

  for (const raw of rawList) {
    if (!isValidPlace(raw)) continue;
    const key = candidateKey(raw);
    if (seen.has(key)) continue;
    seen.add(key);
    candidates.push(toPlaceCandidate(raw));
  }

  const scored = candidates
    .map((candidate) => ({ candidate, score: relevanceScore(candidate, query) }))
    .filter((item) => item.score < 99);
  const hasDirectMatch = scored.some((item) => item.score <= 3);
  const filtered = hasDirectMatch
    ? scored.filter((item) => item.score <= 3)
    : scored;

  return filtered
    .sort((a, b) => {
      if (a.score !== b.score) return a.score - b.score;
      return a.candidate.title.localeCompare(b.candidate.title, 'zh-Hans-CN');
    })
    .slice(0, MAX_CANDIDATES)
    .map((item) => item.candidate);
}
