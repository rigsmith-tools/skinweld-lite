# SPDX-License-Identifier: GPL-3.0-or-later
"""SkinWeld Lite: welds one part onto one body, as a clean still copy. Both originals stay as they are."""
import math, os, time
import bpy
from mathutils import Vector
from . import geometry as geo, picture, view, weld
from .drag import Drag

GET = "https://rigsmith.itch.io/skinweld"            # page of the full version
# what the full version does with a press on each of these; the code for it is not in this file or in this zip
MORE = {'KEEP': ("Keep Rig, Shape Keys and UVs", "The welded character still moves: weights, shape keys and UV maps stay."),
        'MANY': ("Weld All Parts at Once", "Two horns, two ears and a tail: one press."),
        'PARTS': ("Add a Horn, Ear or Tail", "Eight parts in the box: two horns, spike, ear, fin, tail, claw and plate."),
        'AGAIN': ("Change It Later", "Another width next week? One press, or go back to the loose parts.")}


def _pair(ctx):
    a = ctx.active_object; o = [x for x in ctx.selected_objects if x.type == 'MESH']
    if a is None or a.type != 'MESH' or a not in o or len(o) != 2: return None, None
    return a, next(x for x in o if x != a)


def _n(k, word): return "%s %s%s" % (format(k, ","), word, "" if k == 1 else "s")


def _has(*objects):
    """what is on his character and not on a still copy: (shape keys, bones, UV maps)"""
    keys = {k.name for o in objects if o.data.shape_keys for k in o.data.shape_keys.key_blocks[1:]}; rig = next((r for r in map(geo.rig_of, objects) if r), None)
    return len(keys), len(rig.data.bones) if rig else 0, max(len(o.data.uv_layers) for o in objects)


def _missing(keys, bones, uvs):
    w = [_n(c, t) for c, t in ((keys, "shape key"), (bones, "bone"), (uvs, "UV map")) if c]
    if not keys and not bones: return ["Two more parts? SkinWeld does all of them in one press."]
    return ["Your character has %s." % (" and ".join((", ".join(w[:-1]), w[-1])) if len(w) > 1 else w[0])]


class Weld:
    """Works in steps: Blender stays awake, Esc stops it and leaves everything as it was."""
    job = until = None

    def ready(self, A, B, w=None):
        s = bpy.context.scene.skinweld_lite; view.clear(); s.result = s.message = ""; self.A, self.B = A, B
        geo.check(A, B); w = w or (geo.suggest_width(A, B) if s.auto else s.width); return weld.steps(A, B, w, s.roundness, s.rows)

    def no(self, ctx, e):
        s = ctx.scene.skinweld_lite; s.message = str(e); A, B = self.A, self.B; view.mark([A.matrix_world @ Vector(p) for p in e.where], (max(B.dimensions) or 1) * .012, [A, B]); view.redraw(); self.report({'ERROR'}, str(e)); return {'CANCELLED'}

    def yes(self, ctx, r):
        s = ctx.scene.skinweld_lite; o, st = r; A, B = self.A, self.B; s.keys, s.bones, s.uvs = _has(A, B); s.about = o.name; s.new = st['new']; s.closed = st['open'] == 0
        for x, k in ((A, "skinweld_lite_body"), (B, "skinweld_lite_part")): o[k] = x; x.hide_set(True); o[k + "_render"] = x.hide_render; x.hide_render = True
        if s.auto: s["width"] = st['asked']
        ctx.view_layer.objects.active = o; o.select_set(True)
        s.result = "\n".join(["%s, no gap" % _n(st['new'], "new face") if s.closed else _n(st['new'], "new face"), "%s faces, one mesh" % format(st['faces'], ",")] + (["Width %.3g, to fit" % st['width']] if abs(st['width'] / st['asked'] - 1) > .01 else []))
        self.report({'INFO'}, "Welded: " + s.result.split("\n")[0]); view.redraw(); return {'FINISHED'}

    def start(self, ctx, A, B, w=None):
        try: self.job = self.ready(A, B, w)
        except geo.JoinError as e: return self.no(ctx, e)
        self.t0 = time.time(); self.clock = ctx.window_manager.event_timer_add(.01, window=ctx.window); return {'RUNNING_MODAL'}

    def halt(self, ctx):
        ctx.window_manager.event_timer_remove(self.clock); self.job = None
        if ctx.area: ctx.area.header_text_set(None)
        ctx.workspace.status_text_set(None)

    def work(self, ctx, ev):
        if self.until:                       # one look at the result, then what the full version does with it
            if ev.type == 'ESC' or ev.type == 'TIMER' and time.time() > self.until:
                self.halt(ctx)
                if ev.type != 'ESC': bpy.ops.skinweld_lite.full('INVOKE_DEFAULT')
                return {'FINISHED'}
            return {'RUNNING_MODAL'}
        if ev.type == 'ESC' and ev.value == 'PRESS': self.job.close(); self.halt(ctx); view.clear(); self.report({'INFO'}, "Stopped. Nothing was changed"); return {'CANCELLED'}
        if ev.type != 'TIMER': return {'RUNNING_MODAL'}
        try: next(self.job)
        except StopIteration as e: self.yes(ctx, e.value); self.until = time.time() + 1.2; ctx.area.header_text_set(None) if ctx.area else None; return {'RUNNING_MODAL'}
        except geo.JoinError as e: self.halt(ctx); return self.no(ctx, e)
        except Exception: self.halt(ctx); raise
        if time.time() - self.t0 > .8 and ctx.area: ctx.area.header_text_set("Welding %s, %d s     Esc: stop" % (self.B.name, time.time() - self.t0))
        return {'RUNNING_MODAL'}


