"""Self-test of the fit 2.0 geometry: one measurable check per fix, on garments made from the body shapes themselves
(no outfit and no WolvenKit needed). run(src cage, tgt cage) -> [(check, passed, numbers)]."""

import numpy as np

import fit2
import refit as R


def _part(spec, sub):
    """(positions, normals, triangles) of submesh `sub` of the full-body mesh of body spec."""
    P, N, F, _ = R.surface(spec)
    _, part, keys = R.surface_uv(spec)
    k = keys.index(("t0_000_pwa_base__full", sub))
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


def _flips(P, Q, F):
    n0 = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    n1 = np.cross(Q[F[:, 1]] - Q[F[:, 0]], Q[F[:, 2]] - Q[F[:, 0]])
    return int(((n0 * n1).sum(1) < 0).sum())


def run(src, tgt):
    out = []
    add = lambda name, ok, txt: out.append((name, bool(ok), txt))
    mm = 1000.0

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
    add(
        "body correspondence by UV",
        c["ok"][hi].mean() > 0.95 and (gap > 2).mean() < 0.01 and fl < 0.01 * len(F),
        "UV match %.1f %% above the lower legs, seam pairs mapped > 2 mm apart %d of %d, triangles turned %d of %d"
        % (100 * c["ok"][hi].mean(), (gap > 2).sum(), len(gap), fl, len(F)),
    )

    # 2. height-preserving fit: two skins 3.0 and 3.7 mm over the chest keep their heights and their order
    Pc, Nc, Fc = _part(src, 0)
    A, B = Pc + Nc * 0.003, Pc + Nc * 0.0037
    (Qa, Qb), info = fit2.fit([A, B], [Fc, Fc], src, tgt)
    ha, hb = fit2.height(Qa, tgt)[0] * mm, fit2.height(Qb, tgt)[0] * mm
    h0a = fit2.height(A, src)[0] * mm
    err = np.abs(ha - h0a)
    order = int((hb < ha).sum())
    add(
        "height kept, stacked layers in order",
        np.percentile(err, 95) < 0.5
        and order <= 0.02 * len(A)
        and (ha < 0).sum() == 0,
        "height error median %.2f / 95 %% %.2f mm, lower layer above upper at %d of %d vertices, inside %d"
        % (np.median(err), np.percentile(err, 95), order, len(A), (ha < 0).sum()),
    )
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
        np.percentile(hs, 1) > 0.5 and abs(np.median(hs) - 1.0) < 0.2,
        "height over the target: 1 %% %.2f, median %.2f, 99 %% %.2f mm"
        % tuple(np.percentile(hs, [1, 50, 99])),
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

    # 2c. 'Adjust room at the chest' -2 / +2 / +6 mm on the two skins (3.0 and 3.7 mm): the chest zone changes by
    #     that much, nothing moves outside it, the layers keep their order, no triangles turn over, nothing inside
    za = fit2.chest_zone(fit2.height(Qa, tgt)[1], tgt)
    full, out0 = za > 0.999, za == 0
    f0 = _flips(A, Qa, Fc)
    for val in (-2.0, 2.0, 6.0):
        (Xa, Xb), _ = fit2.fit([A, B], [Fc, Fc], src, tgt, extra=val / mm)
        hx = fit2.height(Xa, tgt)[0]
        rise = (hx - fit2.height(Qa, tgt)[0])[full] * mm
        outside = np.linalg.norm(Xa - Qa, axis=1)[out0].max() * mm if out0.any() else 0.0
        order2 = int((fit2.height(Xb, tgt)[0] < hx).sum())
        f1 = _flips(A, Xa, Fc)
        add(
            "adjust room at the chest (%+.0f mm)" % val,
            full.sum() > 20
            and abs(np.median(rise) - val) < 0.3
            and outside < 0.01
            and order2 <= order + 0.01 * len(A)  # up to 1 %: a skin pressed into a tight cleavage folds there when
            and f1 <= f0 + 0.01 * len(Fc)  # it is lifted 6 mm (Angel: 0.6 %)
            and (hx < 0).sum() == 0,
            "chest zone changes by %+.2f mm median (%d vertices; lowest height there %.2f mm), largest move outside the "
            "zone %.4f mm, lower layer above upper at %d vertices (without: %d), triangles turned %d (without: %d)"
            % (np.median(rise), full.sum(), hx[full].min() * mm, outside, order2, order, f1, f0),
        )
    # ... and tighter never means inside: a second skin at 1 mm with -2 mm stops at the hard minimum
    (Xs,), _ = fit2.fit([Pc + Nc * 0.001], [Fc], src, tgt, extra=-0.002)
    hs2 = fit2.height(Xs, tgt)[0] * mm
    add(
        "tighter stops at the hard minimum",
        hs2[full].min() > 0.15 and (hs2 < 0).sum() == 0 and np.median(hs2[full]) < 0.5,
        "second skin at 1 mm with -2 mm: heights in the chest zone min %.2f / median %.2f mm, inside %d"
        % (hs2[full].min(), np.median(hs2[full]), (hs2 < 0).sum()),
    )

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

    # 8. fit report
    r = fit2.report([A, B], [Qa, Qb], [Fc, Fc], info["h0"], [tgt])
    add(
        "fit report",
        r["inside"] == 0
        and r["order"] <= 0.02 * len(A)
        and r["flips"] < 0.01 * len(Fc),
        fit2.report_text(dict(r, rigid=0)),
    )
    return out
