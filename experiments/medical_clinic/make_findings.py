"""Generate findings.md for a stage directory: hand-written analysis (notes file) + generated metrics.

    python experiments/medical_clinic/make_findings.py outputs/medical_clinic/baseline \
        --title "Baseline findings" --notes experiments/medical_clinic/notes_baseline.md
"""

from __future__ import annotations

import argparse
from pathlib import Path

from mep_support.research.findings import collect_metrics, render_markdown


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage_dir", type=Path)
    ap.add_argument("--title", default="Findings")
    ap.add_argument("--notes", type=Path)
    a = ap.parse_args()
    notes = a.notes.read_text(encoding="utf-8") if a.notes else ""
    md = render_markdown(a.title, collect_metrics(a.stage_dir), notes)
    (a.stage_dir / "findings.md").write_text(md, encoding="utf-8")
    print(f"wrote {a.stage_dir / 'findings.md'}")


if __name__ == "__main__":
    main()
