import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from dcc_mcp_speedtree.graph import GraphError, SpeedTreeGraph

from native_subtree import transplant


def document():
    return ET.fromstring("""
    <SpeedTree Version="8">
      <Assets>
        <Material_v8 ID="1" Name="Mat"><IsGroup>true</IsGroup>
          <Members><Member><ID>3</ID><Weight>1</Weight></Member></Members>
        </Material_v8>
        <Material_v8 ID="3" Name="Leaves"><CutoutMeshID>1</CutoutMeshID>
          <Map Name="Opacity"><TexFilename>a.png</TexFilename></Map>
          <SupplementalCutoutMeshIDs><CutoutMesh ID="2"/></SupplementalCutoutMeshIDs>
          <BackMaterialID>4</BackMaterialID>
        </Material_v8>
        <Material_v8 ID="4" Name="Back"><CutoutMeshID>-1</CutoutMeshID></Material_v8>
        <Mesh ID="1" Name="Blade"><Cutout MaterialID="3"/><MoreLodsMeshID>2</MoreLodsMeshID></Mesh>
        <Mesh ID="2" Name="Blade LOD"><Embedded>true</Embedded></Mesh>
        <Roughness ID="1" Name="Detail"><Filename>a.png</Filename></Roughness>
      </Assets>
      <Generators>
        <Generator Type="Tree"><GUID>r</GUID><Name>Root</Name><Level>0</Level></Generator>
        <Generator Type="Branch"><GUID>b</GUID><Name>Stems</Name><Level>1</Level>
          <Extra><m_nOrderValue>1</m_nOrderValue><m_bHasDescendants>true</m_bHasDescendants></Extra>
          <Properties>
            <Property><Name>Displacement:Source</Name><Value>1</Value></Property>
            <Property><Name>Materials:Branch:0:Material</Name><Value>4</Value></Property>
          </Properties>
        </Generator>
        <Generator Type="Frond"><GUID>f</GUID><Name>Fan</Name><Level>2</Level>
          <Properties>
            <Property><Name>Material:Frond:0:Material</Name><Value>1</Value></Property>
            <Property><Name>Material:Frond:0:Mesh</Name><Value>-10</Value></Property>
          </Properties>
        </Generator>
        <Generator Type="Leaf Mesh"><GUID>l</GUID><Name>Fan</Name><Level>2</Level>
          <Properties>
            <Property><Name>Leaves:Type:0:Material</Name><Value>3</Value></Property>
            <Property><Name>Leaves:Type:0:Mesh</Name><Value>1</Value></Property>
          </Properties>
        </Generator>
      </Generators>
      <Links>
        <Link><GUID>rb</GUID><SourceGUID>r</SourceGUID><TargetGUID>b</TargetGUID>
          <Name>Root-&gt;Stems</Name><Hidden>true</Hidden></Link>
        <Link><GUID>bf</GUID><SourceGUID>b</SourceGUID><TargetGUID>f</TargetGUID>
          <Name>Stems-&gt;Fan</Name><Extra><Order>123</Order></Extra></Link>
        <Link><GUID>bl</GUID><SourceGUID>b</SourceGUID><TargetGUID>l</TargetGUID></Link>
      </Links>
      <Nodes><Node Type="Branch"><GeneratorGUID>b</GeneratorGUID>
        <Extra><Edits><Edit offset="14"/></Edits></Extra>
      </Node></Nodes>
    </SpeedTree>
    """)


