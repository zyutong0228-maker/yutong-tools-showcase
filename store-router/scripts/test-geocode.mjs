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

async function testGeocode() {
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

  const address = '广州市越秀区越秀公园';
  const region = '广州';
  const url = new URL('https://apis.map.qq.com/ws/geocoder/v1/');
  url.searchParams.set('address', address);
  url.searchParams.set('key', key);
  url.searchParams.set('region', region);

  const safeUrl = url.toString().replace(key, '[REDACTED]');
  console.log('请求地址:', safeUrl);

  const response = await fetch(url.toString());
  const data = await response.json();

  console.log('status:', data.status);
  console.log('message:', data.message);
  console.log('request_id:', data.request_id);
  console.log('result:', JSON.stringify(data.result, null, 2));

  if (data.result?.location) {
    console.log('lat:', data.result.location.lat);
    console.log('lng:', data.result.location.lng);
  }
}

testGeocode().catch((error) => {
  console.error('测试失败:', error);
  process.exit(1);
});
