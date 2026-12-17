"""Materials and curves of the observed SPM format.

A material is written in its shortest form; the Modeler fills in every other
setting with its defaults when it loads the project (verified with 10.2.0).
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .graph import GraphError

# Operation field -> Map name inside Material_v8.
TEXTURE_FIELDS = {
    "color_texture": "Color",
    "opacity_texture": "Opacity",
    "normal_texture": "Normal",
    "gloss_texture": "Gloss",
    "specular_texture": "Specular",
    "metallic_texture": "Metallic",
    "subsurface_texture": "SubsurfaceColor",
    "subsurface_amount_texture": "SubsurfaceAmount",
    "ao_texture": "AO",
    "height_texture": "Height",
}
TEXTURE_SUFFIXES = {".png", ".tga", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".bmp", ".psd"}
MATERIAL_FIELDS = {"name", "color", "two_sided", *TEXTURE_FIELDS}
# Where each generator type keeps its material slots, in order of preference.
_SLOT = re.compile(r"(.+):(\d+):Material")
_SLOT_GROUPS = ("Materials:Branch", "Leaves:Type", "Material:Frond")
MAX_CURVE_POINTS = 64
# Generator mesh value meaning "the material's own mesh" (a flat card when it has none).
MATERIAL_MESH = -10


def _assets(graph, create=False):
    assets = graph.root.find("Assets")
    if assets is None:
        if not create:
            return None
        assets = ET.Element("Assets")
        generators = graph.root.find("Generators")
        graph.root.insert(list(graph.root).index(generators), assets)
    return assets


def _numbered(element):
    return (element.get("ID") or "").lstrip("-").isdigit()


def materials(graph):
    assets = _assets(graph)
    return [] if assets is None else [m for m in assets.findall("Material_v8") if _numbered(m)]


def describe(graph):
    """Materials and meshes a generator can reference by ID."""
    assets = _assets(graph)
    if assets is None:
        return {"materials": [], "meshes": []}
    return {
        "materials": [
            {
                "id": int(m.get("ID")),
                "name": m.get("Name"),
                "two_sided": m.findtext("TwoSided") == "true",
                "set_member_ids": [int(e.findtext("ID")) for e in m.findall("Members/Member")],
                "mesh_ids": sorted(
                    {
                        int(i)
                        for i in [
                            m.findtext("CutoutMeshID"),
                            *(
                                e.get("ID")
                                for e in m.findall("SupplementalCutoutMeshIDs/CutoutMesh")
                            ),
                        ]
                        if i and i.isdigit()
                    }
                ),
                "textures": {
                    entry.get("Name"): entry.findtext("TexFilename")
                    for entry in m.findall("Map")
                    if (entry.findtext("TexFilename") or "").strip()
                },
            }
            for m in materials(graph)
        ],
        "meshes": [
            {"id": int(m.get("ID")), "name": m.get("Name")}
            for m in assets.findall("Mesh")
            if _numbered(m)
        ],
    }


def _texture(graph, value):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise GraphError("Texture path must be a nonempty string")
    path = Path(value).expanduser()
    if not path.is_absolute():
        if graph.source is None:
            raise GraphError("Relative texture paths need a source project")
        path = graph.source.parent / path
    path = path.resolve()
    if path.suffix.lower() not in TEXTURE_SUFFIXES:
        raise GraphError(f"Unsupported texture type: {path.suffix or path.name}")
    if not path.is_file():
        raise GraphError(f"Texture not found: {value}")
    return path.as_posix()


def add_material(graph, op):
    name = op.get("name")
    _checked_name(graph, name, "Material", "Material_v8")
    if type(op.get("two_sided", False)) is not bool:
        raise GraphError("two_sided must be boolean")
    color = op.get("color")
    if color is not None and (
        not isinstance(color, list)
        or len(color) != 3
        or any(type(c) not in (int, float) or not 0 <= c <= 1 for c in color)
    ):
        raise GraphError("color must be three numbers between 0 and 1")
    assets = _assets(graph, create=True)
    identity = _next_id(assets)
    material = ET.Element("Material_v8", ID=str(identity), Name=name)
    ET.SubElement(material, "TwoSided").text = str(op.get("two_sided", False)).lower()
    for field, map_name in TEXTURE_FIELDS.items():
        texture = _texture(graph, op[field]) if field in op else None
        tint = color if map_name == "Color" else None
        if texture is None and tint is None:
            continue
        entry = ET.SubElement(material, "Map", Name=map_name)
        if tint is not None:
            for axis, value in zip("XYZ", tint):
                ET.SubElement(entry, "Color" + axis).text = repr(float(value))
        if texture is not None:
            ET.SubElement(entry, "TexFilename").text = texture
            ET.SubElement(entry, "TexEnabled").text = "true"
    existing = [i for i, e in enumerate(assets) if e.tag == "Material_v8"]
    assets.insert(existing[-1] + 1 if existing else 0, material)
    return {"op": "add_material", "material_id": identity, "name": name}


def _material_id(graph, reference):
    known = {int(m.get("ID")): m.get("Name") for m in materials(graph)}
    if type(reference) is int:
        if reference not in known:
            raise GraphError(f"Unknown material ID: {reference}")
        return reference
    matches = [i for i, name in known.items() if name == reference]
    if len(matches) != 1:
        raise GraphError(f"Unknown or ambiguous material: {reference}")
    return matches[0]


def set_material(graph, op):
    node = graph._node(op["node_id"])
    slot = op.get("slot", 0)
    if type(slot) is not int or slot < 0:
        raise GraphError("slot must be a non-negative integer")
    identity = _material_id(graph, op["material"])
    slots = {}
    for prop in node.findall("Properties/Property"):
        match = _SLOT.fullmatch(prop.findtext("Name") or "")
        if match and int(match.group(2)) == slot:
            slots[match.group(1)] = prop
    group = op.get("group")
    if group is None:
        group = next((g for g in _SLOT_GROUPS if g in slots), None)
        if group is None and len(slots) == 1:
            group = next(iter(slots))
    if group not in slots:
        raise GraphError(
            f"No material slot {slot} on this generator"
            + (f"; available groups: {sorted(slots)}" if slots else "")
        )
    value = slots[group].find("Value")
    if value is None:
        raise GraphError("Material slot has no value")
    value.text = str(identity)
    _, mesh = _slot_value(node, slot, "Mesh")
    if mesh is not None and (mesh.text or "").strip().isdigit():
        _attach_mesh(graph, identity, int(mesh.text))
        if _is_set(graph, identity):
            mesh.text = str(MATERIAL_MESH)
    return {
        "op": "set_material",
        "node_id": op["node_id"],
        "material_id": identity,
        "property": f"{group}:{slot}:Material",
    }


def set_curve(graph, op):
    """Replace every control point of an existing curve."""
    component = op.get("component", "ProfileSpline")
    if not isinstance(component, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z_0-9]*(?:/[A-Za-z_][A-Za-z_0-9]*)*", component
    ):
        raise GraphError("Invalid curve component path")
    props = [
        p
        for p in graph._node(op["node_id"]).findall("Properties/*")
        if p.findtext("Name") == op["name"]
    ]
    if len(props) != 1:
        raise GraphError(f"Unknown or ambiguous property: {op['name']}")
    curves = props[0].findall(component)
    if len(curves) != 1 or any(child.tag != "ControlPoint" for child in curves[0]):
        raise GraphError(f"{op['name']} has no curve at {component}")
    points = op["points"]
    if not isinstance(points, list) or not 2 <= len(points) <= MAX_CURVE_POINTS:
        raise GraphError(f"Provide 2..{MAX_CURVE_POINTS} curve points")
    previous = -math.inf
    cleaned = []
    for point in points:
        if (
            not isinstance(point, list)
            or len(point) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in point)
        ):
            raise GraphError("Each curve point must be [x, y] with finite numbers")
        x, y = float(point[0]), float(point[1])
        if not 0 <= x <= 1 or x <= previous:
            raise GraphError("Curve x values must increase from 0 to 1")
        previous = x
        cleaned.append((x, y))
    curve = curves[0]
    for child in list(curve):
        curve.remove(child)
    for x, y in cleaned:
        point = ET.SubElement(curve, "ControlPoint")
        for tag, value in (("X", x), ("Y", y), ("TangentX", 1), ("TangentY", 0), ("Length", 0)):
            ET.SubElement(point, tag).text = repr(value) if isinstance(value, float) else str(value)
    return {"op": "set_curve", "node_id": op["node_id"], "name": op["name"], "points": len(cleaned)}


def _checked_name(graph, name, kind, tag):
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise GraphError(f"{kind} name must contain 1..200 characters")
    if any(ord(c) < 32 for c in name):
        raise GraphError(f"Control characters are not allowed in {kind.lower()} names")
    assets = _assets(graph)
    if assets is not None and any(e.get("Name") == name for e in assets.findall(tag)):
        raise GraphError(f"{kind} already exists: {name}")


def _next_id(assets):
    return max([0, *(int(e.get("ID")) for e in assets if _numbered(e))]) + 1


def _material(graph, identity):
    return next(m for m in materials(graph) if int(m.get("ID")) == identity)


def _is_set(graph, material_id):
    return _material(graph, material_id).findtext("IsGroup") == "true"


def _attach_mesh(graph, material_id, mesh_id, primary=False):
    """Give a material a mesh; generators only accept their material's meshes.

    A generator whose material is a set cannot name a mesh itself: it draws each
    member's primary mesh, so the mesh becomes that for every member.
    """
    material = _material(graph, material_id)
    if material.findtext("IsGroup") == "true":
        for member in material.findall("Members/Member"):
            _attach_mesh(graph, int(member.findtext("ID")), mesh_id, primary=True)
        return
    if primary:
        field = material.find("CutoutMeshID")
        if field is None:
            field = ET.SubElement(material, "CutoutMeshID")
        field.text = str(mesh_id)
        return
    if material.findtext("CutoutMeshID") == str(mesh_id):
        return
    listed = material.find("SupplementalCutoutMeshIDs")
    if listed is None:
        listed = ET.SubElement(material, "SupplementalCutoutMeshIDs", Count="0")
    if not any(entry.get("ID") == str(mesh_id) for entry in listed.findall("CutoutMesh")):
        ET.SubElement(listed, "CutoutMesh", ID=str(mesh_id))
    listed.set("Count", str(len(listed.findall("CutoutMesh"))))


def _slot_value(node, slot, suffix):
    """Value element of ``<group>:<slot>:<suffix>`` for the first group that has it."""
    for prop in node.findall("Properties/Property"):
        match = re.fullmatch(rf"(.+):(\d+):{suffix}", prop.findtext("Name") or "")
        if match and int(match.group(2)) == slot and prop.find("Value") is not None:
            return match.group(1), prop.find("Value")
    return None, None


def add_material_set(graph, op):
    """A material that picks one of its members per leaf or branch, by weight."""
    name = op.get("name")
    _checked_name(graph, name, "Material", "Material_v8")
    members = op.get("members")
    if not isinstance(members, list) or not 2 <= len(members) <= 16:
        raise GraphError("A material set needs 2..16 members")
    resolved = []
    for member in members:
        if isinstance(member, dict):
            if set(member) - {"material", "weight"} or "material" not in member:
                raise GraphError("Set members take material and an optional weight")
            reference, weight = member["material"], member.get("weight", 1)
        else:
            reference, weight = member, 1
        if type(weight) not in (int, float) or not 0 < weight <= 1000:
            raise GraphError("Member weight must be a positive number")
        identity = _material_id(graph, reference)
        if _material(graph, identity).findtext("IsGroup") == "true":
            raise GraphError("A material set cannot contain another set")
        if identity in [i for i, _ in resolved]:
            raise GraphError("A material appears twice in the set")
        resolved.append((identity, weight))
    assets = _assets(graph, create=True)
    identity = _next_id(assets)
    group = ET.Element("Material_v8", ID=str(identity), Name=name)
    ET.SubElement(group, "IsGroup").text = "true"
    ET.SubElement(group, "OverrideSeason").text = "false"
    listed = ET.SubElement(group, "Members")
    for member_id, weight in resolved:
        entry = ET.SubElement(listed, "Member")
        ET.SubElement(entry, "ID").text = str(member_id)
        ET.SubElement(entry, "Weight").text = repr(float(weight))
    existing = [i for i, e in enumerate(assets) if e.tag == "Material_v8"]
    assets.insert(existing[-1] + 1, group)
    return {
        "op": "add_material_set",
        "material_id": identity,
        "name": name,
        "member_ids": [i for i, _ in resolved],
    }


def add_mesh(graph, op):
    """Embed an OBJ file as a mesh asset that leaf and frond generators can use."""
    from . import graph_meshes

    name = op.get("name")
    _checked_name(graph, name, "Mesh", "Mesh")
    value = op.get("path")
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise GraphError("Mesh path must be a nonempty string")
    path = Path(value).expanduser()
    if not path.is_absolute():
        if graph.source is None:
            raise GraphError("Relative mesh paths need a source project")
        path = graph.source.parent / path
    path = path.resolve()
    if path.suffix.lower() != ".obj" or not path.is_file():
        raise GraphError(f"Mesh must be an existing OBJ file: {value}")
    vertices, polygons = graph_meshes.read_obj(path)
    assets = _assets(graph, create=True)
    identity = _next_id(assets)
    mesh, triangles = graph_meshes.build(identity, name, vertices, polygons)
    existing = [i for i, e in enumerate(assets) if e.tag in ("Material_v8", "Mesh")]
    assets.insert(existing[-1] + 1 if existing else 0, mesh)
    return {
        "op": "add_mesh",
        "mesh_id": identity,
        "name": name,
        "vertices": len(vertices),
        "triangles": triangles,
    }


def set_mesh(graph, op):
    node = graph._node(op["node_id"])
    slot = op.get("slot", 0)
    if type(slot) is not int or slot < 0:
        raise GraphError("slot must be a non-negative integer")
    assets = _assets(graph)
    known = (
        {}
        if assets is None
        else {int(m.get("ID")): m.get("Name") for m in assets.findall("Mesh") if _numbered(m)}
    )
    reference = op["mesh"]
    if type(reference) is int:
        # Negative values select the Modeler's built-in shapes (-10 is the default card).
        if reference >= 0 and reference not in known:
            raise GraphError(f"Unknown mesh ID: {reference}")
        identity = reference
    else:
        matches = [i for i, name in known.items() if name == reference]
        if len(matches) != 1:
            raise GraphError(f"Unknown or ambiguous mesh: {reference}")
        identity = matches[0]
    group, value = _slot_value(node, slot, "Mesh")
    if value is None:
        raise GraphError(f"No mesh slot {slot} on this generator")
    value.text = str(identity)
    _, material = _slot_value(node, slot, "Material")
    attached = None
    if identity >= 0 and material is not None:
        attached = int(material.text)
        if attached not in {int(m.get("ID")) for m in materials(graph)}:
            raise GraphError("Assign a material to this slot before choosing its mesh")
        _attach_mesh(graph, attached, identity)
        if _is_set(graph, attached):
            value.text = str(MATERIAL_MESH)
    return {
        "op": "set_mesh",
        "node_id": op["node_id"],
        "mesh_id": identity,
        "property": f"{group}:{slot}:Mesh",
        "attached_to_material_id": attached,
    }


OPERATIONS = {
    "add_material": (add_material, MATERIAL_FIELDS),
    "set_material": (set_material, {"node_id", "material", "slot", "group"}),
    "add_material_set": (add_material_set, {"name", "members"}),
    "add_mesh": (add_mesh, {"name", "path"}),
    "set_mesh": (set_mesh, {"node_id", "mesh", "slot"}),
    "set_curve": (set_curve, {"node_id", "name", "component", "points"}),
}
