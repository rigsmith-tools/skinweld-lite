# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the weld goes and what shape it has. It knows points and faces only.

1  find the line where the two surfaces cross
2  cut both surfaces at a fixed distance from it
3  delete the band and everything buried
4  fill the gap with a rounded strip
"""
import bpy, bmesh, math
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

SCALE = [1.0]                # object scale, only for numbers in messages
SRC, SRCF, FID, LID = "_os_src", "_os_fsrc", "_os_fid", "_os_lid"


ODD = []                     # surprises, for the tests: has to stay empty
LAST = {}                    # the crossing line of the last try, to show where it went wrong


class JoinError(Exception):
    """Plain message for the user. Nothing has been changed when it is raised.
    where: points in the space of the body, at the place that has to be looked at."""
    def __init__(self, text, where=None):
        super().__init__(text); self.where = [tuple(p) for p in where] if where is not None else []


class Retry(Exception):
    """This width does not work, a smaller one may."""


# ------------------------------------------------------------------ 1 crossing line

def _crossing(P, TA, TB, jitter):
    """Segments where the triangles TA cross TB. Every hit is keyed by (edge, triangle), so
    neighbouring triangles find the very same point and the line can be chained exactly."""
    PB = P + jitter
    ta = BVHTree.FromPolygons([tuple(p) for p in P], [tuple(map(int, t)) for t in TA], epsilon=float(np.linalg.norm(jitter)) * 2)
    tb = BVHTree.FromPolygons([tuple(p) for p in PB], [tuple(map(int, t)) for t in TB], epsilon=float(np.linalg.norm(jitter)) * 2)
    pairs = np.array(ta.overlap(tb), dtype=np.int64).reshape(-1, 2)
    if not len(pairs):
        return None
    hits = {}

    def edges_vs_tris(Pe, Te, Pt, Tt, ie, it, side):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            e = np.sort(np.stack([Te[ie, a], Te[ie, b]], 1), 1)
            p, q = Pe[e[:, 0]], Pe[e[:, 1]]
            t0, t1, t2 = (Pt[Tt[it, k]] for k in range(3))
            n = np.cross(t1 - t0, t2 - t0)
            dp = np.einsum('ij,ij->i', p - t0, n)
            dq = np.einsum('ij,ij->i', q - t0, n)
            ok = (dp > 0) != (dq > 0)
            d = q - p
            # side of the line pq against each triangle edge, computed from sorted end points
            def vol(ix, iy):
                i, j = Tt[it, ix], Tt[it, iy]
                s = np.where(i < j, 1.0, -1.0)
                lo, hi = np.minimum(i, j), np.maximum(i, j)
                x, y = Pt[lo], Pt[hi]
                return s * np.einsum('ij,ij->i', np.cross(x - p, y - p), d)
            v0, v1, v2 = vol(0, 1), vol(1, 2), vol(2, 0)
            ok &= ((v0 > 0) & (v1 > 0) & (v2 > 0)) | ((v0 <= 0) & (v1 <= 0) & (v2 <= 0))
            for i in np.nonzero(ok)[0]:
                f = dp[i] / (dp[i] - dq[i])
                key = (side, int(e[i, 0]), int(e[i, 1]), int(it[i]))
                hits.setdefault((int(ie[i]), int(it[i])) if side == 0 else (int(it[i]), int(ie[i])), {})[key] = p[i] + d[i] * f

    ia, ib = pairs[:, 0], pairs[:, 1]
    edges_vs_tris(P, TA, PB, TB, ia, ib, 0)
    edges_vs_tris(PB, TB, P, TA, ib, ia, 1)
    pos, link, segA, segB = {}, {}, set(), set()
    for (a, b), h in hits.items():
        if len(h) != 2:
            continue
        (k0, p0), (k1, p1) = h.items()
        pos[k0], pos[k1] = p0, p1
        link.setdefault(k0, []).append(k1)
        link.setdefault(k1, []).append(k0)
        segA.add(a); segB.add(b)
    lines, seen = [], set()
    for k in link:
        if k in seen:
            continue
        comp, stack = [], [k]
        seen.add(k)
        while stack:
            x = stack.pop(); comp.append(x)
            for y in link[x]:
                if y not in seen:
                    seen.add(y); stack.append(y)
        closed = all(len(link[x]) == 2 for x in comp)
        ends = [x for x in comp if len(link[x]) == 1]
        cur, prev, order = (ends or comp)[0], None, []
        used = set()
        while cur is not None and cur not in used:
            used.add(cur); order.append(cur)
            nx = [y for y in link[cur] if y != prev and y not in used]
            prev, cur = cur, (nx[0] if nx else None)
        lines.append((np.array([pos[x] for x in order]), closed))
    return lines, segA, segB


class Line:
    """The crossing line as sample points: distance, which loop, and how far along it."""
    def __init__(self, loops, step):
        pts, self.comp, self.par, self.len = [], [], [], []
        for c, L in enumerate(loops):
            seg = np.roll(L, -1, 0) - L
            ln = np.linalg.norm(seg, axis=1); tot = ln.sum(); self.len.append(tot); run = 0
            for i in range(len(L)):
                k = max(1, int(math.ceil(ln[i] / step)))
                for j in range(k):
                    pts.append(L[i] + seg[i] * (j / k)); self.comp.append(c); self.par.append((run + ln[i] * j / k) / tot)
                run += ln[i]
        self.pts = np.array(pts); self.kd = KDTree(len(pts))
        for i, p in enumerate(pts):
            self.kd.insert(p, i)
        self.kd.balance()
        self.by = []
        for c in range(len(loops)):
            ix = [i for i in range(len(pts)) if self.comp[i] == c]
            k = KDTree(len(ix))
            for i in ix:
                k.insert(pts[i], i)
            k.balance(); self.by.append(k)

    def dist(self, p):
        return self.kd.find(p)[2]


# ------------------------------------------------------------------ 2 cut line on one surface

def _isoline(bm, faces_tri, local, src, line, w, seeds, fine):
    """Closed lines at distance w from the crossing line, on one surface.
    Returns loops of nodes: ('v', BMVert) | ('e', BMEdge, factor) | ('f', BMFace, co), and for each
    span between two nodes the face it runs through."""
    P, V, key = [], [], {}

    def vert(v):
        i = key.get(v)
        if i is None:
            i = key[v] = len(P); P.append(v.co.copy()); V.append(v)
        return i
    tris, face_of, eorig, seed_t = [], [], {}, []
    for ti in local:
        loops, s = faces_tri[ti]
        if s != src:
            continue
        q = [l.vert.co for l in loops]
        near = ti in seeds
        if not near:
            c = (q[0] + q[1] + q[2]) / 3
            r = max((c - x).length for x in q)
            near = line.dist(c) - r < 1.3 * w
        if not near:
            continue
        t = [vert(l.vert) for l in loops]
        for a in range(3):
            v0, v1 = loops[a].vert, loops[(a + 1) % 3].vert
            e = bm.edges.get((v0, v1))
            if e is not None and any(l.edge == e for l in loops[a].face.loops):
                eorig[tuple(sorted((t[a], t[(a + 1) % 3])))] = e
        tris.append(t); face_of.append(loops[0].face); seed_t.append(ti in seeds)
    D = [line.dist(p) for p in P]
    # Edges are halved until they are fine. An edge that stays whole once stays whole for good, so only triangles
    # that were cut in the last round are looked at again. Every triangle keeps its pieces in its own place (node[3]):
    # read out at the end, the order is the one of going through all of them every time.
    top = [[t, f, sd, None] for t, f, sd in zip(tris, face_of, seed_t)]; active, whole, count = top, set(), len(top)
    find, reach = line.kd.find, 1.15 * w
    for _ in range(14):
        mark, todo = {}, []
        for nd in active:
            a, b, c = nd[0]; ks = ((a, b) if a < b else (b, a), (b, c) if b < c else (c, b), (c, a) if c < a else (a, c)); cut = False
            for e in ks:
                if e in mark: cut = True; continue
                if e in whole: continue
                p, q = P[e[0]], P[e[1]]; ln = (p - q).length
                if ln > fine:
                    m = (p + q) * .5; dm = find(m)[2]
                    if dm - ln / 2 < reach:
                        n = mark[e] = len(P); P.append(m); D.append(dm); V.append(None); cut = True
                        o = eorig.get(e)
                        if o is not None: eorig[(e[0], n)] = o; eorig[(e[1], n)] = o
                        continue
                whole.add(e)
            if cut: todo.append((nd, ks))
        if not mark: break
        if count > 400000: raise Retry("too fine")
        active = []
        for nd, ks in todo:
            t = nd[0]; m = [mark.get(e, -1) for e in ks]; k = (m[0] >= 0) + (m[1] >= 0) + (m[2] >= 0)
            if k == 3: out = [[t[0], m[0], m[2]], [m[0], t[1], m[1]], [m[2], m[1], t[2]], m]
            elif k == 1:
                a = 0 if m[0] >= 0 else 1 if m[1] >= 0 else 2
                out = [[t[a], m[a], t[(a + 2) % 3]], [m[a], t[(a + 1) % 3], t[(a + 2) % 3]]]
            else:
                a = 0 if m[0] < 0 else 1 if m[1] < 0 else 2           # edge a stays whole
                b, c = (a + 1) % 3, (a + 2) % 3
                out = [[m[b], t[c], m[c]], [t[a], t[b], m[b]], [t[a], m[b], m[c]]]
            nd[3] = [[x, nd[1], nd[2], None] for x in out]; active += nd[3]; count += len(out) - 1
    tris, face_of, seed_t = [], [], []; st = top[::-1]
    while st:
        nd = st.pop()
        if nd[3] is None: tris.append(nd[0]); face_of.append(nd[1]); seed_t.append(nd[2])
        else: st.extend(reversed(nd[3]))
    # only the part of the surface that really touches the line, not the far side of a thin limb
    D = np.array(D); inb = D < w
    vt = {}
    for i, t in enumerate(tris):
        for v in t:
            if inb[v]:
                vt.setdefault(v, []).append(i)
    ok = set(v for i, t in enumerate(tris) if seed_t[i] for v in t if inb[v]); stack = list(ok)
    while stack:
        for i in vt[stack.pop()]:
            for u in tris[i]:
                if inb[u] and u not in ok:
                    ok.add(u); stack.append(u)
    for v in np.nonzero(inb)[0]:
        if int(v) not in ok:
            D[v] = 3 * w
    # an original point just outside the cut: let the cut run through it, no slivers
    on = set()
    for v, i in key.items():
        if w <= D[i] and D[i] < w * 1.45:
            sh = min(e.calc_length() for e in v.link_edges)
            if D[i] < w + .30 * sh:
                on.add(i)
    Q = np.array([tuple(p) for p in P])
    for _ in range(6):
        E = D.copy()                                    # bend the cut gently out to those points
        for i in on:
            d = D[i] - w; m = d * np.maximum(0, 1 - np.linalg.norm(Q - Q[i], axis=1) / max(4 * d, 1e-12)); E = np.minimum(E, np.where(D < 2 * w, D - m, D))
        for i in on: E[i] = w
        r = _march(P, V, E, w, on, tris, face_of, eorig)
        if not isinstance(r, set):
            return r
        if not r & on:
            raise Retry("cut line touches itself")
        on -= r
    raise Retry("cut line touches itself")


def _march(P, V, D, w, on, tris, face_of, eorig):
    sg = [0 if i in on else (-1 if D[i] < w else 1) for i in range(len(P))]
    link = {}
    for t, f in zip(tris, face_of):
        s = [sg[i] for i in t]
        if -1 not in s:
            continue
        n = []
        for a in range(3):
            i, j = t[a], t[(a + 1) % 3]
            if sg[i] == 0:
                n.append(('o', i))
            if sg[i] * sg[j] < 0:
                n.append(('x',) + tuple(sorted((i, j))))
        if len(n) != 2:
            continue
        link.setdefault(n[0], []).append((n[1], f)); link.setdefault(n[1], []).append((n[0], f))
    bad = {k[1] for k, l in link.items() if len(l) > 2 and k[0] == 'o'}
    if bad:
        return bad
    if any(len(l) > 2 for l in link.values()):
        raise Retry("cut line touches itself")
    gap = [k for k, l in link.items() if len(l) < 2]
    if gap:
        raise JoinError("An open edge of the mesh runs into the join. Close it or move it away from the join.", [P[k[1]] for k in gap])

    def co(k):
        if k[0] == 'o':
            return P[k[1]]
        a, b = k[1], k[2]; f = (w - D[a]) / (D[b] - D[a]); return P[a] + (P[b] - P[a]) * f

    def node(k):
        if k[0] == 'o':
            return ('v', V[k[1]])
        e = eorig.get((k[1], k[2]))
        if e is not None:
            p, a, b = co(k), e.verts[0].co, e.verts[1].co
            return ('e', e, min(max((p - a).dot(b - a) / max((b - a).length_squared, 1e-30), 1e-4), 1 - 1e-4))
        return None
    loops, seen = [], set()
    for k in link:
        if k in seen:
            continue
        order, faces, cur, prev = [], [], k, None
        while True:
            seen.add(cur); order.append(cur)
            opts = [x for x in link[cur] if x[0] != prev] or link[cur][:1]
            nx = opts[0] if len(order) > 1 else link[cur][0]
            faces.append(nx[1]); prev, cur = cur, nx[0]
            if cur == k:
                break
        loops.append([(node(o), co(o), f) for o, f in zip(order, faces)])
    return loops


def _simplify(loop, tol, want):
    """Keep every crossing with a real edge; between them only the points a round line needs.
    -> list of [node, face of the span after it]"""
    n = len(loop); anchors = [i for i in range(n) if loop[i][0] is not None]
    if not anchors:
        pts = np.array([l[1] for l in loop]); ln = np.linalg.norm(np.roll(pts, -1, 0) - pts, axis=1); cum = np.concatenate([[0], np.cumsum(ln)])
        k = max(8, want); out = []
        for j in range(k):
            i = min(int(np.searchsorted(cum, cum[-1] * j / k, 'right')) - 1, n - 1)
            f = (cum[-1] * j / k - cum[i]) / max(ln[i], 1e-30)
            out.append([('f', loop[0][2], pts[i] + (pts[(i + 1) % n] - pts[i]) * f), loop[0][2]])
        return out
    out = []
    for q, a in enumerate(anchors):
        b = anchors[(q + 1) % len(anchors)]
        idx = [a]
        while True:
            i = (idx[-1] + 1) % n; idx.append(i)
            if i == b:
                break
        pts = np.array([loop[i][1] for i in idx]); face = loop[a][2]
        ln = np.linalg.norm(np.diff(pts, axis=0), axis=1); cum = np.concatenate([[0], np.cumsum(ln)])
        at = lambda s: np.array([np.interp(s, cum, pts[:, c]) for c in range(3)])
        fine = [at(cum[-1] * j / 24) for j in range(25)]
        for k in range(1, 25):
            c = [at(cum[-1] * j / k) for j in range(k + 1)]
            dev = 0
            for p in fine:
                dev = max(dev, min(_pseg(p, c[j], c[j + 1]) for j in range(k)))
            if dev < tol:
                break
        for j in range(k):
            out.append([loop[a][0] if j == 0 else ('f', face, c[j]), face])
    return out


def _pseg(p, a, b):
    d = b - a; t = np.clip(np.dot(p - a, d) / max(np.dot(d, d), 1e-30), 0, 1); return np.linalg.norm(p - a - d * t)


# ------------------------------------------------------------------ cutting the bmesh

def _cut(bm, loops):
    """Put the cut lines into the mesh as edges. Blender carries weights, keys and UVs along."""
    per = {}
    for L in loops:
        for nd in L:
            if nd[0][0] == 'e':
                per.setdefault(nd[0][1], []).append(nd)
    for e, nds in per.items():
        v0, v1 = e.verts; done = 0.0; cur = e; start = v0
        for nd in sorted(nds, key=lambda n: n[0][2]):
            f = nd[0][2]
            a = start.co.copy(); b = v1.co.copy(); r = (f - done) / (1 - done)
            _, nv = bmesh.utils.edge_split(cur, start, r)
            nd[0] = ('v', nv); start = nv; done = f; cur = bm.edges.get((nv, v1))
    out = []
    pieces = {}
    for L in loops:
        n = len(L); fixed = [i for i in range(n) if L[i][0][0] == 'v']
        if not fixed:
            out.append(_cut_hole(bm, L, pieces)); continue
        ring = {i: L[i][0][1] for i in fixed}
        for q, a in enumerate(fixed):
            b = fixed[(q + 1) % len(fixed)]; mid = []
            i = (a + 1) % n
            while i != b:
                mid.append(i); i = (i + 1) % n
            va, vb = ring[a], ring[b]
            if va == vb:
                raise Retry("cut line touches itself")
            if not mid and bm.edges.get((va, vb)):
                continue
            face = L[a][1]; cand = [f for f in pieces.get(face, [face]) if f.is_valid and va in f.verts and vb in f.verts]
            if not cand:
                raise Retry("cut line leaves its face")
            nf = None
            for f in cand:
                try:
                    old = set(f.edges)
                    nf, nl = bmesh.utils.face_split(f, va, vb, coords=[Vector(L[i][0][2]) for i in mid])
                except ValueError:
                    nf = None
                if nf:
                    break
            if not nf:
                raise Retry("cut line leaves its face")
            pieces.setdefault(face, [face]).append(nf)
            if mid:
                prev, cur = None, va; walk = []
                es = set(nf.edges) & set(f.edges)
                while cur != vb:
                    e = next((e for e in cur.link_edges if e in es and e.other_vert(cur) != prev and (e not in old)), None)
                    if e is None:
                        raise Retry("cut line leaves its face")
                    prev, cur = cur, e.other_vert(cur); walk.append(cur)
                for i, v in zip(mid, walk):
                    ring[i] = v
        out.append([ring[i] for i in range(n)])
    return out


def _cut_hole(bm, L, pieces):
    """The whole cut line lies inside one face (a pipe on a cube)."""
    face = L[0][1]; pts = [Vector(nd[0][2]) for nd in L]; n = len(pts); c = sum(pts, Vector()) / n
    cand = [f for f in pieces.get(face, [face]) if f.is_valid and bmesh.geometry.intersect_face_point(f, c - f.normal * (c - f.verts[0].co).dot(f.normal))]
    if not cand:
        raise Retry("cut line leaves its face")
    f = cand[0]; vs = list(f.verts)
    best = None
    for a in range(len(vs)):
        for b in range(a + 1, len(vs)):
            if len(vs) > 3 and bm.edges.get((vs[a], vs[b])):
                continue
            i = min(range(n), key=lambda i: (pts[i] - vs[a].co).length); j = min(range(n), key=lambda j: (pts[j] - vs[b].co).length)
            if i == j:
                continue
            s = (pts[i] - vs[a].co).length + (pts[j] - vs[b].co).length + abs(abs(i - j) - n / 2) * (pts[0] - pts[1]).length
            if best is None or s < best[0]:
                best = (s, a, b, i, j)
    if best is None:
        raise Retry("no room for the cut line")
    _, a, b, i, j = best
    half = [i]
    while half[-1] != j:
        half.append((half[-1] + 1) % n)
    rest = [j]
    while rest[-1] != i:
        rest.append((rest[-1] + 1) % n)
    before = set(bm.verts)
    nf, _ = bmesh.utils.face_split(f, vs[a], vs[b], coords=[pts[k] for k in half])
    pool = [v for v in nf.verts if v in f.verts and v not in before]
    ring = {k: min(pool, key=lambda v: (v.co - pts[k]).length) for k in half}
    mid = rest[1:-1]
    if not mid or not pool:
        raise Retry("no room for the cut line")
    m = pts[mid[len(mid) // 2]]
    tgt = [q for q in (f, nf) if bmesh.geometry.intersect_face_point(q, m)]
    if not tgt:
        raise Retry("no room for the cut line")
    before = set(bm.verts)
    nf2, _ = bmesh.utils.face_split(tgt[0], ring[j], ring[i], coords=[pts[k] for k in mid])
    pool = [v for v in nf2.verts if v in tgt[0].verts and v not in before]
    if not pool:
        raise Retry("no room for the cut line")
    for k in mid:
        ring[k] = min(pool, key=lambda v: (v.co - pts[k]).length)
    pieces.setdefault(face, [face]).extend([nf, nf2])
    if len(set(ring.values())) != n:
        raise Retry("no room for the cut line")
    return [ring[k] for k in range(n)]


# ------------------------------------------------------------------ inside or outside

def _winding(p, Q, T):
    a, b, c = Q[T[:, 0]] - p, Q[T[:, 1]] - p, Q[T[:, 2]] - p
    la, lb, lc = (np.linalg.norm(x, axis=1) for x in (a, b, c))
    num = np.einsum('ij,ij->i', a, np.cross(b, c))
    den = la * lb * lc + np.einsum('ij,ij->i', a, b) * lc + np.einsum('ij,ij->i', b, c) * la + np.einsum('ij,ij->i', c, a) * lb
    return float(np.arctan2(num, den).sum() / (2 * math.pi))


# ------------------------------------------------------------------ 3b no thin faces beside the join

THIN = .13                   # thinner than this part of the usual edge at the join = repaired


def _height(P):
    """thickness of a face: its area over its longest reach"""
    n = Vector()
    for i in range(1, len(P) - 1): n += (P[i] - P[0]).cross(P[i + 1] - P[0])
    return n.length / max(max((p - q).length for p in P for q in P), 1e-30)


def _fnormal(P):
    n = Vector()
    for i in range(1, len(P) - 1): n += (P[i] - P[0]).cross(P[i + 1] - P[0])
    return n.normalized()


def _tidy(bm, rings, new, needles=True):
    """Where the cut crosses two edges close to one point it leaves two cut points almost on each other, and
    needles beside them. Cut points are slid together, needles handed over to the strip. Points of the
    original never move. rings: lists of verts, changed in place. new: the points of the cut, a set of our own,
    because Blender's operators use the tag of a point for themselves."""
    fid = bm.faces.layers.int[FID]; seamy = lambda v: any(not e.smooth or e.seam or len({f.material_index for f in e.link_faces}) > 1 for e in v.link_edges)
    every = [(R[i - 1].co - R[i].co).length for R in rings for i in range(len(R))]; mid = float(np.median(every)); on = {v for R in rings for v in R}; count = 0
    for _ in range(6):
        change = 0
        # a) cut points too close to the next one
        for s, R in enumerate(rings):
            while len(R) > 6:
                own = float(np.median([(R[i - 1].co - R[i].co).length for i in range(len(R))])); lim = .28 * min(own, mid * 2)
                todo = sorted(((R[i - 1].co - R[i].co).length, i) for i in range(len(R))); hit = False
                for d, i in todo:
                    if d >= lim: break
                    u, v = R[i - 1], R[i]
                    if u not in new and v not in new: continue
                    # who stays: a point of the original, then one on a seam or hard edge, then the one with room on its other side
                    room = lambda k, st: (R[k].co - R[(k + st) % len(R)].co).length
                    rank = lambda x, r: (x not in new, seamy(x), r)
                    if rank(u, room((i - 1) % len(R), -1)) < rank(v, room(i, 1)): keep, go = v, u
                    else: keep, go = u, v
                    if go not in new or not _slide(bm, go, keep): continue
                    R.remove(go); on.discard(go); new.discard(go); hit = True; change += 1; break
                if not hit: break
        if not needles: count += change; break
        # b) needles that lie along the cut: out, the strip takes their place
        for R in rings:
            i = 0
            while i < len(R):
                a, b = R[i - 1], R[i]; e = bm.edges.get((a, b)); i += 1
                if e is None or len(e.link_faces) != 1: continue
                f = e.link_faces[0]
                if _height([v.co for v in f.verts]) >= THIN * mid: continue
                if e != max(f.edges, key=lambda x: x.calc_length()): continue      # else the cut would run there and back
                rest = [v for v in f.verts if v not in (a, b)]
                if any(v in on or v.is_boundary for v in rest) or sum(x.is_boundary for x in f.edges) != 1: continue
                l = next(l for l in f.loops if l.edge == e); walk = []; q = l.link_loop_next.link_loop_next
                while q.vert != l.vert: walk.append(q.vert); q = q.link_loop_next     # from the end of e round to its start
                if l.vert == a: walk.reverse()
                bm.faces.remove(f); bm.edges.remove(e); k = R.index(b); R[k:k] = walk; on.update(walk); change += 1
        # c) needles with their long side inside the skin: one face with the neighbour there
        for R in rings:
            for v in list(R):
                for f in list(v.link_faces):
                    if not f.is_valid or _height([x.co for x in f.verts]) >= THIN * mid: continue
                    for e in [max(f.edges, key=lambda e: e.calc_length())]:      # only across the long side, any other gives a crossed face
                        if len(e.link_faces) != 2 or not e.smooth or e.seam: continue
                        g = next(x for x in e.link_faces if x != f)
                        if len(f.verts) + len(g.verts) - 2 > 4 or g.material_index != f.material_index or f.normal.dot(g.normal) < .8 and f.calc_area() > 1e-3 * g.calc_area(): continue
                        if not _convex(f, g, e): continue
                        keep_id = g[fid]
                        try: n = bmesh.utils.face_join([g, f])
                        except ValueError: n = None
                        if n: n[fid] = keep_id; n.normal_update(); change += 1; break
        count += change
        if not change: break
    return count


