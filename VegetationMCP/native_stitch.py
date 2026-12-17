"""Native straight extension for a Z-up scan in a mesh-graft project.

The installed 10.2 photogrammetry example supplies a valid wrap stitch and
its native instance tables. Only the source trunk material/mesh are kept.
The scanned OBJ and requested heights are metres; Modeler values are feet.
"""

import base64
import copy
import hashlib
import os
from pathlib import Path
import re
import struct
import uuid
import xml.etree.ElementTree as ET

import numpy as np
from dcc_mcp_speedtree.graph import SpeedTreeGraph

import mesh

FT = 0.3048


def _guid():
    return base64.b64encode(uuid.uuid4().bytes).decode("ascii")


def _put(node, field, value):
    child = node.find(field)
    if child is None:
        raise ValueError(f"Unsupported native template: missing {field}")
    child.text = str(value)


def _one(items, kind):
    items = list(items)
    if len(items) != 1:
        raise ValueError(f"Expected one {kind}, found {len(items)}")
    return items[0]


def _props(generator):
    return {p.findtext("Name"): p for p in generator.find("Properties")}


def _configure(generator, changes):
    props = _props(generator)
    for p in props.values():
        if p.find("Variance") is not None:
            _put(p, "Variance", 0)
    for key, value in changes.items():
        if key not in props:
            raise ValueError(f"Unsupported native template property: {key}")
        _put(props[key], "Value", value)


def _section(scan, base_m):
    """Fit a horizontal section from triangle crossings (independent of UV splits)."""
    p = scan.pos[scan.idx]
    q = np.roll(p, -1, axis=1)
    crossing = (p[:, :, 2] < base_m) & (q[:, :, 2] >= base_m)
    a, b = p[crossing], q[crossing]
    if len(a) < 3:
        raise ValueError("Choose a height inside a tubular section of the scan")
    t = (base_m - a[:, 2]) / (b[:, 2] - a[:, 2])
    xy = (a + (b - a) * t[:, None])[:, :2]
    matrix = np.column_stack([2 * xy, np.ones(len(xy))])
    circle, _, rank, _ = np.linalg.lstsq(matrix, (xy ** 2).sum(1), rcond=None)
    center = circle[:2]
    radii = np.linalg.norm(xy - center, axis=1)
    radius = float(np.median(radii))
    theta = np.sort(np.arctan2(*(xy - center).T[::-1]))
    gap = np.diff(np.r_[theta, theta[0] + np.pi * 2]).max()
    if (rank < 3 or radius <= 1e-5 or gap >= np.pi
            or radii.min() < radius * 0.5 or radii.max() > radius * 1.8):
        raise ValueError("Choose an intact, approximately circular section of one upright shaft")
    return center, radius


def _embed(asset, scan):
    # Mesh generator's local axes follow the original graft adapter.
    pad = (-len(scan.pos)) % 3
    v = np.zeros((len(scan.pos) + pad, 37), dtype="<f4")
    for start, data in [(0, scan.pos), (3, scan.nor)]:
        v[:len(data), start:start+3] = data[:, [1, 0, 2]] * [-1., 1., 1.]
    v[:len(scan.pos), 12:14] = v[:len(scan.pos), 19:21] = scan.uv
    if pad:
        v[-pad:] = v[-pad - 1]
    tangent = np.cross(v[:, 3:6], [0., 0., 1.])
    tangent[np.linalg.norm(tangent, axis=1) < 1e-4] = [1., 0., 0.]
    v[:, 9:12] = mesh.unit(tangent)
    v[:, 6:9] = np.cross(v[:, 3:6], v[:, 9:12])
    v[:, 16:19] = 1
    for e in list(asset):
        if e.tag.startswith(("EmbeddedData", "Lod_")):
            asset.remove(e)
    _put(asset, "Embedded", "true")
    asset.find("Filename").text = None
    bounds = np.array([v[:, :3].min(0), v[:, :3].max(0)], dtype="<f4")
    d = ET.SubElement(asset, "EmbeddedData_v7", NumVertices=str(len(v)),
                      NumIndices=str(scan.idx.size), NumQuadIndices="0",
                      NumAnchors="0", NumLayers="0")
    for tag, data in (("Vertices", v), ("Indices", scan.idx.astype("<i4")),
                      ("QuadIndices", None), ("Extents", bounds), ("OrigExtents", bounds)):
        ET.SubElement(d, tag).text = None if data is None else base64.b64encode(data).decode()
    ET.SubElement(d, "OrigScale").text = "1"
    ET.SubElement(d, "Anchors")


