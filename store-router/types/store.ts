export interface Location {
  lat: number;
  lng: number;
}

export interface Store {
  id: string;
  name: string;
  address: string;
  nearbyReference: string;
  location: Location;
}

export const TRAVEL_MODES = ['comprehensive', 'driving', 'bus', 'subway'] as const;

export type TravelMode = (typeof TRAVEL_MODES)[number];

export interface RouteInfo {
  duration: number;
  distance: number;
  walkingDuration?: number;
  subwayDurationMinutes?: number | null;
  subwayWalkingMinutes?: number | null;
  polyline?: Location[];
}

export interface EnrichedStore extends Store {
  straightLineDistance: number;
  drivingDurationMinutes: number | null;
  drivingDistanceKm: number | null;
  transitDurationMinutes: number | null;
  transitWalkingMinutes: number | null;
  busNoSubwayDurationMinutes: number | null;
  busNoSubwayWalkingMinutes: number | null;
  subwayDurationMinutes: number | null;
  subwayWalkingMinutes: number | null;
  walkingDistanceKm: number | null;
  walkingDurationMinutes: number | null;
  isWalkRecommended: boolean;
  driving: RouteInfo | null;
  transit: RouteInfo | null;
  busNoSubway: RouteInfo | null;
}

export interface MapStore {
  id: string;
  name: string;
  address: string;
  nearbyReference: string;
  location: Location;
  straightDistance: number;
  role: 'top' | 'alternative' | 'other';
}

export interface RecommendModeResult {
  top: EnrichedStore;
  alternatives: EnrichedStore[];
  mapStores: MapStore[];
  copyText: string;
}

export type RecommendModes = Record<TravelMode, RecommendModeResult>;

export interface RecommendResponse {
  queryLocation: Location;
  modes: RecommendModes;
  stores: EnrichedStore[];
  meta: {
    storeCount: number;
  };
}

export interface PlaceCandidate {
  id: string;
  title: string;
  address: string;
  location: Location;
}
