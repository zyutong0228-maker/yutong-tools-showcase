import { NextResponse } from 'next/server';
import { loadStores } from '@/lib/stores';
import { recommendStores } from '@/lib/recommend';
import { Location } from '@/types/store';

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as {
      query?: string;
      selectedLocation?: Location;
    };
    const query = body.query?.trim();
    const selectedLocation = body.selectedLocation;

    if (!query) {
      return NextResponse.json({ error: '请输入地址' }, { status: 400 });
    }

    const key = process.env.TENCENT_MAP_KEY;
    if (!key) {
      return NextResponse.json(
        { error: '请先配置 TENCENT_MAP_KEY' },
        { status: 500 }
      );
    }

    const stores = await loadStores();
    const result = await recommendStores(
      query,
      key,
      stores,
      selectedLocation
    );

    return NextResponse.json(result);
  } catch (error) {
    const message = error instanceof Error ? error.message : '查询失败，请稍后重试';
    const status = message.includes('没有识别到准确位置') ? 400 : 500;
    return NextResponse.json({ error: message }, { status });
  }
}
