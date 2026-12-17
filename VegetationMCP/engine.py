"""File-oriented vegetation production pipeline. Always publish to new folders."""

import hashlib
import json
from pathlib import Path

import numpy as np
from dcc_mcp_speedtree.graph import SpeedTreeGraph
from PIL import Image

import adapter
import growth
import mesh
import palm
import preview
import settings


def write(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inspect(path):
    cfg = settings.load(path)
    trunk = mesh.read_obj(cfg.trunk, cfg.material, cfg.up)
    if cfg.palm:
        anchors = palm.plan(trunk, cfg)
        bark = adapter.discover(cfg.bark or adapter.base() / "samples/Games/Conifer/Bark/Pine_Bark_1.png", False)
        leaf = palm.sources(cfg.palm)
    else:
        anchors = mesh.plan(trunk, cfg)
        bark, leaf = adapter.resources(cfg)
    branch = adapter.discover(cfg.branch_bark, False) if cfg.branch_bark else None
    return cfg, trunk, anchors, bark, leaf, branch


def describe(path):
    cfg, trunk, anchors, bark, leaf, branch = inspect(path)
    return dict(
        trunk=trunk.stats(),
        anchors=anchors,
        bark=[str(p) for p, s in bark.values()],
        branch_bark=[str(p) for p, s in (branch or bark).values()],
        foliage=({key: [str(p) for p, _ in maps.values()] for key, maps in leaf.items()}
                 if cfg.palm else [str(p) for p, s in leaf.values()]),
        levels=len(cfg.palm.layers) if cfg.palm else cfg.levels,
        budget=cfg.budget,
    )


def paths(maps):
    return {k: item[0] for k, item in maps.items()}


def reported(folder):
    path = folder / "OBJ/tree_01/Tree_01.obj"
    if not path.is_file():
        raise ValueError("Missing Modeler OBJ")
    names = {
        line.split(maxsplit=1)[1].strip()
        for line in path.read_text().splitlines()
        if line.startswith("usemtl ")
    }
    if (
        not names
        or len(names) > 6
        or any(
            n not in {"Trunk_Mat", "Fans_Mat", *(f"Boughs{i}_Mat" for i in range(1, 5))}
            for n in names
        )
    ):
        raise ValueError("Unexpected material groups")
    return {n[:-4]: mesh.read_obj(path, n) for n in sorted(names)}


def validate(folder, expected, groups):
    errors = []
    if set(groups) != set(expected["groups"]):
        errors.append("Material/geometry groups changed")
    count = 0
    for name, part in groups.items():
        stats = part.stats()
        count += stats["triangles"]
        ref = expected["groups"].get(name)
        if ref is None:
            continue
        if stats["triangles"] != ref["triangles"]:
            errors.append(name + " triangle count differs")
        if not np.allclose(stats["bounds"], ref["bounds"], atol=0.003, rtol=0.0001):
            errors.append(name + " bounds differ")
        for suffix in ["", "_Opacity"] if name == "Fans" else [""]:
            file = folder / "OBJ/tree_01" / (name + suffix + ".png")
            if not file.is_file():
                errors.append("Missing " + file.name)
            else:
                with Image.open(file) as im:
                    im.verify()
    if count > expected["budget"]:
        errors.append(f"Triangle budget exceeded: {count} > {expected['budget']}")
    for key, sha in expected.get("hashes", {}).items():
        file = (folder / key).resolve()
        if not file.is_relative_to(folder) or not file.is_file() or digest(file) != sha:
            errors.append("Changed or missing: " + key)
    return dict(
        valid=not errors,
        errors=errors,
        triangles=count,
        budget=expected["budget"],
        groups={k: len(v.idx) for k, v in groups.items()},
    )


def check(path):
    folder = Path(path).resolve(strict=True)
    try:
        meta = json.loads((folder / "build.json").read_text(encoding="utf8"))
        result = validate(folder, meta, reported(folder))
        if not meta.get("hashes"):
            result["valid"] = False
            result["errors"].append("Build incomplete")
        return result
    except (OSError, ValueError, KeyError, IndexError) as e:
        return dict(valid=False, errors=[str(e)])


def render_existing(path, dest, views, size=1024, wood=False, crown=False):
    folder = Path(path).resolve(strict=True)
    if not 256 <= size <= 1600 or not 1 <= len(views) <= 8 or any(v < 0 or v >= 360 for v in views):
        raise ValueError("1-8 angles 0-359, 256-1600 pixels")
    groups = reported(folder)
    if crown and (wood or "Fans" not in groups):
        raise ValueError("Crown framing needs visible foliage")
    info = folder / "plan.json"
    palm_mode = info.exists() and "atlas" in json.loads(info.read_text(encoding="utf8"))
    if wood:
        groups.pop("Fans", None)
    out = Path(dest).resolve()
    out.mkdir(parents=True, exist_ok=False)
    exports = folder / "OBJ/tree_01"

    def textures(prefix):
        return {
            i: exports / (prefix + s + ".png")
            for i, s in [(0, ""), (1, "_Opacity"), (2, "_Normal"), (8, "_AO")]
            if (exports / (prefix + s + ".png")).exists()
        }

    preview.render(
        groups, textures("Trunk"), textures("Fans"), views, size, out, branch=textures("Boughs1"),
        palm=palm_mode, crown=crown
    )
    return [str(out / f"view_{angle:03d}.png") for angle in views]


def build(path, dest):
    folder = Path(dest).resolve()
    if folder.exists():
        raise FileExistsError("Use a new output folder")
    cfg, trunk, anchors, bark, leaf, branch = inspect(path)
    groups = (palm.generate(trunk, anchors, cfg) if cfg.palm else
              growth.generate(trunk, anchors, cfg, leaf[0][1][0] / leaf[0][1][1]))
    meta = dict(
        version="0.2.0",
        budget=cfg.budget,
        anchors=anchors,
        groups={n: m.stats() for n, m in groups.items()},
        source_hash=digest(Path(cfg.trunk)),
    )
    if cfg.palm:
        meta["atlas"] = dict(keys=list(cfg.palm.palette), tile=cfg.palm.tile,
                             size=palm.layout(cfg.palm)[1])
    tris = sum(x["triangles"] for x in meta["groups"].values())
    if tris > cfg.budget:
        raise ValueError(
            f"{tris} triangles exceeds {cfg.budget}. Reduce detail or count"
        )
    folder.mkdir(parents=True, exist_ok=False)
    write(folder / "recipe.json", cfg.model_dump())
    write(folder / "plan.json", meta)
    if cfg.palm:
        leaf = palm.atlas(cfg.palm, leaf, folder)
    thumb = preview.render(
        groups, paths(bark), paths(leaf), [0], 512, branch=paths(branch) if branch else None,
        palm=cfg.palm is not None
    )
    adapter.write_project(folder, groups, bark, leaf, thumb, branch)
    adapter.export(folder)
    actual = reported(folder)
    report = validate(folder, meta, actual)
    if not report["valid"]:
        raise ValueError(str(report))
    meta["hashes"] = {
        p.relative_to(folder).as_posix(): digest(p)
        for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() not in [".log", ".json"]
    }
    write(folder / "build.json", meta)
    views = render_existing(folder, folder / "Preview", cfg.views)
    return dict(
        **report,
        project=str(folder / "Graft.spm"),
        mesh=str(folder / "OBJ/tree_01/Tree_01.obj"),
        previews=views,
        recipe=str(folder / "recipe.json"),
        anchors=len(anchors),
    )


def batch(path, names):
    if len(names) > 40:
        raise ValueError("Select up to 40 property names")
    g = SpeedTreeGraph.load(path)
    nodes = g.inspect()["generators"]
    if names:
        for n in nodes:
            n["selected"] = {
                v["name"]: v["components"].get("Value")
                for v in g.properties(n["id"])
                if v["name"] in names
            }
    return dict(source_hash=g.source_hash, nodes=nodes)


def compare(first, second):
    """Eight common cameras, alpha tested masks, only comparable for the same coordinate frame."""
    import moderngl as gl

    folders = [Path(first), Path(second)]
    for f in folders:
        state = check(f)
        if not state["valid"]:
            raise ValueError(str(state))
    groups = [reported(f) for f in folders]
    ctx = gl.create_standalone_context()
    try:
        shader = ctx.program(
            vertex_shader="""#version 330
        in vec3 p;in vec2 uv;out vec2 tc;uniform mat4 cam;
        void main(){gl_Position=cam*vec4(p,1);tc=vec2(uv.x,1.-uv.y);}""",
            fragment_shader="""#version 330
        uniform sampler2D opacity;in vec2 tc;out float value;
        void main(){if(texture(opacity,tc).r<.29)discard;value=1.;}""",
        )
        fb = ctx.simple_framebuffer((1024, 1024), components=1)
        fb.use()
        ctx.disable(gl.DEPTH_TEST)
        opaque = ctx.texture((1, 1), 1, bytes([255]))
        scenes = []
        for folder, parts in zip(folders, groups):
            items = []
            with Image.open(folder / "OBJ/tree_01/Fans_Opacity.png") as im:
                alpha = ctx.texture(im.size, 1, im.convert("L").tobytes())
            alpha.build_mipmaps()
            alpha.anisotropy = 8
            for key, part in parts.items():
                buf = ctx.buffer(
                    np.column_stack([part.pos, part.uv])[part.idx.reshape(-1)]
                    .astype("f4")
                    .tobytes()
                )
                vao = ctx.vertex_array(shader, [(buf, "3f 2f", "p", "uv")])
                items.append((vao, alpha if key == "Fans" else opaque))
            scenes.append(items)
        pts = np.vstack([m.pos for g in groups for m in g.values()])
        result = {}
        for wood in (False, True):
            scores = []
            for ang in range(0, 360, 45):
                rad = np.deg2rad(ang)
                R = np.array([[np.cos(rad), np.sin(rad), 0], [0, 0, 1]])
                q = pts @ R.T
                matrix = np.eye(4)
                matrix[2, :] = 0
                scale = 1.8 / np.ptp(q, axis=0).max()
                matrix[:2, :3] = R * scale
                matrix[:2, 3] = -(q.max(0) + q.min(0)) * scale * 0.5
                shader["cam"].write(matrix.T.astype("f4").tobytes())
                masks = []
                for scene in scenes:
                    fb.clear()
                    for vao, texture in scene:
                        if wood and texture is not opaque:
                            continue
                        texture.use(0)
                        vao.render()
                    masks.append(np.frombuffer(fb.read(components=1), np.uint8) > 0)
                a, b = masks
                scores.append(round(float((a & b).sum() / max(1, (a | b).sum())), 6))
            result["wood" if wood else "tree"] = dict(
                mean_iou=round(float(np.mean(scores)), 6), per_view=scores
            )
        return dict(
            angles=list(range(0, 360, 45)),
            triangles=[sum(len(m.idx) for m in g.values()) for g in groups],
            **result,
        )
    finally:
        ctx.release()
