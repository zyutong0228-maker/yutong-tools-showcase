import {
  EnrichedStore,
  Location,
  MapStore,
  RecommendModeResult,
  RecommendModes,
  RouteInfo,
  Store,
  TravelMode,
  TRAVEL_MODES,
} from '@/types/store';
import { calculateDistance } from './distance';
import {
  geocodeAddress,
  getDrivingRoute,
  getTransitNoSubwayRoute,
  getTransitRoute,
  searchPlace,
} from './tencent-map';

interface RecommendResult {
  queryLocation: Location;
  stores: EnrichedStore[];
  modes: RecommendModes;
  meta: {
    storeCount: number;
  };
}

function normalizeQuery(query: string): string {
  if (/广州市?/.test(query)) return query;
  return `广州市${query}`;
}

async function resolveLocation(query: string, key: string): Promise<Location> {
  try {
    return await geocodeAddress(query, key);
  } catch {
    const normalized = normalizeQuery(query);
    if (normalized !== query) {
      try {
        return await geocodeAddress(normalized, key);
      } catch {
        // fall through to place search
      }
    }
  }

  return await searchPlace(query, key);
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

const ULTRA_CLOSE_THRESHOLD_KM = 0.3;
const NEARBY_THRESHOLD_KM = 1.5;
const WALK_RECOMMENDED_DISTANCE_KM = 0.8;
const WALK_RECOMMENDED_MINUTES = 12;
const ALTERNATIVE_LIMIT = 4;

function estimateWalkingMinutes(distanceKm: number): number {
  return Math.ceil(distanceKm * 12);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatDuration(minutes: number | null | undefined): string {
  if (!isFiniteNumber(minutes) || minutes <= 0) return '暂不可用';
  if (minutes < 1) return '1 分钟';
  if (minutes < 60) return `${Math.round(minutes)} 分钟`;
  const hours = Math.floor(minutes / 60);
  const remaining = Math.round(minutes % 60);
  return remaining > 0 ? `${hours} 小时 ${remaining} 分钟` : `${hours} 小时`;
}

function formatKilometers(km: number | null | undefined): string | null {
  return isFiniteNumber(km) ? `${km.toFixed(1)} 公里` : null;
}

function getModeDuration(store: EnrichedStore, travelMode: TravelMode): number | null {
  if (travelMode === 'bus') return store.busNoSubwayDurationMinutes;
  if (travelMode === 'subway') return store.subwayDurationMinutes;
  if (travelMode === 'driving') return store.drivingDurationMinutes;
  return null;
}

function getBestRouteDuration(store: EnrichedStore): number | null {
  const values = [
    store.drivingDurationMinutes,
    store.transitDurationMinutes,
    store.busNoSubwayDurationMinutes,
    store.subwayDurationMinutes,
  ].filter(isFiniteNumber);
  return values.length > 0 ? Math.min(...values) : null;
}

function getComprehensiveScore(store: EnrichedStore): number {
  const bestRouteDuration = getBestRouteDuration(store);
  const walkingDuration = isFiniteNumber(store.walkingDurationMinutes)
    ? store.walkingDurationMinutes
    : estimateWalkingMinutes(store.straightLineDistance);
  const routeScore = bestRouteDuration ?? walkingDuration * 1.5;
  return routeScore + store.straightLineDistance * 2;
}

function compareComprehensiveStores(a: EnrichedStore, b: EnrichedStore): number {
  const aIsUltraClose = a.straightLineDistance <= ULTRA_CLOSE_THRESHOLD_KM;
  const bIsUltraClose = b.straightLineDistance <= ULTRA_CLOSE_THRESHOLD_KM;

  if (aIsUltraClose && !bIsUltraClose) return -1;
  if (!aIsUltraClose && bIsUltraClose) return 1;

  const aIsWalkRecommended = a.isWalkRecommended;
  const bIsWalkRecommended = b.isWalkRecommended;
  if (aIsWalkRecommended && !bIsWalkRecommended) return -1;
  if (!aIsWalkRecommended && bIsWalkRecommended) return 1;

  const aIsNearby = a.straightLineDistance <= NEARBY_THRESHOLD_KM;
  const bIsNearby = b.straightLineDistance <= NEARBY_THRESHOLD_KM;

  if (aIsNearby && bIsNearby) {
    return a.straightLineDistance - b.straightLineDistance;
  }

  if (aIsNearby && !bIsNearby) return -1;
  if (!aIsNearby && bIsNearby) return 1;

  const scoreDiff = getComprehensiveScore(a) - getComprehensiveScore(b);
  if (scoreDiff !== 0) return scoreDiff;

  return a.straightLineDistance - b.straightLineDistance;
}

function compareModeStores(travelMode: TravelMode) {
  return (a: EnrichedStore, b: EnrichedStore): number => {
    const aDuration = getModeDuration(a, travelMode);
    const bDuration = getModeDuration(b, travelMode);
    const aHasDuration = isFiniteNumber(aDuration);
    const bHasDuration = isFiniteNumber(bDuration);

    if (aHasDuration && !bHasDuration) return -1;
    if (!aHasDuration && bHasDuration) return 1;
    if (aHasDuration && bHasDuration && aDuration !== bDuration) {
      return aDuration - bDuration;
    }

    return a.straightLineDistance - b.straightLineDistance;
  };
}

export function sortStoresByTravelMode(
  stores: EnrichedStore[],
  travelMode: TravelMode = 'comprehensive'
): EnrichedStore[] {
  const compare =
    travelMode === 'comprehensive' ? compareComprehensiveStores : compareModeStores(travelMode);
  return [...stores].sort(compare);
}

function buildMapStores(
  rankedStores: EnrichedStore[],
  top: EnrichedStore,
  alternatives: EnrichedStore[]
): MapStore[] {
  const alternativeIds = new Set(alternatives.map((store) => store.id));
  const rankedStoreOrder = new Map(rankedStores.map((store, index) => [store.id, index]));

  return rankedStores
    .map((store): MapStore => {
      const role: MapStore['role'] =
        store.id === top.id
          ? 'top'
          : alternativeIds.has(store.id)
            ? 'alternative'
            : 'other';

      return {
        id: store.id,
        name: store.name,
        address: store.address,
        nearbyReference: store.nearbyReference,
        location: store.location,
        straightDistance: store.straightLineDistance,
        role,
      };
    })
    .sort((a, b) => {
      const aRank = rankedStoreOrder.get(a.id);
      const bRank = rankedStoreOrder.get(b.id);
      if (aRank !== undefined && bRank !== undefined) return aRank - bRank;
      if (aRank !== undefined) return -1;
      if (bRank !== undefined) return 1;
      return a.straightDistance - b.straightDistance;
    });
}

function buildCopyText(top: EnrichedStore, alternative: EnrichedStore | undefined, mode: TravelMode): string {
  const alternativeName = alternative?.name ?? '附近其他门店';

  if (mode === 'comprehensive' && top.isWalkRecommended) {
    const walkingDistance = formatKilometers(top.walkingDistanceKm ?? top.straightLineDistance);
    const walkingText = walkingDistance
      ? `步行大约 ${formatDuration(top.walkingDurationMinutes)}，距离约 ${walkingDistance}`
      : `步行大约 ${formatDuration(top.walkingDurationMinutes)}`;
    return `您这个位置距离【${top.name}】很近，建议直接步行前往，${walkingText}。开车或公共交通不一定更方便。另一个备选是【${alternativeName}】。`;
  }

  if (mode === 'driving') {
    const drivingDistance = formatKilometers(top.drivingDistanceKm);
    const routeText = isFiniteNumber(top.drivingDurationMinutes)
      ? `开车大约 ${formatDuration(top.drivingDurationMinutes)}${drivingDistance ? `，距离约 ${drivingDistance}` : ''}`
      : '开车路线时间暂时查不到';
    return `如果您开车，优先考虑【${top.name}】，${routeText}。另一个备选是【${alternativeName}】。`;
  }

  if (mode === 'bus') {
    const routeText = isFiniteNumber(top.busNoSubwayDurationMinutes)
      ? `公交大约 ${formatDuration(top.busNoSubwayDurationMinutes)}`
      : '暂无合适公交方案';
    return `如果您主要坐公交，优先考虑【${top.name}】，${routeText}。另一个备选是【${alternativeName}】。`;
  }

  if (mode === 'subway') {
    const routeText = isFiniteNumber(top.subwayDurationMinutes)
      ? `地铁大约 ${formatDuration(top.subwayDurationMinutes)}`
      : '暂无合适地铁方案';
    return `如果您坐地铁，优先考虑【${top.name}】，${routeText}。另一个备选是【${alternativeName}】。`;
  }

  const routeParts = [
    isFiniteNumber(top.drivingDurationMinutes)
      ? `开车大约 ${formatDuration(top.drivingDurationMinutes)}`
      : null,
    isFiniteNumber(top.transitDurationMinutes)
      ? `公共交通大约 ${formatDuration(top.transitDurationMinutes)}`
      : null,
  ].filter(Boolean);
  const routeText = routeParts.length > 0 ? `，从您附近过去${routeParts.join('，')}` : '';
  return `您这个位置更建议优先到我们【${top.name}】，综合距离和路线时间来看更合适${routeText}。另一个备选是【${alternativeName}】。`;
}

function buildModeResult(stores: EnrichedStore[], mode: TravelMode): RecommendModeResult {
  const rankedStores = sortStoresByTravelMode(stores, mode);
  const [top, ...rest] = rankedStores;
  const alternatives = rest.slice(0, ALTERNATIVE_LIMIT);

  return {
    top,
    alternatives,
    mapStores: buildMapStores(rankedStores, top, alternatives),
    copyText: buildCopyText(top, alternatives[0], mode),
  };
}

function buildModes(stores: EnrichedStore[]): RecommendModes {
  return Object.fromEntries(
    TRAVEL_MODES.map((mode) => [mode, buildModeResult(stores, mode)])
  ) as RecommendModes;
}

export async function recommendStores(
  query: string,
  key: string,
  stores: Store[],
  selectedLocation?: Location
): Promise<RecommendResult> {
  let queryLocation: Location;

  if (selectedLocation) {
    queryLocation = selectedLocation;
  } else {
    try {
      queryLocation = await resolveLocation(query, key);
    } catch (error) {
      const message = error instanceof Error ? error.message : '地址解析失败';
      console.error('[Recommend] resolve location failed:', message);
      throw new Error('没有识别到准确位置，请补充区名、地铁站名或附近 landmark。');
    }
  }

  const storesWithDistance: EnrichedStore[] = stores.map((store) => {
    const straightLineDistance = calculateDistance(queryLocation, store.location);
    const walkingDurationMinutes = estimateWalkingMinutes(straightLineDistance);

    return {
      ...store,
      straightLineDistance,
      drivingDurationMinutes: null,
      drivingDistanceKm: null,
      transitDurationMinutes: null,
      transitWalkingMinutes: null,
      busNoSubwayDurationMinutes: null,
      busNoSubwayWalkingMinutes: null,
      subwayDurationMinutes: null,
      subwayWalkingMinutes: null,
      walkingDistanceKm: straightLineDistance,
      walkingDurationMinutes,
      isWalkRecommended:
        straightLineDistance <= WALK_RECOMMENDED_DISTANCE_KM ||
        walkingDurationMinutes <= WALK_RECOMMENDED_MINUTES,
      driving: null as RouteInfo | null,
      transit: null as RouteInfo | null,
      busNoSubway: null as RouteInfo | null,
    };
  });

  const enrichedStores: EnrichedStore[] = [];
  for (const store of storesWithDistance.sort(
    (a, b) => a.straightLineDistance - b.straightLineDistance
  )) {
    const driving = await getDrivingRoute(queryLocation, store.location, key);
    await sleep(350);
    const transit = await getTransitRoute(queryLocation, store.location, key);
    await sleep(350);
    const busNoSubway = await getTransitNoSubwayRoute(queryLocation, store.location, key);
    await sleep(350);

    enrichedStores.push({
      ...store,
      driving,
      transit,
      busNoSubway,
      drivingDurationMinutes: driving?.duration ?? null,
      drivingDistanceKm: driving ? driving.distance / 1000 : null,
      transitDurationMinutes: transit?.duration ?? null,
      transitWalkingMinutes: transit?.walkingDuration ?? null,
      busNoSubwayDurationMinutes: busNoSubway?.duration ?? null,
      busNoSubwayWalkingMinutes: busNoSubway?.walkingDuration ?? null,
      subwayDurationMinutes: transit?.subwayDurationMinutes ?? null,
      subwayWalkingMinutes: transit?.subwayWalkingMinutes ?? null,
    });
  }

  return {
    queryLocation,
    stores: enrichedStores,
    modes: buildModes(enrichedStores),
    meta: {
      storeCount: enrichedStores.length,
    },
  };
}
