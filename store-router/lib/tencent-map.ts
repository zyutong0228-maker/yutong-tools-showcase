import { Location, RouteInfo } from '@/types/store';
import { decodeTencentPolyline } from './tencent-polyline';

const GEOCODER_URL = 'https://apis.map.qq.com/ws/geocoder/v1/';
const PLACE_SEARCH_URL = 'https://apis.map.qq.com/ws/place/v1/search';
const DRIVING_URL = 'https://apis.map.qq.com/ws/direction/v1/driving/';
const TRANSIT_URL = 'https://apis.map.qq.com/ws/direction/v1/transit/';

interface TencentGeocodeResponse {
  status: number;
  message?: string;
  request_id?: string;
  result?: {
    location?: {
      lat: number;
      lng: number;
    };
    title?: string;
    address?: string;
  };
}

interface TencentPlaceData {
  id: string;
  title: string;
  address: string;
  location: {
    lat: number;
    lng: number;
  };
}

interface TencentPlaceResponse {
  status: number;
  message?: string;
  request_id?: string;
  data?: TencentPlaceData[];
}

interface TencentTransitLine {
  vehicle?: string;
  duration?: number;
}

interface TencentDirectionStep {
  mode?: string;
  distance?: number;
  duration?: number;
  lines?: TencentTransitLine[];
  steps?: TencentDirectionStep[];
}

interface TencentDirectionResponse {
  status: number;
  message?: string;
  request_id?: string;
  result?: {
    routes?: Array<{
      distance: number;
      duration: number;
      polyline?: number[];
      steps?: TencentDirectionStep[];
    }>;
  };
}

function logTencentResponse(
  apiName: string,
  data: { status: number; message?: string; request_id?: string }
) {
  console.error(
    `[Tencent API] ${apiName} | status=${data.status} | message=${data.message ?? 'none'} | request_id=${data.request_id ?? 'none'}`
  );
}

function logDirectionRoute(
  apiName: string,
  route: RouteInfo
) {
  console.error(
    `[Tencent API] ${apiName} route | duration=${route.duration} | distance=${route.distance} | points=${route.polyline?.length ?? 0}`
  );
}

function isValidRouteInfo(value: unknown): value is RouteInfo {
  if (typeof value !== 'object' || value === null) return false;
  const info = value as Record<string, unknown>;
  const duration = info.duration;
  const distance = info.distance;
  return (
    typeof duration === 'number' &&
    typeof distance === 'number' &&
    Number.isFinite(duration) &&
    Number.isFinite(distance) &&
    duration > 0 &&
    distance > 0
  );
}

function sumWalkingDuration(steps: TencentDirectionStep[] | undefined): number | undefined {
  if (!Array.isArray(steps)) return undefined;

  const total = steps.reduce((sum, step) => {
    const nested = sumWalkingDuration(step.steps);
    if (
      step.mode?.toUpperCase() === 'WALKING' &&
      typeof step.duration === 'number' &&
      Number.isFinite(step.duration)
    ) {
      return sum + step.duration + (nested ?? 0);
    }
    return sum + (nested ?? 0);
  }, 0);

  return total > 0 ? total : undefined;
}

function getTransitVehicles(steps: TencentDirectionStep[] | undefined): Set<string> {
  const vehicles = new Set<string>();
  if (!Array.isArray(steps)) return vehicles;

  for (const step of steps) {
    const nestedVehicles = getTransitVehicles(step.steps);
    for (const vehicle of nestedVehicles) {
      vehicles.add(vehicle);
    }

    if (step.mode?.toUpperCase() !== 'TRANSIT') continue;
    if (!Array.isArray(step.lines) || step.lines.length === 0) {
      vehicles.add('UNKNOWN');
      continue;
    }

    for (const line of step.lines) {
      if (typeof line.vehicle !== 'string') {
        vehicles.add('UNKNOWN');
        continue;
      }
      const vehicle = line.vehicle.toUpperCase();
      if (vehicle === 'BUS' || vehicle === 'SUBWAY' || vehicle === 'RAIL') {
        vehicles.add(vehicle);
      } else {
        vehicles.add('UNKNOWN');
      }
    }
  }

  return vehicles;
}

function isSubwayOnlyRoute(vehicles: Set<string>): boolean {
  if (vehicles.size === 0) return false;
  return Array.from(vehicles).every((vehicle) => vehicle === 'SUBWAY' || vehicle === 'RAIL');
}

