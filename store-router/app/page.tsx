'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import type { ReactNode } from 'react';
import { SearchForm } from './components/SearchForm';
import { TopRecommendation } from './components/TopRecommendation';
import { AlternativeStores } from './components/AlternativeStores';
import { MapPreview } from './components/MapPreview';
import { StoreListPanel } from './components/StoreListPanel';
import {
  Store,
  RecommendResponse,
  PlaceCandidate,
  Location,
  TravelMode,
  TRAVEL_MODES,
} from '@/types/store';
import allStores from '@/data/stores.json';
import { BusIcon, CarIcon, LocationIcon, RouteIcon, SubwayIcon } from './components/Icons';

function isRecommendResponse(data: unknown): data is RecommendResponse {
  if (!data || typeof data !== 'object') return false;
  const d = data as Record<string, unknown>;
  const modes = d.modes as Record<string, unknown> | undefined;
  return (
    'queryLocation' in d &&
    'stores' in d &&
    Array.isArray(d.stores) &&
    typeof modes === 'object' &&
    modes !== null &&
    TRAVEL_MODES.every((mode) => {
      const result = modes[mode] as Record<string, unknown> | undefined;
      return (
        typeof result === 'object' &&
        result !== null &&
        'top' in result &&
        Array.isArray(result.alternatives) &&
        Array.isArray(result.mapStores) &&
        typeof result.copyText === 'string'
      );
    })
  );
}

const TRAVEL_MODE_OPTIONS: Array<{
  value: TravelMode;
  label: string;
  description: string;
  icon: ReactNode;
}> = [
  {
    value: 'comprehensive',
    label: '综合',
    description: '默认推荐最合适门店',
    icon: <RouteIcon className="h-4 w-4" />,
  },
  {
    value: 'driving',
    label: '开车',
    description: '如果开车，哪家最方便',
    icon: <CarIcon className="h-4 w-4" />,
  },
  {
    value: 'bus',
    label: '公交',
    description: '主要坐公交，哪家最方便',
    icon: <BusIcon className="h-4 w-4" />,
  },
  {
    value: 'subway',
    label: '地铁',
    description: '如果坐地铁，哪家最方便',
    icon: <SubwayIcon className="h-4 w-4" />,
  },
];

function LoadingSpinner() {
  return (
    <svg
      className="h-8 w-8 animate-spin text-emerald-600"
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
    >
      <circle
        className="opacity-25"
        cx="12"
        cy="12"
        r="10"
        stroke="currentColor"
        strokeWidth="4"
      />
      <path
        className="opacity-75"
        fill="currentColor"
        d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
      />
    </svg>
  );
}

function EmptyState() {
  return (
    <div className="pointer-events-none flex min-h-[420px] flex-col items-center justify-center rounded-2xl border border-dashed border-gray-300 bg-white p-6 text-center">
      <LocationIcon className="h-12 w-12 text-gray-300" />
      <p className="mt-5 text-base font-medium text-gray-900">输入地址，获取门店推荐</p>
      <p className="mt-1 max-w-md text-sm text-gray-500">
        试试输入：越秀公园、北京路步行街、珠江新城
      </p>
    </div>
  );
}

function LoadingState() {
  return (
    <div className="pointer-events-none flex min-h-[420px] flex-col items-center justify-center rounded-2xl border border-gray-200 bg-white p-6 text-center">
      <LoadingSpinner />
      <p className="mt-5 text-base font-medium text-gray-900">正在解析地址并计算路线时间</p>
      <p className="mt-1 text-sm text-gray-500">请稍候，通常需要几秒…</p>
    </div>
  );
}

