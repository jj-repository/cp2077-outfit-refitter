"""Fit 2.0: the geometry of a refit.

1. Body-to-body correspondence by UV (corr, carry): the bodies share their skin textures, so the same UV in the same
   body part is the same anatomical spot. Nearest-3D only where the UV layouts differ (vanilla's lower legs / feet).
2. Height-preserving carry: a garment vertex near the skin goes to the same anatomical spot of the target body, at its
   own original height over the skin (bind -> carry).
3. Mesh-aware solve (solve): the pointwise carry is a constraint only where it is reliable (close to the skin, one
   clear closest skin point); the rest of the garment follows on its own connectivity (Laplacian of the displacement,
   coincident split vertices welded), so loose and bridging parts keep their shape.
4. Rigid parts (same skin weights on every vertex of a connected part) move by one best-fit rigid transform.
5. Collision safety net against the body as the game shows it, offsets smoothed over the mesh, the order of stacked
   layers kept (clear).
6. Per-vertex rotation of the deformation, for normals and tangents (rotations).
"""

import os

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

import refit as R

SLIDE_FREE = 0.003  # a way along the skin that a whole ring of the body shares counts from here on (shared_slide)
UV_TOL = 0.003  # UV distance up to which two bodies' UVs count as the same spot
NEAR, FAR = 0.005, 0.020  # m over the skin: full pointwise constraint up to NEAR, none from FAR
MINVIS = 0.001  # m: the least clearance of a visible vertex of a garment that relied on the body being crushed
MINOWN = 0.0002  # m: the same for a garment that never did (BV's own Angel pasties sit 0.3 mm over the skin)
KEEP = 0.002  # m: a vertex the author had at least this high never ends lower than this
PRIOR = 1e-3  # weight of the body displacement field for unconstrained vertices (vs 1 per mesh edge)
SLIDE_ROUNDS, SLIDE_ANCHOR, SLIDE_PLANE = 4, 0.05, 10  # sliding solve: rounds, pull to the anatomical place, hold to the height (vs 1 per edge)
SLIDE_TIE, SLIDE_PART = 0.003, 0.001  # m: separate pieces this close are tied (ties) when sliding alone parts them this much, where it parts them half of it
FILL_SMOOTH = 4  # 'fill' match: rounds of smoothing the filled displacement (corr; ELEGY: 3 leaves more coat flips, 6 folds the cleavage band)
SLIDE_MAX = 150000  # welded vertices up to which the sliding solve is run (memory / time)
TINY = 0.012  # m: a loose piece up to this size (a stud, a ring) is fitted and lifted as one
LONE = 0.03  # m: ... and one with nothing else around it (a ring, a star of a piercing) up to this size
GROUP_GAP, GROUP_SIZE = 0.0025, 0.045  # m: small pieces this close (a barbell's balls and bar) are one, up to this size
PAIR = 0.015  # m: two equal tiny pieces this close, nothing else around: the ends of a barbell whose bar is not modelled
RIGID_SIZE, RIGID_RMS = 0.06, 0.002  # m: a stiff part is at most this big, or its soft fit is this close to rigid
RIGID_HEIGHT_SHARE = 0.5  # ... and moves its vertices by at most this share of their height over the skin (95 %)
SQ_SPREAD = (12, 0.85)  # squashed shape: rings / share per ring for spreading its lift over the crushed body
HARD = 30.0  # weight of a fully reliable pointwise constraint
TEAR_BODY = 1.2  # a carried edge up to this times the body field's edge (+ 1 mm) is no tear, however stretched
CONTACT = 0.002  # m: vertices of two separate pieces of a mesh this close touch (a buckle on a strap)
FOLLOW_GAP = 0.008  # m: a small piece follows only when the fit pulled it this far from what it sits on (median joint;
# backpack chest buckle 14 mm, a jacket's chest badge 4.5 mm that the author's refit leaves as 2.0 does)
STRETCH_OK = 1.3  # x: an edge stretch the guard accepts anyway (authors' own refits reach 1.36x; fitcheck allows 1.6x)
ATTACH, ATTACH_FADE = 0.004, 0.05  # m: a vertex this close to a hard part of the outfit stays on it; the hold fades over about this length
TATTOO = 0.001  # m: the base game's body tattoo layers over the vanilla skin (5 meshes: 0.94 - 1.04 mm)
INK_GAP = 0.001  # m: a garment keeps its original gap over the decal layer up to this much (a decal draws through a
# garment that comes closer: Kriostech bodysuit, original 0.5 % of its surface under the layer, refit on EBB 5-12 %).
# Not more: 2 mm covers no more surface (Pt5 pants on EBB: under the layer 0.17 / 0.18 %, bodysuit 0.27 / 0.27 %) but
# lifted garments that were nowhere near the layer (Pt5 shoe belt 34 -> 303 flips, 38 at 1 mm; pants 27 -> 2 turned)
INK_MIN = 0.0006  # m: ... and at least this much (a garment the author had at or under the layer: the fishnet stocking
# band at 1 mm showed Angel's / EVE's tattoos through it in jagged streaks). Not more: at 1 mm the floor lifted the hems
# of tight tops (Maniekk Pt5 top1 on EVE: stretch 1.9 -> 3.5x, top 2.2 -> 2.9x; at 0.6 mm 2.4x / 2.6x); fitcheck 2a
# wants more than 0.5 mm
INK_SIDE = 0.003  # m: a vertex this close to the layer's rim (the layer's direction across the skin's) is measured by
# heights over the skin instead (beside a patch edge it was left under the layer: fitcheck 2a on Angel)
INK_FAR = 0.006  # m: decal layer parts further off the target skin are not cleared (Ishtar's upper back: up to 56 mm)
INK_FACING = 0.5  # the layer's and the skin's directions away from the body agree at least this much (cos), else
# the nearest layer part is across a valley
INK_SLOPE = 0.2  # a lift over the decal layer fades by this much per m of skin around it (4 mm over 2 cm: ink_lift, hill)
INK_BRAKE = 0.2  # ... and grows by this much per m around a spot it may not lift
INK_STACK = 0.003  # m: the underside of a strap this close to its outside (skin points) may lie in the decal layer (ink_lift, under)
INK_FOLD = 0.01  # m: a lift goes along the skin's direction averaged this far around the vertex (ink_lift, out)
CELL = 0.0002  # m: how far hill may be off
INK_MOVE = 0.004  # m: nor is a vertex the layer would lift further (a layer part that is not over the vertex's skin); no vertex rises more in all
DRAPE = 1.0  # share of the way a garment gets its own surface back instead of following the new body's small dips and bumps (drape)
DRAPE_SIZE = 0.076  # m: size of what it no longer follows
DRAPE_ROUND = 0.5  # that size on breasts and buttocks, in shares: they are followed more closely
DRAPE_SLACK = 0.0005  # m: how much closer to the skin a bump may come
DRAPE_BACK = 0.03  # m: over this it runs back to where the fit put it, around a spot it would lay into another part of the body
DRAPE_REST = 0.076  # m: ... then it goes down again by the least room within this distance, so it rests on the bumps
DRAPE_RIM = 0.038, 0.07, 0.008  # m: ... where it ends within this distance; that runs out over the second into the cloth and is no more than the third (Ishtar: a fold across the top of her butt)
DRAPE_INK = 0.010  # m: nor under a tattoo layer by a lift of more than this
DRAPE_SEEN = 0.015  # m: a spot with no cloth on one whole side within this distance is where the garment ends (borders)
FACE_MOST = 0.02  # m over the skin: no higher is a triangle's corner lifted for the triangle's middle (face_floors)
EVEN_FROM = 3.0, 0.005  # ... only in a piece with an edge longer than this many times its own length and by this many m than before the drape (measured: bodysuits up to 4.0 mm, the faulty pieces 6.4 .. 13.8 mm)
BETWEEN = 0.04  # m: a vertex this deep "in" the body isn't hidden under the skin, it lies between two skins (a thong's string between the legs: 71 mm; hidden parts of a bodysuit: 11 .. 23 mm)
EVEN_LEFT = 3.0, 0.003  # ... and only when the finished cloth still has an edge this many times and this many m longer than its own (still_torn): what one sees as a tear, no gap in the numbers (measured mm over: .. 3.5, 3.2 | 3.0, 2.7 ..)
EVEN_TURNED = 5e-4  # m2: ... or this much of it is turned over there (measured without the repair: 53 cm2, a bodysuit 11 and 7 in the cleavage | 4, 2, 1 ..)
EVEN_AREA = 0.04  # m: no further than this from such an edge is anything changed
REPAIR_FOR = [""]  # the mesh being refit (note_repair)
EVEN = 2.0, 1.3, 0.0003  # an edge longer than this many times its own length, and than this many times before the drape, + m, is pulled apart (even_out)
DRAPE_EDGE = 0.012  # m: an open edge the author let stand further off isn't meant to lie on the skin (a coat's hem)
DRAPE_CELL = DRAPE_SIZE / 6  # m: the skin's cells this is worked out in
DRAPE_TIPS = 0.05, 0.10  # m: none this close to the line between the breast / butt tips, in full from the second on
DRAPE_TIGHT = 0.001, 0.0025  # m: a garment this low over the skin (median) follows every dip (a stocking); from the second on none
FACE_MIN = 0.0005  # m: the least height of a triangle's interior over a shown body shape (face_floors)


def on_foot(X, h0):
    """Does the garment X (heights h0 over the source body) cover the foot or ankle? (Anklets have 9 % of their vertices
    at the skin there, high heels 29, shoes 76; pants and bodysuits 0.)"""
    return ((X[:, 1] < FOOT_TOP) & (np.abs(h0) < FAR)).mean() > 0.01


def leg_shapes(cage, foot):
    """refit.leg_shapes; foot: for a garment that covers the foot they count from SHIN on ('|shin'). It is made for one
    foot, flat or high heel, and fitted to the full body's, as its author did. Cleared of both meshes, Bai Moqing's
    anklets left their foot (0 -> 156 layer flips); measured by the base game's one mesh, the flat foot, a high heel's
    ankle strap counted as hidden and sank into EBB's ankle."""
    return [s + "|shin" if foot else s for s in R.leg_shapes(cage)]


def base(spec):
    """The body spec without its 'extra' geometry: the surface the correspondence works on."""
    return ";".join(p for p in spec.split(";") if not R.spec_opts(p)[3])


def with_legs(shown, tgt, foot=False):
    """The shapes `shown` plus the lower legs the game shows on body tgt (leg_shapes; foot: on_foot), each once, and each
    'extra' part of a spec (the nipple patch) a shape of its own: as one surface the nearest of two overlapping shapes
    hides the other (the base game's nipple patch sits up to 5 cm inside Lush's breast: a garment 3 cm inside the
    breast measured 3 cm over the patch)."""
    out = []
    for s in list(shown) + leg_shapes(tgt, foot):
        for p in [base(s)] + [p for p in s.split(";") if R.spec_opts(p)[3]]:
            if p and p not in out:
                out.append(p)
    return out


def _uniq(A, **kw):
    """np.unique(A, axis=0, **kw) of whole numbers: each row packed into one number, about 10 times faster."""
    if not len(A):
        return np.unique(A, axis=0, **kw)
    lo = A.min(0).astype(np.int64)
    n = [int(x) for x in A.max(0).astype(np.int64) - lo + 1]
    if float(np.prod(n, dtype=float)) > 4e18:
        return np.unique(A, axis=0, **kw)
    k = np.zeros(len(A), np.int64)
    for c, m in enumerate(n):
        k = k * m + (A[:, c].astype(np.int64) - lo[c])
    out = np.unique(k, **kw)
    u, rest = (out[0], out[1:]) if kw else (out, ())
    rows = np.empty((len(u), len(n)), A.dtype)
    for c in reversed(range(len(n))):
        u, rows[:, c] = u // n[c], u % n[c] + lo[c]
    return (rows, *rest) if kw else rows


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


# ---------------- 1. correspondence ----------------


def _locator(tgt, keys):
    """UV triangles of target parts `keys` (part numbers): (triangle numbers, their UVs, kd-tree of UV centres)."""
    ck = ("loc", tgt, keys)
    if ck not in R._CORR:
        F = R.surface(tgt)[2]
        UV, part, _ = R.surface_uv(tgt)
        fsel = np.nonzero(np.isin(part[F[:, 0]], keys))[0]
        tri = UV[F[fsel]]
        R._CORR[ck] = (fsel, tri, cKDTree(tri.mean(1)))
    return R._CORR[ck]


def _part_map(src, tgt):
    """{source part number: (target part numbers)}: the same file + submesh when the target has it, else the target
    parts no source part matches (a chest add-on mesh stands in for the hidden chest submeshes)."""
    ks, kt = R.surface_uv(src)[2], R.surface_uv(tgt)[2]
    rest = tuple(i for i, k in enumerate(kt) if k not in ks)
    return {i: ((kt.index(k),) if k in kt else rest) for i, k in enumerate(ks)}


def uv_locate(uv, part, X, src, tgt):
    """Where UVs `uv` of source parts `part` lie on target body tgt: -> (triangle corners (n, 3) into surface(tgt),
    barycentric weights, UV miss). Among triangles that hold the UV (mirrored halves share UVs) the one nearest in
    3D to X wins. miss = inf where the target has no such part. What misses in its own part is looked up in the other
    parts of the same mesh file, at most 10 cm away: LUSH's submesh 1 is the breasts, the game's the shoulders (34 % of the
    chest matched, garments went to the nearest point, 44 mm off its nipple)."""
    Pt, _, Ft, t3d = R.surface(tgt)
    UVt, partt, _ = R.surface_uv(tgt)
    n = len(uv)
    f, bu, miss = np.zeros((n, 3), np.int64), np.zeros((n, 3)), np.full(n, np.inf)
    pm = _part_map(src, tgt)
    ks, kt = R.surface_uv(src)[2], R.surface_uv(tgt)[2]
    for p, own in [(p, own) for p in np.unique(part) for own in (True, False)]:
        keys = pm.get(int(p), ())
        sel = np.nonzero(part == p)[0]
        if p >= 0 and not own:
            keys = tuple(i for i, k in enumerate(kt) if k[0] == ks[p][0] and i not in keys)
            sel = sel[miss[sel] >= UV_TOL]
        if p < 0 or not keys or not len(sel):
            continue
        fsel, tri, tree = _locator(tgt, keys)
        if not len(fsel):
            continue
        k = min(16, len(fsel))
        for s in range(0, len(sel), 20000):
            i = sel[s : s + 20000]
            # candidates: the k nearest triangles in UV, and the k nearest in 3D (toes and fingers stack many UV
            # charts on each other; the bodies are close enough there for the 3D neighbours to hold the right one)
            tg = fsel[tree.query(uv[i], k=k)[1].reshape(len(i), k)]
            t3 = t3d.query(X[i], k=k)[1].reshape(len(i), k)
            tg = np.concatenate([tg, t3], 1)
            T = np.concatenate([UVt[Ft[tg]], np.zeros(tg.shape + (3, 1))], -1)
            x = np.concatenate([uv[i], np.zeros((len(i), 1))], 1)[:, None]
            U = R.closest_on_triangles(x, T[..., 0, :], T[..., 1, :], T[..., 2, :])
            dd = np.linalg.norm(x - (U[..., None] * T).sum(-2), axis=-1)
            dd[~np.isin(partt[Ft[tg][..., 0]], keys)] = np.inf
            fc = Ft[tg]
            d3 = np.linalg.norm(
                (U[..., None] * Pt[fc]).sum(-2) - X[i][:, None], axis=-1
            )
            hitc = dd < 1e-4  # triangles that hold the UV: the nearest in 3D; none: the nearest in UV
            best = np.where(hitc.any(1), np.where(hitc, d3, np.inf).argmin(1), (dd + 0.01 * d3).argmin(1))
            r = np.arange(len(i))
            g = r if own else r[(dd[r, best] < UV_TOL) & (d3[r, best] < 0.1)]
            f[i[g]], bu[i[g]], miss[i[g]] = fc[g, best[g]], U[g, best[g]], dd[g, best[g]]
    return f, bu, miss


def skeleton_vote(src, tgt, f, bu, Ps):
    """Per source vertex, 1 where the UV mapping is the anatomical one and 0 where the nearest point of the target's
    skin is: the bodies share one skeleton, so the same spot of the body carries the same bone weights. Compared are
    the vertex's own weights with those at its UV target and at its nearest target point (L1 distance), smoothed
    over the surface. On the chest the UV mapping wins by far (vanilla -> Angel 0.02 vs 0.23); on EVE's thighs the
    UVs have slid 8 mm down the leg against the weights and the nearest point wins. All 1 when a body has no skin, or
    weights of its own (bodies.json 'weights_differ'): LUSH's breast lost to the nearest point, 44 mm off its nipple."""
    if R.body_opt(src, "weights_differ") or R.body_opt(tgt, "weights_differ"):
        return np.ones(len(Ps))
    try:
        na, Ja, Wa, _ = R.body_skin(src)
        nb, Jb, Wb, _ = R.body_skin(tgt)
    except (KeyError, IndexError, ValueError):
        return np.ones(len(Ps))
    if len(Ja) != len(Ps) or not Wa.any() or not Wb.any():
        return np.ones(len(Ps))
    names = sorted(set(na) | set(nb))

    def dense(nm, J, W):
        col = np.array([names.index(x) for x in nm])
        D = np.zeros((len(J), len(names)), np.float32)
        np.add.at(D, (np.repeat(np.arange(len(J)), J.shape[1]), col[J].ravel()), W.ravel())
        return D

    A, B = dense(na, Ja, Wa), dense(nb, Jb, Wb)
    fv, bn = R.skin_height(Ps, tgt, faces=True)[3:]
    euv = np.abs((bu[..., None] * B[f]).sum(1) - A).sum(1)
    enn = np.abs((bn[..., None] * B[fv]).sum(1) - A).sum(1)
    pref = np.clip(0.5 + (enn - euv) / 0.05, 0, 1)
    nbr = cKDTree(Ps).query(Ps, k=min(24, len(Ps)))[1]
    for _ in range(3):
        pref = pref[nbr].mean(1)
    return np.clip((pref - 0.3) / 0.3, 0, 1)


