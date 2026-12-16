"""SpeedTree 10 stored Branch instances. Modeler export is the geometry authority."""

import math
import struct
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from dcc_mcp_speedtree.graph import SpeedTreeGraph
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROPS = {
    "start_angle": "Spine:Orientation:Start angle",
    "relative_length": "Spine:Length:+ % of parent",
    "gravity": "Spine:Shape:Gravity",
}


class BranchEdit(BaseModel):
    """Set offsets relative to the generator. Explicit zero removes that field."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    start_angle: float | None = Field(None, ge=-1, le=1)
    relative_length: float | None = Field(None, ge=-1, le=1)
    gravity: float | None = Field(None, ge=-1, le=1)
    pruned: bool | None = None

    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("Provide an offset or a prune state")
        return self


def _unpack(text):
    value = struct.unpack("<f", struct.pack("<i", int(text)))[0]
    if not math.isfinite(value):
        raise ValueError("Unexpected non-finite stored edit")
    return value


def _pack(value):
    return str(struct.unpack("<i", struct.pack("<f", value))[0])


def _tables(extra):
    a = extra.findall("Edits")
    b = extra.findall("Indices")
    if not a and not b:
        return None, None, {}
    if len(a) != 1 or len(b) != 1 or len(a[0]) != len(b[0]):
        raise ValueError("Unsupported node edit tables")
    edits, indices = a[0], b[0]
    if (
        edits.attrib
        or indices.attrib
        or any(e.tag != "Edit" or set(e.attrib) != {"offset"} or len(e) for e in edits)
    ):
        raise ValueError("Unsupported offset record")
    if sorted(int(i.get("index", "-1")) for i in indices) != list(range(len(edits))):
        raise ValueError("Non-unique or out-of-range offset index")
    refs = {}
    for i in indices:
        if i.tag == "derived" and i.get("which_name") in PROPS.values():
            name = i.get("which_name")
            if name in refs or set(i.attrib) != {"which_name", "index"} or len(i):
                raise ValueError("Unsupported derived offset record")
            refs[name] = i
    return edits, indices, refs


def _state(node):
    extra = node.find("Extra")
    if (
        extra is None
        or len(extra.findall("m_bDeleted")) != 1
        or extra.findtext("m_bDeleted") not in ("true", "false")
    ):
        raise ValueError("Missing node deletion flag")
    edits, _, refs = _tables(extra)
    offsets = {
        k: _unpack(edits[int(refs[v].get("index"))].get("offset"))
        for k, v in PROPS.items()
        if v in refs
    }
    return dict(pruned=extra.findtext("m_bDeleted") == "true", offsets=offsets)


def _modify(node, generator, change):
    extra = node.find("Extra")
    _state(node)
    if change.pruned is not None:
        extra.find("m_bDeleted").text = str(change.pruned).lower()
    for key, name in PROPS.items():
        val = getattr(change, key)
        if val is None:
            continue
        if sum(p.findtext("Name") == name for p in generator.findall("Properties/*")) != 1:
            raise ValueError(f"Missing or ambiguous generator property {name}")
        edits, indices, refs = _tables(extra)
        ref = refs.get(name)
        if val == 0:
            if ref is None:
                continue
            j = int(ref.get("index"))
            del edits[j]
            indices.remove(ref)
            for i in indices:
                ix = int(i.get("index"))
                if ix > j:
                    i.set("index", str(ix - 1))
            if not len(edits):
                extra.remove(edits)
                extra.remove(indices)
        else:
            if edits is None:
                edits, indices = ET.Element("Edits"), ET.Element("Indices")
                extra.insert(0, edits)
                extra.insert(1, indices)
            if ref is None:
                ET.SubElement(indices, "derived", which_name=name, index=str(len(edits)))
                ET.SubElement(edits, "Edit", offset=_pack(val))
            else:
                edits[int(ref.get("index"))].set("offset", _pack(val))
    return _state(node)


def _load(path):
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".spm":
        raise ValueError("Expected an SPM")
    graph = SpeedTreeGraph.load(path)
    gens = {
        g.findtext("GUID"): g
        for g in graph.root.findall("Generators/*")
        if g.get("Type") == "Branch"
    }
    nodes = graph.root.findall("Nodes/Node[@Type='Branch']")
    return graph, gens, nodes


def inventory(path, generator_id=None, parent_id=None, start=0, limit=60):
    graph, gens, nodes = _load(path)
    if not 1 <= limit <= 200 or start < 0:
        raise ValueError("Expected start >= 0 and limit 1..200")
    if generator_id is not None and generator_id not in gens:
        raise ValueError("Unknown Branch generator")
    items = []
    for node in nodes:
        gid = node.findtext("GeneratorGUID")
        parent = node.findtext("ParentGUID")
        if generator_id is not None and generator_id != gid:
            continue
        if parent_id is not None and parent != parent_id:
            continue
        item = dict(
            instance_id=node.findtext("GUID"),
            generator_id=gid,
            parent_id=parent,
            stored_label=node.findtext("Name"),
            generator=gens[gid].findtext("Name") if gid in gens else None,
        )
        try:
            item.update(_state(node))
        except (ValueError, struct.error, TypeError) as exc:
            item["unsupported"] = str(exc)
        items.append(item)
    return dict(
        source_hash=graph.source_hash,
        total=len(items),
        instances=items[start : start + limit],
        warning="Stored GUIDs and labels may be stale after regeneration. Confirm location by exporting a pruned copy.",
    )


def _pick(nodes, uid):
    matches = [n for n in nodes if n.findtext("GUID") == uid]
    if not uid or len(matches) != 1:
        raise ValueError("Expected one stored Branch instance GUID")
    return matches[0]


def edit(path, output, instance_id, expected_hash, change):
    graph, gens, nodes = _load(path)
    if expected_hash != graph.source_hash:
        raise ValueError("Stale project. List instances again.")
    dst = Path(output)
    if (
        dst.is_symlink()
        or dst.exists()
        or dst.suffix.lower() != ".spm"
        or dst.resolve().parent != graph.source.parent
        or ":" in dst.name
    ):
        raise ValueError("Use an unused sibling SPM to retain relative textures")
    target = _pick(nodes, instance_id)
    generator = gens.get(target.findtext("GeneratorGUID"))
    if generator is None:
        raise ValueError("Missing Branch generator")
    before = _state(target)
    after = _modify(target, generator, change)
    if before == after:
        raise ValueError("No change to this node")
    saved = graph.save(dst)
    reopened, _, roundtrip = _load(dst)
    if saved["sha256"] != reopened.source_hash or _state(_pick(roundtrip, instance_id)) != after:
        raise ValueError("Readback failed")
    return dict(
        project=str(dst),
        instance_id=instance_id,
        before=before,
        after=after,
        source_hash=graph.source_hash,
        output_hash=saved["sha256"],
        requires_modeler_export=True,
    )


def _faces(path):
    path = Path(path)
    if path.suffix.lower() != ".obj" or path.stat().st_size > 160 * 1024 * 1024:
        raise ValueError("Expected a Modeler OBJ up to 160 MiB")
    xyz = []
    faces = Counter()
    mat = ""
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            t = line.partition("#")[0].split()
            if not t:
                continue
            if t[0] == "v":
                v = tuple(map(float, t[1:4]))
                if len(v) != 3 or not all(math.isfinite(x) for x in v):
                    raise ValueError("Bad position")
                xyz.append(v)
            elif t[0] == "usemtl":
                mat = " ".join(t[1:])
            elif t[0] == "f":
                ids = [int(s.split("/")[0]) for s in t[1:]]
                if len(ids) < 3 or any(not i or abs(i) > len(xyz) for i in ids):
                    raise ValueError("Bad face")
                v = [xyz[i - 1 if i > 0 else i] for i in ids]
                for j in range(1, len(v) - 1):
                    faces[mat, tuple(sorted((v[0], v[j], v[j + 1])))] += 1
    if not faces:
        raise ValueError("No geometry")
    return faces


def _bounds(faces):
    if not faces:
        return None
    return [[fn(p[i] for _, ps in faces for p in ps) for i in range(3)] for fn in (min, max)]


def compare(original, pruned, edited):
    base, rest, result = map(_faces, (original, pruned, edited))
    old = base - rest
    new = result - rest
    missing = (rest - result).total()
    reference_ok = bool(old and rest and not rest - base)
    return dict(
        reference_subset=reference_ok,
        original=base.total(),
        pruned=rest.total(),
        edited=result.total(),
        missing_outside=missing,
        outside_retained=reference_ok and missing == 0,
        changed=base != result,
        old_triangles=old.total(),
        replacement_triangles=new.total(),
        old_bounds=_bounds(old),
        replacement_bounds=_bounds(new),
        scope="Exact positions and materials, ignoring winding, UV, normals. Assumes a matching prune probe and export preset. Added geometry is not attributed.",
    )
