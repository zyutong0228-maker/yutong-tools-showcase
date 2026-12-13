import rawSuccessFixture from './recommend-success.json';
import { EnrichedStore, RecommendModeResult, RecommendResponse, TravelMode } from '@/types/store';

type RawFixtureStore = EnrichedStore;
type RawFixtureMode = {
  top: { $ref: string };
  alternatives: Array<{ $ref: string }>;
  mapStores: [];
  copyText: string;
};
type RawFixture = Omit<RecommendResponse, 'stores' | 'modes'> & {
  stores: RawFixtureStore[];
  modes: Record<TravelMode, RawFixtureMode>;
};

export function resolveRecommendFixture(raw: RawFixture): RecommendResponse {
  const storeById = new Map(raw.stores.map((store) => [store.id, store]));
  const resolveStore = (ref: { $ref: string }) => {
    const store = storeById.get(ref.$ref);
    if (!store) throw new Error(`Missing fixture store ${ref.$ref}`);
    return store;
  };

  const modes = Object.fromEntries(
    Object.entries(raw.modes).map(([mode, value]) => {
      const top = resolveStore(value.top);
      const alternatives = value.alternatives.map(resolveStore);
      const alternativeIds = new Set(alternatives.map((store) => store.id));
      const rankedIds = new Map([top, ...alternatives].map((store, index) => [store.id, index]));
      const mapStores = raw.stores
        .map((store) => ({
          id: store.id,
          name: store.name,
          address: store.address,
          nearbyReference: store.nearbyReference,
          location: store.location,
          straightDistance: store.straightLineDistance,
          role:
            store.id === top.id
              ? 'top' as const
              : alternativeIds.has(store.id)
                ? 'alternative' as const
                : 'other' as const,
        }))
        .sort((a, b) => {
          const aRank = rankedIds.get(a.id);
          const bRank = rankedIds.get(b.id);
          if (aRank !== undefined && bRank !== undefined) return aRank - bRank;
          if (aRank !== undefined) return -1;
          if (bRank !== undefined) return 1;
          return a.straightDistance - b.straightDistance;
        });

      return [mode, { top, alternatives, mapStores, copyText: value.copyText }];
    })
  ) as Record<TravelMode, RecommendModeResult>;

  return {
    queryLocation: raw.queryLocation,
    stores: raw.stores,
    modes,
    meta: raw.meta,
  };
}

export const successFixture = resolveRecommendFixture(rawSuccessFixture as RawFixture);