def shared_slide(Ps, S):
    """How far each source vertex's UV spot went up / down for no reason of shape: S = its way along the skin (UV spot
    minus nearest point). Where the whole ring of the body around it (front, sides, back) went the same way, the texture
    is laid out lower on that body, the body itself has not moved: EVE's lies 9 - 20 mm lower from the waist to the
    thighs, and clothes slid 16 mm down there (Hyst's own versions: 7). A breast or a buttock moves only its side of the
    ring and keeps its way. -> what to take off again (n,), 0 for the first SLIDE_FREE."""
    body = (np.abs(Ps[:, 0]) < 0.22) & (Ps[:, 1] > 0.45)  # without the arms, from the knees up
    if not body.any():  # no UV spot at all (Solo, Songbird: 'match': 'nearest'): nothing slid
        return np.zeros(len(Ps))
    lv = np.arange(np.nanmin(Ps[:, 1]), np.nanmax(Ps[:, 1]) + 0.02, 0.02)
    c = np.zeros(len(lv))
    for i, y in enumerate(lv):
        k = body & (np.abs(Ps[:, 1] - y) < 0.02)
        if k.sum() >= 20:
            lo, hi = np.quantile(S[k, 1], (0.2, 0.8))
            c[i] = min(hi, 0) + max(lo, 0)  # what (nearly) all of the ring shares; 0 when it goes both ways
    for _ in range(4):
        c = np.convolve(np.pad(c, 1, "edge"), (0.25, 0.5, 0.25), "valid")
    c = np.interp(Ps[:, 1], lv, c)
    own = np.clip(3 - np.abs(S[:, 1]) / np.maximum(np.abs(c), 1e-4), 0, 1)  # far more than its ring: its shape moved
    own *= np.clip((1.30 - Ps[:, 1]) / 0.15, 0, 1)  # the breast carries the skin under and beside it along
    return np.sign(c) * np.maximum(np.abs(c) - SLIDE_FREE, 0) * own * body


def slide_back(p, up, tgt):
    """Skin points p of body tgt moved up by -up (n,) along the skin, in steps of at most 5 mm."""
    k = np.nonzero(np.abs(up) > 1e-5)[0]
    n = int(np.ceil(np.abs(up).max() / 0.005)) if len(k) else 0
    p = p.copy()
    for _ in range(n):
        p[k] = R.skin_height(p[k] - np.outer(up[k] / n, [0, 1.0, 0]), tgt)[1]
    return p


def corr(src, tgt):
    """Correspondence src body -> tgt body per source vertex (cached): dict with
    T: target point (same UV in the same part; nearest target vertex, smoothed, where the UVs don't match),
    ok: UV match, w: 1 where the UV mapping is used, fading to 0 within 2 cm of a vertex without a match,
    D: displacement field (w * UV + (1 - w) * nearest-3D), Dnn: the nearest-3D field alone, tree: kd-tree of the
    source vertices."""
    ck = ("corr", src, tgt)
    if ck not in R._CORR:
        Ps = R.surface(src)[0]
        Pt = R.surface(tgt)[0]
        UV, part, _ = R.surface_uv(src)
        f, bu, miss = uv_locate(UV, part, Ps, src, tgt)
        ok = miss < UV_TOL
        Tuv = (bu[..., None] * Pt[f]).sum(1)
        stree = cKDTree(Ps)
        Dnn = R.skin_height(Ps, tgt)[1] - Ps  # nearest point of the target's skin
        nb = stree.query(Ps, k=6)[1]
        for _ in range(2):
            Dnn = Dnn[nb].mean(1)
        # a lone wrong hit (toes: stacked UV charts): far off what its neighbours do -> treated as no match
        ok &= np.linalg.norm(Tuv - Ps - np.median((Tuv - Ps)[nb], axis=1), axis=1) < 0.02
        if "nearest" in (R.match_mode(src), R.match_mode(tgt)):  # UVs laid out differently: projection everywhere
            ok[:] = False
        if "fill" in (R.match_mode(src), R.match_mode(tgt)) and ok.any() and not ok.all():
            # parts whose UVs mostly miss have another layout (their few hits are chance); there the UV displacement of
            # the matched parts is spread smoothly over the body (harmonic fill on the welded surface) and then moved
            # along the body's own normal onto the target's skin (so it grows with a bigger chest)
            for pp in np.unique(part):
                if ok[part == pp].mean() < 0.5:
                    ok[part == pp] = False
            Fb = R.surface(src)[2]
            _, wi = _uniq(np.round(Ps / 1e-5).astype(np.int64), return_inverse=True)
            wi = wi.ravel()
            Wf = wi[Fb]
            Ew = _uniq(np.sort(np.vstack([Wf[:, [0, 1]], Wf[:, [1, 2]], Wf[:, [2, 0]]]), 1))
            Ew = Ew[Ew[:, 0] != Ew[:, 1]]
            nw = wi.max() + 1
            known, Dk = np.zeros(nw, bool), np.zeros((nw, 3))
            known[wi[ok]] = True
            Dk[wi[ok]] = (Tuv - Ps)[ok]
            L = laplacian(nw, Ew)[0].tocsr()
            u, k = np.nonzero(~known)[0], np.nonzero(known)[0]
            Luu, Luk = L[u][:, u].tocsc(), L[u][:, k]
            Dh = Dk.copy()
            Dh[u] = np.column_stack([spl.spsolve(Luu, -Luk @ Dk[k, c]) for c in range(3)])
            Nw = np.zeros((nw, 3))
            np.add.at(Nw, wi, R.surface(src)[1])  # one normal per welded point: both sides of a seam alike
            Ns = _unit(Nw[wi])
            Tp = Ps + Dh[wi]
            # each point keeps its best step (least height): in a crease (the back of the armpit) the walk along the
            # normal does not converge and ran up to 20 cm into the body (Elegy: coat layer flips at the shoulder)
            best, hb = Tp.copy(), np.full(len(Tp), np.inf)
            for _ in range(9):
                h = R.skin_height(Tp, tgt)[0]
                k = np.abs(h) < hb
                best[k], hb[k] = Tp[k], np.abs(h[k])
                Tp = Tp - Ns * np.clip(h, -0.03, 0.03)[:, None]
            Tp = R.skin_height(best, tgt)[1]
            Tw, cnt = np.zeros((nw, 3)), np.zeros(nw)
            np.add.at(Tw, wi, Tp)
            np.add.at(cnt, wi, 1)
            Pw = np.zeros((nw, 3))
            Pw[wi] = Ps
            Df = Tw / cnt[:, None] - Pw
            # where the walk found no skin (a crease: arm / back) neighbours land on different sheets, and it lands
            # unevenly elsewhere: the filled displacement is smoothed over the surface, then put onto the skin again
            Adj = laplacian(nw, Ew)[1]
            deg = np.maximum(np.asarray(Adj.sum(1)).ravel(), 1)[:, None]
            for _ in range(FILL_SMOOTH):
                Df[u] = 0.5 * Df[u] + 0.5 * (Adj @ Df)[u] / deg[u]
            Tf = R.skin_height(Pw + Df, tgt)[1]
            Dnn = np.where(ok[:, None], Dnn, Tf[wi] - Ps)
        w = skeleton_vote(src, tgt, f, bu, Ps)
        if not ok.all():
            w = np.minimum(w, np.clip(cKDTree(Ps[~ok]).query(Ps)[0] / 0.02, 0, 1))
        kept = R.body_opt(src, "slide_is_shape") or R.body_opt(tgt, "slide_is_shape")  # Freyja: its shape did move down
        down = np.zeros(len(Ps)) if kept else np.where(ok, shared_slide(np.where(ok[:, None], Ps, np.nan), Tuv - Ps - Dnn), 0)
        Dspot = np.where(ok[:, None], w[:, None] * (Tuv - Ps), 0) + (1 - w)[:, None] * Dnn
        back = np.where((np.abs(down) > 1e-5)[:, None], slide_back(Tuv, down, tgt) - Tuv, 0)
        nb = stree.query(Ps, k=24)[1]
        for _ in range(3):  # one way for neighbours: in the cleft of the buttocks the nearest skin jumps from side to side
            back = back[nb].mean(1)
        Tuv = np.where((np.abs(back) > 1e-5).any(1)[:, None], R.skin_height(Tuv + back, tgt)[1], Tuv)
        D = np.where(ok[:, None], w[:, None] * (Tuv - Ps), 0) + (1 - w)[:, None] * Dnn
        if R.body_opt(tgt, "weld_seams") or R.body_opt(src, "weld_seams"):
            # bodies.json 'weld_seams' (Solo Ultimate): its UV seams are cut a little off the game's, so the two copies
            # of a seam vertex map 2 - 6 mm apart; one place for both (their mean)
            _, wi = _uniq(np.round(Ps / 1e-5).astype(np.int64), return_inverse=True)
            wi = wi.ravel()
            Dw, cnt = np.zeros((wi.max() + 1, 3)), np.zeros(wi.max() + 1)
            np.add.at(Dw, wi, D)
            np.add.at(cnt, wi, 1)
            D = (Dw / cnt[:, None])[wi]
        R._CORR[ck] = dict(T=Ps + D, ok=ok, w=w, D=D, Dnn=Dnn, Dspot=Dspot, back=back, tree=stree, miss=miss)
    return R._CORR[ck]


def rim_vertices(spec):
    """Per vertex of surface(spec): True on an open edge of the body shape (an edge with one triangle, after
    welding the coincident borders of its parts)."""
    ck = ("rim", spec)
    if ck not in R._CORR:
        P, _, F, _ = R.surface(spec)
        _, inv = _uniq(np.round(P / 1e-5).astype(np.int64), return_inverse=True)
        W = inv.ravel()[F]
        E = np.sort(np.vstack([W[:, [0, 1]], W[:, [1, 2]], W[:, [2, 0]]]), axis=1)
        E = E[E[:, 0] != E[:, 1]]
        u, cnt = _uniq(E, return_counts=True)
        on = np.zeros(inv.max() + 1, bool)
        on[u[cnt == 1].ravel()] = True
        R._CORR[ck] = on[inv.ravel()]
    return R._CORR[ck]


def bind(X, spec, k=32):
    """Closest point of body surface `spec` for points X: -> dict h (signed height), q (skin point), fv (triangle
    corners), bu (barycentric weights), n (interpolated unit normal at q), amb (True where a second, separate part of
    the skin is almost as close: between the breasts, in the armpit, between the legs)."""
    P, N, F, tree = R.surface(spec)
    edge = rim_vertices(spec)
    n = len(X)
    out = dict(
        h=np.zeros(n),
        q=np.zeros((n, 3)),
        fv=np.zeros((n, 3), np.int64),
        bu=np.zeros((n, 3)),
        n=np.zeros((n, 3)),
        amb=np.zeros(n, bool),
    )
    for s in range(0, n, 10000):
        R.stop_here()  # 'Stop' was clicked: every step of a fit comes through here
        x = X[s : s + 10000]
        sl = slice(s, s + len(x))
        f = F[tree.query(x, k=k)[1]]
        U = R.closest_on_triangles(x[:, None], P[f[..., 0]], P[f[..., 1]], P[f[..., 2]])
        c = (U[..., None] * P[f]).sum(-2)
        dd = np.linalg.norm(x[:, None] - c, axis=-1)
        best = dd.argmin(1)
        r = np.arange(len(x))
        cq, u, fb, d0 = c[r, best], U[r, best], f[r, best], dd[r, best]
        nn = _unit((u[:, :, None] * N[fb]).sum(1))
        sg = np.sign(((x - cq) * nn).sum(1))
        sg[sg == 0] = 1
        # a second sheet: a candidate skin point well away from the closest one (further than the point is from the
        # skin, at least 1.5 cm), facing another way, and not much further from the point than the closest
        # a second sheet: a candidate skin point away from the closest one (at least 1.5 cm, and further than the
        # point is from the skin) that is clearly nearer to the point than it would be on flat skin, and not much
        # further from the point than the closest
        gap = np.linalg.norm(c - cq[:, None], axis=-1)
        other = (gap > np.maximum(1.5 * d0, 0.015)[:, None]) & (dd < 0.8 * np.sqrt(d0[:, None] ** 2 + gap**2))
        d2 = np.where(other, dd, np.inf).min(1)
        # beyond an open edge of the body shape (the neck: the head is another mesh): the closest point is on
        # the rim, so the offset is no height and has no sign
        rim = ((u * edge[fb]).sum(1) > 0.999) & (d0 > 0.002)
        sg[rim] = 1
        out["amb"][sl] = (d2 < 2.0 * d0 + 0.004) | rim
        out["h"][sl], out["q"][sl], out["fv"][sl], out["bu"][sl], out["n"][sl] = (
            d0 * sg,
            cq,
            fb,
            u,
            nn,
        )
    return out


LEG_IN = 0.003  # m: a vertex up to this far inside the source's lower leg, but not inside its full body, still counts as visible
SPAN_LOW, SPAN_TRIES = 0.008, 6  # m, rounds: round a closed crease (refit.spanned) hanging cloth lies this high over the skin at most, if its author had it as high
SPAN_MORE = 0.001  # m: ... and this much more (cloth 3 mm off the skin; none for a second skin): lifted later, layer by layer, their order gets lost
REACH = 0.06  # m: a garment vertex further from a shown body shape is not cleared of it (clear, shown_height)
LEG_LOW, SHIN = 0.10, 0.28  # m above the ground: below it a legs mesh does not count: the foot's shape goes with the shoe (flat
# and high-heel mesh lie up to 26 mm apart below 0.14 m, 5 mm at 0.2 m, none above 0.28 m); SHIN: for cloth on the foot
FOOT_TOP = 0.14  # m: cloth at the skin below it covers the foot or ankle (on_foot)
LEG_TOP = 0.54  # m above the ground: the legs meshes end below the knee (0.52 - 0.53); Songbird's go on to the hip


def height(X, spec):
    """refit.skin_height with the open rims of the body shape handled: -> (height, skin point, direction away from
    the skin, on the rim). Past a rim (the neck opening) the distance has no sign: it counts as above the skin."""
    if is_legs(spec):  # (always one file)
        # above the knee a legs mesh is no body: the full one is judged there. From Songbird's hip plates a skirt 2 mm
        # over the hip counted as 54 mm inside and was pushed 69 mm out
        on = (X[:, 1] <= LEG_TOP) & (X[:, 1] >= (SHIN if spec.endswith("|shin") else LEG_LOW))
        if not on.all():  # (nothing there, however near the mesh runs: REACH away, on the rim, no direction)
            out = np.full(len(X), REACH), X.copy(), np.zeros_like(X), ~on
            if on.any():
                for a, v in zip(out, height(X[on], spec)):
                    a[on] = v
            return out
    h, q, n, fv, bu = R.skin_height(X, spec, faces=True)
    rim = ((bu * rim_vertices(spec)[fv]).sum(1) > 0.999) & (np.abs(h) > 0.002)
    flip = rim & (h < 0)
    h[flip], n[flip] = -h[flip], -n[flip]
    return h, q, n, rim


def is_legs(spec):
    """True for one of the lower-leg meshes of a body (refit.leg_shapes)."""
    return os.path.basename(os.path.dirname(spec.split("|")[0])) == "legs"


def shown_height(X, spec):
    """height over a shape the garment must clear, without asking for points more than REACH outside the shape's box (a
    top against the lower legs, a pair of pants against the nipple patch): those are clear of it: (their distance to the
    box, themselves, no direction, as past a rim)."""
    ck = ("box", spec)
    if ck not in R._CORR:
        P = R.surface(spec)[0]
        R._CORR[ck] = P.min(0), P.max(0)
    lo, hi = R._CORR[ck]
    d = np.linalg.norm(np.maximum(np.maximum(lo - X, X - hi), 0), axis=1)
    m = d <= REACH
    if m.all():
        return height(X, spec)
    h, q, n, rim = d, X.copy(), np.zeros_like(X), ~m
    if m.any():
        h[m], q[m], n[m], rim[m] = height(X[m], spec)
    return h, q, n, rim


def rotate(v, a, b):
    """Vectors v turned by the smallest rotation that takes unit vectors a onto b (row-wise, Rodrigues)."""
    k = np.cross(a, b)
    s = np.linalg.norm(k, axis=1, keepdims=True)
    c = (a * b).sum(1, keepdims=True)
    k = k / np.maximum(s, 1e-12)
    out = v * c + np.cross(k, v) * s + k * (k * v).sum(1, keepdims=True) * (1 - c)
    return np.where(s > 1e-9, out, v)


