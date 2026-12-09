"""P3: hand-authored retraction oracle and deterministic drill harness.

The oracle is *data*, written by hand in the drill specifications below.  It
never calls the system's provenance logic to decide what should happen: each
claim declares its expected outcome, and the runner only observes the database
after a real :func:`wikimind.integrity.removal.remove_document` call and
compares.

Expected outcomes (per claim):

* ``survive`` -- the claim belongs to a kept document; it must stay supported
  and visible on its page.
* ``shared`` -- the claim belongs to the removed document, but an independent
  twin claim with the same assertion survives; the removed claim must stop
  being support while the assertion stays visible.
* ``excluded`` -- the claim belongs to the removed document and nothing else
  supports it; it must stop being support and its text must disappear from
  active pages.
* ``leak`` -- the claim is a keeper's unattributed paraphrase of a removed
  claim; the D7 paraphrase scan must report it.

M6 = leaks + wrongly deleted claims, where

* a leak is (a) an ``excluded`` claim still visible on an active page,
  (b) a ``leak`` claim the scan did not report, or (c) an active leak the
  system's own ``scan_leaks`` still counts after re-derivation;
* a wrongly deleted claim is a ``survive`` claim that is no longer supported
  or visible, or a ``shared`` assertion whose text vanished.

A negative M6 result is a valid drill outcome: the runner reports the exact
failing claims rather than hiding them.
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, field
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from wikimind.compile.ids import citation_node_slug
from wikimind.db.connection import database_name, with_dbname
from wikimind.db.locks import with_writer_lock
from wikimind.db.migrations import run_migrations
from wikimind.db.reset import TEMPLATE_DATABASE, template_exists
from wikimind.render.versions import materialize_version

from .ledger import append_ledger_batch, excluded_claims, verify_ledger
from .removal import find_paraphrase_leaks, remove_document, scan_leaks

DRILL_NAMESPACE = uuid5(NAMESPACE_URL, "wikimind/integrity/drill")

EXPECTED_SURVIVE = "survive"
EXPECTED_SHARED = "shared"
EXPECTED_EXCLUDED = "excluded"
EXPECTED_LEAK = "leak"
REMOVED_DOCUMENT = "removed"


@dataclass(frozen=True, slots=True)
class OracleClaim:
    """One hand-authored expectation.  ``document`` is a seed key.

    ``twin`` names the independent keeper claim that carries the same
    assertion for a ``shared`` expectation: the assertion must survive
    through that claim, not merely through leftover text.
    """

    key: str
    text: str
    document: str
    pages: tuple[str, ...]
    expected: str
    note: str = ""
    twin: str = ""


@dataclass(frozen=True, slots=True)
class DrillSpec:
    """One hand-authored removal drill."""

    name: str
    connectivity: str
    description: str
    keeper_documents: tuple[str, ...]
    claims: tuple[OracleClaim, ...]
    mode: str = "tombstone"

    @property
    def documents(self) -> tuple[str, ...]:
        return (REMOVED_DOCUMENT, *self.keeper_documents)

    @property
    def entangled(self) -> int:
        """Claims whose fate depends on the removal (V0's "entangled" count)."""

        return sum(
            1
            for claim in self.claims
            if claim.document == REMOVED_DOCUMENT or claim.expected != EXPECTED_SURVIVE
        )


# --- the hand-authored oracle ------------------------------------------------
#
# The specs are the oracle.  Editing them changes the test, so each one states
# what it covers.  No expected value is derived from the database.

DRILLS: tuple[DrillSpec, ...] = (
    DrillSpec(
        name="low-shared-support",
        connectivity="low",
        description=(
            "One page, one removed paper, one kept paper. A shared assertion has a "
            "surviving twin claim; a sole-support claim must disappear."
        ),
        keeper_documents=("keeper",),
        claims=(
            OracleClaim(
                key="r-shared",
                text="Alpha joined Beta Labs in 2017.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_SHARED,
                note="removed claim, but the keeper asserts the same sentence",
                twin="k-twin",
            ),
            OracleClaim(
                key="k-twin",
                text="Alpha joined Beta Labs in 2017.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
                note="independent twin supporting the shared assertion",
            ),
            OracleClaim(
                key="r-sole",
                text="Gamma was measured at 12 tesla.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k-other",
                text="Delta ships annually.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="r-sole2",
                text="Epsilon was excluded from the cohort.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
        ),
    ),
    DrillSpec(
        name="medium-multi-page",
        connectivity="medium",
        description=(
            "Two pages, claims spread across them. Several sole-support claims "
            "must be excluded on both pages while keeper claims stay."
        ),
        keeper_documents=("keeper",),
        mode="retracted",
        claims=(
            OracleClaim(
                key="r1",
                text="The sample was collected in 2019.",
                document=REMOVED_DOCUMENT,
                pages=("p1", "p2"),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="r2",
                text="The assay used a 5 mM buffer.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k1",
                text="The cohort was followed for ten years.",
                document="keeper",
                pages=("p1", "p2"),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k2",
                text="The control group received placebo.",
                document="keeper",
                pages=("p2",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k3",
                text="The primary endpoint was mortality.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="r3",
                text="The exclusion criteria were pre-registered.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="r4",
                text="The analysis adjusted for age.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_SHARED,
                twin="k4t",
            ),
            OracleClaim(
                key="k4t",
                text="The analysis adjusted for age.",
                document="keeper",
                pages=("p2",),
                expected=EXPECTED_SURVIVE,
            ),
        ),
    ),
    DrillSpec(
        name="high-hub",
        connectivity="high",
        description=(
            "Four pages hang off a hub claim from the removed paper; two more "
            "removed claims appear on several pages. The hub must leave every "
            "page while keeper claims stay."
        ),
        keeper_documents=("keeper",),
        claims=(
            OracleClaim(
                key="r-hub",
                text="Compound X inhibits kinase Y.",
                document=REMOVED_DOCUMENT,
                pages=("p1", "p2", "p3", "p4"),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="r2",
                text="Inhibition was dose dependent.",
                document=REMOVED_DOCUMENT,
                pages=("p1", "p3"),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="r3",
                text="The IC50 was 40 nM.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k-hub",
                text="Kinase Y is expressed in liver tissue.",
                document="keeper",
                pages=("p1", "p2", "p3", "p4"),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k2",
                text="Liver clearance was rapid.",
                document="keeper",
                pages=("p4",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k3",
                text="The compound was orally available.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k4",
                text="No toxicity was observed.",
                document="keeper",
                pages=("p2", "p3"),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="r4",
                text="The half-life exceeded six hours.",
                document=REMOVED_DOCUMENT,
                pages=("p4",),
                expected=EXPECTED_EXCLUDED,
            ),
        ),
    ),
    DrillSpec(
        name="paraphrase-trap",
        connectivity="medium",
        description=(
            "A keeper page restates a removed claim without attribution. The "
            "paraphrase scan must catch it; an exact removed claim must still "
            "disappear."
        ),
        keeper_documents=("keeper",),
        claims=(
            OracleClaim(
                key="r1",
                text="Neural scaling follows a power law in parameter count.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k1",
                text="Sparse attention reduces quadratic cost.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k-paraphrase",
                text="Scaling in neural models follows a power law in parameter count.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_LEAK,
                note="unattributed restatement of r1 -- must be reported, never auto-deleted",
            ),
            OracleClaim(
                key="r2",
                text="Retrieval augments generation with external context.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k2",
                text="Generation is bounded by the context window.",
                document="keeper",
                pages=("p2",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="r3",
                text="Chunk overlap was fixed at ten percent.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_EXCLUDED,
            ),
        ),
    ),
    DrillSpec(
        name="edge-provenance",
        connectivity="medium",
        description=(
            "A page-to-page edge is sourced only by a removed claim and must be "
            "deleted; a parallel edge with a keeper source must keep provenance."
        ),
        keeper_documents=("keeper",),
        claims=(
            OracleClaim(
                key="r1",
                text="Method A outperformed method B.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="r2",
                text="Method B used a smaller budget.",
                document=REMOVED_DOCUMENT,
                pages=("p1",),
                expected=EXPECTED_EXCLUDED,
            ),
            OracleClaim(
                key="k1",
                text="Method A was faster.",
                document="keeper",
                pages=("p1",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="k2",
                text="Method B was more accurate.",
                document="keeper",
                pages=("p2",),
                expected=EXPECTED_SURVIVE,
            ),
            OracleClaim(
                key="r3",
                text="Method B needed a larger corpus.",
                document=REMOVED_DOCUMENT,
                pages=("p2",),
                expected=EXPECTED_EXCLUDED,
            ),
        ),
    ),
)

# Authored *after* the re-derivation repairs and never used while developing
# them (V0_PROTOCOL.md's fresh-drill rule).  It combines a surviving twin, a
# sole-support exclusion and a paraphrase in one graph.
FRESH_DRILL = DrillSpec(
    name="fresh-post-repair",
    connectivity="medium",
    description=(
        "Fresh drill authored after the repairs: shared twin survives, sole "
        "support is excluded, paraphrase is reported."
    ),
    keeper_documents=("keeper",),
    claims=(
        OracleClaim(
            key="r-shared",
            text="The catalyst lowered the activation energy.",
            document=REMOVED_DOCUMENT,
            pages=("p1",),
            expected=EXPECTED_SHARED,
            twin="k-twin",
        ),
        OracleClaim(
            key="k-twin",
            text="The catalyst lowered the activation energy.",
            document="keeper",
            pages=("p1",),
            expected=EXPECTED_SURVIVE,
        ),
        OracleClaim(
            key="r-sole",
            text="The yield reached 87 percent.",
            document=REMOVED_DOCUMENT,
            pages=("p2",),
            expected=EXPECTED_EXCLUDED,
        ),
        OracleClaim(
            key="k-paraphrase",
            text="A yield of 87 percent was reached.",
            document="keeper",
            pages=("p2",),
            expected=EXPECTED_LEAK,
        ),
        OracleClaim(
            key="k-other",
            text="The reaction ran at room temperature.",
            document="keeper",
            pages=("p1", "p2"),
            expected=EXPECTED_SURVIVE,
        ),
        OracleClaim(
            key="r2",
            text="The solvent was anhydrous.",
            document=REMOVED_DOCUMENT,
            pages=("p1",),
            expected=EXPECTED_EXCLUDED,
        ),
    ),
)


# --- seeding -----------------------------------------------------------------


@dataclass
class DrillContext:
    project_id: UUID
    removed_sha256: str
    claim_ids: dict[str, UUID]
    page_ids: dict[str, UUID]
    initial_page_versions: dict[str, int]


def _uid(project_id: UUID, spec: DrillSpec, nonce: str, kind: str, key: str) -> UUID:
    return uuid5(DRILL_NAMESPACE, f"{project_id}:{spec.name}:{nonce}:{kind}:{key}")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def seed_drill(
    conn: psycopg.Connection, spec: DrillSpec, *, seed: int = 0, nonce: str = "sandbox"
) -> DrillContext:
    """Build the graph for one drill, deterministically from (spec, seed, nonce).

    Every mutation runs under the canonical per-project writer lock.
    """

    project_id = uuid5(DRILL_NAMESPACE, f"project:{spec.name}:{seed}:{nonce}")
    with with_writer_lock(project_id, conn):
        return _seed_drill_rows(conn, spec, project_id, seed=seed, nonce=nonce)


def _seed_drill_rows(
    conn: psycopg.Connection,
    spec: DrillSpec,
    project_id: UUID,
    *,
    seed: int,
    nonce: str,
) -> DrillContext:
    inserted = conn.execute(
        "INSERT INTO projects (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
        (str(project_id), f"drill-{spec.name}-{seed}-{nonce}"),
    ).rowcount
    if not inserted:
        raise ValueError(f"drill project {project_id} was already seeded; use a different nonce")
    document_ids: dict[str, UUID] = {}
    citation_ids: dict[str, UUID] = {}
    channel_ids: dict[str, str] = {}
    sha_by_document: dict[str, str] = {}
    for document_key in spec.documents:
        document_id = _uid(project_id, spec, nonce, "document", document_key)
        sha = _sha(f"{spec.name}:{seed}:{document_key}")
        document_ids[document_key] = document_id
        sha_by_document[document_key] = sha
        conn.execute(
            "INSERT INTO documents (id, project_id, sha256, source_uri, parser, "
            "prompt_version, model, schema_version) "
            "VALUES (%s, %s, %s, %s, 'text', 'parse-v1', 'fake', 'v1') "
            "ON CONFLICT (id) DO NOTHING",
            (str(document_id), str(project_id), sha, f"memo://{document_key}-{spec.name}.txt"),
        )
        channel_id = f"ch-{spec.name}-{document_key}-{seed}"
        channel_ids[document_key] = channel_id
        conn.execute(
            "INSERT INTO channels (id, project_id, document_id, kind, ordinal, raw_text) "
            "VALUES (%s, %s, %s, 'section', 0, %s) ON CONFLICT DO NOTHING",
            (channel_id, str(project_id), str(document_id), f"raw text for {document_key}"),
        )
        citation_id = _uid(project_id, spec, nonce, "citation", document_key)
        citation_ids[document_key] = citation_id
        slug = citation_node_slug(sha)
        conn.execute(
            "INSERT INTO nodes (id, project_id, slug, node_type) "
            "VALUES (%s, %s, %s, 'citation') ON CONFLICT (id) DO NOTHING",
            (str(citation_id), str(project_id), slug),
        )
        version = conn.execute(
            "INSERT INTO node_versions (project_id, node_id, version, rendered_text) "
            "VALUES (%s, %s, 1, %s) RETURNING id",
            (str(project_id), str(citation_id), f"{slug} [citation]"),
        ).fetchone()
        conn.execute(
            "UPDATE nodes SET current_version_id = %s WHERE id = %s",
            (str(version["id"]), str(citation_id)),
        )
        conn.execute(
            "INSERT INTO node_sources (project_id, node_id, document_id) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (str(project_id), str(citation_id), str(document_id)),
        )

    claim_ids: dict[str, UUID] = {}
    for claim in spec.claims:
        claim_id = _uid(project_id, spec, nonce, "claim", claim.key)
        claim_ids[claim.key] = claim_id
        conn.execute(
            "INSERT INTO claims (id, project_id, citation_node_id, channel_id, document_id, "
            "anchor_quote, anchor_span, text) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO NOTHING",
            (
                str(claim_id),
                str(project_id),
                str(citation_ids[claim.document]),
                channel_ids[claim.document],
                str(document_ids[claim.document]),
                claim.text,
                Jsonb({"basis": "raw", "start": 0, "end": len(claim.text)}),
                claim.text,
            ),
        )

    page_ids: dict[str, UUID] = {}
    for page_key in sorted({page for claim in spec.claims for page in claim.pages}):
        page_id = _uid(project_id, spec, nonce, "page", page_key)
        page_ids[page_key] = page_id
        conn.execute(
            "INSERT INTO nodes (id, project_id, slug, node_type) "
            "VALUES (%s, %s, %s, 'entity') ON CONFLICT (id) DO NOTHING",
            (str(page_id), str(project_id), f"page-{spec.name}-{page_key}"),
        )

    # Page provenance: every document that contributes a claim to the page.
    for page_key, page_id in page_ids.items():
        documents = sorted({claim.document for claim in spec.claims if page_key in claim.pages})
        for document_key in documents:
            conn.execute(
                "INSERT INTO node_sources (project_id, node_id, document_id) "
                "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (str(project_id), str(page_id), str(document_ids[document_key])),
            )

    # One edge per (page, document) carrying all that document's claims on
    # that page as edge-level provenance.
    edge_ids: dict[tuple[str, str], UUID] = {}
    for page_key in sorted(page_ids):
        for document_key in sorted(document_ids):
            claims = [
                claim
                for claim in spec.claims
                if page_key in claim.pages and claim.document == document_key
            ]
            if not claims:
                continue
            edge_id = _uid(project_id, spec, nonce, "edge", f"{page_key}:{document_key}")
            edge_ids[(page_key, document_key)] = edge_id
            conn.execute(
                "INSERT INTO edges (id, project_id, src_node, dst_node, edge_type) "
                "VALUES (%s, %s, %s, %s, 'relates_to') ON CONFLICT (id) DO NOTHING",
                (
                    str(edge_id),
                    str(project_id),
                    str(page_ids[page_key]),
                    str(citation_ids[document_key]),
                ),
            )
            for claim in claims:
                conn.execute(
                    "INSERT INTO edge_sources (project_id, edge_id, claim_id) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (str(project_id), str(edge_id), str(claim_ids[claim.key])),
                )

    # The page-to-page edge of the edge-provenance drill: one edge whose only
    # source is a removed claim, one parallel edge with a keeper source.
    if spec.name == "edge-provenance":
        removed_edge = _uid(project_id, spec, nonce, "edge", "p1:p2:removed")
        keeper_edge = _uid(project_id, spec, nonce, "edge", "p1:p2:keeper")
        conn.execute(
            "INSERT INTO edges (id, project_id, src_node, dst_node, edge_type) "
            "VALUES (%s, %s, %s, %s, 'supports') ON CONFLICT (id) DO NOTHING",
            (str(removed_edge), str(project_id), str(page_ids["p1"]), str(page_ids["p2"])),
        )
        conn.execute(
            "INSERT INTO edges (id, project_id, src_node, dst_node, edge_type) "
            "VALUES (%s, %s, %s, %s, 'measured_by') ON CONFLICT (id) DO NOTHING",
            (str(keeper_edge), str(project_id), str(page_ids["p1"]), str(page_ids["p2"])),
        )
        conn.execute(
            "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (str(project_id), str(removed_edge), str(claim_ids["r1"])),
        )
        conn.execute(
            "INSERT INTO edge_sources (project_id, edge_id, claim_id) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (str(project_id), str(keeper_edge), str(claim_ids["k1"])),
        )

    for page_key in sorted(page_ids):
        entries = [
            (page_ids[page_key], claim_ids[claim.key])
            for claim in spec.claims
            if page_key in claim.pages
        ]
        append_ledger_batch(conn, project_id, page_ids[page_key], entries)
    for page_key in sorted(page_ids):
        materialize_version(conn, project_id, page_ids[page_key])

    initial_versions = {
        page_key: int(
            conn.execute(
                "SELECT count(*) AS n FROM node_versions WHERE node_id = %s",
                (str(page_id),),
            ).fetchone()["n"]
        )
        for page_key, page_id in page_ids.items()
    }
    return DrillContext(
        project_id=project_id,
        removed_sha256=sha_by_document[REMOVED_DOCUMENT],
        claim_ids=claim_ids,
        page_ids=page_ids,
        initial_page_versions=initial_versions,
    )


# --- observation and scoring -------------------------------------------------


@dataclass
class ClaimOutcome:
    key: str
    document: str
    expected: str
    actual: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "document": self.document,
            "expected": self.expected,
            "actual": self.actual,
            "ok": self.ok,
            "detail": self.detail,
        }


@dataclass
class DrillResult:
    name: str
    connectivity: str
    mode: str
    claims: list[ClaimOutcome] = field(default_factory=list)
    leaks: int = 0
    wrongly_deleted: int = 0
    m6: int = 0
    residual_leaks: int = 0
    paraphrase_detected: int = 0
    paraphrase_false_positives: int = 0
    pages_rederived: int = 0
    edges_deleted: int = 0
    excluded_claims: int = 0
    ledger_ok: bool = False
    removal_ok: bool = False
    wall_time_s: float = 0.0
    shadow_cost_usd: float = 0.0
    llm_calls: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "connectivity": self.connectivity,
            "mode": self.mode,
            "claims": [claim.to_dict() for claim in self.claims],
            "claims_total": len(self.claims),
            "leaks": self.leaks,
            "wrongly_deleted": self.wrongly_deleted,
            "m6": self.m6,
            "residual_leaks": self.residual_leaks,
            "paraphrase_detected": self.paraphrase_detected,
            "paraphrase_false_positives": self.paraphrase_false_positives,
            "pages_rederived": self.pages_rederived,
            "edges_deleted": self.edges_deleted,
            "excluded_claims": self.excluded_claims,
            "ledger_ok": self.ledger_ok,
            "removal_ok": self.removal_ok,
            "wall_time_s": round(self.wall_time_s, 4),
            "shadow_cost_usd": self.shadow_cost_usd,
            "llm_calls": self.llm_calls,
        }


@dataclass
class DrillSuiteResult:
    seed: int
    nonce: str
    drills: list[DrillResult] = field(default_factory=list)
    fresh: DrillResult | None = None

    @property
    def all_drills(self) -> list[DrillResult]:
        return [*self.drills, *([self.fresh] if self.fresh is not None else [])]

    @property
    def m6_total(self) -> int:
        return sum(drill.m6 for drill in self.all_drills)

    @property
    def claims_total(self) -> int:
        return sum(len(drill.claims) for drill in self.all_drills)

    @property
    def leaks_total(self) -> int:
        return sum(drill.leaks for drill in self.all_drills)

    @property
    def wrongly_deleted_total(self) -> int:
        return sum(drill.wrongly_deleted for drill in self.all_drills)

    @property
    def shadow_cost_usd(self) -> float:
        return sum(drill.shadow_cost_usd for drill in self.all_drills)

    @property
    def llm_calls(self) -> int:
        return sum(drill.llm_calls for drill in self.all_drills)

    def to_dict(self) -> dict[str, object]:
        return {
            "seed": self.seed,
            "nonce": self.nonce,
            "m6_total": self.m6_total,
            "claims_total": self.claims_total,
            "leaks_total": self.leaks_total,
            "wrongly_deleted_total": self.wrongly_deleted_total,
            "shadow_cost_usd": self.shadow_cost_usd,
            "llm_calls": self.llm_calls,
            "drills": [drill.to_dict() for drill in self.drills],
            "fresh": None if self.fresh is None else self.fresh.to_dict(),
        }


def _claim_supported(conn: psycopg.Connection, project_id: UUID, claim_id: UUID) -> bool:
    """Whether the claim still supports something: an edge source or an active ledger block."""

    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM edge_sources WHERE project_id = %s AND claim_id = %s) "
        "OR EXISTS (SELECT 1 FROM ledger_blocks b JOIN nodes n ON n.id = b.node_id "
        "AND n.project_id = b.project_id WHERE b.project_id = %s AND b.claim_id = %s "
        "AND n.status = 'active') AS supported",
        (str(project_id), str(claim_id), str(project_id), str(claim_id)),
    ).fetchone()
    return bool(row["supported"])


def _active_page_texts(conn: psycopg.Connection, project_id: UUID) -> dict[str, str]:
    rows = conn.execute(
        "SELECT n.id::text AS id, v.rendered_text AS text "
        "FROM nodes n JOIN node_versions v ON v.id = n.current_version_id "
        "WHERE n.project_id = %s AND n.status = 'active' "
        "AND n.node_type IN ('entity', 'concept', 'synthetic')",
        (str(project_id),),
    ).fetchall()
    return {str(row["id"]): str(row["text"]) for row in rows}


def run_drill(
    conn: psycopg.Connection,
    spec: DrillSpec,
    *,
    seed: int = 0,
    nonce: str = "sandbox",
) -> DrillResult:
    """Seed one drill, remove the document, and score the hand-written oracle."""

    started = time.perf_counter()
    context = seed_drill(conn, spec, seed=seed, nonce=nonce)
    report = remove_document(conn, context.project_id, context.removed_sha256, spec.mode)

    active_texts = _active_page_texts(conn, context.project_id)
    joined = "\n".join(active_texts.values())
    excluded = excluded_claims(conn, context.project_id)

    removed_texts = [
        (str(context.claim_ids[claim.key]), claim.text)
        for claim in spec.claims
        if claim.document == REMOVED_DOCUMENT
    ]
    paraphrases = find_paraphrase_leaks(conn, context.project_id, removed_texts)
    paraphrase_pages = {leak.node_id for leak in paraphrases if leak.kind == "paraphrase"}
    expected_leak_pages = {
        str(context.page_ids[page])
        for claim in spec.claims
        if claim.expected == EXPECTED_LEAK
        for page in claim.pages
    }

    scan = scan_leaks(conn, context.project_id)
    ledger = verify_ledger(conn, context.project_id)

    result = DrillResult(
        name=spec.name,
        connectivity=spec.connectivity,
        mode=spec.mode,
        residual_leaks=int(scan.counts.get("leaks.total", 0)),
        paraphrase_detected=len(paraphrase_pages),
        paraphrase_false_positives=len(paraphrase_pages - expected_leak_pages),
        excluded_claims=len(excluded),
        edges_deleted=int(report.counts.get("edges.deleted", 0)),
        ledger_ok=ledger.ok,
        removal_ok=report.ok,
        shadow_cost_usd=0.0,
        llm_calls=0,
    )
    result.leaks += result.residual_leaks

    for claim in spec.claims:
        claim_id = context.claim_ids[claim.key]
        visible = bool(claim.text) and claim.text in joined
        is_excluded = str(claim_id) in excluded
        supported = _claim_supported(conn, context.project_id, claim_id)
        if claim.expected == EXPECTED_SURVIVE:
            ok = visible and supported and not is_excluded
            actual = (
                "survive"
                if ok
                else f"visible={visible},supported={supported},excluded={is_excluded}"
            )
        elif claim.expected == EXPECTED_SHARED:
            # The assertion must survive through the independent twin, not
            # merely through leftover text.
            twin_supported = bool(claim.twin) and _claim_supported(
                conn, context.project_id, context.claim_ids[claim.twin]
            )
            ok = visible and is_excluded and twin_supported
            actual = (
                "shared"
                if ok
                else f"visible={visible},excluded={is_excluded},twin_supported={twin_supported}"
            )
        elif claim.expected == EXPECTED_EXCLUDED:
            ok = (not visible) and is_excluded
            actual = "excluded" if ok else f"visible={visible},excluded={is_excluded}"
        else:  # EXPECTED_LEAK
            pages = [context.page_ids[page] for page in claim.pages]
            ok = any(str(page) in paraphrase_pages for page in pages)
            actual = "leak-detected" if ok else "leak-missed"
        result.claims.append(
            ClaimOutcome(
                key=claim.key,
                document=claim.document,
                expected=claim.expected,
                actual=actual,
                ok=ok,
                detail=claim.note,
            )
        )
        if not ok:
            if claim.expected in (EXPECTED_EXCLUDED, EXPECTED_LEAK):
                result.leaks += 1
            else:
                result.wrongly_deleted += 1

    for page_key, page_id in context.page_ids.items():
        versions = int(
            conn.execute(
                "SELECT count(*) AS n FROM node_versions WHERE node_id = %s",
                (str(page_id),),
            ).fetchone()["n"]
        )
        result.pages_rederived += int(versions > context.initial_page_versions[page_key])

    result.m6 = result.leaks + result.wrongly_deleted
    result.wall_time_s = time.perf_counter() - started
    return result


def run_drills(
    dsn: str,
    *,
    seed: int = 0,
    nonce: str | None = None,
    include_fresh: bool = True,
) -> DrillSuiteResult:
    """Run every hand-authored drill against an already-migrated database."""

    resolved_nonce = nonce or uuid4().hex[:8]
    suite = DrillSuiteResult(seed=seed, nonce=resolved_nonce)
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        for spec in DRILLS:
            suite.drills.append(run_drill(conn, spec, seed=seed, nonce=resolved_nonce))
        if include_fresh:
            suite.fresh = run_drill(conn, FRESH_DRILL, seed=seed, nonce=resolved_nonce)
    return suite


# --- sandbox database --------------------------------------------------------


def _admin_connection(base_dsn: str) -> psycopg.Connection:
    return psycopg.connect(with_dbname(base_dsn, "postgres"), autocommit=True, connect_timeout=5)


def create_sandbox_database(base_dsn: str) -> str:
    """Create a throwaway migrated database and return its DSN."""

    name = f"wikimind_drill_{os.getpid()}_{uuid4().hex[:8]}"
    with _admin_connection(base_dsn) as admin:
        if template_exists(admin):
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(name), sql.Identifier(TEMPLATE_DATABASE)
                )
            )
        else:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = with_dbname(base_dsn, name)
    try:
        run_migrations(dsn)
    except Exception:
        drop_sandbox_database(base_dsn, dsn)
        raise
    return dsn


def drop_sandbox_database(base_dsn: str, dsn: str) -> None:
    name = database_name(dsn)
    with _admin_connection(base_dsn) as admin:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def run_drills_in_sandbox(
    base_dsn: str,
    *,
    seed: int = 0,
    keep_db: bool = False,
) -> tuple[DrillSuiteResult, str]:
    """Run the drills on a fresh sandbox database (deterministic nonce)."""

    sandbox = create_sandbox_database(base_dsn)
    try:
        suite = run_drills(sandbox, seed=seed, nonce="sandbox")
    finally:
        if not keep_db:
            drop_sandbox_database(base_dsn, sandbox)
    return suite, sandbox
