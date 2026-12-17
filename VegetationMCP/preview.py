from io import BytesIO

import moderngl as gl
import numpy as np
from PIL import Image


def render(groups, bark, leaf, views, size=1024, output=None, branch=None, palm=False, crown=False,
           material_maps=None):
    xyz = np.concatenate([m.pos for m in groups.values()])
    ctx = gl.create_standalone_context()
    try:
        p = ctx.program(
            vertex_shader="""#version 330
  uniform mat4 vp,lightmat;
  in vec3 pos,normal;out vec3 wpos;
  in vec2 uv;
  out vec2 tc;out vec3 n,lp;
  void main(){wpos=pos; tc=vec2(uv.x,1-uv.y);n=normal; lp=(lightmat*vec4(pos,1)).xyz*.5+.5;gl_Position=vp*vec4(pos,1);}
  """,
            fragment_shader="""#version 330
  uniform sampler2D diffuse,mask,ao,bump;in vec3 wpos;
  uniform sampler2DShadow sh;
  uniform vec3 sun;
  uniform int kind;
  uniform bool palm;
  in vec2 tc; in vec3 n,lp;
  out vec4 color;
  void main(){
   if(texture(mask,tc).r<0.29)discard;
   vec3 albedo=texture(diffuse,tc).rgb;
   if(kind==1 && !palm)albedo=mix(vec3(dot(albedo,vec3(.31,.49,.20))),albedo,.53)*vec3(.65,.67,.76);
   vec3 N=normalize(n);
   if(kind==0){
   vec3 dp1=dFdx(wpos),dp2=dFdy(wpos);
   vec2 dt1=dFdx(tc),dt2=dFdy(tc);
   vec3 U=cross(dp2,N),V=cross(N,dp1);
   vec3 T=normalize(U*dt1.x+V*dt2.x);
   vec3 B=normalize(U*dt1.y+V*dt2.y);
   vec3 m=texture(bump,tc).rgb*2.-1.;
   N=normalize(N+.63*(m.x*T-m.y*B));
   albedo*=vec3(1.06,1.04,.97);
   }
   float occ=texture(ao,tc).r;
   float light=0.;
   for(int i=-1;i<=1;i++)for(int j=-1;j<=1;j++)light+=texture(sh,vec3(lp.xy+vec2(i,j)*0.00037,lp.z-0.00068))/9.;
   float nl=dot(N,sun);
   float direct=kind==1 ? .35+.65*abs(nl) : max(nl,0.);
   vec3 ambient=vec3(.49,.51,.69)*(.9+.16*N.z);
   color=vec4(albedo*(.63+.37*occ)*(ambient+vec3(1.5,1.19,.86)*light*direct),1.);
   if(palm){
     vec3 fill=vec3(.54,.56,.59)*(.92+.16*N.z);
     vec3 key=vec3(1.23,1.09,.91)*direct*light;
     if(kind==1)fill+=vec3(.19,.18,.12);
     color=vec4(albedo*sqrt((fill+key)*(.63+.37*occ)),1.);
   }
  }""",
        )
        for num, k in enumerate(["diffuse", "mask", "ao", "sh"]):
            p[k].value = num
        p["bump"].value = 4
        p["palm"].value = palm
        draw = []
        for m, part in groups.items():
            if material_maps is None:
                maps = leaf if m == "Fans" else (branch if branch and m.startswith("Boughs") else bark)
            else:
                maps = material_maps[m]
            xyzpart = np.hstack([part.pos, part.uv, part.nor])[part.idx.reshape(-1)]
            buf = ctx.buffer(xyzpart.astype("f4").tobytes())
            vao = ctx.vertex_array(p, [(buf, "3f 2f 3f", "pos", "uv", "normal")])
            textures = []
            for slot, mode in [(0, "RGB"), (1, "L"), (8, "L"), (2, "RGB")]:
                path = maps.get(slot)
                if path:
                    with Image.open(path) as raw:
                        img = raw.convert(mode)
                        if material_maps is not None:
                            img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                else:
                    img = Image.new(mode, (1, 1), (128, 128, 255) if slot == 2 else 255)
                tx = ctx.texture(img.size, len(mode), img.tobytes(), alignment=1)
                tx.build_mipmaps()
                tx.anisotropy = 8
                textures.append(tx)
            draw.append((vao, textures, int(m == "Fans" if material_maps is None else 1 in maps)))

        def unit(v):
            return v / np.linalg.norm(v)

        def camera(vector, ar, focus=False):
            z = unit(vector)
            x = unit(np.cross([0, 0, 1], z))
            y = np.cross(z, x)
            R = np.array([x, y, -z])
            qs = xyz @ R.T
            mi = qs.min(0)
            ma = qs.max(0)
            if focus:
                tips = groups["Fans"].pos @ R.T
                mi[:2], ma[:2] = tips[:, :2].min(0), tips[:, :2].max(0)
            h = max((ma - mi)[1], (ma - mi)[0] / ar) * 1.105
            s = np.array([2 / (ar * h), 2 / h, 1.85 / (ma - mi)[2]])
            vp = np.eye(4)
            vp[:3, :3] = R * s[:, None]
            vp[:3, 3] = -(mi + ma) * s * 0.5
            return vp.T.astype("f4").tobytes()

        def render(v):
            p["vp"].write(v)
            for vao, txt, kind in draw:
                for num, tx in enumerate(txt):
                    tx.use(num if num != 3 else 4)
                p["kind"].value = kind
                vao.render()

        sun = unit(np.array([0.68, -0.86, 0.66] if palm else [1.0, -0.48, 0.46]))
        p["sun"].value = tuple(sun)
        shadow = ctx.depth_texture((4096, 4096))
        shadow.repeat_x = shadow.repeat_y = False
        fbo = ctx.framebuffer(depth_attachment=shadow)
        fbo.use()
        fbo.clear(depth=1)
        ctx.enable(gl.DEPTH_TEST)
        lp = camera(sun, 1)
        p["lightmat"].write(lp)
        dummy = ctx.depth_texture((1, 1))
        dummy.use(3)
        render(lp)
        shadow.use(3)
        w = size
        ss = 3
        dims = (ss * w, ss * size)
        out = ctx.simple_framebuffer((w, size), components=3)
        pr = ctx.program(
            vertex_shader="""#version 330
  out vec2 coord;
  void main(){coord=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(coord*2-1,0,1);}""",
            fragment_shader="""#version 330
  uniform sampler2D col;in vec2 coord;out vec4 frag;
  void main(){vec3 value=vec3(0);for(int a=0;a<3;a++)for(int b=0;b<3;b++)value+=texelFetch(col,ivec2(gl_FragCoord.xy)*3+ivec2(a,b),0).rgb/9.;frag=vec4(value,1);}""",
        )
        quad = ctx.vertex_array(pr, [])
        tex2 = ctx.texture(dims, 3)
        fb = ctx.framebuffer([tex2], ctx.depth_renderbuffer(dims))
        bg = ctx.program(
            vertex_shader="""#version 330
  out vec2 coord;
  void main(){coord=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(coord*2-1,0,1);}""",
            fragment_shader="""#version 330
  in vec2 coord;out vec4 frag;
  uniform bool detail;
  void main(){
   vec3 sky=mix(vec3(.60,.555,.59),vec3(.795,.718,.66),smoothstep(.0,.35,coord.y));
   sky=mix(sky,vec3(.51,.45,.425),smoothstep(.39,1.12,coord.y));
   sky+=vec3(.13,.105,.072)*(coord.x-.4)-.13*dot(coord-0.5,coord-0.5);
   vec2 delta=(coord-vec2(.50,.06))*vec2(3.,47.);
   if(!detail)sky*=1.-.42*exp(-dot(delta,delta)*2.5);
   sky+=.009*(fract(sin(dot(coord,vec2(756.9,826.6)))*311.347)-.5);
   frag=vec4(sky,1);
  }""",
        )
        back = ctx.vertex_array(bg, [])
        bg["detail"].value = crown
        for ang in views:
            a = np.deg2rad(ang)
            fb.use()
            fb.clear(0.915, 0.925, 0.91)
            ctx.disable(gl.DEPTH_TEST)
            back.render(vertices=3)
            ctx.enable(gl.DEPTH_TEST)
            render(camera([np.sin(a), -np.cos(a), 0.012], w / size, crown))
            out.use()
            ctx.disable(gl.DEPTH_TEST)
            tex2.use(0)
            quad.render(vertices=3)
            im = Image.frombytes("RGB", (w, size), out.read(alignment=1), "raw", "RGB", 0, -1)
            if output is None:
                data = BytesIO()
                im.save(data, format="JPEG", quality=90)
                return data.getvalue()
            im.save(output / f"view_{ang:03d}.png")

    finally:
        ctx.release()