def _templates():
    executable = Path(os.environ["DCC_MCP_SPEEDTREE_EXECUTABLE"]).resolve(strict=True)
    example = executable.parents[1] / "samples/Learning/Photogrammetry/Oak_Photogrammetry/Stitch.spm"
    root = SpeedTreeGraph.load(example).root
    by_id = {g.findtext("GUID"): g for g in root.find("Generators")}
    parent = {e.findtext("TargetGUID"): e for e in root.find("Links")}
    wrap = _one((g for g in by_id.values() if g.get("Type") == "Stitch"
                 and _props(g)["Settings:Style"].findtext("Value") == "0"), "wrap stitch")
    branch = _one((by_id[t] for t, e in parent.items()
                   if e.findtext("SourceGUID") == wrap.findtext("GUID")
                   and by_id[t].get("Type") == "Branch"), "stitch child branch")
    pair = [(g, parent[g.findtext("GUID")]) for g in (wrap, branch)]
    mesh_id = pair[0][1].findtext("SourceGUID")
    instances = [_one((n for n in root.find("Nodes") if n.findtext("GeneratorGUID") == k),
                      "sample instance") for k in (mesh_id, wrap.findtext("GUID"), branch.findtext("GUID"))]
    return pair, instances


def _prepare(graph, scan):
    root = graph.root
    gen = root.find("Generators")
    trunk = _one((g for g in gen if g.get("Type") == "BranchMesh"
                  and g.findtext("Name") == "Trunk"), "Trunk mesh generator")
    tree = _one((g for g in gen if g.get("Type") == "Tree"), "Tree generator")
    removed = []
    for g in list(gen):
        if g in (tree, trunk):
            continue
        name = g.findtext("Name", "")
        if g.get("Type") != "BranchMesh" or not re.fullmatch(r"Boughs[1-4]|Fans", name):
            raise ValueError("Only flat mesh grafts are supported. Use the original Graft.spm.")
        removed.append(name)
        gen.remove(g)
    if not all(n.get("Type") == "Tree" for n in root.find("Nodes")):
        raise ValueError("Use an original Graft.spm without saved node edits")
    links = root.find("Links")
    for link in list(links):
        if link.findtext("TargetGUID") != trunk.findtext("GUID"):
            links.remove(link)
    if len(links) != 1 or links[0].findtext("SourceGUID") != tree.findtext("GUID"):
        raise ValueError("Expected a single Tree to Trunk link")
    assets = root.find("Assets")
    mat_id = _props(trunk)["Mesh:Material:0:Material"].findtext("Value")
    bark = _one((m for m in assets.findall("Material_v8") if m.get("ID") == mat_id), "bark material")
    original_mesh = _one((m for m in assets.findall("Mesh")
                          if m.get("ID") == bark.findtext("CutoutMeshID")), "scan mesh")
    material_id = max(int(m.get("ID")) for m in assets.findall("Material_v8")) + 1
    for m in list(assets):
        if m.tag in ("Material_v8", "Mesh") and m not in (bark, original_mesh):
            assets.remove(m)
    for ref in bark.iter("TexFilename"):
        if ref.text:
            tex = graph.source.parent / ref.text
            if str(tex).startswith(chr(92) * 2):
                raise ValueError("Use local texture files")
            ref.text = tex.resolve(strict=True).as_posix()
    _embed(original_mesh, scan)
    shaft = copy.deepcopy(bark)
    shaft.set("Name", "Shaft")
    shaft.set("ID", str(material_id))
    _put(shaft, "CutoutMeshID", -1)
    assets.append(shaft)
    _put(root, "SceneUnitScale", 6)
    _configure(trunk, {"Mesh:Scale": 1 / FT, "Mesh:Material:0:Mesh": -10})
    _put(trunk, "Extra/m_bHasDescendants", "true")
    return trunk, material_id, removed


