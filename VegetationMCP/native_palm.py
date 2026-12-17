"""Layered palms built with the installed native Branch and Frond templates."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import math
import os
from dcc_mcp_speedtree.graph import SpeedTreeGraph, _guid
import materials, settings
from vendor_met import graph_assets as assets


def prop(node, key):
    for p in node.find('Properties'):
        if p.findtext('Name') == key:
            return p
    raise ValueError(f'{node.findtext("Name")} lacks {key}')


def setv(n, key, value, var=None, flat=False):
    p=prop(n,key)
    p.find('Value').text=str(value).lower()
    if var is not None and p.find('Variance') is not None:
        p.find('Variance').text=str(var)
    if flat:
        for spline in p.findall('CompoundParentSpline/Spline'):
            for i,point in enumerate(list(spline)):
                if 0<i<len(spline)-1:
                    continue
                point.find('Y').text='1'
                for k in ['TangentY','Length']:
                    if point.find(k) is not None: point.find(k).text='0'
            for point in list(spline)[1:-1]: spline.remove(point)


def profile(g,n,key,points):
    assets.set_curve(g,{'node_id':n.findtext('GUID'),'name':key,'points':points})


def attach(g,parent,sample,name,order):
    node=deepcopy(sample)
    identity=_guid()
    node.find('GUID').text=identity
    node.find('Name').text=name
    node.find('Level').text=str(int(parent.findtext('Level'))+1)
    node.find('Hidden').text='false'
    for key,val in [('m_nOrderValue',str(order)),('m_bHasDescendants','false'),
                    ('m_bCollapsed','false'),('m_bHiddenByCollapse','false')]:
        field=node.find('Extra/'+key)
        if field is not None: field.text=val
    g.root.find('Generators').append(node)
    g._connect(parent.findtext('GUID'),identity)
    parent.find('Extra/m_bHasDescendants').text='true'
    return node


def samples():
    home=Path(os.environ['DCC_MCP_SPEEDTREE_EXECUTABLE']).resolve(strict=True).parents[1]
    doc=SpeedTreeGraph.load(home/'samples/Games/Palm/Palm_Desktop.spm')
    items=doc.root.find('Generators')
    frond=next(n for n in items if n.get('Type')=='Frond')
    parent=next(l.findtext('SourceGUID') for l in doc.root.find('Links') if l.findtext('TargetGUID')==frond.findtext('GUID'))
    shoot=doc._node(parent)
    trunk=next(n for n in items if n.findtext('Name')=='Trunk')
    return (trunk,shoot,frond)


def guide(g, trunk, length):
    tree=next(n for n in g.root.find('Generators') if n.get('Type')=='Tree')
    n=attach(g,tree,trunk,'Crown Guide',2)
    for key,v in [('Generation:Sink',0), ('Spine:Length:Absolute',length),('Spine:Length:+ % of parent',0),
                  ('Spine:Orientation:Start angle',0.5),('Spine:Noise:Late:Amount',0),
                  ('Spine:Noise:Early:Amount',0), ('Skin:Type',3), ('Skin:Radius:Absolute',.75),
                  ('Skin:Radius:Length compensation',0),('Skin:Radius:+ % of parent',0),
                  ('Materials:Branch:0:Material',30),('Forces:Allow forces',False)]:
        setv(n,key,v,0,True)
    profile(g,n,'Skin:Radius:Absolute',[[0,1],[1,1]])
    return n


def add_layer(g, parent, samples, name, idx, bounds, count, length, width, angle, gravity, phase, mat_id,
              stem_id=31, stem_fraction=0, variation=0, fold=0):
    _,shoot,fan=samples
    n=attach(g,parent,shoot,name+' Stems',idx)
    for k,v in [('Generation:Mode',3),('Generation:Absolute:Number',count),('Generation:Knockout',0),
                ('Generation:First',bounds[0]),('Generation:Last',bounds[1]),('Generation:Absolute:Roll',phase),
                ('Generation:Absolute:Jumble',variation),('Generation:Shared:Boundaries:Clip',0),
                ('Spine:Length:+ % of parent',0), ('Spine:Length:+ % of radius',0),
                ('Spine:Noise:Late:Amount',0.25*variation),('Spine:Noise:Early:Amount',0),
                ('Skin:Welding:Enabled',False),('Skin:Intersection:Texture Blend:Enabled',False),
                ('Skin:Radius:Absolute',.045),('Skin:Radius:+ % of parent',0),
                ('Forces:Allow forces',False),('Materials:Branch:0:Material',stem_id)]:
        setv(n,k,v,0,True)
    setv(n,'Spine:Length:Absolute',length,variation*length*.7,True)
    setv(n,'Spine:Orientation:Start angle',angle,variation*.13,True)
    setv(n,'Spine:Orientation:Roll',0,variation*.38,True)
    setv(n,'Spine:Shape:Gravity',gravity,abs(gravity)*variation*.6,True)
    profile(g,n,'Spine:Shape:Gravity',[[0,.65],[.4,1],[1,1]])
    f=attach(g,n,fan,name+' Fans',1)
    for k,v in [('Material:Frond:0:Material',mat_id),('Material:Frond:0:Mesh',-10),
                ('Shape:Gravity',0), ('Shape:Curl',0), ('Shape:Roll',0), ('Shape:Fold',fold),
                ('Shape:Scale:Width',width), ('Shape:Boundary:Start',stem_fraction),
                ('Segments:Width:Absolute',8)]:
        setv(f,k,v,0,True)
    return n,f


def trunk_only(src):
    g=SpeedTreeGraph.load(src)
    gens=g.root.find('Generators')
    signature={(n.findtext('Name'),n.get('Type')) for n in gens}
    if signature!={('Graft','Tree'),('Trunk','BranchMesh'),('Boughs1','BranchMesh'),('Fans','BranchMesh')} or len(gens)!=4:
        raise ValueError('Expected the original three-mesh graft input, not an edited native tree')
    for n in list(gens):
        if n.findtext('Name') in ('Boughs1','Fans'):
            g.apply([dict(op='remove',node_id=n.findtext('GUID'))])
    aa=g.root.find('Assets')
    for a in list(aa):
        if a.get('Name')=='Fans' or (a.tag=='Mesh' and a.get('Name')=='Boughs1'):
            aa.remove(a)
        elif a.tag=='Material_v8' and a.get('Name')=='Boughs1':
            a.find('CutoutMeshID').text='-1'
    for field in g.root.iter('TexFilename'):
        if field.text: field.text=(src.parent/field.text).resolve(strict=True).as_posix()
    g.validate()
    return g


def populate(g, parent, cfg, *, base_m=0., top_m=15., metres_per_unit=.3048, stem_id=31):
    """Fit layer parameters to the native generators. Does not claim per-node equality."""
    if not cfg.palm or not 0<=base_m<top_m or not 0<metres_per_unit<=100:
        raise ValueError("Need a palm recipe, valid heights and a positive unit size")
    if parent.get("Type")!="Branch":
        raise ValueError("An existing native Branch is required")
    tpl=samples()
    palette={}
    for key,entry in cfg.palm.palette.items():
        maps=materials.discover(entry.color,True)
        slots={0:'color_texture',1:'opacity_texture',2:'normal_texture',3:'gloss_texture',8:'ao_texture'}
        params={slot:str(maps[i][0]) for i,slot in slots.items() if i in maps}
        params['subsurface_texture']=params['color_texture']
        mat=assets.add_material(g,dict(name='Fan_'+key,two_sided=True,**params))
        palette[key]=mat['material_id']
    records=[]
    for i,layer in enumerate(cfg.palm.layers,1):
        lo,hi=layer.heights
        if top_m*hi<base_m:
            raise ValueError('Layer '+layer.name+' would be below the chosen parent')
        limits=[max(0.,min(1.,(top_m*t-base_m)/(top_m-base_m))) for t in (lo,hi)]
        counts=Counter(layer.leaves)
        name=f'{i:02d} {layer.name}'
        mat_id=palette[layer.leaves[0]]
        if len(counts)>1:
            members=[{'material':palette[k],'weight':v} for k,v in counts.items()]
            mat_id=assets.add_material_set(g,dict(name='Group_'+layer.name,members=members))['material_id']
        pv=sum(cfg.palm.palette[k].pivot[1] for k in layer.leaves)/len(layer.leaves)
        start=max(.12,.235+layer.stem-pv*layer.length)
        length=start+layer.length
        angle=(90-layer.tilt)*.72/180+(90-layer.pitch)*.28/180
        if layer.tilt < -52:
            angle=.48+.0065*(-layer.tilt-52)
        elif layer.tilt>0:
            angle+=.035
        angle=min(.9,max(.04,angle))
        gravity=max(-.1,min(.14,layer.bend/2470))
        if layer.tilt < -52:
            gravity=.044+.0014*(-layer.tilt-52)
        elif -52<=layer.tilt<=0:
            gravity=layer.bend/1980
        width=layer.width/layer.length
        n,f=add_layer(g,parent,tpl,name,i,limits,layer.count,length/metres_per_unit,width,
            angle,gravity,layer.phase/360,mat_id,stem_id,start/length,layer.variation,layer.fold*.18)
        for gen in (n,f):
            setv(gen,'Random Seeds:Generation',(cfg.seed*7919+i*524287)%2147483647)
        setv(n,'Random Seeds:Spine',(cfg.seed*1259+i*76841)%2147483647)
        setv(n,'Skin:Type',0)
        setv(n,'Skin:Radius:Absolute',.019/metres_per_unit)
        profile(g,n,'Skin:Radius:Absolute',[[0,1],[.28,.72],[.62,.2],[1,.005]])
        records.append(dict(layer=layer.name,count=layer.count,stems=n.findtext('GUID'),
                            fronds=f.findtext('GUID'),material=mat_id,bounds=limits))
    g.validate()
    return records


def build(src, recipe, dst, *, expected_hash, parent_id=None, base_m=0., top_m=15., metres_per_unit=.3048):
    if (not all(math.isfinite(x) for x in (base_m, top_m, metres_per_unit))
            or not 0 <= base_m < top_m or not 0 < metres_per_unit <= 100):
        raise ValueError('Check base, top and metres per unit before fitting the palm')
    if dst.exists() or dst.is_symlink() or src.suffix.lower()!='.spm' or dst.suffix.lower()!='.spm':
        raise ValueError('Use a new .spm destination and a saved .spm source')
    if parent_id:
        g=SpeedTreeGraph.load(src)
        parent=g._node(parent_id)
        if parent.get('Type') != 'Branch':
            raise ValueError('Select the parent Branch, normally the stitched Extension')
        if src.parent.resolve()!=dst.parent.resolve():
            raise ValueError('Save beside the parent project to keep relative asset paths valid')
        stem_id=int(prop(parent,'Materials:Branch:0:Material').findtext('Value'))
    else:
        if base_m!=0: raise ValueError('Use base_m=0 for a complete graft')
        g=trunk_only(src)
        parent=guide(g,samples()[0],top_m/metres_per_unit)
        stem_id=31
    if g.source_hash!=expected_hash: raise ValueError('Source changed. Inspect again.')
    cfg=settings.load(recipe)
    records=populate(g,parent,cfg,base_m=base_m,top_m=top_m,metres_per_unit=metres_per_unit,stem_id=stem_id)
    window=g.root.find('Window/Name')
    if window is not None: window.text=dst.name
    result=g.save(dst)
    check=SpeedTreeGraph.load(dst)
    check.validate()
    return dict(**result,layers=records,parent_id=parent.findtext('GUID'),
                generators=len(check.inspect()['generators']),mode='on_branch' if parent_id else 'guide',
                warning='Layer fit only. Inspect native export, silhouette and materials. Per-leaf transforms are not copied.')
