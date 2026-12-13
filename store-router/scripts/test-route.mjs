import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const envPath = path.join(rootDir, '.env.local');

function loadEnv(filePath) {
  const content = fs.readFileSync(filePath, 'utf-8');
  const env = {};
  for (const line of content.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const index = trimmed.indexOf('=');
    if (index === -1) continue;
    const key = trimmed.slice(0, index);
    const value = trimmed.slice(index + 1).trim();
    env[key] = value;
  }
  return env;
}

async function testRoute(type, baseUrl, origin, destination, key) {
  const url = new URL(baseUrl);
  url.searchParams.set('from', `${origin.lat},${origin.lng}`);
  url.searchParams.set('to', `${destination.lat},${destination.lng}`);
  url.searchParams.set('key', key);

  const safeUrl = url.toString().replaceAll(key, '[REDACTED]');
  console.log(`\n[${type}] 请求地址:`, safeUrl);

  const response = await fetch(url.toString());
  const data = await response.json();

  console.log(`[${type}] status:`, data.status);
  console.log(`[${type}] message:`, data.message);
  console.log(`[${type}] request_id:`, data.request_id);

  const route = data.result?.routes?.[0];
  if (route) {
    console.log(`[${type}] duration (秒):`, route.duration);
    console.log(`[${type}] distance (米):`, route.distance);
    console.log(`[${type}] duration (分钟):`, Math.round(route.duration / 60));
    console.log(`[${type}] distance (公里):`, (route.distance / 1000).toFixed(1));
  } else {
    console.log(`[${type}] route:`, '无有效路线');
  }
}

async function main() {
  if (!fs.existsSync(envPath)) {
    console.error('未找到 .env.local 文件');
    process.exit(1);
  }

  const env = loadEnv(envPath);
  const key = env.TENCENT_MAP_KEY;

  if (!key) {
    console.error('.env.local 中未配置 TENCENT_MAP_KEY');
    process.exit(1);
  }

  const origin = { lat: 23.125, lng: 113.31 }; // 杨箕附近
  const destination = { lat: 23.139, lng: 113.265 }; // 越秀公园附近

  await testRoute(
    'driving',
    'https://apis.map.qq.com/ws/direction/v1/driving/',
    origin,
    destination,
    key
  );
  await testRoute(
    'transit',
    'https://apis.map.qq.com/ws/direction/v1/transit/',
    origin,
    destination,
    key
  );
}

main().catch((error) => {
  console.error('测试失败:', error);
  process.exit(1);
});
