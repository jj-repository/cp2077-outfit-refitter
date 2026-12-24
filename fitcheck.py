"""Self-test of the fit 2.0 geometry: one measurable check per fix, on garments made from the body shapes themselves
(no outfit and no WolvenKit needed). run(src cage, tgt cage) -> [(check, passed, numbers)]."""

import glob
import os

import numpy as np

import fit2
import refit as R


def _one_tear(B, Fc, src, tgt):
    """The skin B crosses 20 small dips (one vertex lifted by 2.2 of its shortest edges), once whole, once torn at one more
    spot: more than 8 cm from the tear both are the same (the repair ends at 4 cm, the unfolding after it takes a few
    vertices beside it along). And the repair is asked for only when the finished cloth would be torn: the later steps pull
    most tears together (Pt28 top on ebbp lost its smooth front for one that was gone at the end). -> (ok, text)"""
    from scipy.spatial import cKDTree

    Et = np.unique(np.sort(np.vstack([Fc[:, [0, 1]], Fc[:, [1, 2]], Fc[:, [2, 0]]]), axis=1), axis=0)
    lt, short, deg = fit2.lengths(B, Et), np.full(len(B), np.inf), np.bincount(Et.ravel(), minlength=len(B))
    np.minimum.at(short, Et.ravel(), np.repeat(lt, 2))
    inner = np.nonzero((deg >= 5) & (short > 0.002) & (short < 0.012))[0]
    spot = inner[np.argmin(np.linalg.norm(B[inner] - np.median(B[inner], axis=0), axis=1))]
    dips = []
    for i in inner[np.linalg.norm(B[inner] - B[spot], axis=1) > 0.08]:
        if len(dips) < 20 and (not dips or np.linalg.norm(B[dips] - B[i], axis=1).min() > 0.03):
            dips.append(i)
    was, mend, asked = fit2.drape, fit2.even_out, []

    def crossing(torn):
        def f(X, Y, *a, **k):
            D, (_, _, n) = was(X, Y, *a, **k), fit2.height(Y, tgt)[:3]
            at = cKDTree(X).query(B[dips])[1]
            D[at] = 2.2 * short[dips, None] * n[at]
            if torn:
                i = cKDTree(X).query(B[spot])[1]
                D[i] += np.cross(n[i], [0, 1, 0]) * (4 * short[spot] + 0.008)
            return D

        return f

    try:
        fit2.drape = crossing(False)
        (Qa,), _ = fit2.fit([B], [Fc], src, tgt, mend=True)
        fit2.drape = crossing(True)
        (Qb,), _ = fit2.fit([B], [Fc], src, tgt, mend=True)
        fit2.even_out = lambda *a: asked.append(1)
        (Qc,), _ = fit2.fit([B], [Fc], src, tgt)
    finally:
        fit2.drape, fit2.even_out = was, mend
    move = np.linalg.norm(Qb - Qa, axis=1) * 1000.0
    far = np.linalg.norm(B - B[spot], axis=1) > 0.08
    left = (fit2.lengths(Qb, Et) / np.maximum(lt, 1e-9))[(Et == spot).any(1)].max()
    lc = fit2.lengths(Qc, Et)[(Et == spot).any(1)], lt[(Et == spot).any(1)]
    torn = bool(((lc[0] > 3 * lc[1]) & (lc[0] > lc[1] + 0.003)).any())
    return len(dips) >= 10 and not (far & (move > 1)).any() and left < 3 and bool(asked) == torn, (
        "%d dips, moved over 1 mm by the tear: %d of %d vertices more than 8 cm from it (most %.2f mm); longest edge at the tear %.1fx; "
        "without the repair the finished cloth is %s (%.1fx), the repair is %s"
        % (len(dips), (far & (move > 1)).sum(), far.sum(), move[far].max(), left, "torn" if torn else "whole", (lc[0] / lc[1]).max(), "asked for" if asked else "not asked for")
    )


def _part(spec, sub):
    """(positions, normals, triangles) of submesh `sub` of the full-body mesh of body spec."""
    P, N, F, _ = R.surface(spec)
    _, part, keys = R.surface_uv(spec)
    full = next(n for n, _ in keys if n in ("t0_000_pwa_base__full", "t0_000_pma_base__full"))  # female / male V
    k = keys.index((full, sub))
    f = F[part[F[:, 0]] == k]
    ids, inv = np.unique(f, return_inverse=True)
    return P[ids], N[ids], inv.reshape(-1, 3)


def _stretch(P, Q, F):
    E = np.unique(
        np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1), axis=0
    )
    l0 = np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)
    l1 = np.linalg.norm(Q[E[:, 0]] - Q[E[:, 1]], axis=1)
    return float((l1[l0 > 1e-3] / l0[l0 > 1e-3]).max())


def _point_by_point(*a, **k):
    """fit2.fit without laying the cloth across the skin's dips (fit2.drape); switched on again whatever happens."""
    was = fit2.DRAPE
    try:
        fit2.DRAPE = 0
        return fit2.fit(*a, **k)
    finally:
        fit2.DRAPE = was


def _led(X, src, tgt):
    """Which vertices of X lie where the skin of body tgt leads them: all, but on a body whose breasts press against each
    other (refit.spanned) cloth hangs across the crease and round it, its height over the skin there is not its author's."""
    if R.spanned(tgt) == tgt:
        return np.ones(len(X), bool)
    return R.span_zone(tgt, fit2.carry(X, src, tgt + "|span")[1]) == 0


def _flips(P, Q, F):
    n0 = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    n1 = np.cross(Q[F[:, 1]] - Q[F[:, 0]], Q[F[:, 2]] - Q[F[:, 0]])
    return int(((n0 * n1).sum(1) < 0).sum())


AREA_CAP = 1.16  # chest skin area body / vanilla up to which the limits stay as they are (Angel 1.157, the largest
# of the supported bodies; EVE 1.150, EBBP 1.145, Solo 2.0 0.993). Measured from the body shapes alone, not through the
# correspondence under test, so a broken correspondence can't widen its own limits.


def chest_area(spec):
    """Area (m2) of the chest front of body shape spec (triangles with centres within 18 cm of the middle, 1.15 - 1.5 m
    up, front side)."""
    P, _, F, _ = R.surface(fit2.base(spec))
    c = P[F].mean(1)
    m = (c[:, 1] > 1.15) & (c[:, 1] < 1.5) & (c[:, 2] < 0) & (np.abs(c[:, 0]) < 0.18)
    return float(0.5 * np.linalg.norm(np.cross(P[F[m, 1]] - P[F[m, 0]], P[F[m, 2]] - P[F[m, 0]]), axis=1).sum())


def body_room(src, tgt):
    """Factor >= 1 for limits a bigger chest must exceed: how far the target's chest skin area grows past AREA_CAP
    times the source's. Exactly 1 for every body up to the cap, so their limits never change."""
    return max(1.0, chest_area(tgt) / chest_area(src) / AREA_CAP)


