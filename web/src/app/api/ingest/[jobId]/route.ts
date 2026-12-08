import { NextResponse } from "next/server";

import { engineMode, ingestProgressEngine } from "@/lib/server/engine";
import { ingestProgress } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export async function GET(
  _request: Request,
  { params }: { params: Promise<{ jobId: string }> },
) {
  const { jobId } = await params;

  if (engineMode() === "engine") {
    try {
      return NextResponse.json(await ingestProgressEngine(jobId));
    } catch (error) {
      const message = error instanceof Error ? error.message : "Unknown job.";
      const status = message.includes("unreachable") ? 502 : 404;
      return NextResponse.json({ error: message }, { status });
    }
  }

  const progress = ingestProgress(jobId);
  if (!progress) {
    return NextResponse.json({ error: "Unknown job." }, { status: 404 });
  }
  return NextResponse.json(progress);
}
