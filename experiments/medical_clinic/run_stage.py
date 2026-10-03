"""Reproduce one validation stage on the Medical Clinic models.

    python experiments/medical_clinic/run_stage.py validated            # all steps
    python experiments/medical_clinic/run_stage.py validated --only hosts

Expects the IFC files listed in data/ifc/medical_clinic/SOURCES.md. Output goes to
outputs/medical_clinic/<stage>/ (alignment and host feasibility to outputs/medical_clinic/).
The 'baseline' stage was produced by the Sprint 0-2 code *before* any Sprint 2.5 change and must not be re-run
over; this script refuses to overwrite it.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IFC = ROOT / "data" / "ifc" / "medical_clinic"
MEP = IFC / "NBU_MedicalClinic_Eng-MEP.ifc"
HVAC = IFC / "NBU_MedicalClinic_Eng-HVAC.ifc"
ARCH = IFC / "NBU_MedicalClinic_Arch.ifc"
STRUCT = IFC / "NBU_MedicalClinic_Eng-CON.ifc"
OUT = ROOT / "outputs" / "medical_clinic"


def run(args: list[str], log: Path | None = None) -> None:
    cmd = [sys.executable, "-m", "mep_support", *map(str, args)]
    t = time.time()
    print("$", " ".join(cmd[2:]), flush=True)
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(res.stdout + res.stderr, encoding="utf-8")
    print(f"  exit={res.returncode} {time.time() - t:.0f}s", flush=True)
    if res.returncode:
        print(res.stdout[-2000:], res.stderr[-2000:])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage")
    ap.add_argument("--only", choices=["probe", "inspect", "topology", "align", "hosts"])
    a = ap.parse_args()
    if a.stage == "baseline":
        sys.exit("baseline is frozen; refusing to overwrite")
    d = OUT / a.stage
    cache = OUT / ".cache" / a.stage
    want = lambda s: a.only in (None, s)  # noqa: E731

    for name, model in (("", MEP), ("hvac", HVAC)):
        sub = d / name if name else d
        if want("probe"):
            run(["probe", model, "--json", sub / ("probe.json" if not name else "probe_hvac.json")])
        if want("inspect"):
            run(["inspect", model, "--json", sub / "inspect.json"], sub / "inspect.log")
        if want("topology"):
            run(["topology", model, "--json", sub / "topology.json", "--graphml", sub / "topology.graphml",
                 "--html", sub / "topology.html"], sub / "topology.log")
    if want("topology"):  # HVAC carries IFC ports: use it to validate connectivity and to score the inference
        run(["edge-consistency", HVAC, "--json", d / "hvac" / "ifc_edge_consistency.json", "--cache", cache])
        run(["evaluate-inference", HVAC, "--json", d / "hvac" / "inference_vs_ifc.json", "--cache", cache])
    if want("align"):
        run(["align", MEP, HVAC, ARCH, STRUCT, "--json", OUT / "coordinate_alignment.json", "--cache", cache])
    if want("hosts"):
        run(["hosts", "--mep", MEP, "--host", ARCH, "--host", STRUCT, "--json", OUT / "host_feasibility.json",
             "--html", OUT / "host_feasibility.html", "--alignment", OUT / "coordinate_alignment.json",
             "--cache", cache])


if __name__ == "__main__":
    main()
