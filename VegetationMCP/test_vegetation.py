import tempfile
import unittest
from pathlib import Path

import numpy as np

import engine
import growth
import materials
import settings
from mesh import closest, plan, read_obj, thickness


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.obj = self.root / "test.obj"
        self.obj.write_text(
            "v 0 0 0\nv 0 1 0\nv 0 1 1\nv 0 0 1\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nusemtl bark\nf -4/1 -3/2 -2/3 -1/4\n"
        )
        self.m = read_obj(self.obj)

    def test_y_up_negative_quad(self):
        m = read_obj(self.obj, "bark", "Y")
        self.assertEqual(m.stats()["triangles"], 2)
        np.testing.assert_allclose(m.pos[2], [0, -1, 1])

    def test_missing_material(self):
        with self.assertRaises(ValueError):
            read_obj(self.obj, "not_a_material")

    def test_missing_uv(self):
        self.obj.write_text("v 0 0 0\nv 1 0 0\nv 0 0 1\nf 1 2 3")
        with self.assertRaisesRegex(ValueError, "UV"):
            read_obj(self.obj)

    def test_snap(self):
        tri = self.m.pos[self.m.idx]
        p, n, _ = closest(tri, [0.05, 0.3, 0.7])
        np.testing.assert_allclose(p, [0, 0.3, 0.7])
        self.assertAlmostEqual(thickness(tri, [0.6, 0.4, 0.55], n, 1), 0.6)

    def test_bad_anchor(self):
        cfg = settings.Recipe(
            trunk=str(self.obj), anchors=[dict(point=(8, 0.5, 0.5), direction=(1, 0, 0))]
        )
        with self.assertRaisesRegex(ValueError, "too far"):
            plan(self.m, cfg)

    def test_missing_mask(self):
        from PIL import Image
        path = self.root / "synthetic.png"
        Image.new("RGB", (4, 4), (50, 100, 75)).save(path)
        with self.assertRaisesRegex(ValueError, "Opacity"):
            materials.discover(path, True)

    def test_budget(self):
        path = self.root / "limited.json"
        engine.write(path, dict(trunk=str(self.obj), budget=100, count=1))
        dst = self.root / "over"
        with self.assertRaisesRegex(ValueError, "exceeds"):
            engine.build(path, dst)
        self.assertFalse(dst.exists())

    def test_safe_output(self):
        with self.assertRaises(FileExistsError):
            engine.build("ignored", self.root)

    def test_repeatability(self):
        cfg = settings.Recipe(trunk=str(self.obj), count=1)
        anchors = plan(self.m, cfg)
        g = growth.generate(self.m, anchors, cfg, 1)
        a = growth.generate(self.m, anchors, cfg, 1)
        m = growth.generate(self.m, anchors, cfg.model_copy(update={"detail": "medium"}), 1)
        for k in g:
            np.testing.assert_array_equal(a[k].pos, g[k].pos)
        np.testing.assert_array_equal(g["Fans"].pos, m["Fans"].pos)
        self.assertLess(len(m["Boughs1"].idx), len(g["Boughs1"].idx))

    def test_wrong_count_and_missing_texture(self):
        actual = {"Trunk": self.m}
        expected = {"budget": 100, "groups": {"Trunk": {**self.m.stats(), "triangles": 12}}}
        report = engine.validate(self.root, expected, actual)
        self.assertFalse(report["valid"])
        self.assertTrue(any("triangle count" in x for x in report["errors"]))
        self.assertTrue(any("Missing" in x for x in report["errors"]))


if __name__ == "__main__":
    unittest.main()
