import { NextResponse } from 'next/server';
import { getPlaceCandidates } from '@/lib/place-candidates';

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as { query?: string };
    const query = body.query?.trim();

    if (!query) {
      return NextResponse.json({ candidates: [] }, { status: 200 });
    }

    const key = process.env.TENCENT_MAP_KEY;
    if (!key) {
      return NextResponse.json({ candidates: [] }, { status: 200 });
    }

    const candidates = await getPlaceCandidates(query, key);

    return NextResponse.json({ candidates });
  } catch (error) {
    const message = error instanceof Error ? error.message : '地点查询失败';
    console.error('[place-candidates]', message);
    return NextResponse.json({ candidates: [] }, { status: 200 });
  }
}
