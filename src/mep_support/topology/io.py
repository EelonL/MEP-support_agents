"""Serialisation of the topology graph (JSON, GraphML) and a text summary."""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx

from .builder import TopologyResult


def _jsonable(v):
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def to_dict(result: TopologyResult) -> dict:
    g = result.graph
    return {
        "graph": {k: v for k, v in g.graph.items()},
        "config": result.config.model_dump(mode="json"),
        "nodes": [{"id": n, **{k: _jsonable(v) for k, v in d.items()}} for n, d in g.nodes(data=True)],
        "edges": [
            {"u": u, "v": v, "key": k, **{a: _jsonable(b) for a, b in d.items()}}
            for u, v, k, d in g.edges(keys=True, data=True)
        ],
        "diagnostics": result.diagnostics.model_dump(mode="json"),
    }


def write_json(result: TopologyResult, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_dict(result), indent=2, ensure_ascii=False), encoding="utf-8")


def write_graphml(result: TopologyResult, path: str | Path) -> None:
    """GraphML only holds scalar attributes: lists become JSON strings, None is dropped.

    Edge ``source`` and ``provenance`` are preserved verbatim so an inferred edge can never
    be mistaken for an IFC edge in downstream tools.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    flat = nx.MultiGraph(**{k: str(v) for k, v in result.graph.graph.items()})
    for n, d in result.graph.nodes(data=True):
        flat.add_node(n, **_flatten(d))
    for u, v, k, d in result.graph.edges(keys=True, data=True):
        flat.add_edge(u, v, key=k, **_flatten(d))
    nx.write_graphml(flat, str(path))


def _flatten(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if v is None:
            continue
        if isinstance(v, (list, tuple, dict)):
            out[k] = json.dumps(v)
        elif isinstance(v, bool | int | float | str):
            out[k] = v
        else:
            out[k] = str(v)
    return out
