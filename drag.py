# SPDX-License-Identifier: GPL-3.0-or-later
"""The live preview of one part: listens to the mouse, draws, makes nothing."""
import math, time
import bpy
from . import geometry, view


class Preview:
    def __init__(self, A, B, s):
        self.A, self.B, self.s, self.rows, self.scale, self.job, self.st, self.msg, self.todo = A, B, s, s.rows, 1.0, None, None, "", True
        self.M = A.matrix_world.copy(); self.k = abs(self.M.to_scale()[0]); self.bm = None; self.base = 0.0
        try: geometry.check(A, B); self.base = geometry.suggest_width(A, B) if s.auto else s.width; self.bm, _ = geometry.shape(A, B)
        except geometry.JoinError as e: self.msg = str(e); self.todo = False

    def width(self): return self.base * self.scale

    def change(self, scale=None, rows=None):
        if scale is not None: self.scale = min(max(scale, .1), 10)
        if rows is not None: self.rows = min(max(rows, 1), 4)
        self.halt()
        if self.bm: self.todo = view.stale[0] = True

    def halt(self):
        if self.job: self.job.close(); self.job = None

    def busy(self): return self.job is not None or self.todo

    def step(self):
        """one try further, so that the mouse is heard in between; False when it is done"""
        if self.job is None:
            if not self.todo: return False
            self.job = self._work()
        try: next(self.job)
        except StopIteration: self.job = None
        return True

    def _work(self):
        view_new = None; where = []; self.st = None; self.msg = ""
        try:
            geometry.SCALE[0] = self.k; bm, st, _ = yield from geometry.solve_steps(lambda: (self.bm.copy(), 0), self.width() / self.k, self.s.roundness, self.rows)
            view_new = view.strip_mesh(st, self.M); self.st = {"band": st["band"]}; bm.free()
        except geometry.JoinError as e: self.msg = str(e); where = [self.M @ geometry.Vector(p) for p in e.where]
        view.items.clear(); view.stale[0] = False; self.todo = False
        if view_new: view.show(self.B.name, *view_new)
        view.mark(where, max(self.B.dimensions) * .012)

    def head(self):
        u = bpy.context.scene.unit_settings; w = self.width(); r = "Width %s   Rows %d   " % (bpy.utils.units.to_string(u.system, 'LENGTH', w * u.scale_length, precision=3) if u.system != 'NONE' else "%.4g" % w, self.rows)
        return r + ("working..." if self.busy() else self.msg or "%d new faces" % self.st["band"])

    def free(self):
        self.halt()
        if self.bm: self.bm.free(); self.bm = None


class Drag:
    def begin(self, ctx, ev, A, B, s):
        view.clear(); self.p = Preview(A, B, s); self.x = ev.mouse_x; self.v = 0.0; self.at = 0.0; self.go = False
        self.timer = ctx.window_manager.event_timer_add(.04, window=ctx.window); ctx.window_manager.modal_handler_add(self); self.head(ctx); return {'RUNNING_MODAL'}

    def head(self, ctx): ctx.area.header_text_set(self.p.head()); ctx.workspace.status_text_set("Mouse: width   Shift: fine   Up, Down: rows   Click or Enter: weld   Esc: leave"); ctx.area.tag_redraw()

    def end(self, ctx):
        ctx.window_manager.event_timer_remove(self.timer); ctx.area.header_text_set(None); ctx.workspace.status_text_set(None); self.p.free(); view.clear()

    def drag(self, ctx, ev):
        if ev.type == 'MOUSEMOVE':
            d = ev.mouse_x - self.x; self.x = ev.mouse_x
            if d and not self.go: self.v += d * (.0005 if ev.shift else .0035); self.p.change(scale=math.exp(self.v)); self.at = time.time(); self.head(ctx)
        elif ev.type == 'TIMER':
            if (self.go or time.time() - self.at > .08) and self.p.step(): self.head(ctx)
            elif self.go:
                self.go = False
                if not self.p.msg: return self.take(ctx)
        elif ev.value == 'PRESS' and ev.type in {'UP_ARROW', 'DOWN_ARROW'}: self.go = False; self.p.change(rows=self.p.rows + (1 if ev.type == 'UP_ARROW' else -1)); self.head(ctx)
        elif ev.value == 'PRESS' and ev.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'}:
            if not self.p.busy(): return self.take(ctx)
            self.go = True
        elif ev.type in {'ESC', 'RIGHTMOUSE'}: self.end(ctx); return {'CANCELLED'}
        else: return {'PASS_THROUGH'}
        return {'RUNNING_MODAL'}

    def take(self, ctx): w = self.p.width(); rows = self.p.rows; self.end(ctx); return self.done(ctx, w, rows)
