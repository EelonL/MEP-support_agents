"""Static replay of a finished run (events with their recorded timestamps) as a self-contained page next to plotly.min.js."""

from __future__ import annotations

import json
from pathlib import Path

from .ui import render_page


def write_plotly(dst: Path) -> None:
    import plotly.offline

    if not dst.exists():
        dst.write_text(plotly.offline.get_plotlyjs(), encoding="utf-8")


def write_replay_html(s, path: Path) -> None:
    final = json.loads((path.parent / "final_design.json").read_text(encoding="utf-8")) if (path.parent / "final_design.json").exists() else None
    keep = {e.payload_ref for e in s.bus.events if e.payload_ref and e.event_type in ("SCENE_UPDATE", "BRIEF_RECEIVED")}
    data = {"events": [e.model_dump(mode="json") for e in s.bus.events], "payloads": {k: v for k, v in s.bus.payloads.items() if k in keep}, "final": final}
    path.write_text(render_page("replay", json.dumps(data, separators=(",", ":"))), encoding="utf-8")
    write_plotly(path.parent / "plotly.min.js")
