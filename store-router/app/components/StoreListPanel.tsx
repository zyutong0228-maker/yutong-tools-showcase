import type { CSSProperties } from 'react';
import { Store } from '@/types/store';
import { LocationIcon } from './Icons';

interface StoreListPanelProps {
  stores: Store[];
  fill?: boolean;
  height?: number;
}

type StoreListStyle = CSSProperties & {
  '--store-list-height'?: string;
};

export function StoreListPanel({ stores, fill, height }: StoreListPanelProps) {
  const style: StoreListStyle | undefined =
    fill && height ? { '--store-list-height': `${height}px` } : undefined;

  return (
    <div
      style={style}
      className={`rounded-2xl border border-gray-200 bg-white p-4 shadow-sm ${
        fill ? 'flex flex-col lg:h-[var(--store-list-height)] lg:overflow-hidden' : ''
      }`}
    >
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-gray-900">门店列表</h3>
        <span className="rounded-full bg-gray-100 px-2 py-0.5 text-[10px] font-medium text-gray-500">
          {stores.length}
        </span>
      </div>

      <div
        className={`pr-1 ${
          fill
            ? 'min-h-0 flex-1 overflow-y-auto'
            : 'max-h-[min(520px,calc(100vh-260px))] overflow-y-auto'
        }`}
      >
        <ul className="divide-y divide-gray-100">
          {stores.map((store) => (
            <li key={store.id} className="py-2.5 first:pt-0 last:pb-0">
              <p className="text-sm font-semibold text-gray-900">{store.name}</p>
              <div className="mt-0.5 flex items-start gap-1 text-xs text-gray-500">
                <LocationIcon className="mt-0.5 h-3 w-3 shrink-0 text-gray-400" />
                <span>{store.address}</span>
              </div>
              {store.nearbyReference && (
                <p className="mt-0.5 text-[11px] text-gray-400">
                  附近：{store.nearbyReference}
                </p>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
