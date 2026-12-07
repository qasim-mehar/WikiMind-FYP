# WikiMind web interface

A Next.js workspace over the WikiMind knowledge wiki, styled after the reference screenshot in
`public/Reference.jpeg` (soft lavender surfaces, a floating app frame, one purple signal, obsidian
primary controls).

This is a **local developer interface**, not the Stage 1 product interface: no auth, no
multi-user concerns. It complements the FastAPI prototype in `src/wikimind/webapp/`.

## Run

```sh
cd web
npm install
npm run dev
```

Open http://localhost:3000.

## Pages

| Route | What it does |
| --- | --- |
| `/` | Ask the wiki. Answers cite claims; citation chips open the claim detail drawer. |
| `/explore` | Browse wiki pages, their source documents and edges. |
| `/library` | The compiled corpus: documents, claims, nodes, edges. |
| `/files` | Add a source and watch the compile stages. |
| `/history` | Questions asked in this workspace, grouped by day. |

History lives in `localStorage`; the sidebar seeds a few sample threads on first run.

## Demo engine vs the real engine

The API routes under `src/app/api/` currently use a deterministic demo adapter:

- `api/ask` scores the sample claims for keyword overlap and composes a cited answer.
- `api/ingest` extracts sentences from uploaded `.txt`/`.md` files over a staged timeline.
- the corpus starts from `src/lib/corpus-data.ts`, built from the sample documents in
  `data/webapp/uploads/`.

The in-memory store (`src/lib/server/store.ts`) resets when the dev server restarts. To connect the
real engine, replace the adapter calls in those route handlers with requests to the Python
service (or the `wikimind` CLI) and keep the response shapes in `src/lib/types.ts`.

## Design notes

- Tokens live in `src/app/globals.css` (`@theme`), so every colour and font goes through a token.
- Motion is transform/opacity only, with a `prefers-reduced-motion` fallback.
- Every control has a `:focus-visible` state; the layout collapses to a drawer below 1024px.
