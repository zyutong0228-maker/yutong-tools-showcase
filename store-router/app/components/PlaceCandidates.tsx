'use client';

import { PlaceCandidate } from '@/types/store';

interface PlaceCandidatesProps {
  candidates: PlaceCandidate[];
  loading?: boolean;
  showEmpty?: boolean;
  onSelect: (candidate: PlaceCandidate) => void;
}

export function PlaceCandidates({ candidates, loading, showEmpty, onSelect }: PlaceCandidatesProps) {
  return (
    <div className="absolute left-0 right-0 top-full z-[80] mt-1 max-h-[240px] overflow-y-auto rounded-lg border border-gray-200 bg-white py-1 shadow-lg">
      {candidates.map((candidate) => (
        <button
          key={candidate.id}
          type="button"
          onPointerDown={(event) => {
            event.preventDefault();
            onSelect(candidate);
          }}
          onClick={() => onSelect(candidate)}
          className="w-full px-4 py-2.5 text-left transition-colors hover:bg-gray-50 focus:bg-gray-50 focus:outline-none"
        >
          <p className="text-sm font-medium text-gray-900">{candidate.title}</p>
          <p className="mt-0.5 text-xs text-gray-500">{candidate.address}</p>
        </button>
      ))}
      {loading && (
        <p className="px-4 py-2 text-xs text-gray-400">正在搜索…</p>
      )}
      {!loading && showEmpty && candidates.length === 0 && (
        <p className="px-4 py-2 text-xs text-gray-400">暂无候选</p>
      )}
    </div>
  );
}
