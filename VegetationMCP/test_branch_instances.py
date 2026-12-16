import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import branch_instances as b


class Tests(unittest.TestCase):
    def setUp(self):
        self.n = ET.fromstring("<Node><Extra><m_bDeleted>false</m_bDeleted></Extra></Node>")
        self.g = ET.fromstring("<Generator><Properties/></Generator>")
        for name in b.PROPS.values():
            p = ET.SubElement(self.g.find("Properties"), "Property")
            ET.SubElement(p, "Name").text = name

    def run_edit(self, **kwargs):
        return b._modify(self.n, self.g, b.BranchEdit(**kwargs))

    def test_restore(self):
        before = ET.tostring(self.n)
        s = self.run_edit(start_angle=0.14, gravity=-0.2, relative_length=-0.1, pruned=True)
        self.assertTrue(s["pruned"])
        self.assertAlmostEqual(s["offsets"]["gravity"], -0.2)
        s = self.run_edit(start_angle=0, relative_length=-0.25)
        self.assertEqual(s["offsets"]["relative_length"], -0.25)
        self.assertAlmostEqual(s["offsets"]["gravity"], -0.2)
        self.run_edit(relative_length=0, gravity=0, pruned=False)
        self.assertEqual(before, ET.tostring(self.n))

    def test_keep_rotation(self):
        self.run_edit(start_angle=0.11)
        self.n.find("Extra/Edits").append(ET.fromstring('<Edit offset="1034147593"/>'))
        self.n.find("Extra/Indices").append(ET.fromstring('<rotation index="1"/>'))
        self.run_edit(start_angle=0)
        self.assertEqual(self.n.find("Extra/Indices/rotation").get("index"), "0")
        self.assertEqual(self.n.find("Extra/Edits/Edit").get("offset"), "1034147593")

    def test_reject_inputs(self):
        for kw in ({}, {"start_angle": float("nan")}, {"gravity": 2}, {"pruned": "no"}, {"bad": 1}):
            with self.assertRaises(ValueError):
                self.run_edit(**kw)

    def test_broken_indices(self):
        self.run_edit(gravity=0.1)
        self.n.find("Extra/Indices/derived").set("index", "2")
        with self.assertRaises(ValueError):
            self.run_edit(gravity=0.4)

    def test_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            p, q, r = [Path(folder) / (k + ".obj") for k in "pqr"]
            v = "v 1 2 3\nv 2 3 4\nv 2 4 5\n"
            face = "f 1 2 3\n"
            p.write_text(v + face * 2)
            q.write_text(v + face)
            r.write_text(v + face + "usemtl x\n" + face)
            self.assertTrue(b.compare(p, q, r)["outside_retained"])
            r.write_text(v + "usemtl x\n" + face)
            self.assertEqual(b.compare(p, q, r)["missing_outside"], 1)
            self.assertFalse(b.compare(q, p, r)["reference_subset"])
