"""Geometry in right-handed Z-up space. One material per mesh."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np


def unit(a):
    return a / np.maximum(np.linalg.norm(a, axis=-1, keepdims=True), 1e-12)


@dataclass
class Mesh:
    pos: np.ndarray
    uv: np.ndarray
    nor: np.ndarray
    idx: np.ndarray

    def stats(self):
        p = self.pos[self.idx]
        area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        return dict(
            triangles=len(p),
            vertices=len(self.pos),
            bounds=[self.pos.min(0).tolist(), self.pos.max(0).tolist()],
            degenerate=int((area <= 1e-12).sum()),
        )

    def check(self):
        if not len(self.idx) or not all(
            np.isfinite(x).all() for x in (self.pos, self.uv, self.nor)
        ):
            raise ValueError("Empty or non-finite mesh")
        if self.idx.min() < 0 or self.idx.max() >= len(self.pos):
            raise ValueError("Bad index")
        if self.stats()["degenerate"]:
            raise ValueError("Zero-area triangles. Clean the OBJ before grafting.")
        return self


def read_obj(path, material=None, up="Z"):
    """Read OBJ triples, UV seams, negative indices and convex polygons. No external MTL execution."""
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".obj" or path.stat().st_size > 160 * 1024**2:
        raise ValueError("Use a UV-mapped OBJ under 160 MiB")
    data = {"v": [], "vt": [], "vn": []}
    corners = {}
    faces = []
    group = "default"
    groups = set()
    with path.open(encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            t = line.split("#", 1)[0].split()
            if not t:
                continue
            k = t[0]
            if k in data:
                count = 2 if k == "vt" else 3
                if len(t) <= count:
                    raise ValueError("Invalid " + k)
                data[k].append(tuple(map(float, t[1 : count + 1])))
            elif k == "usemtl":
                group = " ".join(t[1:])
            elif k == "f":
                groups.add(group)
                if material and group != material:
                    continue
                ids = []
                for word in t[1:]:
                    entry = word.split("/")
                    if len(entry) < 2 or not entry[1]:
                        raise ValueError("Missing UVs. Export OBJ with vt coordinates")
                    triple = []
                    for key, num in zip(data, entry):
                        if not num:
                            break
                        i = int(num)
                        if i == 0 or not -len(data[key]) <= i <= len(data[key]):
                            raise ValueError("Invalid OBJ index")
                        triple.append(i - 1 if i > 0 else len(data[key]) + i)
                    ids.append(corners.setdefault(tuple(triple), len(corners)))
                for j in range(1, len(ids) - 1):
                    faces.append([ids[0], ids[j], ids[j + 1]])
    if not faces:
        raise ValueError(f"No matching faces. Materials: {sorted(groups)[:40]}")
    if not material and len(groups) > 1:
        raise ValueError(f"Select one trunk material: {sorted(groups)[:40]}")
    a = np.array([x if len(x) == 3 else (*x, -1) for x in corners])
    p = np.array(data["v"], float)[a[:, 0]]
    uv = np.array(data["vt"], float)[a[:, 1]]
    idx = np.array(faces, "i4")
    if (a[:, 2] < 0).any():
        n = np.zeros_like(p)
        tri = p[idx]
        fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        for col in idx.T:
            np.add.at(n, col, fn)
    else:
        n = np.array(data["vn"], float)[a[:, 2]]
    if up == "Y":
        for x in (p, n):
            x[:, 1:3] = np.c_[-x[:, 2], x[:, 1]]
    if up not in ("Y", "Z"):
        raise ValueError("up must be Y or Z")
    if len(p) > 220000:
        raise ValueError("Simplify the UV-split trunk to under 220,000 vertices")
    if np.ptp(uv, axis=0).min() < 1e-10:
        raise ValueError("UV coordinates must span both U and V")
    if np.ptp(p[:, 2]) < 1e-5:
        raise ValueError("Trunk has no height")
    return Mesh(p, uv, unit(n), idx).check()


def closest(tri, x):
    """Closest point on triangle interiors and all three boundary segments."""
    a, b, c = tri.transpose(1, 0, 2)

    def dot(left, r):
        return np.sum(left * r, axis=1)

    def edge(a, b):
        v = b - a
        return a + v * np.clip(dot(x - a, v) / np.maximum(dot(v, v), 1e-25), 0, 1)[:, None]

    n = unit(np.cross(b - a, c - a))
    q = x - n * dot(x - a, n)[:, None]
    inside = np.ones(len(tri), bool)
    choices = []
    for i, j in [(a, b), (b, c), (c, a)]:
        inside &= dot(n, np.cross(j - i, q - i)) >= 0
        choices.append(edge(i, j))
    choices.append(np.where(inside[:, None], q, np.inf))
    d = np.sum((np.array(choices) - x) ** 2, axis=-1)
    row, face = np.unravel_index(np.argmin(d), d.shape)
    return choices[row][face], n[face], int(face)


def thickness(tri, origin, normal, height):
    """Estimate local diameter along the inward surface normal with ray/triangle tests."""
    a, b, c = tri.transpose(1, 0, 2)
    e1, e2 = b - a, c - a
    ray = -normal
    p = np.cross(ray, e2)
    det = (e1 * p).sum(1)
    invert = np.divide(1.0, det, out=np.zeros_like(det), where=np.abs(det) > 1e-12)
    s = origin - a
    u = (s * p).sum(1) * invert
    q = np.cross(s, e1)
    v = (q * ray).sum(1) * invert
    distance = (e2 * q).sum(1) * invert
    hit = (v >= 0) & (u >= 0) & (u + v <= 1) & (distance > height * 1e-5)
    return float(distance[hit].min()) if hit.any() else None


def plan(mesh, recipe):
    count = recipe.count
    tri = mesh.pos[mesh.idx]
    h = np.ptp(mesh.pos[:, 2])
    centers = tri.mean(1)
    out = []
    for i in range(len(recipe.anchors) or count):
        if recipe.anchors:
            spec = recipe.anchors[i]
            q, n, face = closest(tri, np.array(spec.point))
            distance = float(np.linalg.norm(q - spec.point))
            if distance > h * 0.09:
                raise ValueError(f"Anchor {i} too far from trunk ({distance:.3f})")
            d = unit(np.array(spec.direction))
            if np.linalg.norm(d) < 0.9:
                raise ValueError("Zero direction")
            length = spec.length or h * 0.27
            if length > h * 2:
                raise ValueError("Anchor length exceeds 2x trunk height")
            radius = spec.radius or length * 0.044
        else:
            t = (i + 0.5) / count
            z = mesh.pos[:, 2].min() + h * (recipe.start + (recipe.end - recipe.start) * t)
            theta = i * 2.399963 + recipe.seed * 0.032
            d = np.array([np.cos(theta), np.sin(theta), 0.0])
            face = int(np.argmax(centers @ d - 4.5 * abs(centers[:, 2] - z)))
            q = centers[face]
            n = unit(np.cross(tri[face, 1] - tri[face, 0], tri[face, 2] - tri[face, 0]))
            d = unit(d + np.array([0, 0, 0.16 + 0.54 * t]))
            distance = 0.0
            length = h * (0.34 - 0.16 * t)
            radius = length * 0.045
        if not recipe.anchors:
            diameter = thickness(tri, q, n, h)
            if diameter is not None:
                radius = min(radius, max(0.001 * h, 0.335 * diameter))
        if n @ d < 0:
            n = -n
        out.append(
            dict(
                point=q.tolist(),
                direction=d.tolist(),
                length=float(length),
                radius=float(radius),
                surface_normal=n.tolist(),
                face=face,
                snap=distance,
            )
        )
    return out
