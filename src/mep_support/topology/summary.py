"""Plain-text summary of a topology result."""

from __future__ import annotations

from .builder import TopologyResult


def summary_text(result: TopologyResult, top: int = 5) -> str:
    d = result.diagnostics
    cfg = result.config
    lines = [
        f"Models: {', '.join(result.model_ids)}",
        f"Elements (nodes): {d.node_count}",
        "Connections: " + (", ".join(f"{n} {k}" for k, n in sorted(d.edge_counts.items())) or "none"),
        f"Inference tolerance: {cfg.tolerance_m * 1000:.1f} mm (port match {cfg.port_match_m * 1000:.0f} mm)",
        "",
        f"Connected components: {len(d.components)} (would be {d.components_ifc_only} using IFC connectivity only)",
    ]
    for c in d.components[:top]:
        classes = ", ".join(f"{n} {k}" for k, n in sorted(c.class_counts.items(), key=lambda kv: -kv[1])[:4])
        lines.append(
            f"  #{c.index}: {c.size} elements [{classes}] "
            f"edges IFC={c.ifc_edges} inferred={c.inferred_edges} ambiguous={c.ambiguous_edges}"
        )
    if len(d.components) > top:
        lines.append(f"  ... {len(d.components) - top} more (see --json)")
    lines += [
        "",
        f"Isolated elements: {len(d.isolated)} (segments: {len(d.isolated_segments)})",
        f"Branch points (>=3 neighbours): {len(d.branch_points)}",
        f"Flow terminals (IFC): {len(d.flow_terminals)}",
        f"Leaf elements (degree 1, non-terminal): {len(d.leaf_nodes)}",
        f"Ambiguous open points: {len(d.ambiguous_connections)}",
        f"Potential discontinuities (gap > tolerance, <= {cfg.gap_search_radius_m * 1000:.0f} mm): "
        f"{len(d.potential_discontinuities)}",
        f"Dead ends (segment ends with no partner): {len(d.dead_ends)}",
        f"Rejected candidates (domain/system mismatch): {len(d.rejected_candidates)}",
        f"Elements without geometry (cannot be located): {len(d.elements_without_geometry)}",
    ]
    if d.inference_skipped_unlocated:
        lines.append(
            f"Inference skipped for {len(d.inference_skipped_unlocated)} segments whose IFC connection has no port position."
        )
    return "\n".join(lines)