def carry(X, src, tgt, b=None, spot=False):
    """Garment points X bound to body src (b = bind(X, src)) -> (their place on body tgt: the same anatomical skin
    point, the same offset from it turned with the skin's normal; target skin point; target normal).
    spot: the texture's own place, also where a whole ring of the body slid (shared_slide): jewelry belongs to the navel."""
    b = b or bind(X, src)
    c = corr(src, tgt)
    Pt, Nt, _, _ = R.surface(tgt)
    UV, part, _ = R.surface_uv(src)
    fv, bu = b["fv"], b["bu"]
    uv = (bu[..., None] * UV[fv]).sum(1)
    f, tb, miss = uv_locate(uv, part[fv[:, 0]], b["q"], src, tgt)
    w = (bu * c["w"][fv]).sum(1)
    w[miss >= UV_TOL] = 0
    p = (tb[..., None] * Pt[f]).sum(1)
    n = (tb[..., None] * Nt[f]).sum(1)
    back = (bu[..., None] * c["back"][fv]).sum(1)
    k = np.nonzero((np.abs(back) > 1e-5).any(1))[0]
    if len(k) and not spot:
        g = bind(p[k] + back[k], tgt)
        p[k], n[k] = g["q"], g["n"]
    fb = np.nonzero(w < 1)[0]
    if len(fb):  # no UV match here: the nearest-3D field, then onto the target's skin
        g = bind(b["q"][fb] + (bu[fb][..., None] * c["Dnn"][fv[fb]]).sum(1), tgt)
        p[fb] = w[fb, None] * p[fb] + (1 - w[fb, None]) * g["q"]
        n[fb] = w[fb, None] * n[fb] + (1 - w[fb, None]) * g["n"]
    n = _unit(n)
    return p + rotate(X - b["q"], b["n"], n), p, n


def field(X, src, tgt, spot=False):
    """X moved by the body displacement field (inverse-distance weights of the 8 nearest source body vertices)."""
    c = corr(src, tgt)
    dist, nb = c["tree"].query(X, k=8)
    w = 1.0 / np.maximum(dist, 1e-4) ** 2
    w /= w.sum(1, keepdims=True)
    return X + (c["Dspot" if spot else "D"][nb] * w[..., None]).sum(1)


# ---------------- 3. the garment's own connectivity ----------------


def weld(X, F):
    """Coincident vertices as one: -> (welded positions, vertex -> welded index, unique welded edges)."""
    _, first, inv = _uniq(
        np.round(X / 1e-5).astype(np.int64),
        return_index=True,
        return_inverse=True,
    )
    inv = inv.ravel()
    if F is None or not len(F):
        return X[first], inv, np.zeros((0, 2), np.int64)
    W = inv[F]
    E = np.vstack([W[:, [0, 1]], W[:, [1, 2]], W[:, [2, 0]]])
    E = _uniq(np.sort(E[E[:, 0] != E[:, 1]], axis=1))
    return X[first], inv, E


def laplacian(n, E, w=None):
    """(graph Laplacian, adjacency) of the welded mesh; w: weight per edge (default 1)."""
    i, j = E[:, 0], E[:, 1]
    A = sp.coo_matrix((np.ones(len(E)) if w is None else w, (i, j)), shape=(n, n))
    A = (A + A.T).tocsr()
    return sp.diags(np.asarray(A.sum(1)).ravel()) - A, A


def solve(X, E, target, weight, prior, lead=1.0):
    """Positions that follow `target` where `weight` is high and elsewhere keep the garment's shape: minimises
    sum over edges |d_i - d_j|^2 + weight_i |d_i - (target_i - X_i)|^2 + PRIOR |d_i - (prior_i - X_i)|^2 over the
    displacement d (one sparse solve, three right-hand sides). lead: share of PRIOR per vertex."""
    PRIOR_ = PRIOR * lead
    n = len(X)
    if not len(E):
        a = (HARD * weight)[:, None]
        return X + (a * (target - X) + PRIOR * (prior - X)) / (a + PRIOR)
    # short edges are stiffer (weight = median edge length / length, 0.2 .. 20): the rim between the inner and the
    # outer face of a thick part, seams and small details keep their size while the long edges take the change
    le = np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1)
    L, _ = laplacian(n, E, np.clip(np.median(le) / np.maximum(le, 1e-9), 0.2, 20.0))
    R.stop_here()
    c = HARD * weight
    A = (L + sp.diags(c + PRIOR_)).tocsc()
    rhs = c[:, None] * (target - X) + np.reshape(PRIOR_, (-1, 1)) * (prior - X)
    lu = spl.splu(A)
    return X + np.column_stack([lu.solve(rhs[:, k]) for k in range(3)])


def unfold(X, Y, F, A, weight, rounds=12):
    """Iron out triangles that turned over (Y in place): where a part is squeezed together (a top bridging the
    cleavage of a body whose breasts sit closer), its small folds would overlap. The vertices of turned triangles and
    their neighbours take on more and more of their neighbours' move until nothing is turned any more (the move, not the
    place: toward the middle of its neighbours a corner of a coarse mesh went 105 mm, and every fold got a dent); vertices
    held by their height over the skin (weight > 0.5) stay. The round with the fewest turned counts. F: triangles in welded indices. -> triangles turned before."""
    n0 = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
    first, best = None, np.inf
    for _ in range(rounds + 1):
        n1 = np.cross(Y[F[:, 1]] - Y[F[:, 0]], Y[F[:, 2]] - Y[F[:, 0]])
        bad = (n0 * n1).sum(1) < 0
        first = int(bad.sum()) if first is None else first
        if bad.sum() < best:
            best, Yb = bad.sum(), Y.copy()
        if not bad.any():
            break
        m = np.zeros(len(X), bool)
        m[F[bad].ravel()] = True
        m = (A @ m.astype(float)) > 0  # and their neighbours
        m &= weight < 0.5
        if not m.any():
            break
        Y[m] = 0.5 * Y[m] + 0.5 * (X + (A @ (Y - X)) / deg)[m]
    if first:
        Y[:] = Yb
    return first


def order_flips(X, Y0, Y1, h0, tgt, net=False):
    """Stacked vertex pairs near the skin (as report's layer flips: within 2 mm, heights 0.3 mm apart at X) whose
    height order over tgt is right in Y0 and turned round in Y1. net (over cyber plates): less the pairs that come right
    again: Songbird's slide puts 17 of 46 right while it turns 29 others, and was undone for those (not on ELEGY: there
    the slide of a fine band under the bust turns 114 triangles instead of 74)."""
    cl = np.nonzero(np.abs(h0) < 0.02)[0]
    if len(cl) < 10:
        return 0
    d, nb = cKDTree(X[cl]).query(X[cl], k=9, distance_upper_bound=0.002)
    i, j = np.repeat(np.arange(len(cl)), 8), nb[:, 1:].ravel()
    k = (d[:, 1:].ravel() < np.inf) & (i < j)
    a, b = cl[i[k]], cl[j[k]]
    ab = np.unique(np.concatenate([a, b]))
    hy0, hy1 = np.zeros(len(X)), np.zeros(len(X))
    hy0[ab], hy1[ab] = height(Y0[ab], tgt)[0], height(Y1[ab], tgt)[0]
    d0 = h0[a] - h0[b]
    big = np.abs(d0) > 0.0003
    s0, s1 = d0 * (hy0[a] - hy0[b]), d0 * (hy1[a] - hy1[b])
    n = int((big & (s0 > 0) & (s1 < 0)).sum())
    return n - int((big & (s0 < 0) & (s1 > 0)).sum()) if net else n


def ties(X, E):
    """Extra edges between separate pieces of a mesh that lie within SLIDE_TIE of each other: each vertex to its
    nearest vertex of another piece (panels of a bodysuit, a lining under its shell). Without them each piece slides on
    its own and the seams between panels open (ELEGY Kriostech: front panels 4.7 mm apart, skin in the slits)."""
    n = len(X)
    lab = connected_components(sp.coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(n, n)), directed=False)[1]
    if lab.max() == 0:
        return np.zeros((0, 2), np.int64)
    d, nb = cKDTree(X).query(X, k=9, distance_upper_bound=SLIDE_TIE)
    nb = np.minimum(nb, n - 1)
    other = (d < np.inf) & (lab[nb] != lab[:, None])
    has = other.any(1)
    a = np.nonzero(has)[0]
    b = nb[a, other[a].argmax(1)]
    return _uniq(np.sort(np.column_stack([a, b]), 1))


def slide(X, Y, E, he, weight, tgt, tied=None):
    """Let the garment slide along the skin to even out its own stretch (Y in place). Skin is not cloth: the skin of
    a bigger breast is stretched very unevenly against the smaller one's, and a garment locked to the same skin
    spots inherits that (a fishnet pattern pulled to 0.5x here and 2.4x there, where its author's own refit has
    1.05x .. 1.36x). As-rigid-as-possible solve on the welded mesh: every edge wants its original length and its
    direction turned with the surface (rotations from the edge fans); a vertex held by its height (weight > 0.5)
    may move freely along the skin but stays on the plane of that height over it; a weak pull (SLIDE_ANCHOR) keeps
    every vertex near its anatomical place, so pasties stay on the nipple. Planes and rotations are renewed each
    round; at the end the held vertices go exactly back to their heights.
    Separate pieces slide on their own; where that parts two that touch (ties) by more than SLIDE_PART, all is done again with
    the places that part (over half of it) tied (tied = the extra edges). Never more: ties where nothing parts cost
    stretch (EBBRB suit 2.4 -> 2.7x), and a mesh whose pieces stay together is not touched (EBB: 0.4 mm at most).
    ponytail: one sparse solve of 3 x vertices unknowns per round; skipped above SLIDE_MAX welded vertices.
    -> False when it was skipped."""
    n = len(X)
    if not SLIDE_ROUNDS or n > SLIDE_MAX or not len(E):
        return False
    Es = E if tied is None else np.vstack([E, tied])
    i, j = Es[:, 0], Es[:, 1]
    L3 = sp.kron(laplacian(n, Es)[0], sp.identity(3), format="csr")
    d = X[i] - X[j]
    Y0 = Y.copy()
    held = np.nonzero(weight > 0.5)[0]
    rows = (3 * np.arange(n)[:, None, None] + np.arange(3)[None, :, None] + np.zeros((1, 1, 3), np.int64)).ravel()
    cols = (3 * np.arange(n)[:, None, None] + np.arange(3)[None, None, :] + np.zeros((1, 3, 1), np.int64)).ravel()
    eye = SLIDE_ANCHOR * sp.identity(3 * n, format="csr")

    def planes():
        N, P = np.zeros((n, 3)), np.zeros((n, 3))
        if len(held):
            h, q, nrm, rim = height(Y[held], tgt)
            k = held[~rim]
            N[k], P[k] = nrm[~rim], q[~rim] + nrm[~rim] * he[k, None]
        return N, P

    for _ in range(SLIDE_ROUNDS):
        N, P = planes()
        C = sp.coo_matrix(((SLIDE_PLANE * N[:, :, None] * N[:, None, :]).ravel(), (rows, cols)), shape=(3 * n, 3 * n))
        Rm = rotations(X, Y, E)
        rd = np.einsum("nij,nj->ni", 0.5 * (Rm[i] + Rm[j]), d)
        b = np.zeros((n, 3))
        np.add.at(b, i, rd)
        np.add.at(b, j, -rd)
        b += SLIDE_PLANE * N * (N * P).sum(1, keepdims=True) + SLIDE_ANCHOR * Y0
        Y[:] = spl.spsolve((L3 + C + eye).tocsc(), b.ravel()).reshape(n, 3)
    N, P = planes()
    k = np.abs(N).sum(1) > 0
    Y[k] = P[k]
    if tied is None:
        T = ties(X, E)
        gap = lambda Z: np.linalg.norm(Z[T[:, 0]] - Z[T[:, 1]], axis=1)
        part = gap(Y) - gap(Y0)
        if (part > SLIDE_PART).any():
            Y[:] = Y0
            return slide(X, Y, E, he, weight, tgt, T[part > 0.5 * SLIDE_PART])
    return True


def borders(b, F):
    """Where a garment ends (neckline, cuffs, waist, cut-outs, folded hems too): the skin spots under it with no cloth in 90
    degrees of what lies around (DRAPE_SEEN). A seam between two panels is open in the mesh, but there is cloth beside it."""
    F = F[(np.abs(b["h"][F]) < 0.04).all(1)]
    size = np.max([np.linalg.norm(b["q"][F[:, i]] - b["q"][F[:, i - 1]], axis=1) for i in range(3)] or [[0]], axis=0) if len(F) else np.zeros(0)
    F, n = F[size < 0.06], np.ceil(size[size < 0.06] / 0.004).clip(1, 12).astype(int)  # (its triangles as points 4 mm apart; one across a fold of the skin covers none)
    if not len(F):
        return np.zeros((0, 3))
    V = np.column_stack([b["q"], b["n"], b["h"]])
    S = []
    for k in np.unique(n):
        i, j = np.array([(i, j) for i in range(k + 1) for j in range(k + 1 - i)]).T / k
        T = V[F[n == k]]
        S.append((T[:, 0, None] * (1 - i - j)[:, None] + T[:, 1, None] * i[:, None] + T[:, 2, None] * j[:, None]).reshape(-1, 7))
    S = np.vstack(S)
    S = S[_uniq(np.round(np.column_stack([S[:, :3] / 0.004, S[:, 3:6]])).astype(np.int64), return_index=True)[1]]
    q, m = S[:, :3], _unit(S[:, 3:6])
    u = _unit(np.cross(m, np.where(np.abs(m[:, :1]) < 0.7, [[1.0, 0, 0]], [[0, 1.0, 0]])))
    seen = np.zeros((len(q), 12), bool)
    for c in range(0, len(q), 20000):
        N = cKDTree(q[c : c + 20000]).sparse_distance_matrix(cKDTree(q), DRAPE_SEEN, output_type="coo_matrix")
        a, z = N.row + c, N.col
        ok = (N.data > 0.005) & ((m[a] * m[z]).sum(1) > 0)
        a, z = a[ok], z[ok]
        d = q[z] - q[a]
        seen[a, (np.arctan2((d * np.cross(m[a], u[a])).sum(1), (d * u[a]).sum(1)) / (2 * np.pi) * 12).astype(int) % 12] = True
    empty = np.all([np.roll(~seen, -k, axis=1) for k in range(3)], axis=0).any(1)
    return q[empty & (np.abs(S[:, 6]) < DRAPE_EDGE)]


