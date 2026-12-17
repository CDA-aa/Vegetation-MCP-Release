# ruff: noqa: E402 -- bootstrap the isolated runtime before importing the local modules
"""Use with python -I service.py. stdio transport with optional Windows viewport tools."""

import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
if (HOME.parent / "preview_lib").is_dir():
    sys.path.append(str(HOME.parent / "preview_lib"))
import json
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations

import branch_instances
import branch_map
import engine
import foliage_masks
import live_view
import native_curves
import native_tools
import settings

app = FastMCP(
    "vegetation",
    instructions="Use local absolute paths. For an editable palm use inspect_native_assets, stitch_native_trunk, then build_native_palm on the returned parent and edit_native_frond or edit_native_assets. Use fresh output names and current source hashes. Verify with Modeler export. For mesh grafting inspect the recipe and surface anchors before building. Use list_branch_instances for stored Branch edits. For visual selection use prepare_branch_map, official OBJ export and render_branch_map, then pick_branch. Windows live tools capture and navigate only. Verify the active tab and frame before moving. Model edits remain file-based. Z-up after optional Y-up conversion.",
)
read = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, openWorldHint=False, idempotentHint=True
)
create = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=False
)


def absolute(s):
    p = Path(s)
    if not p.is_absolute() or str(p).startswith(chr(92) * 2):
        raise ValueError("Use a local absolute path")
    return p


@app.tool(annotations=read)
def recipe_schema() -> dict:
    """Get recipe schema for a UV-mapped OBJ. Use foliage for branching or palm.palette and palm.layers for curved fan palms. Palm pivots use bottom-left UVs. Stem and blade dimensions use imported units. Heights are fractions, angles are degrees. Textures use sibling maps."""
    return settings.Recipe.model_json_schema()


@app.tool(annotations=read)
def inspect_trunk(obj_path: str, material: str | None = None, up: str = "Z") -> dict:
    """Inspect triangulated OBJ bounds and face count. Select one material from a multi-material OBJ."""
    return engine.mesh.read_obj(absolute(obj_path), material, up).stats()


@app.tool(annotations=read)
def plan_grafts(recipe_path: str) -> dict:
    """Validate a JSON recipe, resolve maps and report each surface anchor, face and snap distance. No files created."""
    return engine.describe(absolute(recipe_path))


@app.tool(annotations=create)
def build_tree(recipe_path: str, output_directory: str) -> dict:
    """Build a new embedded mesh SPM from a branching or layered palm recipe. Pack palm maps, run Modeler OBJ export, validate and preview. Always specify an unused directory."""
    return engine.build(absolute(recipe_path), absolute(output_directory))


@app.tool(annotations=read)
def verify_tree(directory: str) -> dict:
    """Check a vegetation build against group counts, textures, hashes, budget and bounds."""
    return engine.check(absolute(directory))


@app.tool(annotations=create)
def render_tree(
    directory: str,
    output_directory: str,
    angles: list[int],
    size: int = 1024,
    wood_only: bool = False,
    crown_only: bool = False,
) -> list[str]:
    """Render exported geometry at 1-8 azimuths in a fresh folder. Hide foliage or frame the crown."""
    return engine.render_existing(
        absolute(directory), absolute(output_directory), angles, size, wood_only, crown_only
    )


@app.tool(annotations=read)
def inspect_generators(project_path: str, properties: list[str] | None = None) -> dict:
    """Read SPM/STT generator inventory and selected scalar properties in one parse."""
    return engine.batch(absolute(project_path), properties or [])


@app.tool(annotations=create)
def create_recipe(recipe_path: str, recipe: settings.Recipe) -> dict:
    """Save a new JSON recipe safely. Relative asset paths resolve against the new recipe's directory. Do not overwrite inputs."""
    p = absolute(recipe_path)
    if p.suffix.lower() != ".json":
        raise ValueError("Use a new .json file")
    engine.write(p, recipe.model_dump(exclude_none=True))
    return {"path": str(p)}


@app.tool(annotations=read)
def compare_trees(first_directory: str, second_directory: str) -> dict:
    """Compare two verified builds in the same coordinate system. Return triangle totals and 8-view projection IoU for full and bare trees, not a perceptual quality score."""
    return engine.compare(absolute(first_directory), absolute(second_directory))


@app.tool(annotations=read)
def inspect_native_curve(
    project_path: str, node_id: str, property_name: str, spline_index: int = 1
) -> dict:
    """Read a native SPM CompoundParentSpline by generator GUID and exact property. Indices start at 1. Returns points, sibling count and source_hash for editing."""
    return native_curves.inspect_curve(absolute(project_path), node_id, property_name, spline_index)


@app.tool(annotations=create)
def edit_curve_points(
    project_path: str,
    output_path: str,
    node_id: str,
    property_name: str,
    expected_hash: str,
    actions: list[native_curves.Insert | native_curves.Remove],
    spline_index: int = 1,
) -> dict:
    """Insert {op:insert,x:0.5,y:0.8} or remove {op:remove,index:2} on a native SPM parent curve. Use inspect_native_curve first. Operations run in order, 1-based. Insertions have zero tangent and length. Supply an unused sibling .spm and verify via Modeler export. Existing scalar edits use speedtree.edit_graph."""
    return native_curves.edit(
        absolute(project_path),
        absolute(output_path),
        node_id,
        property_name,
        spline_index,
        expected_hash,
        actions,
    )