def run(src, tgt, female=True):
    """female=False: a male V body: no chest-room, pasties, cleavage and lower-breast checks (bodies.json "sex": "m")."""
    out = []
    add = lambda name, ok, txt: out.append((name, bool(ok), txt))
    mm = 1000.0
    room = body_room(src, tgt)
    if room > 1.0:
        add("limits for a bigger chest", True, "the chest skin area grows %.2fx past the supported bodies: bone-weight and "
            "band-stretch limits x%.2f" % (room, room))

    # 1. correspondence by UV: the mapped source body has no tears, no folds, and (almost) every vertex a match
    c = fit2.corr(src, tgt)
    P, _, F, _ = R.surface(src)
    Tm = c["T"]
    from scipy.spatial import cKDTree

    pr = cKDTree(P).query_pairs(1e-5, output_type="ndarray")
    gap = np.linalg.norm(Tm[pr[:, 0]] - Tm[pr[:, 1]], axis=1) * mm
    fl = _flips(P, Tm, F)
    hi = (
        P[:, 1] > 0.35
    )  # above the lower legs (vanilla's feet have their own UV layout: nearest-3D there)
    near = "nearest" in (R.match_mode(src), R.match_mode(tgt))  # bodies.json 'match': projection, no UV used
    fill = "fill" in (R.match_mode(src), R.match_mode(tgt))  # UV only where a part matches: no UV share asked
    add(
        "body correspondence by " + ("nearest point (no UV used)" if near else "UV"),
        (c["ok"].mean() == 0 if near else True if fill else c["ok"][hi].mean() > 0.95) and (gap > 2).mean() < 0.01 and fl < 0.01 * len(F),
        "UV match %.1f %% above the lower legs, seam pairs mapped > 2 mm apart %d of %d, triangles turned %d of %d"
        % (100 * c["ok"][hi].mean(), (gap > 2).sum(), len(gap), fl, len(F)),
    )

    # 1b. a texture laid out lower all around the body (EVE: 9 - 20 mm from the waist to the thighs) is no reason to pull
    #     clothes down; a piercing (a mesh of at most 4.5 cm) still goes to the body's own spot, the navel
    if not near and not fill:
        slid = np.where(c["ok"], (c["D"] - c["Dnn"])[:, 1], 0) * mm
        body = c["ok"] & (np.abs(P[:, 0]) < 0.22)
        low = [np.quantile(slid[k], 0.8) for y in np.arange(0.5, 1.25, 0.05) for k in [body & (np.abs(P[:, 1] - y) < 0.02)] if k.sum() >= 20]
        add("clothes do not slide down with the texture", min(low) > -9, "the least any side of the body goes down along the skin: "
            "%.1f mm at the worst height" % -min(low))
        i = np.argmin(np.abs(P[:, 0]) + np.abs(P[:, 1] - 1.066) + (P[:, 2] > 0))
        g = np.array([[x, y, z] for x in (0, 0.004) for y in (0, 0.004) for z in (0.001, 0.004)]) - [0.002, 0.002, 0]
        Pg = P[i] + g * [1, 1, -1]
        Fg = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5], [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6], [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
        q = fit2.fit([Pg], [Fg], src, tgt)[0][0].mean(0) - g.mean(0) * [1, 1, -1]
        f, tb, _ = fit2.uv_locate(R.surface_uv(src)[0][[i]], R.surface_uv(src)[1][[i]], P[[i]], src, tgt)
        spot = (tb[..., None] * R.surface(tgt)[0][f]).sum(1)[0]
        add("a piercing goes with the navel", abs(q[1] - spot[1]) < 0.003, "%.1f mm above the body's own spot" % ((q[1] - spot[1]) * mm))

    # 2. height-preserving fit: two skins 3.0 and 3.7 mm over the chest keep their heights and their order
    Pc, Nc, Fc = _part(src, 0)
    A, B = Pc + Nc * 0.003, Pc + Nc * 0.0037
    (Q0a, Q0b), _ = _point_by_point([A, B], [Fc, Fc], src, tgt)
    ha, hb = fit2.height(Q0a, tgt)[0] * mm, fit2.height(Q0b, tgt)[0] * mm
    h0a = fit2.height(A, src)[0] * mm
    err, led = np.abs(ha - h0a), _led(A, src, tgt)
    order = int((hb < ha).sum())
    add(
        "height kept, stacked layers in order",
        np.percentile(err[led], 95) < 0.5
        and order <= 0.02 * len(A)
        and (ha < 0).sum() == 0,
        "height error median %.2f / 95 %% %.2f mm (%d vertices the skin leads; all: %.2f / %.2f), lower layer above upper at %d of %d vertices, inside %d"
        % (np.median(err[led]), np.percentile(err[led], 95), led.sum(), np.median(err), np.percentile(err, 95), order, len(A), (ha < 0).sum()),
    )
    if not led.all():
        # the others hang across the crease: over the sheet there (refit.spanned) not closer than made, and not further off
        # than hanging cloth may lie (fit2.SPAN_LOW)
        off = (fit2.height(Q0a, R.spanned(tgt))[0] * mm - h0a)[~led]
        add(
            "cloth across a closed crease lies on the sheet",
            off.min() > -1 and np.percentile(off, 95) < fit2.SPAN_LOW * mm,
            "%d hanging vertices, height over the sheet against their own: lowest %.2f, median %+.2f, 95 %% %+.2f, highest %+.2f mm (limits -1, 95 %% %+.0f)"
            % (len(off), off.min(), np.median(off), np.percentile(off, 95), off.max(), fit2.SPAN_LOW * mm),
        )
    # 2b. laid across the dips (fit2.drape) it bridges them: no closer than it was, not standing off, in the same order
    (Qa, Qb), info = fit2.fit([A, B], [Fc, Fc], src, tgt)
    hl, hu = fit2.height(Qa, tgt)[0] * mm, fit2.height(Qb, tgt)[0] * mm
    low, off, high = np.percentile(hl - h0a, [2, 50, 95])
    add(
        "laid across the skin's dips: no closer, not off, layers in order",
        low > -1 and off < 2.5 and (hu < hl).sum() <= 0.02 * len(A) and (hl < 0).sum() == 0,
        "against its own height: lowest 2 %% %.2f mm, median %+.2f, highest 5 %% %+.2f; lower layer above upper at %d of %d vertices, inside %d"
        % (low, off, high, (hu < hl).sum(), len(A), (hl < 0).sum()),
    )
    # 2b2. one tear changes no more than the cloth around it (2.3: Pt5 jacket on Angel, one tear at the breastbone and the
    #      top under it came through as far as the shoulders)
    add("one tear is mended and changes no more than the cloth around it", *_one_tear(B, Fc, src, tgt))
    add(
        "second skin (1 mm) stays at its height",
        True,
        "see next line",
    )
    out.pop()
    S = Pc + Nc * 0.001
    (Qs,), _ = fit2.fit([S], [Fc], src, tgt)
    hs = fit2.height(Qs, tgt)[0] * mm
    add(
        "second skin (1 mm) stays at its height",
        np.percentile(hs, 1) > 0.5 and abs(np.median(hs[led]) - 1.0) < 0.2,
        "height over the target: 1 %% %.2f, median %.2f, 99 %% %.2f mm (%d vertices the skin leads; all: median %.2f, 99 %% %.2f)"
        % (np.percentile(hs, 1), *np.percentile(hs[led], [50, 99]), led.sum(), *np.percentile(hs, [50, 99])),
    )

    # 2a. tattoos (2.1: fishnet stocking band streaky on Angel / EVE): V's tattoo / scar layers sit up to 5 mm over the
    #     skin (the game's own at 1 mm); a second skin at 1 mm over the thighs, fit to the surfaces the refit clears
    #     (refit.with_nipples, refit.decal_layer), ends over them, not in them
    tat = sorted(glob.glob(os.path.join(os.path.dirname(R.spec_opts(tgt.split(";")[0])[0]), "decals", "*.glb")))
    if tat:
        subs = [k for n, k in R.surface_uv(src)[2] if n in ("t0_000_pwa_base__full", "t0_000_pma_base__full")]
        thigh = max(subs, key=lambda k: ((_part(src, k)[0][:, 1] > 0.7) & (_part(src, k)[0][:, 1] < 0.9)).sum())
        Pt, Nt, Ft = _part(src, thigh)
        (Qt,), _ = fit2.fit([Pt + Nt * 0.001], [Ft], src, tgt, shown=[R.with_nipples(tgt, None)], ink=R.decal_layer(tgt))
        ht = fit2.height(Qt, ";".join([tgt] + [g + "|extra" for g in tat]))[0] * mm
        add(
            "second skin clears the tattoos",
            np.percentile(ht, 1) > 0.5 and (ht < 0).sum() == 0,
            "thighs at 1 mm, height over skin + %d decal layers: 1 %% %.2f, median %.2f mm, inside %d of %d"
            % (len(tat), np.percentile(ht, 1), np.median(ht), (ht < 0).sum(), len(ht)),
        )

    # 2c. coarse garment (2.1 in game: Maniekk Pt5 pants and the twist top on Lush): a shell 1.5 mm over the thighs
    #     whose triangles are 2-3 cm big (the thigh skin clustered in 2.5 cm cells) has its corners over the skin and
    #     its middles inside the curved body; after the fit no triangle interior may be inside (fit2.face_floors)
    subs = [k for n, k in R.surface_uv(src)[2] if n in ("t0_000_pwa_base__full", "t0_000_pma_base__full")]
    thigh = max(subs, key=lambda k: ((_part(src, k)[0][:, 1] > 0.6) & (_part(src, k)[0][:, 1] < 0.85)).sum())
    Pt, Nt, Ft = _part(src, thigh)
    keep = (Pt[Ft][:, :, 1] > 0.6).all(1) & (Pt[Ft][:, :, 1] < 0.85).all(1)
    _, cl = np.unique(np.floor(Pt / 0.025).astype(np.int64), axis=0, return_inverse=True)
    cl = cl.ravel()
    Fk = cl[Ft[keep]]
    Fk = np.unique(Fk[(Fk[:, 0] != Fk[:, 1]) & (Fk[:, 1] != Fk[:, 2]) & (Fk[:, 0] != Fk[:, 2])], axis=0)
    used, Fk = np.unique(Fk, return_inverse=True)
    Fk = Fk.reshape(-1, 3)
    cnt = np.bincount(cl, minlength=cl.max() + 1)[used]
    C = np.column_stack([np.bincount(cl, Pt[:, d], minlength=cl.max() + 1)[used] / cnt for d in range(3)])
    _, q, n = fit2.height(C, src)[:3]
    C = q + n * 0.0015
    Sb = np.array([(1, 1, 1), (2, 1, 1), (1, 2, 1), (1, 1, 2)], float)
    Sb /= Sb.sum(1, keepdims=True)
    samp = lambda X: np.einsum("sk,fkd->fsd", Sb, X[Fk]).reshape(-1, 3)
    was = fit2.height(samp(C), src)[0] > 0
    (Qk,), _ = fit2.fit([C], [Fk], src, tgt)
    hk = fit2.height(samp(Qk), tgt)[0] * mm
    add(
        "coarse garment: triangle middles clear the skin",
        (hk[was] < 0).sum() == 0,
        "shell 1.5 mm over the thighs, %d triangles of 2.5 cm: middles inside %d of %d (were over the source skin), "
        "lowest %.2f mm" % (len(Fk), (hk[was] < 0).sum(), was.sum(), hk[was].min()),
    )

    # 2b. sliding solve: the garment evens out its own stretch along the skin (a pattern keeps its look)
    def uneven(Q):
        e = lambda X: np.stack([np.linalg.norm(X[Fc[:, a]] - X[Fc[:, b]], axis=1) for a, b in ((0, 1), (1, 2), (2, 0))], 1)
        r = e(Q) / np.maximum(e(A), 1e-9)
        return 100 * (r.max(1) / np.maximum(r.min(1), 1e-9) > 1.3).mean()

    rounds, fit2.SLIDE_ROUNDS = fit2.SLIDE_ROUNDS, 0
    try:
        (Qn,), _ = fit2.fit([A], [Fc], src, tgt)
    finally:
        fit2.SLIDE_ROUNDS = rounds
    u0, u1 = uneven(Qn), uneven(Qa)
    add(
        "garment slides to even out its stretch",
        u1 < 0.8 * u0 + 0.5,
        "triangles stretched unevenly (one edge 1.3x more than another): %.1f %% locked to the skin, %.1f %% after sliding" % (u0, u1),
    )

    # 2c. 'Adjust room at the chest' / 'at the butt' -2 / +2 / +6 mm on two skins (3.0 and 3.7 mm): the zone changes by
    #     that much, nothing moves outside it, the layers keep their order, no triangles turn over, nothing inside
    def room_checks(what, A, B, Pc, Nc, Fc, Qa, Qb, order, tips):
        za = fit2.chest_zone(fit2.height(Qa, tgt)[1], tgt, tips=tips)
        full, out0 = za > 0.999, za == 0
        f0 = _flips(A, Qa, Fc)
        for val in (-2.0, 2.0, 6.0):
            ex = val / mm if tips is None else (0.0, val / mm)
            (Xa, Xb), _ = fit2.fit([A, B], [Fc, Fc], src, tgt, extra=ex)
            hx = fit2.height(Xa, tgt)[0]
            # (cloth that hangs across a closed crease moves by it along the sheet's normal; its height over the skin below
            # changes by less)
            out = ((Xa - Qa) * fit2.height(Qa, R.spanned(tgt))[2]).sum(1)
            rise = np.where(_led(A, src, tgt), hx - fit2.height(Qa, tgt)[0], out)[full] * mm
            outside = np.linalg.norm(Xa - Qa, axis=1)[out0].max() * mm if out0.any() else 0.0
            order2 = int((fit2.height(Xb, tgt)[0] < hx).sum())
            f1 = _flips(A, Xa, Fc)
            add(
                "adjust room at the %s (%+.0f mm)" % (what, val),
                full.sum() > 20
                # the butt is rounder than the chest: a straight lift gains a little less height there (Solo 2.0
                # +6 mm: +5.64 median), 7 % of the value
                and abs(np.median(rise) - val) < (0.3 if tips is None else max(0.3, 0.07 * abs(val)))
                and outside < 0.01
                and order2 <= order + 0.01 * len(A)  # up to 1 %: a skin pressed into a tight cleavage folds there when
                and f1 <= f0 + 0.01 * len(Fc)  # it is lifted 6 mm (Angel: 0.6 %)
                and (hx < 0).sum() == 0,
                "%s zone changes by %+.2f mm median (%d vertices; lowest height there %.2f mm), largest move outside the "
                "zone %.4f mm, lower layer above upper at %d vertices (without: %d), triangles turned %d (without: %d)"
                % (what, np.median(rise), full.sum(), hx[full].min() * mm, outside, order2, order, f1, f0),
            )
        # ... and tighter never means inside: a second skin at 1 mm with -2 mm stops at the hard minimum
        (Xs,), _ = fit2.fit([Pc + Nc * 0.001], [Fc], src, tgt, extra=-0.002 if tips is None else (0.0, -0.002))
        hs2 = fit2.height(Xs, tgt)[0] * mm
        add(
            "tighter stops at the hard minimum" + ("" if tips is None else " (butt)"),
            hs2[full].min() > 0.15 and (hs2 < 0).sum() == 0 and np.median(hs2[full]) < 0.5,
            "second skin at 1 mm with -2 mm: heights in the %s zone min %.2f / median %.2f mm, inside %d"
            % (what, hs2[full].min(), np.median(hs2[full]), (hs2 < 0).sum()),
        )

    if female:
        room_checks("chest", A, B, Pc, Nc, Fc, Qa, Qb, order, None)
    # the butt (both V): the full-body submesh with the most of the butt zone (vanilla female: 3, the hips)
    bt_tips = R.butt_tips(tgt)
    _subs = [k for _, k in R.surface_uv(src)[2] if _ in ("t0_000_pwa_base__full", "t0_000_pma_base__full")]
    bu = max(_subs, key=lambda k: (fit2.chest_zone(_part(src, k)[0], src, tips=R.butt_tips(src)) > 0.999).sum())
    Pu, Nu, Fu = _part(src, bu)
    Au, Bu = Pu + Nu * 0.003, Pu + Nu * 0.0037
    (Qua, Qub), _ = fit2.fit([Au, Bu], [Fu, Fu], src, tgt)
    room_checks("butt", Au, Bu, Pu, Nu, Fu, Qua, Qub, int((fit2.height(Qub, tgt)[0] < fit2.height(Qua, tgt)[0]).sum()), bt_tips)

    if female:
        # 2d. 'Move pasties up / down': two small round patches 1 mm over the breast tips slide 10 mm up / down along
        #     the skin at their own height; a whole chest skin (a top) is left exactly as it is
        tips_s = R.breast_tips(src)
        near = np.linalg.norm(Pc[:, None] - tips_s[None], axis=2).min(1) < 0.025
        fk = Fc[near[Fc].all(1)]
        ids, inv2 = np.unique(fk, return_inverse=True)
        Pp, Fp = Pc[ids] + Nc[ids] * 0.001, inv2.reshape(-1, 3)
        (Q0,), _ = fit2.fit([Pp], [Fp], src, tgt)
        hq0 = fit2.height(Q0, tgt)[0]
        okp, txt = len(Pp) > 6, []
        for val in (10.0, -10.0):
            (Q1,), inf1 = fit2.fit([Pp], [Fp], src, tgt, shift=val / mm)
            hq1 = fit2.height(Q1, tgt)[0]
            for side in (Q0[:, 0] > 0, Q0[:, 0] < 0):
                if not side.any():
                    continue
                mv = Q1[side].mean(0) - Q0[side].mean(0)
                dh = np.abs(hq1 - hq0)[side].max() * mm
                good = abs(np.linalg.norm(mv) * mm - 10.0) < 1.0 and mv[1] * val > 0 and dh < 0.2 and (hq1[side] < 0).sum() == 0
                okp = okp and good and inf1["shifted"]
                txt.append("%+.0f mm: centre moved %.1f mm (up %+.1f), height change max %.2f mm, inside %d" % (val, np.linalg.norm(mv) * mm, mv[1] * mm, dh, (hq1[side] < 0).sum()))
        (Qt,), inft = fit2.fit([A], [Fc], src, tgt, shift=0.010)
        (Qr,), _ = fit2.fit([A], [Fc], src, tgt)
        top = float(np.abs(Qt - Qr).max() * mm)
        add(
            "move pasties up / down",
            okp and top == 0.0 and not inft["shifted"],
            "; ".join(txt[:2] + txt[-1:]) + "; a whole chest skin with the option on: changed by %.4f mm" % top,
        )

    # 3. the body as shown: a skin 4 mm INSIDE the body as authored. Shown by the game (the body was crushed under
    #    it) -> it must come out above the target skin; hidden -> it stays inside
    I = Pc - Nc * 0.004
    hin = fit2.height(I, src)[0]
    deep = hin < -0.002
    (Qv,), _ = fit2.fit([I], [Fc], src, tgt, src_shown=[np.full(len(I), 0.005)])
    (Qh,), _ = fit2.fit([I], [Fc], src, tgt)
    hv, hh = fit2.height(Qv, tgt)[0] * mm, fit2.height(Qh, tgt)[0] * mm
    add(
        "negative height never onto a visible surface; hidden parts stay hidden",
        (hv[deep] > 0.3).mean() > 0.995 and (hh[deep] < 0).mean() > 0.98,
        "shown in game: %.1f %% above the target skin (min %.2f mm); hidden: %.1f %% still inside"
        % (100 * (hv[deep] > 0).mean(), hv[deep].min(), 100 * (hh[deep] < 0).mean()),
    )

    # 3b. cloth on the full body's shin lies a little inside the lower leg the game shows there: it still comes out above
    #     the target's (left behind as "hidden", it sank into Angel's shin: pt5 pants)
    P0, N0, F0 = R.surface(src)[:3]
    legs = R.leg_shapes(src)
    f0 = F0[((P0[:, 1] > 0.15) & (P0[:, 1] < 0.45))[F0].all(1)]  # (above the ankle: fit2.on_foot)
    if legs and len(f0):
        ids, inv0 = np.unique(f0, return_inverse=True)
        C = P0[ids] + N0[ids] * 0.0002
        hl = np.min([fit2.height(C, s)[0] for s in legs], axis=0)
        k = (hl < -0.0006) & (hl > -0.0025)
        (Qc,), _ = fit2.fit([C], [inv0.reshape(-1, 3)], src, tgt)
        hc = np.min([fit2.height(Qc, s)[0] for s in fit2.with_legs([tgt], tgt)], axis=0)[k] * mm
        add(
            "cloth just inside the game's lower leg comes out",
            k.sum() > 0 and hc.min() > 0,
            "%d of %d points inside the target's leg, lowest %.2f mm" % ((hc < 0).sum(), k.sum(), hc.min() if k.any() else 0),
        )

    # 3c. the other way round: cloth 0.7 mm inside the full body's shin, but not inside the lower leg the game shows
    #     there, is seen: it comes out too (pt5 pants: a notch with skin in it)
    if legs and len(f0):
        C = P0[ids] - N0[ids] * 0.0007
        hl = np.min([fit2.height(C, s)[0] for s in legs], axis=0)
        k = (fit2.height(C, src)[0] < -0.0006) & (hl > -0.0009) & (hl < 0.0025)
        (Qc,), _ = fit2.fit([C], [inv0.reshape(-1, 3)], src, tgt)
        hc = np.min([fit2.height(Qc, s)[0] for s in fit2.with_legs([tgt], tgt)], axis=0)[k] * mm
        add(
            "cloth just inside the full body's shin, over the game's leg, comes out",
            k.sum() > 0 and hc.min() > 0,
            "%d of %d points inside the target's leg, lowest %.2f mm" % ((hc < 0).sum(), k.sum(), hc.min() if k.any() else 0),
        )

    # 3d. a ring 1 mm over the ankle stays there: cleared of the flat foot and the high heel's at once, it was pushed off
    #     both (Bai Moqing's anklets: layers swapped, its shoes stretched 3.8x)
    ring = F0[((P0[:, 1] > 0.1) & (P0[:, 1] < 0.17))[F0].all(1)]
    if len(R.leg_shapes(tgt)) > 1 and len(ring):
        ring_i, ring_f = np.unique(ring, return_inverse=True)
        (Qring,), _ = fit2.fit([P0[ring_i] + N0[ring_i] * 0.001], [ring_f.reshape(-1, 3)], src, tgt)
        h_ring = fit2.height(Qring, tgt)[0] * mm
        add(
            "an ankle ring stays at the ankle",
            h_ring.min() > 0 and np.percentile(h_ring, 95) < 2,
            "made 1 mm over the ankle: %.2f to %.2f mm (95 %%: %.2f) over the target's" % (h_ring.min(), h_ring.max(), np.percentile(h_ring, 95)),
        )

    # 4. mesh-aware: a tube hanging from the hips (a skirt) keeps its shape - no pinch where the legs' displacement
    #    differs from the hips'
    Ph = R.surface(src)[0]
    ring = Ph[(Ph[:, 1] > 0.99) & (Ph[:, 1] < 1.01)]
    cx, cz = ring[:, 0].mean(), ring[:, 2].mean()
    rx, rz = (
        np.abs(ring[:, 0] - cx).max() + 0.006,
        np.abs(ring[:, 2] - cz).max() + 0.006,
    )
    n, rows = 64, 24
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ys = np.linspace(1.0, 0.55, rows)
    G = np.array(
        [
            [
                cx + rx * (1 + 0.5 * k / rows) * np.cos(a),
                y,
                cz + rz * (1 + 0.5 * k / rows) * np.sin(a),
            ]
            for k, y in enumerate(ys)
            for a in t
        ]
    )
    Fg = np.array(
        [
            tri
            for k in range(rows - 1)
            for i in range(n)
            for tri in (
                (k * n + i, k * n + (i + 1) % n, (k + 1) * n + i),
                (k * n + (i + 1) % n, (k + 1) * n + (i + 1) % n, (k + 1) * n + i),
            )
        ]
    )
    (Qg,), _ = fit2.fit([G], [Fg], src, tgt)
    st, flg = _stretch(G, Qg, Fg), _flips(G, Qg, Fg)
    hem0, hem1 = G[-n:], Qg[-n:]
    w = lambda X: np.ptp(X[:, 0]) * np.ptp(X[:, 2])
    add(
        "loose parts keep their shape (hanging tube)",
        st < 1.6 and flg == 0 and 0.85 < w(hem1) / w(hem0) < 1.3,
        "worst edge stretch %.2fx, triangles turned %d, hem outline %.0f %% of the original"
        % (st, flg, 100 * w(hem1) / w(hem0)),
    )

    # 5. rigid parts: a small stiff piece (same skin weights everywhere) on the chest keeps every distance
    tip = R.breast_tips(src)[0]
    q, nn = (
        R.skin_height(tip[None], src)[1][0],
        R.skin_height(tip[None] + [0, 0, -0.01], src)[2][0],
    )
    cube = (
        np.array(
            [[x, y, z] for x in (0, 0.012) for y in (0, 0.012) for z in (0, 0.004)]
        )
        + q
        + nn * 0.004
        + [0.02, 0.02, 0]
    )
    Fq = np.array(
        [
            [0, 1, 3],
            [0, 3, 2],
            [4, 5, 7],
            [4, 7, 6],
            [0, 1, 5],
            [0, 5, 4],
            [2, 3, 7],
            [2, 7, 6],
            [0, 2, 6],
            [0, 6, 4],
            [1, 3, 7],
            [1, 7, 5],
        ]
    )
    sig = np.tile([3.0, 0, 0, 0, 1.0, 0, 0, 0], (8, 1))
    (Qc,), inf = fit2.fit([cube], [Fq], src, tgt, sig=[sig])
    d0 = np.linalg.norm(cube[:, None] - cube[None], axis=2)
    d1 = np.linalg.norm(Qc[:, None] - Qc[None], axis=2)
    add(
        "rigid parts stay rigid",
        inf["rigid"] == 1 and np.abs(d1 - d0).max() < 1e-5,
        "%d rigid part, largest change of a distance inside it %.4f mm"
        % (inf["rigid"], np.abs(d1 - d0).max() * mm),
    )

    # 6. normals: the rotation given for each vertex turns the old surface normal onto the new one
    rot = info["rot"][0]

    def vnorm(X):
        fn = np.cross(X[Fc[:, 1]] - X[Fc[:, 0]], X[Fc[:, 2]] - X[Fc[:, 0]])
        vn = np.zeros_like(X)
        for k in range(3):
            np.add.at(vn, Fc[:, k], fn)
        return vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-20)

    n0, n1 = vnorm(A), vnorm(Qa)
    ang = lambda a, b: np.degrees(np.arccos(np.clip((a * b).sum(1), -1, 1)))
    before, after = ang(n0, n1), ang(np.einsum("nij,nj->ni", rot, n0), n1)
    add(
        "normals turn with the surface",
        np.median(after) < 2.0
        and np.percentile(after, 95) < 0.5 * max(np.percentile(before, 95), 1e-6) + 3,
        "normal error without turning: median %.1f / 95 %% %.1f deg; with: median %.1f / 95 %% %.1f deg"
        % (
            np.median(before),
            np.percentile(before, 95),
            np.median(after),
            np.percentile(after, 95),
        ),
    )

    # 7. the rim of the body shape (neck): a point above it counts as above the skin, not inside
    top = P[P[:, 1] > P[:, 1].max() - 0.002].mean(0) + [0, 0.03, 0]
    h, _, _, rim = fit2.height(top[None], src)
    add(
        "open rim of the body (neck)",
        h[0] > 0 and rim[0],
        "height %.1f mm, on the rim: %s" % (h[0] * mm, bool(rim[0])),
    )

    # ---- checks that fail when one part of the engine is taken out (each was proven with that part removed) ----
    crushed = R.gs_spec(tgt)  # the target as it shows crushed: Angel's bare chest, up to 1 cm over the normal one
    two = [tgt, crushed]

    # 9. the correspondence itself: the same spot of the body carries the same bone weights (one skeleton for all
    #    bodies). Fails for a nearest-point mapping (chest: 0.2 instead of 0.02).
    try:
        na, Ja, Wa, _ = R.body_skin(src)
        nb, Jb, Wb, _ = R.body_skin(tgt)
        names = sorted(set(na) | set(nb))

        def dense(nm, J, W):
            col = np.array([names.index(x) for x in nm])
            D = np.zeros((len(J), len(names)))
            np.add.at(D, (np.repeat(np.arange(len(J)), J.shape[1]), col[J].ravel()), W.ravel())
            return D

        Wsrc, Wtgt = dense(na, Ja, Wa), dense(nb, Jb, Wb)
        chest = (P[:, 1] > 1.22) & (P[:, 1] < 1.45) & (P[:, 2] < 0) & (np.abs(P[:, 0]) < 0.2)
        fv, bn = R.skin_height(Tm[chest], tgt, faces=True)[3:]
        mis = np.abs((bn[..., None] * Wtgt[fv]).sum(1) - Wsrc[chest]).sum(1).mean()
        # bone weights stand in for 'the same spot of the body'; that only holds where the body's author weighted it
        # like the game. Measured where the matching is easy (belly, back, thighs): above the limit there, the weights
        # differ everywhere and can't judge the chest (Lush, Ishtar, Elegy: bodies.json 'weights_differ') -> informational
        ref = ((P[:, 1] > 1.0) & (P[:, 1] < 1.18) & (P[:, 2] < 0) & (np.abs(P[:, 0]) < 0.12)) | (
            (P[:, 1] > 1.1) & (P[:, 1] < 1.4) & (P[:, 2] > 0.03) & (np.abs(P[:, 0]) < 0.15)) | ((P[:, 1] > 0.6) & (P[:, 1] < 0.85))
        fr, br = R.skin_height(Tm[ref], tgt, faces=True)[3:]
        floor = np.abs((br[..., None] * Wtgt[fr]).sum(1) - Wsrc[ref]).sum(1).mean()
        own = bool(R.body_opt(tgt, "weights_differ")) and floor > 0.08  # bodies.json switch, and measured
        add(
            "correspondence keeps the bone weights (chest)",
            mis < 0.08 * room or own,
            "mean difference of the bone weights between a chest vertex and the point it is sent to: %.3f (0 = same, 2 = "
            "nothing in common)" % mis
            + ("; informational: the body's own weighting differs everywhere (belly / back / thighs %.3f)" % floor if own else ""),
        )
    except (KeyError, IndexError, ValueError) as e:
        add("correspondence keeps the bone weights (chest)", False, "no skin weights in the body shapes: %r" % e)

    # 9b. left stays left: where both body halves share their UVs (toes, fingers on the dense bodies) the nearer half
    #     must win; no vertex away from the middle may be sent to the other side
    side = np.abs(P[:, 0]) > 0.03
    swapped = int((side & (np.sign(Tm[:, 0]) != np.sign(P[:, 0])) & (np.abs(Tm[:, 0]) > 0.03)).sum())
    add("correspondence keeps left and right", swapped == 0, "body vertices sent to the other side: %d of %d" % (swapped, int(side.sum())))

    if female:
        # 10. a garment bridging the cleavage: a band from breast to breast, 4 mm over the breasts and straight across the
        #     gap. Its carried points cross between the breasts; the valley rule, the mesh-aware solve and the unfold pass
        #     keep it from folding.
        front = (P[:, 1] > 1.15) & (P[:, 1] < 1.5) & (P[:, 2] < 0) & (np.abs(P[:, 0]) < 0.18)
        tree = cKDTree(P[front][:, :2])
        tx = float(np.abs(tips_s[:, 0]).mean())
        ty = float(tips_s[:, 1].mean())

        def band(gap, half, ruffle=0.0, nx=49, down=0.0):
            """A band from breast to breast: `gap` m over the breasts, straight across between them, `half` m up and
            `half + down` m down from the tips, with ruffles `ruffle` m high."""
            xs = np.linspace(-tx - 0.03, tx + 0.03, nx)
            ys = np.linspace(ty - half - down, ty + half, int(round((2 * half + down) / 0.0045)) + 1)
            zs = np.array([[P[front][tree.query([x, y])[1], 2] for x in xs] for y in ys])
            for r in range(len(ys)):  # across the gap: the straight line between the two breasts' most forward points
                il, ir = np.argmin(zs[r, : nx // 2]), nx // 2 + np.argmin(zs[r, nx // 2 :])
                zs[r, il : ir + 1] = np.linspace(zs[r, il], zs[r, ir], ir - il + 1)
            B_ = np.array(
                [[x, y, zs[r, c] - gap - ruffle * 0.5 * (1 + np.sin(x * 520) * np.sin(y * 520))] for r, y in enumerate(ys) for c, x in enumerate(xs)]
            )
            F_ = np.array(
                [t for r in range(len(ys) - 1) for c in range(nx - 1) for t in ((r * nx + c, r * nx + c + 1, (r + 1) * nx + c), (r * nx + c + 1, (r + 1) * nx + c + 1, (r + 1) * nx + c))]
            )
            return B_, F_

        Bd, Fb = band(0.004, 0.035)
        (Qbd,), _ = fit2.fit([Bd], [Fb], src, tgt)
        fb, sb = _flips(Bd, Qbd, Fb), _stretch(Bd, Qbd, Fb)
        add(
            "band across the cleavage does not fold",
            fb == 0 and sb < 2.5 * room,
            "triangles turned %d of %d, worst edge stretch %.2fx, lowest height %.2f mm"
            % (fb, len(Fb), sb, fit2.height(Qbd, tgt)[0].min() * mm),
        )

        # 10b. the same band wider and with ruffles 4 mm high: carried point by point (no solve on the mesh) its
        #      ruffles fold
        Br, Fr = band(0.002, 0.06, 0.004)
        (Qbr,), _ = fit2.fit([Br], [Fr], src, tgt)
        fr = _flips(Br, Qbr, Fr)
        add(
            "ruffled band across the cleavage (mesh-aware solve)",
            fr <= 6,
            "triangles turned %d of %d, worst edge stretch %.2fx" % (fr, len(Fr), _stretch(Br, Qbr, Fr)),
        )
        # 10c. a fine band that also reaches under the bust (the crease): the unfold pass and the valley rule keep the
        #      turned triangles low
        Bu, Fu = band(0.003, 0.035, 0.0, 97, 0.07)
        for name, fit, most in (
            ("fine band down to under the bust (unfold, valley rule)", _point_by_point, 0.013),
            ("fine band down to under the bust, with the cloth laid across", fit2.fit, 0.018),  # (Angel 0.017)
        ):
            fu = _flips(Bu, fit([Bu], [Fu], src, tgt)[0][0], Fu)
            add(name, fu <= most * len(Fu), "triangles turned %d of %d (limit %d)" % (fu, len(Fu), int(most * len(Fu))))

    # 11. gathered cloth in two layers: ruffles 2 cm wide and 3 mm high, a second layer 1 mm above the first
    ruf = 0.003 + 0.0015 * (1 + np.sin(Pc[:, 0] * 314) * np.sin(Pc[:, 1] * 314))
    G1, G2 = Pc + Nc * ruf[:, None], Pc + Nc * (ruf + 0.001)[:, None]
    (Q1g, Q2g), _ = fit2.fit([G1, G2], [Fc, Fc], src, tgt)
    fg = _flips(G1, Q1g, Fc) + _flips(G2, Q2g, Fc)
    og = int((fit2.height(Q2g, tgt)[0] < fit2.height(Q1g, tgt)[0]).sum())
    add(
        "gathered cloth in two layers",
        fg <= 0.02 * len(Fc) and og <= 0.02 * len(G1) and (fit2.height(Q1g, tgt)[0] < 0).sum() == 0,
        "triangles turned %d of %d, lower layer above upper at %d of %d vertices, inside %d"
        % (fg, 2 * len(Fc), og, len(G1), (fit2.height(Q1g, tgt)[0] < 0).sum()),
    )

    # 12. two shown shapes (the normal chest and the crushed one): a 1 mm skin must end above both, to the last vertex
    (Qw,), _ = fit2.fit([S], [Fc], src, tgt, shown=two)
    lows = [fit2.height(Qw, sh)[0] * mm for sh in two]
    add(
        "every vertex above every shown shape",
        all(h.min() > 0.5 for h in lows),
        "1 mm skin with two shapes shown: lowest height %.2f mm over the normal body, %.2f mm over the crushed one"
        % (lows[0].min(), lows[1].min()),
    )

    if female:
        # 13. a rigid part that must be lifted (a stiff block 0.5 mm over the lower breast, where the crushed chest is
        #     higher): it is lifted as a whole, not vertex by vertex
        low = R.skin_height((tips_s[0] + [0, -0.04, 0.0])[None], src)
        qb, nb_ = low[1][0], low[2][0]
        blk = np.array([[x, y, z] for x in (0, 0.012) for y in (0, 0.012) for z in (0, 0.004)])
        ex, ey = np.cross(nb_, [0, 1.0, 0]), None
        ex /= np.linalg.norm(ex)
        ey = np.cross(nb_, ex)
        Bk = qb + nb_ * 0.0005 + blk[:, [0]] * ex + blk[:, [1]] * ey + blk[:, [2]] * nb_
        (Qk,), infk = fit2.fit([Bk], [Fq], src, tgt, shown=two, sig=[sig])
        dk0 = np.linalg.norm(Bk[:, None] - Bk[None], axis=2)
        dk1 = np.linalg.norm(Qk[:, None] - Qk[None], axis=2)
        add(
            "a rigid part is lifted as a whole",
            infk["rigid"] == 1 and np.abs(dk1 - dk0).max() < 1e-5,
            "%d rigid part, largest change of a distance inside it %.4f mm, lowest height over the crushed body %.2f mm"
            % (infk["rigid"], np.abs(dk1 - dk0).max() * mm, fit2.height(Qk, crushed)[0].min() * mm),
        )

        # 13c. a tiny loose stud there (4 mm ball, on the soft skin: not a rigid part) is lifted as one too
        a, b = np.meshgrid(np.linspace(0, np.pi, 6), np.linspace(0, 2 * np.pi, 10, endpoint=False), indexing="ij")
        ball = np.stack([np.sin(a) * np.cos(b), np.sin(a) * np.sin(b), np.cos(a)], -1).reshape(-1, 3)
        St = qb + nb_ * 0.0025 + 0.002 * (ball[:, [0]] * ex + ball[:, [1]] * ey + ball[:, [2]] * nb_)
        i = np.arange(50)
        j = i - i % 10 + (i + 1) % 10
        Fs = np.vstack([np.stack([i, j, i + 10], 1), np.stack([j, j + 10, i + 10], 1)])
        Qst = fit2.fit([St], [Fs], src, tgt, shown=two)[0][0]
        d0, d1 = (np.linalg.norm(P[:, None] - P[None], axis=2) for P in (St, Qst))
        add(
            "a tiny loose stud is lifted as a whole",
            np.abs(d1 - d0).max() < 0.0005,
            "4 mm stud, largest change of a distance inside it %.2f mm, lowest height over the crushed body %.2f mm"
            % (np.abs(d1 - d0).max() * mm, fit2.height(Qst, crushed)[0].min() * mm),
        )

        # ... and a barbell (two such balls 14 mm apart, the bar a part of its own) stays one piece
        t = np.linspace(-0.007, 0.007, 9)
        r = np.linspace(0, 2 * np.pi, 8, endpoint=False)
        bar = np.array([[u, 0.0008 * np.cos(v), 0.0008 * np.sin(v)] for u in t for v in r])
        i = np.arange(64)
        j = i - i % 8 + (i + 1) % 8
        Fb = np.vstack([np.stack([i, j, i + 8], 1), np.stack([j, j + 8, i + 8], 1)])
        Bb = np.vstack([ball * 0.002 + [-0.007, 0, 0], ball * 0.002 + [0.007, 0, 0], bar])
        Bb = qb + nb_ * 0.0025 + Bb[:, [0]] * ex + Bb[:, [1]] * ey + Bb[:, [2]] * nb_
        Qbb = fit2.fit([Bb], [np.vstack([Fs, Fs + len(ball), Fb + 2 * len(ball)])], src, tgt, shown=two)[0][0]
        l0, l1 = (np.linalg.norm(P[:, None] - P[None], axis=2).max() * mm for P in (Bb, Qbb))
        add("a barbell of three pieces keeps its length", abs(l1 - l0) < 1, "%.1f mm, made with %.1f" % (l1, l0))

        # ... and one that its author sank halfway into the skin stays as deep (it stood 3 mm too far out)
        Bs = Bb - nb_ * 0.0025
        Qs_ = fit2.fit([Bs], [np.vstack([Fs, Fs + len(ball), Fb + 2 * len(ball)])], src, tgt)[0][0]
        l0, l1 = (np.linalg.norm(P[:, None] - P[None], axis=2).max() * mm for P in (Bs, Qs_))
        h0_, h1_ = fit2.height(Bs, src)[0].mean() * mm, fit2.height(Qs_, tgt)[0].mean() * mm
        add(
            "a barbell sunk into the skin stays as deep",
            abs(l1 - l0) < 1 and abs(h1_ - h0_) < 1.25,  # ebb +1.4, eve +2.1 before; the bodies' curve alone gives eve 1.1
            "mean height %.1f mm, made with %.1f; length %.1f mm, made with %.1f" % (h1_, h0_, l1, l0),
        )

    # 14. the squashed (GarmentSupport) shape comes out of the rest shape's fit: a skin at 3 mm that its author
    #     squashes by up to 2.5 mm. The squashed shape may not fold against the rest shape, may not end inside the
    #     crushed body, and keeps most of the squash.
    dA = -Nc * (0.00125 * (1 + np.sin(Pc[:, 1] * 60)))[:, None]
    (Qr,), infs = fit2.fit([A], [Fc], src, tgt, deltas=[dA])
    Qs = infs["squashed"][0]
    f_o, f_n = _flips(A, A + dA, Fc), _flips(Qr, Qs, Fc)
    kept = np.median(np.linalg.norm(Qs - Qr, axis=1)) / np.median(np.linalg.norm(dA, axis=1))
    # the body as the game shows it under a garment with an outer layer over it, defined here on its own (not taken
    # from the engine): the key where it is a shrink; else the normal body and the normal body + a share of the key
    sq_shapes = [R.crushed_spec(tgt)]
    if sq_shapes[0] == tgt:
        sq_shapes.append(";".join(q if R.spec_opts(q)[2] else q + "|gs=%g" % R.SQUASH_KEY_SHARE for q in tgt.split(";")))
    ins = int(sum((fit2.height(Qs, sh)[0] < -0.0001).sum() for sh in sq_shapes))
    add(
        "squashed shape made with the rest shape",
        f_n <= f_o + 0.002 * len(Fc) and ins == 0 and kept > 0.4,
        "triangles turned between rest and squashed %d (author's: %d), squashed shape inside the shown body %d, "
        "median squash %.0f %% of the author's" % (f_n, f_o, ins, 100 * kept),
    )

    # 14c. the squashed shape clears EVERY body shape the game may show under an outer layer (Angel: the normal chest
    #      and the normal chest + SQUASH_KEY_SHARE of its key). Fit to the normal chest alone, skin showed through the
    #      top under the breast in game (TYO-06 with garment-support data, 2026-11).
    low = [fit2.height(Qs, sh)[0].min() * mm for sh in sq_shapes]
    add(
        "squashed shape clears every shown body",
        min(low) > 0.15,
        "%d shown shape(s), lowest height of the squashed shape over them %s mm"
        % (len(sq_shapes), " / ".join("%.2f" % x for x in low)),
    )

    # 14d. ... and is not lifted over a chest that is not shown: over the normal body it rises above the rest shape
    #      only as far as one of the shown shapes needs (2.0 fit it to Angel's full key = the bare chest, up to 1 cm
    #      higher at the lower-outer breast: the top came through a jacket in game).
    (Q0r,), inf0 = _point_by_point([A], [Fc], src, tgt, deltas=[dA])
    for name, Qr_, Qs_, most in (
        ("squashed shape not lifted over a chest that is not shown", Q0r, inf0["squashed"][0], 0.001),  # 1 mm: the squash solve itself (2.0's full-key fit: 6 mm)
        ("squashed shape not lifted ..., with the cloth laid across", Qr, Qs, 0.0025),  # (ebbp 2.2 at 12 of 1011 vertices, in the crease)
    ):
        hr, hs = fit2.height(Qr_, tgt)[0], fit2.height(Qs_, tgt)[0]
        need = np.max([np.maximum(0.003 - fit2.height(Qr_, sh)[0], 0) for sh in sq_shapes], axis=0)
        # the engine spreads a lift over the neighbours (SQ_SPREAD): a vertex may rise as far as one within 15 mm needs
        nb = cKDTree(Qr_).query_ball_point(Qr_, 0.015)
        need = np.array([need[i].max() for i in nb])
        over = (hs - hr) - need
        add(
            name,
            over.max() < most,
            "largest rise over the normal body beyond what a shown shape needs %.2f mm (limit %.1f; %d vertices > 1 mm)"
            % (over.max() * mm, most * mm, int((over > 0.001).sum())),
        )

    # 15. a soft garment hanging on ONE bone (the same skin weights everywhere) is not a rigid part: it takes the
    #     shape of the new chest
    one = np.tile([3.0, 0, 0, 0, 1.0, 0, 0, 0], (len(A), 1))
    (Qo,), info1 = _point_by_point([A], [Fc], src, tgt, sig=[one])  # (its height, as in 2)
    ho = fit2.height(Qo, tgt)[0] * mm
    add(
        "a soft garment on one bone is not rigid",
        info1["rigid"] == 0 and (ho < 0).sum() == 0 and np.percentile(np.abs(ho - h0a)[led], 95) < 0.5,
        "%d rigid part(s), inside %d of %d, height error 95 %% %.2f mm (%d vertices the skin leads; all: %.2f)"
        % (info1["rigid"], (ho < 0).sum(), len(A), np.percentile(np.abs(ho - h0a)[led], 95), led.sum(), np.percentile(np.abs(ho - h0a), 95)),
    )

    if female:
        # 16. pasties moved 30 mm down with two shapes shown: above both at the new place
        (Qm,), infm = fit2.fit([Pp], [Fp], src, tgt, shown=two, shift=-0.030)
        lowm = [fit2.height(Qm, sh)[0].min() * mm for sh in two]
        add(
            "moved pasties clear every shown shape",
            infm["shifted"] and min(lowm) > 0.15,
            "moved 30 mm down: lowest height %.2f mm over the normal body, %.2f mm over the crushed one" % tuple(lowm),
        )

    # 17. a strap fastened to a hard part (a backpack's buckle): the strap's vertices touching the hard part move with
    #     it, not with the skin (the hard part is refit on its own and hardly moves: Zenitex backpack on EVE, the side
    #     straps left the pack's buckles 7 mm in the air); the hold fades along the strap, which stays outside the body
    (Q1,), _ = fit2.fit([A], [Fc], src, tgt)
    end = A[:, 0] > np.percentile(A[:, 0], 97)
    Da = (Q1[end] - A[end]) + Nc[end] * 0.008  # the hard part ended 8 mm further out than the strap's own fit
    (Qh,), infh = fit2.fit([A], [Fc], src, tgt, anchor=(A[end], Da))
    miss = np.linalg.norm(Qh[end] - (A[end] + Da), axis=1).max() * mm
    free = np.linalg.norm(Q1[end] - (A[end] + Da), axis=1).min() * mm
    far = np.linalg.norm(A - A[end].mean(0), axis=1) > 0.15
    drift = np.percentile(np.linalg.norm(Qh[far] - Q1[far], axis=1), 95) * mm
    insh = int((fit2.height(Qh, tgt)[0] < 0).sum())
    add(
        "a strap stays on the hard part it is fastened to",
        infh.get("attached", 0) >= 0.9 * end.sum() and miss < 1.0 and free > 7.0 and drift < 1.0 and insh == 0,
        "held %d of %d vertices, off the hard part %.2f mm (without the hold %.1f mm), 15 cm away moved %.2f mm (95 %%), "
        "inside %d" % (infh.get("attached", 0), int(end.sum()), miss, free, drift, insh),
    )

    # 18. a buckle joining the two halves of a chest strap (a separate small piece 1 mm over them): the fit took the
    #     halves 12 mm forward (they follow the breasts) and left the buckle behind (the smooth body field;
    #     Zenitex backpack on EVE: buckle and strap ends 16 mm apart, a gap opening on both sides in game). fit2.follow
    #     puts the buckle back onto both halves; a piece far from the skin or barely moved is left alone
    def grid(x0, x1, z, n=9):
        xs, ys = np.linspace(x0, x1, n), np.linspace(-0.01, 0.01, 5)
        P = np.array([[x, y, z] for y in ys for x in xs])
        F = [[r * n + c, r * n + c + 1, (r + 1) * n + c] for r in range(4) for c in range(n - 1)]
        F += [[r * n + c + 1, (r + 1) * n + c + 1, (r + 1) * n + c] for r in range(4) for c in range(n - 1)]
        return P, np.array(F)

    PL, FL = grid(-0.12, 0.0, 0.0, 49)
    PR, FR = grid(0.0005, 0.1205, 0.0, 49)
    PK, FK = grid(-0.0195, 0.0205, 0.001, 17)
    X = np.vstack([PL, PR, PK])
    F18 = np.vstack([FL, FR + len(PL), FK + len(PL) + len(PR)])
    E18 = np.unique(np.sort(np.vstack([F18[:, [0, 1]], F18[:, [1, 2]], F18[:, [2, 0]]]), 1), axis=0)
    Y = X.copy()
    Y[: len(PL) + len(PR), 2] += 0.012  # the halves came 12 mm forward with the bigger breasts, the buckle did not
    kb = np.arange(len(PL) + len(PR), len(X))

    def gap(Z):
        from scipy.spatial import cKDTree

        d, j_ = cKDTree(X[: len(PL) + len(PR)]).query(X[kb])
        m = d < 0.002
        return np.linalg.norm((Z[kb[m]] - Z[j_[m]]) - (X[kb[m]] - X[j_[m]]), axis=1).max() * mm

    near = lambda Z: np.full(len(Z), 0.010)  # 10 mm over the skin
    Y1 = Y.copy()
    n1 = fit2.follow(X, Y1, E18, F18, hfun=near)
    Y2 = Y.copy()
    n2 = fit2.follow(X, Y2, E18, F18, hfun=lambda Z: np.full(len(Z), 0.030))  # 30 mm out: left alone
    add(
        "a buckle stays on its strap",
        n1 > 0 and gap(Y1) < 0.5 * gap(Y) and n2 == 0 and np.abs(Y2 - Y).max() == 0,
        "buckle off the strap halves %.1f mm, after follow %.1f mm (%d vertices moved); 30 mm out: %d moved"
        % (gap(Y), gap(Y1), n1, n2),
    )

    # 8. fit report
    r = fit2.report([A, B], [Qa, Qb], [Fc, Fc], info["h0"], [tgt])
    add(
        "fit report",
        r["inside"] == 0
        and r["order"] <= 0.02 * len(A)
        and r["flips"] < 0.01 * len(Fc),
        fit2.report_text(dict(r, rigid=0)),
    )
    # 9. the character creator's tattoo layers are decals: a skin-tight suit (2.5 mm over the source skin, 1.5 mm over the
    # base game's layer) keeps that gap over the target's own layer (Hyst EBB's floats up to 3.5 mm over its calves)
    ink = R.decal_layer(tgt)
    if ink:
        Pb, Nb, Fb, _ = R.surface(fit2.base(src))
        _, pb, kb = R.surface_uv(fit2.base(src))
        body = [i for i, (n, _) in enumerate(kb) if n in ("t0_000_pwa_base__full", "t0_000_pma_base__full")]
        fb = Fb[np.isin(pb[Fb[:, 0]], body)]
        ids, inv = np.unique(fb, return_inverse=True)
        S, Fs = Pb[ids] + Nb[ids] * 0.0025, inv.reshape(-1, 3)
        (Qi,), _ = fit2.fit([S], [Fs], src, tgt, ink=ink)
        hi, qi = fit2.height(Qi, ink)[:2]
        on = (fit2.height(qi, fit2.base(tgt))[0] <= fit2.INK_FAR) & (np.abs(hi) < 0.02)
        h0i = fit2.height(S, fit2.base(src))[0] - fit2.TATTOO
        low = on & (hi < np.minimum(h0i, fit2.INK_GAP) - 0.0002)
        add(
            "tattoo layer (decal) stays covered",
            low.sum() <= 0.002 * on.sum(),
            "suit 2.5 mm over the skin: %d of %d vertices over the target's tattoo layer closer than over the base "
            "game's (- 0.2 mm), lowest %.2f mm over it" % (low.sum(), on.sum(), hi[on].min() * mm if on.any() else 0.0),
        )
        # ... and a small loose piece on the skin (a buckle, a heart: domes 3 cm wide, 1 - 7 mm over it) keeps its shape:
        # lifted vertex by vertex, the hearts of Heavy Hearts' harness crumpled
        front = np.nonzero((S[:, 1] > 0.7) & (S[:, 1] < 1.35) & (fit2.height(S, ink)[0] < 0.004))[0]
        rad, ang = [g.ravel() for g in np.meshgrid(np.arange(0, 9) / 8.0, np.arange(24) * np.pi / 12, indexing="ij")]
        g = np.arange(8 * 24).reshape(8, 24)
        quad = np.stack([g, np.roll(g, -1, 1), np.roll(g, -1, 1) + 24, g + 24], -1).reshape(-1, 4)
        half = np.vstack([quad[:, [0, 1, 2]], quad[:, [0, 2, 3]]])
        Pp, Fp = [], []
        for c in front[:: max(1, len(front) // 12)]:
            up = Nb[ids][c]
            t1 = np.cross(up, [0.0, 0.0, 1.0] if abs(up[2]) < 0.9 else [1.0, 0.0, 0.0])
            t1 /= np.linalg.norm(t1)
            flat = Pb[ids][c] + 0.015 * rad[:, None] * (np.cos(ang)[:, None] * t1 + np.sin(ang)[:, None] * np.cross(up, t1))
            for h, f in ((np.full(len(rad), 0.001), half[:, ::-1]), (0.001 + 0.006 * np.sqrt(1 - rad**2), half)):
                Fp.append(f + sum(map(len, Pp)))
                Pp.append(flat + up * h[:, None])
        Pp, Fp = np.vstack(Pp), np.vstack(Fp)
        (Q0,), _ = fit2.fit([Pp], [Fp], src, tgt)
        (Q1,), _ = fit2.fit([Pp], [Fp], src, tgt, ink=ink)
        e = np.concatenate([Fp[:, [0, 1]], Fp[:, [1, 2]]])
        l0, l1 = (np.linalg.norm(Q[e[:, 0]] - Q[e[:, 1]], axis=1) for Q in (Q0, Q1))
        off = np.abs(l1 / np.maximum(l0, 1e-9) - 1)[l0 > 1e-3]
        add(
            "a small loose piece keeps its shape over the tattoo layer",
            np.linalg.norm(Q1 - Q0, axis=1).max() > 0.0005 and off.max() < 0.1,
            "%d vertices lifted up to %.1f mm, edge lengths off by up to %.0f %%" % (len(Pp), np.linalg.norm(Q1 - Q0, axis=1).max() * mm, 100 * off.max()),
        )
        # ... and two layers half a millimetre apart rise together: the order of a seam's two sides (2 mm mesh, the upper one
        # shifted by half a mesh) stays, wherever the layer ends or its height changes under them. On patches all over the
        # target's own skin (not around the fitted suit's vertices: those move with every change of the fit, and each version
        # was judged on other patches), as two parts of a garment, with their triangles, as a refit lifts them. The limit holds
        # for every single patch: over all of them together one torn seam is lost. Out of order = a vertex of the lower
        # one on the outer side of the four upper ones around it, not by their heights over the skin: in the groove of the
        # spine those belong to its two sides (Angel: 110 places of a patch by height, 1 by the layers themselves). Places
        # less than half that far apart before the lift don't count: in the crotch the patch folds over itself and is out of
        # order from the start (EBB: 7304 of the 7600 places found by height on 274 patches were so before the lift)
        gx, gy = [g.ravel() for g in np.meshgrid(np.arange(-20, 21) * 0.002, np.arange(-20, 21) * 0.002, indexing="ij")]
        g = np.arange(len(gx)).reshape(41, 41)
        quad = np.stack([g[:-1, :-1], g[1:, :-1], g[1:, 1:], g[:-1, 1:]], -1).reshape(-1, 4)
        half = np.vstack([quad[:, [0, 1, 2]], quad[:, [0, 2, 3]]])
        Fl, part = np.vstack([half, half + len(gx)]), np.repeat([0, 1], len(gx))
        mid, cell = g[1:, 1:].ravel(), quad + len(gx)
        Al = fit2.laplacian(2 * len(gx), np.unique(np.sort(np.vstack([Fl[:, [0, 1]], Fl[:, [1, 2]], Fl[:, [2, 0]]]), axis=1), axis=0))[1]
        bt = fit2.base(tgt)
        Pt = R.surface(bt)[0]
        Pt = Pt[(Pt[:, 1] > 0.9) & (Pt[:, 1] < 1.4)]
        for first in range(3):
            swaps, seen = [], []
            for c in Pt[first * len(Pt) // 105 :: len(Pt) // 35]:
                q, n = (v[0] for v in fit2.height(c[None], bt)[1:3])
                t1 = fit2._unit(np.cross(n, [0.0, 1.0, 0.0]))
                Ys = []
                for h, off in ((0.0020, 0.0), (0.0025, 0.001)):
                    _, qs, ns, _ = fit2.height(q + (gx + off)[:, None] * t1 + (gy + off)[:, None] * np.cross(n, t1) + 0.002 * n, bt)
                    Ys.append(qs + ns * h)
                Y = np.vstack(Ys)
                over = lambda C: ((Y[mid] - C.mean(1)) * fit2._unit(np.cross(C[:, 2] - C[:, 0], C[:, 3] - C[:, 1]))).sum(1)
                m = over(Y[cell]) < -0.00025
                fit2.ink_lift(Y, Al, ink, bt, np.repeat([0.0010, 0.0011], len(gx)), np.ones(len(Y), bool), lab=part, Fw=Fl)
                seen.append(m.mean())
                swaps.append(((over(Y[cell]) > 0) & m).sum() / max(1, m.sum()))
            add(
                "two layers keep their order over the tattoo layer (patches %d)" % (first + 1),
                max(swaps) <= 0.004 and np.mean(seen) > 0.5,
                "0.5 mm apart, %d patches: the lower one passes the upper one at %.2f %% of the places of the worst patch, too many on %d patches; "
                "%.0f %% of all places count" % (len(swaps), 100 * max(swaps), sum(x > 0.004 for x in swaps), 100 * np.mean(seen)),
            )
        # ... and however often one fit lifts (clear, unfold, follow, attach), no vertex rises more than INK_MOVE in all
        Y, rise = Qi.copy(), np.zeros_like(Qi)
        for _ in range(2):
            fit2.ink_lift(Y, None, ink, fit2.base(tgt), np.full(len(Y), 0.02), np.ones(len(Y), bool), True, rise=rise)
        up = np.linalg.norm(Y - Qi, axis=1).max()
        add("lifts over the tattoo layer add up to at most INK_MOVE", 0.5 * fit2.INK_MOVE < up <= fit2.INK_MOVE + 1e-6, "%.2f mm in two lifts" % (up * mm))
    return out
