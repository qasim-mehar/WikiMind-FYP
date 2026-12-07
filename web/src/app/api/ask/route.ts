import { NextResponse } from "next/server";

import { ask } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const body = (await request.json().catch(() => ({}))) as { question?: string };
  const question = (body.question ?? "").trim();

  if (!question) {
    return NextResponse.json({ error: "Enter a question to search the wiki." }, { status: 400 });
  }
  if (question.length > 4000) {
    return NextResponse.json({ error: "Question is too long." }, { status: 400 });
  }

  // Demo engine: deterministic claim retrieval over the sample corpus.
  // Swap this call for the compiled wiki's QA service when the engine is wired in.
  return NextResponse.json(ask(question));
}
