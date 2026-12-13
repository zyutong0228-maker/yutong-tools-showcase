function formatDuration(value) {
  if (value === null || value === undefined) return 'null';
  return `${value}min`;
}

function formatDistance(km) {
  if (km === undefined) return '-';
  if (km < 1) return `${(km * 1000).toFixed(0)}m`;
  return `${km.toFixed(3)}km`;
}

async function testRecommend(address) {
  const response = await fetch('http://localhost:3000/api/recommend', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: address }),
  });

  const data = await response.json();
  if (!response.ok) {
    console.error(`\n[${address}] 请求失败:`, data.error || response.statusText);
    return;
  }

  console.log(`\n=== ${address} ===`);
  console.log('查询坐标:', data.queryLocation);

  const all = [data.top, ...data.alternatives];
  console.log('排序结果:');
  all.forEach((store, index) => {
    const driving = formatDuration(store.driving?.duration);
    const transit = formatDuration(store.transit?.duration);
    console.log(
      `  ${index + 1}. ${store.name} | straight=${formatDistance(store.straightLineDistance)} | driving=${driving} | transit=${transit}`
    );
  });
}

async function main() {
  const addresses = [
    '广州市越秀区越秀公园',
    '广州市越秀区北京路步行街',
    '广州市天河区珠江新城',
    '广州市天河区体育西路',
  ];

  for (const address of addresses) {
    await testRecommend(address);
  }
}

main().catch((error) => {
  console.error('测试失败:', error);
  process.exit(1);
});
