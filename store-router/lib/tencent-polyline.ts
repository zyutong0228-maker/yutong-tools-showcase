import { Location } from '@/types/store';

/**
 * 解码腾讯位置服务 WebService Direction API 返回的 polyline。
 *
 * polyline 为数值型一维数组：[lat1, lng1, dLat2, dLng2, ...]
 * - 第一个经纬度坐标为原始值（单位：度）
 * - 后续坐标为前向差分，且已乘以 1e6：
 *   lat[i] = lat[i-2] + coors[i] / 1e6
 *
 * 参考腾讯官方文档：https://lbs.qq.com/service/webService/webServiceGuide/webServiceRoute
 */
export function decodeTencentPolyline(coors: number[] | undefined): Location[] {
  if (!coors || coors.length < 2) return [];

  const points: Location[] = [];
  let lat = coors[0];
  let lng = coors[1];
  points.push({ lat, lng });

  for (let i = 2; i < coors.length; i += 2) {
    lat += coors[i] / 1_000_000;
    lng += coors[i + 1] / 1_000_000;
    points.push({ lat, lng });
  }

  return points;
}
