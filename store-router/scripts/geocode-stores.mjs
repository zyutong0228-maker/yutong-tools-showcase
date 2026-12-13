import fs from 'fs/promises';
import path from 'path';

const RAW_PATH = path.join(process.cwd(), 'data', 'stores.raw.json');
const GENERATED_PATH = path.join(process.cwd(), 'data', 'stores.generated.json');
const ENV_PATH = path.join(process.cwd(), '.env.local');
const GEOCODER_URL = 'https://apis.map.qq.com/ws/geocoder/v1/';

// 广州市大致经纬度范围，仅用于异常提醒
const GUANGZHOU_BOUNDS = {
  latMin: 22.9,
  latMax: 23.9,
  lngMin: 112.9,
  lngMax: 113.9,
};

async function readEnvLocal() {
  try {
    const content = await fs.readFile(ENV_PATH, 'utf-8');
    const env = {};
    for (const rawLine of content.split('\n')) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const index = line.indexOf('=');
      if (index === -1) continue;
      const key = line.slice(0, index).trim();
      let value = line.slice(index + 1).trim();
      if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
        value = value.slice(1, -1);
      }
      env[key] = value;
    }
    return env;
  } catch (error) {
    throw new Error(`读取 .env.local 失败: ${error.message}`);
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function redactKey(text, key) {
  if (!key) return text;
  return text.replaceAll(key, '[REDACTED]');
}

function hasValidLocation(store) {
  const lat = store.location?.lat;
  const lng = store.location?.lng;
  return (
    typeof lat === 'number' &&
    typeof lng === 'number' &&
    Number.isFinite(lat) &&
    Number.isFinite(lng)
  );
}

function isInGuangzhou(lat, lng) {
  return (
    lat >= GUANGZHOU_BOUNDS.latMin &&
    lat <= GUANGZHOU_BOUNDS.latMax &&
    lng >= GUANGZHOU_BOUNDS.lngMin &&
    lng <= GUANGZHOU_BOUNDS.lngMax
  );
}

async function geocodeAddress(address, key) {
  const url = new URL(GEOCODER_URL);
  url.searchParams.set('address', address);
  url.searchParams.set('key', key);
  url.searchParams.set('region', '广州');

  const response = await fetch(url.toString());
  const data = await response.json();

  if (data.status !== 0 || !data.result?.location) {
    const safeUrl = redactKey(url.toString(), key);
    const message = data.message || 'none';
    throw new Error(`腾讯 geocoder 返回 status=${data.status}, message=${message}, url=${safeUrl}`);
  }

  return {
    lat: data.result.location.lat,
    lng: data.result.location.lng,
  };
}

async function main() {
  const env = await readEnvLocal();
  const key = env.TENCENT_MAP_KEY;
  if (!key) {
    console.error('错误: .env.local 中未配置 TENCENT_MAP_KEY');
    process.exit(1);
  }

  let rawStores;
  try {
    const rawContent = await fs.readFile(RAW_PATH, 'utf-8');
    rawStores = JSON.parse(rawContent);
  } catch (error) {
    console.error(`读取 ${RAW_PATH} 失败: ${error.message}`);
    process.exit(1);
  }

  if (!Array.isArray(rawStores)) {
    console.error('错误: data/stores.raw.json 必须是一个数组');
    process.exit(1);
  }

  const results = [];
  const failures = [];
  let skipped = 0;

  for (let i = 0; i < rawStores.length; i++) {
    const store = rawStores[i];
    const label = `[${i + 1}/${rawStores.length}] ${store.name || store.id || '(未命名)'} -`;

    if (hasValidLocation(store)) {
      skipped += 1;
      const { lat, lng } = store.location;
      if (!isInGuangzhou(lat, lng)) {
        const reason = `已存在坐标 (${lat}, ${lng}) 不在广州大致范围内，请人工确认`;
        console.warn(`${label} ${reason}`);
        failures.push({ store, reason });
      } else {
        console.log(`${label} 已存在有效坐标，跳过`);
        results.push({ ...store });
      }
      continue;
    }

    try {
      const location = await geocodeAddress(store.address, key);

      if (!isInGuangzhou(location.lat, location.lng)) {
        const reason = `解析结果 (${location.lat}, ${location.lng}) 不在广州大致范围内，请人工确认`;
        console.warn(`${label} ${reason}`);
        failures.push({ store, reason });
      } else {
        console.log(`${label} 解析成功 (${location.lat}, ${location.lng})`);
        results.push({ ...store, location });
      }
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      console.error(`${label} 解析失败: ${reason}`);
      failures.push({ store, reason });
    }

    if (i < rawStores.length - 1) {
      await sleep(1000);
    }
  }

  await fs.writeFile(GENERATED_PATH, JSON.stringify(results, null, 2) + '\n', 'utf-8');

  console.log('\n--- 批量解析完成 ---');
  console.log(`总门店数: ${rawStores.length}`);
  console.log(`解析成功: ${results.length - skipped}`);
  console.log(`跳过（已有坐标）: ${skipped}`);
  console.log(`失败/异常: ${failures.length}`);
  console.log(`输出文件: ${GENERATED_PATH}`);

  if (failures.length > 0) {
    console.log('\n--- 需要人工确认的门店 ---');
    for (const { store, reason } of failures) {
      console.log(`- ${store.name || store.id}: ${reason}`);
    }
    process.exit(1);
  }
}

main().catch((error) => {
  console.error('脚本运行失败:', error);
  process.exit(1);
});
