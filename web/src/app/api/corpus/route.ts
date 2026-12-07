import { NextResponse } from "next/server";

import { getCorpus } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export function GET() {
  return NextResponse.json(getCorpus());
}
