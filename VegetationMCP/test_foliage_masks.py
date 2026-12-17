import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from mcp.server.fastmcp import FastMCP
from PIL import Image

import foliage_masks as masks
from vendor_met import graph_meshes


class MaskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.dest = self.home / "cards"

    def save(self, array, name="mask"):
        file = self.home / f"{name}.png"
        Image.fromarray(array).save(file)
        return str(file)

    def build(self, array, **kwargs):
        return masks.build_leaf_cards(self.save(array), str(self.dest), **kwargs)

    def test_one_fan_keeps_separate_fibres_and_original_uvs(self):
        array = np.zeros((16, 32), np.uint8)
        array[1:5, 23] = array[9:16, 4:10] = 255
        pivot = [.18, .06]
        result = self.build(array, pivot_uv=pivot, length=4.0, grid=10)
        self.assertEqual(json.loads((self.dest / "cards.json").read_text(encoding="utf8")), result)
        card, = result["cards"]
        self.assertEqual(card["pixels"], 46)
        self.assertEqual(card["bbox_ltrb"], [4, 1, 24, 16])
        vertices, polygons = graph_meshes.read_obj(Path(card["obj"]))
        _, count = graph_meshes.build(1, "Leaf", vertices, polygons)
        self.assertEqual(count, card["triangles"])
        for position, uv, normal in vertices:
            np.testing.assert_allclose(position[:2], (np.array(uv) - pivot) * [8, 4], atol=1e-9)
            self.assertEqual(normal, (0, 0, 1))
        for polygon in polygons:
            a, b, c = (np.array(vertices[i][0]) for i in polygon[:3])
            self.assertGreater(np.cross(b-a, c-a)[2], 0)

    def test_overlapping_atlas_boxes_never_share_opaque_texels(self):
        array = np.full((16, 16), 255, np.uint8)
        array[2:14, 2:14] = 0
        array[5:11, 5:11] = 255
        array[3, 3] = 255  # tiny detached island filtered by min_pixels
        result = self.build(array, split_islands=True, grid=1)
        self.assertEqual([e["pixels"] for e in result["cards"]], [112, 36])
        for card in result["cards"]:
            verts, faces = graph_meshes.read_obj(Path(card["obj"]))
            cover = np.zeros_like(array, bool)
            for face in faces:
                points = np.array([verts[i][1] for i in face])
                u0, v0 = np.rint(points.min(axis=0)*16).astype(int)
                u1, v1 = np.rint(points.max(axis=0)*16).astype(int)
                cover[16-v1:16-v0, u0:u1] = True
            self.assertEqual(np.count_nonzero(array[cover]), card["pixels"])
            u, v = card["pivot_uv"]
            self.assertTrue(array[int((1-v)*16), int(u*16)])

    def test_diagonal_runs_and_joins(self):
        array = np.eye(8, dtype=np.uint8) * 255
        array[0:6, 7] = 255
        array[5, 5:8] = 255
        result = self.build(array, split_islands=True, min_pixels=1)
        self.assertEqual(len(result["cards"]), 1)
        self.assertEqual(result["cards"][0]["pixels"], np.count_nonzero(array))

    def test_empty_and_invalid_do_not_create_outputs(self):
        array = np.zeros((16, 16), np.uint8)
        with self.assertRaises(ValueError):
            self.build(array)
        array[0:2, 0:2] = 255
        for kwargs in [dict(grid=0), dict(channel="alpha"), dict(pivot_uv=[.5, .5]),
                       dict(width=float("nan")), dict(length=0), dict(threshold=0),
                       dict(split_islands=True, pivot_uv=[0, 1])]:
            with self.assertRaises(ValueError):
                self.build(array, **kwargs)
        self.assertFalse(self.dest.exists())
        with self.assertRaises(ValueError):
            masks.build_leaf_cards("relative.png", str(self.dest))
        self.dest.mkdir()
        with self.assertRaises(FileExistsError):
            self.build(array)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_alpha_and_threshold(self):
        array = np.full((20, 12, 4), 255, np.uint8)
        array[:, :, 3] = 127
        array[1:3, 2:5, 3] = 128
        self.assertEqual(self.build(array)["cards"][0]["pixels"], 6)
        src = str(self.home / "mask.png")
        self.assertEqual(masks.compare_foliage_masks(src, src)["iou"], 1)
        self.assertEqual(
            masks.compare_foliage_masks(src, src, channel="luma")["reference"]["foreground"],
            240,
        )

    def test_equal_camera_unscaled_iou_and_canopy_drop(self):
        a = np.zeros((12, 20), np.uint8)
        a[2:6, 4:16] = a[6:12, 9:11] = 255
        b = a.copy()
        b[6:8, 4:16] = 255
        b[1:2, 5:14] = 255
        src, dst = self.save(a), self.save(b, "candidate")
        result = masks.compare_foliage_masks(src, dst, bands=3, trunk_columns=[9, 11])
        self.assertEqual(result["intersection"], 60)
        self.assertEqual(result["union"], 89)
        self.assertAlmostEqual(result["iou"], 60 / 89)
        self.assertEqual(result["candidate_minus_reference"]["height"], 1)
        self.assertEqual(result["candidate_minus_reference"]["lower_y_median"], 2)
        self.assertEqual(result["candidate_minus_reference"]["lower_y_max"], 2)
        self.assertEqual(result["bands"][1]["reference"], 7)
        self.assertEqual(result["bands"][1]["delta"], 5)
        self.assertEqual(masks.compare_foliage_masks(src, dst)["reference"]["lower_y_max"], 12)
        with self.assertRaises(ValueError):
            masks.compare_foliage_masks(src, self.save(b[:-1], "cropped"))
        with self.assertRaises(ValueError):
            masks.compare_foliage_masks(src, dst, trunk_columns=[10, 2])

    def test_mcp_registration(self):
        app = FastMCP("test")
        masks.register(app)
        tools = {t.name: t for t in asyncio.run(app.list_tools())}
        self.assertFalse(tools["build_leaf_cards"].annotations.readOnlyHint)
        self.assertTrue(tools["compare_foliage_masks"].annotations.readOnlyHint)
        self.assertEqual(tools["build_leaf_cards"].inputSchema["required"],
                         ["mask_path", "output_directory"])


if __name__ == "__main__":
    unittest.main()
