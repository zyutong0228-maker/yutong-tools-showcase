'use client';

import type { ReactNode } from 'react';
import { EnrichedStore, TravelMode } from '@/types/store';
import { CopyMessage } from './CopyMessage';
import { BusIcon, CarIcon, RouteIcon, LocationIcon, SubwayIcon } from './Icons';

interface TopRecommendationProps {
  store: EnrichedStore;
  alternative?: EnrichedStore;
  travelMode: TravelMode;
  copyText: string;
}

interface WalkingSummary {
  distanceKm: number;
  durationMinutes: number;
  isRecommended: boolean;
}

interface PrimarySummary {
  title: string;
  icon: ReactNode;
}

interface SummaryMetric {
  label: string;
  value: string;
  detail?: string;
  icon: ReactNode;
  emphasis?: boolean;
}

function formatDuration(minutes: number): string {
  if (minutes < 0 || !Number.isFinite(minutes)) return '暂不可用';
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

function getTransitDuration(store: EnrichedStore): number | null {
  if (isFiniteNumber(store.transitDurationMinutes)) return store.transitDurationMinutes;
  if (isFiniteNumber(store.transit?.duration)) return store.transit.duration;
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

function formatModeLabel(travelMode: TravelMode): string {
  const labels: Record<TravelMode, string> = {
    comprehensive: '综合推荐',
    driving: '开车',
    bus: '公交',
    subway: '地铁',
  };
  return labels[travelMode];
}

function formatMetricDuration(minutes: number | null | undefined): string | null {
  return isFiniteNumber(minutes) ? `约 ${formatDuration(minutes)}` : null;
}

function getPrimarySummary(store: EnrichedStore, travelMode: TravelMode): PrimarySummary {
  const walking = getWalkingSummary(store);

  if (travelMode === 'comprehensive' && walking.isRecommended) {
    return {
      title: '建议步行',
      icon: <RouteIcon className="h-4 w-4" />,
    };
  }

  if (travelMode === 'driving') {
    return {
      title: '开车推荐',
      icon: <CarIcon className="h-4 w-4" />,
    };
  }

  if (travelMode === 'bus') {
    return {
      title: '公交推荐',
      icon: <BusIcon className="h-4 w-4" />,
    };
  }

  if (travelMode === 'subway') {
    return {
      title: '地铁推荐',
      icon: <SubwayIcon className="h-4 w-4" />,
    };
  }

  return {
    title: '综合最合适',
    icon: <RouteIcon className="h-4 w-4" />,
  };
}

function getSummaryMetrics(store: EnrichedStore, travelMode: TravelMode): SummaryMetric[] {
  const walking = getWalkingSummary(store);
  const drivingDuration = getDrivingDuration(store);
  const drivingDistanceKm = getDrivingDistanceKm(store);
  const transitDuration = getTransitDuration(store);
  const transitWalking = getTransitWalkingMinutes(
    store.transitWalkingMinutes,
    store.transit?.walkingDuration
  );
  const busWalking = getTransitWalkingMinutes(
    store.busNoSubwayWalkingMinutes,
    store.busNoSubway?.walkingDuration
  );
  const subwayWalking = getTransitWalkingMinutes(
    store.subwayWalkingMinutes,
    store.transit?.walkingDuration
  );

  const distanceMetric: SummaryMetric = {
    label: '直线距离',
    value: formatKilometers(store.straightLineDistance),
    detail: '估算',
    icon: <LocationIcon className="h-4 w-4" />,
  };
  const drivingTimeMetric: SummaryMetric = {
    label: '开车',
    value: formatMetricDuration(drivingDuration) ?? '路线暂缺',
    detail: isFiniteNumber(drivingDistanceKm)
      ? `路线距离 ${formatKilometers(drivingDistanceKm)}`
      : undefined,
    icon: <CarIcon className="h-4 w-4" />,
    emphasis: travelMode === 'driving',
  };
  const transitMetric: SummaryMetric = {
    label: '公共交通',
    value: formatMetricDuration(transitDuration) ?? '路线暂缺',
    detail: isFiniteNumber(transitWalking)
      ? `含步行约 ${formatDuration(transitWalking)}`
      : undefined,
    icon: <RouteIcon className="h-4 w-4" />,
  };
  const walkingTimeMetric: SummaryMetric = {
    label: '步行',
    value: `约 ${formatDuration(walking.durationMinutes)}`,
    icon: <RouteIcon className="h-4 w-4" />,
    emphasis: travelMode === 'comprehensive' && walking.isRecommended,
  };
  const walkingDistanceMetric: SummaryMetric = {
    label: '距离',
    value: formatKilometers(walking.distanceKm),
    detail: '步行估算',
    icon: <LocationIcon className="h-4 w-4" />,
    emphasis: travelMode === 'comprehensive' && walking.isRecommended,
  };
  const busTimeMetric: SummaryMetric = {
    label: '公交',
    value: formatMetricDuration(store.busNoSubwayDurationMinutes) ?? '暂无合适公交方案',
    detail: isFiniteNumber(busWalking) ? `含步行约 ${formatDuration(busWalking)}` : undefined,
    icon: <BusIcon className="h-4 w-4" />,
    emphasis: travelMode === 'bus',
  };
  const subwayTimeMetric: SummaryMetric = {
    label: '地铁',
    value: formatMetricDuration(store.subwayDurationMinutes) ?? '暂无合适地铁方案',
    detail: isFiniteNumber(subwayWalking)
      ? `含步行约 ${formatDuration(subwayWalking)}`
      : undefined,
    icon: <SubwayIcon className="h-4 w-4" />,
    emphasis: travelMode === 'subway',
  };

  if (travelMode === 'driving') {
    return [
      drivingTimeMetric,
      distanceMetric,
    ];
  }

  if (travelMode === 'bus') {
    return [
      busTimeMetric,
      distanceMetric,
    ];
  }

  if (travelMode === 'subway') {
    return [
      subwayTimeMetric,
      distanceMetric,
    ];
  }

  if (walking.isRecommended) {
    return [walkingTimeMetric, walkingDistanceMetric];
  }

  return [distanceMetric, drivingTimeMetric, transitMetric];
}

export function TopRecommendation({ store, alternative, travelMode, copyText }: TopRecommendationProps) {
  const routeUnavailable = !store.transit && !store.driving && !store.busNoSubway;
  const primary = getPrimarySummary(store, travelMode);
  const summaryMetrics = getSummaryMetrics(store, travelMode);
  const metricGridClass = summaryMetrics.length === 2 ? 'grid-cols-2' : 'grid-cols-3';

  return (
    <div className="relative overflow-hidden rounded-2xl border border-gray-200 bg-white p-4 shadow-sm">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
              第一推荐
            </span>
            <span className="inline-flex items-center rounded-full bg-gray-100 px-2.5 py-0.5 text-[11px] font-medium text-gray-600">
              {formatModeLabel(travelMode)}
            </span>
            {routeUnavailable && (
              <span className="text-[11px] text-amber-700">
                路线时间暂不可用，已按直线距离排序
              </span>
            )}
          </div>

          <h2 className="font-display mt-2 text-2xl font-semibold text-gray-900">
            {store.name}
          </h2>

          <div className="mt-1.5 flex items-start gap-1.5 text-sm text-gray-600">
            <LocationIcon className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" />
            <span className="truncate">{store.address}</span>
          </div>

          {store.nearbyReference && (
            <p className="mt-1.5 text-xs text-gray-500">
              附近参考点：{store.nearbyReference}
            </p>
          )}
        </div>

        <div className="w-full shrink-0 lg:w-[360px]">
          <div className="rounded-xl border border-emerald-100 bg-emerald-50 p-3 shadow-sm shadow-emerald-100/60">
            <div className="flex items-center gap-2 text-sm font-semibold text-emerald-900">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-white text-emerald-700 shadow-sm">
                {primary.icon}
              </span>
              <span>{primary.title}</span>
            </div>
            <div className={`mt-3 grid ${metricGridClass} gap-2`}>
              {summaryMetrics.map((metric) => (
                <div
                  key={`${metric.label}-${metric.value}`}
                  className={[
                    'min-w-0 rounded-lg border px-2.5 py-2',
                    metric.emphasis
                      ? 'border-emerald-200 bg-white shadow-sm'
                      : 'border-emerald-100 bg-white/65',
                  ].join(' ')}
                >
                  <div className="flex items-center gap-1 text-[10px] font-medium text-emerald-800">
                    <span className="shrink-0 text-emerald-700 [&>svg]:h-3.5 [&>svg]:w-3.5">{metric.icon}</span>
                    <span className="whitespace-nowrap">{metric.label}</span>
                  </div>
                  <p className="mt-1 truncate text-sm font-semibold text-gray-950">
                    {metric.value}
                  </p>
                  {metric.detail && (
                    <p className="mt-0.5 truncate text-[10px] text-emerald-800">
                      {metric.detail}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      <div className="mt-4 border-t border-gray-100 pt-3 opacity-80">
        <CopyMessage top={store} alternative={alternative} travelMode={travelMode} copyText={copyText} />
      </div>
    </div>
  );
}
