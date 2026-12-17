"""Copy-on-write native SpeedTree tools for the vegetation MCP."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal

from dcc_mcp_speedtree.graph import SpeedTreeGraph
from mcp.types import ToolAnnotations

import materials
import native_palm
import native_preview
import native_stitch
import native_subtree
from vendor_met import graph_assets, graph_view, leaf_mesh, reference, spines, textures


def local(value):
    p = Path(value)
    if not p.is_absolute() or str(p).startswith(chr(92)*2) or ':' in str(p)[len(p.drive):]:
        raise ValueError('Use a local absolute path without streams')
    return p


def fresh(value):
    p = local(value)
    if p.exists() or p.is_symlink():
        raise FileExistsError('Output already exists. Choose a new name.')
    return p


def load(project_path, expected_hash=None):
    src = local(project_path).resolve(strict=True)
    if src.suffix.lower() != '.spm':
        raise ValueError('Use a saved .spm project')
    graph = SpeedTreeGraph.load(src)
    if expected_hash is not None and graph.source_hash != expected_hash:
        raise ValueError('Source changed. Inspect the saved file again.')
    return graph


def save(graph, output_path):
    out = fresh(output_path)
    if out.resolve().parent != graph.source.parent or out.suffix.lower() != '.spm':
        raise ValueError('Keep the new .spm beside its source to preserve relative paths')
    name = graph.root.find('Window/Name')
    if name is not None:
        name.text = out.name
    result = graph.save(out)
    checked = load(str(out), result['sha256'])
    checked.validate()
    return result, checked


def inspect_native_assets(project_path: str) -> dict:
    """Inspect SPM or STT materials, texture and mesh IDs, links and saved node starts.
    Procedural instances appear only when stored by Modeler. Use the returned hash for edits.
    """
    graph = SpeedTreeGraph.load(local(project_path))
    info = graph.inspect()
    return dict(**graph_assets.describe(graph), source_hash=graph.source_hash,
                generators=info['generators'], links=info['links'],
                node_starts=graph_view.node_positions(graph))


def edit_native_assets(project_path: str, output_path: str, expected_hash: str,
                       operations: list[dict]) -> dict:
    """Apply 1..128 native operations in order to a new sibling SPM. Inspect first.
    add_material(name,two_sided,color_texture,opacity_texture,normal_texture,gloss_texture,...)
    add_material_set(name,members=[{material,weight}]), set_material(node_id,material,slot,group),
    add_mesh(name,path to OBJ), set_mesh(node_id,mesh,slot), set_curve(node_id,name,points,
    component=ProfileSpline), set_view(azimuth,elevation,distance,target,projection,...),
    draw_spine(node_id,frame,points,percent, or probe=true for one saved Branch instance).
    Use name or numeric ID for material/mesh. Curve replaces all points and resets tangents.
    """
    graph = load(project_path, expected_hash)
    if not 1 <= len(operations) <= 128:
        raise ValueError('Supply 1..128 operations')
    commands = {**graph_assets.OPERATIONS, **graph_view.OPERATIONS, **spines.OPERATIONS}
    receipts = []
    for raw in operations:
        op = dict(raw)
        kind = op.get('op')
        if kind not in commands:
            raise ValueError('Unknown operation. Choose '+', '.join(commands))
        handler, allowed = commands[kind]
        if set(op) - allowed - {'op'}:
            raise ValueError('Unexpected fields for '+kind)
        for k in set(op) & (set(graph_assets.TEXTURE_FIELDS) | {'path'}):
            op[k] = str(local(op[k]).resolve(strict=True))
        if kind == 'draw_spine' and graph._node(op['node_id']).get('Type') != 'Branch':
            raise ValueError('Hand-drawn spines require one saved native Branch')
        json.dumps(op, allow_nan=False)
        receipts.append(handler(graph, op))
    result, _ = save(graph, output_path)
    return dict(**result, operations=receipts)


def measure_spine_frames(project_path: str, generator_ids: list[str]) -> dict:
    """Measure saved, single-instance native Branch frames using the fork's Probe leaf workflow.
    Requires Modeler-saved probe instances. Review fit errors before draw_spine.
    """
    graph = load(project_path)
    if not 1 <= len(generator_ids) <= 24:
        raise ValueError('Provide 1..24 generator IDs')
    for generator in generator_ids:
        if graph._node(generator).get('Type') != 'Branch':
            raise ValueError('Choose a saved Branch with a probe child')
    return dict(source_hash=graph.source_hash, frames=spines.measure_frames(graph, generator_ids))


def copy_native_subtree(project_path: str, output_path: str, expected_hash: str,
                        root_id: str, parent_id: str, prefix: str, template_path: str | None = None,
                        template_hash: str | None = None) -> dict:
    """Copy a generator subtree to parent_id, optionally from an SPM/STT with known template_hash.
    Use inspect_native_assets on both files. Omit the template for a same-file copy.
    Remap assets and links, leave original manual offsets in place. No instance-edit migration.
    """
    graph = load(project_path, expected_hash)
    template = local(template_path).resolve(strict=True) if template_path else None
    if template and (not template_hash or SpeedTreeGraph.load(template).source_hash != template_hash):
        raise ValueError('Inspect the saved template hash first')
    receipt = native_subtree.transplant(graph, template, root_id, parent_id, prefix)
    if template and receipt['template_hash'] != template_hash:
        raise ValueError('Template changed while preparing import')
    result, _ = save(graph, output_path)
    return {**receipt, **result}


def stitch_native_trunk(project_path: str, output_path: str, trunk_obj: str, expected_hash: str,
                        base_m: float, top_m: float) -> dict:
    """Build a trunk-only copy using Mesh -> Stitch -> Branch. Input must be a standard graft,
    with a matching, upright Z-up metre scan OBJ. The seam trims the scan. Returns parent_id.
    The merged crown is dropped in the copy. Inspect with Modeler export before adding leaves.
    """
    return native_stitch.build(local(project_path), local(trunk_obj), fresh(output_path),
                               expected_hash=expected_hash, base_m=base_m, top_m=top_m)


def build_native_palm(project_path: str, output_path: str, recipe_path: str, expected_hash: str,
                      parent_id: str | None = None, base_m: float = 0.0, top_m: float = 15.0,
                      metres_per_unit: float = .3048) -> dict:
    """Fit each palm recipe layer to an editable Branch -> Frond pair, using installed Palm_Desktop.
    Supply a stitched trunk parent_id and its base/top in metres, or omit parent_id to replace
    the merged crown on a calibrated three-mesh graft using a hidden guide. New SPM only.
    Preserves layer controls, not exact per-leaf transforms. Inspect and export to verify.
    """
    return native_palm.build(local(project_path), local(recipe_path), fresh(output_path),
                             expected_hash=expected_hash, parent_id=parent_id,
                             base_m=base_m, top_m=top_m, metres_per_unit=metres_per_unit)


def render_native_obj(obj_path: str, output_directory: str, angles: list[int],
                      size: int = 1024) -> dict:
    """Preview a Modeler OBJ export with per-material PNG textures. Not a live screenshot."""
    return native_preview.render_obj(local(obj_path), fresh(output_directory), angles, size)


def create_leaf_mesh(output_path: str, leaves: int = 7, length: float = 1., width: float = .32,
                     spread: float = 55., droop: float = .15, fold: float = .25, point: float = .8,
                     segments: int = 5, rings: int = 1) -> dict:
    """Write a new procedural rosette OBJ. Use edit_native_assets add_mesh to embed it."""
    return leaf_mesh.create_leaf_mesh(str(fresh(output_path)), leaves=leaves, length=length,
        width=width, spread=spread, droop=droop, fold=fold, point=point, segments=segments, rings=rings)


def create_foliage_texture(output_path: str, kind: Literal['leaf','ridges','streaks','gradient'],
                           base: list[float], accent: list[float] | None = None,
                           highlight: list[float] | None = None, normal_path: str | None = None,
                           width: int = 256, height: int = 512, seed: int = 1) -> dict:
    """Write a procedural leaf or bark PNG with RGB components in 0..1. Optional normal for leaf/ridges."""
    target = fresh(output_path)
    normal = fresh(normal_path) if normal_path else None
    if normal and (normal.resolve() == target.resolve() or kind not in {'leaf','ridges'}):
        raise ValueError('Use a different normal path for leaf/ridges')
    return textures.create_texture(str(target), kind, base, accent=accent, highlight=highlight,
                                   normal_path=str(normal) if normal else None,
                                   width=width, height=height, seed=seed)


def analyze_tree_views(views: list[dict], tree_height: float = 22.) -> dict:
    """Analyze 1..4 isolated tree images. Each view has reference (absolute path), optional
    crop [x0,y0,x1,y1] and label. front and side allow an approximate skeleton, not SPM recovery.
    """
    if not math.isfinite(tree_height) or tree_height <= 0:
        raise ValueError('Use a positive finite height')
    for v in views:
        local(v['reference'])
    return reference.analyze_views(views, tree_height=tree_height)


def compare_tree_views(views: list[dict], output_directory: str) -> dict:
    """Fit isolated reference/render pairs for shape comparison, writing a new folder.
    Each view needs reference and render paths, with optional label, reference_crop or
    render_crop [left,top,right,bottom]. Use a simple flat background without overlays.
    Use compare_foliage_masks instead for fixed-framing scale comparisons.
    """
    if not 1 <= len(views) <= 4:
        raise ValueError('Use 1..4 view pairs')
    for v in views:
        local(v['reference'])
        local(v['render'])
    return reference.compare_views(views, str(fresh(output_directory)))


def edit_native_frond(
    project_path: str,
    output_path: str,
    expected_hash: str,
    generator_id: str,
    width_profile: list[list[float]] | None = None,
    base_color: str | None = None,
    new_material_name: str | None = None,
) -> dict:
    """Edit one existing native Frond generator by ID, using inspect_native_assets first.
    Write an unused sibling SPM. Width replaces the entire width profile, with zero
    tangent lengths and multipliers at 0..1. Optionally create a two-sided material
    from a color image and matching opacity/normal/gloss files for slot 0 (default
    mesh only). Verify geometry by reloading/exporting in Modeler. No live edits.
    """
    src = local(project_path).resolve(strict=True)
    dest = local(output_path)
    if (src.suffix.lower() != '.spm' or dest.suffix.lower() != '.spm'
            or dest.exists() or dest.is_symlink() or dest.resolve().parent != src.parent
            or ':' in dest.name):
        raise ValueError('Use a new .spm file beside the source .spm')
    graph = SpeedTreeGraph.load(src)
    if not expected_hash or expected_hash != graph.source_hash:
        raise ValueError('Source changed. Inspect the saved project again.')
    if not any(n['type'] == 'Frond' and n['id'] == generator_id
               for n in graph.inspect()['generators']):
        raise ValueError('Select one native Frond generator ID, not a merged mesh')
    if bool(base_color) != bool(new_material_name) or (width_profile is None and not base_color):
        raise ValueError('Supply a width profile, or both color and a new material name')
    edits = []
    if width_profile is not None:
        if (not width_profile or any(len(point) != 2 or point[1] < 0 for point in width_profile)
                or width_profile[0][0] != 0 or width_profile[-1][0] != 1):
            raise ValueError('Use nonnegative [x,width] samples spanning x=0 to x=1')
        edits.append(graph_assets.set_curve(graph, dict(node_id=generator_id,
            name='Shape:Scale:Width', points=width_profile)))
    if base_color:
        if graph.get_property(generator_id, 'Material:Frond:0:Mesh') != '-10':
            raise ValueError('Custom mesh in use. This tool only replaces default-card materials.')
        maps = materials.discover(local(base_color), True)
        fields = {0:'color_texture', 1:'opacity_texture', 2:'normal_texture', 3:'gloss_texture'}
        files = {slot:str(maps[i][0]) for i,slot in fields.items() if i in maps}
        mat = graph_assets.add_material(graph, dict(name=new_material_name, two_sided=True, **files))
        edits.extend((mat, graph_assets.set_material(graph, dict(node_id=generator_id,
            material=mat['material_id'], group='Material:Frond'))))
    result, checked = save(graph, output_path)
    if base_color and int(checked.get_property(generator_id, 'Material:Frond:0:Material')) != mat['material_id']:
        raise ValueError('Material ID mismatch after save')
    if width_profile is not None:
        node = checked._node(generator_id)
        prop, = [p for p in node.find('Properties') if p.findtext('Name') == 'Shape:Scale:Width']
        saved = [[float(p.findtext(c)) for c in ('X','Y')] for p in prop.findall('ProfileSpline/ControlPoint')]
        if saved != width_profile:
            raise ValueError('Width profile mismatch after save')
    return dict(**result, edits=edits, verified_file=True)


READ_TOOLS = (inspect_native_assets, measure_spine_frames, analyze_tree_views)
WRITE_TOOLS = (edit_native_assets, copy_native_subtree, stitch_native_trunk,
               build_native_palm, render_native_obj, create_leaf_mesh,
               create_foliage_texture, compare_tree_views, edit_native_frond)


def register(app):
    for fn in READ_TOOLS + WRITE_TOOLS:
        read = fn in READ_TOOLS
        app.tool(annotations=ToolAnnotations(readOnlyHint=read, destructiveHint=False,
                 openWorldHint=False, idempotentHint=read))(fn)
