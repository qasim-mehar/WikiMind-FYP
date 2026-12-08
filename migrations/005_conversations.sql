-- Conversational memory (CRM-1, contract §a).
--
-- Conversations/proposals are memory-graph state (PROJECT.md §7), not
-- knowledge-graph nodes: they answer "what was asked", never "what is
-- known". Messages are append-only; the only mutable columns are on
-- conversations (summary, summary_through_seq, brief, title, status,
-- updated_at) and chat_proposals (status, decided_at, applied_node_id).

CREATE TABLE conversations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id          UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title               TEXT NOT NULL DEFAULT '',
    status              TEXT NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active', 'archived')),
    summary             TEXT,
    summary_through_seq INTEGER NOT NULL DEFAULT 0
                        CHECK (summary_through_seq >= 0),
    brief               JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, project_id)
);

CREATE INDEX conversations_project_updated_idx
    ON conversations (project_id, updated_at DESC, id);

CREATE TABLE messages (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id           UUID NOT NULL,
    conversation_id      UUID NOT NULL,
    seq                  INTEGER NOT NULL CHECK (seq >= 1),
    role                 TEXT NOT NULL
                         CHECK (role IN ('user', 'assistant', 'system')),
    content              TEXT NOT NULL CHECK (char_length(content) >= 1),
    turn_kind            TEXT
                         CHECK (turn_kind IS NULL
                                OR turn_kind IN ('meta', 'followup', 'standalone')),
    standalone_question  TEXT,
    tier                 TEXT
                         CHECK (tier IS NULL
                                OR tier IN ('A', 'B', 'C', 'meta', 'clarify')),
    sufficient           BOOLEAN,
    citations            JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, seq),
    FOREIGN KEY (conversation_id, project_id)
        REFERENCES conversations(id, project_id) ON DELETE CASCADE
);

CREATE TABLE chat_proposals (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    conversation_id   UUID NOT NULL,
    kind              TEXT NOT NULL CHECK (kind IN ('summary', 'synthesis')),
    status            TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'applied', 'rejected', 'superseded')),
    payload           JSONB NOT NULL,
    applied_node_id   UUID,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at        TIMESTAMPTZ,
    FOREIGN KEY (conversation_id, project_id)
        REFERENCES conversations(id, project_id) ON DELETE CASCADE
);

CREATE INDEX chat_proposals_conversation_idx
    ON chat_proposals (conversation_id, created_at, id);
