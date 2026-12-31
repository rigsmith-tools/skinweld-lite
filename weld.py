# SPDX-License-Identifier: GPL-3.0-or-later
"""The welded copy: points, faces, materials and smooth shading. A still sculpture: no rig, no shape keys, no UV maps."""
import bpy
import numpy as np
from . import geometry as geo

STAY = {'SUBSURF', 'WEIGHTED_NORMAL'}            # these work on any mesh


def _slots(A, B):
    """the materials of both parts in one list, and where each slot of each part went"""
    mats, where = [], []
    for o in (A, B):
        w = []
        for s in o.material_slots:
            if s.material not in mats: mats.append(s.material)
            w.append(mats.index(s.material))
        if not w:
            if None not in mats: mats.append(None)
            w = [mats.index(None)]
        where.append(w)
    return ([] if mats == [None] else mats), where


def _pictures(tree, seen=()):
    return any(n.type in {'TEX_IMAGE', 'UVMAP', 'NORMAL_MAP'} or n.type == 'GROUP' and n.node_tree and n.node_tree not in seen and _pictures(n.node_tree, (*seen, n.node_tree)) for n in tree.nodes)


def _plain(m):
    """A picture needs a UV map. Without one it is a smear, so the copy gets clean clay there."""
    if m is None or not (m.node_tree and _pictures(m.node_tree)): return m
    c = bpy.data.materials.get("SkinWeld Clay")
    if c is None:
        c = bpy.data.materials.new("SkinWeld Clay"); c.use_nodes = True; c.diffuse_color = (.62, .55, .5, 1); c.roughness = .55
        n = next((n for n in c.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if n: n.inputs['Base Color'].default_value = (.62, .55, .5, 1); n.inputs['Roughness'].default_value = .55
    return c


def _own_normals(A, B):
    """corner normals of the file, if one of the parts has its own; both parts in one list, in the space of the body"""
    if not any(o.data.has_custom_normals for o in (A, B)): return None
    r = []
    for o in (A, B):
        n = np.empty(len(o.data.loops) * 3, 'f'); o.data.corner_normals.foreach_get('vector', n); r.append(n.reshape(-1, 3))
    m = np.array((A.matrix_world.inverted() @ B.matrix_world).to_3x3().normalized()); r[1] = r[1] @ m.T
    return np.vstack(r)


def steps(A, B, w, roundness, rows):
    """-> (new object, what was measured on it). One yield before every try, so that Esc is heard."""
    geo.check(A, B); k = abs(A.matrix_world.to_scale()[0]); geo.SCALE[0] = k; mats, where = _slots(A, B); own = _own_normals(A, B)
    first, shut = geo.shape(A, B, where)
    try: bm, st, _ = yield from geo.solve_steps(lambda: (first.copy(), shut), w / k, roundness, rows)
    finally: first.free()
    lid = bm.loops.layers.int[geo.LID]; src = bm.faces.layers.int[geo.SRCF]; ids = np.array([0 if f[src] == 2 or l.vert.tag else l[lid] for f in bm.faces for l in f.loops])
    open_ = sum(1 for e in {e for f in st['faces'] for e in f.edges} if len(e.link_faces) != 2); new = len(st['faces']); st.pop('faces'); st.pop('line')
    for t, n in ((bm.verts, geo.SRC), (bm.faces, geo.SRCF), (bm.faces, geo.FID), (bm.loops, geo.LID)): t.layers.int.remove(t.layers.int[n])
    me = bpy.data.meshes.new(A.name + "_welded"); bm.to_mesh(me); bm.free()
    for m in mats: me.materials.append(_plain(m))
    if own is not None: me.normals_split_custom_set([tuple(x) for x in np.where(ids[:, None] > 0, own[np.maximum(ids, 1) - 1], 0)])
    o = bpy.data.objects.new(A.name + "_welded", me); o.matrix_world = A.matrix_world
    for c in A.users_collection: c.objects.link(o)
    for m in A.modifiers:
        if m.type in STAY and not getattr(m, 'vertex_group', ''):
            q = o.modifiers.new(m.name, m.type)
            for p in m.bl_rna.properties:
                if not p.is_readonly and p.type in {'BOOLEAN', 'INT', 'FLOAT', 'ENUM'} and not getattr(p, 'is_array', False): setattr(q, p.identifier, getattr(m, p.identifier))
    return o, dict(new=new, open=open_, faces=len(me.polygons), width=st['width'] * k, asked=w, graze=st['graze'])
