"""Depth-tested ID buffer + albedo render for same-preset Modeler OBJ exports."""

import base64
import json
from collections import defaultdict
from pathlib import Path

import moderngl as gl
import numpy as np
from PIL import Image, ImageDraw, ImageFont

VERT = """#version 330
in vec3 pos,normal;
in vec2 uv;
in float branch;
uniform mat3 camera;
uniform vec3 center;
uniform float scale;
out vec2 tc;
out vec3 n;
flat out float id;
void main(){
 vec3 q=camera*(pos-center);
 gl_Position=vec4(q.xy*scale,-q.z*scale*.48,1.);
 tc=vec2(uv.x,1.-uv.y);
 n=normal;
 id=branch;
}"""
FRAG = """#version 330
uniform sampler2D diffuse,mask,ao;
uniform int card;
in vec2 tc;
in vec3 n;
flat in float id;
layout(location=0) out vec4 color;
layout(location=1) out float indexValue;
void main(){
 if(texture(mask,tc).r<.36) discard;
 vec3 c=texture(diffuse,tc).rgb;
 vec3 N=normalize(n);
 float d=dot(N,normalize(vec3(-.6,-.65,1.)));
 float sun=card==1?.24+.68*abs(d):max(d,0.);
 float occ=texture(ao,tc).r;
 c*=vec3(.72,.8,.83)*(.8+.2*N.z)+vec3(.94,.83,.68)*sun;
 color=vec4(c*(.52+.48*occ),1.);
 indexValue=id/255.;
}"""


def _parts(path, mapping):
    xyz, uv, nor = [], [], []
    groups = defaultdict(list)
    mat = ""
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            t = line.partition("#")[0].split()
            if not t:
                continue
            if t[0] == "v":
                xyz.append(tuple(map(float, t[1:4])))
            elif t[0] == "vt":
                uv.append(tuple(map(float, t[1:3])))
            elif t[0] == "vn":
                nor.append(tuple(map(float, t[1:4])))
            elif t[0] == "usemtl":
                mat = " ".join(t[1:])
            elif t[0] == "f":
                ids = [tuple(map(int, a.split("/"))) for a in t[1:]]
                if any(len(a) != 3 or min(a) < 1 for a in ids):
                    raise ValueError("Need positive position/UV/normal triples from Modeler")
                for i in range(1, len(ids) - 1):
                    tri = [ids[0], ids[i], ids[i + 1]]
                    key = (mat, tuple(sorted(xyz[k - 1] for k, _, _ in tri)))
                    index = mapping.get(key, 0)
                    for a, b, c in tri:
                        groups[mat].append((*xyz[a - 1], *uv[b - 1], *nor[c - 1], index))
    return np.array(xyz), groups


def frames(path, mapping, textures, angles, size):
    xyz, groups = _parts(path, mapping)
    ctx = gl.create_standalone_context()
    try:
        scene = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        draw = []
        for k, name in enumerate(["diffuse", "mask", "ao"]):
            scene[name].value = k
        for mat, rows in groups.items():
            stem = mat.removesuffix("_Mat")
            images = []
            for suffix, mode in [("", "RGB"), ("_Opacity", "L"), ("_AO", "L")]:
                file = textures.get(stem + suffix + ".png")
                if file is None and not suffix:
                    raise ValueError(f"Missing {stem}.png")
                if file:
                    with Image.open(file) as im:
                        if max(im.size) > 8192:
                            raise ValueError("Texture too large")
                        img = im.convert(mode)
                else:
                    img = Image.new("L", (1, 1), 255)
                tex = ctx.texture(img.size, len(mode), img.tobytes(), alignment=1)
                tex.build_mipmaps()
                images.append(tex)
            buf = ctx.buffer(np.asarray(rows, "f4").tobytes())
            vao = ctx.vertex_array(scene, [(buf, "3f 2f 3f 1f", "pos", "uv", "normal", "branch")])
            draw.append((vao, images, int(stem + "_Opacity.png" in textures)))
        fb = ctx.framebuffer(
            [ctx.texture((size, size), 3), ctx.texture((size, size), 1)],
            ctx.depth_renderbuffer((size, size)),
        )
        fb.use()
        ctx.enable(gl.DEPTH_TEST)
        center = (xyz.min(0) + xyz.max(0)) / 2
        scene["center"].value = tuple(center)
        for angle in angles:
            rad = np.deg2rad(angle)
            z = np.array([np.sin(rad), -np.cos(rad), 0.09])
            z /= np.linalg.norm(z)
            x = np.array([np.cos(rad), np.sin(rad), 0.0])
            cam = np.array([x, np.cross(z, x), z])
            scene["camera"].write(cam.T.astype("f4").tobytes())
            bounds = np.abs((xyz - center) @ cam.T).max(0)
            scene["scale"].value = 0.935 / max(bounds[0], bounds[1], 0.5 * bounds[2], 1e-6)
            fb.clear(0, 0, 0, 0, depth=1)
            for vao, images, card in draw:
                for i, texture in enumerate(images):
                    texture.use(i)
                scene["card"].value = card
                vao.render()
            rgb = (
                np.frombuffer(fb.read(components=3, alignment=1), np.uint8)
                .reshape(size, size, 3)[::-1]
                .copy()
            )
            mask = (
                np.frombuffer(fb.read(attachment=1, components=1, alignment=1), np.uint8)
                .reshape(size, size)[::-1]
                .copy()
            )
            rgb[(rgb.max(2) == 0) & (mask == 0)] = [240, 242, 237]
            yield angle, Image.fromarray(rgb), mask
    finally:
        ctx.release()


def markers(mask):
    chosen = {}
    for number, count in sorted(
        zip(*np.unique(mask, return_counts=True), strict=True), key=lambda a: a[1]
    ):
        if number == 0 or count < 10:
            continue
        y, x = np.where(mask == number)
        score = (x - x.mean()) ** 2 + (y - y.mean()) ** 2
        for a, b in chosen.values():
            score[(x - a) ** 2 + (y - b) ** 2 < 52**2] += 1e7
        i = int(score.argmin())
        if score[i] < 1e7:
            chosen[int(number)] = [int(x[i]), int(y[i])]
    return chosen


def preview(im, labels):
    out = im.copy()
    d = ImageDraw.Draw(out)
    try:
        font = ImageFont.truetype("arialbd.ttf", 18)
    except OSError:
        font = ImageFont.load_default(size=18)
    for num, (x, y) in labels.items():
        d.ellipse((x - 19, y - 19, x + 19, y + 19), fill="#153c32", outline="#fafff3", width=2)
        d.text((x, y), str(num), fill="white", font=font, anchor="mm")
    return out


def interactive(folder, meta):
    pages = []
    for f in meta["views"]:
        page = dict(angle=f["angle"], labels=f["labels"])
        for k in ("image", "mask"):
            page[k] = (
                "data:image/png;base64," + base64.b64encode((folder / f[k]).read_bytes()).decode()
            )
        pages.append(page)
    data = json.dumps(dict(views=pages, branches=meta["branches"]), ensure_ascii=True).replace(
        "<", r"\u003c"
    )
    source = Path(__file__).with_name("branch_picker.html").read_text(encoding="utf-8-sig")
    (folder / "Pick.html").write_text(source.replace("/*PAYLOAD*/null", data), encoding="utf-8")