def _attach(root, trunk, material_id, center, radius, base_m, top_m):
    pair, instances = _templates()
    seam, branch = [g for g, _ in pair]
    _configure(seam, {"Blend Region:Height": min(.55 * radius, (top_m-base_m)/4) / FT,
                      "Blend Region:Geometry:Minimum gap": .02,
                      "Blend Region:Geometry:Child shaping": .75})
    _configure(branch, {
        "Spine:Length:Absolute": (top_m-base_m) / FT, "Spine:Length:+ % of radius": 0,
        "Spine:Orientation:Start angle": .5, "Spine:Shape:Gravity": 0,
        "Spine:Shape:Twist": 0, "Spine:Noise:Late:Amount": 0,
        "Skin:Radius:Absolute": radius / FT, "Skin:Radius:+ % of parent": 0,
        "Displacement:Amount": 0, "Materials:Branch:0:Material": material_id,
        "Materials:Extension:0:Material": material_id, "Forces:Allow forces": "false",
        "Segments:Radial:Absolute": 18, "Segments:Radial: + Relative": 0,
        "Segments:Length:Absolute": 24, "Segments:Length: + Relative": 0,
        "Segments:Length:Optimization": 0,
    })
    _put(_props(branch)["Skin:Radius:Absolute"].find("ProfileSpline")[-1], "Y", .88)
    _put(branch, "Extra/m_bHasDescendants", "false")
    last = trunk
    for i, ((generator, link), name) in enumerate(zip(pair, ["Seam", "Extension"]), 2):
        _put(generator, "GUID", _guid())
        _put(generator, "Name", name)
        _put(generator, "Extra/m_nOrderValue", i)
        root.find("Generators").append(generator)
        _put(link, "GUID", _guid())
        _put(link, "SourceGUID", last.findtext("GUID"))
        _put(link, "TargetGUID", generator.findtext("GUID"))
        _put(link, "Name", last.findtext("Name") + "->" + name)
        root.find("Links").append(link)
        last = generator
    parent = _one(root.findall("Nodes/Node"), "tree instance")
    for n, g in zip(instances, [trunk, seam, branch]):
        _put(n, "GeneratorGUID", g.findtext("GUID"))
        _put(n, "ParentGUID", parent.findtext("GUID"))
        _put(n, "GUID", _guid())
        _put(n, "Name", g.findtext("Name") + "_node")
        root.find("Nodes").append(n)
        parent = n
    trunk_node, stitch_node, _ = instances
    for tag in ["Edits", "Indices"]:
        old = trunk_node.find("Extra/" + tag)
        if old is not None:
            trunk_node.find("Extra").remove(old)
    _put(stitch_node, "Extra/m_fGizmoOffset", base_m / FT)
    # In the default graft orientation the local stitch offsets are (-Y, X, Z).
    values = dict(anchor_x=-center[1] / FT, anchor_y=center[0] / FT, anchor_z=0,
                  anchor_axis_x=0, anchor_axis_y=0, anchor_axis_z=-1, anchor_angle=90)
    edits = stitch_node.find("Extra/Edits")
    for ix in stitch_node.find("Extra/Indices"):
        if ix.tag in values:
            packed = struct.unpack("<i", struct.pack("<f", values.pop(ix.tag)))[0]
            edits[int(ix.get("index"))].set("offset", str(packed))
    if values:
        raise ValueError("Missing stitch placement offsets in installed example")
    return branch.findtext("GUID"), seam.findtext("GUID")