function hasSubwayOrRail(vehicles: Set<string>): boolean {
  return vehicles.has('SUBWAY') || vehicles.has('RAIL');
}

export async function geocodeAddress(
  address: string,
  key: string,
  region = '广州'
): Promise<Location> {
  const url = new URL(GEOCODER_URL);
  url.searchParams.set('address', address);
  url.searchParams.set('key', key);
  url.searchParams.set('region', region);

  const response = await fetch(url.toString());
  const data = (await response.json()) as TencentGeocodeResponse;

  if (data.status !== 0 || !data.result?.location) {
    logTencentResponse('geocoder', data);
    throw new Error(data.message || '地址解析失败');
  }

  return {
    lat: data.result.location.lat,
    lng: data.result.location.lng,
  };
}

export async function searchPlace(
  keyword: string,
  key: string,
  region = '广州'
): Promise<Location> {
  const url = new URL(PLACE_SEARCH_URL);
  url.searchParams.set('keyword', keyword);
  url.searchParams.set('boundary', `region(${region},0)`);
  url.searchParams.set('page_size', '1');
  url.searchParams.set('key', key);

  const response = await fetch(url.toString());
  const data = (await response.json()) as TencentPlaceResponse;

  if (data.status !== 0 || !data.data?.[0]?.location) {
    logTencentResponse('place_search', data);
    throw new Error(data.message || '地点搜索失败');
  }

  return {
    lat: data.data[0].location.lat,
    lng: data.data[0].location.lng,
  };
}

export async function getDrivingRoute(
  from: Location,
  to: Location,
  key: string
): Promise<RouteInfo | null> {
  const url = buildDirectionUrl(DRIVING_URL, from, to, key);
  return fetchDirectionRoute('driving', url, true);
}

export async function getTransitRoute(
  from: Location,
  to: Location,
  key: string
): Promise<RouteInfo | null> {
  const url = buildDirectionUrl(TRANSIT_URL, from, to, key);
  return fetchDirectionRoute('transit', url, false);
}

export async function getTransitNoSubwayRoute(
  from: Location,
  to: Location,
  key: string
): Promise<RouteInfo | null> {
  const url = buildDirectionUrl(TRANSIT_URL, from, to, key);
  const noSubwayUrl = new URL(url);
  noSubwayUrl.searchParams.set('policy', 'LEAST_TIME,NO_SUBWAY');
  return fetchDirectionRoute('transit_no_subway', noSubwayUrl.toString(), false);
}

function buildDirectionUrl(
  baseUrl: string,
  from: Location,
  to: Location,
  key: string
): string {
  const url = new URL(baseUrl);
  url.searchParams.set('from', `${from.lat},${from.lng}`);
  url.searchParams.set('to', `${to.lat},${to.lng}`);
  url.searchParams.set('key', key);
  return url.toString();
}

async function fetchDirectionRoute(
  apiName: string,
  url: string,
  includePolyline = false
): Promise<RouteInfo | null> {
  try {
    const response = await fetch(url);
    const data = (await response.json()) as TencentDirectionResponse;

    if (data.status !== 0 || !data.result?.routes?.[0]) {
      logTencentResponse(apiName, data);
      return null;
    }

    const route = data.result.routes[0];
    if (!isValidRouteInfo(route)) {
      console.error(
        `[Tencent API] ${apiName} invalid route data | raw=${JSON.stringify(route)}`
      );
      return null;
    }

    const info: RouteInfo = {
      duration: route.duration,
      distance: route.distance,
    };

    if (apiName === 'transit' || apiName === 'transit_no_subway') {
      const walkingDuration = sumWalkingDuration(route.steps);
      if (walkingDuration !== undefined) {
        info.walkingDuration = walkingDuration;
      }
    }

    if (apiName === 'transit') {
      const transitVehicles = getTransitVehicles(route.steps);
      const walkingDuration = info.walkingDuration;
      if (isSubwayOnlyRoute(transitVehicles) || hasSubwayOrRail(transitVehicles)) {
        info.subwayDurationMinutes = route.duration;
        info.subwayWalkingMinutes = walkingDuration ?? null;
      } else {
        info.subwayDurationMinutes = null;
        info.subwayWalkingMinutes = null;
      }
    }

    if (includePolyline && Array.isArray(route.polyline)) {
      info.polyline = decodeTencentPolyline(route.polyline);
    }

    logDirectionRoute(apiName, info);
    return info;
  } catch (error) {
    console.error(`[Tencent API] ${apiName} request failed`, error);
    return null;
  }
}
