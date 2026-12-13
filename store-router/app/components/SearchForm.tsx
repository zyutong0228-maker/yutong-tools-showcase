'use client';

import {
  ChangeEvent,
  CompositionEvent,
  FormEvent,
  KeyboardEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import { SearchIcon, InfoIcon, ErrorIcon } from './Icons';
import { PlaceCandidates } from './PlaceCandidates';
import { PlaceCandidate } from '@/types/store';

interface SearchFormProps {
  onSearch: (query: string) => void;
  onSelectCandidate?: (candidate: PlaceCandidate) => void;
  onFetchCandidates?: (query: string) => void;
  candidates?: PlaceCandidate[] | null;
  candidateLoading?: boolean;
  loading: boolean;
  error: string | null;
}

const CANDIDATE_DEBOUNCE_MS = 200;
const MIN_CANDIDATE_QUERY_LENGTH = 1;

function LoadingSpinner() {
  return (
    <svg
      className="mr-2 h-4 w-4 animate-spin text-white"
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

export function SearchForm({
  onSearch,
  onSelectCandidate,
  onFetchCandidates,
  candidates,
  candidateLoading,
  loading,
  error,
}: SearchFormProps) {
  const [query, setQuery] = useState('');
  const [dropdownOpen, setDropdownOpen] = useState(false);

  const inputRef = useRef<HTMLInputElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const lastTriggeredAtRef = useRef<number>(0);
  const candidateTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const composingRef = useRef(false);
  const onSearchRef = useRef(onSearch);
  const loadingRef = useRef(loading);
  const onFetchCandidatesRef = useRef(onFetchCandidates);

  useEffect(() => {
    onSearchRef.current = onSearch;
    loadingRef.current = loading;
    onFetchCandidatesRef.current = onFetchCandidates;
  });

  useEffect(() => {
    return () => {
      if (candidateTimerRef.current) {
        clearTimeout(candidateTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (typeof document === 'undefined') return;

    const handlePointerDown = (event: PointerEvent) => {
      if (!containerRef.current) return;
      if (containerRef.current.contains(event.target as Node)) return;
      setDropdownOpen(false);
    };

    document.addEventListener('pointerdown', handlePointerDown);
    return () => document.removeEventListener('pointerdown', handlePointerDown);
  }, []);

  const requestCandidates = useCallback((rawValue: string, immediate = false) => {
    if (candidateTimerRef.current) {
      clearTimeout(candidateTimerRef.current);
      candidateTimerRef.current = null;
    }

    const trimmed = rawValue.trim();
    if (!onFetchCandidatesRef.current) return;

    if (trimmed.length < MIN_CANDIDATE_QUERY_LENGTH) {
      setDropdownOpen(false);
      onFetchCandidatesRef.current(trimmed);
      return;
    }

    setDropdownOpen(true);

    const fetch = () => {
      onFetchCandidatesRef.current?.(trimmed);
    };

    if (immediate) {
      fetch();
      return;
    }

    candidateTimerRef.current = setTimeout(fetch, CANDIDATE_DEBOUNCE_MS);
  }, []);

  const updateQuery = useCallback(
    (value: string, immediate = false) => {
      setQuery(value);
      if (!composingRef.current) {
        requestCandidates(value, immediate);
      }
    },
    [requestCandidates]
  );

  const triggerSearch = useCallback(
    (source: string, event?: React.SyntheticEvent | Event) => {
      event?.preventDefault?.();
      event?.stopPropagation?.();

      const now = Date.now();
      if (now - lastTriggeredAtRef.current < 500) {
        console.log('[search-form] trigger debounced', { source });
        return;
      }
      lastTriggeredAtRef.current = now;

      if (candidateTimerRef.current) {
        clearTimeout(candidateTimerRef.current);
        candidateTimerRef.current = null;
      }

      const raw = inputRef.current?.value ?? '';
      const trimmed = raw.trim();

      console.log('[search-form] trigger', {
        source,
        trimmedLength: trimmed.length,
        loading: loadingRef.current,
      });

      if (!trimmed) {
        console.log('[search-form] empty query, skip');
        return;
      }

      if (loadingRef.current) {
        console.log('[search-form] already loading, skip');
        return;
      }

      setDropdownOpen(false);
      setQuery(trimmed);
      onSearchRef.current(trimmed);
    },
    []
  );

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      triggerSearch('enter', event);
      return;
    }

    if (event.key === 'Escape') {
      event.preventDefault();
      setDropdownOpen(false);
    }
  };

  const handleChange = (event: ChangeEvent<HTMLInputElement>) => {
    updateQuery(event.currentTarget.value);
  };

  const handleInput = (event: FormEvent<HTMLInputElement>) => {
    updateQuery(event.currentTarget.value);
  };

  const handleCompositionStart = () => {
    composingRef.current = true;
  };

  const handleCompositionEnd = (event: CompositionEvent<HTMLInputElement>) => {
    composingRef.current = false;
    updateQuery(event.currentTarget.value, true);
  };

  const handleSelectCandidate = (candidate: PlaceCandidate) => {
    setQuery(candidate.title);
    setDropdownOpen(false);
    onSelectCandidate?.(candidate);
  };

  const candidateList = candidates ?? [];
  const trimmedQuery = query.trim();
  const showCandidates =
    dropdownOpen &&
    Boolean(onSelectCandidate) &&
    trimmedQuery.length >= MIN_CANDIDATE_QUERY_LENGTH &&
    (candidateList.length > 0 || Boolean(candidateLoading));

  return (
    <div ref={containerRef} className="group relative z-50 pointer-events-auto space-y-6">
      <div className="flex items-center gap-2 border-b border-gray-100 pb-4">
        <SearchIcon className="h-5 w-5 text-emerald-600" />
        <div>
          <h2 className="text-base font-semibold text-gray-900">输入家长位置</h2>
          <p className="text-xs text-gray-500">越具体的地址，推荐越准确</p>
        </div>
      </div>

      <div className="space-y-2">
        <label htmlFor="address" className="sr-only">
          家长位置
        </label>
        <div className="relative">
          <div className="relative">
            <SearchIcon className="pointer-events-none absolute left-3.5 top-1/2 h-5 w-5 -translate-y-1/2 text-gray-400" />
            <input
              ref={inputRef}
              id="address"
              name="address"
              type="text"
              value={query}
              onChange={handleChange}
              onInput={handleInput}
              onCompositionStart={handleCompositionStart}
              onCompositionEnd={handleCompositionEnd}
              onKeyDown={handleKeyDown}
              onFocus={() => {
                if (trimmedQuery.length >= MIN_CANDIDATE_QUERY_LENGTH) {
                  setDropdownOpen(true);
                }
              }}
              placeholder="例如：广州市越秀区越秀公园"
              className="w-full rounded-lg border border-gray-300 bg-white py-3 pl-11 pr-4 text-base text-gray-900 placeholder:text-gray-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-200"
            />
          </div>
          {showCandidates && (
            <PlaceCandidates
              candidates={candidateList}
              loading={candidateLoading}
              showEmpty={candidates !== null && candidateList.length === 0}
              onSelect={handleSelectCandidate}
            />
          )}
        </div>

        <p className="text-xs text-gray-500">支持地址、地铁站、小区或学校</p>
      </div>

      <button
        type="button"
        data-search-button="true"
        onClick={(event) => triggerSearch('click', event)}
        disabled={loading}
        className="relative z-50 pointer-events-auto flex w-full items-center justify-center rounded-lg bg-emerald-600 px-4 py-3 text-base font-medium text-white shadow-sm transition-all hover:bg-emerald-700 hover:shadow disabled:bg-gray-300 disabled:shadow-none"
      >
        {loading ? (
          <>
            <LoadingSpinner />
            正在查询…
          </>
        ) : (
          '查询推荐门店'
        )}
      </button>

      <div className="flex gap-2.5 rounded-lg bg-gray-50 p-3 text-sm text-gray-600">
        <InfoIcon className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
        <span>路段较长时，建议补充附近地标、学校或小区门口。</span>
      </div>

      {error && (
        <div className="flex gap-3 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
          <ErrorIcon className="h-5 w-5 shrink-0 text-red-600" />
          <span>{error}</span>
        </div>
      )}
    </div>
  );
}