class SubtreeTests(unittest.TestCase):
    def test_local_duplicate_keeps_existing_nodes_and_assets(self):
        g = SpeedTreeGraph(document())
        protected = [ET.tostring(g.root.find(tag)) for tag in ("Nodes", "Assets")]
        rec = transplant(g, None, "b", "b", "")
        g.validate()
        self.assertEqual(len(g._generators()), 7)
        self.assertEqual(len(g._links()), 6)
        self.assertEqual(protected, [ET.tostring(g.root.find(t)) for t in ("Nodes", "Assets")])
        self.assertEqual(rec["skipped_instance_edits"], 1)
        self.assertEqual(len(set(rec["names"].values())), 3)
        self.assertEqual(rec["names"]["b"], "Stems 2")
        self.assertEqual(rec["assets"], {})
        first, second, third = g._links()[-3:]
        self.assertEqual(first.findtext("Hidden"), "true")
        self.assertEqual(first.findtext("SourceGUID"), "b")
        self.assertEqual(second.findtext("Extra/Order"), "123")
        for link in second, third:
            self.assertEqual(link.findtext("SourceGUID"), rec["root_id"])
            self.assertEqual(g._node(link.findtext("TargetGUID")).findtext("Level"), "3")
        self.assertEqual(g.get_property(rec["id_map"]["f"], "Material:Frond:0:Material"), "1")

    def test_import_with_id_collision_and_cyclic_cutout(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            original = folder / "source.spm"
            texture = folder / "a.png"
            texture.touch()
            SpeedTreeGraph(document()).save(original)
            g = SpeedTreeGraph(document())
            original_assets = [ET.tostring(m) for m in g.root.find("Assets")]
            rec = transplant(g, original, "b", "r", "")
            self.assertEqual(rec["template_hash"], SpeedTreeGraph.load(original).source_hash)
            dest = folder / "result.spm"
            g.save(dest)
            g = SpeedTreeGraph.load(dest)
            mat = rec["assets"]["Material_v8"]
            mesh = rec["assets"]["Mesh"]
            rough = rec["assets"]["Roughness"]
            self.assertEqual(len(set([*mat.values(), *mesh.values(), *rough.values()])), 6)
            self.assertTrue(all(i > 4 for i in [*mat.values(), *mesh.values(), *rough.values()]))
            self.assertEqual(len(g.root.find("Assets")), 12)
            for asset in original_assets:
                self.assertIn(asset, [ET.tostring(e) for e in g.root.find("Assets")])
            self.assertEqual(g.get_property(rec["root_id"], "Displacement:Source"), str(rough["1"]))
            self.assertEqual(g.get_property(rec["id_map"]["l"], "Leaves:Type:0:Mesh"), str(mesh["1"]))
            self.assertEqual(g.get_property(rec["id_map"]["f"], "Material:Frond:0:Mesh"), "-10")
            assets = g.root.find("Assets")
            group = assets.find(f"Material_v8[@ID='{mat['1']}']")
            leaf = assets.find(f"Material_v8[@ID='{mat['3']}']")
            blade = assets.find(f"Mesh[@ID='{mesh['1']}']")
            self.assertEqual(group.findtext("Members/Member/ID"), str(mat["3"]))
            self.assertEqual(leaf.findtext("Map/TexFilename"), texture.resolve().as_posix())
            self.assertEqual(leaf.findtext("CutoutMeshID"), str(mesh["1"]))
            self.assertEqual(leaf.findtext("BackMaterialID"), str(mat["4"]))
            self.assertEqual(blade.find("Cutout").get("MaterialID"), str(mat["3"]))
            self.assertEqual(blade.findtext("MoreLodsMeshID"), str(mesh["2"]))
            extra = leaf.find("SupplementalCutoutMeshIDs/CutoutMesh")
            self.assertEqual(extra.get("ID"), str(mesh["2"]))

    def test_unknown_or_missing_references_are_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "source.spm"
            SpeedTreeGraph(document()).save(source)
            g = SpeedTreeGraph(document())
            before = ET.tostring(g.root)
            with self.assertRaises(FileNotFoundError):
                transplant(g, source, "b", "r", "")
            self.assertEqual(before, ET.tostring(g.root))
            (folder / "a.png").touch()
            other = document()
            other.find("Assets/Material_v8/Members/Member/ID").text = "404"
            source = folder / "missing.spm"
            SpeedTreeGraph(other).save(source)
            with self.assertRaisesRegex(GraphError, "Unresolved"):
                transplant(g, source, "b", "r", "")
            self.assertEqual(before, ET.tostring(g.root))

    def test_invalid_requests_preserve_destination(self):
        g = SpeedTreeGraph(document())
        before = ET.tostring(g.root)
        for root, parent in [("r", "b"), ("f", "r"), ("b", "bad"), ("unknown", "b")]:
            with self.assertRaises(GraphError):
                transplant(g, None, root, parent, "X ")
            self.assertEqual(before, ET.tostring(g.root))
        g.apply([dict(op="connect", source_id="r", target_id="l")])
        with self.assertRaisesRegex(GraphError, "Shared parents"):
            transplant(g, None, "b", "r", "")

    def test_stt_link_without_existing_incoming_edge(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frond.stt"
            path.write_text(
                '<SpeedTree Version="5"><Generators><Generator Type="Frond">'
                "<GUID>f</GUID><Name>Leaf</Name></Generator></Generators></SpeedTree>"
            )
            target = SpeedTreeGraph(document())
            rec = transplant(target, path, "f", "b", "Outer ")
            self.assertEqual(rec["names"]["f"], "Outer Leaf")
            self.assertEqual(target._links()[-1].findtext("TargetGUID"), rec["root_id"])

    def test_installed_palm(self):
        exe = os.environ.get("DCC_MCP_SPEEDTREE_EXECUTABLE")
        if not exe:
            self.skipTest("SpeedTree not configured")
        root = Path(exe).parents[1]
        sample = root / "samples/Games/Palm/Palm_Desktop.spm"
        blank = root / "tree_templates/Games/Blank.spm"
        if not sample.is_file() or not blank.is_file():
            self.skipTest("Palm sample unavailable")
        g = SpeedTreeGraph.load(blank)
        origin = SpeedTreeGraph.load(sample)
        shoot = next(n for n in origin._generators() if n.findtext("Name") == "Frond Shoots")
        parent, = g._generators()
        rec = transplant(g, sample, shoot.findtext("GUID"), parent.findtext("GUID"), "Test ")
        self.assertEqual(len(rec["id_map"]), 2)
        self.assertTrue(rec["assets"]["Material_v8"])
        for texture in g.root.findall("Assets//TexFilename"):
            if texture.text:
                self.assertTrue(Path(texture.text).is_absolute())
        g.validate()


if __name__ == "__main__":
    unittest.main()
