"""Map stored sibling Branch GUIDs to exported faces using equal-weight pruning codes."""

import hashlib
import itertools
import json
from collections import Counter
from pathlib import Path

from dcc_mcp_speedtree.production import generate_project

import branch_instances as bi


def _codes(n):
    if not 1 <= n <= 200:
        raise ValueError("Choose a group of 1..200 instances. Filter by parent to narrow it.")
    for width in range(2, 11, 2):
        full = (1 << width) - 1
        codes = []
        for bits in itertools.combinations(range(width), width // 2):
            code = sum(1 << bit for bit in bits)
            if code & 1:
                codes.extend([code, full ^ code])
        if len(codes) >= n:
            return width, codes[:n]


def _write(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)


def prepare(source, directory, generator_id, expected_hash, parent_id=None):
    graph, gens, nodes = bi._load(source)
    if graph.source_hash != expected_hash:
        raise ValueError("Project changed. Refresh instance inventory.")
    if generator_id not in gens:
        raise ValueError("Unknown Branch generator")
    ids = [
        n.findtext("GUID")
        for n in nodes
        if n.findtext("GeneratorGUID") == generator_id
        and (parent_id is None or parent_id == n.findtext("ParentGUID"))
        and not bi._state(n)["pruned"]
    ]
    if len(set(ids)) != len(ids) or not all(ids):
        raise ValueError("Ambiguous instance IDs")
    width, codes = _codes(len(ids))
    if len(ids) == 1:
        width = 1
    root = Path(directory).resolve()
    base = Path(generate_project(source, root, [], {})["project_path"])
    inputs = [base]
    source_hashes = [bi._load(base)[0].source_hash]
    for bit in range(width):
        g, _, instances = bi._load(base)
        for uid, code in zip(ids, codes, strict=True):
            if code & (1 << bit):
                bi._modify(bi._pick(instances, uid), gens[generator_id], bi.BranchEdit(pruned=True))
        dst = root / f"Probe_{bit + 1:02d}.spm"
        source_hashes.append(g.save(dst)["sha256"])
        inputs.append(dst)
    if bi._load(source)[0].source_hash != expected_hash:
        raise ValueError("Source changed during probe creation")
    plan = root / "branch_plan.json"
    _write(
        plan,
        dict(
            parent_id=parent_id,
            source_hash=expected_hash,
            generator_id=generator_id,
            ids=ids,
            codes=codes,
            hashes=source_hashes,
        ),
    )
    return dict(
        plan_path=str(plan),
        instances=len(ids),
        source_paths=list(map(str, inputs)),
        instruction="Use speedtree export_batch on source_paths in this exact order, OBJ, same preset. Verify the export then render_branch_map.",
    )


def _decode(base, probes, codes):
    bits = Counter()
    for i, rest in enumerate(probes):
        if rest - base:
            raise ValueError(f"Unexpected regenerated faces in probe {i + 1}. Cannot infer IDs.")
        for face in base - rest:
            if base[face] != 1:
                raise ValueError("Overlapping duplicate triangles prevent attribution.")
            bits[face] |= 1 << i
    lookup = {code: j for j, code in enumerate(codes, 1)}
    if set(bits.values()) - lookup.keys():
        raise ValueError(
            "Inconsistent pruning signature. Narrow the generator or check regeneration."
        )
    return {f: lookup[s] for f, s in bits.items()}


def _check_file(root, meta):
    f = (root / meta["path"]).resolve(strict=True)
    if not f.is_relative_to(root) or f.stat().st_size > 160 * 1024**2:
        raise ValueError("Unexpected or oversized export path")
    with f.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != meta["sha256"]:
            raise ValueError(f"Changed export: {f.name}")
    return f


def decode(plan_path, manifest_path):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8-sig"))
    manifest = Path(manifest_path).resolve(strict=True)
    data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    items = data["items"]
    width, codes = _codes(len(plan["ids"]))
    if len(plan["ids"]) == 1:
        width = 1
    if (
        data["status"] != "exported"
        or data["format"] != "obj"
        or len(items) != width + 1
        or len(plan["hashes"]) != len(items)
        or codes != plan["codes"]
    ):
        raise ValueError("Incorrect export set")
    paths = []
    textures = {}
    for j, (item, digest) in enumerate(zip(items, plan["hashes"], strict=True)):
        if item["status"] != "exported" or item["source"]["sha256"] != digest:
            raise ValueError("Probe order or hash mismatch")
        files = {f["path"]: f for f in item["files"]}
        path = _check_file(manifest.parent, files[item["mesh"]])
        paths.append(path)
        if j == 0:
            for f in files.values():
                if f["path"].lower().endswith(".png"):
                    tex = _check_file(manifest.parent, f)
                    if tex.parent == path.parent:
                        textures[tex.name] = tex
    faces = bi._faces(paths[0])
    mapped = _decode(faces, (bi._faces(f) for f in paths[1:]), codes)
    if not mapped:
        raise ValueError("No mapped triangles. Recheck stored instances.")
    return plan, paths[0], mapped, textures


def render(plan_path, manifest_path, destination, angles):
    from PIL import Image

    from branch_map_view import frames, interactive, markers, preview

    if (
        not 1 <= len(angles) <= 8
        or len(set(angles)) != len(angles)
        or any(not 0 <= a < 360 for a in angles)
    ):
        raise ValueError("Use 1..8 distinct angles in 0..359")
    plan, path, faces, textures = decode(plan_path, manifest_path)
    out = Path(destination).resolve()
    out.mkdir(exist_ok=False)
    counts = Counter(faces.values())
    ids = plan["ids"]
    branches = [
        dict(number=num, instance_id=ids[num - 1], triangles=counts[num]) for num in sorted(counts)
    ]
    views = []
    for angle, img, mask in frames(path, faces, textures, angles, 1024):
        labels = markers(mask)
        view = dict(
            angle=angle,
            image=f"view_{angle}.png",
            mask=f"ids_{angle}.png",
            preview=f"labels_{angle}.png",
            labels=labels,
        )
        img.save(out / view["image"])
        Image.fromarray(mask).save(out / view["mask"])
        view["mask_hash"] = hashlib.sha256((out / view["mask"]).read_bytes()).hexdigest()
        preview(img, labels).save(out / view["preview"])
        views.append(view)
    summary = dict(
        parent_id=plan.get("parent_id"),
        source_hash=plan["source_hash"],
        generator_id=plan["generator_id"],
        branches=branches,
        views=views,
        unmapped_numbers=[i for i in range(1, len(ids) + 1) if i not in counts],
    )
    interactive(out, summary)
    _write(out / "map.json", summary)
    return dict(
        map_path=str(out / "map.json"),
        interactive=str(out / "Pick.html"),
        mapped=len(branches),
        total=len(ids),
        previews=[str(out / v["preview"]) for v in views],
    )


def pick(project, map_path, number=None, angle=None, x=None, y=None):
    from PIL import Image

    path = Path(map_path).resolve(strict=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["source_hash"] != bi._load(project)[0].source_hash:
        raise ValueError("Stale map. Rebuild for this SPM.")
    if number is None:
        if None in (angle, x, y):
            raise ValueError("Provide number or angle, x and y")
        view = next((v for v in data["views"] if v["angle"] == angle), None)
        if view is None or view["mask"] != f"ids_{angle}.png":
            raise ValueError("Unknown view")
        mask = _check_file(path.parent, dict(path=view["mask"], sha256=view["mask_hash"]))
        with Image.open(mask) as im:
            if im.mode != "L" or not 0 <= x < im.width or not 0 <= y < im.height:
                raise ValueError("Outside image, use raw pixel coordinates from top left")
            number = im.getpixel((x, y))
    elif any(v is not None for v in (angle, x, y)):
        raise ValueError("Use only one selection mode")
    item = next((v for v in data["branches"] if v["number"] == number), None)
    if not item:
        raise ValueError("No mapped branch at this number or pixel. Try another angle.")
    match = bi.inventory(project, data["generator_id"], parent_id=data.get("parent_id"), limit=200)
    if match["source_hash"] != data["source_hash"]:
        raise ValueError("Project changed while picking")
    pool = match["instances"]
    for pos in range(200, match["total"], 200):
        page = bi.inventory(
            project, data["generator_id"], parent_id=data.get("parent_id"), start=pos, limit=200
        )
        if page["source_hash"] != data["source_hash"]:
            raise ValueError("Project changed during paging")
        pool.extend(page["instances"])
    instances = [v for v in pool if v["instance_id"] == item["instance_id"]]
    if len(instances) != 1:
        raise ValueError("No unique instance")
    return dict(
        instance=instances[0],
        number=number,
        triangles=item["triangles"],
        expected_hash=data["source_hash"],
        warning="Use a single prune probe before relying on attribution.",
    )
