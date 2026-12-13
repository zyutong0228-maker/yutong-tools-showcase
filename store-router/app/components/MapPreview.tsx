'use client';

import { useEffect, useRef, useState } from 'react';
import { EnrichedStore, Location, MapStore } from '@/types/store';

interface MapPreviewProps {
  queryLocation: Location;
  top: EnrichedStore;
  alternatives: EnrichedStore[];
  mapStores: MapStore[];
  className?: string;
  height?: number;
}

interface TMapLatLng {
  lat: number;
  lng: number;
}

interface TMapMap {
  fitBounds: (bounds: unknown, options?: Record<string, unknown>) => void;
  destroy: () => void;
  on?: (event: string, handler: () => void) => void;
}

interface TMapMarker {
  on: (event: string, handler: (e: { geometry?: { id?: string } }) => void) => void;
  setMap: (map: null) => void;
}

interface TMapPolyline {
  setMap: (map: null) => void;
}

interface TMapAPI {
  Map: new (container: HTMLElement, options: Record<string, unknown>) => TMapMap;
  LatLng: new (lat: number, lng: number) => TMapLatLng;
  LatLngBounds: new (sw: TMapLatLng, ne: TMapLatLng) => unknown;
  MarkerStyle: new (options: Record<string, unknown>) => unknown;
  MultiMarker: new (options: Record<string, unknown>) => TMapMarker;
  MultiPolyline: new (options: Record<string, unknown>) => TMapPolyline;
  PolylineStyle: new (options: Record<string, unknown>) => unknown;
}

declare global {
  interface Window {
    TMap?: TMapAPI;
  }
}

type MapStatus =
  | 'idle'
  | 'no-key'
  | 'loading-script'
  | 'script-error'
  | 'tmap-missing'
  | 'init-error'
  | 'ready'
  | 'tiles-timeout';

const TILES_CHECK_TIMEOUT_MS = 4000;

function log(label: string, detail?: unknown) {
  if (detail === undefined) {
    console.log(`[MapPreview] ${label}`);
  } else {
    console.log(`[MapPreview] ${label}`, detail);
  }
}

function svgToDataUri(svg: string): string {
  const base64 = typeof window !== 'undefined' ? window.btoa(svg) : Buffer.from(svg).toString('base64');
  return `data:image/svg+xml;base64,${base64}`;
}

function dropShadowFilter(): string {
  return `
    <filter id="shadow" x="-50%" y="-50%" width="200%" height="200%">
      <feDropShadow dx="0" dy="2" stdDeviation="2" flood-color="rgba(0,0,0,0.25)"/>
    </filter>
  `;
}

function userMarkerSvg(): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">
    ${dropShadowFilter()}
    <circle cx="14" cy="14" r="9" fill="#3B82F6" stroke="white" stroke-width="3" filter="url(#shadow)"/>
    <circle cx="14" cy="14" r="4" fill="white"/>
  </svg>`;
}

function topMarkerSvg(): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="44" height="52" viewBox="0 0 44 52">
    ${dropShadowFilter()}
    <path d="M22 52S2 37.5 2 20C2 9.6 10.6 2 22 2s20 7.6 20 17c0 17.5-20 33-20 33z" fill="#10B981" stroke="white" stroke-width="3.5" filter="url(#shadow)"/>
    <circle cx="22" cy="20" r="9" fill="white"/>
    <circle cx="22" cy="20" r="4" fill="#10B981"/>
  </svg>`;
}