class SKINWELD_LITE_OT_weld(Weld, bpy.types.Operator):
    bl_idname = "skinweld_lite.weld"; bl_label = "Weld One Part"; bl_options = {'REGISTER', 'UNDO', 'BLOCKING'}
    bl_description = "Welds the part onto the body, on a copy. The copy is a still sculpture to keep, render or print: no rig, no shape keys, no UV maps, and textures turn into plain clay. Your two parts are hidden, not changed. Esc stops it"

    @classmethod
    def poll(cls, ctx): return ctx.mode == 'OBJECT' and _pair(ctx)[0] is not None

    def execute(self, ctx):
        try: return self.yes(ctx, geo.finish(self.ready(*_pair(ctx))))
        except geo.JoinError as e: return self.no(ctx, e)

    def invoke(self, ctx, ev):
        if ctx.window is None: return self.execute(ctx)
        r = self.start(ctx, *_pair(ctx))
        if r == {'RUNNING_MODAL'}: ctx.window_manager.modal_handler_add(self)
        return r

    def modal(self, ctx, ev): return self.work(ctx, ev)


class SKINWELD_LITE_OT_preview(Drag, Weld, bpy.types.Operator):
    bl_idname = "skinweld_lite.preview"; bl_label = "Look First"; bl_options = {'REGISTER', 'UNDO', 'GRAB_CURSOR', 'BLOCKING'}
    bl_description = "Draws the weld on your two parts. Move the mouse to change the width, click to weld, Esc to leave"

    @classmethod
    def poll(cls, ctx): return ctx.mode == 'OBJECT' and _pair(ctx)[0] is not None

    def invoke(self, ctx, ev):
        if ctx.area is None or ctx.area.type != 'VIEW_3D': return {'CANCELLED'}
        s = ctx.scene.skinweld_lite; s.message = s.result = ""; return self.begin(ctx, ev, *_pair(ctx), s)

    def modal(self, ctx, ev): return self.work(ctx, ev) if self.job or self.until else self.drag(ctx, ev)

    def done(self, ctx, w, rows): ctx.scene.skinweld_lite.rows = rows; return self.start(ctx, self.p.A, self.p.B, w)


class SKINWELD_LITE_OT_parts(bpy.types.Operator):
    bl_idname = "skinweld_lite.parts"; bl_label = "Show My Two Parts"; bl_options = {'REGISTER', 'UNDO'}
    bl_description = "Takes the two originals out of hiding and hides the welded copy"

    @classmethod
    def poll(cls, ctx): return ctx.mode == 'OBJECT' and _copy(ctx) is not None

    def execute(self, ctx):
        o = _copy(ctx)
        for x in list(ctx.selected_objects): x.select_set(False)
        for k in ("skinweld_lite_part", "skinweld_lite_body"):
            x = o.get(k)
            if x and x.name in ctx.view_layer.objects: x.hide_set(False); x.hide_render = bool(o[k + "_render"]); x.select_set(True); ctx.view_layer.objects.active = x
        o.hide_set(True); o.hide_render = True; view.clear(); return {'FINISHED'}


def _copy(ctx):
    o = ctx.active_object
    return o if o and o.select_get() and o.get("skinweld_lite_body") else None


class SKINWELD_LITE_OT_full(bpy.types.Operator):
    bl_idname = "skinweld_lite.full"; bl_label = "Get SkinWeld"; bl_options = {'INTERNAL'}
    what: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def description(cls, ctx, p): return (MORE[p.what][1][:-1] + ". Only in SkinWeld") if p.what in MORE else "Shows what the full version does and where to get it"

    def invoke(self, ctx, ev): picture.load(); return ctx.window_manager.invoke_props_dialog(self, width=560, title="SkinWeld, the full version", confirm_text="Get SkinWeld")

    def lines(self, ctx):
        s = ctx.scene.skinweld_lite; o = _copy(ctx); r = []
        if self.what in MORE: r += [(MORE[self.what][0] + ": only in SkinWeld.", 'LOCKED'), (MORE[self.what][1], 'BLANK1')]
        elif o and o.name == s.about: r.append(("Welded: %s%s" % (_n(s.new, "new face"), ", no gap." if s.closed else "."), 'CHECKMARK'))
        if o and o.name == s.about and (s.keys or s.bones): r += [(_missing(s.keys, s.bones, s.uvs)[0], 'BLANK1'), ("This copy has none of them. SkinWeld keeps all of them.", 'BLANK1')]
        elif not self.what: r.append((_missing(0, 0, 0)[0], 'BLANK1'))
        return r

    def draw(self, ctx):
        c = self.layout.column(align=True)
        for t, i in self.lines(ctx): c.label(text=t, icon=i)
        picture.draw(self.layout)

    def execute(self, ctx): bpy.ops.wm.url_open(url=GET); return {'FINISHED'}


