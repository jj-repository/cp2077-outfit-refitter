"""Offline poke measurement (dev tool, does not ship): where a refit top passes through a jacket worn over it, and
where the body passes through the top, per body candidate. Reuses the r3_poke / r4_where method (fx2_scripts).

  top through jacket: height of the top's surface samples over the body's skin minus the jacket's highest sample
                      over the same skin spot (>= 3 jacket samples with their foot within 3 mm); > 0.2 mm = poke.
  body through top:   top samples below the body's skin (height < -0.2 mm) = skin shows through the top.
Spots = samples clustered within 12 mm. glb space: x side, y height, z FRONT IS MINUS.

Body candidates (Angel cage + the game's nipple patch):
  A normal body | B body with its GarmentSupport key applied fully | C normal body + only the shrinking part of the
  key (per vertex where the key moves the skin inward).
Top shapes: rest; squashed = rest + GarmentSupport delta * w, w = 1 - red of _GARMENTSUPPORTWEIGHT (black = full).

Usage: python dev/poke_measure.py <cage dir> <jacket glb> <label>=<top glb> [<label>=<top glb> ...]
Env OMP_NUM_THREADS=2 recommended; runs at idle priority on Windows."""

import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
if os.name == "nt":
    import ctypes

    ctypes.windll.kernel32.SetPriorityClass(
        ctypes.windll.kernel32.GetCurrentProcess(), 0x40
    )  # idle
import glob
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
import refit

REACH, POKE, CLUSTER = 0.003, 0.0002, 0.012


def body_candidates(cage_dir):
    spec = ";".join(sorted(glob.glob(os.path.join(cage_dir, "*.glb"))))
    spec = refit.with_nipples(spec, "x")
    P, N, F, _ = refit.surface(spec)
    D = refit.surface(refit.gs_spec(spec))[0] - P
    inward = (D * N).sum(1) < -1e-4
    key = (
        spec + "|shrinkonly"
    )  # synthetic cache key: skin_height only reads refit.surface(key)
    Pc = P + D * inward[:, None]
    refit._SURF[key] = (Pc, N, F, cKDTree(Pc[F].mean(1)))
    out = (Pc != P).any(1)
    print(
        "body: %d vertices; key moves %d (> 0.1 mm), inward %d, outward %d (max out %.1f mm, max in %.1f mm)"
        % (
            len(P),
            (np.linalg.norm(D, axis=1) > 1e-4).sum(),
            inward.sum(),
            ((D * N).sum(1) > 1e-4).sum(),
            (D * N).sum(1).max() * 1e3,
            -(D * N).sum(1).min() * 1e3,
        )
    )
    return [
        ("A normal", spec),
        ("B key full", refit.gs_spec(spec)),
        ("C key shrink only", key),
    ]


rng = np.random.default_rng(0)


def samples(P, F, n):
    a = np.linalg.norm(
        np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]]), axis=1
    )
    t = rng.choice(len(F), n, p=a / a.sum())
    u = rng.random((n, 2))
    m = u.sum(1) > 1
    u[m] = 1 - u[m]
    return t, np.c_[1 - u.sum(1), u]


def lod1(glb):
    d, j, b = refit.load(glb)
    out = []
    for m in j["meshes"]:
        if refit.lod_of(m.get("name")) != 1:
            continue
        tn = (m.get("extras") or {}).get("targetNames", [])
        for pr in m["primitives"]:
            P = refit.read(d, j, b, pr["attributes"]["POSITION"])
            F = refit.read_index(d, j, b, pr["indices"]).reshape(-1, 3)
            D = np.zeros_like(P)
            if "GarmentSupport" in tn and pr.get("targets"):
                D = refit.read(
                    d, j, b, pr["targets"][tn.index("GarmentSupport")]["POSITION"]
                )
            at = pr["attributes"]
            red = (
                refit.read_vals(d, j, b, at[refit.GSW])[:, 0]
                if refit.GSW in at
                else np.zeros(len(P))
            )
            out.append((m.get("name"), P, F, D, red))
    return out