def drape(X, Y, b, tgt, share, short=None, F=None):
    """Give the garment its own surface back (Y in place -> the move per vertex, as vectors). Carried at its own height over
    every skin point it took over 50 - 90 % of the new skin's relief of 0.5 - 1.5 cm (abs, spine, shoulder blades,
    collarbones); its author's own versions take 0 - 15 %. Here it takes over only the big shape: the garment's displacement
    is evened out over the skin (DRAPE_SIZE: value and slope of what lies around, worked out in cells of the skin,
    b = bind(X, source); on breasts and buttocks its rounding too), then lifted, just as evenly, where the skin would come
    closer than it was by more than DRAPE_SLACK or a vertex would be lower than it may (short(Y) -> m missing per vertex). Last it goes down again until it rests on the bumps (settle); where the garment ends (F: its triangles),
    seen from the side, down towards the author's distance.
    All that lies over a spot moves alike, so stacked layers keep their order."""
    from scipy.sparse import csr_matrix, vstack

    near = np.nonzero((np.abs(b["h"]) < 0.04) & (X[:, 1] > 0.10))[0]  # (not at the feet: toes, a shoe's own shape)
    O = np.zeros_like(Y)
    if share <= 0 or len(near) < 50:
        return O
    q, m, D = b["q"][near], b["n"][near], (Y - X)[near]
    # cells of skin, each one counts alike however many vertices lie over it
    cell = _uniq(np.round(np.column_stack([q / DRAPE_CELL, m])).astype(np.int64), return_inverse=True)[1].ravel()
    cnt = np.bincount(cell)[:, None]
    mean = lambda V: np.column_stack([np.bincount(cell, V[:, k]) for k in range(V.shape[1])]) / cnt
    C, M, Dc = mean(q), _unit(mean(m)), mean(D)
    tree = cKDTree(C)

    def around(q, m, size):  # weight of the cells around skin points q facing m (skin across a gap doesn't count: the other thigh, the arm)
        W = []
        for c in range(0, len(q), 4000):  # (blocks: bounded memory)
            P = cKDTree(q[c : c + 4000]).sparse_distance_matrix(tree, 2 * size, output_type="coo_matrix")
            w = np.exp(-0.5 * (P.data / size) ** 2) * (m[c : c + 4000][P.row] * M[P.col]).sum(1).clip(0)
            W.append(csr_matrix((w.astype(np.float32), (P.row, P.col)), shape=P.shape))
        return vstack(W).tocsr()

    evened = lambda W, V: (W @ V) / np.asarray(W.sum(1)).clip(1e-12)
    def run(W, size, at, deg):  # Dc at these cells as the straight (deg 1) or evenly curved (2) run of what lies around: a plain average lags behind on a slope
        out = np.zeros((len(at), 3))
        for c in range(0, len(at), 2000):
            a = at[c : c + 2000]
            S = W[a].tocoo()
            d = (C[S.col] - C[a][S.row]) / size
            Z = [np.ones(len(d)), *d.T]
            Z += [d[:, i] * d[:, j] for i in range(3) for j in range(i, 3)] if deg > 1 else []
            sums = lambda v: np.bincount(S.row, S.data * v, len(a))
            G = np.array([[sums(u * v) for v in Z] for u in Z]).transpose(2, 0, 1)
            G += np.eye(len(Z)) * (G[:, :1, :1] * ([0] + [0.03] * (len(Z) - 1)) + 1e-12)  # (a flat patch says nothing about across it)
            H = np.array([[sums(u * Dc[S.col, k]) for k in range(3)] for u in Z]).transpose(2, 0, 1)
            out[c : c + 2000] = np.linalg.solve(G, H)[:, 0]
        return out

    # how much of a large rounding (breasts, buttocks and the valley between the two) a cell is: its shape is kept
    lo, hi = DRAPE_TIPS
    far = np.full(len(C), hi)
    flat = np.array([1, 1, 0.4])  # (the bottom of the valley lies deep behind the line between the tips)
    for a, c in (R.breast_tips(tgt), R.butt_tips(tgt)):
        P, a, c = (C + Dc) * flat, a * flat, c * flat
        along = np.clip(((P - a) @ (c - a)) / max((c - a) @ (c - a), 1e-12), 0, 1)
        far = np.minimum(far, np.linalg.norm(P - a - along[:, None] * (c - a), axis=1))
    fr = np.clip((far - lo) / (hi - lo), 0, 1)
    nt = mean(height(Y[near], tgt)[2])
    fine = around(q, m, DRAPE_CELL)
    ways = []  # (share per cell, weights, direction, big shape, the lift it needs, the most, the lift)
    for size, deg, part in ((DRAPE_SIZE, 1, fr), (DRAPE_ROUND * DRAPE_SIZE, 2, 1 - fr)):
        if not part.any():
            continue
        W = around(C, M, size)
        n, big = _unit(evened(W, nt)), run(W, size, np.arange(len(C)), deg)
        need = ((Dc - big) * n).sum(1) - DRAPE_SLACK
        # (the thighs press on each other: no lift helps there)
        W = W if deg == 1 else around(C, M, 0.6 * size)  # (the lift: what a tight spot beside a breast needs shall not raise its tip too)
        ways.append([part[:, None], W, n, big, need, np.maximum(need, 0) + DRAPE_INK, np.zeros((len(C), 1))])
    fade = np.clip((0.04 - np.abs(b["h"][near])) / 0.02, 0, 1) * np.clip((X[near, 1] - 0.10) / 0.06, 0, 1) * share
    fade *= np.clip((evened(fine, ways[0][2])[:, 1] + 0.8) / 0.4, 0, 1)  # not where it faces the ground: the crotch, narrow between the thighs

    # into skin that faces it (the arm beside the chest, the other thigh, under the breasts): the clearing would push it out of there every which way, so around such a place it stays where the fit put it
    def into(Z):
        h, _, n = height(Z[near], tgt)[:3]
        return ((h < -0.001) & ((n * m).sum(1) < 0)) | (False if short is None else short(Z)[near] >= DRAPE_INK)  # (too deep in a shape on show for a lift: Songbird's armpit)

    was, gone, own = into(Y), np.full(len(near), np.inf), np.ones(len(near))
    for _ in range(8):
        for part, W, n, big, need, most, rise in ways:
            for _ in range(40):
                miss = (need[:, None] - rise).clip(0)
                if miss.max() < 2e-4:
                    break
                rise += 1.5 * evened(W, miss)
        O[near] = (fade * own)[:, None] * (evened(fine, sum(w[0] * (w[3] + w[6] * w[2]) for w in ways)) - D)
        new = into(Y + O) & ~was
        if new.any():
            gone = np.minimum(gone, cKDTree(q[new]).query(q)[0])
            own = np.clip((gone - DRAPE_BACK / 3) / DRAPE_BACK, 0, 1)
        miss = np.zeros(len(near)) if short is None else np.where((fade > 0.9) & (own > 0.9), short(Y + O)[near], 0)
        if miss.max() < 2e-4 and not new.any():
            break
        up = np.zeros(len(C))
        np.maximum.at(up, cell, miss)
        for w in ways:
            w[4] = np.where((up > 0) & (up < DRAPE_INK) & (w[0][:, 0] > 0), np.minimum(np.maximum(w[4], w[6][:, 0] + up), w[5]), w[4])

    # settle: the smooth lift goes higher than any single spot needs. Down by the least room around, evened out over the same way: nothing gets closer than it was, no dip opens
    ends = borders(b, F) if F is not None else ()
    at_edge = np.clip(1 - (cKDTree(ends).query(q)[0] - 0.005) / DRAPE_RIM[1], 0, 1) if len(ends) else np.zeros(len(near))
    at_edge = (at_edge**2 * (3 - 2 * at_edge))[:, None]
    here = around(q, m, 0.7 * DRAPE_CELL)
    down = [around(C, M, r / 2) for r in (DRAPE_REST, DRAPE_RIM[0])]
    left = np.full(len(near), DRAPE_RIM[2])
    for _ in range(3):
        Z = Y + O
        room = height(Z[near], tgt)[0] - b["h"][near]
        if short is not None:
            room = np.minimum(room, short(Z, True)[near])
        # (inside everything counts; for the edge a spot counts as much as the edge's run reaches it)
        for W, part, most in ((down[0], np.ones_like(at_edge), np.inf), (down[1], at_edge, left)):
            least = np.full(len(C), np.inf)
            np.minimum.at(least, cell, np.minimum(room.clip(0) / part[:, 0].clip(1e-3), most))
            low = evened(here, evened(W, np.minimum.reduceat(least[W.indices], W.indptr[:-1])[:, None].clip(0, 0.05))) * part
            O[near] -= (fade * own)[:, None] * low * evened(fine, ways[0][2])
            room = room - low[:, 0]
        left = (left - (low / part.clip(1e-3))[:, 0]).clip(0)
    return O


def lengths(X, E):
    return np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1)


def pulled_apart(X, Y0, Y, E):
    """The edges that laying the garment across the dips (Y0 -> Y) pulled apart, because the skin points under them are far
    from each other (the ring between the cups of a chain bikini: one end over the left breast, one over the right, 1 mm
    > 14 mm). A bodysuit's small ones, up to 4 mm in the folds under the breasts, don't count: it stays as it is."""
    l1 = lengths(Y, E)
    return np.nonzero((l1 > EVEN_FROM[0] * lengths(X, E)) & (l1 > lengths(Y0, E) + EVEN_FROM[1]))[0]


def still_torn(X, Y, E, torn, W):
    """Is the finished cloth Y torn, or more than EVEN_TURNED of it turned over, around the edges `torn` (W: its triangles)? Mostly the later steps pull them together by themselves; the
    repair then only took the room between the breasts away again (Pt28 top on ebbp: 7 mm deeper for a tear that was gone)."""
    near = cKDTree(X[np.unique(E[torn])]).query(X, distance_upper_bound=EVEN_AREA)[0] < EVEN_AREA
    W = W[near[W].all(1)]
    n0, n1 = (np.cross(Z[W[:, 1]] - Z[W[:, 0]], Z[W[:, 2]] - Z[W[:, 0]]) for Z in (X, Y))
    if 0.5 * np.linalg.norm(n1, axis=1)[(n0 * n1).sum(1) < 0].sum() > EVEN_TURNED:
        return True
    near = near[E].all(1)
    l0, l1 = lengths(X, E), lengths(Y, E)
    return bool((near & (l1 > EVEN_LEFT[0] * l0) & (l1 > l0 + EVEN_LEFT[1])).any())


def even_out(X, Y0, Y, E, torn, rounds=12):
    """Around the edges `torn` (pulled_apart) the move Y0 -> Y (in place) is spread evenly over the mesh, over more and more
    of it until nothing is torn, but never further than EVEN_AREA from them: without that end one tear took the room
    under the whole front of a jacket away (4 mm), and the top under it, still raised, came through. -> which vertices"""
    most = np.maximum(EVEN[0] * lengths(X, E), EVEN[1] * lengths(Y0, E)) + EVEN[2]
    Et = np.vstack([E, ties(X, E)])  # (what lies over each other goes along)
    A = laplacian(len(X), Et)[1]
    area = cKDTree(X[np.unique(E[torn])]).query(X, distance_upper_bound=EVEN_AREA)[0] < EVEN_AREA
    inside = area[E].all(1)

    def grown(m, edges):
        m = m.copy()  # (what was evened out before grows along)
        m[E[edges & inside].ravel()] = 1
        for _ in range(4):
            m = np.maximum(m, A @ m > 0) * area
        return m

    m, Y1 = np.zeros(len(X)), Y.copy()
    # what the slide before had torn is no shape to keep (EVE's bodysuit under the breasts: 0.4 mm > 4 mm)
    k = grown(m, lengths(Y0, E) > EVEN[0] * lengths(X, E) + EVEN[2])
    if k.any():
        Y0 = np.where(k[:, None] > 0, solve(X, E, Y0, 1 - k, Y0), Y0)
    for _ in range(rounds):
        bad = (lengths(Y, E) > most) & inside
        if not bad.any():
            break
        m = grown(m, bad)
        Y[:] = np.where(m[:, None] > 0, solve(Y0, Et, Y1, 1 - m, Y1), Y1)
    return m > 0


def note_repair(what, move):
    """One line per repair into the file REPAIR_LOG names (for us, unset for players): which one, on which mesh, how many
    vertices, the largest move in mm. A later change of a repair then needs only the pieces it touched made again."""
    f, d = os.environ.get("REPAIR_LOG"), np.asarray(move) * 1000
    if f and len(d) and d.max() > 0.01:
        with open(f, "a", encoding="utf-8") as o:
            o.write("%s\t%s\t%d\t%.1f\n" % (what, REPAIR_FOR[0], (d > 0.01).sum(), d.max()))


def kabsch(A, B, w=None):
    """Best rigid transform (rotation R, translation t) taking points A onto B: B ~ A @ R.T + t."""
    w = np.ones(len(A)) if w is None else w
    ca, cb = (A * w[:, None]).sum(0) / w.sum(), (B * w[:, None]).sum(0) / w.sum()
    H = ((A - ca) * w[:, None]).T @ (B - cb)
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T)) or 1.0
    Rm = Vt.T @ np.diag([1, 1, d]) @ U.T
    return Rm, cb - ca @ Rm.T


def rigid_parts(n, E, sig):
    """Connected parts of the welded mesh that move as one stiff piece in game: every vertex has the same skin
    weights (sig: one row per vertex that is equal for equal weights; None: no skin). A whole garment hanging on one
    bone counts too. -> (part label per vertex, [labels of the rigid parts])."""
    G = sp.coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(n, n))
    ncomp, lab = connected_components(G, directed=False)
    if sig is None:
        return lab, []
    order = np.argsort(lab, kind="stable")
    starts = np.searchsorted(lab[order], np.arange(ncomp))
    first = sig[order[starts]]
    same = np.ones(ncomp, bool)
    np.logical_and.at(same, lab, (np.abs(sig - first[lab]) < 0.02).all(1))
    cnt = np.bincount(lab, minlength=ncomp)
    return lab, [int(c) for c in np.nonzero(same & (cnt >= 4))[0]]


def tiny_parts(X, lab, rig):
    """rigid_parts' (lab, rig) with small loose pieces as rigid parts too: tiny ones (TINY), lone ones up to LONE, and as
    one part up to GROUP_SIZE small pieces within GROUP_GAP of each other, one of them tiny, or a PAIR. Fitted one by one,
    piercings came out bent and longer: Kwek's barbell on EVE 21 -> 26 mm (its author kept 21 - 22 mm on every body), a
    ring 12 -> 14 mm. A longer row of studs stays apart."""
    ks = np.split(np.argsort(lab, kind="stable"), np.cumsum(np.unique(lab, return_counts=True)[1])[:-1])
    size = {lab[k[0]]: np.linalg.norm(np.ptp(X[k], axis=0)) for k in ks}
    small = [k for k in ks if len(k) >= 4 and size[lab[k[0]]] <= GROUP_SIZE]
    if not small:
        return lab, rig
    tree, old, lab, rig = cKDTree(X), lab, lab.copy(), set(rig)
    link, near = [], [set() for _ in small]  # near: the other parts within GROUP_GAP
    at = {lab[k[0]]: i for i, k in enumerate(small)}
    for i, k in enumerate(small):
        around = lambda r: {int(c) for c in np.unique(lab[np.unique(np.concatenate(tree.query_ball_point(X[k], r)).astype(int))])} - {int(lab[k[0]])}
        near[i] = around(GROUP_GAP)
        link += [(i, at[c]) for c in near[i] if c in at]
        if not near[i] and size[lab[k[0]]] < TINY:
            pair = around(PAIR)
            if len(pair) == 1:
                j = at.get(pair.pop(), i)
                if j != i and len(small[j]) == len(k) and abs(size[lab[small[j][0]]] - size[lab[k[0]]]) < 0.0005:
                    link.append((i, j))
    a, b = np.array(link, int).reshape(-1, 2).T
    grp = connected_components(sp.coo_matrix((np.ones(len(a)), (a, b)), (len(small),) * 2), directed=False)[1]
    for g in range(grp.max() + 1):
        i = np.nonzero(grp == g)[0]
        k = np.concatenate([small[c] for c in i])
        tiny = [c for c in i if size[old[small[c][0]]] < TINY]
        if tiny and len(i) > 1 and np.linalg.norm(np.ptp(X[k], axis=0)) <= GROUP_SIZE:
            rig -= set(lab[k].tolist())
            lab[k] = lab[k[0]]
            rig.add(int(lab[k[0]]))
        else:
            rig |= {int(old[small[c][0]]) for c in i if c in tiny or (not near[c] and size[old[small[c][0]]] < LONE)}
    return lab, sorted(rig)


def attach(X, Y, E, Pa, Da):
    """Keep a soft mesh (a strap) on a hard part of the same outfit it touches (the backpack's buckle): every vertex
    within ATTACH of the hard part's original points Pa gets that part's move Da, the correction fading out over
    the mesh (ATTACH_FADE), so the strap bends to the buckle instead of leaving it in the air. Y in place.
    The two are refit one by one: the strap follows the skin, the hard part keeps its own shape and hardly moves.
    -> number of vertices held."""
    d, k = cKDTree(Pa).query(X)
    m = d < ATTACH
    if not m.any():
        return 0
    le = np.median(np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1))
    c = np.where(m, HARD, 0.0)
    rhs = np.zeros_like(Y)
    rhs[m] = HARD * (X[m] + Da[k[m]] - Y[m])
    lu = spl.splu((laplacian(len(X), E)[0] + sp.diags(c + (le / ATTACH_FADE) ** 2)).tocsc())
    D = np.column_stack([lu.solve(rhs[:, i]) for i in range(3)])
    d = np.linalg.norm(D, axis=1)  # the tail of the fade (under 12 % of the largest move: 1 mm of 8) is no move
    Y += D * np.where(m, 1, np.clip(d / max(d.max(), 1e-12) / 0.12 - 1, 0, 1))[:, None]
    return int(m.sum())


def stretch(X, Y, F, held=None):
    """The worst edge length ratio of Y against X (edges over 0.1 mm; not those between two `held` vertices)."""
    Ed = _uniq(np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1))
    Ed = Ed if held is None else Ed[~held[Ed].all(1)]
    l0, l1 = (np.linalg.norm(Q[Ed[:, 0]] - Q[Ed[:, 1]], axis=1) for Q in (X, Y))
    return float((l1[l0 > 1e-4] / l0[l0 > 1e-4]).max(initial=0))


def guard(X, Y0, Y1, F, h0, shown, base_spec, worst=0.0, held=None):
    """Is the fit Y1 at least as good as Y0 on every measure (shown: every body shape the game can show there)?
    As the int1 review measures (angmetrics) with its tolerances: inside % (vertices over 0.1 mm inside a shape)
    +0.01 points, lowest height -0.05 mm, worst edge stretch (edges over 0.1 mm) +0.01x, turned triangles;
    and fit2.report's layer flips. No vertex near the skin (under KEEP) more than 0.5 mm closer to it.
    worst: an edge stretch that is accepted anyway (what the fit had before drape calmed it). held: vertices that go where a hard part
    is; what lies between two of them stretches as that part does, no more."""
    hs0 = np.min([shown_height(Y0, s)[0] for s in shown], axis=0)
    hs1 = np.min([shown_height(Y1, s)[0] for s in shown], axis=0)
    if (hs1 < -1e-4).mean() * 100 > (hs0 < -1e-4).mean() * 100 + 0.01 or hs1.min() < hs0.min() - 5e-5:
        return False
    if F is not None and len(F):
        # the worst stretch: may rise by 0.01x (a buckle stretching a little to stay on both straps), or freely up to
        # STRETCH_OK (a strap held on its hard part on Solo 2.0: 1.10x -> 1.22x)
        if stretch(X, Y1, F, held) > max(stretch(X, Y0, F, held) + 0.01, STRETCH_OK, worst):
            return False
    r0 = report([X], [Y0], [F] if F is not None else None, [h0], shown)
    r1 = report([X], [Y1], [F] if F is not None else None, [h0], shown)
    if r1["flips"] > r0["flips"] or r1["order"] > r0["order"]:
        return False
    h0b, h1b = height(Y0, base_spec)[0], height(Y1, base_spec)[0]
    return not ((h1b < h0b - 0.0005) & (h1b < KEEP)).any()  # nothing pulled down onto the skin (pasties)


