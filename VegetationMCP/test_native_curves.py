import tempfile
import unittest
import xml.etree.ElementTree as et
from pathlib import Path

import native_curves as c


def spline():
    line = et.Element("Spline", DrawMode="false")
    for x in ["0", "0.5", "1"]:
        point = et.SubElement(line, "ControlPoint")
        for key, value in zip(
            ["X", "Y", "TangentX", "TangentY", "Length"], [x, "1", "1", "0", "0.05"], strict=True
        ):
            et.SubElement(point, key).text = value
    return line


class CurveTests(unittest.TestCase):
    def test_reversible(self):
        line = spline()
        before = et.tostring(line)
        points = c._change(line, c.Insert(op="insert", x=0.32, y=0.25))
        self.assertEqual(points[1]["Y"], 0.25)
        self.assertEqual(points[1]["Length"], 0)
        c._change(line, c.Remove(op="remove", index=2))
        self.assertEqual(et.tostring(line), before)

    def test_endpoints(self):
        for idx in [1, 3, 4]:
            with self.assertRaises(ValueError):
                c._change(spline(), c.Remove(op="remove", index=idx))

    def test_invalid_values(self):
        for x, y in [
            (0, 1),
            (1, 1),
            (0.5, 1),
            (0.5000001, 0),
            (0.2, float("nan")),
            (0.4, float("inf")),
        ]:
            with self.assertRaises(ValueError):
                c._change(spline(), c.Insert(op="insert", x=x, y=y))

    def test_bad_schema(self):
        line = spline()
        line[1].set("unknown", "x")
        with self.assertRaises(ValueError):
            c._read(line)

    def test_multispline(self):
        root = et.fromstring(
            '<Root><Generators><Generator><GUID>a</GUID><Properties><SplineProperty><Name>n</Name><CompoundParentSpline Count="2"/></SplineProperty></Properties></Generator></Generators></Root>'
        )
        g = type("Graph", (), dict(root=root))()
        parent = root.find(".//CompoundParentSpline")
        parent.extend([spline(), spline()])
        self.assertIs(c._locate(g, "a", "n", 2)[0], parent[1])
        for index in [0, 3]:
            with self.assertRaises(ValueError):
                c._locate(g, "a", "n", index)
        parent[0].set("DrawMode", "true")
        with self.assertRaises(ValueError):
            c._locate(g, "a", "n", 1)

    def test_stale_hash_and_collision(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tree.spm"
            f.write_bytes(b"keep")
            with patch.object(c, "_load") as fake:
                fake.return_value.source_hash = "ok"
                fake.return_value.source = f
                for dest, digest in [
                    (f, "ok"),
                    (f.with_name("other.spm"), "stale"),
                    (f.parent / "else" / "new.spm", "ok"),
                ]:
                    with self.assertRaises(ValueError):
                        c.edit(f, dest, "a", "n", 1, digest, [c.Insert(op="insert", x=0.3, y=0.5)])
                self.assertEqual(f.read_bytes(), b"keep")
                fake.return_value.save.assert_not_called()