def spots(S, val, bad):
    """Clusters of the sample indices `bad` -> rows (count, max mm, centre x y z), largest first."""
    if not len(bad):
        return []
    pr = cKDTree(S[bad]).query_pairs(CLUSTER, output_type="ndarray")
    n, lab = connected_components(
        coo_matrix((np.ones(len(pr)), (pr[:, 0], pr[:, 1])), (len(bad), len(bad))),
        directed=False,
    )
    rows = [
        (
            int((lab == c).sum()),
            val[bad[lab == c]].max() * 1e3,
            *S[bad[lab == c]].mean(0),
        )
        for c in range(n)
    ]
    return sorted(rows, reverse=True)


def where(x, y, z):
    part = "shoulder/top" if y > 1.45 else ("chest" if y > 1.25 else "belly/waist")
    side = "mid" if abs(x) < 0.04 else ("x-" if x < 0 else "x+")
    return "%s %s %s" % (
        "FRONT" if z < -0.02 else ("BACK" if z > 0.02 else "side"),
        part,
        side,
    )


def table(title, rows, lim=8):
    tot = sum(r[0] for r in rows)
    print("      %s: %d samples in %d spots" % (title, tot, len(rows)))
    for r in rows[:lim]:
        print(
            "        %6d samples, max %5.2f mm at x %+.3f y %.3f z %+.3f  [%s]"
            % (*r, where(*r[2:]))
        )
    if len(rows) > lim:
        print(
            "        ... %d smaller spots, %d samples"
            % (len(rows) - lim, sum(r[0] for r in rows[lim:]))
        )


def main(cage_dir, jacket, tops):
    bodies = body_candidates(cage_dir)
    Jp = []
    for _, P, F, _, _ in lod1(jacket):
        t, w = samples(P, F, 150000)
        Jp += [P, (P[F[t]] * w[:, :, None]).sum(1)]
    Jp = np.vstack(Jp)
    T = []
    for label, g in tops:
        for name, P, F, D, red in lod1(g):
            t, w = samples(P, F, 120000)
            T.append((label, name, P, F, D, red, t, w))
    for bname, spec in bodies:
        print("\n== body %s" % bname)
        hj, fj, _ = refit.skin_height(Jp, spec)
        k = np.abs(hj) < 0.08
        hj, jtree = hj[k], cKDTree(fj[k])
        print(
            "  jacket below the skin (< -0.2 mm): %d of %d samples"
            % ((hj < -POKE).sum(), len(hj))
        )
        for label in dict(tops):
            print("  -- top %s" % label)
            for shape in ("rest", "squashed"):
                thr, bod, S_all, hs = [], [], [], []
                for lab, name, P, F, D, red, t, w in T:
                    if lab != label:
                        continue
                    X = P + D * (1 - red)[:, None] if shape == "squashed" else P
                    S = np.vstack([X, (X[F[t]] * w[:, :, None]).sum(1)])
                    h, f, _ = refit.skin_height(S, spec)
                    L = jtree.query_ball_point(f, REACH)
                    cov = np.array([len(l) >= 3 for l in L]) & (np.abs(h) < 0.08)
                    top = np.array([hj[l].max() if len(l) >= 3 else 0.0 for l in L])
                    thr.append(np.where(cov, h - top, -1.0))
                    bod.append(np.where(np.abs(h) < 0.08, -h, -1.0))
                    S_all.append(S)
                S, thr, bod = np.vstack(S_all), np.concatenate(thr), np.concatenate(bod)
                print("    %s:" % shape)
                table(
                    "top through jacket (> 0.2 mm)",
                    spots(S, thr, np.where(thr > POKE)[0]),
                )
                table(
                    "body through top   (> 0.2 mm)",
                    spots(S, bod, np.where(bod > POKE)[0]),
                )


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], [tuple(x.split("=", 1)) for x in a[2:]])