def follow(X, Y, E, F=None, r=CONTACT, h0=None, hfun=None, free=None, worst=0.0):
    """A small piece of the mesh (under RIGID_SIZE across: a buckle, a slider, a clip) that touches a big piece follows
    it: its touching vertices keep their original offset to the big piece, the correction fading over the small piece.
    A small piece that only touches small pieces (a slider on the buckle) then follows those. Fit apart, the strap
    followed the breasts and the buckle the smooth body field (Zenitex backpack on EVE: buckle and strap ends 16 mm
    apart, a gap opening in game). One way: big pieces keep their fit exactly.
    F (welded triangles): a piece the bending would fold moves as one stiff piece instead (best rigid fit).
    A group of small pieces that touch each other keeps its move only when its joints get better: the median joint and
    the worst joint (a joint: the worst contact between two pieces), turning no more triangles, stretching no edge
    further than the garment's worst before and (h0: original heights, hfun: heights over the shown body) flipping no more
    stacked layers (fit2.report's 'order'). A piece wedged between pieces that the fit pulled
    apart (Pt5 jacket) stays where it was. Y in place. -> number of vertices that followed."""
    n = len(X)
    lab = connected_components(sp.coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(n, n)), directed=False)[1]
    P = cKDTree(X).query_pairs(r, output_type="ndarray")
    if not len(P):
        return 0
    P = P[lab[P[:, 0]] != lab[P[:, 1]]]
    nl = lab.max() + 1
    lo, hi = np.full((nl, 3), np.inf), np.full((nl, 3), -np.inf)
    np.minimum.at(lo, lab, X)
    np.maximum.at(hi, lab, X)
    small = np.linalg.norm(hi - lo, axis=1) < RIGID_SIZE
    a, b = lab[P[:, 0]], lab[P[:, 1]]
    if not (small[a] != small[b]).any():
        return 0
    Y0, moved = Y.copy(), np.zeros(nl, bool)
    onbig = np.zeros(nl, bool)
    onbig[np.where(small[a], a, b)[small[a] != small[b]]] = True
    le = np.median(np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1))
    L = laplacian(n, E)[0]
    for rnd in range(3):  # 0: small on big; 1, 2: small pieces touching only small ones follow the moved ones
        if rnd == 0:
            k = small[a] != small[b]
            u, v = np.where(small[a], P[:, 0], P[:, 1])[k], np.where(small[a], P[:, 1], P[:, 0])[k]
        else:
            k = small[a] & small[b] & (moved[a] != moved[b])
            u, v = np.where(moved[a], P[:, 1], P[:, 0])[k], np.where(moved[a], P[:, 0], P[:, 1])[k]
            keep = ~onbig[lab[u]]
            u, v = u[keep], v[keep]
        if not len(u):
            continue
        corr, cnt = np.zeros_like(Y), np.zeros(n)
        np.add.at(corr, u, Y[v] + (X[u] - X[v]) - Y[u])
        np.add.at(cnt, u, 1.0)
        m = cnt > 0
        corr[m] /= cnt[m, None]
        c = np.where(m, HARD, 0.0)
        lu = spl.splu((L + sp.diags(c + (le / ATTACH_FADE) ** 2)).tocsc())
        Yb = Y.copy()
        Y += np.column_stack([lu.solve(c * corr[:, d]) for d in range(3)])
        if F is not None:
            nrm = lambda Z: np.cross(Z[F[:, 1]] - Z[F[:, 0]], Z[F[:, 2]] - Z[F[:, 0]])
            for q in np.unique(lab[F[(nrm(Yb) * nrm(Y)).sum(1) < 0, 0]]):
                kk, qq = lab == q, m & (lab == q)
                if qq.sum() >= 3:
                    Rm, t = kabsch(Yb[qq], Yb[qq] + corr[qq])
                    Y[kk] = Yb[kk] @ Rm.T + t
                else:
                    Y[kk] = Yb[kk] + (corr[qq].mean(0) if qq.any() else 0)
        moved[np.unique(lab[u])] = True
    # groups of touching small pieces keep their move only when their joints get better
    ss = small[a] & small[b]
    grp = connected_components(sp.coo_matrix((np.ones(ss.sum()), (a[ss], b[ss])), shape=(nl, nl)), directed=False)[1]
    tear = lambda Z: np.linalg.norm((Z[P[:, 0]] - Z[P[:, 1]]) - (X[P[:, 0]] - X[P[:, 1]]), axis=1)
    t0, t1 = tear(Y0), tear(Y)
    jid = np.unique(np.sort(np.c_[a, b], 1), axis=0, return_inverse=True)[1].ravel()
    j0, j1 = np.zeros(jid.max() + 1), np.zeros(jid.max() + 1)
    np.maximum.at(j0, jid, t0)
    np.maximum.at(j1, jid, t1)
    done = 0
    if F is not None:  # ... and when they turn no more triangles than before
        n0 = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
        turned = lambda Z: (n0 * np.cross(Z[F[:, 1]] - Z[F[:, 0]], Z[F[:, 2]] - Z[F[:, 0]])).sum(1) < 0
        f0, f1, fl = turned(Y0), turned(Y), lab[F[:, 0]]
    ie = _uniq(np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1)) if F is not None else E
    l0 = np.linalg.norm(X[ie[:, 0]] - X[ie[:, 1]], axis=1)
    ok_e = l0 > 1e-3
    ie, l0 = ie[ok_e], l0[ok_e]
    s0 = np.linalg.norm(Y0[ie[:, 0]] - Y0[ie[:, 1]], axis=1) / l0
    s1 = np.linalg.norm(Y[ie[:, 0]] - Y[ie[:, 1]], axis=1) / l0
    oa = ob = None
    if h0 is not None and hfun is not None:  # stacked pairs as fit2.report counts them
        cl = np.nonzero(np.abs(h0) < 0.02)[0]
        if len(cl) > 9:
            d, nb = cKDTree(X[cl]).query(X[cl], k=9, distance_upper_bound=0.002)
            ii, jj = np.repeat(np.arange(len(cl)), 8), nb[:, 1:].ravel()
            kk = (d[:, 1:].ravel() < np.inf) & (ii < jj)
            oa, ob = cl[ii[kk]], cl[jj[kk]]
            dd = h0[oa] - h0[ob]
            big = np.abs(dd) > 0.0003
            oa, ob, dd = oa[big], ob[big], dd[big]
            ha, hb = hfun(Y0), hfun(Y)
            o0, o1 = dd * (ha[oa] - ha[ob]) < 0, dd * (hb[oa] - hb[ob]) < 0
    hY0 = hfun(Y0) if hfun is not None else None
    for g in np.unique(grp[moved]):
        mine = small & (grp == g)
        js = np.unique(jid[mine[a] | mine[b]])
        k = mine[lab]
        # ... and only a piece bridging two big pieces (the buckle joining the left and the right chest strap)
        big = np.unique(np.where(mine[a], b, a)[(mine[a] | mine[b]) & ~(small[a] & small[b])])
        # ... within FAR of the skin (where the cleavage rule dropped its constraint; further out a piece just
        # follows the body field like the cloth around it: jacket buttons and collars, the author's refits agree)
        near = hY0 is None or hY0[k].mean() < FAR
        # ... and left to the smooth body field by the fit (no skin constraint on most of its vertices: the cleavage)
        loose = free is None or free[k].mean() >= 0.5
        ok = near and loose and len(big) >= 2 and np.median(j0[js]) > FOLLOW_GAP and np.median(j1[js]) < np.median(j0[js]) - 1e-5 and j1[js].max() <= j0[js].max() + 1e-5
        if ok and F is not None:
            ok = f1[mine[fl]].sum() <= f0[mine[fl]].sum()
        ge = mine[lab[ie[:, 0]]] | mine[lab[ie[:, 1]]]
        if ok and ge.any():
            ok = s1[ge].max() <= max(s0.max() + 0.01, worst)  # the garment's worst stretch does not rise (guard's tolerance)
        if ok and oa is not None:
            go = mine[lab[oa]] | mine[lab[ob]]
            ok = o1[go].sum() <= o0[go].sum()
        if ok:
            done += int(k.sum())
        else:
            Y[k] = Y0[k]
    return done


def rotations(X, Y, E):
    """Per vertex the rotation of the deformation X -> Y, from its edge fan (3x3 matrices; identity where a vertex
    has fewer than two edges)."""
    n = len(X)
    Rm = np.tile(np.eye(3), (n, 1, 1))
    if not len(E):
        return Rm
    i = np.concatenate([E[:, 0], E[:, 1]])
    j = np.concatenate([E[:, 1], E[:, 0]])
    a, b = X[j] - X[i], Y[j] - Y[i]
    H = np.zeros((n, 3, 3))
    np.add.at(H, i, a[:, :, None] * b[:, None, :])
    H += 1e-12 * np.eye(3)
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(
        np.linalg.det(
            np.einsum("nij,njk->nik", Vt.transpose(0, 2, 1), U.transpose(0, 2, 1))
        )
    )
    D = np.tile(np.eye(3), (n, 1, 1))
    D[:, 2, 2] = d
    Rm = Vt.transpose(0, 2, 1) @ D @ U.transpose(0, 2, 1)
    Rm[np.bincount(i, minlength=n) < 2] = np.eye(3)
    return Rm


# ---------------- 5. collision safety net ----------------


def floors(h0, hvis, minvis=MINVIS):
    """The least height over the shown target skin for vertices with original height h0 over the source body and hvis
    over the source body as the game showed it under the garment: (want, visible).
    - at least KEEP in the original: KEEP (plus up to 1 mm by the original height, so stacked layers keep their order)
    - between MINVIS and KEEP: the author's own height
    - below minvis but visible in game (the body was crushed under the garment): minvis/2 .. minvis, by height
    - hidden (inside the body as shown): no floor, it stays hidden."""
    vis = hvis > -0.0005
    low = minvis * (0.5 + 0.5 * np.clip((h0 + 0.01) / (0.01 + minvis), 0, 1))
    want = np.where(
        h0 >= KEEP,
        KEEP + 0.2 * np.clip(h0 - KEEP, 0, 0.005),
        np.where(h0 >= minvis, h0, low),
    )
    return want, vis


def whole_parts(Y, lab, rigid, size):
    """Vertex lists of the parts (lab: part per vertex) that are lifted as one: the `rigid` ones and those under `size`."""
    if lab is None:
        return []
    ks = np.split(np.argsort(lab, kind="stable"), np.cumsum(np.unique(lab, return_counts=True)[1])[:-1])
    return [k for k in ks if lab[k[0]] in rigid or np.linalg.norm(np.ptp(Y[k], axis=0)) < size]


def clear(Y, A, shown, want, vis, lab=None, rigid=(), spread=(4, 0.6)):
    """Lift vertices of Y (in place) that are lower than `want` over one of the body shapes `shown`, straight away
    from the skin; the offsets are spread over the mesh neighbours (adjacency A) so no single vertex sticks out or
    dents in (spread: rings of neighbours, share passed on per ring). A rigid part and a tiny loose one (TINY: point
    by point a 4.7 mm stud over a bare nipple became 6.9 mm wide) move as a whole.
    -> mask of the vertices that were too low."""
    hit = np.zeros(len(Y), bool)
    parts = whole_parts(Y, lab, rigid, TINY)
    for _ in range(3):
        moved = False
        for s in shown:
            h, q, n, rim = shown_height(Y, s)
            m = vis & ~rim & (h < want - 5e-5) & (np.linalg.norm(Y - q, axis=1) < REACH)
            if not m.any():
                continue
            moved = True
            hit |= m
            O = np.zeros_like(Y)
            O[m] = n[m] * (want[m] - h[m])[:, None]
            req = O.copy()
            if A is not None:
                deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
                for _ in range(spread[0]):
                    S = spread[1] * (A @ O) / deg
                    keep = np.linalg.norm(req, axis=1) >= np.linalg.norm(S, axis=1)
                    O = np.where(keep[:, None], req, S)
                O[~vis] = 0
            for k in parts:
                if m[k].any():
                    O[k] = req[k][np.linalg.norm(req[k], axis=1).argmax()]
                    if np.linalg.norm(np.ptp(Y[k], axis=0)) <= GROUP_SIZE:  # straight out under its middle: off its lowest
                        O[k] = _unit(n[k].mean(0)) * np.linalg.norm(O[k[0]])  # vertex EVE's barbell went 4 mm sideways
            Y += O
        if not moved:
            break
    for s in list(shown) * 2:  # what the spread-out passes left too low: straight up, vertex by vertex
        h, q, n, rim = shown_height(Y, s)
        m = vis & ~rim & (h < want - 5e-5) & (np.linalg.norm(Y - q, axis=1) < REACH)
        for k in parts:
            m[k] = False
        Y[m] = q[m] + n[m] * want[m, None]
        hit |= m
    return hit


# barycentric sample points of a triangle: the level-4 grid without its corners (the corners are the vertices), and
# the centre
_FS = np.array([(i, j, 4 - i - j) for i in range(5) for j in range(5 - i)], float) / 4
_FS = np.vstack([_FS[(_FS == 1).sum(1) == 0], [(1 / 3, 1 / 3, 1 / 3)]])


_MID = np.array([[1 / 3, 1 / 3, 1 / 3], [0.5, 0.25, 0.25], [0.25, 0.5, 0.25], [0.25, 0.25, 0.5]])  # a triangle's middle


def face_floors(Y, Fw, shown, want, cand, authored, kept):
    """Extra height per vertex of Y so that no triangle's interior dips into a shown body shape: a coarse triangle
    across a curved body (a thigh, the chest) has its corners over the skin and its middle inside. cand: candidate
    triangles (rows of Fw), authored(rows of cand): their sample points' heights over the source skin as authored (_FS order). A sample
    must end at least min(FACE_MIN, its corners' floor, its own authored height) over the skin; samples the author
    had inside the body are left alone. The deficit is shared by the corners by their barycentric weights (the least
    lift of the corners that raises the point by it) -> per vertex the floor that asks (its lowest height over the
    shapes + the most any of its samples asks; 0 where none asks: added to its height, not to `want`).
    Per shape only triangles that can dip in are sampled: lowest corner under a quarter of the longest edge (a chord
    of length L sags L^2 / 8R into a body of radius R: up to L / 4 for R >= L / 2) + FACE_MIN.
    kept: a dict of the fit: per shape the triangles' corners and sample heights when last sampled (only triangles that
    moved since are sampled again)."""
    up, hm = np.zeros(len(Y)), np.full(len(Y), np.inf)
    if not len(cand):
        return up
    T = Fw[cand]
    L = np.max([np.linalg.norm(Y[T[:, k]] - Y[T[:, (k + 1) % 3]], axis=1) for k in range(3)], axis=0)
    fl = np.minimum(np.einsum("sk,fk->fs", _FS, want[T]), FACE_MIN)
    hs0 = kept.setdefault("authored", np.full(fl.shape, np.nan))  # asked for once, and only for those that are sampled
    share = _FS / (_FS**2).sum(1, keepdims=True)  # (samples, 3)
    for s in shown:
        hv = shown_height(Y, s)[0]
        hm = np.minimum(hm, hv)
        c = np.nonzero(hv[T].min(1) < 0.25 * L + FACE_MIN)[0]
        if not len(c):
            continue
        new = c[np.isnan(hs0[c, 0])]
        if len(new):
            hs0[new] = authored(new)
        if s not in kept:
            kept[s] = np.full((len(T), 3, 3), np.nan), np.zeros((len(T), len(_FS)))
        at, hk = kept[s]
        new = c[(at[c] != Y[T[c]]).any((1, 2))]
        if len(new):
            h, _, _, rim = height(np.einsum("sk,fkd->fsd", _FS, Y[T[new]]).reshape(-1, 3), s)
            at[new], hk[new] = Y[T[new]], np.where(rim, 1.0, h).reshape(len(new), -1)
        d = np.where(hs0[c] > 0, np.minimum(fl[c], hs0[c]) - hk[c], 0.0)
        need = (d[:, :, None] * share[None]).max(1)  # (triangles, 3)
        np.maximum.at(up, T[c].ravel(), need.ravel())
    # (a corner this high up already doesn't help: at the neck of the agent jacket one went 57 mm up over its collar)
    note_repair("corner too high", np.where(up > 5e-5, (hm + up - np.maximum(hm, FACE_MOST)).clip(0, 1), 0.0))
    return np.where((up > 5e-5) & (hm < FACE_MOST), np.minimum(hm + up, FACE_MOST), 0.0)


def turned(Y, O, Fw, Nx=None):
    """Which triangles of Fw the move O of Y turns over. Nx: the triangles' original normals: a triangle the fit already
    rotated far (a fold) must not turn against those either."""
    n0, n1 = (np.cross(Z[Fw[:, 1]] - Z[Fw[:, 0]], Z[Fw[:, 2]] - Z[Fw[:, 0]]) for Z in (Y, Y + O))
    new = (n0 * n1).sum(1) < 0
    if Nx is not None:
        new |= ((Nx * n1).sum(1) < 0) & ((Nx * n0).sum(1) >= 0)
    return new


