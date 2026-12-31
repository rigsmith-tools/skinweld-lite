# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawing on the model: green = the join as it will be, orange = the place that needs a look."""
import bpy, gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Euler, Vector

stale = [False]              # the drawing belongs to an older mouse position: shown pale
items = {}                   # name -> batches, drawn until they are cleared
marks = {}                   # points of the last refusal, in the space of the world
handle = None
GREEN, ORANGE = (.22, .95, .42), (1.0, .47, .05)


def _shade(n):
    return .55 + .45 * max(0.0, n.dot(Vector((.3, -.5, .8)).normalized()))


def strip_mesh(st, M):
    """triangles and lines of the strip for the graphics card, lifted a hair off the skin"""
    P, C, L = [], [], []; N = M.to_3x3(); lift = st['width'] * .01
    for f in st['faces']:
        m = f.normal; poly = [v.co for v in f.verts]; n = (N @ m).normalized(); g = _shade(n); c = tuple(x * g for x in GREEN) + (1,); q = [M @ (p + m * lift) for p in poly]
        for i in range(1, len(q) - 1): P += [q[0], q[i], q[i + 1]]; C += [c] * 3
        for i in range(len(q)): L += [q[i - 1], q[i]]
    return P, C, L


def show(name, P, C, L):
    if bpy.app.background: items[name] = None; return
    items[name] = (batch_for_shader(gpu.shader.from_builtin('SMOOTH_COLOR'), 'TRIS', {"pos": P, "color": C}), batch_for_shader(gpu.shader.from_builtin('UNIFORM_COLOR'), 'LINES', {"pos": L}))


def _state(o): return tuple(round(x, 6) for r in o.matrix_world for x in r), len(o.data.vertices)


def mark(points, size, of=()):
    """orange beads at the place of a refusal; at most 60, spread out"""
    marks.clear()
    if not points: return
    P = [Vector(p) for p in points]; P = P[:: max(1, len(P) // 60)]; marks.update(points=P, size=size, of=[(o, _state(o)) for o in of], scene=bpy.context.scene)
    if bpy.app.background: return
    T, C = [], []; r = size
    axes = [Vector((r, 0, 0)), Vector((0, r, 0)), Vector((0, 0, r))]
    for p in P:
        for a in (1, -1):
            for b in (1, -1):
                for c in (1, -1):
                    q = [axes[0] * a, axes[1] * b, axes[2] * c]; g = _shade((q[0] + q[1] + q[2]).normalized()); T += [p + x for x in q]; C += [tuple(x * g for x in ORANGE) + (1,)] * 3
    marks['batch'] = batch_for_shader(gpu.shader.from_builtin('SMOOTH_COLOR'), 'TRIS', {"pos": T, "color": C})


held = []                    # (part, where it stood): the drawing goes when one of them moves


def hold(*objects): held[:] = [(o, _state(o)) for o in objects]


def clear(): stale[0] = False; items.clear(); marks.clear(); held.clear(); redraw()


def _valid():
    """the beads belong to parts that stand where they stood, in this scene"""
    try: return marks['scene'] == bpy.context.scene and all(_state(o) == s and o.name in bpy.context.view_layer.objects for o, s in marks['of'])
    except (ReferenceError, KeyError): return False


def _stands():
    try: return all(_state(o) == s for o, s in held)
    except ReferenceError: return False


def _draw():
    if held and not _stands(): items.clear(); held.clear()
    if marks and not _valid(): marks.clear()
    if not items and not marks.get('batch'): return
    gpu.state.depth_test_set('LESS_EQUAL'); gpu.state.blend_set('ALPHA')
    for b in list(items.values()):
        if not b: continue
        if not stale[0]: b[0].draw(gpu.shader.from_builtin('SMOOTH_COLOR'))          # while a new width is worked out only the lines of the last one stay
        s = gpu.shader.from_builtin('UNIFORM_COLOR'); s.bind(); s.uniform_float("color", (.03, .12, .06, .35 if stale[0] else 1)); gpu.state.line_width_set(1.5); b[1].draw(s)
    if marks.get('batch'):
        gpu.state.depth_test_set('NONE'); marks['batch'].draw(gpu.shader.from_builtin('SMOOTH_COLOR'))      # always visible, also through the skin
    gpu.state.depth_test_set('NONE'); gpu.state.blend_set('NONE'); gpu.state.line_width_set(1)


def redraw():
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D': a.tag_redraw()


def frame(ctx, points, least, turn=None):
    """moves and zooms the view to the points, turns it only when asked"""
    a = ctx.area if ctx.area and ctx.area.type == 'VIEW_3D' else next((a for a in (ctx.screen.areas if ctx.screen else []) if a.type == 'VIEW_3D'), None)
    if a is None or not points: return False
    r = a.spaces.active.region_3d; P = np.array([tuple(p) for p in points]); lo, hi = P.min(0), P.max(0)
    if r.view_perspective == 'CAMERA': r.view_perspective = 'PERSP'
    r.view_location = Vector(((lo + hi) / 2).tolist()); r.view_distance = max(float(np.linalg.norm(hi - lo)) * 2.2, least * 5)
    if turn: r.view_perspective = 'PERSP'; r.view_distance *= .75; r.view_rotation = Euler(turn).to_quaternion()
    return True


@bpy.app.handlers.persistent
def _load(*_): items.clear(); marks.clear(); held.clear()


def register():
    global handle
    handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW'); bpy.app.handlers.load_pre.append(_load)


def unregister():
    items.clear(); marks.clear(); bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW'); bpy.app.handlers.load_pre.remove(_load)
