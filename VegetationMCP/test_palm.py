import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import engine
import materials
import mesh
import palm
import settings


class PalmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        obj = self.root / "log.obj"
        obj.write_text(
            "v -1 -1 0\nv 1 -1 0\nv 1 1 0\nv -1 1 0\n"
            "v -1 -1 5\nv 1 -1 5\nv 1 1 5\nv -1 1 5\n"
            "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
            "f 1/1 2/2 6/3 5/4\nf 2/1 3/2 7/3 6/4\n"
            "f 3/1 4/2 8/3 7/4\nf 4/1 1/2 5/3 8/4\n"
        )
        self.trunk = mesh.read_obj(obj)
        for key, color in [("fresh", "green"), ("dry", "brown"), ("old", "gold")]:
            Image.new("RGB", (16, 16), color).save(self.root / f"{key}_bc.png")
            Image.new("L", (16, 16), 255).save(self.root / f"{key}_Opacity.png")
        self.recipe = dict(
            trunk="log.obj", bark="fresh_bc.png",
            palm=dict(
                palette={k: dict(color=k + "_bc.png") for k in ("fresh", "dry", "old")},
                layers=[dict(name="crown", leaves=["fresh", "dry", "old"], count=6,
                             heights=(0.6, 0.9), stem=0.4, width=1, length=1.2, pitch=35,
                             tilt=15, bend=60, fold=0.2, twist=45, droop=0.25)],
                tile=512,
            ),
        )
        self.path = self.root / "recipe.json"
        self.path.write_text(json.dumps(self.recipe))
        self.cfg = settings.load(self.path)

    def test_surface_and_repeatable_palette(self):
        a = palm.plan(self.trunk, self.cfg)
        self.assertEqual(a, palm.plan(self.trunk, self.cfg))
        self.assertEqual(sorted(i["leaf"] for i in a), sorted(["fresh", "dry", "old"] * 2))
        for item in a:
            self.assertAlmostEqual(max(map(abs, item["point"][:2])), 1)
            self.assertTrue(3 <= item["point"][2] <= 4.5)
            tri = self.trunk.pos[self.trunk.idx[[item["face"]]]]
            q, _, _ = mesh.closest(tri, np.array(item["point"]))
            np.testing.assert_allclose(q, item["point"], atol=1e-8)

    def test_detailed_fan_and_lod(self):
        a = palm.plan(self.trunk, self.cfg)
        full = palm.generate(self.trunk, a, self.cfg)["Fans"]
        medium = palm.generate(self.trunk, a, self.cfg.model_copy(update={"detail": "medium"}))
        self.assertLess(len(medium["Fans"].idx), len(full.idx))
        self.assertEqual(full.stats()["degenerate"], 0)
        np.testing.assert_allclose(np.linalg.norm(full.nor, axis=1), 1)
        flat = palm.generate(self.trunk, [dict(x, bend=0, fold=0, twist=0, droop=0) for x in a],
                             self.cfg)["Fans"]
        self.assertGreater(np.ptp(full.pos - flat.pos), 0.4)
        np.testing.assert_array_equal(full.uv, flat.uv)

    def test_uv_atlas_alignment_and_gutters(self):
        spec = self.cfg.palm
        maps = palm.atlas(spec, palm.sources(spec), self.root)
        a = palm.plan(self.trunk, self.cfg)
        fans = palm.generate(self.trunk, a, self.cfg)["Fans"]
        with Image.open(maps[0][0]) as image, Image.open(maps[1][0]) as alpha:
            self.assertEqual(alpha.getpixel((511, 512)), 0)
            for item, patch in zip(a, np.split(fans.uv, len(a))):
                with Image.open(spec.palette[item["leaf"]].color) as src:
                    expected = src.getpixel((0, 0))
                for u, v in patch[::20]:
                    px = (int(u * image.width), int((1 - v) * image.height))
                    self.assertEqual(image.getpixel(px), expected)
                    self.assertEqual(alpha.getpixel(px), 255)

    def test_validate_inputs(self):
        for override in [dict(heights=(0.8, 0.5)), dict(leaves=["missing"]), dict(count=0)]:
            data = self.cfg.palm.model_dump()
            data["layers"][0].update(override)
            with self.assertRaises(ValueError):
                settings.Palm.model_validate(data)
        with self.assertRaises(ValueError):
            settings.Recipe(**self.recipe, foliage="unused")
        with self.assertRaises(ValueError):
            settings.FanMap(color="sample", pivot=(1.5, 1))

    def test_empty_section(self):
        tri = self.trunk.pos[self.trunk.idx]
        with self.assertRaisesRegex(ValueError, "No trunk"):
            palm.surface(tri, tri[:, :, 2].min(1), tri[:, :, 2].max(1), 7, np.array([1, 0, 0]))

    def test_transparent_joint(self):
        Image.new("L", (16, 16), 0).save(self.root / "fresh_Opacity.png")
        with self.assertRaisesRegex(ValueError, "transparent"):
            engine.describe(self.path)

    def test_interpolated_joint(self):
        item = palm.plan(self.trunk, self.cfg)[0]
        self.cfg.palm.palette[item["leaf"]].pivot = (0.54, 0.19)
        grid = palm.generate(self.trunk, [item], self.cfg)["Fans"].pos.reshape(11, 19, 3)
        p = 0.62 * grid[2, 10] + 0.28 * grid[2, 9] + 0.10 * grid[1, 10]
        end = item["point"] + np.array(item["direction"]) * item["stem"]
        np.testing.assert_allclose(p, end, atol=1e-8)

    def test_budget_and_no_writes(self):
        self.recipe["budget"] = 100
        self.path.write_text(json.dumps(self.recipe))
        plan = engine.describe(self.path)
        self.assertEqual(len(plan["anchors"]), 6)
        self.assertEqual(set(plan["foliage"]), {"fresh", "dry", "old"})
        with self.assertRaisesRegex(ValueError, "exceeds"):
            engine.build(self.path, self.root / "fail")
        self.assertFalse((self.root / "fail").exists())

    def test_bark_normal(self):
        normal = self.root / "fresh_n.png"
        Image.new("RGB", (16, 16), (128, 128, 255)).save(normal)
        self.assertEqual(materials.discover(self.root / "fresh_bc.png", False)[2][0], normal)