class SKINWELD_LITE_OT_sample(bpy.types.Operator):
    bl_idname = "skinweld_lite.sample"; bl_label = "Open the Sample"; bl_options = {'REGISTER', 'UNDO'}
    bl_description = "Opens a new scene in this file: a head with rig and shape keys, and two horns. One horn is selected, ready to weld"

    def execute(self, ctx):
        f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample", "SkinWeld_Sample.blend")
        with bpy.data.libraries.load(f, link=False) as (src, dst): dst.scenes = list(src.scenes)
        s = dst.scenes[0]; ctx.window.scene = s; head = next(o for o in s.objects if o.type == 'MESH' and o.name.startswith("Head"))
        for o in s.objects: o.select_set(o == head or o.name.startswith("Horn R"))
        s.view_layers[0].objects.active = head; P = [o.matrix_world @ Vector(c) for o in s.objects if o.type == 'MESH' and o.name.startswith(("Horn", "Eye")) for c in o.bound_box]
        view.frame(ctx, P, .05, turn=(math.radians(74), 0, math.radians(28)))
        return {'FINISHED'}


class SkinWeldLiteSettings(bpy.types.PropertyGroup):
    auto: bpy.props.BoolProperty(name="Auto Width", default=True, description="Fits the width to the size of the join: about a twentieth of the way round it")
    width: bpy.props.FloatProperty(name="Width", default=.02, min=1e-5, soft_max=1, precision=4, subtype='DISTANCE', description="How far the round weld reaches on each side")
    roundness: bpy.props.FloatProperty(name="Roundness", default=.3, min=0, max=.8, subtype='FACTOR', description="0 = flat chamfer, 0.5 = round, 0.8 = tight")
    rows: bpy.props.IntProperty(name="Rows of Faces", default=3, min=1, max=4, description="Rows of new faces")
    message: bpy.props.StringProperty()
    result: bpy.props.StringProperty()
    about: bpy.props.StringProperty()
    new: bpy.props.IntProperty()
    closed: bpy.props.BoolProperty()
    keys: bpy.props.IntProperty()
    bones: bpy.props.IntProperty()
    uvs: bpy.props.IntProperty()


class SKINWELD_LITE_PT_main(bpy.types.Panel):
    bl_label = "SkinWeld Lite"; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = "SkinWeld"

    @classmethod
    def poll(cls, ctx): return not hasattr(bpy.types, "SKINWELD_PT_main")       # the full version is here: step back

    def draw(self, ctx):
        l = self.layout; s = ctx.scene.skinweld_lite; A, B = _pair(ctx); o = _copy(ctx)
        if o and not B:
            b = l.box().column(align=True); b.label(text="Welded", icon='CHECKMARK')
            for t in s.result.split("\n") if o.name == s.about else (): b.label(text=t)
            b.label(text="Your parts are hidden,"); b.label(text="not changed"); l.operator("skinweld_lite.parts", icon='HIDE_OFF')
        else:
            b = l.column(align=True); b.label(text="Body: " + A.name if A else "Select part, then body")
            if B: b.label(text="Part: " + B.name)
            r = l.row(); r.scale_y = 1.6; r.operator("skinweld_lite.weld"); l.operator("skinweld_lite.preview", icon='HIDE_OFF')
            c = l.column(align=True); c.prop(s, "auto"); r = c.row(); r.enabled = not s.auto; r.prop(s, "width"); c.prop(s, "roundness"); c.prop(s, "rows")
            if not A: l.operator("skinweld_lite.sample", icon='FILE_BLEND')
        if s.message:
            b = l.box().column(align=True); b.alert = True; line = ""
            for w in s.message.split():
                if len(line) + len(w) > 26: b.label(text=line); line = ""
                line += w + " "
            b.label(text=line)
        c = l.column(align=True); c.label(text="Only in SkinWeld:")
        for k, t in MORE.items(): c.operator("skinweld_lite.full", text=t[0], icon='LOCKED').what = k
        l.operator("skinweld_lite.full", icon='URL')


CLASSES = (SkinWeldLiteSettings, SKINWELD_LITE_OT_weld, SKINWELD_LITE_OT_preview, SKINWELD_LITE_OT_parts, SKINWELD_LITE_OT_full, SKINWELD_LITE_OT_sample, SKINWELD_LITE_PT_main)


def register():
    for c in CLASSES: bpy.utils.register_class(c)
    bpy.types.Scene.skinweld_lite = bpy.props.PointerProperty(type=SkinWeldLiteSettings); view.register()


def unregister():
    view.unregister(); picture.forget(); del bpy.types.Scene.skinweld_lite
    for c in reversed(CLASSES): bpy.utils.unregister_class(c)
