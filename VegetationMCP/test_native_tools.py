"""Regression checks for the public file tools. Use copies of locally installed samples."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import native_tools as t


class NativeToolsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def path(self, name):
        return str(self.folder / name)

    def sample(self):
        exe = os.environ.get("DCC_MCP_SPEEDTREE_EXECUTABLE")
        if not exe:
            self.skipTest("Set DCC_MCP_SPEEDTREE_EXECUTABLE to use Modeler samples")
        sample = Path(exe).parents[1] / "samples/Games/Palm/Palm_Desktop.spm"
        if not sample.is_file():
            self.skipTest("Palm sample unavailable")
        src = shutil.copyfile(sample, self.path("copy.spm"))
        info = t.inspect_native_assets(src)
        fan = next(g["id"] for g in info["generators"] if g["type"] == "Frond")
        return src, info["source_hash"], fan

    def test_origins(self):
        folder = Path(t.__file__).parent / "vendor_met"
        manifest = json.loads((folder / "ORIGIN.json").read_text(encoding="utf8"))
        for name, blob in manifest["files"].items():
            data = (folder / Path(name).name).read_bytes().replace(b"\r\n", b"\n")
            header = b"blob %d\0" % len(data)
            self.assertEqual(hashlib.sha1(header + data).hexdigest(), blob, name)

    def test_fresh_local(self):
        for path in ("relative.spm", r"\\host\share\tree.spm", self.path("trunk.spm:stream")):
            with self.assertRaises(ValueError):
                t.local(path)
        obj = self.path("fan.obj")
        receipt = t.create_leaf_mesh(obj)
        self.assertGreater(receipt["triangles"], 0)
        with self.assertRaises(FileExistsError):
            t.create_leaf_mesh(obj)
        color = self.path("leaf.png")
        with self.assertRaises(ValueError):
            t.create_foliage_texture(color, "leaf", [0.3, 0.5, 0.2], normal_path=color)
        self.assertFalse(Path(color).exists())

    def test_edit_and_guard(self):
        src, sha, fan = self.sample()
        out = self.path("wide.spm")
        points = [[0, 1], [0.5, 0.9], [1, 0.85]]
        for h, node, width in (("old", fan, points), (sha, "unknown", points),
                                (sha, fan, [[0, 1], [1, -1]])):
            with self.assertRaises(ValueError):
                t.edit_native_frond(src, out, h, node, width)
            self.assertFalse(Path(out).exists())
        receipt = t.edit_native_frond(src, out, sha, fan, points)
        self.assertEqual(t.inspect_native_assets(out)["source_hash"], receipt["sha256"])
        with self.assertRaises(ValueError):
            t.edit_native_frond(src, out, sha, fan, points)
        self.assertEqual(t.inspect_native_assets(src)["source_hash"], sha)

    def test_asset_pipeline(self):
        src, sha, fan = self.sample()
        obj, tex, normal = (self.path(n) for n in ("fan.obj", "leaf.png", "normal.png"))
        t.create_leaf_mesh(obj, leaves=3)
        t.create_foliage_texture(tex, "leaf", [.3, .5, .2], normal_path=normal,
                                 width=64, height=64)
        ops = [
            dict(op="add_material", name="TestFan", two_sided=True,
                 color_texture=tex, normal_texture=normal),
            dict(op="set_material", node_id=fan, material="TestFan", group="Material:Frond"),
            dict(op="add_mesh", name="TestMesh", path=obj),
            dict(op="set_mesh", node_id=fan, mesh="TestMesh"),
            dict(op="set_view", azimuth=230, distance=35),
        ]
        out = self.path("assets.spm")
        with self.assertRaises(ValueError):
            t.edit_native_assets(src, out, sha, ops + [{"op": "invalid"}])
        self.assertFalse(Path(out).exists())
        result = t.edit_native_assets(src, out, sha, ops)
        self.assertEqual(len(result["operations"]), len(ops))
        saved = t.inspect_native_assets(out)
        self.assertEqual(saved["source_hash"], result["sha256"])
        mesh = next(m for m in saved["meshes"] if m["name"] == "TestMesh")
        mat = next(m for m in saved["materials"] if m["name"] == "TestFan")
        self.assertIn(mesh["id"], mat["mesh_ids"])

    @unittest.skipUnless(os.environ.get("DCC_MCP_SPEEDTREE_EXECUTABLE"), "Needs Modeler samples")
    def test_stitch_palm_and_transplant(self):
        from PIL import Image
        from test_native_stitch import OBJ, SPM

        src, obj = self.folder / "src.spm", self.folder / "scan.obj"
        src.write_text(SPM)
        obj.write_text(OBJ)
        recipe = self.folder / "palm.json"
        for name in ("fresh", "dry"):
            Image.new("RGB", (16, 16), "green").save(self.path(name + "_bc.png"))
            Image.new("L", (16, 16), 255).save(self.path(name + "_Opacity.png"))
        params = dict(trunk=obj.name, bark="fresh_bc.png", palm=dict(
            palette={k: dict(color=k + "_bc.png") for k in ("fresh", "dry")},
            layers=[dict(name=name, leaves=leaves, heights=heights, count=6,
                         stem=.4, width=1, length=1.2, pitch=35, tilt=tilt, bend=45)
                    for name, leaves, heights, tilt in [
                        ("Crown", ["fresh"], [.8, .95], 15),
                        ("Lower", ["fresh", "dry"], [.4, .6], -70)]],
        ))
        recipe.write_text(json.dumps(params))
        sha = t.inspect_native_assets(str(src))["source_hash"]
        trunk = self.path("stem.spm")
        base = t.stitch_native_trunk(str(src), trunk, str(obj), sha, 1, 4.5)
        full = self.path("full.spm")
        result = t.build_native_palm(trunk, full, str(recipe), base["sha256"],
                                     base["parent_id"], 1, 4.5)
        self.assertEqual(result["generators"], 8)
        info = t.inspect_native_assets(full)
        self.assertEqual(len(info["links"]), 7)
        self.assertEqual([x["name"] for x in info["generators"] if x["type"] == "Frond"],
                         ["01 Crown Fans", "02 Lower Fans"])
        layer = result["layers"][1]
        target = self.path("copy.spm")
        args = (trunk, target, base["sha256"], layer["stems"], base["parent_id"], "Test ", full)
        with self.assertRaises(ValueError):
            t.copy_native_subtree(*args, "bad hash")
        self.assertFalse(Path(target).exists())
        copy = t.copy_native_subtree(*args, result["sha256"])
        self.assertEqual(len(copy["id_map"]), 2)
        self.assertEqual(len(t.inspect_native_assets(target)["generators"]), 6)
        self.assertIn(str(layer["material"]), copy["assets"]["Material_v8"])

    def test_view_comparison(self):
        from PIL import Image, ImageDraw

        path = self.path("silhouette.png")
        image = Image.new("RGB", (320, 480), (235, 235, 235))
        draw = ImageDraw.Draw(image)
        draw.rectangle((145, 90, 175, 460), fill=(116, 70, 50))
        draw.ellipse((20, 20, 305, 210), fill=(52, 118, 44))
        image.save(path)
        view = dict(label="front", reference=path)
        data = t.analyze_tree_views([view])
        self.assertGreater(data["views"]["front"]["height_px"], 400)
        same = t.compare_tree_views([dict(**view, render=path)], self.path("comparison"))
        self.assertEqual(same["views"][0]["iou"]["tree"], 1)
        self.assertTrue(all(Path(p).exists() for p in same["images"].values()))
        json.dumps([data, same], allow_nan=False)


if __name__ == "__main__":
    unittest.main()
