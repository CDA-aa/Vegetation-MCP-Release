"""Copy a procedural generator subtree. Existing node-instance edits stay with their owners."""

from __future__ import annotations

import base64
import re
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from copy import deepcopy
from pathlib import Path

from dcc_mcp_speedtree.graph import GraphError, SpeedTreeGraph

_KINDS = ("Material_v8", "Mesh", "Roughness")
_SLOT = re.compile(r":\d+:(Material|Mesh)$")
_TYPES = {"Branch", "Frond", "Leaf Mesh", "Leaf", "Batched Leaf", "Cap", "BranchMesh", "Stitch"}


def _unique(name, taken):
    candidate = name[:200]
    number = 1
    while candidate.casefold() in taken:
        number += 1
        suffix = f" {number}"
        candidate = name[: 200 - len(suffix)] + suffix
    taken.add(candidate.casefold())
    return candidate


def _rebase(element, folder):
    """Resolve imported references against their source. Never fetch remote files."""
    for field in element.iter():
        if field.tag not in ("TexFilename", "Filename") or not field.text:
            continue
        value = field.text
        path = Path(value)
        if value.replace("\\", "/").startswith("//") or ":" in value[len(path.drive):]:
            raise GraphError("Cannot import network or URI asset references")
        path = (folder / path).resolve(strict=True)
        if not path.is_file() or path.as_posix().startswith("//"):
            raise GraphError("Imported texture or mesh must be a local file")
        field.text = path.as_posix()


class _Assets:
    """Allocate new IDs before traversing references, including mesh↔material cycles."""

    def __init__(self, source, dest, prefix):
        self.source = source
        self.dest = dest
        self.prefix = prefix
        self.ids = {kind: {} for kind in _KINDS}
        self.queue = deque()
        self.by_id = {}
        self.next_id = 1
        self.names = set()
        for item in source.root.findall("Assets/*"):
            if item.tag in _KINDS and item.get("ID") is not None:
                key = item.tag, int(item.get("ID"))
                if key in self.by_id:
                    raise GraphError(f"Duplicate source asset {key}")
                self.by_id[key] = item
        for item in dest.root.findall("Assets/*"):
            if item.get("ID") is not None:
                self.next_id = max(self.next_id, int(item.get("ID")) + 1)
            self.names.add(item.get("Name", "").casefold())

    def ref(self, kind, field, attr=None):
        value = field.get(attr) if attr else field.text
        if value is None or not re.fullmatch(r"-?\d+", value.strip()):
            raise GraphError(f"Invalid {kind} asset reference")
        number = int(value)
        # The Modeler reserves negative built-ins and zero for unassigned slots.
        if number < 0 or (number == 0 and (kind, 0) not in self.by_id):
            return
        if (kind, number) not in self.by_id:
            raise GraphError(f"Unresolved {kind} ID {number} in source")
        key = str(number)
        if key not in self.ids[kind]:
            if self.next_id >= 2**31:
                raise GraphError("Asset ID overflow")
            self.ids[kind][key] = self.next_id
            self.next_id += 1
            self.queue.append((kind, number))
        new = str(self.ids[kind][key])
        if attr:
            field.set(attr, new)
        else:
            field.text = new

    def remap(self, node):
        for prop in node.findall("Properties/*"):
            name = prop.findtext("Name", "")
            match = _SLOT.search(name)
            if match:
                kind = "Mesh" if match[1] == "Mesh" else "Material_v8"
            elif name == "Displacement:Source":
                kind = "Roughness"
            else:
                continue
            if prop.find("Value") is None:
                raise GraphError(f"Missing value for {name}")
            self.ref(kind, prop.find("Value"))

    def finish(self):
        if not self.queue:
            return
        assets = self.dest.root.find("Assets")
        if assets is None:
            assets = ET.Element("Assets")
            root = self.dest.root
            root.insert(list(root).index(root.find("Generators")), assets)
        pending = defaultdict(list)
        while self.queue:
            kind, old = self.queue.popleft()
            item = deepcopy(self.by_id[kind, old])
            item.set("ID", str(self.ids[kind][str(old)]))
            name = item.get("Name") or f"{kind} {old}"
            item.set("Name", _unique(self.prefix + name, self.names))
            if kind == "Material_v8":
                for element in item.findall("Members/Member/ID") + item.findall("BackMaterialID"):
                    self.ref("Material_v8", element)
                for element in item.findall("CutoutMeshID"):
                    self.ref("Mesh", element)
                for element in item.findall("SupplementalCutoutMeshIDs/CutoutMesh"):
                    self.ref("Mesh", element, "ID")
            if kind == "Mesh":
                for element in item.findall("MoreLodsMeshID"):
                    self.ref("Mesh", element)
                for element in item.findall(".//Cutout[@MaterialID]"):
                    self.ref("Material_v8", element, "MaterialID")
            _rebase(item, self.source.source.parent)
            pending[kind].append(item)
        # Keep material, mesh and displacement tables together, before trailing metadata.
        for index, kind in enumerate(_KINDS):
            earlier = _KINDS[:index + 1]
            start = max((i + 1 for i, entry in enumerate(assets) if entry.tag in earlier), default=0)
            for offset, item in enumerate(pending[kind]):
                assets.insert(start + offset, item)


