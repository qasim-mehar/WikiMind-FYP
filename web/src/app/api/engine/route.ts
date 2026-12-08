import { NextResponse } from "next/server";

import { engineMode, engineUrl } from "@/lib/server/engine";

export const dynamic = "force-dynamic";

export function GET() {
  return NextResponse.json({ mode: engineMode(), engineUrl: engineUrl() });
}