def hill(v, foot, h, slope):
    """v (a lift per vertex) as a hill over the skin: a vertex rises at least by what any other one gets, less `slope` x the
    distance of their skin points (foot; h: height over the skin, up to 6 cm). Whatever lies over the same spot rises
    alike, and no lift ends in a cliff. In each small cell of skin the highest vertex speaks for all."""
    out = v.copy()
    near = np.nonzero(np.abs(h) < 0.06)[0]
    up = near[v[near] > 1e-6]
    if not len(up):
        return out
    up = up[np.argsort(-v[up])]
    top = up[_uniq(np.round(foot[up] / (CELL / slope)).astype(int), return_index=True)[1]]
    hi = v[up[0]]
    for r in range(4):  # the high ones reach far, the many low ones only a little way
        k = top[(v[top] <= hi) & ((v[top] > hi / 2) | (r == 3))]
        if len(k):
            t = cKDTree(foot[k], compact_nodes=False, balanced_tree=False)
            for c in range(0, len(near), 4000):  # (blocks: bounded memory)
                m = near[c : c + 4000]
                D = cKDTree(foot[m]).sparse_distance_matrix(t, hi / slope, output_type="coo_matrix")
                np.maximum.at(out, m[D.row], v[k][D.col] - slope * D.data)
        hi /= 2
    return out


