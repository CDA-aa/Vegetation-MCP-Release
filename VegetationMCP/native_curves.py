"""Structural edits of existing native control-point splines. Scalar edits stay upstream."""

import math
from copy import deepcopy
from pathlib import Path
from typing import Literal

from dcc_mcp_speedtree.graph import SpeedTreeGraph
from pydantic import BaseModel, ConfigDict, Field


class Insert(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    op: Literal["insert"]
    x: float = Field(gt=0, lt=1)
    y: float


class Remove(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    op: Literal["remove"]
    index: int = Field(ge=2)


def _locate(graph, node_id, name, spline_index):
    props = [
        p
        for g in graph.root.findall("Generators/*")
        if g.findtext("GUID") == node_id
        for p in g.findall("Properties/SplineProperty")
        if p.findtext("Name") == name
    ]
    if len(props) != 1:
        raise ValueError("Expected one named SplineProperty on this generator")
    groups = props[0].findall("CompoundParentSpline")
    if len(groups) != 1:
        raise ValueError("Only compound parent curves are supported")
    splines = groups[0].findall("Spline")
    if len(splines) != int(groups[0].get("Count", "-1")) or not 1 <= spline_index <= len(splines):
        raise ValueError("Invalid spline index or count (1-based)")
    spline = splines[spline_index - 1]
    if spline.attrib != {"DrawMode": "false"}:
        raise ValueError("Expected a control-point curve with DrawMode=false")
    return spline, len(splines)


def _read(spline):
    fields = ["X", "Y", "TangentX", "TangentY", "Length"]
    points = []
    for i, p in enumerate(spline, 1):
        if (
            p.tag != "ControlPoint"
            or p.attrib
            or [c.tag for c in p] != fields
            or any(c.attrib or len(c) for c in p)
        ):
            raise ValueError("Unsupported control point structure")
        v = {k: float(p.findtext(k)) for k in fields}
        if not all(math.isfinite(x) for x in v.values()):
            raise ValueError("Non-finite control point")
        if points and v["X"] - points[-1]["X"] < 1e-6:
            raise ValueError("Points must be increasing and distinct")
        points.append(dict(index=i, **v))
    if len(points) < 2 or points[0]["X"] != 0 or points[-1]["X"] != 1:
        raise ValueError("Expected fixed endpoints X=0 and X=1")
    return points


def _load(source):
    source = Path(source).resolve(strict=True)
    if source.suffix.lower() != ".spm":
        raise ValueError("Expected an SPM file")
    return SpeedTreeGraph.load(source)


def inspect_curve(source, node_id, name, spline_index=1):
    graph = _load(source)
    curve, count = _locate(graph, node_id, name, spline_index)
    return dict(
        source_hash=graph.source_hash,
        node_id=node_id,
        property_name=name,
        spline_index=spline_index,
        spline_count=count,
        points=_read(curve),
    )


def _change(curve, op):
    old = _read(curve)
    if isinstance(op, Remove):
        if not 1 < op.index < len(old):
            raise ValueError("Remove only interior points (1-based)")
        del curve[op.index - 1]
    elif isinstance(op, Insert):
        i = next(i for i, p in enumerate(old) if p["X"] >= op.x)
        if min(op.x - old[i - 1]["X"], old[i]["X"] - op.x) < 1e-6 or abs(op.y) > 1e6:
            raise ValueError("Duplicate or too close X, or extreme Y")
        new = deepcopy(curve[i])
        for field in new:
            field.text = {"X": str(op.x), "Y": str(op.y)}.get(field.tag, "0")
        curve.insert(i, new)
    else:
        raise ValueError("Expected insert or remove")
    return _read(curve)


def edit(source, output, node_id, name, spline_index, expected_hash, actions):
    graph = _load(source)
    if graph.source_hash != expected_hash:
        raise ValueError("Stale project. Inspect the current file before editing.")
    dest = Path(output)
    if (
        dest.is_symlink()
        or dest.exists()
        or dest.resolve().parent != graph.source.parent
        or dest.suffix.lower() != ".spm"
        or ":" in dest.name
    ):
        raise ValueError("Choose an unused sibling SPM path to preserve relative maps")
    if not 1 <= len(actions) <= 32:
        raise ValueError("Provide 1 to 32 operations")
    curve, _ = _locate(graph, node_id, name, spline_index)
    before = _read(curve)
    for action in actions:
        after = _change(curve, action)
    saved = graph.save(dest)
    result = inspect_curve(dest, node_id, name, spline_index)
    if result["points"] != after or result["source_hash"] != saved["sha256"]:
        raise ValueError("Curve readback failed")
    return dict(
        project=str(dest),
        input_hash=expected_hash,
        before=before,
        readback=result,
        requires_modeler_export=True,
        live_document_modified=False,
    )
