"""Seeded, layered branches with separate geometric and foliage streams."""

import math
import random

import numpy as np

from mesh import Mesh, unit

Z = np.array([0.0, 0.0, 1.0])


def axis(d):
    return unit(np.cross(d, Z if abs(d[2]) < 0.92 else np.array([1.0, 0.0, 0.0])))


class Builder:
    def __init__(self):
        self.p = []
        self.n = []
        self.uv = []
        self.faces = []

    def add(self, p, n, uv):
        self.p.append(p)
        self.n.append(n)
        self.uv.append(uv)

    def finish(self):
        return Mesh(
            np.array(self.p),
            np.array(self.uv),
            np.array(self.n),
            np.array(self.faces, "i4"),
        ).check()

    def branch(self, points, radii, sides, offset):
        h = axis(unit(points[1] - points[0]))
        v = offset
        angles = np.linspace(0, math.tau, sides + 1)
        for i, (pt, r) in enumerate(zip(points, radii)):
            direction = unit(points[min(len(points) - 1, i + 1)] - points[max(0, i - 1)])
            b = unit(np.cross(direction, h))
            h = np.cross(b, direction)
            if i:
                v += np.linalg.norm(pt - points[i - 1]) / (radii[0] * 22)
            start = len(self.p)
            for j, q in enumerate(angles):
                n = h * math.cos(q) + b * math.sin(q)
                self.add(
                    pt + n * r * (1 + 0.045 * math.sin(3 * q + i * 0.27)),
                    n,
                    (j / sides, v),
                )
                if i and j:
                    a = start + j - sides - 2
                    c = start + j - 1
                    self.faces.extend([(a, a + 1, c), (c, a + 1, c + 1)])
        for j in range(1, sides - 1):
            self.faces.append((start, start + j, start + j + 1))

    def fan(self, o, d, size, roll, ratio):
        h = axis(d)
        side = h * math.cos(roll) + np.cross(h, d) * math.sin(roll)
        normal = unit(np.cross(side, d) + 0.22 * Z)
        i = len(self.p)
        for u, v in [(0, 0), (1, 0), (0, 1), (1, 1)]:
            self.add(o + size * ((u - 0.5) * side * ratio + d * v), normal, (u, v))
        self.faces.extend([(i, i + 1, i + 2), (i + 2, i + 1, i + 3)])


def generate(trunk, anchors, cfg, ratio):
    wood = [Builder() for _ in range(cfg.levels)]
    cards = Builder()
    scale = np.ptp(trunk.pos[:, 2])
    estimated = (
        sum(4**i * (7 - i) * 2 * max(3, 8 - i * 2) for i in range(cfg.levels))
        + 4 ** (cfg.levels - 1) * 4 * cfg.density
    )
    if estimated * len(anchors) > 450000:
        raise ValueError("Too many branches. Reduce levels, density or anchor count")

    def sprout(o, d, length, radius, level, seed, root=None):
        randomizer = random.Random(seed)
        U = randomizer.uniform
        side = axis(d)
        bend = U(-0.19, 0.19)
        steps = 7 - level
        points = [o]
        radii = [radius]
        if root is not None:
            points.insert(0, o - unit(root + d) * radius * 0.86)
            radii.insert(0, radius * 0.92)
        for j in range(1, steps + 1):
            t = j / steps
            p = o + length * (
                t * d + (0.26 * t * t - 0.13 * t) * Z + side * (bend * t * t + U(-0.028, 0.028))
            )
            points.append(p)
            radii.append(radius * (1 - 0.89 * t) ** 0.85)
        k = max(3, 8 - 2 * level - (cfg.detail == "medium"))
        wood[level].branch(points, radii, k, U(0, 1))
        if level + 1 == cfg.levels:
            leaves = random.Random(seed + 712937)
            for j in range(cfg.density * 2):
                point = points[-1 - (j % 3)]
                theta = j * 2.399963 + leaves.random() * 0.65
                tangent = np.cross(d, side)
                v = unit(
                    0.78 * d
                    + 0.65 * Z
                    + (0.58 + 0.32 * leaves.random())
                    * (side * math.cos(theta) + tangent * math.sin(theta))
                )
                cards.fan(
                    point,
                    v,
                    scale * cfg.leaf_scale * leaves.uniform(0.032, 0.077),
                    leaves.uniform(-math.pi, math.pi),
                    ratio,
                )
            return
        for i in range(4):
            frac = [0.34, 0.54, 0.77, 0.98][i]
            j = max(1, round(frac * steps)) - (steps + 1)
            h = unit(points[j] - points[j - 1])
            lateral = unit(np.cross(h, Z)) if abs(h[2]) < 0.98 else side
            v = unit(
                h * U(0.55, 1.0)
                + lateral * ((1 if i % 2 else -1) * U(0.59, 1.1)) * cfg.spread
                + Z * U(0.01, 0.34)
            )
            sprout(
                points[j],
                v,
                length * U(0.34, 0.55),
                min(radius * 0.47, radii[j] * 0.83 + radius * 0.12),
                level + 1,
                seed * 11 + i + 1,
            )

    for i, a in enumerate(anchors):
        sprout(
            np.array(a["point"]),
            np.array(a["direction"]),
            a["length"],
            a["radius"],
            0,
            cfg.seed * 101 + i,
            np.array(a["surface_normal"]),
        )
    return {
        "Trunk": trunk,
        **{f"Boughs{i + 1}": b.finish() for i, b in enumerate(wood)},
        "Fans": cards.finish(),
    }
