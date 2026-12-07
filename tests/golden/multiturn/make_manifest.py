"""Regenerate SHA256SUMS.txt for the multi-turn fixtures (Ruling 31 / Gate C).

Every listed path must be git-tracked; the script asserts that against
``git ls-files`` (the index, so staged files count) before writing, so a
``.gitignore`` rule can never silently drop a fixture from the manifest.
Run from the repository root after staging the fixture files:

    python tests/golden/multiturn/make_manifest.py
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]


def _tracked() -> set[str]:
    out = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return set(out.splitlines())


def main() -> int:
    tracked = _tracked()
    targets = sorted(
        p for p in HERE.iterdir() if p.name != "SHA256SUMS.txt" and p.suffix in {".json", ".md"}
    )
    missing = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in targets
        if p.relative_to(REPO_ROOT).as_posix() not in tracked
    ]
    if missing:
        print("REFUSING to write manifest; untracked fixture files:", file=sys.stderr)
        for path in missing:
            print(f"  {path}", file=sys.stderr)
        print("Stage them first (git add ...), then re-run.", file=sys.stderr)
        return 1
    lines = []
    for path in targets:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    manifest = HERE / "SHA256SUMS.txt"
    manifest.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    print(f"wrote {manifest} ({len(lines)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