def _frame(root, scan, top_m):
    # Files from the raw graft route may still have a metre camera. Leave
    # upper clearance for a crown, with the view centred on the shaft.
    bounds = root.find("Statistics/Bounds")
    if bounds is not None:
        for i, axis in enumerate("XYZ"):
            bounds.set("Min" + axis, str(scan.pos[:, i].min() / FT))
            bounds.set("Max" + axis, str((top_m if i == 2 else scan.pos[:, i].max()) / FT))
    camera = root.find("Window/Extra/Projection_Upper_Right/Camera")
    if camera is None or camera.find("Special_Camera_Attributes/transform_0_0") is None:
        return
    h = (top_m - scan.pos[:, 2].min()) / FT
    pivot = (0., 0., scan.pos[:, 2].min() / FT + .58 * h)
    offset = (0., -1.75 * h, 0.)
    transform = [(1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0),
                 (0, offset[1], pivot[2], 1)]
    for i in range(3):
        _put(camera, f"m_vecPivot_{i}", pivot[i])
        _put(camera, f"m_vecCameraToPivot_{i}", offset[i])
    for i, row in enumerate(transform):
        for j, value in enumerate(row):
            _put(camera, f"Special_Camera_Attributes/transform_{i}_{j}", value)
    _put(camera, "m_fLongestExtent", h)
    _put(camera, "m_fTranslationScale", h * .01)


def build(source: Path, trunk_obj: Path, output: Path, *, expected_hash: str,
          base_m: float, top_m: float) -> dict:
    """Extract a trunk-only copy and extend the native shaft, dropping the merged crown."""
    if output.exists() or output.is_symlink() or ":" in output.name:
        raise ValueError("Choose an unused local SPM output path")
    if source.suffix.lower() != ".spm" or output.suffix.lower() != ".spm":
        raise ValueError("Use SPM files")
    if not np.isfinite([base_m, top_m]).all():
        raise ValueError("Heights must be finite")
    graph = SpeedTreeGraph.load(source)
    if graph.source_hash != expected_hash:
        raise ValueError("Source changed. Inspect the saved graft again.")
    scan = mesh.read_obj(trunk_obj)
    if not max(0., scan.pos[:, 2].min()) < base_m < scan.pos[:, 2].max() < top_m:
        raise ValueError("Place the seam inside the scan and the shaft tip above it")
    center, radius = _section(scan, base_m)
    trunk, mat, removed = _prepare(graph, scan)
    parent_id, seam_id = _attach(graph.root, trunk, mat, center, radius, base_m, top_m)
    _put(graph.root, "Window/Name", output.name)
    _frame(graph.root, scan, top_m)
    result = graph.save(output)
    checked = SpeedTreeGraph.load(output)
    checked.validate()
    length_ft = (top_m-base_m) / FT
    if abs(float(checked.get_property(parent_id, "Spine:Length:Absolute")) - length_ft) > 1e-5:
        raise ValueError("Branch length readback failed")
    return dict(**result, parent_id=parent_id, stitch_id=seam_id,
                units="feet", metres_per_unit=FT, base_m=base_m, top_m=top_m,
                length_m=top_m-base_m, length_ft=length_ft, center_m=center.tolist(),
                radius_m=radius, obj_sha256=hashlib.sha256(trunk_obj.read_bytes()).hexdigest(),
                dropped_groups=removed, limitations=[
                    "Trunk-only copy. Merged crown removed. References original local bark maps.",
                    "Upright metre Z-up scan and default graft transform only.",
                    "Thumbnail and cached triangle count belong to the source until Modeler saves.",
                    "Wrap trims the scan at the seam. Re-export to verify actual geometry and UVs.",
                ])
