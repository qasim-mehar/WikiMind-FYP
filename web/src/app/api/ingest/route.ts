import { NextResponse } from "next/server";

import { engineMode, startIngestEngine } from "@/lib/server/engine";
import { startIngest } from "@/lib/server/store";

export const dynamic = "force-dynamic";

const MAX_BYTES = 10 * 1024 * 1024;

export async function POST(request: Request) {
  const body = (await request.json().catch(() => ({}))) as {
    filename?: string;
    size?: number;
    text?: string;
  };

  const filename = (body.filename ?? "").split("/").pop()?.trim() ?? "";
  if (!filename) {
    return NextResponse.json({ error: "Choose a file to add." }, { status: 400 });
  }
  if (!/\.(txt|md|markdown)$/i.test(filename)) {
    return NextResponse.json(
      {
        error:
          "This upload path reads .txt and .md files. Use the engine's /add page for PDFs and other formats.",
      },
      { status: 400 },
    );
  }

  const text = body.text ?? "";
  if (!text.trim()) {
    return NextResponse.json({ error: "The file is empty." }, { status: 400 });
  }
  const size = body.size ?? new TextEncoder().encode(text).length;
  if (size > MAX_BYTES) {
    return NextResponse.json({ error: "The file exceeds 10 MiB." }, { status: 400 });
  }

  if (engineMode() === "engine") {
    try {
      const jobId = await startIngestEngine(filename, text);
      return NextResponse.json({ jobId });
    } catch (error) {
      return NextResponse.json(
        { error: error instanceof Error ? error.message : "The engine refused the upload." },
        { status: 502 },
      );
    }
  }

  const jobId = startIngest({ filename, size, text });
  return NextResponse.json({ jobId });
}