def _convex(f, g, e):
    """f and g as one face without e: does every corner turn the same way?"""
    l = next(l for l in f.loops if l.edge == e); P = []; q = l.link_loop_next
    while q != l: P.append(q.vert.co); q = q.link_loop_next
    m = next(m for m in g.loops if m.edge == e); q = m.link_loop_next
    while q != m: P.append(q.vert.co); q = q.link_loop_next
    n = _fnormal(P); k = len(P)
    return all((P[i] - P[i - 1]).cross(P[(i + 1) % k] - P[i]).dot(n) >= 0 for i in range(k))


def _slide(bm, go, keep):
    """go becomes keep. Not if a face would turn over or become a needle itself."""
    for f in go.link_faces:
        if keep in f.verts:
            if len(f.verts) == 3: continue
            P = [v.co for v in f.verts if v != go]
        else: P = [keep.co if v == go else v.co for v in f.verts]
        old = [v.co for v in f.verts]
        if _fnormal(P).dot(_fnormal(old)) < .5 and _height(old) > 1e-3 * _longest(old): return False
        if _height(P) < .5 * _height(old) and _height(P) < .05 * _longest(P): return False
    # two faces that would become the same one
    for e in go.link_edges:
        x = e.other_vert(go)
        if x != keep and bm.edges.get((x, keep)) and not any(keep in f.verts and x in f.verts and go in f.verts for f in go.link_faces): return False
    bmesh.ops.weld_verts(bm, targetmap={go: keep}); return keep.is_valid


