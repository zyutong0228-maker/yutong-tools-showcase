'use client';

import { useState } from 'react';
import { EnrichedStore, TravelMode } from '@/types/store';
import { CopyIcon, CheckIcon } from './Icons';

interface CopyMessageProps {
  top: EnrichedStore;
  alternative?: EnrichedStore;
  travelMode: TravelMode;
  copyText?: string;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatDuration(minutes: number): string {
  if (minutes <= 0 || !Number.isFinite(minutes)) return '暂不可用';
  if (minutes < 1) return '1 分钟';
  if (minutes < 60) return `${Math.round(minutes)} 分钟`;
  const hours = Math.floor(minutes / 60);
  const remaining = Math.round(minutes % 60);
  return remaining > 0 ? `${hours} 小时 ${remaining} 分钟` : `${hours} 小时`;
}

function formatKilometers(km: number | null | undefined): string | null {
  return isFiniteNumber(km) ? `${km.toFixed(1)} 公里` : null;
}

function getWalkingMinutes(top: EnrichedStore): number {
  if (isFiniteNumber(top.walkingDurationMinutes)) return top.walkingDurationMinutes;
  const distance = isFiniteNumber(top.walkingDistanceKm)
    ? top.walkingDistanceKm
    : top.straightLineDistance;
  return Math.ceil(distance * 12);
}

function getDrivingDuration(top: EnrichedStore): number | null {
  if (isFiniteNumber(top.drivingDurationMinutes)) return top.drivingDurationMinutes;
  if (isFiniteNumber(top.driving?.duration)) return top.driving.duration;
  return null;
}

function getDrivingDistance(top: EnrichedStore): number | null {
  if (isFiniteNumber(top.drivingDistanceKm)) return top.drivingDistanceKm;
  if (isFiniteNumber(top.driving?.distance)) return top.driving.distance / 1000;
  return null;
}

function getTransitDuration(top: EnrichedStore): number | null {
  if (isFiniteNumber(top.transitDurationMinutes)) return top.transitDurationMinutes;
  if (isFiniteNumber(top.transit?.duration)) return top.transit.duration;
  return null;
}

function getMessage(top: EnrichedStore, alternativeName: string, travelMode: TravelMode): string {
  const drivingDuration = getDrivingDuration(top);
  const drivingDistance = formatKilometers(getDrivingDistance(top));
  const transitDuration = getTransitDuration(top);
  const walkingMinutes = getWalkingMinutes(top);
  const walkingDistance = formatKilometers(top.walkingDistanceKm ?? top.straightLineDistance);

  if (travelMode === 'comprehensive' && top.isWalkRecommended) {
    const walkingText = walkingDistance
      ? `步行大约 ${formatDuration(walkingMinutes)}，距离约 ${walkingDistance}`
      : `步行大约 ${formatDuration(walkingMinutes)}`;
    return `您这个位置距离【${top.name}】很近，建议直接步行前往，${walkingText}。开车或公共交通不一定更方便。另一个备选是【${alternativeName}】。`;
  }

  if (travelMode === 'driving') {
    const routeText = isFiniteNumber(drivingDuration)
      ? `开车大约 ${formatDuration(drivingDuration)}${drivingDistance ? `，距离约 ${drivingDistance}` : ''}`
      : '开车路线时间暂时查不到';
    return `如果您开车，优先考虑【${top.name}】，${routeText}。另一个备选是【${alternativeName}】。`;
  }

  if (travelMode === 'bus') {
    if (isFiniteNumber(top.busNoSubwayDurationMinutes)) {
      return `如果您主要坐公交，优先考虑【${top.name}】，公交大约 ${formatDuration(top.busNoSubwayDurationMinutes)}。另一个备选是【${alternativeName}】。`;
    }

    return `如果您主要坐公交，【${top.name}】暂无合适公交方案。另一个备选是【${alternativeName}】。`;
  }

  if (travelMode === 'subway') {
    if (isFiniteNumber(top.subwayDurationMinutes)) {
      return `如果您坐地铁，优先考虑【${top.name}】，地铁大约 ${formatDuration(top.subwayDurationMinutes)}。另一个备选是【${alternativeName}】。`;
    }

    return `如果您坐地铁，【${top.name}】暂无合适地铁方案。另一个备选是【${alternativeName}】。`;
  }

  const parts = [
    isFiniteNumber(drivingDuration) ? `开车大约 ${formatDuration(drivingDuration)}` : null,
    isFiniteNumber(transitDuration) ? `公共交通大约 ${formatDuration(transitDuration)}` : null,
  ].filter(Boolean);
  const routeText = parts.length > 0 ? `，从您附近过去${parts.join('，')}` : '';
  return `您这个位置更建议优先到我们【${top.name}】，综合距离和路线时间来看更合适${routeText}。另一个备选是【${alternativeName}】。`;
}

export function CopyMessage({ top, alternative, travelMode, copyText }: CopyMessageProps) {
  const [copied, setCopied] = useState(false);
  const alternativeName = alternative?.name ?? '附近其他门店';
  const message = copyText ?? getMessage(top, alternativeName, travelMode);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(message);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="flex items-start gap-3 rounded-lg border border-gray-100 bg-gray-50/70 p-3">
      <p className="flex-1 text-xs leading-5 text-gray-600">{message}</p>
      <button
        type="button"
        onClick={handleCopy}
        className="inline-flex shrink-0 items-center rounded-md bg-emerald-600 px-2.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-emerald-700"
      >
        {copied ? (
          <>
            <CheckIcon className="mr-1 h-3.5 w-3.5" />
            已复制
          </>
        ) : (
          <>
            <CopyIcon className="mr-1 h-3.5 w-3.5" />
            复制
          </>
        )}
      </button>
    </div>
  );
}
