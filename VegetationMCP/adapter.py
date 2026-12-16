"""SpeedTree 10.0.1 experimental SPM adapter. Keep format-sensitive code isolated."""

import base64
import copy
import os
import uuid
import xml.etree.ElementTree as t
from pathlib import Path

import numpy as np
from dcc_mcp_speedtree.export import export_batch
from dcc_mcp_speedtree.graph import SpeedTreeGraph

from materials import bind, discover


def base():
    return Path(os.environ["DCC_MCP_SPEEDTREE_EXECUTABLE"]).resolve(strict=True).parents[1]


def resources(cfg):
    c = base() / "samples/Games/Conifer"
    return discover(cfg.bark or c / "Bark/Pine_Bark_1.png", False), discover(
        cfg.foliage or c / "Cluster/Needle_Cluster_1/Needle_Cluster_1.png", True
    )


def uid():
    return base64.b64encode(uuid.uuid4().bytes).decode()


def write_project(folder, groups, bark, leaf, thumbnail, branch=None):
    c = base() / "samples/Games/Conifer/Conifer.spm"
    ex = base() / "samples/Learning/Photogrammetry/All_Mesh_Tree_Example/Scan_On_Scan_Sample.spm"
    graph = SpeedTreeGraph.load(c)
    r = graph.root
    old = SpeedTreeGraph.load(ex).root
    tg = next(g for g in r.find("Generators") if g.get("Type") == "Tree")
    for el in list(r.find("Nodes")):
        if el.get("Type") != "Tree":
            r.find("Nodes").remove(el)
    tg.find("Name").text = "Graft"
    for tag in ["Generators", "Links", "CoreCollisionObjects", "CollisionObjects"]:
        r.find(tag).clear()
    r.find("Generators").append(tg)
    assets = r.find("Assets")
    mats = {int(a.get("ID")): a for a in assets.findall("Material_v8")}
    for el in list(assets):
        if el.tag not in ["Name", "GUID", "Hidden", "Properties"]:
            assets.remove(el)
    for i, (name, part) in enumerate(groups.items()):
        isleaf = name == "Fans"
        ma = copy.deepcopy(mats[14 if isleaf else 1])
        mat = 30 + i
        ma.set("ID", str(mat))
        ma.set("Name", name)
        ma.find("CutoutMeshID").text = str(i + 1)
        if ma.find("SupplementalCutoutMeshIDs") is not None:
            ma.find("SupplementalCutoutMeshIDs").clear()
        if name.startswith("Boughs") and branch:
            bind(ma, branch, folder, "Branch")
        else:
            bind(ma, leaf if isleaf else bark, folder, "Fans" if isleaf else "Bark")
        assets.append(ma)
        mesh = copy.deepcopy(old.find("Assets/Mesh"))
        mesh.set("ID", str(i + 1))
        mesh.set("Name", name)
        for sub in mesh.findall("Lod_1") + mesh.findall("Lod_2"):
            mesh.remove(sub)
        mesh.find("Embedded").text = "true"
        mesh.find("Filename").text = None
        t.SubElement(mesh, "Scale").text = "1"
        # Vertex records are 37 floats. Align base64 blocks without introducing faces.
        pad = (-len(part.pos)) % 3
        pos, nor, uv = [
            np.pad(v, ((0, pad), (0, 0)), mode="edge") for v in [part.pos, part.nor, part.uv]
        ]
        idx = part.idx
        for xyz in (pos, nor):
            xyz[:, 0], xyz[:, 1] = -xyz[:, 1].copy(), xyz[:, 0].copy()

        def enc(ar):
            return base64.b64encode(ar.tobytes()).decode()

        verts = np.zeros((len(pos), 37), "f4")
        verts[:, :3] = pos
        verts[:, 3:6] = nor
        a = np.cross(nor, [0, 0, 1.0])
        a[np.linalg.norm(a, axis=1) < 0.0001] = [1, 0, 0]
        a /= np.linalg.norm(a, axis=1)[:, None]
        verts[:, 6:9] = np.cross(nor, a)
        verts[:, 9:12] = a
        verts[:, 12:14] = verts[:, 19:21] = uv
        verts[:, 16:19] = 1
        data = t.SubElement(
            mesh,
            "EmbeddedData_v7",
            NumVertices=str(len(pos)),
            NumIndices=str(idx.size),
            NumQuadIndices="0",
            NumAnchors="0",
            NumLayers="0",
        )
        ext = enc(np.array([pos.min(0), pos.max(0)], "f4"))
        for key, val in [
            ("Vertices", enc(verts)),
            ("Indices", enc(idx.astype("i4"))),
            ("QuadIndices", None),
            ("Extents", ext),
            ("OrigExtents", ext),
            ("OrigScale", "1"),
            ("Anchors", None),
        ]:
            t.SubElement(data, key).text = val
        assets.append(mesh)
        g = copy.deepcopy(next(a for a in old.find("Generators") if a.findtext("Level") == "1"))
        g.find("Name").text = name
        if i:
            g.find("GUID").text = uid()
        for v in g.find("Properties"):
            if v.findtext("Name", "").startswith("Generation:") and v.find("Variance") is not None:
                v.find("Variance").text = "0"
        g.find("Extra/m_bHasDescendants").text = "false"
        g.find("Extra/m_nOrderValue").text = str(i + 1)
        for a in g.find("Properties"):
            k = a.findtext("Name")
            changes = {
                "Mesh:Material:0:Mesh": -10,
                "Mesh:Material:0:Material": mat,
                "Mesh:Scale": 1,
                "Generation:Frequency": 1,
                "Generation:Mode": 3,
                "Generation:Absolute:Number": 1,
                "Generation:First": 0,
                "Generation:Last": 0,
                "Forces:Allow forces": "false",
            }
            if k in changes:
                a.find("Value").text = str(changes[k])
        r.find("Generators").append(g)
        link = copy.deepcopy(old.find("Links/Link"))
        link.find("Name").text = "Graft->" + name
        link.find("SourceGUID").text = tg.findtext("GUID")
        link.find("TargetGUID").text = g.findtext("GUID")
        if i:
            link.find("GUID").text = uid()
        r.find("Links").append(link)
    total = sum(len(m.idx) for m in groups.values())
    bounds = np.array(
        [
            np.vstack([m.pos.min(0) for m in groups.values()]).min(0),
            np.vstack([m.pos.max(0) for m in groups.values()]).max(0),
        ]
    )
    r.find("Window/Name").text = "Graft.spm"
    r.find("Statistics/TotalTriangles").text = str(total)
    for i in list(r.find("TreeInfo")):
        r.find("TreeInfo").remove(i)
    r.find("Thumbnail").text = base64.b64encode(thumbnail).decode()
    r.find("ThumbnailSize").text = str(len(thumbnail))
    cam = r.find("Window/Extra/Projection_Upper_Right/Camera")
    span = float(np.max(bounds[1] - bounds[0]))
    for i, axis in enumerate("XYZ"):
        cam.find(f"m_vecPivot_{i}").text = str(float(bounds[:, i].mean()))
        cam.find(f"m_vecCameraToPivot_{i}").text = str([0, -1.55 * span, -0.03 * span][i])
        for j, side in enumerate(["Min", "Max"]):
            val = str(float(bounds[j, i]))
            r.find("Statistics/Bounds").set(side + axis, val)
            for e in r.iter("m_boxExtents_m_vec" + side + "_" + str(i)):
                e.text = val
    cam.find("m_fLongestExtent").text = str(span)
    cam.find("m_fTranslationScale").text = str(span * 0.01)
    if sum(len(m.pos) for m in groups.values()) > 245000:
        raise ValueError("Use a lower-poly trunk before SPM packaging")
    graph.save(folder / "Graft.spm")


def export(folder):
    report = export_batch(
        [str(folder / "Graft.spm")],
        str(base() / "export_presets/VFX/__FBX.ini"),
        str(folder / "OBJ"),
        "obj",
        100,
    )
    if report["status"] != "exported":
        raise ValueError("Modeler export failed: " + str(report["items"])[:600])
