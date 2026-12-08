import { NextResponse } from "next/server";

import { corpusEngine, engineMode } from "@/lib/server/engine";
import { getCorpus } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export async function GET() {
  if (engineMode() === "engine") {
    try {
      return NextResponse.json(await corpusEngine());
    } catch (error) {
      return NextResponse.json(
        { error: error instanceof Error ? error.message : "The engine is unavailable." },
        { status: 502 },
      );
    }
  }
  return NextResponse.json({ ...getCorpus(), mode: "demo" });
}
