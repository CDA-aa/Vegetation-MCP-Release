"""Check both stdio servers without bundled art assets. Never changes a user's Codex config."""
import asyncio, json, os, sys, tomllib
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).resolve().parent
EXE=Path(os.environ['DCC_MCP_SPEEDTREE_EXECUTABLE']).resolve(strict=True)
BIN=EXE.parents[1]
os.environ["STROOT"]=str(BIN)
SPM=BIN/"samples/Games/Conifer/Conifer.spm"
EXPECTED={
  "speedtree": [
    "discover_content",
    "discover_templates",
    "edit_graph",
    "export_batch",
    "export_status",
    "inspect_asset",
    "inspect_authoring_catalog",
    "inspect_capabilities",
    "inspect_graph",
    "inspect_preset",
    "inspect_properties",
    "inspect_runtime",
    "inspect_unreal_project",
    "plan_export",
    "plan_import",
    "prepare_bare_project",
    "production_generate",
    "validate_branch_structure",
    "validate_card_planes",
    "validate_obj_budget",
    "validate_obj_pair",
    "verify_export"
  ],
  "vegetation": [
    "inspect_native_assets",
    "edit_native_assets",
    "measure_spine_frames",
    "copy_native_subtree",
    "stitch_native_trunk",
    "build_native_palm",
    "render_native_obj",
    "create_leaf_mesh",
    "create_foliage_texture",
    "analyze_tree_views",
    "compare_tree_views",
    "edit_native_frond",
    "build_leaf_cards",
    "compare_foliage_masks",
    "build_tree",
    "capture_speedtree_viewport",
    "compare_branch_edit",
    "compare_trees",
    "create_recipe",
    "edit_branch_instance",
    "edit_curve_points",
    "inspect_generators",
    "inspect_native_curve",
    "inspect_trunk",
    "list_branch_instances",
    "list_speedtree_windows",
    "move_speedtree_camera",
    "pick_branch",
    "plan_grafts",
    "prepare_branch_map",
    "recipe_schema",
    "render_branch_map",
    "render_tree",
    "verify_tree"
  ]
}
def differences(name,names):
    available=set(names)
    expected=set(EXPECTED[name])
    return "Missing: "+str(sorted(expected-available))+" Extra: "+str(sorted(available-expected))
def require(condition,msg):
    if not condition: raise RuntimeError(msg)
def q(p): return json.dumps(p.as_posix(),ensure_ascii=False)
async def check(name, entry, count):
    args=["-I","-B","-X","utf8",str(entry)]
    cfg=StdioServerParameters(command=sys.executable,args=args,env={"DCC_MCP_SPEEDTREE_EXECUTABLE":str(EXE)})
    async with stdio_client(cfg) as (rx,tx),ClientSession(rx,tx) as s:
        await s.initialize()
        names=sorted(t.name for t in (await s.list_tools()).tools)
        print(name,len(names),", ".join(names))
        require(len(names)==count and set(names)==set(EXPECTED[name]),differences(name,names))
        async def call(tool,**params):
            r=await s.call_tool(tool,params)
            require(not r.isError,tool+" failed: "+str(r.content)[:300])
            return r.structuredContent or json.loads(r.content[0].text)
        if name=="vegetation":
            schema=await call("recipe_schema")
            require(bool(schema),"No recipe schema returned")
        if SPM.is_file():
            if name=="speedtree":
                r=await call("inspect_graph",source_path=str(SPM))
                require(r.get("success",True),"inspect_graph failed")
                print("Modeler sample: inspect_graph OK")
            else:
                r=await call("inspect_generators",project_path=str(SPM))
                require(bool(r["nodes"]),"No sample generators")
                native=await call("inspect_native_assets",project_path=str(SPM))
                require(len(native["generators"])==len(r["nodes"]),"Generator count mismatch")
                print("Modeler sample: generators",len(r["nodes"]))
        else:
            print("SKIP optional sample check: no Conifer.spm")
    return f'[mcp_servers.{name}]\ncommand = {q(Path(sys.executable))}\nargs = {json.dumps(args[:-1]+[entry.as_posix()],ensure_ascii=False)}\n[mcp_servers.{name}.env]\nDCC_MCP_SPEEDTREE_EXECUTABLE = {q(EXE)}\n'
async def main():
    require(EXE.is_file(),"Set the full Modeler executable path")
    for f in ["samples/Games/Conifer/Conifer.spm", "samples/Games/Palm/Palm_Desktop.spm",
              "samples/Learning/Photogrammetry/Oak_Photogrammetry/Stitch.spm",
              "samples/Learning/Photogrammetry/All_Mesh_Tree_Example/Scan_On_Scan_Sample.spm",
              "export_presets/VFX/__FBX.ini"]:
        if not (BIN/f).is_file():print("Missing for rebuild/export:",BIN/f)
    text=await check("speedtree",ROOT/"speedtree_stdio.py",22)
    text+="\n"+await check("vegetation",ROOT/"VegetationMCP/service.py",len(EXPECTED["vegetation"]))
    tomllib.loads(text)
    out=ROOT/"mcp.generated.toml"
    if out.exists() and out.read_text(encoding="utf8")!=text:
        print("Existing generated file retained. Current server blocks below.")
        print(text)
    else:
        if not out.exists(): out.write_text(text,encoding="utf8")
        print("PASS. Generated suggested blocks only:",out)
if __name__=="__main__": asyncio.run(main())