def _collect(source, root_id):
    children = defaultdict(list)
    incoming = defaultdict(list)
    for link in source.root.findall("Links/Link"):
        children[link.findtext("SourceGUID")].append(link.findtext("TargetGUID"))
        incoming[link.findtext("TargetGUID")].append(link)
    queue = deque([root_id])
    branch = {}
    while queue:
        current = queue.popleft()
        if len(incoming[current]) > 1:
            raise GraphError("Shared parents are ambiguous. Choose a single-parent subtree.")
        if len(branch) >= 256:
            raise GraphError("Select a subtree with at most 256 generators")
        node = source._node(current)
        if node.get("Type") not in _TYPES:
            raise GraphError(f"Unsupported subtree generator type {node.get('Type')}")
        if node.findtext("Extra/m_bHandDrawn") == "true":
            raise GraphError("Hand-drawn spines require parent-specific frames")
        branch[current] = node
        queue.extend(children[current])
    return branch, incoming


def _new_id():
    return base64.b64encode(uuid.uuid4().bytes_le).decode("ascii")


def transplant(graph: SpeedTreeGraph, template: Path | None, root_id: str,
               parent_id: str, prefix: str) -> dict:
    """Append a procedural subtree in memory. Use None for same-project shared assets.

    Returns the source-to-copy generator/asset maps. Does not copy generated
    instances, source forces or hand edits. Caller saves to an unused sibling SPM.
    """
    if not isinstance(prefix, str) or len(prefix) > 120 or any(ord(c) < 32 for c in prefix):
        raise GraphError("Use up to 120 printable prefix characters")
    if template is None or graph.source == Path(template).resolve():
        source = graph
    else:
        source = SpeedTreeGraph.load(template)
    source.validate()
    branch, incoming = _collect(source, root_id)
    candidate = deepcopy(graph)
    parent = candidate._node(parent_id)
    kind = branch[root_id].get("Type")
    required = {"Stitch": {"BranchMesh"}, "Frond": {"Branch"}}
    if kind in required and parent.get("Type") not in required[kind]:
        raise GraphError(f"Cannot attach {kind} to {parent.get('Type')}")
    resources = _Assets(source, candidate, prefix) if source is not graph else None
    ids = {old: _new_id() for old in branch}
    names = {}
    table = candidate.root.find("Generators")
    taken = {g.findtext("Name", "").casefold() for g in table.findall("Generator")}
    order = max((int(x.text or 0) for x in table.findall("Generator/Extra/m_nOrderValue")), default=0)
    force_names = {f"Forces:{f.findtext('Name')}" for f in source.root.findall("Forces/Force")}
    for old, original in branch.items():
        node = deepcopy(original)
        name = _unique(prefix + (node.findtext("Name") or node.get("Type")), taken)
        names[old] = name
        node.find("GUID").text = ids[old]
        candidate._rename(node, name)
        position = node.find("Extra/m_nOrderValue")
        if position is not None:
            order += 1
            position.text = str(order)
        for field in node.iter():
            if field.tag == "GUID" or not isinstance(field.tag, str):
                continue
            if field.tag.endswith("GUID") and field.text:
                if field.text in ids:
                    field.text = ids[field.text]
                elif resources:
                    raise GraphError("External generator reference in source subtree")
        if resources:
            for prop in node.findall("Properties/*"):
                if prop.findtext("Name") in force_names and prop.findtext("Enabled") == "true":
                    raise GraphError("Imported generators cannot depend on active scene forces")
            resources.remap(node)
        table.append(node)
    if resources:
        resources.finish()
    links = candidate.root.find("Links")
    if links is None:
        links = ET.SubElement(candidate.root, "Links")
    link_ids = []
    for old in branch:
        parent = parent_id if old == root_id else ids[incoming[old][0].findtext("SourceGUID")]
        child = ids[old]
        if not incoming[old]:
            candidate._connect(parent, child)
            link = links[-1]
        else:
            link = deepcopy(incoming[old][0])
            link.find("SourceGUID").text = parent
            link.find("TargetGUID").text = child
            link.find("GUID").text = _new_id()
            if resources:
                resources.remap(link)
                resources.finish()
            links.append(link)
        if link.find("Name") is not None:
            link.find("Name").text = candidate._node(parent).findtext("Name", "") + "->" + names[old]
        link_ids.append(link.findtext("GUID"))
    candidate.validate()
    candidate._update_levels()
    skipped = sum(
        n.findtext("GeneratorGUID") in ids and n.find("Extra/Edits") is not None
        for n in source.root.findall("Nodes/Node")
    )
    warnings = []
    if skipped:
        warnings.append(f"{skipped} instance edits remain only on the original nodes")
    if any(n.get("Type") == "Stitch" for n in branch.values()):
        warnings.append("Stitch positioning must be checked on the new parent in Modeler")
    graph.root = candidate.root
    return {
        "root_id": ids[root_id],
        "id_map": ids,
        "names": names,
        "link_ids": link_ids,
        "assets": resources.ids if resources else {},
        "template_hash": source.source_hash,
        "skipped_instance_edits": skipped,
        "warnings": warnings,
        "requires_modeler_regeneration": True,
    }
