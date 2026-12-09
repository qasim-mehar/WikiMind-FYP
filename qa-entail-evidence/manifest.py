"""Generate SHA256SUMS.txt for the P2 evidence directory.

Ruling 31 (Gate C): every path the manifest lists MUST be git-tracked, so a
pre-existing .gitignore rule can never silently drop an evidence file. Staging
(`git add`) is enough for `git ls-files`; this script refuses to write a
manifest over untracked files.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

EV = Path(__file__).resolve().parent
REPO = EV.parent


def _tracked(path: Path) -> bool:
    relative = path.relative_to(REPO).as_posix()
    completed = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", relative],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode == 0


def main() -> None:
    files = sorted(
        path
        for path in EV.rglob("*")
        if path.is_file()
        and path.name != "SHA256SUMS.txt"
        and "__pycache__" not in path.parts
        and not path.name.startswith(".")
    )
    untracked = [path.relative_to(REPO).as_posix() for path in files if not _tracked(path)]
    if untracked:
        raise SystemExit(
            "refusing to write a manifest over untracked evidence paths "
            "(git add them first): " + ", ".join(untracked)
        )
    lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(REPO).as_posix()}"
        for path in files
    ]
    (EV / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} entries to {EV / 'SHA256SUMS.txt'}")


if __name__ == "__main__":
    main()
