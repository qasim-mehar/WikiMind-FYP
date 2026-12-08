import { NextResponse } from "next/server";

import { askEngine, engineMode } from "@/lib/server/engine";
import { ask } from "@/lib/server/store";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const body = (await request.json().catch(() => ({}))) as {
    question?: string;
    history?: unknown;
    conversationId?: string | null;
  };
  const question = (body.question ?? "").trim();

  if (!question) {
    return NextResponse.json({ error: "Enter a question to search the wiki." }, { status: 400 });
  }
  if (question.length > 4000) {
    return NextResponse.json({ error: "Question is too long." }, { status: 400 });
  }

  if (engineMode() === "engine") {
    try {
      return NextResponse.json(await askEngine(question, body.conversationId));
    } catch (error) {
      return NextResponse.json(
        { error: error instanceof Error ? error.message : "The engine could not answer that." },
        { status: 502 },
      );
    }
  }

  // Demo mode (`WIKIMIND_WEB_MODE=demo`): deterministic local scoring.
  return NextResponse.json(ask(question, body.history));
}