@app.tool(annotations=read)
def list_branch_instances(
    project_path: str,
    generator_id: str | None = None,
    parent_id: str | None = None,
    start: int = 0,
    limit: int = 60,
) -> dict:
    """List stored Branch instances, generator and parent IDs, offsets and source_hash. Filter by generator GUID or parent instance. Labels may be stale. Locate branches via a pruned probe and official export."""
    return branch_instances.inventory(absolute(project_path), generator_id, parent_id, start, limit)


@app.tool(annotations=create)
def edit_branch_instance(
    project_path: str,
    output_path: str,
    instance_id: str,
    expected_hash: str,
    change: branch_instances.BranchEdit,
) -> dict:
    """Set native offsets on one Branch GUID from list_branch_instances. Values are offsets from generator, not incremental. Zero clears an offset. pruned=true masks the branch and descendants. Save to an unused sibling SPM and verify by Modeler export."""
    return branch_instances.edit(
        absolute(project_path), absolute(output_path), instance_id, expected_hash, change
    )


@app.tool(annotations=read)
def compare_branch_edit(original_obj: str, pruned_obj: str, edited_obj: str) -> dict:
    """Check retained triangle positions and materials against a matching prune probe. Supply three same-preset Modeler OBJs from the same source. No UV, normals, winding or added triangle attribution checks."""
    return branch_instances.compare(
        absolute(original_obj), absolute(pruned_obj), absolute(edited_obj)
    )


@app.tool(annotations=create)
def prepare_branch_map(
    project_path: str,
    output_directory: str,
    generator_id: str,
    expected_hash: str,
    parent_id: str | None = None,
) -> dict:
    """Generate sibling prune probes for visual picking of 1-200 stored Branch instances. Supply a new directory and list_branch_instances hash. Use original speedtree.export_batch OBJ on returned source_paths in order, then verify_export."""
    return branch_map.prepare(
        absolute(project_path), absolute(output_directory), generator_id, expected_hash, parent_id
    )


@app.tool(annotations=create)
def render_branch_map(
    plan_path: str, manifest_path: str, output_directory: str, angles: list[int] | None = None
) -> dict:
    """Decode verified probe exports into a standalone interactive Pick.html, 1024-square numbered PNGs and map.json. Use a fresh output directory. Only mapped geometry is selectable."""
    return branch_map.render(
        absolute(plan_path),
        absolute(manifest_path),
        absolute(output_directory),
        [36, 126, 216, 306] if angles is None else angles,
    )


@app.tool(annotations=read)
def pick_branch(
    project_path: str,
    map_path: str,
    number: int | None = None,
    angle: int | None = None,
    x: int | None = None,
    y: int | None = None,
) -> dict:
    """Resolve a map number OR an angle plus exact top-left pixel x,y to the original Branch instance GUID and hash. Check using a single pruned copy and Modeler export. Stale maps rejected."""
    return branch_map.pick(absolute(project_path), absolute(map_path), number, angle, x, y)


def _view_response(pair):
    import base64

    metadata, png = pair
    return CallToolResult(
        content=[
            TextContent(type="text", text=json.dumps(metadata)),
            ImageContent(
                type="image", mimeType="image/png", data=base64.b64encode(png).decode("ascii")
            ),
        ],
        structuredContent=metadata,
    )


@app.tool(annotations=read)
def list_speedtree_windows() -> dict:
    """Discover visible Qt windows owned by the configured Windows SpeedTree Modeler process. No activation or input."""
    return live_view.discover()


@app.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=False
    )
)
def capture_speedtree_viewport(
    pid: int,
    window_handle: int,
    include_window: bool = False,
    width: int = 1100,
    save_path: str | None = None,
) -> CallToolResult:
    """Return a real window or viewport PNG plus frame_token. Use include_window first to verify active project, standard dark UI and sky. Optional unused absolute PNG path saves at native resolution. No activation."""
    return _view_response(
        live_view.capture(
            pid,
            window_handle,
            include_window,
            width,
            absolute(save_path) if save_path is not None else None,
        )
    )


@app.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=False
    )
)
def move_speedtree_camera(
    pid: int,
    window_handle: int,
    frame_token: str,
    mode: Literal["orbit", "pan", "zoom", "frame"],
    dx: int = 0,
    dy: int = 0,
    steps: int = 0,
    width: int = 1100,
) -> CallToolResult:
    """Activate the verified live SpeedTree window and navigate its standard Tree Window. Check tab, default navigation and no editing tool first. Orbit/pan by dx,dy client pixels. Zoom by steps (+1..3 in, negative out on tested setup). Frame double-clicks empty sky. Returns fresh image and observed change; verify visually. Do not retry blindly."""
    return _view_response(
        live_view.navigate(pid, window_handle, frame_token, mode, dx, dy, steps, width)
    )


native_tools.register(app)
foliage_masks.register(app)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        app.run(transport="stdio")
    else:
        fn = {
            "plan": plan_grafts,
            "build": build_tree,
            "verify": verify_tree,
            "schema": recipe_schema,
        }[sys.argv[1]]
        print(
            json.dumps(
                fn(*[str(Path(s).resolve()) for s in sys.argv[2:]]), ensure_ascii=False, indent=2
            )
        )
