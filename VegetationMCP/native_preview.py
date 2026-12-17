"""Read back named native Modeler material groups, including separate foliage sets."""
from pathlib import Path
import re

import mesh
import preview


def render_obj(source: Path, folder: Path, views, size):
    if not 256 <= size <= 1600 or not 1 <= len(views) <= 8 or len(set(views)) != len(views):
        raise ValueError('Use a size of 256..1600 and 1..8 distinct angles')
    if any(a < 0 or a >= 360 for a in views):
        raise ValueError('Use azimuths in [0,360)')
    if source.suffix.lower() != '.obj' or source.stat().st_size > 160 * 1024**2:
        raise ValueError('Use a SpeedTree-exported OBJ under 160 MiB')
    with source.open(encoding='utf-8-sig') as stream:
        names = sorted({line.split(maxsplit=1)[1].strip() for line in stream if line.startswith('usemtl ')})
    if not 1 <= len(names) <= 20:
        raise ValueError('Use 1..20 material groups')
    groups, maps = {}, {}
    suffixes = {0:'', 1:'_Opacity', 2:'_Normal', 8:'_AO'}
    for name in names:
        if not re.fullmatch(r'[\w .()-]+_Mat', name):
            raise ValueError('Unexpected export group '+name)
        key = name[:-4]
        groups[key] = mesh.read_obj(source, name)
        maps[key] = {}
        for channel, suffix in suffixes.items():
            tex = source.parent / (key+suffix+'.png')
            if tex.is_file():
                if tex.resolve().parent != source.resolve().parent:
                    raise ValueError('Use export textures directly beside the mesh')
                maps[key][channel] = tex
        if 0 not in maps[key]:
            raise ValueError('Missing diffuse map for '+key)
    folder.mkdir(parents=True, exist_ok=False)
    preview.render(groups, {}, {}, views, size, output=folder, palm=True, material_maps=maps)
    return dict(groups={k:m.stats() for k,m in groups.items()},
                images=[str(folder/f'view_{a:03d}.png') for a in views])
