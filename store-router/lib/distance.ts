import { Location } from '@/types/store';

export function calculateDistance(a: Location, b: Location): number {
  const earthRadiusKm = 6371;
  const dLat = toRadians(b.lat - a.lat);
  const dLng = toRadians(b.lng - a.lng);
  const lat1 = toRadians(a.lat);
  const lat2 = toRadians(b.lat);

  const haversine =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
  const centralAngle = 2 * Math.atan2(Math.sqrt(haversine), Math.sqrt(1 - haversine));

  return earthRadiusKm * centralAngle;
}

export function calculateDistanceMeters(a: Location, b: Location): number {
  return calculateDistance(a, b) * 1000;
}

function toRadians(degrees: number): number {
  return (degrees * Math.PI) / 180;
}