function ModeTabs({
  selectedMode,
  onChange,
}: {
  selectedMode: TravelMode;
  onChange: (mode: TravelMode) => void;
}) {
  return (
    <div className="rounded-2xl border border-gray-200 bg-white p-3 shadow-sm">
      <div className="mb-2 flex items-center justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-gray-900">按出行方式推荐</p>
          <p className="text-xs text-gray-500">切换后只更新当前结果，不重新计算路线</p>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2 rounded-xl bg-gray-50 p-1.5 sm:grid-cols-4">
        {TRAVEL_MODE_OPTIONS.map((option) => {
          const selected = selectedMode === option.value;
          return (
            <button
              key={option.value}
              type="button"
              onClick={() => onChange(option.value)}
              className={[
                'group rounded-lg border px-2.5 py-2.5 text-left transition-all focus:outline-none focus:ring-2 focus:ring-emerald-200',
                selected
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-800 shadow-sm shadow-emerald-100/70'
                  : 'border-transparent bg-white/70 text-gray-600 hover:border-gray-200 hover:bg-white hover:text-gray-900 hover:shadow-sm',
              ].join(' ')}
              aria-pressed={selected}
            >
              <span className="flex items-center gap-1.5 text-xs font-semibold">
                <span
                  className={[
                    'flex h-6 w-6 shrink-0 items-center justify-center rounded-md transition-colors',
                    selected
                      ? 'bg-white text-emerald-700'
                      : 'bg-gray-100 text-gray-500 group-hover:bg-emerald-50 group-hover:text-emerald-700',
                  ].join(' ')}
                >
                  {option.icon}
                </span>
                {option.label}
              </span>
              <span className="mt-1 block text-[10px] leading-4 text-gray-500">
                {option.description}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default function Home() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<RecommendResponse | null>(null);
  const [candidates, setCandidates] = useState<PlaceCandidate[] | null>(null);
  const [candidateLoading, setCandidateLoading] = useState(false);
  const [selectedTravelMode, setSelectedTravelMode] = useState<TravelMode>('comprehensive');
  const [searchCardHeight, setSearchCardHeight] = useState<number>();
  const [resultColumnHeight, setResultColumnHeight] = useState<number>();
  const searchCardRef = useRef<HTMLDivElement | null>(null);
  const resultColumnRef = useRef<HTMLDivElement | null>(null);
  const searchQueryRef = useRef<string>('');
  const lastSearchRef = useRef<{ query: string; selectedLocation?: Location } | null>(null);
  const recommendRequestIdRef = useRef(0);
  const candidateAbortRef = useRef<AbortController | null>(null);
  const stores = allStores as Store[];
  const hasResult = result !== null && !loading;
  const currentModeResult = result?.modes[selectedTravelMode] ?? null;

  useEffect(() => {
    if (!searchCardRef.current) return;

    const updateHeight = () => {
      if (!searchCardRef.current) return;
      setSearchCardHeight(searchCardRef.current.offsetHeight);
    };

    updateHeight();

    const observer = new ResizeObserver(updateHeight);
    observer.observe(searchCardRef.current);

    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!hasResult || !resultColumnRef.current) {
      setResultColumnHeight(undefined);
      return;
    }

    const updateHeight = () => {
      if (!resultColumnRef.current) return;
      setResultColumnHeight(resultColumnRef.current.offsetHeight);
    };

    updateHeight();

    const observer = new ResizeObserver(updateHeight);
    observer.observe(resultColumnRef.current);

    return () => observer.disconnect();
  }, [hasResult]);

  const handleRecommend = useCallback(async (
    query: string,
    selectedLocation: Location | undefined
  ) => {
    const requestId = recommendRequestIdRef.current + 1;
    recommendRequestIdRef.current = requestId;
    lastSearchRef.current = { query, selectedLocation };
    candidateAbortRef.current?.abort();
    candidateAbortRef.current = null;
    setCandidateLoading(false);
    setLoading(true);
    setError(null);
    setResult(null);
    setCandidates(null);
    setSelectedTravelMode('comprehensive');

    try {
      const response = await fetch('/api/recommend', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, selectedLocation }),
      });

      console.log('[page] recommend api status', response.status);
      const json: unknown = await response.json();
      if (recommendRequestIdRef.current !== requestId) return;

      if (!response.ok) {
        const errorMessage =
          json && typeof json === 'object' && 'error' in json && typeof json.error === 'string'
            ? json.error
            : json && typeof json === 'object' && 'message' in json && typeof json.message === 'string'
              ? json.message
              : '查询失败，请稍后重试';
        console.error('[page] recommend api error', { status: response.status, body: json });
        setError(errorMessage);
        return;
      }

      if (!isRecommendResponse(json)) {
        console.error('[page] recommend api invalid fields', json);
        setError('查询结果字段不完整，请稍后重试');
        return;
      }

      console.log('[page] recommend api success fields', {
        hasQueryLocation: !!json.queryLocation,
        modes: Object.keys(json.modes),
        storeCount: json.stores.length,
      });

      setResult(json);
    } catch (error) {
      if (recommendRequestIdRef.current !== requestId) return;
      console.error('[page] recommend error', error);
      setError('网络错误，请稍后重试');
    } finally {
      if (recommendRequestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, []);

  const fetchCandidates = async (query: string) => {
    candidateAbortRef.current?.abort();
    const controller = new AbortController();
    candidateAbortRef.current = controller;
    setCandidateLoading(true);

    try {
      const response = await fetch('/api/place-candidates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query }),
        signal: controller.signal,
      });

      console.log('[page] candidates api status', response.status);
      const json: unknown = await response.json();
      if (controller.signal.aborted || searchQueryRef.current !== query) return;

      const list =
        json && typeof json === 'object' && 'candidates' in json && Array.isArray(json.candidates)
          ? (json.candidates as PlaceCandidate[])
          : [];

      setCandidates(list);
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      if (searchQueryRef.current !== query) return;
      console.error('[page] candidates error', error);
      setCandidates([]);
    } finally {
      if (candidateAbortRef.current === controller) {
        candidateAbortRef.current = null;
        setCandidateLoading(false);
      }
    }
  };

  const handleSearch = (query: string) => {
    setCandidates(null);
    void handleRecommend(query, undefined);
  };

  const handleQueryChange = (query: string) => {
    searchQueryRef.current = query;
    if (!query) {
      candidateAbortRef.current?.abort();
      candidateAbortRef.current = null;
      setCandidates(null);
      setCandidateLoading(false);
      return;
    }
    void fetchCandidates(query);
  };

  const handleSelectCandidate = (candidate: PlaceCandidate) => {
    void handleRecommend(searchQueryRef.current, candidate.location);
  };

  return (
    <main className="min-h-screen bg-[#fafafa] px-6 py-8">
      <div className="mx-auto max-w-6xl">
        <header className="mb-6 flex items-end justify-between">
          <div>
            <h1 className="font-display text-2xl font-semibold tracking-tight text-gray-900">
              智能门店推荐工具
            </h1>
            <p className="mt-2 text-sm text-gray-500">
              输入出发地址、地铁站、小区或学校，推荐最合适的门店。
            </p>
          </div>
          <span className="hidden rounded-md border border-gray-200 bg-white px-2.5 py-1 text-xs font-medium text-gray-500 sm:inline-block">
            内部工具
          </span>
        </header>

        <div className="space-y-6">
          <section
            className="grid grid-cols-1 gap-6 lg:grid-cols-[360px_minmax(0,1fr)] lg:items-start"
          >
            <div
              ref={searchCardRef}
              className="relative z-50 pointer-events-auto rounded-2xl border border-gray-200 bg-white p-6 shadow-sm"
            >
              <SearchForm
                onSearch={handleSearch}
                onSelectCandidate={handleSelectCandidate}
                onFetchCandidates={handleQueryChange}
                candidates={candidates}
                candidateLoading={candidateLoading}
                loading={loading}
                error={error}
              />
            </div>

            <div className="relative z-10 min-h-0">
              {!result && !loading && <EmptyState />}
              {loading && <LoadingState />}
              {hasResult && currentModeResult && (
                <MapPreview
                  queryLocation={result.queryLocation}
                  top={currentModeResult.top}
                  alternatives={currentModeResult.alternatives}
                  mapStores={currentModeResult.mapStores}
                  height={searchCardHeight}
                  className="relative z-10"
                />
              )}
            </div>
          </section>

          <section className="grid grid-cols-1 gap-6 lg:grid-cols-[360px_minmax(0,1fr)] lg:items-start">
            <StoreListPanel stores={stores} fill={hasResult} height={resultColumnHeight} />

            <div ref={resultColumnRef} className={hasResult ? 'space-y-4' : ''}>
              {hasResult && currentModeResult && (
                <>
                  <ModeTabs
                    selectedMode={selectedTravelMode}
                    onChange={setSelectedTravelMode}
                  />
                  <TopRecommendation
                    store={currentModeResult.top}
                    alternative={currentModeResult.alternatives[0]}
                    travelMode={selectedTravelMode}
                    copyText={currentModeResult.copyText}
                  />
                  <AlternativeStores
                    stores={currentModeResult.alternatives}
                    travelMode={selectedTravelMode}
                  />
                </>
              )}
            </div>
          </section>
        </div>
      </div>
    </main>
  );
}
