"""The viewport a project opens with, and where the Modeler placed its nodes.

A project saved by the Modeler (and the Blank template) keeps its viewport in the
`Window` element: the perspective camera, background, overlays and the scene light.
`set_view` rewrites those so the next Modeler that opens the file shows the tree
from a chosen angle. `node_positions` reads back the start point of every node the
Modeler generated, which only a Modeler-saved file contains (verified with 10.2.0).
"""

from __future__ import annotations

import math
import re

from .graph import GraphError

VIEW_FIELDS = {
    "azimuth",
    "elevation",
    "distance",
    "target",
    "background",
    "overlays",
    "ambient",
    "sun",
    "projection",
}
_CAMERA = "Window/Extra/Projection_Upper_Right/Camera"
_OVERLAYS = (
    "Viewport:Show overlay",
    "Viewport:Show labels",
    "Viewport:Show light",
    "Viewport:Show height",
    "Viewport:Show axis indicator",
    "Viewport:Show ground",
    "Viewport:Show grid",
)
# Window/Extra/Current_Projection: which viewport the Modeler shows (observed, 10.2.0).
# The orthographic ones fit the tree themselves; front looks along +Y (screen right = +X),
# side looks along -X (screen right = +Y).
_PROJECTIONS = {"top": "0", "front": "1", "perspective": "2", "side": "3"}
_SKY, _COLOR = "0", "1"  # Viewport:Background:Style
# DrawFlags bit that draws the grey ground-shadow disc under the tree (observed).
_GROUND_DISC = 1 << 9
_POSITION = re.compile(r"_node_\(X:([-\d.e+]+), Y:([-\d.e+]+), Z:([-\d.e+]+)\)$")


def _number(op, field, default, low, high):
    value = op.get(field, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GraphError(f"{field} must be a number")
    if not low <= value <= high:
        raise GraphError(f"{field} must be within {low}..{high}")
    return float(value)


def _set_properties(element, values):
    found = set()
    for prop in element.iter("Property"):
        name = prop.findtext("Name")
        if name in values:
            value = prop.find("Value")
            if value is None:
                raise GraphError(f"Property {name} has no Value")
            value.text = values[name]
            found.add(name)
    missing = sorted(set(values) - found)
    if missing:
        raise GraphError(f"Project has no viewport property {missing[0]}")


def _argb(color):
    if (
        not isinstance(color, list)
        or len(color) != 3
        or not all(
            isinstance(c, (int, float)) and not isinstance(c, bool) and 0 <= c <= 1 for c in color
        )
    ):
        raise GraphError("background must be 'sky' or [r, g, b] within 0..1")
    return "ff" + "".join(f"{round(c * 255):02x}" for c in color)


def set_view(graph, op):
    """Aim the perspective camera at `target` from compass `azimuth` (degrees, 0 = +X,
    90 = +Y), `elevation` degrees above the horizon, `distance` scene units away."""
    camera = graph.root.find(_CAMERA)
    window = graph.root.find("Window")
    if camera is None or window is None:
        raise GraphError("Project has no saved viewport; save it from the Modeler first")
    azimuth = _number(op, "azimuth", 270.0, -360.0, 720.0)
    elevation = _number(op, "elevation", 5.0, -89.0, 89.0)
    distance = _number(op, "distance", 40.0, 0.1, 100000.0)
    target = op.get("target", [0.0, 0.0, 8.0])
    if (
        not isinstance(target, list)
        or len(target) != 3
        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in target)
    ):
        raise GraphError("target must be [x, y, z]")

    a, e = math.radians(azimuth), math.radians(elevation)
    back = (math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e))
    right = (-math.sin(a), math.cos(a), 0.0)
    up = (
        back[1] * right[2] - back[2] * right[1],
        back[2] * right[0] - back[0] * right[2],
        back[0] * right[1] - back[1] * right[0],
    )
    eye = [target[i] + distance * back[i] for i in range(3)]
    values = {f"m_vecPivot_{i}": target[i] for i in range(3)}
    values.update({f"m_vecCameraToPivot_{i}": distance * back[i] for i in range(3)})
    for row, vector in enumerate((right, up, back, eye)):
        for column in range(3):
            values[f"Special_Camera_Attributes/transform_{row}_{column}"] = vector[column]
    for key, value in values.items():
        element = camera.find(key)
        if element is None:
            raise GraphError(f"Saved camera has no {key}")
        element.text = f"{value:.7g}"
    shown = op.get("projection", "perspective")
    if shown not in _PROJECTIONS:
        raise GraphError("projection must be perspective, front, side or top")
    projection = window.find("Extra/Current_Projection")
    if projection is not None:
        projection.text = _PROJECTIONS[shown]

    viewport = {}
    if "background" in op:
        background = op["background"]
        if background == "sky":
            viewport["Viewport:Background:Style"] = _SKY
        else:
            viewport["Viewport:Background:Style"] = _COLOR
            viewport["Viewport:Background:Color"] = _argb(background)
    if "overlays" in op:
        if not isinstance(op["overlays"], bool):
            raise GraphError("overlays must be true or false")
        for name in _OVERLAYS:
            on = op["overlays"]
            viewport[name] = ("1" if on else "0") if name.endswith("labels") else str(on).lower()
        flags = graph.root.find("DrawFlags8/DrawFlags")
        if flags is not None and (flags.text or "").strip().isdigit():
            value = int(flags.text)
            flags.text = str(value | _GROUND_DISC if on else value & ~_GROUND_DISC)
        fan = graph.root.find("Fan/Hidden")  # the wind fan's viewport icon
        if fan is not None:
            fan.text = str(not on).lower()
    if viewport:
        _set_properties(window.find("Properties"), viewport)

    lighting = {}
    if "ambient" in op:
        lighting["Environment:Ambient:Intensity"] = str(_number(op, "ambient", 0, 0, 10))
    if "sun" in op:
        lighting["Environment:Directional:Intensity"] = str(_number(op, "sun", 0, 0, 10))
    if lighting:
        light = graph.root.find("Light")
        if light is None:
            raise GraphError("Project has no scene light")
        _set_properties(light, lighting)
    return {
        "op": "set_view",
        "eye": [round(v, 4) for v in eye],
        "target": [float(v) for v in target],
        "projection": shown,
    }


