'use client';

import { EnrichedStore, TravelMode } from '@/types/store';
import { BusIcon, CarIcon, RouteIcon, LocationIcon, SubwayIcon } from './Icons';

interface AlternativeStoresProps {
  stores: EnrichedStore[];
  travelMode: TravelMode;
}

interface WalkingSummary {
  distanceKm: number;
  durationMinutes: number;
  isRecommended: boolean;
}

interface StoreMetric {
  label: string;
  value: string;
  detail?: string;
  icon: React.ReactNode;
}

function formatDuration(minutes: number | null | undefined): string {
  if (minutes === undefined || minutes === null || minutes < 0 || !Number.isFinite(minutes)) {
    return '暂缺';
  }
  if (minutes === 0) return '0 分钟';
  if (minutes < 1) return '1 分钟';
  if (minutes < 60) return `${Math.round(minutes)} 分钟`;
  const hours = Math.floor(minutes / 60);
  const remaining = Math.round(minutes % 60);
  return remaining > 0 ? `${hours} 小时 ${remaining} 分钟` : `${hours} 小时`;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatKilometers(km: number | null | undefined): string {
  if (!isFiniteNumber(km)) return '暂缺';
  return `${km.toFixed(1)} 公里`;
}

function getWalkingSummary(store: EnrichedStore): WalkingSummary {
  const distanceKm =
    isFiniteNumber(store.walkingDistanceKm)
      ? store.walkingDistanceKm
      : isFiniteNumber(store.straightLineDistance)
        ? store.straightLineDistance
        : 0;
  const durationMinutes =
    isFiniteNumber(store.walkingDurationMinutes)
      ? store.walkingDurationMinutes
      : Math.ceil(distanceKm * 12);
  const isRecommended =
    typeof store.isWalkRecommended === 'boolean'
      ? store.isWalkRecommended
      : distanceKm <= 0.8 || durationMinutes <= 12;

  return { distanceKm, durationMinutes, isRecommended };
}

function getDrivingDuration(store: EnrichedStore): number | null {
  if (isFiniteNumber(store.drivingDurationMinutes)) return store.drivingDurationMinutes;
  if (isFiniteNumber(store.driving?.duration)) return store.driving.duration;
  return null;
}

function getDrivingDistanceKm(store: EnrichedStore): number | null {
  if (isFiniteNumber(store.drivingDistanceKm)) return store.drivingDistanceKm;
  if (isFiniteNumber(store.driving?.distance)) return store.driving.distance / 1000;
  return null;
}

function getTransitWalkingMinutes(
  minutes: number | null | undefined,
  fallback?: number
): number | null {
  if (isFiniteNumber(minutes)) return minutes;
  if (isFiniteNumber(fallback)) return fallback;
  return null;
}

function formatDrivingMetric(store: EnrichedStore): StoreMetric {
  const duration = getDrivingDuration(store);
  const distance = getDrivingDistanceKm(store);
  return {
    label: '开车',
    value: isFiniteNumber(duration) ? `约 ${formatDuration(duration)}` : '路线暂缺',
    detail: isFiniteNumber(distance) ? formatKilometers(distance) : undefined,
    icon: <CarIcon className="h-3.5 w-3.5 text-emerald-700" />,
  };
}

function formatBusMetric(store: EnrichedStore): StoreMetric {
  if (isFiniteNumber(store.busNoSubwayDurationMinutes)) {
    const walking = getTransitWalkingMinutes(
      store.busNoSubwayWalkingMinutes,
      store.busNoSubway?.walkingDuration
    );
    return {
      label: '公交',
      value: `约 ${formatDuration(store.busNoSubwayDurationMinutes)}`,
      detail: isFiniteNumber(walking) ? `含步行约 ${formatDuration(walking)}` : undefined,
      icon: <BusIcon className="h-3.5 w-3.5 text-emerald-700" />,
    };
  }

  return {
    label: '公交',
    value: '暂无合适公交方案',
    icon: <BusIcon className="h-3.5 w-3.5 text-emerald-700" />,
  };
}

function formatSubwayMetric(store: EnrichedStore): StoreMetric {
  if (isFiniteNumber(store.subwayDurationMinutes)) {
    const walking = getTransitWalkingMinutes(
      store.subwayWalkingMinutes,
      store.transit?.walkingDuration
    );
    return {
      label: '地铁',
      value: `约 ${formatDuration(store.subwayDurationMinutes)}`,
      detail: isFiniteNumber(walking) ? `含步行约 ${formatDuration(walking)}` : undefined,
      icon: <SubwayIcon className="h-3.5 w-3.5 text-emerald-700" />,
    };
  }

  return {
    label: '地铁',
    value: '暂无合适地铁方案',
    icon: <SubwayIcon className="h-3.5 w-3.5 text-emerald-700" />,
  };
}

function formatWalkingMetric(store: EnrichedStore): StoreMetric {
  const walking = getWalkingSummary(store);
  return {
    label: walking.isRecommended ? '建议步行' : '步行参考',
    value: `约 ${formatDuration(walking.durationMinutes)}`,
    detail: formatKilometers(walking.distanceKm),
    icon: <RouteIcon className="h-3.5 w-3.5 text-emerald-700" />,
  };
}

function getPrimaryMetric(store: EnrichedStore, travelMode: TravelMode): StoreMetric {
  const walking = getWalkingSummary(store);

  if (travelMode === 'comprehensive' && walking.isRecommended) {
    return formatWalkingMetric(store);
  }

  if (travelMode === 'driving') return formatDrivingMetric(store);
  if (travelMode === 'bus') return formatBusMetric(store);
  if (travelMode === 'subway') return formatSubwayMetric(store);

  return {
    label: '综合参考',
    value: formatKilometers(store.straightLineDistance),
    detail: '结合距离和路线时间',
    icon: <RouteIcon className="h-3.5 w-3.5 text-emerald-700" />,
  };
}

export function AlternativeStores({ stores, travelMode }: AlternativeStoresProps) {
  if (stores.length === 0) return null;

  return (
    <div className="mt-5">
      <div className="mb-3 flex items-center gap-2">
        <h3 className="text-xs font-semibold text-gray-500">
          其他备选
        </h3>
        <span className="rounded-full bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium text-gray-500">
          {stores.length}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
        {stores.map((store, index) => {
          const primary = getPrimaryMetric(store, travelMode);

          return (
            <div
              key={store.id}
              className="flex h-full flex-col rounded-xl border border-gray-200 bg-white p-3 transition-all hover:border-emerald-100 hover:bg-emerald-50/20 hover:shadow-sm"
            >
              <div className="mb-1.5 flex items-center gap-2">
                <span className="flex h-4 w-4 items-center justify-center rounded-full bg-gray-100 text-[9px] font-semibold text-gray-500">
                  {index + 2}
                </span>
                <h4 className="text-sm font-semibold text-gray-900">{store.name}</h4>
              </div>

              <div className="mb-1 flex items-start gap-1 text-xs text-gray-600">
                <LocationIcon className="mt-0.5 h-3 w-3 shrink-0 text-gray-400" />
                <span>{store.address}</span>
              </div>

              {store.nearbyReference && (
                <p className="mb-2 text-[11px] text-gray-500">
                  附近：{store.nearbyReference}
                </p>
              )}

              <div className="mt-auto rounded-lg border border-emerald-100 bg-emerald-50 px-2.5 py-2 shadow-sm shadow-emerald-100/50">
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-emerald-800">
                  {primary.icon}
                  <span>{primary.label}</span>
                </div>
                <p className="mt-1 text-sm font-semibold text-gray-950">{primary.value}</p>
                {primary.detail && (
                  <p className="mt-0.5 text-[11px] text-emerald-800">{primary.detail}</p>
                )}
              </div>

            </div>
          );
        })}
      </div>
    </div>
  );
}