def _longest(P): return max((p - q).length for p in P for q in P)


# ------------------------------------------------------------------ 4 the strip

def _pair(A, B, ta, tb):
    """Pair the points of two closed lines. Quads wherever both step on, triangles for the rest."""
    na, nb = len(A), len(B)
    j0 = min(range(nb), key=lambda j: (A[0] - B[j]).length_squared)
    B2 = [B[(j0 + j) % nb] for j in range(nb)] + [B[j0]]; A2 = list(A) + [A[0]]
    PA = np.array([tuple(v) for v in A2]); PB = np.array([tuple(v) for v in B2])
    ua = np.array([(t - ta[0]) % 1 for t in ta] + [1.0]); ub = np.array([(tb[(j0 + j) % nb] - ta[0] + .5) % 1 - .5 if j < nb // 2 else (tb[(j0 + j) % nb] - ta[0]) % 1 for j in range(nb)] + [1.0])
    L = max(np.linalg.norm(np.diff(PA, axis=0), axis=1).sum(), 1e-12)
    cost = np.linalg.norm(PA[:, None] - PB[None], axis=2) + np.abs(ua[:, None] - ub[None]) * L
    INF = 1e30; C = np.full((na + 1, nb + 1), INF); back = np.zeros((na + 1, nb + 1), int); C[0, 0] = cost[0, 0]
    tri = .35 * L / max(na, nb)
    for i in range(na + 1):
        for j in range(nb + 1):
            if i and j and C[i - 1, j - 1] + cost[i, j] < C[i, j]: C[i, j] = C[i - 1, j - 1] + cost[i, j]; back[i, j] = 1
            if i and C[i - 1, j] + cost[i, j] + tri < C[i, j]: C[i, j] = C[i - 1, j] + cost[i, j] + tri; back[i, j] = 2
            if j and C[i, j - 1] + cost[i, j] + tri < C[i, j]: C[i, j] = C[i, j - 1] + cost[i, j] + tri; back[i, j] = 3
    r = []; i, j = na, nb
    while i or j:
        r.append((i % na, (j0 + j) % nb)); b = back[i, j]
        if b == 1: i -= 1; j -= 1
        elif b == 2: i -= 1
        else: j -= 1
    r.reverse()
    return r


def _touch(bm, strip, big_faces=()):
    """New faces that cut into another face: (of the same skin, of a separate piece such as hair or a belt)."""
    skin = set(strip); st = list(strip)
    while st:
        for e in st.pop().edges:
            for g in e.link_faces:
                if g not in skin: skin.add(g); st.append(g)
    P = [v.co for f in strip for v in f.verts]; lo = [min(p[k] for p in P) for k in range(3)]; hi = [max(p[k] for p in P) for k in range(3)]
    def close(f):
        return all(min(v.co[k] for v in f.verts) <= hi[k] and max(v.co[k] for v in f.verts) >= lo[k] for k in range(3))
    bm.verts.index_update(); V = np.array([v.co[:] for v in bm.verts]); lo, hi = np.array(lo), np.array(hi); r = max((e.calc_length() for f in strip for e in f.edges), default=0) * 8
    pick = np.nonzero(((V >= lo - r) & (V <= hi + r)).all(1))[0]; bm.verts.ensure_lookup_table()
    cand = {f for i in pick for f in bm.verts[i].link_faces}; cand |= {f for f in big_faces if f.is_valid}; near = [f for f in cand if close(f)]
    def tree(fs):
        P, T, own = [], [], []
        for f in fs:
            v = [x.co for x in f.verts]; n = len(P); P += v
            for i in range(1, len(v) - 1): T.append((n, n + i, n + i + 1)); own.append(f)
        return BVHTree.FromPolygons(P, T), own
    ta, fa = tree(strip); tb, fb = tree(near); same, other = set(), set()
    for i, j in ta.overlap(tb):
        f, g = fa[i], fb[j]
        if f != g and not set(f.verts) & set(g.verts): (same if g in skin else other).add(f)
    return len(same), len(other), [tuple(f.calc_center_median()) for f in same]


def _closest(P, TA, TB):
    """the place where the two parts come nearest to each other"""
    t = BVHTree.FromPolygons([tuple(p) for p in P], [tuple(map(int, x)) for x in TA]); v = np.unique(TB); v = v[:: max(1, len(v) // 4000)]; best = None
    for i in v:
        c, _, _, d = t.find_nearest(P[i])
        if c is not None and (best is None or d < best[0]): best = (d, c, P[i])
    return [] if best is None else [best[1], best[2]]


def shape(A, B, slots=(0, 0)):
    """Both parts in one throw-away bmesh. Points on top of each other (UV seams) count as one.
    slots: for each part the number of every material in the new mesh."""
    bm = bmesh.new(); vs = bm.verts.layers.int.new(SRC); fs = bm.faces.layers.int.new(SRCF); fi = bm.faces.layers.int.new(FID); li = bm.loops.layers.int.new(LID); M = A.matrix_world.inverted() @ B.matrix_world; shut = first = 0
    for s, o in ((0, A), (1, B)):
        me = o.data; at, own = {}, []; edge = {}
        for p in me.polygons:
            for k in p.edge_keys: edge[k] = edge.get(k, 0) + 1
        rim = {v for k, n in edge.items() if n == 1 for v in k}
        for v in me.vertices:
            k = tuple(round(x, 6) for x in v.co) if v.index in rim else None
            if k in at: own.append(at[k]); shut += 1; continue
            n = bm.verts.new(M @ v.co if s else v.co); n[vs] = s; own.append(n)
            if k: at[k] = n
        for p in me.polygons:
            q = [own[i] for i in p.vertices]
            if len(set(q)) < 3: continue
            try: f = bm.faces.new(q)
            except ValueError: continue
            f[fs] = s; f[fi] = p.index; f.smooth = p.use_smooth; f.material_index = slots[s][min(p.material_index, len(slots[s]) - 1)] if slots[s] else 0
            for l, i in zip(f.loops, p.loop_indices): l[li] = first + i + 1
        for e in me.edges:
            if e.use_edge_sharp:
                x = bm.edges.get((own[e.vertices[0]], own[e.vertices[1]])) if own[e.vertices[0]] != own[e.vertices[1]] else None
                if x: x.smooth = False
        first += len(me.loops)
    bm.normal_update(); return bm, shut


def join_bmesh(bm, width, roundness=.5, rows=3, tidy=2, smooth=2):
    """bm holds both parts, faces and verts tagged 0 / 1 in the int layer SRC."""
    vs, fs = bm.verts.layers.int[SRC], bm.faces.layers.int[SRCF]; fid = bm.faces.layers.int[FID]
    bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table(); bm.verts.index_update(); bm.faces.index_update()
    tri = [(t, t[0].face[fs]) for t in bm.calc_loop_triangles()]
    P = np.array([tuple(v.co) for v in bm.verts], float); T = np.array([[l.vert.index for l in t] for t, _ in tri]); S = np.array([s for _, s in tri])
    size = float(np.linalg.norm(P.max(0) - P.min(0)))
    ia, ib = np.nonzero(S == 0)[0], np.nonzero(S == 1)[0]
    r = _crossing(P, T[ia], T[ib], np.array([.7131, .5437, .4421]) * size * 2e-6)
    if r is None or not r[0]:
        raise JoinError("The two parts don't cross. Push one a little into the other.", _closest(P, T[ia], T[ib]))
    lines, sa, sb = r
    # specks where two faces barely touch: they vanish inside the band of a real loop, or have no size at all
    ln = [float(np.linalg.norm(np.roll(L, -1, 0) - L, axis=1).sum()) for L, _ in lines]; keep_l = []
    for i, (L, c) in enumerate(lines):
        j = int(np.argmax(ln))
        if i != j and (ln[i] < 1e-4 * size or (ln[i] < .5 * width and np.linalg.norm(lines[j][0] - L.mean(0), axis=1).min() < .8 * width)): continue
        keep_l.append((L, c))
    lines = keep_l
    if not all(c for _, c in lines):
        raise JoinError("The parts don't cross all the way round. Push one deeper, or close the opening that sticks out.", [q for L, c in lines if not c for q in (L[0], L[-1])])
    ext = max(float(np.ptp(L, axis=0).max()) for L, _ in lines)
    if width < .004 * ext:
        raise JoinError("Width is too small for this join. Try %.3g or more, or Auto Width." % (.01 * ext * SCALE[0]), np.vstack([L for L, _ in lines]))
    if width > .75 * ext:
        raise Retry("too wide for this part")
    line = Line([L for L, _ in lines], width / 16)
    LAST['line'] = line.pts; LAST['loops'] = len(lines); LAST['mesh'] = (P, {0: T[ia], 1: T[ib]}, [L for L, _ in lines])
    C = P[T].mean(1); rad = np.linalg.norm(P[T] - C[:, None], axis=2).max(1); lo, hi = line.pts.min(0), line.pts.max(0)
    box = np.linalg.norm(np.maximum(0, np.maximum(lo - C, C - hi)), axis=1) - rad < 2.6 * width; kd = KDTree(len(line.pts)); [kd.insert(q, i) for i, q in enumerate(line.pts)]; kd.balance()
    local = {i for i in np.nonzero(box)[0].tolist() if kd.find(C[i])[2] - rad[i] < 2.8 * width} | {int(ia[i]) for i in sa} | {int(ib[i]) for i in sb}; local = sorted(local)
    LAST['work'] = len(local)
    seeds = {0: {int(ia[i]) for i in sa}, 1: {int(ib[i]) for i in sb}}
    before = len(bm.faces)
    raw = [_isoline(bm, tri, local, s, line, width, seeds[s], width / 4) for s in (0, 1)]
    cnt = [sum(sum(1 for n in L if n[0] is not None) for L in raw[s]) / max(1, len(raw[s])) for s in (0, 1)]
    simp = [[_simplify(L, width * .1, int(round(cnt[1 - s] or 24))) for L in raw[s]] for s in (0, 1)]
    verts0 = set(bm.verts)
    rings = []
    for s in (0, 1):
        rings += [(s, R) for R in _cut(bm, simp[s])]
    # ---- 3 delete the band and what is buried
    bm.faces.index_update()                  # a fixed order everywhere: the same parts always give the same mesh
    cutE, kill, keep = set(), set(), set()
    bm.normal_update()
    for s, R in rings:
        for i, v in enumerate(R):
            e = bm.edges.get((v, R[(i + 1) % len(R)]))
            if e is None or len(e.link_faces) != 2:
                raise Retry("cut line is broken")
            cutE.add(e)
    for s, R in rings:
        for i, v in enumerate(R):
            u = R[(i + 1) % len(R)]; e = bm.edges.get((v, u)); m = (v.co + u.co) / 2
            sc = []
            for l in e.link_loops:
                t = l.link_loop_next.vert.co - l.vert.co; sc.append((-line.dist(m + l.face.normal.cross(t).normalized() * width * .25), l.face))
            sc.sort(key=lambda x: x[0]); keep.add(sc[0][1]); kill.add(sc[1][1])
    def flood(start):
        seen, st = set(start), list(start)
        while st:
            for e in st.pop().edges:
                if e in cutE: continue
                for g in e.link_faces:
                    if g not in seen: seen.add(g); st.append(g)
        return seen
    band = flood(kill)
    if band & keep:
        raise Retry("the band runs into itself")
    comps, left = [], set(keep)
    while left:
        c = flood([min(left, key=lambda f: f.index)]); comps.append(c); left -= c
    Tn = {s: T[S == s] for s in (0, 1)}
    dead = set(); rim = {s: (P[T[S == s]].reshape(-1, 3).min(0), P[T[S == s]].reshape(-1, 3).max(0)) for s in (0, 1)}
    def winding(f, o):
        p = np.array(f.calc_center_median(), float)
        return 0.0 if (p < rim[o][0]).any() or (p > rim[o][1]).any() else abs(_winding(p, P, Tn[o]))
    for c in comps:
        smp = sorted(c, key=lambda f: f.index)[:: max(1, len(c) // 9)][:9]; s = smp[0][fs]
        inside = np.median([winding(f, 1 - s) for f in smp]) > .5
        if inside: dead |= c
    alive = [R for R in rings if any(f not in band and f not in dead for f in R[1][0].link_faces)]
    used = {}
    for s, R in alive:
        votes = [line.comp[line.kd.find(v.co)[1]] for v in R]; used.setdefault(max(set(votes), key=votes.count), {}).setdefault(s, []).append(R)
    for c in range(len(lines)):
        u = used.get(c, {})
        if len(u.get(0, [])) != 1 or len(u.get(1, [])) != 1:
            raise Retry("one side has no clean edge")
    for v in bm.verts: v.tag = False
    cut_new = [v for s, R in alive for v in R if v not in verts0]
    for v in cut_new:
        v.tag = True
    bmesh.ops.delete(bm, geom=sorted(band | dead, key=lambda f: f.index), context='FACES')
    cut_new = [v for v in cut_new if v.is_valid]
    # n-gons left by the cut
    big = [f for f in dict.fromkeys(f for s, R in alive for v in R for f in v.link_faces) if len(f.verts) > 4]
    if big:
        q = bmesh.ops.triangulate(bm, faces=big, quad_method='BEAUTY', ngon_method='BEAUTY')
        bmesh.ops.join_triangles(bm, faces=[f for f in q['faces'] if f.is_valid], cmp_uvs=True, cmp_materials=True, cmp_seam=True, cmp_sharp=True, angle_face_threshold=.6, angle_shape_threshold=.9)
    bm.normal_update(); fresh = set(cut_new)
    LAST['late'] = True                      # from here on less tidying can change the outcome
    tidied = _tidy(bm, [R for _, R in alive], fresh, tidy > 1) if tidy else 0
    if tidied:                                       # two triangles left by the cut make a quad again
        ts = [f for f in dict.fromkeys(f for _, R in alive for v in R if v in fresh for f in v.link_faces) if len(f.verts) == 3]
        bmesh.ops.join_triangles(bm, faces=ts, cmp_uvs=True, cmp_materials=True, cmp_seam=True, cmp_sharp=True, angle_face_threshold=.6, angle_shape_threshold=.9)
    cut_new = [v for v in cut_new if v in fresh]
    for v in bm.verts: v.tag = v in fresh
    refinfo = {}
    for s, R in alive:
        for i, v in enumerate(R):
            e = bm.edges.get((v, R[(i + 1) % len(R)]))
            if e is None or len(e.link_faces) != 1: raise Retry("one side has no clean edge")
            f = e.link_faces[0]; refinfo[e] = (f.material_index, f.smooth)
    # ---- 4 the strip
    new_faces, new_verts = [], []
    nq = nt = 0
    for c in range(len(lines)):
        RA, RB = used[c][0][0], used[c][1][0]
        def par(R):
            t = [line.par[line.by[c].find(v.co)[1]] for v in R]
            return t, sum(((t[i] - t[i - 1] + .5) % 1) - .5 for i in range(len(R)))
        ta, da = par(RA); tb, db = par(RB)
        if da < 0: RA = RA[::-1]; ta = ta[::-1]
        if db < 0: RB = RB[::-1]; tb = tb[::-1]
        rungs = _pair([v.co for v in RA], [v.co for v in RB], ta, tb); n = len(rungs)
        # corner point of every rung: on the crossing line, between both ends
        Q = []
        for a, b in rungs:
            d = ((tb[b] - ta[a] + .5) % 1) - .5; t = (ta[a] + d / 2) % 1; Q.append(t)
        cp = np.array([line.par[i] for i in range(len(line.par)) if line.comp[i] == c]); cx = np.array([line.pts[i] for i in range(len(line.par)) if line.comp[i] == c])
        Q = [Vector([np.interp(t, np.append(cp, 1.0), np.append(cx[:, k], cx[0, k])) for k in range(3)]) for t in Q]
        # A point that serves many rungs would pinch the inner rows. For those the rung starts from a
        # place on the line next to it, so only the outermost row has the fan.
        def ends(R, t, own, oth, to):
            m, n = len(R), len(own); out = [(x, x, 0.0) for x in own]; grp = {}
            for k, x in enumerate(own): grp.setdefault(x, []).append(k)
            for x, ks in grp.items():
                c = len(ks)
                if c == 1: continue
                if ks[0] == 0 and ks[-1] == n - 1:          # the round starts inside this fan
                    j = next((j for j in range(1, c) if ks[j] != ks[j - 1] + 1), 0); ks = ks[j:] + ks[:j]
                gap = [abs((t[(x + s) % m] - t[x] + .5) % 1 - .5) for s in (-1, 1)]; off = []
                for k in ks:
                    d = (to[oth[k]] - t[x] + .5) % 1 - .5; off.append(d / max(gap[int(d > 0)], 1e-9))
                top = .5 * (c - 1) / c                      # evenly spread, also against the next fan
                if off[0] < -top or off[-1] > top or min(off[j] - off[j - 1] for j in range(1, c)) < .5 / c:
                    off = [-top + 2 * top * j / (c - 1) for j in range(c)]
                for k, f in zip(ks, off): out[k] = (x, (x + (1 if f > 0 else -1)) % m, abs(f))
            return out
        ea = ends(RA, ta, [r[0] for r in rungs], [r[1] for r in rungs], tb); eb = ends(RB, tb, [r[1] for r in rungs], [r[0] for r in rungs], ta)
        def pin(R, e):                                   # a real corner of the part keeps its rung
            m = len(R); c = [(R[i].co - R[i - 1].co).angle(R[(i + 1) % m].co - R[i].co, 0) > .6 for i in range(m)]; return np.array([c[x] and f == 0 for x, z, f in e])
        # Even steps along the join. Without it a wide face sits beside a narrow one and subdivision shows folds.
        def even(R, e, rounds=12, reach=.6):
            m, n = len(R), len(e); seg = np.array([(R[(i + 1) % m].co - R[i].co).length for i in range(m)]); at = np.concatenate([[0], np.cumsum(seg)]); tot = at[-1]
            u = np.array([(at[x] + f * seg[x]) if z != (x - 1) % m or f == 0 else at[x] - f * seg[z] for x, z, f in e])
            d = (np.diff(np.append(u, u[0])) + tot / 2) % tot - tot / 2; u = u[0] + np.concatenate([[0], np.cumsum(d[:-1])]); turn = d.sum()
            if abs(turn - tot) > 1e-3 * tot or d.min() < -1e-6 * tot: return e
            o = u.copy(); room = np.full(n, reach * tot / n); room[pin(R, e)] = 0
            for _ in range(rounds):
                u = np.clip(u + .5 * ((np.append(u[1:], u[0] + tot) + np.insert(u[:-1], 0, u[-1] - tot)) / 2 - u), o - room, o + room)
            r = []
            for x in u % tot:
                i = min(int(np.searchsorted(at, x, 'right')) - 1, m - 1); r.append((i, (i + 1) % m, float(np.clip((x - at[i]) / max(seg[i], 1e-30), 0, 1))))
            return r
        if n > 5 and rows > 1 and smooth:
            hold = pin(RA, ea) | pin(RB, eb); ea, eb = even(RA, ea), even(RB, eb)
            # the rungs moved, so the place on the crossing line they aim at moves with them, in even steps too
            on = lambda R, e: [line.par[line.by[c].find(R[x].co.lerp(R[z].co, f))[1]] for x, z, f in e]
            u = np.array([(p + (((q - p + .5) % 1) - .5) / 2) % 1 for p, q in zip(on(RA, ea), on(RB, eb))])
            d = (np.diff(np.append(u, u[0])) + .5) % 1 - .5
            if smooth > 1 and abs(d.sum() - 1) < 1e-6:
                u = u[0] + np.concatenate([[0], np.cumsum(d[:-1])])
                for _ in range(6): u = np.where(hold, u, .5 * u + .25 * (np.append(u[1:], u[0] + 1) + np.insert(u[:-1], 0, u[-1] - 1)))
                Q = [Vector([np.interp(t % 1, np.append(cp, 1.0), np.append(cx[:, k], cx[0, k])) for k in range(3)]) for t in u]
        def curve(pa, pb, q, t):
            h = min(roundness * 1.2, .96); c1 = pa.lerp(q, h); c2 = pb.lerp(q, h)
            return pa * (1 - t) ** 3 + c1 * 3 * t * (1 - t) ** 2 + c2 * 3 * t * t * (1 - t) + pb * t ** 3
        grid = [[RA[a] for a, _ in rungs]]
        for row in range(1, rows):
            t = row / rows; cur = []
            for k, (a, b) in enumerate(rungs):
                x, y = ea[k], eb[k]; pa = RA[x[0]].co.lerp(RA[x[1]].co, x[2]); pb = RB[y[0]].co.lerp(RB[y[1]].co, y[2]); q = Q[k]
                v = bm.verts.new(curve(pa, pb, q, t), RA[a] if t < .5 else RB[b]); new_verts.append(v)
                v[vs] = 2; cur.append(v)
            grid.append(cur)
        grid.append([RB[b] for _, b in rungs])
        # winding: run against the neighbour on side A
        e0 = bm.edges.get((RA[0], RA[1])); l0 = e0.link_loops[0]; flip = l0.vert == RA[0]
        half = (rows + 1) // 2
        def edge_ref(R, i, j):
            e = bm.edges.get((R[i], R[j])) if i != j else None
            return e if e in refinfo else None
        cols = []
        for k in range(n):
            (a0, b0), (a1, b1) = rungs[k - 1], rungs[k]
            cols.append((edge_ref(RA, a0, a1), edge_ref(RB, b0, b1)))
        def fill(side):
            last = next(x[side] for x in reversed(cols) if x[side]); o = []
            for x in cols:
                last = x[side] or last; o.append(last)
            return o
        rA, rB = fill(0), fill(1)
        for k in range(n):
            for row in range(rows):
                p = [grid[row][k - 1], grid[row][k], grid[row + 1][k], grid[row + 1][k - 1]]
                q = []
                for v in p:
                    if v not in q: q.append(v)
                if len(q) < 3: continue
                if flip: q.reverse()
                try: f = bm.faces.new(q)
                except ValueError: raise Retry("strip folds onto itself")
                s = 0 if row < half else 1; ref = (rA if s == 0 else rB)[k]; mi, sm_ = refinfo[ref]
                f.material_index = mi; f.smooth = sm_; f[fs] = 2; f[fid] = -1; new_faces.append(f)
                nq += len(q) == 4; nt += len(q) == 3
    bm.normal_update()
    for f in new_faces:
        for e in f.edges:
            if len(e.link_faces) != 2 or not e.is_contiguous:
                raise Retry("the strip is not closed")
    if any(f.calc_area() < 1e-14 for f in new_faces):
        raise Retry("the strip folds onto itself")
    touch, graze, spots = _touch(bm, new_faces, bm.faces if len(bm.faces) < 3000 else [f for f in bm.faces if f.calc_area() > 4 * width * width])
    fold = max((e.calc_face_angle(0) for f in new_faces for e in f.edges), default=0)       # sharpest turn between two faces
    return dict(work=len(local), spots=spots, touch=touch, fold=fold, graze=graze, before=before, after=len(bm.faces), band=len(new_faces), quads=nq, tris=nt, loops=len(lines), width=width,
                new_verts=len(new_verts) + len(cut_new), faces=new_faces, line=line, tidied=tidied)


def _buried():
    """Crossing lines of the last try that no width can close: on one of the two surfaces both sides of the line lie
    inside the other mesh, as on skin under a shirt. Nothing would be left there to join to."""
    from mathutils.bvhtree import BVHTree
    P, T, lines = LAST['mesh']; Q = [Vector(p) for p in P.tolist()]; tree = {s: BVHTree.FromPolygons(Q, T[s].tolist()) for s in (0, 1)}; out = []
    for L in lines:
        n = len(L); e = 2e-3 * float(np.ptp(L, axis=0).max()); low = {0: [], 1: []}
        for i in range(0, n, max(1, n // 9)):
            p = Vector(((L[i] + L[(i + 1) % n]) / 2).tolist()); t = Vector((L[(i + 1) % n] - L[i]).tolist())
            if t.length < 1e-12: continue
            for s in (0, 1):
                h = tree[s].find_nearest(p); d = h[1].cross(t.normalized())
                if d.length < .1: continue
                d = d.normalized() * e; low[s].append(min(abs(_winding(np.array(p + d), P, T[1 - s])), abs(_winding(np.array(p - d), P, T[1 - s]))))
        if any(len(x) > 2 and np.median(x) > .6 for x in low.values()): out.append(L)
    return out


def _pinched(least):
    """Places where a crossing line comes back to itself, closer than the narrowest band: the part only grazes the
    body there and the bands of both sides would run together at every width."""
    out = []
    for L in LAST['mesh'][2]:
        seg = np.roll(L, -1, 0) - L; ln = np.linalg.norm(seg, axis=1); tot = float(ln.sum()); step = max(least * .15, tot / 1500); q, at, run = [], [], 0.0
        for i in range(len(L)):
            k = max(1, int(math.ceil(ln[i] / step)))
            for j in range(k): q.append(L[i] + seg[i] * (j / k)); at.append(run + ln[i] * j / k)
            run += ln[i]
        q, at = np.array(q), np.array(at)
        for i in range(len(q)):
            d = np.linalg.norm(q - q[i], axis=1); a = np.abs(at - at[i]); a = np.minimum(a, tot - a)
            if ((d < least) & (a > np.maximum(4 * d, tot * .2))).any(): out.append(q[i:i + 1])
    return out


def finish(steps):
    """runs a job that is cut into steps to its end, in one go"""
    while True:
        try: next(steps)
        except StopIteration as e: return e.value


def solve(*a, **k): return finish(solve_steps(*a, **k))


def solve_steps(fresh, w, roundness, rows):
    """Yields before every try, so that the caller can listen for Esc. Closing it leaves nothing behind.
    Find a width that gives a clean join. fresh() -> (bmesh of both parts, points closed).
    Too wide or tangled: go narrower. New faces cutting into a crease: go wider, so that the band swallows the
    crease; if that fails, narrower. No clean way = refuse. Only copies are ever touched here."""
    todo, done, tried, why, creased, spots, work, layers, pinch = [w], set(), [], '', False, [], 0, None, False; LAST.clear()
    while todo and len(done) < 8 and not (creased and work > 3e4) and work < 6e4:          # a part pushed deep into a dense body: say so soon
        w1 = todo.pop(0); key = round(w1 / w, 3)
        if key in done: continue
        done.add(key); best = None
        try:
            # the smoothest way first; less of it before the width changes
            for tidy, smooth in ((2, 2), (2, 0), (2, 1), (1, 2), (1, 0), (0, 0)) if len(done) == 1 else ((2, 2), (0, 0)):
                if best and best[0][0] and work > 3e4: break
                if best and tidy < 2 and not best[2]['tidied']: break        # nothing was tidied, less of it is the same
                try: yield w1
                except GeneratorExit:
                    if best: best[1].free()
                    raise
                bm, seams = fresh(); LAST['work'] = 0; LAST['late'] = False
                try: st = join_bmesh(bm, w1, roundness, rows, tidy, smooth)
                except Retry as e:
                    why = str(e); bm.free(); work += LAST['work']
                    if layers is None and why.startswith(("one side", "the band")):          # asked once, only after a try has failed
                        layers = _buried() if LAST.get('loops', 1) > 1 else []
                        if not layers: layers = _pinched(w * .133); pinch = bool(layers)
                        if layers:
                            if best: best[1].free(); best = None
                            todo = []; break
                    if tidy == 2 and smooth == 2 and why.startswith(("too", "cut", "no room", "the band")): break      # not a matter of tidying
                    if not LAST['late'] and (tidy, smooth) in ((2, 2), (0, 0)):              # failed before anything was tidied: the other ways would fail the same
                        work += LAST['work'] * ((5 if len(done) == 1 else 1) if tidy else 0); break
                    continue
                except JoinError:
                    bm.free()
                    if best: best[1].free()
                    raise
                except Exception:                        # a case nobody thought of: this width is given up, not the user's file
                    import traceback
                    ODD.append(traceback.format_exc()); print("SkinWeld:", ODD[-1]); why = "a special case in the mesh"; bm.free(); continue
                mark = (st['touch'], max(round(st['fold'], 1), .7)); work += LAST['work']
                if best is None or mark < best[0]:
                    if best: best[1].free()
                    best = (mark, bm, st, seams)
                else: bm.free()
                if best[0] == (0, .7) or (tidy, smooth) != (2, 2) and best[0][0] == 0 and best[0][1] < 1.6: break
            if best is None: raise Retry(why)
            _, bm, st, seams = best
            if st['touch'] == 0: st['tried'] = tried; return bm, st, seams
            tried.append((round(w1, 5), '%d new faces cut into a crease' % st['touch'])); bm.free()
            spots = spots or st['spots']
            if not creased: creased = True; todo = [w1 * f for f in (1.25, 1.5, 1.8, .75, .56)]
        except Retry as e:
            why = str(e); tried.append((round(w1, 5), why))
            if not creased and not layers: todo.append(w1 * .75)
    if pinch: raise JoinError("The part only grazes the body at this place. Push it deeper or move it a little.", np.vstack(layers))
    if layers: raise JoinError("The part goes through two layers here, like a shirt over skin. Split off the layer you don't need (Edit Mode, L, then P), or move the part to a place with one layer.", np.vstack(layers))
    if creased and LAST.get('loops', 1) > 1:
        raise JoinError("The part goes in and out of the body in %d places and the joins have no room beside each other. Move, turn or resize it so that it goes in only once. Nothing was changed." % LAST['loops'], LAST.get('line', ()))
    if creased:
        raise JoinError("The join would cut into a tight crease next to it. Move the part a little, or smooth the crease first. Nothing was changed.", spots)
    if LAST.get('loops', 1) > 1:
        raise JoinError("The part crosses the body in %d places that are too close together. Move it so that it goes in only once, or make the width smaller." % LAST['loops'], LAST.get('line', ()))
    raise JoinError("No clean join at this width (%s). Make the width smaller, or move the part." % why, LAST.get('line', ()))


def _co(me):
    a = np.empty(len(me.vertices) * 3, 'f'); me.vertices.foreach_get('co', a); return a.reshape(-1, 3)


def rig_of(o):
    r = [m.object for m in o.modifiers if m.type == 'ARMATURE' and m.object and m.show_viewport]
    if not r and o.parent and o.parent.type == 'ARMATURE' and o.parent_type == 'ARMATURE': r = [o.parent]
    return r[0] if r else None


def check(A, B):
    """Everything that would end in a wrong mesh is said before anything is touched."""
    if A is None or B is None or A == B or A.type != 'MESH' or B.type != 'MESH':
        raise JoinError("Select two meshes: first the part, then the body.")
    for o in (A, B):
        if not len(o.data.polygons): raise JoinError('"%s" has no faces.' % o.name)
        s = o.matrix_world.to_scale()
        if max(map(abs, s)) > 1.02 * min(map(abs, s)):
            raise JoinError('"%s" is scaled unevenly. Apply its scale first (Ctrl+A, Scale).' % o.name)
        if o.matrix_world.determinant() < 0:
            raise JoinError('"%s" is mirrored by a negative scale. Apply its scale first (Ctrl+A, Scale).' % o.name)
        for m in o.modifiers:
            if m.show_viewport and m.type not in {'ARMATURE'} and (o == B or m.type in {'MIRROR', 'ARRAY', 'BOOLEAN', 'SOLIDIFY', 'NODES', 'REMESH', 'DECIMATE'}):
                raise JoinError('"%s" has the modifier "%s". Apply it or switch it off first.' % (o.name, m.name))
    ra, rb = rig_of(A), rig_of(B)
    if ra and rb and ra != rb:
        raise JoinError('The parts use two rigs, "%s" and "%s". Join the rigs first (Ctrl+J), then the parts.' % (ra.name, rb.name))
    dg = bpy.context.evaluated_depsgraph_get()
    for o in (A, B):
        if not (rig_of(o) or o.data.shape_keys): continue
        off = [m for m in o.modifiers if m.show_viewport and m.type != 'ARMATURE']
        for m in off: m.show_viewport = False
        try:
            dg.update(); ev = o.evaluated_get(dg); me = ev.to_mesh(); base = _co(o.data)
            if o.data.shape_keys:
                k = np.empty(len(base) * 3, 'f'); o.data.shape_keys.reference_key.data.foreach_get('co', k); base = k.reshape(-1, 3)
            moved = len(me.vertices) == len(base) and np.abs(_co(me) - base).max() > 1e-4 * max(1e-9, float(np.ptp(base, axis=0).max()))
            ev.to_mesh_clear()
        finally:
            for m in off: m.show_viewport = True
        if moved:
            raise JoinError('"%s" is posed. Set the rig to Rest Position and all shape keys to 0, then place the part.' % o.name)
    return ra or rb


ROUND = .055                 # measured: good widths picked by hand were 4 to 7 % of the way round the part


def suggest_width(A, B):
    """A start value from the size of the join itself: a part of the way round it. Without a join, from the overlap."""
    V, T = [], []
    for o in (A, B):
        me = o.data; me.calc_loop_triangles(); t = np.empty(len(me.loop_triangles) * 3, 'i'); me.loop_triangles.foreach_get('vertices', t); m = np.array(o.matrix_world); V.append(_co(me) @ m[:3, :3].T + m[:3, 3]); T.append(t.reshape(-1, 3))
    lo, hi = np.maximum(V[0].min(0), V[1].min(0)), np.minimum(V[0].max(0), V[1].max(0)); P = np.vstack(V); T[1] = T[1] + len(V[0]); size = float(np.linalg.norm(np.ptp(P, axis=0)))
    near = [t[((P[t].max(1) >= lo - size * 1e-5) & (P[t].min(1) <= hi + size * 1e-5)).all(1)] for t in T]
    r = _crossing(P, near[0], near[1], np.array([.7131, .5437, .4421]) * size * 2e-6) if len(near[0]) and len(near[1]) else None
    if r and r[0]: return ROUND * max(float(np.linalg.norm(np.roll(L, -1, 0) - L, axis=1).sum()) for L, _ in r[0])
    over = float(np.sort(np.maximum(hi - lo, 0))[1]); return max(over * .15, size * .002)