def node_positions(graph):
    """Per generator: how many nodes the Modeler generated and where they start."""
    names = {g.findtext("GUID"): g.findtext("Name") for g in graph._generators()}
    found = {}
    nodes = graph.root.find("Nodes")
    for node in [] if nodes is None else nodes:
        match = _POSITION.search(node.findtext("Name") or "")
        generator = node.findtext("GeneratorGUID")
        if match is None or generator not in names:
            continue
        entry = found.setdefault(
            generator,
            {"id": generator, "name": names[generator], "type": node.get("Type"), "positions": []},
        )
        entry["positions"].append([float(v) for v in match.groups()])
    result = []
    for entry in found.values():
        points = entry.pop("positions")
        entry["count"] = len(points)
        entry["min"] = [round(min(p[i] for p in points), 3) for i in range(3)]
        entry["max"] = [round(max(p[i] for p in points), 3) for i in range(3)]
        entry["positions"] = [[round(v, 3) for v in p] for p in points[:16]]
        result.append(entry)
    return result


OPERATIONS = {"set_view": (set_view, VIEW_FIELDS)}


def capture_projects(raw):
    """Two copies of a project (gzip bytes) for comparing with a front/side drawing:
    the front orthographic view, and the side. The side orthographic view frames the
    tree too low and cuts its foot, so when the trunk is hand-drawn the side copy turns
    the trunk's control points -90 degrees about its vertical axis instead (every
    other drawn spine is relative to its parent, so the whole tree turns) and uses
    the front view again. Returns [(label, bytes, how)], plus the viewport background
    colour as (r, g, b) when it is a solid colour."""
    import base64
    import gzip
    import struct
    import xml.etree.ElementTree as ET

    from .graph import SpeedTreeGraph

    def load():
        return SpeedTreeGraph(ET.fromstring(gzip.decompress(raw)))

    def dump(graph):
        return gzip.compress(ET.tostring(graph.root))

    front = load()
    set_view(front, {"op": "set_view", "projection": "front", "azimuth": 270, "elevation": 0})
    side = load()
    how = "side orthographic view"
    tree = next((g.findtext("GUID") for g in side._generators() if g.get("Type") == "Tree"), None)
    children = [
        link.findtext("TargetGUID") for link in side._links() if link.findtext("SourceGUID") == tree
    ]
    nodes = side.root.find("Nodes")
    turned = False
    for child in children:
        mine = [n for n in ([] if nodes is None else nodes) if n.findtext("GeneratorGUID") == child]
        block = mine[0].find("Extra/HandDrawn") if len(mine) == 1 else None
        text = None if block is None else block.findtext("TransformedControlPoints")
        if not text:
            continue
        data = base64.b64decode(text)
        values = struct.unpack(f"<{len(data) // 4}f", data)
        turned_values = []
        for i in range(0, len(values) - 2, 3):
            x, y, z = values[i : i + 3]
            turned_values += [y, -x, z]  # -90 degrees about local z
        block.find("TransformedControlPoints").text = base64.b64encode(
            struct.pack(f"<{len(turned_values)}f", *turned_values)
        ).decode()
        turned = True
        break
    if turned:
        set_view(side, {"op": "set_view", "projection": "front", "azimuth": 270, "elevation": 0})
        how = "trunk turned -90 degrees, front orthographic view"
    else:
        set_view(side, {"op": "set_view", "projection": "side", "azimuth": 0, "elevation": 0})
    background = None
    values = {p.findtext("Name"): p.findtext("Value") for p in front.root.iter("Property")}
    if values.get("Viewport:Background:Style") == _COLOR:
        argb = values.get("Viewport:Background:Color") or ""
        if len(argb) == 8:
            background = tuple(int(argb[i : i + 2], 16) for i in (2, 4, 6))
    return [
        ("front", dump(front), "front orthographic view"),
        ("side", dump(side), how),
    ], background
