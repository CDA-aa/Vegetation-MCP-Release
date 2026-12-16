"""Unit tests use synthetic frames. No window activation or real input."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

import live_view as v


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.img = Image.new("RGB", (1200, 760), (55, 55, 55))
        self.rect = (154, 120, 1020, 750)
        d = ImageDraw.Draw(self.img)
        d.rectangle((154, 120, 1019, 749), fill=(132, 175, 242))
        d.rectangle((154, 610, 1019, 749), fill=(170, 169, 133))
        d.rectangle((458, 243, 655, 590), fill=(55, 110, 60))

    def test_locate(self):
        self.assertEqual(v.locate(self.img), self.rect)
        for image in (
            Image.new("RGB", (1280, 720)),
            Image.new("RGB", (1280, 720), (122, 170, 240)),
            self.img.resize((100, 80)),
        ):
            with self.assertRaises(ValueError):
                v.locate(image)

    def test_negative_monitor(self):
        self.assertEqual(v._packed(-1920, 700) & 65535, 65536 - 1920)
        self.assertEqual(v._packed(-1920, -700) >> 16, -700)
        with self.assertRaises(ValueError):
            v._packed(32768, 50)

    def test_safe_origin(self):
        x, y = v._safe_drag(self.img, self.rect, 80, 35)
        self.assertEqual(self.img.getpixel((x, y)), (132, 175, 242))
        for dx in (900, -800):
            with self.assertRaises(ValueError):
                v._safe_drag(self.img, self.rect, dx, 0)
        with self.assertRaises(ValueError):
            v._safe_drag(Image.new("RGB", self.img.size), self.rect, 80, 5)

    def test_identity(self):
        def key():
            return v._token(100, 200, self.img, self.rect)

        before = key()
        self.img.putpixel((175, 135), (0, 0, 0))
        self.assertEqual(key(), before)
        self.img.putpixel((220, 78), (0, 0, 0))
        self.assertNotEqual(key(), before)
        header = key()
        self.img.putpixel((500, 450), (255, 0, 0))
        self.assertNotEqual(key(), header)
        self.assertNotEqual(key(), v._token(101, 200, self.img, self.rect))

    def test_conservative_save(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "view.png"
            v._save(self.img, f)
            with self.assertRaises(FileExistsError):
                v._save(self.img, f)
            with self.assertRaises(ValueError):
                v._save(self.img, f.with_suffix(".jpg"))

    def test_delta(self):
        self.assertEqual(v._delta(self.img, self.img), 0)
        self.assertGreater(v._delta(self.img, Image.new("RGB", self.img.size)), 0.8)
        meta, png = v._report(1, 2, self.img, self.rect, False, 600)
        self.assertEqual(meta["viewport_size"], [866, 630])
        self.assertTrue(png.startswith(b"\x89PNG"))