def ink_lift(Y, A, ink, bt, want, free, whole=False, lab=None, rigid=(), Fw=None, X=None, shown=None, rise=None):
    """Lift vertices of Y (in place) that are lower than `want` over the decal layer `ink`, along the skin normal, as a
    hill over the skin (INK_SLOPE; wanted by `free` ones only), so the garment's own stacked parts (lining, shell, seams) keep their
    order and a strap gets no steps: spread over 4 mesh neighbours and cut where a triangle would turn, the lift fell from
    4 to 0 mm over one edge (Heavy Hearts' harness on EBB: 107 such edges, 368 -> 1166 layer flips, 1.9 -> 3.0x). Along the
    skin's normal, not the layer's: a lift along the layer's at a patch edge or in a valley drove EVE's Kriostech
    bodysuit crotch into turned triangles that the unfold then dragged 19 - 23 mm (stretch 3.5 -> 5.0x).
    Not followed (decided anew each pass, as the garment moves): the layer across a valley (crotch, butt cleft: its
    nearest part is on the other side); unless `whole` (the body's switch 'decals'), also layer parts far off the skin
    (broken ones: Ishtar ships the vanilla body's layer shape, 20 - 56 mm out at its upper back) and lifts too big to be
    this layer's. The chest is cleared like the rest: the character creator's default breast size shows the layer's
    base shape, no morph (female_cco 'breast': defaultIndex 1 'Default', morph None), and that sits on the default
    chest (vanilla 1 - 2 mm, Solo's own 0.5 - 3 mm: Solo's Pt5 top had 35 % of its surface left under it).
    Fw (welded triangles): where a lift would turn a triangle over, it is damped there (held, INK_BRAKE around it):
    the crotch of a bodysuit hugging the skin (EBB, Angel) turned, and the unfold dragged it to 5.5x stretch.
    A: not used (the brake looks at the skin around a spot, not at the mesh); kept for the callers.
    rise: how far earlier lifts of the same fit moved each vertex (updated): INK_MOVE caps the sum. Capped per call only, a
    vertex at a layer's rim rose 4 mm in each (Maniekk Pt5 top1 on EBB: 8 mm at the collar, stretch 3.5 -> 5.5x)."""

    def low():  # -> (how much each vertex is below its want, skin foot, skin height, skin direction)
        hi, qi, ni = height(Y, ink)[:3]
        hs, fo, ns = height(Y, bt)[:3]
        side = (ni * ns).sum(1) < INK_FACING
        dq = np.linalg.norm(Y - qi, axis=1)
        rim = side & (dq < INK_SIDE)
        ok = free & (want > -0.5) & (dq < 0.06) & (~side | rim)
        k = np.nonzero(rim | (ok & (hi < want)))[0]  # (elsewhere the layer's own height over the skin decides nothing)
        hq = np.zeros(len(Y))
        hq[k] = height(qi[k], bt)[0]
        hi = np.where(rim, hs - hq, hi)
        if not whole:
            ok &= (hq <= INK_FAR) & (hi >= want - INK_MOVE)
        need = np.where(ok, want - hi, 0.0).clip(0)
        if Fw is None or not (hi[free] < 0.003).any():
            return need, fo, hs, ns
        k = np.nonzero(need > 5e-5)[0]
        covered, face = cover(fo, hs, ns)
        need[k[covered(fo[k], hs[k], face[k], None if lab is None else lab[k])]] = 0
        # ... and the middle of a triangle whose corners are clear: seen and in the layer, it asks its corners for the rest
        # (long knee triangles of the Kriostech bodysuit on Angel: corners 0.5 mm over the layer, 330 mm2 between them under it)
        T = Fw[(hi[Fw].min(1) < 0.003) & free[Fw].all(1) & (want[Fw] > -0.5).all(1) & (hs[Fw] > 0).all(1)]
        T = T[np.linalg.norm(Y[T] - np.roll(Y[T], 1, 1), axis=2).max(1) > INK_STACK]
        if len(T):
            at = lambda v: np.einsum("sk,fk...->fs...", _MID, v[T]).reshape(-1, *v.shape[1:])
            Q, n = at(Y), at(ns)
            h, qi, ni = height(Q, ink)[:3]
            k = (h < 1e-4) & ((ni * n).sum(1) > INK_FACING) & (np.linalg.norm(Q - qi, axis=1) < 0.01)
            if not whole:
                k &= h > -INK_MOVE
            k = np.nonzero(k)[0]
            if not whole:
                k = k[height(qi[k], bt)[0] <= INK_FAR]
            k = k[~covered(at(fo)[k], at(hs)[k], at(face)[k], None if lab is None else np.repeat(lab[T[:, 0]], len(_MID))[k])]
            np.maximum.at(need, T[k // len(_MID)], (1e-4 - h[k])[:, None])
        return need, fo, hs, ns

    def cover(fo, hs, ns):  # -> (test: which of these points nobody sees, the vertices' facing). Not seen: the underside of
        # cloth that has an outside facing the other way above it (a strap, a lined top), and what lies under another part (a
        # panel's tucked-in edge). Lifted for them, the straps of Heavy Hearts' harness rose although their outside was clear
        # of the layer all along (Siren: 43 mm2 of it under the layer without any lift)
        n = np.cross(Y[Fw[:, 1]] - Y[Fw[:, 0]], Y[Fw[:, 2]] - Y[Fw[:, 0]])
        vn = np.zeros_like(Y)
        for k in range(3):
            np.add.at(vn, Fw[:, k], n)
        face = (_unit(vn) * ns).sum(1)
        # what may lie above: the vertices and, on a coarse mesh, points of its triangles: (skin point, height, facing, part)
        big = np.nonzero(np.linalg.norm(Y[Fw] - np.roll(Y[Fw], 1, 1), axis=2).max(1) > INK_STACK)[0]
        mix = lambda v: np.concatenate([v, np.einsum("sk,fk...->fs...", _FS, v[Fw[big]]).reshape(-1, *v.shape[1:])])
        F1, H1, C1 = mix(fo), mix(hs), mix(face)
        L1 = None if lab is None else np.concatenate([lab, np.repeat(lab[Fw[big, 0]], len(_FS))])
        near = np.nonzero(np.abs(C1) > 0.3)[0]
        trees = {}

        def covered(fo, hs, face, lab):
            hid = np.zeros(len(fo), bool)
            # first what faces the other way (few), then, for what is still seen, the other parts
            for w in (1, -1, 0)[: 3 if lab is not None and (L1 != L1[0]).any() else 2]:
                at = np.nonzero(face * w > 0.3 if w else ~hid)[0]
                if not len(at):
                    continue
                if w not in trees:
                    k = near[C1[near] * w < 0] if w else near
                    trees[w] = k, cKDTree(F1[k], compact_nodes=False, balanced_tree=False)
                k, t = trees[w]
                for c in range(0, len(at), 4000):  # (blocks: bounded memory)
                    m = at[c : c + 4000]
                    D = cKDTree(fo[m]).sparse_distance_matrix(t, INK_STACK, output_type="coo_matrix")
                    i, j = m[D.row], k[D.col]
                    over = H1[j] > hs[i] + 0.0003
                    hid[i[over if w else over & (lab[i] != L1[j])]] = True
            return hid

        return covered, face

    def out(need, ns):  # the skin direction averaged over INK_FOLD around each lifted vertex: under the bust one side of a
        # strap took the breast's and the other the ribs', and they changed places (Angel, Heavy Hearts: 31 -> 336)
        at, cell = _uniq(np.round(Y / (INK_FOLD / 5)).astype(int), return_inverse=True)
        cell = cell.ravel()
        n = np.bincount(cell)
        P, S = (np.stack([np.bincount(cell, V[:, k]) for k in range(3)], 1) for V in (Y, ns))
        t, up, d = cKDTree(P / n[:, None]), np.nonzero(need > 1e-6)[0], np.zeros_like(Y)
        for c in range(0, len(up), 4000):  # (blocks: bounded memory)
            m = up[c : c + 4000]
            D = cKDTree(Y[m]).sparse_distance_matrix(t, INK_FOLD, output_type="coo_matrix")
            w = 1 - D.data / INK_FOLD
            d[m] = np.stack([np.bincount(D.row, w * S[D.col, k], len(m)) for k in range(3)], 1) / np.bincount(D.row, w * n[D.col], len(m)).clip(1e-9)[:, None]
        return d

    def held(O, fo, hs, done):  # O damped where it would turn a triangle, less and less around it (done: the lifts so far)
        # in all at most INK_MOVE per vertex: a stack lifted pass after pass by an inner part that stays under the
        # layer (Maniekk Pt5 pants' waistband on EBB: a seam stack 7 mm up, stretch 3.3x)
        D = Y + O - Y0 + rise
        L = np.linalg.norm(D, axis=1)
        O = np.where((L > INK_MOVE)[:, None], Y0 - rise + D * (INK_MOVE / np.maximum(L, 1e-9))[:, None] - Y, O)
        # a lift never takes a vertex closer to a shown shape (where the base shape's nearest skin is another part than
        # the shown one's: Kriostech on Lush, a back vertex went 24 mm into the body)
        mv = np.nonzero((O != 0).any(1))[0]
        # (its height over the nearest shape counts: rising off the thigh it comes closer to the lower legs' rim, a shape
        # of its own since with_legs, which took the lift away: Angel, 372 of 2826 vertices left in the tattoo layer)
        low_h = lambda Z: np.min([shown_height(Z, sh)[0] for sh in shown or [bt]], axis=0)
        O0, mag = O.copy(), np.linalg.norm(O, axis=1)
        stay = np.zeros(len(Y), bool)
        stay[mv[low_h(Y[mv] + O[mv]) < low_h(Y[mv]) - 0.0001]] = True
        # nor does it turn a triangle over: its corners rise half as far, after 3 times no further, and what lies around them
        # less and less. The brake counts from these corners alone and holds the whole lift, like the hill. Cut vertex
        # by vertex first, it held 1700 vertices for 80 such triangles (each cliff turned the next ones: TYO-07 top on EVE),
        # and on each pass's own part it let the vertices beside a held one climb again in every pass, until the lower
        # of two layers passed the upper one
        most = done + np.where(stay, 0.0, mag)  # how far each vertex may rise in all
        top = (done + mag).max()
        for r in range(10):
            if stay.any():
                low_to = top - hill(np.where(stay, top - most, 0.0), fo, hs, INK_BRAKE)
                O = O0 * (np.clip(low_to - done, 0, mag) / np.maximum(mag, 1e-9))[:, None]
            k = [] if Fw is None else np.unique(Fw[turned(Y, O, Fw, Nx)])
            if not len(k):
                break
            stay[k] = True
            most[k] = done[k] + np.linalg.norm(O[k], axis=1) * (0.5 if r < 3 else 0.0)
        return whole_pieces(O)

    def whole_pieces(O):  # hard parts and small loose pieces (a buckle, a heart) keep their shape: moved as one, by the
        # largest move among their vertices (what lies under them rises less, never more)
        for k in pieces:
            O[k] = O[k[(O[k] ** 2).sum(1).argmax()]]
        return O

    pieces = whole_parts(Y, lab, rigid, RIGID_SIZE)
    Y0 = Y.copy()
    rise = np.zeros_like(Y) if rise is None else rise
    Nx = None if X is None or Fw is None else np.cross(X[Fw[:, 1]] - X[Fw[:, 0]], X[Fw[:, 2]] - X[Fw[:, 0]])

    for _ in range(6):  # (3 left the edge of EVE's chest layer 0.4 mm short)
        need, fo, hs, ns = low()
        # the hill is made of the whole lift so far, not of each pass's rest: those added up to a slope of their own, and the
        # lower of two layers passed the upper one (seams of the Kriostech bodysuit, a button piece on the Pt28 pants).
        # (over the skin and in space: in a fold the skin points of two neighbours are far apart)
        done = np.linalg.norm(Y - Y0 + rise, axis=1)
        # Vertices hidden in the body rise with them: a panel's edge tucked in under the next one stayed behind, a notch
        # beside every lifted vertex (groin seams of the Kriostech bodysuit)
        need = hill(hill(done + need, fo, hs, INK_SLOPE), Y, hs, INK_SLOPE) - done
        if not (need > 5e-5).any():
            break
        Y += held(whole_pieces(out(need, ns) * need[:, None]), fo, hs, done)
    rise += Y - Y0


# ---------------- one LOD of one mesh ----------------


def chest_zone(Q, tgt, inner=0.09, outer=0.14, tips=None):
    """How much of the chest zone each skin point Q of body tgt is in: 1 within `inner` m of a breast tip, falling
    smoothly to 0 at `outer` m. tips: other zone centres (the butt: refit.butt_tips)."""
    tips = R.breast_tips(base(tgt)) if tips is None else tips
    d = np.linalg.norm(Q[:, None] - tips[None], axis=2).min(1)
    t = np.clip((outer - d) / (outer - inner), 0, 1)
    return t * t * (3 - 2 * t)


def chest_room(Y, tgt, extra, shown=None, lab=None, rigid=(), A=None, E=None, weight=None, Fw=None, tips=None):
    """'Adjust room at the chest' (Y in place; tips = refit.butt_tips: 'Adjust room at the butt', the same rules
    around the two butt tips: the cleft between the cheeks is the valley, the fold under them the crease): every vertex over the chest zone moves `extra` m further from the
    skin (negative: closer), straight along the direction of its closest skin point, fading out at the zone's
    border. Every layer over the same skin spot gets the same change, so their order and thickness stay; outside
    the zone nothing moves (the direction is evened out over the mesh, see below). Closer never means inside: over every shown shape a vertex stops at MINOWN (0.2 mm)
    plus a twentieth of what it had above that (so stacked layers keep their order down there too), and a vertex
    that was lower than that stays where it is. A rigid part moves as a whole (the mean change of its vertices)."""
    bt = base(tgt)
    h, q, n, rim = height(Y, R.spanned(bt))
    d = extra * chest_zone(q, tgt, tips=tips) * ~rim
    if extra < 0:
        for sh in shown or [tgt]:
            hs = h if sh == bt else height(Y, sh)[0]
            lo = np.minimum(hs, MINOWN) + 0.05 * np.maximum(hs - MINOWN, 0)
            d = np.minimum(0, np.maximum(d, lo - hs))
    if extra > 0:
        # between the breasts the skin normals of the two slopes point at each other: lifted along them, the two
        # sides of a garment would cross. Near the body's midline (within 3 cm, fading out to 6 cm) the sideways part
        # of the direction is dropped, so the garment moves forward out of the valley instead
        mid = np.clip((0.06 - np.abs(q[:, 0])) / 0.03, 0, 1)
        n = n.copy()
        n[:, 0] *= 1 - mid
        n = _unit(n)
    D = n * d[:, None]
    if A is not None:
        # between the breasts the closest skin is one slope for one vertex and the other slope for its neighbour:
        # the direction is evened out over the mesh neighbours (the amount per vertex stays)
        deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
        for _ in range(8):
            D = 0.5 * D + 0.5 * (A @ D) / deg
        D = _unit(D) * np.abs(d)[:, None]
        if extra > 0 and E is not None and len(E) and weight is not None:
            # looser: the lift is solved on the mesh. A vertex with one clear skin point under it (weight) takes
            # its lift; one that bridges a valley (the knot of a top between the breasts) follows its neighbours
            # instead of the nearest slope, so the lift folds nothing (twist top +6 mm: +179 turned triangles
            # before); outside the zone nothing moves
            D = (solve(Y, E, Y + D, weight, Y + D) - Y) * (d > 0)[:, None]
    if extra > 0 and A is not None and Fw is not None:
        # in a crease of the body (under the breasts) the skin normals of the two sides run together: where the
        # lift would turn a triangle over, it is halved around that triangle (3 times, then dropped there)
        n0 = np.cross(Y[Fw[:, 1]] - Y[Fw[:, 0]], Y[Fw[:, 2]] - Y[Fw[:, 0]])
        for r in range(10):
            Z = Y + D
            new = (n0 * np.cross(Z[Fw[:, 1]] - Z[Fw[:, 0]], Z[Fw[:, 2]] - Z[Fw[:, 0]])).sum(1) < 0
            if not new.any():
                break
            m = np.zeros(len(Y))
            m[Fw[new].ravel()] = 1
            m = np.maximum(m, (A @ m > 0).astype(float))
            D *= (1 - (0.5 if r < 3 else 1.0) * m)[:, None]
    for c in rigid:
        k = lab == c
        # the whole part moves by one vector; tighter: by the vertex that may move least (none ends below its minimum)
        D[k] = D[k].mean(0) if extra > 0 else D[k][np.abs(d[k]).argmin()]
    Y += D


def chest_pieces(Y, tgt, reach=0.10, size=0.12):
    """The small chest pieces of a mesh (pasties, nipple covers, tape): -> [vertex mask per breast side], or [] when
    the mesh is anything else. The WHOLE mesh must lie over the chest (the closest skin point of every vertex
    within `reach` m of a breast tip) and be small on each side (box diagonal under `size` m): a top or bra never
    qualifies, however small its separate parts are."""
    bt = base(tgt)
    tips = R.breast_tips(bt)
    q = height(Y, bt)[1]
    d = np.linalg.norm(q[:, None] - tips[None], axis=2)
    if not len(Y) or d.min(1).max() > reach:
        return []
    side = d.argmin(1)
    out = []
    for k in range(len(tips)):
        m = side == k
        if m.any():
            if np.linalg.norm(np.ptp(Y[m], axis=0)) > size:
                return []
            out.append(m)
    return out


def shift_pieces(Y, tgt, shift, pieces):
    """'Move pasties up / down' (Y in place): each small chest piece slides `shift` m up (negative: down) ALONG the
    skin. The skin point under its centre walks up the surface in 1 mm steps (along the surface direction that
    points up, back onto the skin after each step); the piece follows as a rigid body (moved to the new point,
    turned with the skin's normal); then every vertex gets back its own height over the skin, so the piece is as
    far from the skin as before and its layers keep their order. Both sides move the same amount."""
    bt = base(tgt)
    up = np.array([0.0, 1.0, 0.0])
    steps = int(round(abs(shift) / 0.001))
    for m in pieces:
        h = height(Y[m], bt)[0]
        b0 = bind(Y[m].mean(0)[None], bt)
        p, n0 = b0["q"][0], b0["n"][0]
        nrm = n0
        for _ in range(steps):
            t = up - (up @ nrm) * nrm
            ln = np.linalg.norm(t)
            if ln < 1e-6:
                break
            b = bind((p + np.sign(shift) * 0.001 * t / ln)[None], bt)
            p, nrm = b["q"][0], b["n"][0]
        Z = rotate(Y[m] - b0["q"][0], np.tile(n0, (int(m.sum()), 1)), np.tile(nrm, (int(m.sum()), 1))) + p
        _, q, n, _ = height(Z, bt)
        Y[m] = q + n * h[:, None]


def squashed(X, Y, dW, ns, nt, bs, shown, A, lab, rigid, Fw=None):
    """The squashed (GarmentSupport) shape of a refit mesh, made from its rest shape: X source rest positions, Y refit
    rest positions, dW the author's squash delta per vertex, ns / nt the skin normal under each vertex on the
    source / target body. Every vertex gets the author's delta, turned as the skin under it turned (a smooth field,
    unlike the per-vertex rotation of the garment's own edges: 2,376 instead of 574 triangles turned over between rest
    and squashed shape on the Shoulder twist top), so the squash is as smooth as the author made
    it and shares every decision of the rest shape: same welding, sliding, rigid parts). The game shows the squashed
    shape over the body with its GarmentSupport key applied; where the full delta would take a vertex the game
    showed below its least height over that body, the delta is shortened (the same share for its neighbours, so no
    vertex is left behind), and where even the rest shape is too low there, the vertex is lifted like in clear().
    -> squashed positions."""
    Xs = X + dW
    hs0 = height(Xs, bs)[0]
    hsv = height(Xs, R.gs_spec(bs))[0]
    relied = ((hsv > -0.0005) & (hs0 < -0.0002)).mean() > 0.002
    want, vis = floors(hs0, hsv, MINVIS if relied else MINOWN)
    d = rotate(dW, ns, nt)
    if A is not None:
        # where the refit made the garment smaller (edges shorter), the same delta would fold it: every edge of the
        # squashed shape is the refit rest edge plus the delta's difference along it, scaled by how much that edge
        # was stretched; one sparse solve, weakly held to rest + delta (twist top: 749 -> 638 turned triangles)
        E = np.array(sp.triu(A).nonzero()).T
        i, j = E[:, 0], E[:, 1]
        e0, e1 = X[j] - X[i], Y[j] - Y[i]
        k = np.clip(np.linalg.norm(e1, axis=1) / np.maximum(np.linalg.norm(e0, axis=1), 1e-9), 0.3, 3.0)[:, None]
        g = e1 + k * (d[j] - d[i])
        rhs = 0.05 * (Y + d)
        np.add.at(rhs, j, g)
        np.add.at(rhs, i, -g)
        lu = spl.splu((laplacian(len(X), E)[0] + 0.05 * sp.identity(len(X))).tocsc())
        d = np.column_stack([lu.solve(rhs[:, c]) for c in range(3)]) - Y
        d[np.abs(dW).sum(1) == 0] = 0  # a vertex the author did not squash stays on the rest shape
    moving = np.abs(dW).sum(1) > 0
    shapes = [x for sh in shown for x in R.squash_shapes(sh)]
    t = np.ones(len(X))
    ok = lambda tt: np.all([~vis | ~moving | (shown_height(Y + tt[:, None] * d, sh)[0] >= want - 5e-5) for sh in shapes], axis=0)
    bad = ~ok(t)
    if bad.any():
        lo, hi = np.zeros(len(X)), np.ones(len(X))
        for _ in range(6):
            mid = np.where(bad, 0.5 * (lo + hi), 1.0)
            good = ok(mid)
            lo, hi = np.where(bad & good, mid, lo), np.where(bad & ~good, mid, hi)
        t = np.where(bad, lo, 1.0)
        if A is not None:
            deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)
            for _ in range(3):
                t = np.minimum(t, (A @ t) / deg)
        for c in rigid:
            t[lab == c] = t[lab == c].min()
    if Fw is not None and A is not None:
        # the squash must not fold the garment more than the author's did: where a triangle turns over between rest
        # and squashed shape that did not in the original, the squash is halved around it (3 times, then dropped there)
        tn = lambda P0, P1: (
            np.cross(P0[Fw[:, 1]] - P0[Fw[:, 0]], P0[Fw[:, 2]] - P0[Fw[:, 0]])
            * np.cross(P1[Fw[:, 1]] - P1[Fw[:, 0]], P1[Fw[:, 2]] - P1[Fw[:, 0]])
        ).sum(1) < 0
        was = tn(X, Xs)
        for r in range(10):
            new = tn(Y, Y + t[:, None] * d) & ~was
            if not new.any():
                break
            m = np.zeros(len(X))
            m[Fw[new].ravel()] = 1
            m = np.maximum(m, (A @ m > 0).astype(float))
            t = t * (1 - (0.5 if r < 3 else 1.0) * m)
        for c in rigid:
            t[lab == c] = t[lab == c].min()
    Ys = Y + t[:, None] * d
    # also where nothing was squashed: the crushed body can be up to 1 cm higher than the one the rest shape fits
    # (Angel's lower breast), so the lift is spread wider than for the rest shape
    clear(Ys, A, shapes, want, vis, lab, rigid, SQ_SPREAD)
    return Ys


def fit(Ps, Fs, src, tgt, shown=None, src_shown=None, sig=None, extra=0.0, shift=0.0, deltas=None, slide_ok=None, anchor=None, judge=None, ink=None, mend=False, lay=True):
    """Refit the primitives of one LOD of one mesh. Ps: [positions], Fs: [triangles (m, 3) per primitive or None],
    src / tgt: body specs (the shapes the garment was made for / is made for), shown: target body shapes the
    garment must clear (default: tgt), src_shown: [per primitive: height of each vertex over the source body as
    the game showed it] or None (= over src), sig: [per primitive: skin weight signature rows] or None.
    extra: 'Adjust room at the chest' in m (chest_room; negative = tighter), 0 = none; or (chest, butt) for 'Adjust room at the butt' too. shift: 'Move pasties up /
    down' in m (shift_pieces; only when the mesh is a small chest piece, chest_pieces), 0 = none.
    deltas: [per primitive: the GarmentSupport morph (squashed shape minus rest shape) or None]: the squashed shape
    is made from the rest result with the same decisions (squashed, below). slide_ok: None = decide here whether the
    mesh slides (slide + fold guard); True / False = as decided for another LOD of the same mesh.
    anchor: (points, their moves) of a hard part of the same outfit (attach): vertices touching it move with it.
    judge: the body shapes the guard of follow / attach measures against (default: shown).
    ink: V's tattoo / scar decal layers shown on the target (refit.decal_layer) or None: every vertex keeps its original
    gap over the base game's layer (TATTOO over the source skin; INK_MIN .. INK_GAP) over them too.
    mend: even_out where the drape pulled the cloth apart (set by the fit itself, when it ends up torn without).
    lay: False = not across the skin's small dips (drape): for a second fit that only clears (refit.shift_aside).
    -> ([new positions], info: dict with 'lifted' (mask per primitive), 'rot' (rotation per vertex, per primitive),
    'rigid' (number of rigid parts), 'bound' (vertices placed by their own height), 'slid' (True, False, or
    'too big' when the sliding solve was skipped), 'squashed' ([squashed positions per primitive] or None))."""
    R.forget_answers()
    cut = np.cumsum([len(P) for P in Ps])[:-1]
    X0 = np.vstack(Ps)
    F = None
    if Fs and all(f is not None for f in Fs):
        F = np.vstack([f + o for f, o in zip(Fs, np.concatenate([[0], cut]))])
    X, inv, E = weld(X0, F)
    torn = np.zeros(0, np.int64)  # edges the drape pulled apart
    first = np.zeros(len(X), np.int64)
    first[inv[::-1]] = np.arange(len(X0))[::-1]
    bs, bt = base(src), base(tgt)
    # a body with cyber shells (bodies.json 'shells'): the garment is carried onto their outer hull (refit.make_hull,
    # shown as '...|hull'), not into the cavities and between the plates the nearest skin point there is; on one whose
    # breasts press against each other onto a sheet across the crease (refit.spanned)
    b = bind(X, bs)
    h0 = b["h"]
    # a mesh this small is a piercing: it goes where the body's own spot (the navel) went. ponytail: a navel piece in one
    # mesh with others stays at the clothes' place, up to 7 mm above EVE's navel; per piece if somebody reports one
    jewel = np.linalg.norm(np.ptp(X, axis=0)) <= GROUP_SIZE
    pasties = [m for m in chest_pieces(X, bs) if not len(E) or (m[E[:, 0]] == m[E[:, 1]]).all()]  # (a band goes across)
    bc = next((s for s in shown or [] if s.endswith("|hull")), bt if jewel or pasties else R.spanned(bt))
    target, pt, nt = carry(X, bs, bc, b, spot=jewel)
    hvis = h0 if src_shown is None else np.concatenate(src_shown)[first]
    # a garment with visible vertices inside the body as authored was made for a body that shrinks under it: on
    # a body that doesn't, everything below 1 mm is raised; any other garment keeps its author's heights
    relied = ((hvis > -0.0005) & (h0 < -0.0002)).mean() > 0.002
    # the lower legs the game shows (refit.leg_shapes) are shapes of their own: the floors count from the nearest of
    # the full body and the source's legs (a vertex deep inside the source's legs was hidden: it stays hidden), and the
    # target's legs are cleared too (with_legs). A garment made on the full body lies up to 2 mm inside the game's leg
    # (pt5 pants, 134 vertices of a shin fold): hidden, they stayed behind in Angel's skin beside their lifted neighbours
    foot = on_foot(X, h0)
    shown, judge = with_legs(shown or [tgt], tgt, foot), with_legs(judge, tgt, foot) if judge else None
    shown = shown + [bc] if bc.endswith("|span") else shown
    hs = [shown_height(X, s) for s in leg_shapes(src, foot)]
    hl = np.min([h[0] for h in hs] + [np.full(len(X), np.inf)], axis=0)
    # ... and the other way round: a vertex a little inside the full body but not inside the leg the game shows there is
    # seen (pt5 pants, a dent in the shin 0.5 - 0.8 mm inside the full body, up to 0.7 mm inside the leg: it stayed behind, a notch with skin in it)
    seen = np.any([(h[0] > -0.001) & (h[0] < LEG_IN) & ~h[3] for h in hs] + [np.zeros(len(X), bool)], axis=0) & (hl > -LEG_IN) & (h0 > -LEG_IN)
    hvis = np.where(seen, np.maximum(hvis, 0), hvis)
    h0f = np.minimum(h0, hl)
    want, vis = floors(h0f, np.where(hl > -LEG_IN, hvis, np.minimum(hvis, hl)), MINVIS if relied else MINOWN)
    # a vertex the game showed although it is inside the body as authored (the body was crushed under the garment)
    # goes straight to its least height over the target skin: never a negative height onto a visible surface
    up = vis & (h0 < want)
    target[up] = pt[up] + nt[up] * want[up, None]
    he = np.where(up, want, h0)  # the height the vertex is placed at
    weight = np.clip((FAR - np.abs(he)) / (FAR - NEAR), 0, 1) ** 2 * ~b["amb"]
    prior = field(X, bs, bc, spot=jewel)
    # the carry is only a constraint where it really keeps the height (in a narrowing valley - cleavage, armpit,
    # crotch - a point carried along one slope's normal ends up near the other slope) ...
    tb = bind(target, bc)
    weight[(np.abs(tb["h"] - he) > 0.25 * np.abs(he) + 0.001) | tb["amb"]] = 0
    # ... and where it doesn't tear or fold the garment: an edge whose carried ends are much further apart than
    # before, or the other way round compared with the smooth field, loses both ends (and their neighbours)
    if len(E):
        i, j = E[:, 0], E[:, 1]
        e0, e1, ep = X[j] - X[i], target[j] - target[i], prior[j] - prior[i]
        l0, l1 = np.linalg.norm(e0, axis=1), np.linalg.norm(e1, axis=1)
        # (an edge stretched like the body under it is no tear: a big chest grows its skin 3x and more)
        ref = np.linalg.norm(ep, axis=1)
        if R.body_opt(bt, "tear_skin"):
            # bodies.json 'tear_skin' (Ishtar): an outer layer over a strongly curved breast stretches more than the
            # smooth body field; near the skin the skin points the carry put the ends over count too
            tight = (np.abs(he[i]) < NEAR) & (np.abs(he[j]) < NEAR)
            ref = np.where(tight, np.maximum(ref, np.linalg.norm(pt[j] - pt[i], axis=1)), ref)
        torn = (l1 > 2.5 * l0 + 0.001) & (l1 > TEAR_BODY * ref + 0.001)
        bad = (weight[i] > 0) & (weight[j] > 0) & (torn | ((e1 * ep).sum(1) < 0) | ((e1 * e0).sum(1) < 0))
        off = np.zeros(len(X), bool)
        off[i[bad]] = off[j[bad]] = True
        off[i[off[j]]] = True
        off[j[off[i]]] = True
        weight[off] = 0
    # the tattoo / scar layers are decals: the ink draws through a garment closer to them than to the base game's own
    # (as floors: a little more for a higher vertex, so stacked layers keep their order)
    g = h0 - TATTOO
    # (below INK_MIN a gentler slope, not one flat floor: a garment's own stacked parts keep their order)
    wi = np.where(g >= INK_GAP, INK_GAP + 0.2 * np.clip(g - INK_GAP, 0, 0.005), np.maximum(g, INK_MIN + 0.2 * g))
    whole = ink and R.body_opt(bt, "decals")  # the body's layers stand out of it: clothes cover all of them

    def short(Z, room=False):  # how much each vertex is lower than it may: over the shown shapes, and over the tattoo layer (room: how much higher)
        s = np.max([want - shown_height(Z, sh)[0] for sh in shown or [tgt]], axis=0)
        if ink:
            hi, qi, ni = height(Z, ink)[:3]
            up = wi - hi
            k = np.nonzero(vis & (room | (up > 0)) & (up <= DRAPE_INK) & (np.linalg.norm(Z - qi, axis=1) < 0.06))[0]
            hq = height(qi[k], bt)[0]
            ok = (ni[k] * height(Z[k], bt)[2]).sum(1) >= INK_FACING
            k = k[ok & (bool(whole) | (hq <= INK_FAR))]
            s[k] = np.maximum(s[k], up[k])
        return np.where(vis, -s, np.inf) if room else np.where(vis, s, 0).clip(0)

    Y = solve(X, E, target, weight, prior)
    lab, rig, worst, zone = np.zeros(len(X), np.int64), [], 0.0, 0
    A = None
    if len(E):
        A = laplacian(len(X), E)[1]
        # sliding must not fold the garment: gathered cloth, ruffles and stacked layers can turn triangles over
        # when they slide. If it turns over more than 3 in 1,000 triangles that were fine before (at least 20), the
        # mesh keeps its anatomical placement. ponytail: all or nothing per mesh; a per-part decision if needed
        Fw = inv[F]
        turned = lambda Z: (np.cross(X[Fw[:, 1]] - X[Fw[:, 0]], X[Fw[:, 2]] - X[Fw[:, 0]]) * np.cross(Z[Fw[:, 1]] - Z[Fw[:, 0]], Z[Fw[:, 2]] - Z[Fw[:, 0]])).sum(1) < 0
        slid = False
        if slide_ok is not False:
            before, Ypre = turned(Y), Y.copy()
            if not slide(X, Y, E, he, weight, bc):
                slid = "too big" if len(X) > SLIDE_MAX else False
            else:  # the guard decides once per mesh (its first LOD); the other LODs follow that decision
                slid = slide_ok is True or (
                    int((turned(Y) & ~before).sum()) <= max(20, 3 * len(Fw) // 1000)
                    # ... nor the order of its stacked layers (ELEGY pt28 coat: 220 -> 562 layer flips at the bigger
                    # shoulders)
                    and order_flips(X, Ypre, Y, h0, bc, net=R.body_opt(bt, "shells")) <= max(20, 3 * len(X) // 1000)
                )
            if slid is not True:
                Y[:] = Ypre
        if bc.endswith("|span"):  # cloth hangs between the breasts here: a hand's width of skin lies on a finger's width of sheet there
            zone = R.span_zone(bt, pt)
            weight = np.where(zone > 0, 0, weight)
            least = np.minimum(he, SPAN_LOW) + SPAN_MORE * np.clip((he - 0.001) / 0.002, 0, 1)
            Et = np.vstack([E, ties(X, E)])  # (what lies over each other hangs together, and is lifted together later)
            A = laplacian(len(X), Et)[1]
            lab = connected_components(A, directed=False)[1]
            sunk = (np.bincount(lab, vis) < 0.5 * np.bincount(lab))[lab] & ~vis & (zone > 0)
            goal, hold = Y.copy(), ((zone == 0) | sunk).astype(float)
            goal[sunk] = carry(X, bs, bt, b)[0][sunk]  # a piece hidden inside the body stays in the body
            for r in range(SPAN_TRIES + 1) if zone.any() else ():
                Y[:] = solve(X, Et, goal, hold, prior, 1 - 0.99 * zone)
                Y[zone == 0] = goal[zone == 0]
                h = height(Y, bc)[0]
                low = (zone > 0) & vis & (h < least - 1e-4)
                if not low.any():
                    break
                # it lies on the breast there: held by its own height, reached along the cloth's own normal (the nearest
                # skin of cloth that cuts through a breast is above it for one vertex and below it for the next)
                up = np.einsum("nij,nj->ni", rotations(X, Y, E), b["n"])
                for _ in range(4):
                    up = 0.5 * up + 0.5 * (A @ up) / np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
                up, q = up[low] / np.linalg.norm(up[low], axis=1, keepdims=True), Y[low]
                for _ in range(12):
                    q += up * np.maximum(least[low] - height(q, bc)[0], 0)[:, None]
                # (one whose way leads through the body is carried by its neighbours)
                there = (height(q, bc)[0] > least[low] - 1e-3) & (np.linalg.norm(q - Y[low], axis=1) < REACH)
                low = np.nonzero(low)[0][there]
                goal[low], hold[low] = q[there], 1
            if zone.any():  # its height over the skin turns with it
                deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None]
                way = np.einsum("nij,nj->ni", rotations(X, Y, E), b["n"] * h0[:, None]) - b["n"] * h0[:, None]
                for _ in range(4):
                    way = 0.5 * way + 0.5 * (A @ way) / deg
                Y += way * (zone * np.clip(1.5 - np.abs(h0) / 0.01, 0, 1) * (hold == 0))[:, None]
        # across the skin's small dips, unless the garment lies so close that it shows every one anyway (a stocking, a pasty)
        close, (lo, hi) = h0[vis & (h0 > 0) & (h0 < 0.015)], DRAPE_TIGHT
        share = DRAPE * np.clip((np.median(close) - lo) / (hi - lo), 0, 1) if lay and not jewel and len(close) else 0
        lab, rig = rigid_parts(
            len(X), E, None if sig is None else np.vstack(sig)[first]
        )
        lab, rig = tiny_parts(X, lab, rig)
        if share:
            Ys, worst = Y.copy(), stretch(X, Y, inv[F]) + 0.01
            Y += drape(X, Y, b, bc, share, short, inv[F])
            torn = pulled_apart(X, Ys, Y, E)
            # what is hidden in the body stays hidden: it rises with the cloth beside it, but not out of the skin by itself
            k = np.nonzero(~vis & (h0 < 0))[0]
            if len(k):
                alone = np.clip((cKDTree(X[vis]).query(X[k])[0] - 0.005) / 0.015, 0, 1) if vis.any() else np.ones(len(k))
                deep = 0.5 * h0[k]
                if (h0[k] < -BETWEEN).any():  # only what laying it across the dips raised is taken back (the string was pushed 80 mm away)
                    deep = np.maximum(deep, height(Ys[k], bc)[0])
                Yk = Y[k].copy()
                for _ in range(3):
                    h, _, m = height(Y[k], bc)[:3]
                    Y[k] -= ((h - deep).clip(0) * alone)[:, None] * m
                if (h0[k] < -BETWEEN).any():
                    note_repair("between two skins", np.linalg.norm(Y[k] - Yk, axis=1))
                    l, at = lengths(Y, E), np.zeros(len(X), bool)  # (what pushing them tore)
                    at[k[np.linalg.norm(Y[k] - Yk, axis=1) > 1e-5]] = True
                    k = (l > EVEN[0] * lengths(X, E) + EVEN[2]) & (l > EVEN[1] * lengths(Ys, E) + EVEN[2]) & at[E].any(1)
                    torn = np.union1d(torn, np.nonzero(k)[0])
            if mend and len(torn):
                Yk = Y.copy()
                even_out(X, Ys, Y, E, torn)
                note_repair("pulled apart", np.linalg.norm(Y - Yk, axis=1))
            loose = whole_parts(X, lab, rig, RIGID_SIZE)
            for k in loose:  # a hard part or a small loose piece (a buckle, a heart) goes along as one: it isn't bent
                Rm, t = kabsch(Ys[k], Y[k]) if len(k) > 2 else (np.eye(3), (Y[k] - Ys[k]).mean(0))
                Y[k] = Ys[k] @ Rm.T + t
            for _ in range(2):  # ... and up as one where it is too low now: lifted point by point later it was bent there
                miss, n = short(Y), height(Y, bc)[2]
                for k in loose:
                    if miss[k].max() > 2e-4:
                        Y[k] += miss[k].max() * _unit(n[k].mean(0)[None])
        unfold(X, Y, inv[F], A, weight * (1 - share))  # (what lies across the dips isn't held by its height any more)
        # a part with the same skin weights everywhere moves as one stiff piece in game. It is refit rigidly when
        # it is small (a button, a buckle) or when its soft fit is rigid anyway (a knife, a bag: nothing pulls it
        # out of shape). A bra hanging on one bone is neither: it must take the shape of the new chest.
        Ysoft, keep = Y.copy(), []
        for c in rig:
            k = lab == c
            Rm, t = kabsch(X[k], Y[k])
            Yr = X[k] @ Rm.T + t
            dev = np.linalg.norm(Yr - Y[k], axis=1)
            # 'rigid anyway' also needs the part to keep its height: a skin-tight piece 3 mm over the body may not
            # move 3 mm (RB: a whole top on one bone, soft fit 1.6 mm RMS from rigid, heights off by up to 3 mm)
            if np.linalg.norm(np.ptp(X[k], axis=0)) < RIGID_SIZE or (
                np.sqrt((dev**2).mean()) < RIGID_RMS
                and np.percentile(dev / np.maximum(np.abs(he[k]), RIGID_RMS), 95) < RIGID_HEIGHT_SHARE
            ):
                Y[k] = Yr
                keep.append(c)
        rig = keep
        for c in rig:  # a small hard part sunk into the skin on purpose (the balls of a nipple barbell) stays as deep: cleared
            k = np.nonzero(lab == c)[0]  # like cloth it stood 3 mm further out than its author's own version for the body
            if (h0[k] < -0.001).any() and np.linalg.norm(np.ptp(X[k], axis=0)) <= GROUP_SIZE:
                vis[k] &= h0[k] > 0
                want[k] = np.minimum(want[k], np.maximum(h0[k] - 0.001, 0))
    # pasties stay where they are: their rim is sunk into the skin and doesn't rise with the rest (Kwek's on Solo 2.0: 7.5x
    # stretch for 1.4 % of their surface under the layer)
    lift = ink and (whole or not chest_pieces(Y, bt))

    rise = np.zeros_like(Y)  # the decal layer's lifts so far
    # face-level clearance (face_floors): candidate triangles = all corners visible and over the source skin, close
    # enough to it for their interior to dip in (lowest corner under half the longest edge + 3 mm); authored: their
    # sample points' heights over the source skin
    fcand, fkept = np.zeros(0, np.int64), {}
    if len(E):
        Fw = inv[F]
        Lm = np.max([np.linalg.norm(X[Fw[:, k]] - X[Fw[:, (k + 1) % 3]], axis=1) for k in range(3)], axis=0)
        fcand = np.nonzero(vis[Fw].all(1) & (h0f[Fw] > 0).all(1) & (h0f[Fw].min(1) < 0.5 * Lm + 0.003))[0]

    def authored(k):
        Q = np.einsum("sk,fkd->fsd", _FS, X[inv[F][fcand[k]]]).reshape(-1, 3)
        return np.min([shown_height(Q, s)[0] for s in [bs] + leg_shapes(src, foot)], axis=0).reshape(len(k), len(_FS))

    # not on a body with cyber shells: over the open plates a point behind one counts as inside (the corners rose 12 mm on
    # Songbird's chest), over their closed hull the cloth in the crotch slit was pushed 70 mm out (264 triangles turned)
    fsh = [] if R.body_opt(bt, "shells") else shown or [tgt]

    def clr():  # -> the vertices pushed out of the skin (a lift over the decal layer is no clipping fixed)
        h = clear(Y, A, shown or [tgt], want, vis, lab, rig)
        for _ in range(3):  # triangle interiors too: their corners rise until no face dips into the body
            up = face_floors(Y, inv[F], fsh, want, fcand, authored, fkept)
            if not np.any(up > want):
                break
            h |= clear(Y, A, shown or [tgt], np.maximum(want, up), vis, lab, rig)
        if lift:
            ink_lift(Y, A, ink, bt, wi, vis, whole, lab, rig, inv[F] if len(E) else None, X, shown or [tgt], rise)
        return h

    def clr_moved(Y0, rise0):  # -> clr after a step that moved part of the garment: the rest stays as in Y0. Lifted once more,
        # a narrow cleavage rose a little further and turned 2 triangles: the guard undid a strap's hold for it (Ishtar)
        m = (Y != Y0).any(1)
        m |= np.isin(lab, [c for c in rig if m[lab == c].any()])
        h = clr()
        Y[~m], rise[~m] = Y0[~m], rise0[~m]
        return h & m

    hit = clr()
    # ... and never at the price of clipping: a rigid part that still has visible vertices inside a shown shape
    # gets the soft fit after all
    back = []
    for c in rig:
        k = np.nonzero((lab == c) & vis)[0]
        if len(k) and any((shown_height(Y[k], sh)[0] < -0.0001).any() for sh in shown or [tgt]):
            Y[lab == c] = Ysoft[lab == c]
            back.append(c)
    if back:
        rig = [c for c in rig if c not in back]
        hit |= clr()
    if len(E) and unfold(X, Y, inv[F], A, weight):  # the lift can fold a triangle too: iron out, lift again
        hit |= clr()
    # small pieces back onto what they sit on, straps onto the hard part they are fastened to; before the options,
    # which then act on the final shape as in 2.0. Undone as a whole when the garment gets worse on any fit measure
    # (guard)
    Yg, hitg, riseg = Y.copy(), hit.copy(), rise.copy()
    followed = (
        follow(X, Y, E, inv[F], h0=h0, hfun=lambda Z: np.min([shown_height(Z, sh)[0] for sh in shown or [tgt]], axis=0), free=weight == 0, worst=worst)
        if len(E)
        else 0
    )
    if followed:
        hit |= clr_moved(Yg, riseg)
        if not guard(X, Yg, Y, inv[F] if len(E) else None, h0, judge or shown or [tgt], bt, worst):
            Y[:], hit, rise[:], followed = Yg, hitg, riseg, 0
    held = 0
    if anchor is not None and len(E):  # judged on its own, after follow
        Yg, hitg, riseg = Y.copy(), hit.copy(), rise.copy()
        held = attach(X, Y, E, *anchor)
        if held:
            hit |= clr_moved(Yg, riseg)
            on = cKDTree(anchor[0]).query(X)[0] < ATTACH
            if not guard(X, Yg, Y, inv[F], h0, judge or shown or [tgt], bt, worst, on):
                Y[:], hit, rise[:], held = Yg, hitg, riseg, 0
    if len(torn) and not mend and still_torn(X, Y, E, torn, inv[F]):
        return fit(Ps, Fs, src, tgt, shown, src_shown, sig, extra, shift, deltas, slide_ok, anchor, judge, ink, True)
    chest, butt = extra if isinstance(extra, tuple) else (extra, 0.0)
    for room, tips in ((chest, None), (butt, R.butt_tips(bt) if butt else None)):
        if room:
            chest_room(Y, bt, room, shown or [tgt], lab, rig, A, E, np.maximum(weight, zone), inv[F] if len(E) else None, tips)
    pieces = chest_pieces(Y, bt) if shift else []
    if pieces:
        shift_pieces(Y, bt, shift, pieces)
        # the piece kept its height over the plain body; every other shown shape (the bare chest, the nipple
        # patch) must be cleared at its new place too
        hit |= clr()
    rot = rotations(X, Y, E)
    for c in rig:
        rot[lab == c] = kabsch(X[lab == c], Y[lab == c])[0]
    sq = None
    if deltas is not None and any(d is not None for d in deltas):
        dW = np.vstack([np.zeros_like(P) if d is None else d for P, d in zip(Ps, deltas)])[first]
        sq = np.split(squashed(X, Y, dW, b["n"], nt, bs, shown or [tgt], A, lab, rig, inv[F] if len(E) else None)[inv], cut)
    info = dict(
        lifted=np.split(hit[inv], cut),
        rot=np.split(rot[inv], cut),
        rigid=len(rig),
        bound=int((weight[inv] > 0.5).sum()),
        slid=bool(len(E)) and slid,
        shifted=bool(pieces),
        squashed=sq,
        weight=weight[inv],
        h0=np.split(h0f[inv], cut),
        attached=held,
        followed=followed,
    )
    return np.split(Y[inv], cut), info


# ---------------- 12. fit report ----------------


def report(Ps, Qs, Fs, h0s, shown):
    """What a refit did to one LOD (original positions, refit positions, triangles, original heights over the source
    skin, target body shapes shown): dict with
    inside: % of the vertices that were above the source skin and are now inside a shown target shape (> 0.1 mm),
    min / med: lowest and median clearance (mm) of the vertices within 3 cm of the skin (over the highest shape),
    stretch: the worst edge length ratio (edges of at least 1 mm), flips: triangles turned over,
    order: stacked vertex pairs over the same skin spot whose height order changed."""
    P, Q, h0 = np.vstack(Ps), np.vstack(Qs), np.concatenate(h0s)
    h = np.min([height(Q, s)[0] for s in shown], axis=0)
    was = h0 > 0.0001
    near = was & (h < 0.03)
    out = dict(
        inside=100.0 * (was & (h < -0.0001)).mean(),
        min=float(h[near].min() * 1e3) if near.any() else 0.0,
        med=float(np.median(h[near]) * 1e3) if near.any() else 0.0,
        stretch=1.0,
        flips=0,
        order=0,
    )
    if Fs and all(f is not None for f in Fs):
        off = np.cumsum([0] + [len(p) for p in Ps])[:-1]
        F = np.vstack([f + o for f, o in zip(Fs, off)])
        E = _uniq(np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1))
        l0 = np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)
        l1 = np.linalg.norm(Q[E[:, 0]] - Q[E[:, 1]], axis=1)
        k = l0 > 1e-3
        if k.any():
            out["stretch"] = float((l1[k] / l0[k]).max())
        n0 = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
        n1 = np.cross(Q[F[:, 1]] - Q[F[:, 0]], Q[F[:, 2]] - Q[F[:, 0]])
        out["flips"] = int(((n0 * n1).sum(1) < 0).sum())
    # stacked layers: pairs of vertices close together whose height order over the skin turned round
    # (each vertex with its 8 nearest within 2 mm: bounded memory also for dense hardware with thousands of
    # vertices in one spot)
    cl = np.nonzero(np.abs(h0) < 0.02)[0]
    if len(cl) > 9:
        d, nb = cKDTree(P[cl]).query(P[cl], k=9, distance_upper_bound=0.002)
        i = np.repeat(np.arange(len(cl)), 8)
        j = nb[:, 1:].ravel()
        k = (d[:, 1:].ravel() < np.inf) & (i < j)
        a_, b_ = cl[i[k]], cl[j[k]]
        d0, d1 = h0[a_] - h0[b_], h[a_] - h[b_]
        out["order"] = int(((np.abs(d0) > 0.0003) & (d0 * d1 < 0)).sum())
    return out


def report_text(r):
    return "fit: %.1f %% inside, clearance min %.1f / median %.1f mm, worst stretch %.1fx, %d triangles turned, %d layer flips, %d rigid part(s)" % (
        r["inside"], r["min"], r["med"], r["stretch"], r["flips"], r["order"], r.get("rigid", 0))
