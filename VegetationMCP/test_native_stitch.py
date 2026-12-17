"""Synthetic scan tests; no third-party project or personal scan required."""

import base64
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as et

import numpy as np

import mesh
import native_stitch as st


# A small UV-mapped upright prism. No copyrighted samples included in fixtures.
OBJ = """v 1 0 0
v 0 1 0
v -1 0 0
v 0 -1 0
v 1 0 2
v 0 1 2
v -1 0 2
v 0 -1 2
vt 0 0
vt 1 0
vt 1 1
vt 0 1
f 1/1 2/2 6/3 5/4
f 2/1 3/2 7/3 6/4
f 3/1 4/2 8/3 7/4
f 4/1 1/2 5/3 8/4
"""

SPM = """<SpeedTree Version="8"><SceneUnitScale>6</SceneUnitScale>
<Window><Name>Graft.spm</Name></Window>
<Assets>
<Material_v8 ID="13" Name="Trunk"><CutoutMeshID>4</CutoutMeshID></Material_v8>
<Mesh ID="4"><Embedded>false</Embedded><Filename /></Mesh>
</Assets>
<Generators>
<Generator Type="Tree"><GUID>root</GUID><Name>Graft</Name></Generator>
<Generator Type="BranchMesh"><GUID>scan</GUID><Name>Trunk</Name>
<Properties>
<Property><Name>Mesh:Material:0:Material</Name><Value>13</Value></Property>
<Property><Name>Mesh:Material:0:Mesh</Name><Value>-10</Value></Property>
<Property><Name>Mesh:Scale</Name><Value>1</Value></Property>
</Properties><Extra><m_bHasDescendants>false</m_bHasDescendants></Extra></Generator>
<Generator Type="BranchMesh"><GUID>leaves</GUID><Name>Fans</Name></Generator>
</Generators><Links>
<Link><SourceGUID>root</SourceGUID><TargetGUID>scan</TargetGUID><GUID>1</GUID></Link>
<Link><SourceGUID>root</SourceGUID><TargetGUID>leaves</TargetGUID><GUID>2</GUID></Link>
</Links><Nodes><Node Type="Tree"><GUID>a</GUID><GeneratorGUID>root</GeneratorGUID></Node></Nodes></SpeedTree>"""


class StitchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.obj = Path(directory.name) / "scan.obj"
        self.obj.write_text(OBJ)
        self.src = Path(directory.name) / "source.spm"
        self.src.write_text(SPM)
        self.digest = hashlib.sha256(self.src.read_bytes()).hexdigest()
        self.out = self.src.with_name("stitched.spm")

    def run_build(self, base=1, top=4.5, digest=None):
        return st.build(self.src, self.obj, self.out, expected_hash=digest or self.digest,
                        base_m=base, top_m=top)

    def test_fit_and_local_axes(self):
        scan = mesh.read_obj(self.obj)
        scan.pos[:, 0] += .15
        scan.pos[:, 1] -= .4
        center, radius = st._section(scan, 1)
        np.testing.assert_allclose(center, [.15, -.4])
        self.assertTrue(.70 < radius < 1.01)
        with self.assertRaises(ValueError):
            st._section(scan, 2.01)
        asset = et.fromstring('<Mesh><Filename/><Embedded>false</Embedded></Mesh>')
        st._embed(asset, scan)
        d = asset.find("EmbeddedData_v7")
        v = np.frombuffer(base64.b64decode(d.findtext("Vertices")), dtype="<f4").reshape(-1, 37)
        n = len(scan.pos)
        np.testing.assert_allclose(v[:n, :3], scan.pos[:, [1, 0, 2]] * [-1., 1., 1.])
        np.testing.assert_array_equal(np.frombuffer(base64.b64decode(d.findtext("Indices")),
                                                   dtype="<i4"), scan.idx.ravel())

    def test_input_checks_no_write(self):
        with self.assertRaisesRegex(ValueError, "Source changed"):
            self.run_build(digest='stale')
        for base, top in [(0, 5), (2, 4), (1, 1.5), (1, float('inf')), (float('nan'), 5)]:
            with self.assertRaises(ValueError):
                self.run_build(base, top)
        self.assertFalse(self.out.exists())
        self.out.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.run_build()
        self.assertEqual(self.out.read_bytes(), b'keep')

    def test_reject_unknown_groups_and_edits(self):
        for change in [SPM.replace('Fans', 'Custom'), SPM.replace('</Nodes>', '<Node Type="Branch"/></Nodes>')]:
            self.src.write_text(change)
            h = hashlib.sha256(self.src.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                self.run_build(digest=h)
            self.assertFalse(self.out.exists())

    def test_trunk_only_copy(self):
        graph = st.SpeedTreeGraph.load(self.src)
        trunk, mat, removed = st._prepare(graph, mesh.read_obj(self.obj))
        self.assertEqual(trunk.findtext("GUID"), 'scan')
        self.assertEqual(removed, ['Fans'])
        self.assertEqual(mat, 14)
        self.assertEqual(len(graph.root.find("Generators")), 2)
        self.assertAlmostEqual(float(graph.get_property("scan", "Mesh:Scale")), 1 / st.FT)
        self.assertEqual(hashlib.sha256(self.src.read_bytes()).hexdigest(), self.digest)

    @unittest.skipUnless(os.environ.get("DCC_MCP_SPEEDTREE_EXECUTABLE"),
                         "Requires installed Modeler example for template test")
    def test_native_roundtrip(self):
        result = self.run_build()
        self.assertEqual(hashlib.sha256(self.src.read_bytes()).hexdigest(), self.digest)
        self.assertEqual(result["sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertAlmostEqual(result['length_ft'], 3.5 / .3048)
        graph = st.SpeedTreeGraph.load(self.out)
        nodes = graph.root.find("Nodes")
        self.assertEqual([n.get("Type") for n in nodes], ['Tree', 'BranchMesh', 'Stitch', 'Branch'])
        for parent, child in zip(nodes, nodes[1:]):
            self.assertEqual(parent.findtext('GUID'), child.findtext('ParentGUID'))
        self.assertEqual(result['parent_id'], nodes[-1].findtext("GeneratorGUID"))
        self.assertEqual(result['stitch_id'], nodes[-2].findtext("GeneratorGUID"))
        self.assertEqual(graph.get_property(result['parent_id'], 'Materials:Branch:0:Material'), '14')


if __name__ == "__main__":
    unittest.main()
