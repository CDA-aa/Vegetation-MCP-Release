import shutil
from pathlib import Path

from PIL import Image

SLOTS = {
    0: ("", "_albedo", "_basecolor", "_diffuse", "_color", "_bc"),
    1: ("_opacity", "_alpha", "_mask"),
    2: ("_normal", "_n", "_normalgl"),
    3: ("_gloss", "_glossiness"),
    6: ("_subsurface", "_subsurfacecolor"),
    7: ("_subsurfaceamount",),
    8: ("_ao", "_ambientocclusion"),
    9: ("_height",),
}


def discover(color, leaf):
    c = Path(color).resolve(strict=True)
    if c.suffix.lower() not in (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff"):
        raise ValueError(f"Unsupported texture {c}")
    base = c.stem.lower()
    for suffix in SLOTS[0][1:]:
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    paths = {0: c}
    for p in c.parent.iterdir():
        if (
            p.suffix.lower() not in (".png", ".tga", ".jpg", ".jpeg", ".tif", ".tiff")
            or not p.is_file()
        ):
            continue
        for i, names in SLOTS.items():
            if not i or (not leaf and i in [1, 6, 7, 9]):
                continue
            if p.stem.lower() in {base + n for n in names}:
                if i in paths:
                    raise ValueError(f"Ambiguous maps: {paths[i]} and {p}")
                paths[i] = p
    if leaf and 1 not in paths:
        raise ValueError("Need a matching _Opacity or _Alpha file for leaf cards")
    result = {}
    for i, p in paths.items():
        with Image.open(p) as im:
            size = im.size
            if max(size) > 8192:
                raise ValueError("Maximum supported texture side is 8192 pixels")
            im.verify()
            result[i] = (p, size)
    if leaf and result[0][1] != result[1][1]:
        raise ValueError("Leaf mask and color dimensions differ")
    return result


def bind(ma, maps, folder, group):
    for i, node in enumerate(ma.findall("Map")):
        filename = node.find("TexFilename")
        if i not in maps:
            if filename.text:
                filename.text = None
                node.find("TexSource").text = "1"
                for key in ("TexSizeX", "TexSizeY"):
                    node.find(key).text = "0"
            continue
        src, (w, h) = maps[i]
        rel = Path("Maps") / (group + SLOTS[i][0] + src.suffix.lower())
        dest = folder / rel
        dest.parent.mkdir(exist_ok=True)
        if not dest.exists():
            shutil.copyfile(src, dest)
        filename.text = rel.as_posix()
        for k, x in {
            "TexSource": 0,
            "TexEnabled": "true",
            "TexSizeX": w,
            "TexSizeY": h,
            "TexBrightness": 0,
            "TexContrast": 0,
            "TexSaturation": 0,
            "TexRed": 0,
            "TexGreen": 0,
            "TexBlue": 0,
            "TexMin": 0,
            "TexMax": 1,
        }.items():
            node.find(k).text = str(x)
