import { NextResponse } from "next/server";

import { ingestProgress } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export async function GET(
  _request: Request,
  { params }: { params: Promise<{ jobId: string }> },
) {
  const { jobId } = await params;
  const progress = ingestProgress(jobId);
  if (!progress) {
    return NextResponse.json({ error: "Unknown job." }, { status: 404 });
  }
  return NextResponse.json(progress);
}
