import { NextResponse } from 'next/server';

export const dynamic = 'force-dynamic';

export function GET() {
  const tencentMapJsKey =
    process.env.TENCENT_MAP_JS_KEY ?? process.env.NEXT_PUBLIC_TENCENT_MAP_JS_KEY ?? '';

  return NextResponse.json(
    {
      tencentMapJsKey,
    },
    {
      headers: {
        'Cache-Control': 'no-store',
      },
    }
  );
}