function otherMarkerSvg(): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="28" viewBox="0 0 24 28">
    ${dropShadowFilter()}
    <path d="M12 28S1 18.5 1 10C1 4.5 5.8 1 12 1s11 3.5 11 9c0 8.5-11 18-11 18z" fill="#9CA3AF" stroke="white" stroke-width="2.5" filter="url(#shadow)"/>
    <circle cx="12" cy="10" r="4" fill="white"/>
  </svg>`;
}

function StatusOverlay({ children }: { children: React.ReactNode }) {
  return (
    <div className="absolute inset-0 z-10 flex items-center justify-center rounded-xl bg-gray-50/90 p-4 text-center">
      <p className="text-sm text-gray-600">{children}</p>
    </div>
  );
}

function StoreCard({ store }: { store: MapStore }) {
  return (
    <div className="pointer-events-none absolute left-3 top-3 z-20 max-w-[220px] rounded-lg border border-gray-200 bg-white/95 p-3 shadow-md backdrop-blur-sm">
      <p className="text-sm font-semibold text-gray-900">{store.name}</p>
      <p className="mt-1 text-xs text-gray-600">{store.address}</p>
      {store.nearbyReference ? (
        <p className="mt-1 text-xs text-gray-500">附近：{store.nearbyReference}</p>
      ) : null}
    </div>
  );
}

type MapPreviewStyle = React.CSSProperties & {
  '--map-preview-height'?: string;
};

export function MapPreview({
  queryLocation,
  top,
  mapStores,
  className = '',
  height,
}: MapPreviewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<unknown | null>(null);
  const markersRef = useRef<unknown | null>(null);
  const polylineRef = useRef<unknown | null>(null);
  const tilesTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mouseOutTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [jsKey, setJsKey] = useState<string | null>(null);
  const [status, setStatus] = useState<MapStatus>('loading-script');
  const [statusMessage, setStatusMessage] = useState<string>('');
  const [hoveredStore, setHoveredStore] = useState<MapStore | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadMapConfig() {
      try {
        const response = await fetch('/api/map-config', { cache: 'no-store' });
        if (!response.ok) throw new Error(`map config request failed: ${response.status}`);
        const config = (await response.json()) as { tencentMapJsKey?: string };
        const key = typeof config.tencentMapJsKey === 'string' ? config.tencentMapJsKey.trim() : '';
        if (cancelled) return;
        if (!key) {
          log('abort: JS key missing from runtime config');
          setStatus('no-key');
          return;
        }
        setJsKey(key);
        setStatus('loading-script');
      } catch (error) {
        log('map config load failed', error);
        if (!cancelled) setStatus('no-key');
      }
    }

    void loadMapConfig();

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const storeById = new Map(mapStores.map((store) => [store.id, store]));

    log('mounted');
    log('JS key exists', Boolean(jsKey));

    if (!jsKey) {
      log('abort: JS key not loaded yet');
      return;
    }

    if (typeof window === 'undefined' || !containerRef.current) {
      log('abort: no window or container');
      return;
    }

    const initMap = () => {
      log('map init start');

      if (!containerRef.current) {
        log('abort: container gone during init');
        setStatus('init-error');
        setStatusMessage('地图容器丢失');
        return;
      }

      const TMap = window.TMap;
      if (!TMap) {
        log('abort: TMap not available during init');
        setStatus('tmap-missing');
        return;
      }

      const tmap = TMap;

      function toLatLng(point: unknown): TMapLatLng | null {
        if (!point || typeof point !== 'object') return null;
        const p = point as { lat?: unknown; lng?: unknown; latitude?: unknown; longitude?: unknown };
        const lat = Number(p.lat ?? p.latitude);
        const lng = Number(p.lng ?? p.longitude);
        if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
        return new tmap.LatLng(lat, lng);
      }

      function buildRoutePath(): TMapLatLng[] {
        const drivingPolyline = top.driving?.polyline as unknown[] | undefined;
        if (drivingPolyline && drivingPolyline.length >= 2) {
          const parsed = drivingPolyline
            .map(toLatLng)
            .filter((p): p is TMapLatLng => p !== null);
          if (parsed.length >= 2) return parsed;
        }

        const fallback = [toLatLng(queryLocation), toLatLng(top.location)].filter(
          (p): p is TMapLatLng => p !== null
        );
        return fallback.length >= 2 ? fallback : [];
      }

      try {
        const center = new TMap.LatLng(queryLocation.lat, queryLocation.lng);
        const map = new TMap.Map(containerRef.current, {
          center,
          zoom: 15,
        });
        mapRef.current = map;

        const styles: Record<string, unknown> = {
          user: new TMap.MarkerStyle({
            width: 28,
            height: 28,
            anchor: { x: 14, y: 14 },
            src: svgToDataUri(userMarkerSvg()),
          }),
          top: new TMap.MarkerStyle({
            width: 44,
            height: 52,
            anchor: { x: 22, y: 50 },
            src: svgToDataUri(topMarkerSvg()),
          }),
          other: new TMap.MarkerStyle({
            width: 24,
            height: 28,
            anchor: { x: 12, y: 26 },
            src: svgToDataUri(otherMarkerSvg()),
          }),
        };

        const geometries: Array<Record<string, unknown>> = [
          {
            id: 'user',
            styleId: 'user',
            position: new TMap.LatLng(queryLocation.lat, queryLocation.lng),
          },
          ...mapStores.map((store) => ({
            id: store.id,
            styleId: store.id === top.id ? 'top' : 'other',
            position: new TMap.LatLng(store.location.lat, store.location.lng),
          })),
        ];

        const markers = new TMap.MultiMarker({
          map,
          styles,
          geometries,
        });
        markersRef.current = markers;

        markers.on('mouseover', (event: { geometry?: { id?: string } }) => {
          const id = event.geometry?.id;
          if (!id || id === 'user') return;
          const store = storeById.get(id);
          if (!store) return;
          if (mouseOutTimerRef.current) clearTimeout(mouseOutTimerRef.current);
          setHoveredStore(store);
        });

        markers.on('mouseout', () => {
          if (mouseOutTimerRef.current) clearTimeout(mouseOutTimerRef.current);
          mouseOutTimerRef.current = setTimeout(() => {
            setHoveredStore(null);
          }, 100);
        });

        markers.on('click', (event: { geometry?: { id?: string } }) => {
          const id = event.geometry?.id;
          if (!id || id === 'user') return;
          const store = storeById.get(id);
          if (!store) return;
          if (mouseOutTimerRef.current) clearTimeout(mouseOutTimerRef.current);
          setHoveredStore(store);
        });

        const routePath = buildRoutePath();

        if (routePath.length >= 2) {
          try {
            const polyline = new TMap.MultiPolyline({
              map,
              styles: {
                route: new TMap.PolylineStyle({
                  color: '#10B981',
                  width: 5,
                  borderColor: '#ffffff',
                  borderWidth: 1,
                  lineCap: 'round',
                }),
              },
              geometries: [{ id: 'route', styleId: 'route', paths: routePath }],
            });
            polylineRef.current = polyline;
          } catch (error) {
            log('polyline creation failed', error);
            polylineRef.current = null;
          }
        } else {
          log('route path invalid, skipping polyline');
          polylineRef.current = null;
        }

        try {
          const lats = [queryLocation.lat, ...mapStores.map((s) => s.location.lat)];
          const lngs = [queryLocation.lng, ...mapStores.map((s) => s.location.lng)];
          const southWest = new TMap.LatLng(Math.min(...lats), Math.min(...lngs));
          const northEast = new TMap.LatLng(Math.max(...lats), Math.max(...lngs));
          const bounds = new TMap.LatLngBounds(southWest, northEast);
          map.fitBounds(bounds, { padding: 80 });
          log('fitBounds executed');
        } catch (error) {
          log('fitBounds failed', error);
        }

        setStatus('ready');
        log('map init success');

        if (tilesTimerRef.current) clearTimeout(tilesTimerRef.current);
        tilesTimerRef.current = setTimeout(() => {
          const hasTiles = containerRef.current && containerRef.current.childElementCount > 0;
          if (!hasTiles) {
            log('tiles timeout: map container has no rendered children');
            setStatus('tiles-timeout');
          }
        }, TILES_CHECK_TIMEOUT_MS);

        if (typeof map.on === 'function') {
          try {
            map.on('tilesloaded', () => {
              log('tilesloaded event fired');
              if (tilesTimerRef.current) clearTimeout(tilesTimerRef.current);
              setStatus('ready');
            });
          } catch {
            // ignore unsupported event
          }
        }
      } catch (error) {
        log('map init fail', error);
        setStatus('init-error');
        setStatusMessage(error instanceof Error ? error.message : '未知错误');
      }
    };

    if (window.TMap) {
      log('TMap already exists', true);
      setTimeout(() => initMap(), 0);
    } else {
      const script = document.createElement('script');
      script.src = `https://map.qq.com/api/gljs?v=1.exp&key=${jsKey}`;
      script.async = true;
      log('script loading start');

      script.onload = () => {
        log('script loaded');
        log('TMap exists after load', Boolean(window.TMap));
        if (window.TMap) {
          initMap();
        } else {
          let checks = 0;
          const interval = setInterval(() => {
            checks += 1;
            log(`TMap poll attempt ${checks}`, Boolean(window.TMap));
            if (window.TMap) {
              clearInterval(interval);
              initMap();
              return;
            }
            if (checks >= 10) {
              clearInterval(interval);
              log('abort: TMap still missing after polling');
              setStatus('tmap-missing');
            }
          }, 200);
        }
      };

      script.onerror = () => {
        log('script load error');
        setStatus('script-error');
      };

      document.head.appendChild(script);
    }

    return () => {
      log('unmounted');
      if (tilesTimerRef.current) clearTimeout(tilesTimerRef.current);
      if (mouseOutTimerRef.current) clearTimeout(mouseOutTimerRef.current);
      if (markersRef.current) {
        (markersRef.current as { setMap: (m: null) => void }).setMap(null);
      }
      if (polylineRef.current) {
        (polylineRef.current as { setMap: (m: null) => void }).setMap(null);
      }
      if (mapRef.current) {
        (mapRef.current as { destroy: () => void }).destroy();
      }
    };
  }, [queryLocation, top, mapStores, jsKey]);

  const cardStyle: MapPreviewStyle | undefined = height
    ? { '--map-preview-height': `${height}px` }
    : undefined;
  const cardClassName = `flex flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white p-4 shadow-sm ${
    height ? 'lg:h-[var(--map-preview-height)]' : ''
  } ${className}`;
  const mapFrameClassName = height
    ? 'flex h-60 flex-col items-center justify-center overflow-hidden rounded-xl border border-dashed border-gray-300 bg-gray-50 text-center lg:h-auto lg:min-h-0 lg:flex-1'
    : 'flex h-60 flex-col items-center justify-center overflow-hidden rounded-xl border border-dashed border-gray-300 bg-gray-50 text-center';
  const mapCanvasClassName = height
    ? 'relative h-60 w-full overflow-hidden rounded-xl bg-gray-100 lg:h-auto lg:min-h-0 lg:flex-1'
    : 'relative h-60 w-full overflow-hidden rounded-xl bg-gray-100';

  if (status === 'no-key') {
    return (
      <div style={cardStyle} className={cardClassName}>
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-gray-900">位置预览</h3>
        </div>
        <div className={mapFrameClassName}>
          <p className="text-sm font-semibold text-gray-900">小地图预览</p>
          <p className="mt-2 max-w-xs text-sm font-medium text-red-600">
            请配置 NEXT_PUBLIC_TENCENT_MAP_JS_KEY 并重新部署服务
          </p>
          <p className="mt-1 max-w-xs text-xs text-gray-500">
            配置后需要重启 dev 服务器，HMR 不会重新读取 NEXT_PUBLIC_ 环境变量。
          </p>
        </div>
      </div>
    );
  }

  const renderOverlay = () => {
    switch (status) {
      case 'loading-script':
        return <StatusOverlay>正在加载腾讯地图脚本…</StatusOverlay>;
      case 'script-error':
        return <StatusOverlay>腾讯地图脚本加载失败，请检查 JS Key、网络或脚本地址</StatusOverlay>;
      case 'tmap-missing':
        return <StatusOverlay>腾讯地图初始化失败：TMap 未就绪</StatusOverlay>;
      case 'init-error':
        return <StatusOverlay>地图初始化失败：{statusMessage || '未知错误'}</StatusOverlay>;
      case 'tiles-timeout':
        return (
          <StatusOverlay>
            地图底图未显示，请检查 JS Key 是否开启 JavaScript API GL 并配置域名白名单
          </StatusOverlay>
        );
      default:
        return null;
    }
  };

  return (
    <div style={cardStyle} className={cardClassName}>
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-gray-900">位置预览</h3>
        <span className="text-xs text-gray-500">绿色 = 第一推荐 · 灰色 = 其他门店 · 蓝色 = 查询位置</span>
      </div>
      <div ref={containerRef} className={mapCanvasClassName}>
        {renderOverlay()}
        {hoveredStore && <StoreCard store={hoveredStore} />}
      </div>
    </div>
  );
}
