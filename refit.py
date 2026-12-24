r"""Refit one clothing mod to another body and pack the result as its own .archive.

Flow: WolvenKit unbundle -> find ArchiveXL "{body}" mesh families in .ent/.app -> per mesh: WolvenKit export glb ->
move the vertices with the source->target body displacement field (only POSITION bytes change) -> WolvenKit import
-> rebuild any mesh whose big buffers WolvenKit wrote badly -> WolvenKit pack -> final buffer + index-CRC check.
A mesh WolvenKit can't read at all (old file format) goes through OwnMesh instead: positions decoded from and
written back into its own render buffer, no WolvenKit import.

Source and target are any two bodies of bodies.json (vanilla, Angel, EVE); the field goes straight from one to the
other (no step over vanilla, which would add the error and the push-out twice).
Layered outfits (top < shirt < jacket, from the outfit's ArchiveXL outfit slots): garments are refit inner first and
each outer layer is kept 1 mm above the refit inner ones (layer_push).
- Dynamic meshes ("*path_{body}.mesh" in .ent/.app): <path>_<source xl>.mesh is refit and written as NEW
  <path>_<target xl>.mesh (xl name: vanilla = base_body, Angel = angel). Nothing of the original mod is overridden;
  ArchiveXL picks it when that body is installed (base_body = no body mod).
- Static meshes (no {body} family): refit in place, same depot path; the output is named "!!!<Body>Refit_*.archive"
  so it loads before the mod's own archive and wins.
Meshes that can't be read, are not worn on the body (glasses, props), are male, or already have a version for the
target body are skipped and listed. A mesh WolvenKit can't re-import is dropped; the rest of the outfit still gets
refit.
"""

import base64, filecmp, glob, hashlib, json, os, re, shutil, struct, time

import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

import rdar
from core import (
    REFIT_NAME,
    STEPS,
    ToolError,
    bodies,
    body_name,
    change_files,
    check_names,
    check_space,
    count_files,
    free_name,
    male_body,
    run,
    run_group,
    shape_cage,
    step,
    stop_here,
    stopped,
    unbundle,
    xl_beside,
    xl_name,
)

HELPER = re.compile(
    r"(save_material|material_mesh|_materials?\.mesh$|_shadow\.mesh$|[\\/_]props?[\\/_])",
    re.I,
)
MALE = re.compile(
    r"(^|[\\/_])p?ma([_\\/.]|$)|[\\/_]m_base_body|_male[_.]"
    r"|[\\/_]m_(adonis|aeiou|atlas|gymfiend|lush|big|vanilla)\b|_mbb",
    re.I,
)  # 'ma' / 'pma': the game's own names (man average, player man average), as in t1_001_ma_shirt, t0_000_pma_base


FEMALE = re.compile(r"(^|[\\/_])p?wa([_\\/.]|$)|[\\/_]w_base_body|_female[_.]", re.I)


def is_female(k, meshes):
    """Is mesh path k for female V (the mirror of is_male, for a male target)? Named so ('wa', 'pwa', w_base_body,
    _female), or the same name with the word 'w' ('wa', 'pwa') turned into 'm' ('ma', 'pma') is another mesh of the
    outfit."""
    if FEMALE.search(k):
        return True
    d, _, b = k.rpartition("\\")
    rx = r"(^|_)(p?)w(a?)(?=[_.])"
    return bool(re.search(rx, b)) and (d + "\\" if d else "") + re.sub(rx, r"\1\2m\3", b) in meshes


def other_v(k, g):
    """Mesh path k with every word that says male V turned into the female one (g "w"), or back (g "m")."""
    old, new = ("m", "w") if g == "w" else ("w", "m")
    k = re.sub(r"(?<![a-z0-9])(p?)%s(a?)(?![a-z0-9])" % old, r"\1%s\2" % new, k)
    long = ("male", "female") if g == "w" else ("female", "male")
    return re.sub(r"(?<![a-z])%s(?![a-z])" % long[0], long[1], k)


def is_male(k, meshes):
    """Is mesh path k for male V? Named so, or the same name with the word 'm' ('ma', 'pma') turned into 'w' ('wa',
    'pwa') is another mesh of the outfit (m_base_body / w_base_body, vest_m / vest_w, m / w, x_ma_y / x_wa_y).
    Not when 's' or 'l' stands there in yet another mesh: then 'm' is a size (dress_s / dress_m / dress_l)."""
    if MALE.search(k):
        return True
    d, _, b = k.rpartition("\\")
    rx = r"(^|_)(p?)m(a?)(?=[_.])"
    there = lambda c: (d + "\\" if d else "") + re.sub(rx, r"\1\2%s\3" % c, b) in meshes
    if not re.search(rx, b) or there("s") or there("l"):
        return False
    return there("w")


# the end of a mesh name that means "made for this body / chest size": every body's key and {body} name, plus
# bodies.json 'body_words' (other body mods' ArchiveXL names, chest sizes). Such a mesh is never refit as clothing.
BODY_SUFFIX = re.compile(
    r"_(%s)$"
    % "|".join(
        sorted(
            {w for k, b in bodies()["bodies"].items() for w in (k, b.get("xl", k))}
            | set(bodies()["body_words"])
        )
    ),
    re.I,
)


def body_end(k, meshes):
    """The word at the end of mesh k's name that says which body it is for, or None. 'big' (VTK Big) is also an ordinary
    word (a big earring): only with another body's file of the same name next to it."""
    m = BODY_SUFFIX.search(k[: -len(".mesh")])
    if m and m.group(1).lower() == "big":
        rest = k[: -len("big.mesh")]
        if not any(o.startswith(rest) and BODY_SUFFIX.fullmatch("_" + o[len(rest) : -len(".mesh")]) and o[len(rest) :] not in ("big.mesh", "small.mesh") for o in meshes):
            return None
    return m and m.group(1)


# ---------------- glb geometry (WolvenKit glb export) ----------------

ACC_N = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def load(p):
    d = bytearray(open(p, "rb").read())
    jl = struct.unpack_from("<I", d, 12)[0]
    return d, json.loads(d[20 : 20 + jl]), 20 + jl + 8


def acc_view(d, j, bin_off, ai):
    a = j["accessors"][ai]
    bv = j["bufferViews"][a["bufferView"]]
    assert a["componentType"] == 5126, "float accessors only"
    n = ACC_N[a["type"]]
    start = bin_off + bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    return start, bv.get("byteStride", 4 * n), a["count"], n


def read(d, j, bin_off, ai):
    start, stride, cnt, n = acc_view(d, j, bin_off, ai)
    raw = np.frombuffer(
        d, dtype=np.uint8
    )  # a view: no copy of the whole file per accessor
    idx = start + np.arange(cnt)[:, None] * stride + np.arange(n * 4)[None, :]
    return (
        raw[idx].reshape(cnt, n * 4).view(np.float32).reshape(cnt, n).astype(np.float64)
    )


def write(d, j, bin_off, ai, arr):
    start, stride, cnt, n = acc_view(d, j, bin_off, ai)
    f = np.ascontiguousarray(arr, dtype=np.float32)
    idx = start + np.arange(cnt)[:, None] * stride + np.arange(n * 4)[None, :]
    np.frombuffer(d, np.uint8)[idx] = f.view(np.uint8).reshape(cnt, n * 4)
    a = j["accessors"][ai]
    a["min"], a["max"] = f.min(0).tolist(), f.max(0).tolist()


def spec_opts(spec):
    """One body glb spec 'file.glb|hide=0,1,2|gs|extra' -> (path, hidden submeshes, gs, extra). hide: a chest shape
    add-on replaces those submeshes (as the body mod's .xl does with hide: [0, 1, 2]); gs: the body with its
    GarmentSupport shape key applied (the shape the game shows under a garment that crushes it); extra: geometry
    that is shown on the body but has no part in the body-to-body correspondence (nipple meshes); cc=small / cc=big:
    with that chest size of the character creator (creator_key, read by body_prims)."""
    path, *opts = spec.split("|")
    hide = set()
    for o in opts:
        if o.startswith("hide="):
            hide = {int(x) for x in o[5:].split(",")}
    gs = 0.0
    for o in opts:
        if o == "gs":
            gs = 1.0
        elif o.startswith("gs="):
            gs = float(o[3:])
    return path, hide, gs, "extra" in opts


def lod1(spec):
    """(glb bytes, json, bin offset, [LOD 1 meshes]) of one body glb spec (spec_opts)."""
    path, hide, _, _ = spec_opts(spec)
    d, j, b = load(path)
    ms = []
    for m in j["meshes"]:
        n = m.get("name") or "LOD_1"
        k = re.match(r"submesh_(\d+)", n)
        if "LOD_1" in n and not (k and int(k.group(1)) in hide):
            ms.append(m)
    return d, j, b, ms


def body_prims(paths):
    """Every LOD 1 primitive of a body shape (glb specs joined with ';'), in the order all body arrays use:
    -> [(part key (file stem, submesh), glb bytes, json, bin offset, primitive, positions, spec is 'extra')]."""
    out = []
    for p in paths.split(";"):
        path, _, gs, extra = spec_opts(p)
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        d, j, b, ms = lod1(p)
        for m in ms:
            k = re.match(r"submesh_(\d+)", m.get("name") or "")
            tn = (m.get("extras") or {}).get("targetNames", [])
            for pr in m["primitives"]:
                P = read(d, j, b, pr["attributes"]["POSITION"])
                if gs and "GarmentSupport" in tn and pr.get("targets"):
                    t = pr["targets"][tn.index("GarmentSupport")].get("POSITION")
                    if t is not None:
                        P = P + gs * read(d, j, b, t)
                cc = [o[3:] for o in p.split("|")[1:] if o.startswith("cc=")]
                i = [i for i, n in enumerate(tn) if cc and "breast_" + cc[0] in n]
                if i and "POSITION" in pr["targets"][i[0]]:
                    P = P + read(d, j, b, pr["targets"][i[0]]["POSITION"])
                out.append(((stem, int(k.group(1)) if k else 0), d, j, b, pr, P, extra))
    return out


def body_points(paths):
    """LOD 1 positions + normals of a body shape (one glb or several joined with ';')."""
    pts, nrm = [], []
    for _, d, j, b, pr, P, _ in body_prims(paths):
        pts.append(P)
        if "NORMAL" in pr["attributes"]:
            nrm.append(read(d, j, b, pr["attributes"]["NORMAL"]))
    return np.vstack(pts), (np.vstack(nrm) if nrm else None)


_SHAPE = {}


def forget_bodies():
    """Empty every cache that holds body shapes (a body was read again from a changed body file)."""
    for c in (_SHAPE, _FIELD, _SURF, _SUV, _SPAN, _BSKIN, _TREES, _TIPS, _CORR, _TRIS):
        c.clear()


def shape(paths):
    """(kd-tree, positions, unit normals) of a body shape (glb paths joined with ';'), cached."""
    if paths not in _SHAPE:
        T, TN = body_points(paths)
        _SHAPE[paths] = (cKDTree(T), T, TN / np.linalg.norm(TN, axis=1, keepdims=True))
    return _SHAPE[paths]


_FIELD = {}
_CORR = {}  # fit2: body-to-body correspondences and UV locators


def field(src, tgt):
    """Displacement field src body -> tgt body (cached): every source vertex moves to the nearest target vertex,
    smoothed twice over 6 neighbours. ponytail: nearest-vertex projection, fine for ~90k-vertex bodies."""
    if (src, tgt) not in _FIELD:
        S, _ = body_points(src)
        ttree, T, TN = shape(tgt)
        disp = T[ttree.query(S)[1]] - S
        stree = cKDTree(S)
        for _ in range(2):
            disp = disp[stree.query(S, k=6)[1]].mean(1)
        _FIELD[(src, tgt)] = (stree, disp, ttree, T, TN)
    return _FIELD[(src, tgt)]


def push_out(Q, shp, off):
    """Push vertices of Q (in place) that are inside body shape shp = (tree, T, TN), or closer than `off` m to its
    skin, out to `off` m above it (only within 6 cm of it). -> mask of the pushed vertices."""
    tree, T, TN = shp
    _, k = tree.query(Q)
    depth = ((Q - T[k]) * TN[k]).sum(1)
    bad = (depth < off) & (np.linalg.norm(Q - T[k], axis=1) < 0.06)
    Q[bad] += TN[k[bad]] * (off - depth[bad])[:, None]
    return bad


def move(P, src, tgt, off=0.004, also=None):
    """Move every garment vertex (glb space) by the inverse-distance-weighted displacement of its 8 nearest
    source-body vertices, then push vertices that ended up inside the target body out to `off` m above the skin
    (only within 6 cm of it). also = a second shape of the target body (its uncovered chest) the garment must clear
    too: the game can show both chests at once. -> (new positions, number pushed out)."""
    stree, disp, ttree, T, TN = field(src, tgt)
    dist, nb = stree.query(P, k=8)
    w = 1.0 / np.maximum(dist, 1e-4) ** 2
    w /= w.sum(1, keepdims=True)
    Q = P + (disp[nb] * w[..., None]).sum(1)
    bad = settle(Q, tgt, off)
    if also:
        bad |= settle(Q, also, off)
    # shoes: the body shape has flat feet, but a shoe for raised feet (heels) has its sole and inside where the flat
    # foot is. Vertices that were already inside the source body there stay where the field put them (the feet are
    # the same on every body: a refit moves them 1-4 mm). ponytail: below 35 cm, any depth.
    low = np.where(P[:, 1] < FEET_Y)[0]
    if len(low):
        was = low[skin_height(P[low], src)[0] < 0]
        Q[was] = (P + (disp[nb] * w[..., None]).sum(1))[was]
        bad[was] = False
    return Q, int(bad.sum())


def settle(Q, tgt, off):
    """Push the vertices of Q (in place) that are inside body shape tgt, or closer than `off` m to its skin, out to
    `off` m above it, with extra room over the breast tips. -> mask of the moved vertices."""
    ttree, T, TN = shape(tgt)
    bad = push_out(Q, (ttree, T, TN), off)
    # the nearest body vertex's normal misses curved spots (EVE's crotch: up to 2.6 mm inside after the push above),
    # so vertices close to the skin are checked again against the exact surface and lifted to `off` above it
    for _ in range(2):
        _, k = ttree.query(Q)
        near = np.where(((Q - T[k]) * TN[k]).sum(1) < 0.01)[0]
        if not len(near):
            break
        h, q, n = skin_height(Q[near], tgt)
        # ponytail: only shallow misses (> -1.5 cm); deeper ones are the outfit's own hidden parts, left alone
        low = (h < off * 0.5) & (h > -0.015)
        if not low.any():
            break
        Q[near[low]] = q[low] + n[low] * off
        bad[near[low]] = True
    # nipples: Angel / EVE show nipple meshes that stick out of the body shape, also under clothes. Hyst's own
    # vanilla refits sit 5-9 mm over the breast tips (elsewhere down to 2 mm); at 4 mm the nipples poked through
    # (reported). So near the tips the floor rises by the body's 'nipple_room', fading out over 3 cm.
    extra = nipple_room(tgt)
    if extra:
        tips, r = breast_tips(tgt), 0.03
        near = np.where(
            np.linalg.norm(Q[:, None] - tips[None], axis=2).min(1) < r + 0.02
        )[0]
        if len(near):
            h, q, n = skin_height(Q[near], tgt)
            dq = np.linalg.norm(q[:, None] - tips[None], axis=2).min(1)
            want = off + extra * np.clip(1 - (dq / r) ** 2, 0, 1)
            low = (h < want) & (h > -0.015)
            Q[near[low]] = q[low] + n[low] * want[low, None]
            bad[near[low]] = True
    # under the breast: in animations the soft lower breast swings out further than a garment 4 mm over it follows
    # (tested in game: small holes there that move with the animation). The floor rises by the body's
    # 'underbreast_room' over the lower breast.
    ub = bodies()["bodies"].get(body_key(tgt), {}).get("underbreast_room", 0) / 1000.0
    if ub:
        tips = breast_tips(tgt)
        sel = np.where(np.linalg.norm(Q[:, None] - tips[None], axis=2).min(1) < 0.12)[0]
        if len(sel):
            h, q, n = skin_height(Q[sel], tgt)
            dx = np.abs(np.abs(q[:, 0])[:, None] - np.abs(tips[None, :, 0])).min(1)
            dy = tips[:, 1].mean() - q[:, 1]  # > 0: below the tips
            front = q[:, 2] < tips[:, 2].max() + 0.06
            # full room from the tip to 7 cm below it and 4 cm sideways, fading out over 2-3 cm
            f = (
                np.clip((0.07 - dx) / 0.03, 0, 1)
                * np.clip((dy + 0.01) / 0.02, 0, 1)
                * np.clip((0.09 - dy) / 0.02, 0, 1)
            )
            want = off + ub * f
            low = front & (f > 0) & (h < want) & (h > -0.015)
            Q[sel[low]] = q[low] + n[low] * want[low, None]
            bad[sel[low]] = True
    return bad


def body_key(tgt):
    """bodies.json key of the body whose shape tgt is (its cage folder name)."""
    return os.path.basename(os.path.dirname(tgt.split(";")[0].split("|")[0]))


def match_mode(spec):
    """How the body whose shape spec is is matched to other bodies (bodies.json 'match'): 'uv' (the same UV, default),
    'nearest' (nearest-point projection: its UVs are laid out differently from the game's) or 'fill' (UV where a body
    part's UVs match, the rest filled smoothly from there and put onto the skin: Elegy's torso)."""
    return bodies()["bodies"].get(body_key(spec), {}).get("match", "uv")


def body_opt(spec, name):
    """A per-body engine switch of the body whose shape spec is (bodies.json; absent = off)."""
    return bodies()["bodies"].get(body_key(spec), {}).get(name)


FEET_Y = 0.35  # m above the ground: up to here, a different feet state (flat / raised) is normal
_TIPS = {}


def breast_tips(tgt):
    """The two breast tips of a body shape: its most forward chest point on each side (-z is forward). Flat Chest has
    none (its ribs reach further forward): bodies.json 'tips' = x, y (m) of the skin spot where the game's body has them."""
    if tgt not in _TIPS:
        B = body_points(tgt)[0]
        at = body_opt(tgt, "tips")
        rank = np.linalg.norm(np.c_[np.abs(B[:, 0]), B[:, 1]] - at, axis=1) + (B[:, 2] > 0) if at else B[:, 2]
        tips = []
        for side in (1, -1):
            s = (B[:, 1] > 1.25) & (B[:, 1] < 1.45) & (B[:, 0] * side > 0.03)
            tips.append(B[s][np.argmin(rank[s])])
        _TIPS[tgt] = np.array(tips)
    return _TIPS[tgt]


def butt_tips(tgt):
    """The two butt tips of a body shape: its most backward hip point on each side (+z is back; vanilla: 1.01 m
    high, 4.6 cm off the middle)."""
    if ("butt", tgt) not in _TIPS:
        B = body_points(tgt)[0]
        tips = []
        for side in (1, -1):
            s = (B[:, 1] > 0.85) & (B[:, 1] < 1.15) & (B[:, 0] * side > 0.03) & (B[:, 0] * side < 0.16)
            tips.append(B[s][np.argmax(B[s][:, 2])])
        _TIPS["butt", tgt] = np.array(tips)
    return _TIPS["butt", tgt]


def nipple_room(tgt):
    """Extra room over the breast tips (m) for the body whose shape tgt is (bodies.json 'nipple_room', mm)."""
    key = os.path.basename(os.path.dirname(tgt.split(";")[0].split("|")[0]))
    return bodies()["bodies"].get(key, {}).get("nipple_room", 0) / 1000.0


# the push looks 0.2 mm further than crossings() (6 mm): saving rounds the positions, and an inner layer point right at
# the border then counts where it did not before (Pt5 on Angel: 4 points at 5.996 mm, the jacket left 0.6 mm under them)
LAYER_REACH = 0.0062
LAYER_EDGE = 1  # mesh rings
LAYER_NEAR = 3  # inner vertices: what the author had under the nearest ones lies under the inner layer (the highest within
# LAYER_REACH took in the Pt28 coat beside the steep hip pocket of its trousers: they came through it, 6 cm2 on Angel)
TUCK_STACK = 0.003  # m: what lies over the same skin spot goes in together (layer_tuck)
LAYER_PASSES = 12  # a lifted vertex can land over another skin spot: again until nothing moves (Pt5 jacket on Angel: 9)


def layer_push(Q, inner, tgt, gap=0.001, reach=LAYER_REACH):
    """Push garment vertices Q (in place) of an outer layer out of the inner layers' vertices `inner` (both already
    refit, glb space): height = distance to the target body's surface (skin_height); where at least 3 inner vertices
    sit over the same skin spot (closest skin points within `reach` m), an outer vertex lower than the highest of them
    + gap is lifted to that height, straight away from the skin. Only within 6 cm of the skin. -> vertices lifted.
    ponytail: max height over a 6 mm spot, up to LAYER_PASSES passes; measured on Maniekk Pt5 (0 crossings, fit ~unchanged). The
    exact surface matters: heights along the nearest body vertex's normal left 594 jacket vertices under the shirt."""
    if inner is None or not len(inner):
        return 0
    hi, fi, _ = skin_height(inner, tgt)
    keep = np.abs(hi) < 0.06
    if not keep.any():
        return 0
    hi, ftree = hi[keep], cKDTree(fi[keep])
    lifted = np.zeros(len(Q), bool)
    for _ in range(LAYER_PASSES):
        ho, fo, n = skin_height(Q, tgt)
        need = np.zeros(len(Q))
        for i, L in enumerate(ftree.query_ball_point(fo, reach)):
            if len(L) >= 3 and abs(ho[i]) < 0.06:
                need[i] = hi[L].max() + gap - ho[i]
        m = need > 1e-6
        if not m.any():
            break
        Q[m] += n[m] * need[m][:, None]
        lifted |= m
    return int(lifted.sum())


def layer_push_mesh(Qs, Fs, inner, tgt, gap=0.001, reach=LAYER_REACH, before=None):
    """layer_push() for the primitives of one LOD of one mesh (Qs: [positions], changed in place; Fs: [triangles]),
    with the lifts spread over the mesh: a vertex that must rise over the inner layer takes its neighbours along
    (LAYER_SPREAD: 90 % per ring, 16 rings; coincident vertices welded), so the outer layer is not dented vertex by vertex and
    fewer triangles turn over. Every vertex still ends at least `gap` over the inner layer.
    With STACK_LIFT the push is also made with the garment's stacked parts rising together (stack_lift) and that one
    is kept when it turns fewer triangles + flips fewer stacked layers together (lift_damage) than the plain push:
    Pt28 coat over its skirt and top on EBB + RB 110 -> 18 flips; Pt5 jacket on Angel keeps the plain push (stack
    lift: 223 -> 1152 turned triangles).
    before: (original positions of the garment, of the inner layers, source body). What its author had under the inner
    layer (a coat's lining and folded edges in the clothes under it) is not lifted over it: the Witcher coat over the T-Bug
    suit on Angel was torn at the chest (stretch 6.6 -> 71x). -> vertices lifted."""
    import fit2

    if inner is None or not len(inner):
        return 0
    hi, fi, _ = skin_height(inner, tgt)
    keep = np.abs(hi) < 0.06
    if not keep.any():
        return 0
    hi, ftree = hi[keep], cKDTree(fi[keep])
    cut = np.cumsum([len(Q) for Q in Qs])[:-1]
    X0 = np.vstack(Qs)
    F = np.vstack([f + o for f, o in zip(Fs, np.concatenate([[0], cut]))])
    Xw, inv, E = fit2.weld(X0, F)
    A = fit2.laplacian(len(Xw), E)[1] if len(E) else None
    deg = (
        np.maximum(np.asarray(A.sum(1)).ravel(), 1)[:, None] if A is not None else None
    )

    def tops(foot, tree, h):  # number and top of the inner vertices over each skin point
        n, t = np.zeros(len(foot)), np.full(len(foot), -np.inf)
        for s in range(0, len(foot), 4000):  # (blocks: bounded memory)
            D = cKDTree(foot[s : s + 4000]).sparse_distance_matrix(tree, reach, output_type="coo_matrix")
            np.add.at(n, s + D.row, 1)
            np.maximum.at(t, s + D.row, h[D.col])
        return n, t

    under = np.zeros(len(Xw), bool)  # on the original under the inner layer already
    if before is not None:
        h0, f0, _ = skin_height(np.vstack(before[0]), before[2])
        hb, fb, _ = skin_height(before[1], before[2])
        k = np.abs(hb) < 0.06
        under[inv] = hb[k][cKDTree(fb[k]).query(f0, LAYER_NEAR)[1].reshape(len(f0), -1)].max(1) > h0
        for _ in range(LAYER_EDGE if A is not None else 0):  # ... and the edge it comes out at: lifted next to what stays, it tears
            under |= A @ under > 0

    at, num, top = np.full_like(Xw, np.nan), np.zeros(len(Xw)), np.zeros(len(Xw))

    def over(fo, ho):  # what lies under each skin point fo: number and top of the inner vertices (kept while it doesn't move)
        new = np.nonzero((at != fo).any(1) & (np.abs(ho) < 0.06))[0]
        at[new] = fo[new]
        num[new], top[new] = tops(fo[new], ftree, hi)
        return (num >= 3) & (np.abs(ho) < 0.06)

    def push(stack):
        X = Xw.copy()
        lifted = np.zeros(len(X), bool)
        for _ in range(LAYER_PASSES):
            ho, fo, n = skin_height(X, tgt)
            need = np.where(over(fo, ho) & ~under, top + gap - ho, 0.0)
            if stack and (need > 1e-6).any():
                need = stack_lift(need, fo, ho, reach)
            m = need > 1e-6
            if not m.any():
                break
            req = np.zeros_like(X)
            req[m] = n[m] * need[m][:, None]
            O = req.copy()
            if A is not None:
                for _ in range(LAYER_SPREAD[0]):
                    S = LAYER_SPREAD[1] * (A @ O) / deg
                    own = np.linalg.norm(req, axis=1) >= np.linalg.norm(S, axis=1)
                    O = np.where(own[:, None], req, S)
            X += O
            lifted |= m
        return X[inv], int(lifted[inv].sum())

    X, nl = push(False)
    if STACK_LIFT and nl:
        Xs, ns = push(True)
        d0, d1 = lift_damage(X0, X, F, tgt), lift_damage(X0, Xs, F, tgt)
        if sum(d1) < sum(d0):
            X, nl = Xs, ns
    for Q, part in zip(Qs, np.split(X, cut)):
        Q[:] = part
    return nl


def layer_tuck(Qs, Fs, P0s, outer, outer0, src, tgt, gap=0.0016, floor=0.001, reach=LAYER_REACH):
    """Trousers under a top that hangs over them (neither is a layer of the other, LAYER_SLOTS: many tops are tucked in) stay
    under it: where the author had a vertex (P0s) under the other garment (outer0) and it now (Qs, changed in place) stands
    less under it (outer) than there or `gap`, it goes back in, never lower than `floor` over the skin. The lift over the tattoo
    layer raised the waistband of the Pt28 trousers through the hem of the top on 9 of 12 bodies. -> vertices moved."""
    import fit2

    cut = np.cumsum([len(Q) for Q in Qs])[:-1]
    P, Q, F = np.vstack(P0s), np.vstack(Qs), np.vstack([f + o for f, o in zip(Fs, np.concatenate([[0], cut]))])
    X0, inv, E = fit2.weld(P, F)
    if not len(E):
        return 0
    X = np.zeros_like(X0)
    X[inv] = Q
    A = fit2.laplacian(len(X), E)[1]
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)

    def room(X, O, spec):  # how far each vertex lies under the lowest vertex of O over its skin point (inf: nothing there)
        h, f, n = skin_height(X, spec)
        ho, fo, _ = skin_height(O, spec)
        k = np.abs(ho) < 0.06
        low = np.full(len(X), np.inf)
        if k.any():
            t, hk = cKDTree(fo[k]), ho[k]
            for s in range(0, len(X), 4000):  # (blocks: bounded memory)
                D = cKDTree(f[s : s + 4000]).sparse_distance_matrix(t, reach, output_type="coo_matrix")
                np.minimum.at(low, s + D.row, hk[D.col])
        return low - h, h, n, f

    was = room(X0, outer0, src)[0]
    own = np.isfinite(was) & (was > 0)
    moved = np.zeros(len(X), bool)
    for _ in range(LAYER_PASSES if own.any() else 0):
        now, h, n, f = room(X, outer, tgt)
        most = np.maximum(h - floor, 0)
        need = np.minimum(np.where(own, np.minimum(was, gap) - now, 0).clip(0), most)
        if need.max() < 1e-5:
            break
        need = d = np.minimum(stack_lift(need, f, h, TUCK_STACK), most)
        for _ in range(LAYER_SPREAD[0]):
            d = np.maximum(need, LAYER_SPREAD[1] * (A @ d) / deg)
        X -= n * np.minimum(d, most)[:, None]
        moved |= need > 0
    if moved.any():
        for Q, part in zip(Qs, np.split(X[inv], cut)):
            Q[:] = part
    return int(moved[inv].sum())


def lift_damage(X0, X1, F, tgt):
    """(triangles turned, stacked vertex pairs whose height order over the skin turned (as fit2.report's layer flips))
    by moving a garment from X0 to X1."""
    n0 = np.cross(X0[F[:, 1]] - X0[F[:, 0]], X0[F[:, 2]] - X0[F[:, 0]])
    n1 = np.cross(X1[F[:, 1]] - X1[F[:, 0]], X1[F[:, 2]] - X1[F[:, 0]])
    h0, h1 = skin_height(X0, tgt)[0], skin_height(X1, tgt)[0]
    cl = np.nonzero(np.abs(h0) < 0.02)[0]
    order = 0
    if len(cl) > 9:
        d, nb = cKDTree(X0[cl]).query(X0[cl], k=9, distance_upper_bound=0.002)
        i, j = np.repeat(np.arange(len(cl)), 8), nb[:, 1:].ravel()
        k = (d[:, 1:].ravel() < np.inf) & (i < j)
        a, b = cl[i[k]], cl[j[k]]
        d0, d1 = h0[a] - h0[b], h1[a] - h1[b]
        order = int(((np.abs(d0) > 0.0003) & (d0 * d1 < 0)).sum())
    return int(((n0 * n1).sum(1) < 0).sum()), order


def stack_lift(need, foot, h, reach):
    """The lift each vertex needs over the inner layers, raised to the largest one among the vertices of the same
    garment over the same skin spot (feet within `reach`, all within 6 cm of the skin): the garment's own stacked
    parts (shell, lining, collar, pockets) rise together and keep their order. -> new need."""
    out = need.copy()
    near = np.nonzero(np.abs(h) < 0.06)[0]
    k = np.nonzero((need > 1e-6) & (np.abs(h) < 0.06))[0]
    if not len(k):
        return out
    t = cKDTree(foot[near])
    for s in range(0, len(k), 4000):  # (blocks: bounded memory)
        D = cKDTree(foot[k[s : s + 4000]]).sparse_distance_matrix(t, reach, output_type="coo_matrix")
        np.maximum.at(out, near[D.col], need[k[s + D.row]])
    return out


def closest_on_triangles(X, A, B, C):
    """Barycentric (u, v, w) of the point of each triangle (A, B, C) closest to X (Ericson, Real-Time Collision
    Detection 5.1.5; vectorised over any leading shape)."""
    n = np.broadcast_shapes(X.shape, A.shape)
    return np.stack(_closest(*([V[..., k] for k in range(3)] for V in (np.broadcast_to(X, n), A, B, C))), -1)


def _closest(x, a, b, c):
    """closest_on_triangles, every point as its three coordinate arrays -> u, v, w (one array per coordinate: 5 times
    faster than (n, 3) arrays. Order of the sums and of the overrides: a refit must stay the same to the last bit)."""
    dot = lambda p, q: p[0] * q[0] + p[1] * q[1] + p[2] * q[2]
    less = lambda p, q: [i - j for i, j in zip(p, q)]
    ab, ac = less(b, a), less(c, a)
    p = less(x, a)
    d1, d2 = dot(ab, p), dot(ac, p)
    p = less(x, b)
    d3, d4 = dot(ab, p), dot(ac, p)
    p = less(x, c)
    d5, d6 = dot(ab, p), dot(ac, p)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    den = va + vb + vc
    den = np.where(np.abs(den) < 1e-30, 1e-30, den)
    v, w = vb / den, vc / den
    U = [1 - v - w, v, w]
    e, f = d4 - d3, d5 - d6
    for m, t, den, i, j in (  # edges, then corners (later ones win, as in the book's early returns)
        ((vc <= 0) & (d1 >= 0) & (d3 <= 0), d1, d1 - d3, 0, 1),
        ((vb <= 0) & (d2 >= 0) & (d6 <= 0), d2, d2 - d6, 0, 2),
        ((va <= 0) & (e >= 0) & (f >= 0), e, e + d5 - d6, 1, 2),
    ):
        m = np.nonzero(m)
        s = den[m]
        s[s == 0] = 1e-30
        t = t[m] / s
        U[3 - i - j][m], U[i][m], U[j][m] = 0, 1 - t, t
    for m, i in (((d1 <= 0) & (d2 <= 0), 0), ((d3 >= 0) & (d4 <= d3), 1), ((d6 >= 0) & (d5 <= d6), 2)):
        m = np.nonzero(m)
        U[i][m], U[i - 1][m], U[i - 2][m] = 1, 0, 0
    return U


_SURF = {}


def surface(paths):
    """(positions, unit normals, triangles, kd-tree of triangle centres) of a body's LOD 1 surface, cached."""
    if paths not in _SURF and paths.endswith("|span"):
        _SURF[paths], _SUV[paths] = _span(paths[:-5]), surface_uv(paths[:-5])
    if paths not in _SURF:
        Ps, Ns, Fs, UVs, part, keys, o = [], [], [], [], [], [], 0
        for key, d, j, b, pr, P, extra in body_prims(paths):
            Ps.append(P)
            Ns.append(read(d, j, b, pr["attributes"]["NORMAL"]))
            Fs.append(read_index(d, j, b, pr["indices"]).reshape(-1, 3) + o)
            uv = pr["attributes"].get("TEXCOORD_0")
            t = read(d, j, b, uv) if uv is not None else np.zeros((len(P), 2))
            # whole tiles off are the same spot: textures repeat (VTK Small / Big: everything below the chest at v - 1)
            UVs.append(t - np.floor(np.median(t, 0)))
            part.append(np.full(len(P), -1 if extra or uv is None else len(keys)))
            keys.append(key)
            o += len(P)
        P, N, F = np.vstack(Ps), np.vstack(Ns), np.vstack(Fs)
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
        _SURF[paths] = (P, N, F, cKDTree(P[F].mean(1)))
        _SUV[paths] = (np.vstack(UVs), np.concatenate(part), keys)
    return _SURF[paths]


_SUV = {}
SPAN_GAP, SPAN_AREA = 0.008, 0.001  # m, m2: a body with this much skin of the chest this close to skin facing it (closed) gets a sheet across it
SPAN_EASE = 0.08  # m: so far round the sheet (in full up to a third of it) cloth hangs from the breasts, the skin doesn't lead it
SPAN_DOWN = 0.02  # m: ... but not further down than this below the crease's lower end
SPAN_BALL, SPAN_GRID = 0.015, 0.003  # m: the sheet is what a ball of this radius touches; the grid its places are worked out on
_SPAN = {}


def _front(tgt):
    """The chest of a body (not the arms, the back): vertex numbers of its surface."""
    P, tips = surface(tgt)[0], breast_tips(tgt)
    k = np.linalg.norm(P[:, None] - tips[None], axis=2).min(1) < 0.15
    return np.nonzero(k & (np.abs(P[:, 0]) < np.abs(tips[:, 0]).max() + 0.05) & (P[:, 2] < 0.02))[0]


def spanned(tgt):
    """The shape a garment is carried onto: the body itself, or, where its breasts press against each other (Ishtar: 43 cm2
    of closed skin; EBBP 5, Angel 1), tgt + '|span': cloth can't follow the skin into a crease it has no room in (3 mm
    over the one breast is inside the other)."""
    if tgt not in _SPAN:
        P, N, F, _ = surface(tgt)
        k = _front(tgt)
        i, j = k[cKDTree(P[k]).query_pairs(SPAN_GAP, output_type="ndarray")].reshape(-1, 2).T
        d = P[j] - P[i]
        # facing each other (or the one inside the other), not side by side
        along = np.minimum(np.abs((d * N[i]).sum(1)), np.abs((d * N[j]).sum(1)))
        ok = ((N[i] * N[j]).sum(1) < -0.3) & (along > 0.5 * np.linalg.norm(d, axis=1))
        shut = np.zeros(len(P), bool)
        shut[i[ok]] = shut[j[ok]] = True
        f = F[shut[F].all(1)]
        area = 0.5 * np.linalg.norm(np.cross(P[f[:, 1]] - P[f[:, 0]], P[f[:, 2]] - P[f[:, 0]]), axis=1).sum()
        _SPAN[tgt] = tgt + "|span" if area > SPAN_AREA and not body_opt(tgt, "shells") else tgt  # (shells: their hull does it)
    return _SPAN[tgt]


def span_zone(tgt, Q):
    """How much points Q on the sheet of body tgt + '|span' (or round it) lie where the cloth spans the crease (0 .. 1)."""
    tree = cKDTree(surface(tgt + "|span")[0])
    return _SPAN[tgt, "zone"][tree.query(Q)[1]]


def _span(tgt):
    """surface(tgt) with a sheet across the creases of the chest: skin a ball of SPAN_BALL can't touch from outside lies
    where the ball does. The same vertices and triangles, spread evenly over the sheet."""
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.csgraph import connected_components, dijkstra
    from scipy.sparse.linalg import spsolve

    P, N, F, _ = surface(tgt)
    front = _front(tgt)
    lo, hi = P[front].min(0) - 2 * SPAN_BALL, P[front].max(0) + 2 * SPAN_BALL
    G = np.stack(np.meshgrid(*[np.arange(a, b, SPAN_GRID) for a, b in zip(lo, hi)], indexing="ij"), -1).reshape(-1, 3)
    G = G[np.abs(cKDTree(P).query(G, distance_upper_bound=2 * SPAN_BALL)[0] - SPAN_BALL) < 3 * SPAN_GRID]
    h, q, n = skin_height(G, tgt)
    k = np.abs(h - SPAN_BALL) < SPAN_GRID
    balls = q[k] + n[k] * SPAN_BALL
    balls = balls[skin_height(balls, tgt)[0] > SPAN_BALL - 1e-4]  # where the ball's middle can be
    ij = cKDTree(balls).query_pairs(2 * SPAN_GRID, output_type="ndarray")
    lab = connected_components(coo_matrix((np.ones(len(ij)), ij.T), shape=(len(balls),) * 2), directed=False)[1]
    balls = cKDTree(balls[lab == np.bincount(lab).argmax()])  # (not in a pocket behind the crease)
    _, one, inv = np.unique(np.round(P / 1e-5).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    inv, n = inv.ravel(), len(one)
    free = np.zeros(n, bool)
    free[inv[front[balls.query(P[front])[0] > SPAN_BALL + 0.001]]] = True
    W = inv[F]
    i, j = np.vstack([W[:, [0, 1]], W[:, [1, 2]], W[:, [2, 0]]]).T
    A = (coo_matrix((np.ones(2 * len(i)), (np.r_[i, j], np.r_[j, i])), shape=(n, n)).tocsr() > 0).astype(float)
    lab = connected_components(A.multiply(free).multiply(free[:, None]), directed=False)[1]
    free &= np.bincount(lab)[lab] > 30  # (not a dent beside a nipple)
    i, j = A.nonzero()
    way = coo_matrix((np.linalg.norm(P[one][i] - P[one][j], axis=1), (i, j)), shape=(n, n)).tocsr()
    way = dijkstra(way, indices=np.nonzero(free)[0], limit=SPAN_EASE, min_only=True) if free.any() else np.full(n, np.inf)
    zone = np.clip(1.5 - 1.5 * way / SPAN_EASE, 0, 1)
    if free.any():  # under the breasts the ribs lead again (a hem there hung down from the breasts, 5 cm off)
        zone *= np.clip(1 + (P[one][:, 1] - P[one][free, 1].min()) / SPAN_DOWN, 0, 1)
    _SPAN[tgt, "zone"] = zone[inv]
    M = (diags(np.asarray(A.sum(1)).ravel()) - A).tocsr()[free]
    # each one in the middle of its neighbours, then onto the ball next to it
    Q = P[one].copy()
    Q[free] = spsolve(M[:, free].tocsc(), -(M[:, ~free] @ Q[~free]))
    d, k = balls.query(Q[free])
    c = balls.data[k]
    Q[free] = c + (Q[free] - c) * (SPAN_BALL / np.maximum(d, 1e-9))[:, None]
    m = np.cross(Q[W[:, 1]] - Q[W[:, 0]], Q[W[:, 2]] - Q[W[:, 0]])
    Nw = np.zeros((n, 3))
    for c in range(3):
        np.add.at(Nw, W[:, c], m)
    Nw /= np.maximum(np.linalg.norm(Nw, axis=1, keepdims=True), 1e-12)
    near = free | (A @ free > 0)
    Q, N = np.where(free[inv, None], Q[inv], P), np.where(near[inv, None], Nw[inv], N)
    return Q, N, F, cKDTree(Q[F].mean(1))


def surface_uv(paths):
    """(UV per vertex, part number per vertex (-1: extra geometry), [part key (file stem, submesh)]) of surface()."""
    surface(paths)
    return _SUV[paths]


def read_index(d, j, b, ai):
    a = j["accessors"][ai]
    bv = j["bufferViews"][a["bufferView"]]
    dt = {5121: "<u1", 5123: "<u2", 5125: "<u4"}[a["componentType"]]
    start = b + bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(d, dt, a["count"], start).astype(np.int64)


_TRIS = {}  # skin_height: per body shape [its positions, triangle data (_tris), last answers]


def forget_answers():
    """Drop skin_height's kept answers (every fit starts without: they take up to 30 MB per shape)."""
    for v in _TRIS.values():
        v[2] = None


def _tris(P, F):
    """What _nearest needs of the triangles F: corners (9 rows), centre, unit normal, the furthest corner from the centre.
    A sliver has no normal to rely on: 0 and inf, it is never ruled out."""
    A, B, C = (P[F[:, i]] for i in range(3))
    M, n = P[F].mean(1), np.cross(B - A, C - A)
    a = np.linalg.norm(n, axis=1)
    thin = a <= 0.01 * np.max([((B - A) ** 2).sum(1), ((C - A) ** 2).sum(1), ((C - B) ** 2).sum(1)], axis=0)
    n[thin], a[thin] = 0, 1
    r = np.linalg.norm(P[F] - M[:, None], axis=2).max(1)
    r[thin] = np.inf
    return np.hstack([A, B, C]).T.copy(), M.T.copy(), (n / a[:, None]).T.copy(), r


def _nearest(X, d, ti, T):
    """The closest point of the candidate triangles ti (n, k), d: distances of their centres, in their order (the first of
    equally close ones counts) -> (triangle, barycentric weights, point, distance). Worked out only for triangles that
    can be the closest: the plane and the circle round the centre lie nearer than the first centre."""
    ABC, M, N, r = T
    x = [X[:, i : i + 1] for i in range(3)]
    p = sum((x[i] - M[i][ti]) * N[i][ti] for i in range(3)) ** 2
    lb = np.maximum(np.sqrt(np.maximum(d * d - p, 0)) - r[ti], 0) ** 2 + p
    i, j = np.nonzero(lb <= (d[:, :1] + 1e-6) ** 2)
    t = ti[i, j]
    x = X[i].T
    c = ABC[:, t]
    U = _closest(x, c[:3], c[3:6], c[6:])
    c = [U[0] * c[m] + U[1] * c[3 + m] + U[2] * c[6 + m] for m in range(3)]
    D = np.sqrt((x[0] - c[0]) ** 2 + (x[1] - c[1]) ** 2 + (x[2] - c[2]) ** 2)
    n = np.arange(len(X))
    best = np.nonzero(D == np.minimum.reduceat(D, np.searchsorted(i, n))[i])[0]
    best = best[np.searchsorted(i[best], n)]
    return t[best], np.stack(U, 1)[best], np.stack(c, 1)[best], D[best]


def skin_height(X, tgt, k=24, faces=False):
    """Signed distance of points X to body tgt's surface (closest point on its triangles, among the k nearest by
    centre; sign from the interpolated normal) -> (height, closest skin point, unit direction away from the skin);
    faces=True: also (the closest triangle's vertex indices into surface(tgt), barycentric weights of the point).
    Answers are kept per shape (a fit asks for the same points dozens of times while it moves a few): each point has one
    place in a table, by a hash of its bits; a newer one there takes the place."""
    stop_here()
    P, N, F, tree = surface(tgt)
    kept = _TRIS.get((tgt, k))
    if kept is None or kept[0] is not P:
        kept = _TRIS[tgt, k] = [P, _tris(P, F), None]
    if kept[2] is None or len(kept[2][0]) < min(len(X), 1 << 18):
        n = 1 << min(max((2 * len(X)).bit_length(), 16), 18)
        kept[2] = np.full((n, 3), -1, np.int64), np.zeros((n, 10)), np.zeros(n, np.int64)  # bits, answer, triangle (-1: a nan)
    bits, ans, tri = kept[2]
    B = np.ascontiguousarray(X, np.float64).view(np.int64).reshape(-1, 3)
    at = (B.view(np.uint64) * np.array([0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9], np.uint64)).sum(1)
    at = (at >> np.uint64(65 - len(bits).bit_length())).astype(np.int64)
    new = np.nonzero((bits[at] != B).any(1))[0]
    A, t = ans[at], tri[at]
    if len(new):
        _, one, inv = np.unique(at[new], return_index=True, return_inverse=True)
        one = new[one]
        twin = (B[new] == B[one][inv]).all(1)
        todo = np.sort(np.concatenate([one, new[~twin]]))  # (in the order of the garment: a little faster)
        for s in range(0, len(todo), 2048):  # (small blocks stay in the processor's cache)
            stop_here()
            m = todo[s : s + 2048]
            x = B[m].view(np.float64)
            t[m], u, cq, dd = _nearest(x, *tree.query(x, k=k), kept[1])
            nn = (u[:, :, None] * N[F[t[m]]]).sum(1)
            sg = np.sign(((x - cq) * nn).sum(1))
            sg[sg == 0] = 1
            d = x - cq
            ln = np.linalg.norm(d, axis=1)
            dirn = np.where(
                (ln > 1e-7)[:, None], d / np.maximum(ln, 1e-12)[:, None] * sg[:, None], nn
            )
            A[m] = np.column_stack([dd * sg, cq, dirn / np.linalg.norm(dirn, axis=1, keepdims=True), u])
        A[new[twin]], t[new[twin]] = A[one[inv[twin]]], t[one[inv[twin]]]
        bits[at[one]], ans[at[one]], tri[at[one]] = B[one], A[one], t[one]
    h, q, n = A[:, 0].copy(), A[:, 1:4].astype(X.dtype), A[:, 4:7].astype(X.dtype)
    return (h, q, n, F[t], A[:, 7:].copy()) if faces else (h, q, n)


def crossings(inner, outer, tgt, reach=0.006):
    """Outer-layer vertices lower than the inner layer over the same skin spot (at least 3 inner vertices with their
    foot within `reach` m, below their mean height), within 6 cm of the skin. -> (compared, below)."""
    hi, fi, _ = skin_height(inner, tgt)
    keep = np.abs(hi) < 0.06
    hi, ftree = hi[keep], cKDTree(fi[keep])
    ho, fo, _ = skin_height(outer, tgt)
    cmp = below = 0
    for i, L in enumerate(ftree.query_ball_point(fo, reach)):
        if len(L) >= 3 and abs(ho[i]) < 0.06:
            cmp += 1
            below += bool(ho[i] < hi[L].mean())
    return cmp, below


def _acc_layout(d, j, b, ai):
    a = j["accessors"][ai]
    bv = j["bufferViews"][a["bufferView"]]
    dt = np.dtype(
        {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
    )
    n = ACC_N[a["type"]]
    start = b + bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride", dt.itemsize * n)
    idx = (
        start
        + np.arange(a["count"])[:, None] * stride
        + np.arange(dt.itemsize * n)[None, :]
    )
    return a, dt, n, idx


def read_vals(d, j, b, ai):
    """Any accessor as float64 (normalized integers as 0-1, joint indices as they are)."""
    a, dt, n, idx = _acc_layout(d, j, b, ai)
    raw = np.frombuffer(d, np.uint8)
    X = (
        raw[idx]
        .reshape(a["count"], -1)
        .view(dt)
        .reshape(a["count"], n)
        .astype(np.float64)
    )
    return X / np.iinfo(dt).max if a.get("normalized") and dt.kind == "u" else X


def write_vals(d, j, b, ai, X):
    """Write X into accessor ai of glb bytes d (in place), in the accessor's own number type."""
    a, dt, n, idx = _acc_layout(d, j, b, ai)
    if a.get("normalized") and dt.kind == "u":
        X = np.round(np.clip(X, 0, 1) * np.iinfo(dt).max)
    raw = np.frombuffer(d, np.uint8)  # d is a bytearray: writes go straight into it
    raw[idx] = np.ascontiguousarray(X.astype(dt)).view(np.uint8).reshape(idx.shape)


def prim_skin(d, j, b, pr):
    """(joint indices, weights) of a primitive, all JOINTS_n / WEIGHTS_n sets side by side, or None."""
    at = pr["attributes"]
    sets = [i for i in range(4) if "JOINTS_%d" % i in at and "WEIGHTS_%d" % i in at]
    if not sets:
        return None
    J = np.hstack([read_vals(d, j, b, at["JOINTS_%d" % i]) for i in sets]).astype(
        np.int64
    )
    W = np.hstack([read_vals(d, j, b, at["WEIGHTS_%d" % i]) for i in sets])
    return J, W, sets


_BSKIN = {}


def body_skin(paths):
    """Skin weights of a body (glb paths joined with ';'), in surface()'s vertex order: -> (joint names, J (V, K)
    indices into the names, W (V, K), {joint name: parent joint name}). Cached."""
    if paths not in _BSKIN:
        names, idx, Js, Ws, parent = [], {}, [], [], {}
        for p in paths.split(";"):
            d, j, b, ms = lod1(p)
            local = []
            for ni in j["skins"][0]["joints"] if j.get("skins") else []:
                nm = j["nodes"][ni].get("name")
                idx.setdefault(nm, len(names))
                if idx[nm] == len(names):
                    names.append(nm)
                local.append(idx[nm])
            for nd in j["nodes"]:
                for c in nd.get("children", []):
                    parent.setdefault(j["nodes"][c].get("name"), nd.get("name"))
            local = np.array(local or [0])
            for m in ms:
                for pr in m["primitives"]:
                    sk = prim_skin(d, j, b, pr)
                    n = j["accessors"][pr["attributes"]["POSITION"]]["count"]
                    if sk is None:  # keep the vertex order of surface()
                        Js.append(np.zeros((n, 1), np.int64))
                        Ws.append(np.zeros((n, 1)))
                    else:
                        Js.append(local[sk[0]])
                        Ws.append(sk[1])
        K = max(x.shape[1] for x in Js)
        pad = lambda X: np.hstack([X, np.zeros((len(X), K - X.shape[1]), X.dtype)])
        _BSKIN[paths] = (
            names,
            np.vstack([pad(x) for x in Js]),
            np.vstack([pad(x) for x in Ws]),
            parent,
        )
    return _BSKIN[paths]


# ---------------- the other V's skeleton ----------------
# Male and female V have the same bones at other places (hips 7 cm, elbows 6 cm apart). A mesh holds where the bones were
# when it was modelled, so the game bends one made for male V into female V's build when she wears it: 'posed' does that
# before the fit, and the refit then holds her bones. (The two bodies share submeshes and UVs, so fit 2.0 does the rest.)


def bind_pose(d, j, b):
    """{bone: its 4x4 transform in the pose the mesh was modelled in} (row vectors: point @ matrix)."""
    s = j["skins"][0]
    M = read(d, j, b, s["inverseBindMatrices"]).reshape(-1, 4, 4)
    return {j["nodes"][n].get("name"): np.linalg.inv(m) for n, m in zip(s["joints"], M)}


def body_rig(paths):
    """bind_pose of a body (glb paths joined with ';'). Cached."""
    if ("rig", paths) not in _BSKIN:
        rig = {}
        for p in paths.split(";"):
            rig.update(bind_pose(*load(spec_opts(p)[0])))
        _BSKIN["rig", paths] = rig
    return _BSKIN["rig", paths]


def posed(glb, out, rig):
    """The WolvenKit export glb of a mesh made for one V, bent by its own skin weights into the skeleton rig (body_rig) of
    the other: positions, normals, tangents, morph targets and the bones themselves. -> False (nothing written) when it has
    none of V's body bones, e.g. a hat: the game puts that on the head by itself.
    ponytail: a bone the body doesn't have moves with the nearest one it has; above the neck it stays (head and upper
    neck of the two V are within 5 mm of each other)"""
    d, j, b = load(glb)
    if not j.get("skins"):
        return False
    joints, own = j["skins"][0]["joints"], bind_pose(d, j, b)
    names = [j["nodes"][n].get("name") for n in joints]
    known = [n for n in names if n in rig]
    if not known:
        return False
    turn = {n: np.linalg.inv(own[n]) @ rig[n] for n in known}
    near = cKDTree([own[n][3, :3] for n in known])
    for n in names:
        if n not in turn:
            p = own[n][3, :3]
            turn[n] = np.eye(4) if p[1] > rig["Neck"][3, 1] else turn[known[near.query(p)[1]]]
    A = np.array([turn[n] for n in names])
    for m in j["meshes"]:
        for pr in m["primitives"]:
            sk = prim_skin(d, j, b, pr)
            if sk is None:
                continue
            J, W, _ = sk
            T = np.einsum("nk,nkab->nab", W / np.maximum(W.sum(1, keepdims=True), 1e-9), A[J])
            for at, moved in [(pr["attributes"], 1.0)] + [(t, 0.0) for t in pr.get("targets", [])]:
                for k in ("POSITION", "NORMAL", "TANGENT"):
                    if k in at:
                        V = read(d, j, b, at[k])
                        V[:, :3] = np.einsum("na,nab->nb", V[:, :3], T[:, :3, :3])
                        if k == "POSITION":
                            V[:, :3] += moved * T[:, 3, :3]
                        elif moved:
                            V[:, :3] /= np.maximum(np.linalg.norm(V[:, :3], axis=1, keepdims=True), 1e-9)
                        write(d, j, b, at[k], V)
    child = {c for n in joints for c in j["nodes"][n].get("children", [])}
    if child & set(joints):
        raise ValueError("its bones are not stored as WolvenKit stores them")
    new = [own[n] @ turn[n] for n in names]
    for n, M in zip(joints, new):
        j["nodes"][n].update(rotation=Rotation.from_matrix(M[:3, :3].T).as_quat().tolist(), translation=M[3, :3].tolist())
    write(d, j, b, j["skins"][0]["inverseBindMatrices"], np.linalg.inv(new).reshape(-1, 16))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    save_glb(out, d, j)
    return True


def body_for_other(cage, tgt):
    """The body shape cage of one V, posed in the skeleton of body shape tgt of the other V: the source body of a refit
    from male to female V (or back). Named like tgt's files, by which the two bodies' parts are matched."""
    to = [os.path.basename(spec_opts(p)[0]) for p in tgt.split(";")]
    out = []
    for p in cage.split(";"):
        n = next(t for t in to if t.replace("_pwa_", "_pma_") == os.path.basename(p).replace("_pwa_", "_pma_"))
        out.append(os.path.join(os.path.dirname(p), "as_" + body_key(tgt), n))
        posed(p, out[-1], body_rig(tgt))
    return ";".join(out)


def rigid(J, W):
    """True for a rigid part (prop, buckle, scabbard, bag): every vertex is led by one of at most 2 bones (cloth on
    the body is led by many: a top 12, trousers 28). ponytail: a naive heuristic; a part led by 3+ bones counts as
    cloth."""
    top = J[np.arange(len(J)), W.argmax(1)]
    return len(np.unique(top)) <= 2


def copy_weights(d, j, b, pr, Q, tgt, near=0.015, far=0.04):
    """Give the garment vertices Q (refit positions of primitive pr, glb space) the skin weights of body tgt where they
    sit close to it, so they move with the body (also with rig / breast physics mods that move the body's bones):
    the weights at the closest point of the body's skin, fully within `near` m, fading to the garment's own weights
    at `far` m; vertices further out (a hanging skirt, cloth bones) keep theirs. A body bone the garment's skin lacks
    falls back to its nearest parent that the garment has. Writes the JOINTS_n / WEIGHTS_n accessors of glb bytes d
    in place. -> vertices changed.
    ponytail: the K strongest influences are kept (K = the garment's own count, usually 8)."""
    sk = prim_skin(d, j, b, pr)
    if sk is None or not j.get("skins"):
        return 0
    GJ, GW, sets = sk
    if rigid(GJ, GW):  # a knife, a buckle, a bag: it must not bend like skin
        return 0
    gnames = [j["nodes"][ni].get("name") for ni in j["skins"][0]["joints"]]
    gidx = {nm: i for i, nm in enumerate(gnames)}
    bnames, BJ, BW, parent = body_skin(tgt)
    gmap = np.full(len(bnames), -1)
    for i, nm in enumerate(bnames):
        x, hops = nm, 0
        while x is not None and x not in gidx and hops < 64:
            x, hops = parent.get(x), hops + 1
        if x in gidx:
            gmap[i] = gidx[x]
    h, _, _, fv, bu = skin_height(Q, tgt, faces=True)
    alpha = np.clip((far - np.abs(h)) / (far - near), 0, 1)
    sel = np.nonzero(alpha > 0)[0]
    if not len(sel):
        return 0
    n, K, G = len(sel), GJ.shape[1], len(gnames) + 1
    cj = gmap[BJ[fv[sel]]].reshape(
        n, -1
    )  # 3 corners x their influences, as garment joints
    cw = (BW[fv[sel]] * bu[sel][:, :, None]).reshape(n, -1)
    cw[cj < 0], cj[cj < 0] = 0, 0
    a = alpha[sel][:, None]
    ids = np.hstack([cj, GJ[sel]])
    ws = np.hstack([cw * a, GW[sel] * (1 - a)])
    # sum per (vertex, joint), keep the K biggest per vertex, normalize
    key = np.repeat(np.arange(n), ids.shape[1]) * G + ids.ravel()
    uk, inv = np.unique(key, return_inverse=True)
    sw = np.bincount(inv, ws.ravel())
    ur, uj = uk // G, uk % G
    o = np.lexsort((-sw, ur))
    ur, uj, sw = ur[o], uj[o], sw[o]
    rank = np.arange(len(ur)) - np.searchsorted(ur, np.arange(n))[ur]
    k = (rank < K) & (sw > 1e-6)
    NJ, NW = np.zeros((n, K), np.int64), np.zeros((n, K))
    NJ[ur[k], rank[k]], NW[ur[k], rank[k]] = uj[k], sw[k]
    tot = NW.sum(1)
    ok = (
        tot > 1e-6
    )  # nothing left (no body bone known to the garment): keep the garment's own weights
    NW[ok] /= tot[ok][:, None]
    GJ[sel[ok]], GW[sel[ok]] = NJ[ok], NW[ok]
    at = pr["attributes"]
    for c, i in enumerate(sets):
        write_vals(d, j, b, at["JOINTS_%d" % i], GJ[:, 4 * c : 4 * c + 4])
        write_vals(d, j, b, at["WEIGHTS_%d" % i], GW[:, 4 * c : 4 * c + 4])
    return int(ok.sum())


ENGINE = 2  # 2: fit 2.0 (fit2.py); 1: the 1.9 engine (move), kept for comparison
# Paint the garment-support cap red over the chest of inner chest garments (bodies.json 'cap_red')? Off: tested in
# game on Angel (2026-11), the same top with the cap red, with the author's black cap and without garment support
# looked the same (the game shows the normal chest under a chest item either way), so the author's garment-support
# data stays as it is.
PAINT_CAP = False
LAYER_SPREAD = (
    16,
    0.9,
)  # rings of neighbours / share passed on per ring (Pt5 jacket: 561 -> 493 turned triangles)
STACK_LIFT = True  # an outer garment's stacked parts over one skin spot rise together (stack_lift)
LAYER_MESH = True  # spread the lift over inner layers over the mesh (layer_push_mesh); False: vertex by vertex


def gs_spec(spec):
    """The body spec with every part's GarmentSupport shape key applied: the body as shown under a garment that
    crushes it."""
    return ";".join(p if spec_opts(p)[2] else p + "|gs" for p in spec.split(";"))


# Share of the body's own GarmentSupport key that the squashed shape must also clear when that key is not a shrink
# (Hyst Angel: the key is the 'natural' chest, up to 13.8 mm higher at the lower-outer breast). In game (2026-11, probe C
# = TYO-06 with garment-support data over the twist top) the squash fit to the normal chest alone showed skin through
# the top under the breast; the normal chest plus 0.2 .. 0.5 of the key explains it without skin through the jacket.
SQUASH_KEY_SHARE = float(os.environ.get("JK2_KEY_SHARE", "0.5"))


def crushed_spec(spec):
    """The body as the game shows it under a garment that crushes it: with its GarmentSupport key where that key is a
    shrink (base game: up to 2.6 cm at the chest; EVE: up to 4 mm), the normal body when the key is no shrink (Hyst
    Angel's key raises 3,607 vertices by up to 13.8 mm: it is the 'natural' chest; a squashed shape fit to it lifts
    the top through a jacket, in game 2026-11). A key counts as a shrink when it raises at most 1 in 100 of the
    vertices it moves by more than 1 mm (base game 0.2 %, EVE 0 %, Angel 9.6 %)."""
    k = ("crushed", spec)
    if k not in _CORR:
        P, N = surface(spec)[:2]
        D = surface(gs_spec(spec))[0] - P
        moved = np.linalg.norm(D, axis=1) > 1e-4
        _CORR[k] = bool(moved.any()) and ((D * N).sum(1) > 0.001).sum() <= 0.01 * moved.sum()
    return gs_spec(spec) if _CORR[k] else spec


def squash_shapes(spec):
    """Every body shape the squashed (GarmentSupport) shape must clear: crushed_spec, plus, when the body's key is no
    shrink, the body with SQUASH_KEY_SHARE of its key."""
    c = crushed_spec(spec)
    if c != spec or SQUASH_KEY_SHARE <= 0:
        return [c]
    return [c, ";".join(q if spec_opts(q)[2] else q + "|gs=%g" % SQUASH_KEY_SHARE for q in spec.split(";"))]


def crush_zone(spec):
    """Per vertex of surface(spec): True where the body's GarmentSupport shape key moves it by more than 0.1 mm."""
    k = ("zone", spec)
    if k not in _CORR:
        _CORR[k] = (
            np.linalg.norm(surface(gs_spec(spec))[0] - surface(spec)[0], axis=1) > 1e-4
        )
    return _CORR[k]


def shift_aside(Ps, Qs, Fs, info, tgt, shown, out, ink):
    """'Move pasties sideways' for the refit positions Qs of one LOD (Ps: before the refit) and the fit2.fit info, both
    changed in place. -> True when the mesh is a small chest piece and was moved. As 'up / down' (fit2.shift_pieces):
    the skin point under each breast's piece walks `out` m along the surface, away from the body's middle (negative:
    towards it), the piece follows as a rigid body and every vertex keeps its own height. Then a fit from the target body
    to itself clears the body shapes the game shows there.
    ponytail: a second small fit, because fit2.shift_pieces only knows up; one walk for both once fit2 takes it"""
    import fit2

    cut = np.cumsum([len(Q) for Q in Qs])[:-1]
    Y0, bt = np.vstack(Qs), fit2.base(tgt)
    pieces = fit2.chest_pieces(Y0, bt)
    F = np.vstack([f + o for f, o in zip(Fs, np.r_[0, cut])]) if all(f is not None for f in Fs) else None
    if not pieces or F is not None and any(m[F].any(1).sum() != m[F].all(1).sum() for m in pieces):
        return False  # (one piece across both breasts: moving its halves apart would tear it)
    Y, turn = Y0.copy(), np.tile(np.eye(3), (len(Y0), 1, 1))
    for m in pieces:
        way = np.array([np.sign(out * Y0[m, 0].mean()), 0.0, 0.0])
        b = fit2.bind(Y0[m].mean(0)[None], bt)
        p0, n0 = b["q"][0], b["n"][0]
        p, n = p0, n0
        for _ in range(int(round(abs(out) / 0.001))):
            t = way - (way @ n) * n
            b = fit2.bind((p + 0.001 * t / max(np.linalg.norm(t), 1e-6))[None], bt)
            p, n = b["q"][0], b["n"][0]
        k = int(m.sum())
        _, q, nz, _ = fit2.height(fit2.rotate(Y0[m] - p0, np.tile(n0, (k, 1)), np.tile(n, (k, 1))) + p, bt)
        Y[m] = q + nz * fit2.height(Y0[m], bt)[0][:, None]
        turn[m] = fit2.rotate(np.eye(3), np.tile(n0, (3, 1)), np.tile(n, (3, 1))).T
    new, more = fit2.fit(np.split(Y, cut), Fs, tgt, tgt, shown, slide_ok=False, ink=ink, lay=False)  # only clears: laid across the dips once already
    sq = info.get("squashed")
    for i, (Q, t) in enumerate(zip(new, np.split(turn, cut))):
        info["rot"][i] = more["rot"][i] @ t @ info["rot"][i]
        info["lifted"][i] = info["lifted"][i] | more["lifted"][i]
        if sq and sq[i] is not None:
            sq[i] = sq[i] + Q - Qs[i]
        Qs[i] = Q
    return True


def refit_lods(
    parts, src, tgt, inner=None, shown=None, extra=0.0, shift=0.0, notes=None, anchor=None, judge=None, ink=True
):
    """Fit 2.0 for the parts of one mesh: parts = [dict(lod, P, F (triangles or None), cap (red channel of the
    garment-support cap paint per vertex, or None), sig (skin weight rows or None))]. Parts of one LOD are solved
    together (shared seams stay closed). shown: target body shapes to clear (default [tgt]). A part may carry
    'delta': its GarmentSupport morph (squashed minus rest); the squashed shape is then made from the rest result
    in the same fit (fit2.squashed). Whether the mesh slides along the skin is decided once, for its first LOD.
    shift: 'Move pasties up / down' in m, or (up, outwards) for 'sideways' too (shift_aside).
    notes: a list that gets 'shifted' (a small chest piece was moved), 'slide: too big' (sliding skipped).
    anchor: (points, moves) of a hard part of the outfit this mesh must stay on (fit2.attach).
    ink: keep the garment over the target's tattoo / scar decal layer (decal_layer); False for a skin mesh.
    -> ([new positions], lifted out of the skin, lifted over the inner layers, [rotation per vertex], rigid parts,
    [original height over the source skin per vertex], [squashed positions or None per part])."""
    import fit2

    out, rots, h0s = [None] * len(parts), [None] * len(parts), [None] * len(parts)
    sqs, slide_ok = [None] * len(parts), None
    pushed = lifted = rigid = 0
    bs = fit2.base(src)
    shift, aside = shift if isinstance(shift, tuple) else (shift, 0.0)
    for lod in sorted({p["lod"] for p in parts}):
        ix = [i for i, p in enumerate(parts) if p["lod"] == lod]
        grp = [parts[i] for i in ix]
        # the source body as the game showed it under this garment: crushed where the garment's cap paint is black
        hv = None
        if any(p.get("cap") is not None for p in grp) and crush_zone(bs).any():
            hv = []
            for p in grp:
                hb = fit2.height(p["P"], bs)[0]
                if p.get("cap") is not None:
                    hb = np.where(
                        p["cap"] < 0.5, fit2.height(p["P"], gs_spec(bs))[0], hb
                    )
                hv.append(hb)
        sig = [p.get("sig") for p in grp]
        Qs, info = fit2.fit(
            [p["P"] for p in grp],
            [p.get("F") for p in grp],
            src,
            tgt,
            shown,
            hv,
            sig if all(x is not None for x in sig) else None,
            extra,
            shift,
            [p.get("delta") for p in grp],
            slide_ok,
            anchor,
            judge,
            decal_layer(tgt) if ink else None,
        )
        if notes is not None and info.get("attached") and lod == min(p["lod"] for p in parts):
            notes.append(("attached", info["attached"]))
        if slide_ok is None and all(p.get("F") is not None for p in grp):
            slide_ok = info["slid"] is True  # the other LODs of this mesh follow
        if aside and shift_aside([p["P"] for p in grp], Qs, [p.get("F") for p in grp], info, tgt, shown, aside, decal_layer(tgt) if ink else None):
            info["shifted"] = True
        if notes is not None and info.get("shifted"):
            notes.append("shifted")
        if (
            notes is not None
            and info.get("slid") == "too big"
            and "slide: too big" not in notes
        ):
            notes.append("slide: too big")
        sq = info.get("squashed") or [None] * len(ix)
        rigid += info["rigid"]
        before = [Q.copy() for Q in Qs] if inner else None
        if inner and LAYER_MESH and all(p.get("F") is not None for p in grp):
            was = (inner.get("before") or {}).get(lod if lod in inner else 1)
            lifted += layer_push_mesh(
                Qs, [p["F"] for p in grp], inner.get(lod, inner.get(1)), tgt,
                before=None if was is None else ([p["P"] for p in grp], was, src),
            )
        elif inner:
            for Q in Qs:
                lifted += layer_push(Q, inner.get(lod, inner.get(1)), tgt)
        over = (inner or {}).get("over")
        if over and over[0] and all(p.get("F") is not None for p in grp):
            Q1, P1 = (o.get(lod, o.get(1)) for o in over)
            if Q1 is not None:
                layer_tuck(Qs, [p["F"] for p in grp], [p["P"] for p in grp], Q1, P1, src, tgt)
        for k, (i, Q, m, r, h, g) in enumerate(
            zip(ix, Qs, info["lifted"], info["rot"], info["h0"], sq)
        ):
            if (
                inner and g is not None
            ):  # the squashed shape is lifted over the inner layers by the same amount
                g += Q - before[k]
            out[i], rots[i], h0s[i], sqs[i] = Q, r, h, g
            pushed += int(m.sum())
    return out, pushed, lifted, rots, rigid, h0s, sqs


def refit_parts(parts, src, tgt, inner=None, also=None):
    """The refit of the parts of one mesh without connectivity (the own mesh reader): parts = [(LOD key,
    positions)], inner = {LOD key: inner layer positions} (a LOD the inner layers lack uses their LOD 1).
    -> ([new positions], pushed out of the skin, lifted over the inner layers)."""
    if ENGINE == 2:
        shown = [tgt] + ([also] if also else []) + with_shells(tgt)
        r = refit_lods([dict(lod=lod, P=P) for lod, P in parts], src, tgt, inner, shown)
        return r[0], r[1], r[2]
    out, pushed, lifted = [], 0, 0
    for lod, P in parts:
        Q, n = move(P, src, tgt, also=also)
        if inner:
            lifted += layer_push(Q, inner.get(lod, inner.get(1)), tgt)
        out.append(Q)
        pushed += n
    return out, pushed, lifted


def lod_of(name):
    """LOD number of a WolvenKit glb mesh name ('submesh_00_LOD_1' -> 1)."""
    m = re.search(r"LOD_(\d+)", name or "")
    return int(m.group(1)) if m else 1


CAP, GSW = "_GARMENTSUPPORTCAP", "_GARMENTSUPPORTWEIGHT"


def save_glb(out, d, j):
    jb = json.dumps(j, separators=(",", ":")).encode()
    jb += b" " * ((4 - len(jb) % 4) % 4)
    rest = d[20 + struct.unpack_from("<I", d, 12)[0] :]
    body = struct.pack("<II", len(jb), 0x4E4F534A) + jb + rest
    open(out, "wb").write(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)


def skin_rows(sigs, ns):
    """Skin weight rows of the primitives of one mesh, one width for all (primitives can have 4 or 8 influences).
    An unskinned primitive (None) gets NaN rows: it is never part of a rigid piece, and the other primitives' rigid
    pieces are still found. All unskinned: None for all (no rigid detection)."""
    k = max((s.shape[1] for s in sigs if s is not None), default=0)
    if not k:
        return [None] * len(sigs)
    return [
        np.full((n, k), np.nan) if s is None else np.hstack([s, np.zeros((len(s), k - s.shape[1]))])
        for s, n in zip(sigs, ns)
    ]


def refit_glb(
    gar,
    out,
    src,
    tgt,
    inner=None,
    weights=False,
    also=None,
    shown=None,
    red_cap=False,
    stats=None,
    extra=0.0,
    shift=0.0,
    ink=True,
    anchor=None,
    judge=None,
):
    """The refit of a WolvenKit glb export. POSITION changes (and with weights=True the skin weights near the body,
    copy_weights); indices and UVs stay identical. Fit 2.0 also turns NORMAL / TANGENT with the surface and can
    paint the garment-support cap red over the part of the body its GarmentSupport key moves (red_cap: the garment
    then leaves the body there as it is, so the body keeps the shape the garment is fit to).
    The GarmentSupport morph (the squashed shape the game shows while another layer is worn over the garment) is
    refit too: its delta is made again from the refit squashed shape, fit to the target body as it shows crushed.
    shown: target body shapes the rest shape must clear (default: tgt and `also`).
    extra: 'Adjust room at the chest' in m (fit2.chest_room; the squashed shape gets the same lift), fit 2.0 only.
    ink: clear the target's tattoo / scar decal layer (refit_lods).
    stats: a dict that gets the fit report (fit2.report) of the highest LOD, 'hard' (share of its vertices in parts
    that move as one stiff piece) and 'attached' (vertices held to a hard part, see anchor).
    anchor: (points, moves) of a hard part of the same outfit the mesh touches (fit2.attach).
    -> (vertices, pushed out of the skin, lifted over inner layers, [(LOD, new positions)], vertices that got the
    body's weights, primitives whose garment support was refit)."""
    if ENGINE == 2:
        import fit2

        fit2.REPAIR_FOR[0] = os.path.basename(out)
    d, j, b = load(gar)
    prims = [(lod_of(m.get("name")), pr) for m in j["meshes"] for pr in m["primitives"]]
    gsk = {  # primitive id -> index of its GarmentSupport morph target
        id(pr): m["extras"]["targetNames"].index("GarmentSupport")
        for m in j["meshes"]
        if "GarmentSupport" in (m.get("extras") or {}).get("targetNames", [])
        for pr in m["primitives"]
        if pr.get("targets")
    }
    acc = [(lod, pr["attributes"]["POSITION"]) for lod, pr in prims]
    parts = [(lod, read(d, j, b, ai)) for lod, ai in acc]
    copied = gs = 0
    if ENGINE != 2:
        Qs, inside, lifted = refit_parts(parts, src, tgt, inner, also)
        for (_, ai), (_, pr), (_, P), Q in zip(acc, prims, parts, Qs):
            if id(pr) in gsk and gsk[id(pr)] < len(pr["targets"]):
                ti = pr["targets"][gsk[id(pr)]].get("POSITION")
                if ti is not None:
                    D = read(d, j, b, ti)
                    write(d, j, b, ti, move(P + D, src, tgt, also=also)[0] - Q)
                    gs += 1
            write(d, j, b, ai, Q)
            if weights:
                copied += copy_weights(d, j, b, pr, Q, tgt)
    else:
        import fit2

        full = []
        for (lod, pr), (_, P) in zip(prims, parts):
            at = pr["attributes"]
            sk = prim_skin(d, j, b, pr)
            full.append(
                dict(
                    lod=lod,
                    P=P,
                    F=read_index(d, j, b, pr["indices"]).reshape(-1, 3)
                    if "indices" in pr
                    else None,
                    cap=read_vals(d, j, b, at[CAP])[:, 0] if CAP in at else None,
                    sig=np.hstack([sk[0], sk[1]]) if sk else None,
                )
            )
        for p, s in zip(full, skin_rows([p["sig"] for p in full], [len(p["P"]) for p in full])):
            p["sig"] = s
        shown = shown or ([tgt] + ([also] if also else []))
        # the squashed (GarmentSupport) shape comes out of the same fit as the rest shape: rest result + the author's
        # squash delta turned with the surface, kept above the target body as it shows crushed (fit2.squashed)
        sq = [
            (i, pr["targets"][gsk[id(pr)]].get("POSITION"))
            for i, (_, pr) in enumerate(prims)
            if id(pr) in gsk and gsk[id(pr)] < len(pr["targets"])
        ]
        sq = [(i, ti) for i, ti in sq if ti is not None]
        for i, ti in sq:
            full[i]["delta"] = read(d, j, b, ti)
        notes = []
        Qs, inside, lifted, rots, rigid, h0s, sqs = refit_lods(
            full, src, tgt, inner, shown, extra, shift, notes, anchor, judge, ink
        )
        if stats is not None:
            stats["attached"] = sum(n for x, n in (y for y in notes if isinstance(y, tuple)) if x == "attached")
            top = [p for p in full if p["lod"] == min(q["lod"] for q in full)]
            if all(p["F"] is not None and p["sig"] is not None for p in top):
                o = np.cumsum([0] + [len(p["P"]) for p in top])
                X, inv, E = fit2.weld(np.vstack([p["P"] for p in top]), np.vstack([p["F"] + o[i] for i, p in enumerate(top)]))
                first = np.zeros(len(X), np.int64)
                first[inv[::-1]] = np.arange(len(inv))[::-1]
                lab, rig = fit2.rigid_parts(len(X), E, np.vstack([p["sig"] for p in top])[first])
                stats["hard"] = float(np.isin(lab, rig).mean())
        if stats is not None:
            if "shifted" in notes:
                stats["shifted"] = True
            if "slide: too big" in notes:
                stats["slide_skipped"] = True
        for i, ti in sq:
            if sqs[i] is not None:
                write(d, j, b, ti, sqs[i] - Qs[i])
                gs += 1
        zone = crush_zone(fit2.base(tgt)) if red_cap else None
        for (_, ai), (_, pr), Q, Rm in zip(acc, prims, Qs, rots):
            at = pr["attributes"]
            write(d, j, b, ai, Q)
            for k in ("NORMAL", "TANGENT"):
                if k in at:
                    V = read(d, j, b, at[k])
                    V[:, :3] = np.einsum("nij,nj->ni", Rm, V[:, :3])
                    write(d, j, b, at[k], V)
            if red_cap and CAP in at and zone.any():
                # red where the vertex sits over the part of the body its GarmentSupport key moves
                fv = skin_height(Q, fit2.base(tgt), faces=True)[3]
                C = read_vals(d, j, b, at[CAP])
                C[zone[fv].any(1), 0] = 1.0
                write_vals(d, j, b, at[CAP], C)
            if weights:
                copied += copy_weights(d, j, b, pr, Q, tgt)
        if stats is not None:
            top = min(p["lod"] for p in full)
            l1 = [i for i, p in enumerate(full) if p["lod"] == top]
            foot = fit2.on_foot(np.concatenate([full[i]["P"] for i in l1]), np.concatenate([h0s[i] for i in l1]))
            stats.update(
                fit2.report(
                    [full[i]["P"] for i in l1],
                    [Qs[i] for i in l1],
                    [full[i]["F"] for i in l1],
                    [h0s[i] for i in l1],
                    fit2.with_legs(shown, tgt, foot),
                )
            )
            stats["rigid"] = rigid
    save_glb(out, d, j)
    return (
        sum(len(P) for _, P in parts),
        inside,
        lifted,
        [(lod, Q) for (lod, _), Q in zip(parts, Qs)],
        copied,
        gs,
    )


def glb_points(glb):
    d, j, b = load(glb)
    return np.vstack(
        [
            read(d, j, b, pr["attributes"]["POSITION"])
            for m in j["meshes"]
            for pr in m["primitives"]
        ]
    )


_TREES = {}


def far_from_body(pts, cages):
    """True for glasses, hats, props: fewer than 20 vertices within 3 cm of the source or target body. They look
    the same on every body, so they are left alone.
    ponytail: no 'which body was this made for' guess from the geometry. Angel and EVE are too close to vanilla for a
    distance test to tell them apart reliably (tested 2026-11); the user picks the source body (pre-filled from the
    file name)."""
    near = np.zeros(len(pts), bool)
    for c in cages:
        if c not in _TREES:
            _TREES[c] = cKDTree(body_points(c)[0])
        near |= _TREES[c].query(pts)[0] < 0.03
    return near.sum() < 20


# ---------------- rebuilding meshes WolvenKit wrote badly ----------------


def spans(h):
    out = []
    for c in h["renderChunkInfos"]:
        cv = c["chunkVertices"]
        el = cv["vertexLayout"]["elements"]["Elements"][0]
        assert (
            el["usage"] == "PS_Position"
            and el["type"] == "PT_Short4N"
            and el["streamIndex"] == 0
        )
        out.append(
            (
                cv["byteOffsets"]["Elements"][0],
                cv["vertexLayout"]["slotStrides"]["Elements"][0],
                c["numVertices"],
            )
        )
    return out


def get_pos(buf, sp, qs, qo):
    raw = np.frombuffer(bytes(buf), np.uint8)
    out = []
    for o, s, n in sp:
        idx = o + np.arange(n)[:, None] * s + np.arange(6)[None, :]
        out.append(raw[idx].reshape(n, 6).view("<i2").astype(np.float64))
    return np.vstack(out) / 32767.0 * qs + qo


def to_glb(P):  # mesh space -> WolvenKit glb space (x, z, -y)
    return np.stack([P[:, 0], P[:, 2], -P[:, 1]], 1)


def from_glb_space(G):
    return np.stack([G[:, 0], -G[:, 2], G[:, 1]], 1)


def glb_pos(p):
    """Positions per primitive in mesh space (WolvenKit glb = (x, z, -y))."""
    d, j, b = load(p)
    g = [
        read(d, j, b, pr["attributes"]["POSITION"])
        for m in j["meshes"]
        for pr in m["primitives"]
    ]
    return [from_glb_space(x) for x in g]


def splice(new, orig, override):
    """new CR2W with buffer i := oo2ext(override[i]); undecodable others := orig's buffer i (same memSize)."""
    import zlib

    oend, toff, ents = rdar.cr2w_bufs(new)
    _, _, oents = rdar.cr2w_bufs(orig)
    out = bytearray(new[:oend])
    for i, e in enumerate(ents):
        comp = new[e[2] : e[2] + e[3]]
        if i in override:
            raw = override[i]
            assert e[4] == len(raw), "buffer %d size %d != %d" % (i, e[4], len(raw))
            z = b"KARK" + struct.pack("<I", len(raw)) + rdar.oodle_kraken(raw)
            comp = z if len(z) < len(raw) else raw
        elif not (len(comp) == e[4] or rdar.game_ok(comp, e[4])):
            o = oents[i]
            assert o[4] == e[4], "buffer %d size changed, cannot transplant" % i
            comp = orig[o[2] : o[2] + o[3]]
        e[2], e[3], e[5] = len(out), len(comp), zlib.crc32(comp)
        out += comp
    tb = b"".join(struct.pack("<IIIIII", *e) for e in ents)
    out[toff : toff + len(tb)] = tb
    struct.pack_into("<I", out, 40 + 5 * 12 + 8, zlib.crc32(tb))
    struct.pack_into("<I", out, 28, len(out))
    struct.pack_into("<I", out, 32, 0xDEADBEEF)
    struct.pack_into("<I", out, 32, zlib.crc32(bytes(out[:160])))
    return bytes(out)


def strip(o):  # JSON compare: no HandleIds, floats at float32 precision
    if isinstance(o, float):
        return float(np.float32(o))
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k != "HandleId"}
    return [strip(v) for v in o] if isinstance(o, list) else o


def put_rig(rc, h, buf, sp, old, new):
    """For from_glb: a refit for the other V (posed) also writes glb new's bones and its normals and tangents (they turn
    by up to 20 degrees with the bones) over glb old's into the mesh JSON rc (its header h) and render buffer buf.
    Any other refit: nothing."""
    if not new[1].get("skins"):
        return
    a, bones = bind_pose(*old), bind_pose(*new)
    if all(np.abs(a[n] - bones[n]).max() < 1e-4 for n in a):
        return
    for i, n in enumerate(x["$value"] for x in rc["boneNames"]):
        X, Z, Y, W = from_glb_space(np.linalg.inv(bones[n])[:, :3])
        for row, v in zip("XYZW", (X, -Y, Z, W)):
            rc["boneRigMatrices"][i][row].update({k: float(np.float32(f)) for k, f in zip("XYZ", v)})
        h["bonePositions"][i].update({k: float(np.float32(f)) for k, f in zip("XYZ", from_glb_space(bones[n][3:, :3])[0])})
    prims = lambda j: [pr["attributes"] for m in j["meshes"] for pr in m["primitives"]]
    for c, (_, _, n), at0, at1 in zip(h["renderChunkInfos"], sp, prims(old[1]), prims(new[1])):
        cv = c["chunkVertices"]
        els = [e for e in cv["vertexLayout"]["elements"]["Elements"] if e["usage"] in ("PS_Normal", "PS_Tangent")]
        if any(e["type"] != "PT_Dec4" for e in els) or len({e["streamIndex"] for e in els}) != 1:
            continue
        s = els[0]["streamIndex"]
        start, step = cv["byteOffsets"]["Elements"][s], cv["vertexLayout"]["slotStrides"]["Elements"][s]
        if step != 4 * len(els):  # something else in this stream: where the normals are is not known
            continue
        for k, e in enumerate(els):
            key = {"PS_Normal": "NORMAL", "PS_Tangent": "TANGENT"}[e["usage"]]
            if key not in at0 or key not in at1:
                continue
            ix = (start + 4 * k + np.arange(n)[:, None] * step + np.arange(4)[None]).ravel()
            raw = np.frombuffer(buf, np.uint8)
            u = raw[ix].view("<u4")
            was = np.stack([(u >> b) & 1023 for b in (0, 10, 20)], 1) / 511.5 - 1
            if np.percentile(np.abs(was - from_glb_space(read(*old, at0[key])[:, :3])).max(1), 90) > 0.02:
                continue  # not stored the way this reads it: left as it is
            q = np.clip(np.round((from_glb_space(read(*new, at1[key])[:, :3]) + 1) * 511.5), 0, 1023).astype("<u4")
            raw[ix] = (q[:, 0] | q[:, 1] << 10 | q[:, 2] << 20 | u & 0xC0000000).astype("<u4").view(np.uint8)


def from_glb(sm, g, tg, tmp, wk, game):
    """Refit CR2W bytes for source mesh file sm: the positions of refit glb tg (g = WolvenKit export of sm) written
    straight into sm's render buffer and compressed with the game's own Oodle. Verified by a WolvenKit round trip."""
    for x in ("json", "new", "chk"):
        os.makedirs(os.path.join(tmp, x), exist_ok=True)
    jd = os.path.join(tmp, "json")
    run([wk, "convert", "serialize", sm, "-o", jd], game)
    jp = os.path.join(jd, os.path.basename(sm) + ".json")
    js = json.load(open(jp, encoding="utf-8-sig"))
    rc = js["Data"]["RootChunk"]
    rb = rc["renderResourceBlob"]["Data"]
    h = rb["header"]
    buf0 = base64.b64decode(rb["renderBuffer"]["Bytes"])
    buf = bytearray(buf0)
    sp = spans(h)
    qs = np.array([h["quantizationScale"][k] for k in "XYZ"])
    qo = np.array([h["quantizationOffset"][k] for k in "XYZ"])
    P0, G0, G1 = get_pos(buf, sp, qs, qo), glb_pos(g), glb_pos(tg)
    assert [len(x) for x in G0] == [n for _, _, n in sp], (
        "glb primitives != render chunks"
    )
    assert np.abs(np.vstack(G0) - P0).max() <= qs.max() / 32767 * 2 + 1e-5, (
        "glb vertex order != buffer"
    )
    Q = np.vstack(G1)
    lo, hi = Q.min(0), Q.max(0)
    if (np.abs((Q - qo) / qs) > 1.0).any():  # bounds grew: new quantization
        qo = ((lo + hi) / 2).astype(np.float32).astype(np.float64)
        qs = (
            (np.maximum((hi - lo) / 2, 1e-6) * 1.001)
            .astype(np.float32)
            .astype(np.float64)
        )
        for i, k in enumerate("XYZ"):
            h["quantizationOffset"][k], h["quantizationScale"][k] = (
                float(qo[i]),
                float(qs[i]),
            )
    qi = np.clip(np.round((Q - qo) / qs * 32767.0), -32767, 32767).astype("<i2")
    i = 0
    for o, s, n in sp:
        for v in range(n):
            struct.pack_into("<3h", buf, o + v * s, *qi[i])
            i += 1
    put_rig(rc, h, buf, sp, load(g), load(tg))
    rb["renderBuffer"]["Bytes"] = base64.b64encode(bytes(buf)).decode()
    bb = rc["boundingBox"]
    for ix, k in enumerate("XYZ"):
        bb["Min"][k] = float(min(bb["Min"][k], lo[ix]))
        bb["Max"][k] = float(max(bb["Max"][k], hi[ix]))
    json.dump(js, open(jp, "w", encoding="utf-8"), indent=1)
    nd = os.path.join(tmp, "new")
    run([wk, "convert", "deserialize", jp, "-o", nd], game)
    orig = open(sm, "rb").read()
    _, _, oents = rdar.cr2w_bufs(orig)
    ridx = [
        k
        for k, e in enumerate(oents)
        if e[4] == len(buf0) and rdar.seg_raw(orig[e[2] : e[2] + e[3]], e[4]) == buf0
    ]
    assert len(ridx) == 1, "render buffer not found in source"
    fixed = splice(
        open(os.path.join(nd, os.path.basename(sm)), "rb").read(),
        orig,
        {ridx[0]: bytes(buf)},
    )
    chk = os.path.join(tmp, "chk")
    open(os.path.join(chk, os.path.basename(sm)), "wb").write(fixed)
    run(
        [
            wk,
            "convert",
            "serialize",
            os.path.join(chk, os.path.basename(sm)),
            "-o",
            chk,
        ],
        game,
    )
    back = json.load(
        open(os.path.join(chk, os.path.basename(sm) + ".json"), encoding="utf-8-sig")
    )
    assert strip(back["Data"]) == strip(js["Data"]), "round trip differs"
    return fixed


def repair_buffers(done, meshes, pack, glbs, work, wk, game, log, skipped, moves=False):
    """WolvenKit 9.1.1 import can write big buffers (> ~1.4 MB) the game can't decode. Rebuild only those meshes;
    a mesh that can't be rebuilt is dropped (listed as skipped). The rebuild writes positions only: moves=True
    (copied skin weights) says so in the log."""
    import tempfile

    say = step(log, STEPS[6], len(done))
    for n, (s, t) in enumerate(list(done)):
        say(n)
        p = os.path.join(pack, t)
        if t not in glbs or not rdar.bad_buffers(*rdar.loose_mesh(p), meshes[s]):
            continue
        log(
            "  WolvenKit wrote a broken big buffer in %s; rebuilding it directly%s ..."
            % (os.path.basename(t), " (its movement can't be copied)" if moves else "")
        )
        tmp = tempfile.mkdtemp(prefix="fix_", dir=work)
        try:
            open(p, "wb").write(from_glb(meshes[s], *glbs[t], tmp, wk, game))
            assert not rdar.bad_buffers(*rdar.loose_mesh(p), meshes[s])
        except Exception as e:
            if stopped():
                raise
            os.remove(p)
            done.remove((s, t))
            skipped.append((s, "could not be rebuilt safely (%s)" % str(e)[:200]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------- meshes WolvenKit can't read: own reader ----------------


class OwnMesh:
    """A .mesh read without WolvenKit, for files it can't read (e.g. game 1.6-era meshes whose material list it trips
    over). Only what the refit needs is parsed: the CR2W name/export tables, CMesh.boundingBox and the render blob
    header (quantization, chunk vertex counts/offsets/strides). Every other property, the material list included, is
    skipped by its stored size. Positions (Short4N) are decoded in mesh space; with_positions() writes new ones into a
    copy of the same render buffer (same size, same layout) and patches header floats in place, so nothing but the
    position xyz shorts, those floats and the buffer table can change (checked in own_refit)."""

    def __init__(self, data):
        d = self.d = bytes(data)
        assert d[:4] == b"CR2W", "not CR2W"
        tabs = [struct.unpack_from("<III", d, 40 + 12 * i) for i in range(10)]
        self.names = []
        for i in range(tabs[1][1]):
            o = tabs[0][0] + struct.unpack_from("<I", d, tabs[1][0] + 8 * i)[0]
            self.names.append(d[o : d.index(b"\0", o)].decode("latin-1"))
        ex = {}
        for i in range(tabs[4][1]):
            e = struct.unpack_from("<HHIIIII", d, tabs[4][0] + 24 * i)
            ex.setdefault(self.names[e[0]], []).append(e[4])
        assert len(ex.get("CMesh", ())) == len(ex.get("rendRenderMeshBlob", ())) == 1, (
            "not a plain mesh"
        )
        mesh = self.struct(ex["CMesh"][0])[0]
        blob = self.struct(ex["rendRenderMeshBlob"][0])[0]
        h = self.struct(blob["header"][1])[0]
        self.qs, self.qs_at = self.vec(h.get("quantizationScale"))
        self.qo, _ = self.vec(h.get("quantizationOffset"))
        bb = self.struct(mesh["boundingBox"][1])[0] if "boundingBox" in mesh else {}
        self.bmin, self.bmin_at = self.vec(bb.get("Min"))
        self.bmax, self.bmax_at = self.vec(bb.get("Max"))
        self.spans = []  # (byte offset of the first position, stride, vertex count) per render chunk
        self.lods = []  # LOD number per render chunk
        for c in self.array(h["renderChunkInfos"]):
            cv = self.struct(c["chunkVertices"][1])[0]
            vl = self.struct(cv["vertexLayout"][1])[0]
            el = self.array(vl["elements"])[0]
            use, typ = (self.names[self.num(el, k, "H")] for k in ("usage", "type"))
            assert (use, typ, self.num(el, "streamIndex", "B")) == (
                "PS_Position",
                "PT_Short4N",
                0,
            ), "positions stored as %s %s" % (use, typ)
            off = self.nums(cv.get("byteOffsets"), "I")
            stride = self.nums(vl.get("slotStrides"), "B")
            self.spans.append(
                (off[0] if off else 0, stride[0], self.num(c, "numVertices", "H"))
            )
            lm = self.num(c, "lodMask", "B")  # lowest LOD bit = WolvenKit's LOD_<n>
            self.lods.append((lm & -lm).bit_length() or 1)
        assert self.spans and (self.qs > 0).all(), "no render chunks"
        self.bidx = (
            struct.unpack_from("<I", d, blob["renderBuffer"][1])[0] & 0xFFFF
        ) - 1
        e = rdar.buf_table(d)[self.bidx]
        self.buf = rdar.seg_raw(d[e[2] : e[2] + e[3]], e[4])
        assert all(
            o + (n - 1) * s + 6 <= len(self.buf) for o, s, n in self.spans if n
        ), "chunk outside the buffer"

    # CR2W value encoding: a struct is 0x00, then (u16 name, u16 type, u32 size incl. itself, value)*, then u16 0;
    # properties at their default value are not stored. Arrays and static arrays: u32 count + elements.
    def struct(self, o):
        assert self.d[o] == 0, "struct expected at %d" % o
        o, out = o + 1, {}
        while True:
            n, t = struct.unpack_from("<HH", self.d, o)
            if n == 0:
                return out, o + 2
            sz = struct.unpack_from("<I", self.d, o + 4)[0]
            out[self.names[n]] = (self.names[t], o + 8, sz - 4)
            o += 4 + sz

    def array(self, p):
        o, out = p[1] + 4, []
        for _ in range(struct.unpack_from("<I", self.d, p[1])[0]):
            s, o = self.struct(o)
            out.append(s)
        return out

    def num(self, s, k, f):
        return struct.unpack_from("<" + f, self.d, s[k][1])[0] if k in s else 0

    def nums(self, p, f):
        if not p:
            return []
        n = struct.unpack_from("<I", self.d, p[1])[0]
        return list(struct.unpack_from("<%d%s" % (n, f), self.d, p[1] + 4))

    def vec(
        self, p
    ):  # Vector4 -> (xyz, file offset of each float, None when stored as default 0)
        s = self.struct(p[1])[0] if p else {}
        at = [s[k][1] if k in s else None for k in "XYZ"]
        return np.array(
            [struct.unpack_from("<f", self.d, a)[0] if a else 0.0 for a in at]
        ), at

    def positions(self):
        """Mesh-space positions of all render chunks, stacked in chunk order (= WolvenKit's glb primitive order)."""
        return get_pos(self.buf, self.spans, self.qs, self.qo)

    def pos_bytes(self):
        """Indexes into the render buffer of every position x/y/z byte, in vertex order."""
        return np.concatenate(
            [
                (o + np.arange(n)[:, None] * s + np.arange(6)[None, :]).ravel()
                for o, s, n in self.spans
            ]
        )

    def with_positions(self, Q):
        """CR2W bytes with mesh-space positions Q written into the render buffer (Kraken-compressed with the game's
        Oodle). The quantization offset never changes; a scale axis grows only when Q leaves its range. The bounding
        box only grows, and only where Q goes beyond both the stored box and the source vertices (some old files
        have a box that doesn't hold their own vertices; it stays as it was).
        ponytail: a bounding-box axis stored as default 0 is left as it is (culling margin only)."""
        d = bytearray(self.d)
        qs = self.qs.copy()
        for i in np.nonzero(np.abs(Q - self.qo).max(0) > qs * (1 + 1e-6))[0]:
            qs[i] = float(np.float32(np.abs(Q[:, i] - self.qo[i]).max() * 1.001))
            struct.pack_into("<f", d, self.qs_at[i], qs[i])
        P = self.positions()
        lo, hi = Q.min(0), Q.max(0)
        blo, bhi = np.minimum(self.bmin, P.min(0)), np.maximum(self.bmax, P.max(0))
        for i in range(3):
            if lo[i] < blo[i] and self.bmin_at[i]:
                struct.pack_into("<f", d, self.bmin_at[i], lo[i])
            if hi[i] > bhi[i] and self.bmax_at[i]:
                struct.pack_into("<f", d, self.bmax_at[i], hi[i])
        qi = np.clip(np.round((Q - self.qo) / qs * 32767.0), -32767, 32767).astype(
            "<i2"
        )
        buf = np.frombuffer(bytearray(self.buf), np.uint8)
        buf[self.pos_bytes()] = qi.view(np.uint8).ravel()
        return splice(bytes(d), bytes(d), {self.bidx: buf.tobytes()})


def cr2w_content(d):
    """(objects part with the header CRC and the buffer table's offsets/stored sizes/CRCs zeroed, [decoded buffers]):
    what must stay equal when only the compression of a buffer changes."""
    oend, toff, ents = rdar.cr2w_bufs(d)
    h = bytearray(d[:oend])
    h[28:36] = bytes(8)
    h[40 + 5 * 12 + 8 : 40 + 5 * 12 + 12] = bytes(4)
    for i in range(len(ents)):
        h[toff + 24 * i + 8 : toff + 24 * i + 16] = bytes(8)
        h[toff + 24 * i + 20 : toff + 24 * i + 24] = bytes(4)
    return bytes(h), [rdar.seg_raw(d[e[2] : e[2] + e[3]], e[4]) for e in ents]


def own_refit(m, Q):
    """m.with_positions(Q) after proving the writer on this exact file: the unchanged positions must give back the
    same content byte for byte (save(load(x)) == x). The result is re-read: it may differ from the source only in
    the position bytes and the header floats that were patched, and every position is within half a quantization
    step of Q."""
    assert cr2w_content(m.with_positions(m.positions())) == cr2w_content(m.d), (
        "round trip not byte-exact"
    )
    new = m.with_positions(Q)
    (h0, b0), (h1, b1) = cr2w_content(m.d), cr2w_content(new)
    floats = {a + k for a in m.qs_at + m.bmin_at + m.bmax_at if a for k in range(4)}
    assert len(h0) == len(h1) and all(
        i in floats for i in range(len(h0)) if h0[i] != h1[i]
    ), "header changed"
    assert len(b0) == len(b1) and all(
        x == y for i, (x, y) in enumerate(zip(b0, b1)) if i != m.bidx
    )
    r0, r1 = np.frombuffer(b0[m.bidx], np.uint8), np.frombuffer(b1[m.bidx], np.uint8)
    keep = np.ones(len(r0), bool)
    keep[m.pos_bytes()] = False
    assert len(r0) == len(r1) and (r0[keep] == r1[keep]).all(), (
        "render buffer changed outside the positions"
    )
    m2 = OwnMesh(new)
    assert (np.abs(m2.positions() - Q) <= m2.qs / 32767.0 * 0.5 + 1e-6).all(), (
        "positions not written"
    )
    return new


# ---------------- ArchiveXL .xl files: which meshes get their materials at load time ----------------
#
# Many outfits keep the materials and appearances of all their body versions in one small mesh and let ArchiveXL add
# them when the game loads a mesh:  resource: patch: {materials.mesh: [base_body.mesh, ebb.mesh, ...]}
# ArchiveXL looks a mesh up in that list by its exact path. A refit written to a new path (..._eve.mesh) is not in the
# list, so it has no appearances at all, and the game crashes when the item is put on (ArchiveXL's log: 'Mesh ... has
# no appearances and will crash the game when used'). The refit therefore comes with its own .xl that adds the new
# paths to the same patches (ArchiveXL adds the lists of all .xl files together).


def xl_text(f):
    """An .xl file's text: UTF-8, or Windows-1252 when it isn't valid UTF-8 (never replacement characters)."""
    b = open(f, "rb").read()
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp1252", "replace")


def xl_files(paths, meshes=None):
    """The outfit's .xl files: the ones in the folders of the given files (this tool's own refit .xl files left out).
    meshes: the outfit's mesh paths. With them, a folder full of other mods' .xl files (an .archive picked in the
    game's mod folder) is cut down to the files named like one of the given files or mentioning one of the meshes,
    so only those are parsed."""
    out = []
    for d in sorted({os.path.dirname(os.path.abspath(p)) for p in paths}):
        stems = {
            os.path.splitext(os.path.basename(p))[0].lower()
            for p in paths
            if os.path.dirname(os.path.abspath(p)) == d
        }
        for f in sorted(glob.glob(os.path.join(glob.escape(d), "*.xl"))):
            name = os.path.basename(f)
            if REFIT_NAME.match(name):
                continue
            stem = re.sub(r"(\.archive)?\.xl$", "", name.lower())
            if meshes is None or stem in stems:
                out.append(f)
                continue
            try:
                text = rdar.low(re.sub(r"[\\/]+", r"\\", xl_text(f)))
            except OSError:
                continue
            if any(k in text for k in meshes):
                out.append(f)
    return out


def _get(n, key):
    """node[key] as yaml-cpp gives it: the first entry with that key."""
    import yaml

    if isinstance(n, yaml.MappingNode):
        for k, v in n.value:
            if isinstance(k, yaml.ScalarNode) and k.value == key:
                return v
    return None


def _pairs(n):
    """(key text, value node) of a mapping, repeated keys included (yaml-cpp keeps them all)."""
    import yaml

    if not isinstance(n, yaml.MappingNode):
        return []
    return [(k.value, v) for k, v in n.value if isinstance(k, yaml.ScalarNode)]


def _seq(n, scalar=False):
    """The texts of a list node; scalar=True: a single text counts as a list of one."""
    import yaml

    if isinstance(n, yaml.SequenceNode):
        return [x.value for x in n.value if isinstance(x, yaml.ScalarNode)]
    return [n.value] if scalar and isinstance(n, yaml.ScalarNode) else []


def _plain(n, left):
    """A node as plain data, every scalar a string (ArchiveXL reads every value as text). left: [how many nodes one file
    may still have]: 400 bytes of repeated parts ('*a') in each other would else fill the memory."""
    import yaml

    left[0] -= 1
    if left[0] < 0:
        raise ValueError("it repeats its parts far too often")
    if isinstance(n, yaml.SequenceNode):
        return [_plain(x, left) for x in n.value]
    if isinstance(n, yaml.MappingNode):
        return {str(_plain(k, left)): _plain(v, left) for k, v in n.value}
    return n.value


def xl_info(files, log=lambda m: None):
    """-> {'files': number of .xl files read, 'unreadable': [names of .xl files that could not be read],
           'noyaml': True when the PyYAML package is missing,
           'patch': [(patch file, {target paths}, props or None, order or None)],
           'link': {path that is only another name: the file it stands for},
           'fix': {path: fix definition}}
    Read the way ArchiveXL does (ResourcePatch / ResourceLink / ResourceMeta Config.cpp, ArchiveXL 1.28): every value
    is text, a key written twice counts twice, `link: {A: B}` makes A another name for B while `link: {A: [B, C]}`
    makes B and C other names for A, a scope name among targets stands for the scope's members, a 'props' that is
    not a list is ignored (the patch then changes everything)."""
    info = {
        "files": 0,
        "unreadable": [],
        "noyaml": False,
        "patch": [],
        "link": {},
        "fix": {},
    }
    if not files:
        return info
    try:
        import yaml
    except ImportError:
        info["noyaml"] = True
        log(
            "  (the outfit's .xl files can't be read: this installation of the tool lacks its PyYAML part)"
        )
        return info
    scopes, raw, links = {}, [], []
    for f in files:
        left = [200000]
        try:
            res = _get(yaml.compose(xl_text(f), Loader=yaml.BaseLoader), "resource")
            got = (
                [],
                [],
                [],
                {},
            )  # scopes, patches, links, fixes of this file: kept only when all of it was read
            for k, v in _pairs(_get(res, "scope")):
                got[0].append(
                    (norm_path(k), {norm_path(x) for x in _seq(v, True) if x})
                )
            for k, v in _pairs(_get(res, "link")):
                if isinstance(v, yaml.ScalarNode):
                    got[2].append(
                        (norm_path(k), norm_path(v.value))
                    )  # the key is the other name
                else:
                    got[2].extend([(norm_path(x), norm_path(k)) for x in _seq(v) if x])
            for k, v in _pairs(_get(res, "copy")):
                got[2].extend(
                    [(norm_path(x), norm_path(k)) for x in _seq(v, True) if x]
                )
            for k, v in _pairs(_get(res, "fix")):
                if isinstance(v, yaml.MappingNode):
                    got[3][norm_path(k)] = _plain(v, left)
            pn = _get(res, "patch")
            ents = (
                [(getattr(_get(e, "source"), "value", None), e) for e in pn.value]
                if isinstance(pn, yaml.SequenceNode)
                else _pairs(pn)
            )
            for src, d in ents:
                if not isinstance(src, str) or not src:
                    continue
                props = order = None
                tg = [] if d.tag == "!exclude" else _seq(d, True)
                if isinstance(d, yaml.MappingNode):
                    props = tuple(_seq(_get(d, "props"))) or None
                    order = getattr(_get(d, "order"), "value", None)
                    order = order if isinstance(order, str) else None
                    tg = [] if d.tag == "!exclude" else _seq(_get(d, "targets"))
                tg = {norm_path(x) for x in tg if x}
                if tg:
                    got[1].append((norm_path(src), tg, props, order))
        except Exception as e:  # one broken .xl never stops the refit; the log names it
            info["unreadable"].append(os.path.basename(f))
            log(
                "  (could not read %s: %s)"
                % (
                    os.path.basename(f),
                    " ".join(str(e).split())[:160] or type(e).__name__,
                )
            )
            continue
        info["files"] += 1
        for k, v in got[0]:
            scopes.setdefault(k, set()).update(v)
        raw += got[1]
        links += got[2]
        info["fix"].update(got[3])

    def members(tg):  # a path that is a scope stands for the scope's members
        for _ in range(8):
            hit = tg & set(scopes)
            if not hit:
                break
            tg = (tg - hit) | {q for h in hit for q in scopes[h] if q != h}
        return tg

    for src, tg, props, order in raw:
        info["patch"].append((src, members(tg) - {src}, props, order))
    for alias, target in links:
        for q in members({alias}):
            if q != target:
                info["link"][q] = target
    return info


def xl_blind(info):
    """Why a mesh without materials of its own can't be given any: the reason the outfit's patches are not known, in
    plain words; None when its .xl files were all read."""
    if info["noyaml"]:
        return (
            "it gets its materials from an .xl file, and this installation of the tool can't read .xl files (its "
            "PyYAML part is missing; get the tool again)"
        )
    if info["unreadable"]:
        return (
            "it gets its materials from an .xl file, and the outfit's %s could not be read (there is a mistake in "
            "it; the line above says where)" % ", ".join(info["unreadable"])
        )
    if not info["files"]:
        return (
            "it gets its materials from the outfit's .xl file, which is not next to the .archive. Add the outfit's "
            "download or its folder instead of the .archive alone"
        )
    return None


def game_archives(game):
    """The game's .archive files, mods first (where another mod's patch file would be), then the game's own."""
    out = []
    for pat in (
        ("archive", "pc", "mod", "**", "*.archive"),
        ("mods", "*", "archives", "*.archive"),
        ("archive", "pc", "ep1", "*.archive"),
        ("archive", "pc", "content", "*.archive"),
    ):
        out += sorted(glob.glob(os.path.join(glob.escape(game), *pat), recursive=True))
    return out


def xl_sources(info, path):
    """The patch files that add appearances to path: every patch that lists it and may change appearances."""
    return [
        src
        for src, tg, props, _ in info["patch"]
        if path in tg and (not props or "appearances" in props)
    ]


def xl_extra(info, done):
    """The .xl text that gives every new path t (done: [(source path s, written path t)]) what ArchiveXL gives s:
    the same patches and the same fix. -> (text or None, the mesh paths it adds to a patch)."""
    patch, fix, added = {}, {}, set()
    for s, t in done:
        s, t = norm_path(s), norm_path(t)
        if s == t:
            continue
        for src, tg, props, order in info["patch"]:
            if s in tg and t not in tg and norm_path(src) != t:  # never a mesh patched from itself
                lst = patch.setdefault((src, props, order), [])
                if t not in lst:
                    lst.append(t)
                added.add(t)
        if s in info["fix"] and t not in info["fix"]:
            fix[t] = info["fix"][s]
    return xl_dump(patch, fix), added


def xl_dump(patch, fix):
    """The .xl text for patches {(patch file, props, order): [mesh paths]} and fixes {path: definition}; None when
    there are none."""
    if not patch and not fix:
        return None
    import yaml

    res = {}
    if (
        patch
        and len({k[0] for k in patch}) == len(patch)
        and not any(k[1] or k[2] is not None for k in patch)
    ):  # the plain form, as the outfits' own .xl files use it
        res["patch"] = {src: tg for (src, _, _), tg in patch.items()}
    elif patch:
        res["patch"] = [
            dict(
                {"source": src, "targets": tg},
                **({"props": list(props)} if props else {}),
                **({"order": order} if order is not None else {}),
            )
            for (src, props, order), tg in patch.items()
        ]
    if fix:
        res["fix"] = fix
    return (
        "# Made by Outfit Refitter. Keep this file next to the refit .archive of the same name.\n"
        "# It gives the refit meshes the materials that the outfit's own .xl file gives the original meshes.\n"
        + yaml.safe_dump(
            {"resource": res},
            default_flow_style=False,
            sort_keys=False,
            width=1000,
            allow_unicode=True,
        )
    )


# ---------------- what must not change in a refit mesh ----------------

MESH_LISTS = (
    "appearances",
    "materialEntries",
    "externalMaterials",
    "localMaterialInstances",
    "preloadExternalMaterials",
    "preloadLocalMaterialInstances",
    "inplaceResources",
)


def mesh_facts(head):
    """What a mesh file holds besides its shape, from the CR2W objects part (no WolvenKit needed):
    -> ({object class: count}, {CMesh list property: element count}, index of the local material buffer or None)."""
    m = OwnMesh.__new__(OwnMesh)  # only its struct reader is used (needs .d and .names)
    d = m.d = bytes(head)
    assert d[:4] == b"CR2W", "not CR2W"
    tabs = [struct.unpack_from("<III", d, 40 + 12 * i) for i in range(10)]
    m.names = []
    for i in range(tabs[1][1]):
        o = tabs[0][0] + struct.unpack_from("<I", d, tabs[1][0] + 8 * i)[0]
        m.names.append(d[o : d.index(b"\0", o)].decode("latin-1"))
    classes, at = {}, {}
    for i in range(tabs[4][1]):
        e = struct.unpack_from("<HHIIIII", d, tabs[4][0] + 24 * i)
        c = m.names[e[0]]
        classes[c] = classes.get(c, 0) + 1
        at.setdefault(c, e[4])
    lists, mat = {k: 0 for k in MESH_LISTS}, None
    if "CMesh" in at:
        mesh = m.struct(at["CMesh"])[0]
        for k in MESH_LISTS:
            if k in mesh:
                lists[k] = struct.unpack_from("<I", d, mesh[k][1])[0]
        if "localMaterialBuffer" in mesh:
            lm = m.struct(mesh["localMaterialBuffer"][1])[0]
            if "rawData" in lm:
                i = struct.unpack_from("<I", d, lm["rawData"][1])[0] & 0xFFFF
                mat = i - 1 if i else None  # buffer numbers start at 1; 0 = no buffer
    return classes, lists, mat


def mat_files(buf):
    """The material files inside a local material buffer -> [object classes of each, or its size when it can't be
    read]. ponytail: split at the 'CR2W' mark (a material's own bytes holding that word would split it wrongly;
    then the refit is refused, not passed)."""
    at = [m.start() for m in re.finditer(b"CR2W", buf)] + [len(buf)]
    out = []
    for i, j in zip(at, at[1:]):
        try:
            out.append(sorted(mesh_facts(buf[i:j])[0].items()))
        except Exception:
            out.append(j - i)
    return out


def mesh_gate(name, new, src, patched):
    """A refit mesh against the mesh it was made from -> what is wrong with it, or None.
    new, src: (CR2W objects part, [(stored buffer, size)]) as rdar.archive_meshes / rdar.loose_mesh give them.
    patched: True when ArchiveXL adds appearances to this path at load time (it is in an .xl patch list).
    Only the shape may differ: the same appearance and material objects, the same list lengths, the same material
    buffer. And a mesh with no appearance of its own that no .xl patch fills in crashes the game when the item is
    put on, so it never leaves the tool."""
    try:
        (c1, l1, m1), (c0, l0, m0) = mesh_facts(new[0]), mesh_facts(src[0])
    except Exception as e:
        return "%s: can't be checked (%s)" % (name, str(e)[:100] or type(e).__name__)
    if l1 != l0:
        return "%s: %s" % (
            name,
            ", ".join(
                "%s %d (original %d)" % (k, l1[k], l0[k])
                for k in MESH_LISTS
                if l1[k] != l0[k]
            ),
        )
    diff = sorted(
        k
        for k in set(c0) | set(c1)
        if c0.get(k, 0) != c1.get(k, 0) and re.search("Appearance|Material", k)
    )
    if diff:
        return "%s: other contents than the original (%s)" % (
            name,
            ", ".join(diff)[:200],
        )
    if (m0 is None) != (m1 is None):
        return "%s: material buffer %s" % (name, "added" if m0 is None else "lost")
    if m0 is not None:
        # WolvenKit writes the material files inside the buffer anew (other checksums, unused names dropped), so the
        # bytes may differ: what must stay is how many material files there are and what objects each one holds
        try:
            a, b = (
                mat_files(rdar.seg_raw(*new[1][m1])),
                mat_files(rdar.seg_raw(*src[1][m0])),
            )
        except Exception:
            a, b = 1, 0
        if a != b:
            return "%s: materials differ from the original" % name
    if not l1["appearances"] and not patched:
        return (
            "%s: no appearances (the game would crash when the item is put on)" % name
        )
    return None


def buffer_gate(arch, src_of, patched=None, tick=lambda n: None):
    """Final check of the packed archive -> list of problems (empty = safe to use).
    src_of: {mesh path in the archive: the mesh file it was made from}.
    patched: the mesh paths that get appearances from an .xl patch (None: appearances are not checked)."""
    r = rdar.Rdar(arch)
    bad = [] if r.crc_ok else ["archive index checksum wrong"]
    for n, (name, head, segs) in enumerate(rdar.archive_meshes(arch)):
        tick(n)
        sm = src_of.get(rdar.low(name))
        if head is None:
            bad.append(name + ": header can't be decoded")
        elif sm and rdar.bad_buffers(head, segs, sm):
            bad.append(
                "%s: buffers %s broken" % (name, rdar.bad_buffers(head, segs, sm))
            )
        elif not sm and not all(ok for _, _, ok, _, _ in rdar.stats(head, segs)):
            bad.append(name + ": buffer can't be decoded")
        elif sm and patched is not None:
            why = mesh_gate(
                name, (head, segs), rdar.loose_mesh(sm), rdar.low(name) in patched
            )
            if why:
                bad.append(why)
    return bad


# ---------------- archives packed without a file-name list ----------------

DEPOT_PATH = re.compile(rb"[A-Za-z0-9_\-\\/.{}]{4,}\.[a-z0-9_]{2,12}")
SIBLING_EXTS = (".mesh", ".ent", ".app", ".mi", ".mlsetup", ".xbm", ".morphtarget")


# ArchiveXL dynamic paths ("*x_{gender}.mesh"): the archive holds the filled-in files, so names are matched for
# every value. ponytail: only the placeholders below; an unknown one leaves the path as it is.
PLACEHOLDERS = {
    "gender": ("w", "m"),
    "camera": ("tpp", "fpp"),
    "feet": ("flat", "lifted", "high", "flat_shoes"),
    "arms": ("base_arms", "mantis_blades", "monowire", "projectile_launcher"),
}


def placeholder_paths(n):
    """Every filled-in version of path n (n itself when it has no known placeholder)."""
    out = [n]
    if "{" not in n:
        return out
    for k, vals in dict(
        PLACEHOLDERS, body=tuple({xl_name(t) for t in bodies()["bodies"]})
    ).items():
        tag = "{%s}" % k
        out = [o.replace(tag, v) for o in out for v in vals] if tag in n else out
    return out


def recover_names(src, arcs):
    r"""Old archives (game 1.6 era) have no file-name list, so WolvenKit unbundles their own files as <hash>.bin
    (vanilla paths it knows are already named). Every depot path mentioned inside the extracted files, the .xl next
    to the archive and the r6\tweaks .yaml is hashed and matched; matched files move to their real path.
    One pass is enough: strings are read from every file, named or not. -> (named, still unnamed)."""
    bins = {}
    for p in glob.glob(os.path.join(src, "*.bin")):
        stem = os.path.splitext(os.path.basename(p))[0]
        if stem.isdigit():
            bins[int(stem)] = p
    texts = []
    for a in arcs:
        d = os.path.dirname(a)
        texts += glob.glob(os.path.join(d, "*.xl"))
        if [x.lower() for x in os.path.normpath(d).split(os.sep)[-3:]] == [
            "archive",
            "pc",
            "mod",
        ]:
            tw = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(d))), "r6", "tweaks"
            )
            texts += glob.glob(os.path.join(tw, "**", "*.y*ml"), recursive=True)
    texts += glob.glob(os.path.join(src, "**", "*"), recursive=True)
    names = {}
    for t in texts:
        if not bins or not os.path.isfile(t):
            continue
        for m in DEPOT_PATH.finditer(open(t, "rb").read()):
            n = m.group().decode("latin-1").lstrip("*").replace("/", "\\").lower()
            for v in placeholder_paths(n):
                h = rdar.fnv(v)
                if h in bins and h not in names:
                    names[h] = v
    # newer files keep their paths only hashed, so nothing points to the meshes in text; authors mostly name a
    # mesh like its .ent / .app (x.ent -> x.mesh). Try every found or mentioned name with the other endings.
    # (Bai Moqing's Outfit: 26 of 26 meshes found this way.)
    stems = {os.path.splitext(n)[0] for n in names.values()} | {
        os.path.splitext(p)[0]
        for p in (
            norm_path(os.path.relpath(f, src))
            for f in glob.glob(os.path.join(src, "**", "*.*"), recursive=True)
        )
        if not p.endswith(".bin")
    }
    for s in stems:
        for ext in SIBLING_EXTS:
            h = rdar.fnv(s + ext)
            if h in bins and h not in names:
                names[h] = s + ext
    found = 0
    for h, n in names.items():
        dst = os.path.normpath(os.path.join(src, n))
        if (  # names come from the download: never let one point outside the folder
            os.path.commonpath([dst, os.path.normpath(src)]) != os.path.normpath(src)
            or rdar.leaves_folder(n)
            or os.path.exists(dst)
        ):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(bins[h], dst)
        found += 1
    return found, len(bins) - found


# ---------------- garment layers: which garment of an outfit is worn over which ----------------

# ArchiveXL / Equipment-EX outfit slots that are clothing layers: (group, garmentOffset = the game's layer order,
# from Equipment-EX's slot list). Torso garments are layered among themselves, legs among themselves (a top can be
# tucked in or worn over the trousers, so inner / middle tops vs legs are left alone), full-body garments with both.
# Outer torso garments (coats, jackets) are worn over every legs garment: a skirt left out of the coat's layering
# pokes through the coat's back where a bigger butt moves the skirt out further than the coat's loose hem
# (pt28 coat over its skirt, vanilla -> EBB + RB, in game in crouch).
OVER_LEGS = ("TorsoOuter", "TorsoAux")
LAYER_SLOTS = {
    "TorsoUnder": ("torso", 120000),
    "TorsoInner": ("torso", 150000),
    "TorsoMiddle": ("torso", 180000),
    "TorsoOuter": ("torso", 210000),
    "TorsoAux": ("torso", 240000),
    "LegsInner": ("legs", 130000),
    "LegsMiddle": ("legs", 160000),
    "LegsOuter": ("legs", 190000),
    "BodyUnder": ("body", 110000),
    "BodyInner": ("body", 140000),
    "BodyMiddle": ("body", 170000),
    "BodyOuter": ("body", 300000),
}
# Items without placementSlots: the slot Equipment-EX gives their base item's equipment area
BASE_SLOT = {
    "GenericInnerChestClothing": "TorsoInner",
    "GenericOuterChestClothing": "TorsoOuter",
    "GenericLegClothing": "LegsMiddle",
}
RECORD = re.compile(r"^(?=\S)[^#\n]*:[ \t]*$", re.M)  # a top-level TweakXL record
DEPOT_REF = re.compile(r'"\$value":\s*"([^"]+\.(?:ent|app|mesh))"', re.I)


def norm_path(p):
    """A depot path the way the game and ArchiveXL hash it (RED4ext ResourcePath::HashSanitized): quotes and leading
    slashes dropped, any run of / or \\ is one \\, A-Z in lower case (other letters stay as they are). A leading '*'
    (ArchiveXL's mark for a dynamic path) is dropped too."""
    p = p.strip().strip("\"'").lstrip("*")
    return rdar.low(re.sub(r"[\\/]+", r"\\", p).lstrip("\\"))


def tweak_items(paths):
    r"""(entityName pattern, outfit slot) of every clothing record with a layer slot in the .yaml files that come with
    the outfit: r6\tweaks next to the archive\pc\mod folder the files are in; for loose files, .yaml and r6\tweaks
    beside them or one folder up."""
    files = set()
    for p in paths:
        d = os.path.dirname(os.path.abspath(p))
        parts = d.split(os.sep)
        low = [x.lower() for x in parts]
        i = next(
            (
                k
                for k in range(len(low) - 2)
                if low[k : k + 3] == ["archive", "pc", "mod"]
            ),
            None,
        )
        roots = (
            [d, os.path.dirname(d)] if i is None else [os.sep.join(parts[:i]) + os.sep]
        )
        for r in roots:
            if i is None:
                files.update(glob.glob(os.path.join(r, "*.y*ml")))
            tw = os.path.join(r, "r6", "tweaks", "**", "*.y*ml")
            files.update(glob.glob(tw, recursive=True))
    items = []
    for f in sorted(files):
        try:
            t = open(f, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        starts = [m.start() for m in RECORD.finditer(t)] + [len(t)]
        for a, b in zip(starts, starts[1:]):
            blk = t[a:b]
            en = re.search(r"^\s+entityName:\s*['\"]?([^'\"\s#]+)", blk, re.M)
            if not en:
                continue
            sl = re.search(r"OutfitSlots\.(\w+)", blk)
            base = re.search(r"\$base:\s*['\"]?Items\.(\w+)", blk)
            slot = sl.group(1) if sl else BASE_SLOT.get(base.group(1)) if base else None
            if slot in LAYER_SLOTS:
                pat = ".*".join(map(re.escape, re.split(r"\$\{[^}]*\}", en.group(1))))
                items.append((re.compile(pat, re.I), slot))
    return items


def garment_slots(src, js, items, sx, wk, game, g="w"):
    r"""{mesh path (as in src, source body's member for {body} meshes): outfit slot} for the meshes of the outfit's
    clothing records `items`: record entityName -> the ArchiveXL factory .csv's .ent -> every .ent / .app it refers to
    (serialized JSON in js, mirroring src) -> meshes. A mesh claimed by records with different slots gets none.
    From an .ent to an .app only the appearances the .ent names are followed (one .app shared by an outfit's coat,
    skirt and top: each item gets its own meshes); an .app without such an appearance gives all it refers to."""
    if not items:
        return {}
    names = {}
    csvd = os.path.join(js, "_csv")
    os.makedirs(csvd, exist_ok=True)
    for c in glob.glob(os.path.join(src, "**", "*.csv"), recursive=True):
        try:
            run([wk, "convert", "serialize", c, "-o", csvd], game)
            rows = (
                json.load(
                    open(
                        os.path.join(csvd, os.path.basename(c) + ".json"),
                        encoding="utf-8-sig",
                    )
                )["Data"]["RootChunk"].get("compiledData")
                or []
            )
        except (RuntimeError, OSError, ValueError, KeyError, TypeError):
            continue
        for r in rows:
            if len(r) >= 2 and str(r[1]).lower().endswith(".ent"):
                names[str(r[0]).lower()] = norm_path(str(r[1]))
    refs, uses, looks = {}, {}, {}
    for f in glob.glob(os.path.join(js, "**", "*.json"), recursive=True):
        rel = os.path.relpath(f, js)
        if not rel.lower().startswith("_csv"):
            text = open(f, encoding="utf-8", errors="ignore").read()
            key = rel[:-5].lower()
            refs[key] = {norm_path(m) for m in DEPOT_REF.findall(text)}
            uses[key], looks[key] = app_names(text)
    claims = {}
    for rx, slot in items:
        for name, root in names.items():
            if not rx.fullmatch(name):
                continue
            seen, todo = set(), [(root, None)]
            while todo:
                n, want = todo.pop()
                if (n, want) in seen:
                    continue
                seen.add((n, want))
                got = [looks.get(n, {}).get(a) for a in want or ()]
                got = [x for x in got if x is not None]
                for r in set().union(*got) if got else refs.get(n, ()):
                    if r.endswith(".mesh"):
                        m = r.replace("{gender}", g).replace("{body}", sx)
                        claims.setdefault(m, set()).add(slot)
                    else:
                        todo.append((r, uses.get(n, {}).get(r)))
    return {m: s.pop() for m, s in claims.items() if len(s) == 1}


def app_names(text):
    """From one serialized .ent / .app JSON: ({.app path: frozenset of the appearance names the .ent takes from it},
    {appearance name in this .app: {paths it refers to}})."""
    try:
        root = json.loads(text)["Data"]["RootChunk"]
    except (ValueError, KeyError, TypeError):
        return {}, {}
    uses, looks = {}, {}
    for a in root.get("appearances") or []:
        if not isinstance(a, dict):
            continue
        d = a.get("Data") if isinstance(a.get("Data"), dict) else a
        name = str((d.get("name") or {}).get("$value", ""))
        res = ((d.get("appearanceResource") or {}).get("DepotPath") or {}).get("$value")
        # .ent: this appearance is appearanceName (else its own name) of .app res
        if res:
            an = str((d.get("appearanceName") or {}).get("$value", ""))
            uses.setdefault(norm_path(res), set()).add(
                name if an in ("", "None") else an
            )
        elif name:  # .app: what this appearance refers to
            looks[name] = {norm_path(m) for m in DEPOT_REF.findall(json.dumps(d))}
    return {k: frozenset(v) for k, v in uses.items()}, looks


def under(a, b):
    """True when a garment in slot a is worn under one in slot b (lower layer and the same group, a full-body
    garment, or legs under an outer torso garment)."""
    (ga, ra), (gb, rb) = LAYER_SLOTS[a], LAYER_SLOTS[b]
    return ra < rb and (
        ga == gb or "body" in (ga, gb) or (ga == "legs" and b in OVER_LEGS)
    )


def inner_layers(slot, worn):
    """{LOD: positions} of the refit garments in `worn` [(slot, [(LOD, positions)], [original positions])] worn under a
    garment in `slot`, "before": {LOD: their original positions}, and "over": the same two for the tops that may hang over
    the trousers in `slot` (layer_tuck); None when there are none."""
    acc, was, over, over0 = {}, {}, {}, {}
    for s2, parts, orig in worn if slot in LAYER_SLOTS else ():
        low = under(s2, slot)
        if low or (LAYER_SLOTS[slot][0], LAYER_SLOTS[s2][0]) == ("legs", "torso"):
            for (lod, Q), P in zip(parts, orig):
                (acc if low else over).setdefault(lod, []).append(Q)
                (was if low else over0).setdefault(lod, []).append(P)
    stack = lambda d: {k: np.vstack(v) for k, v in d.items()}
    return dict(stack(acc), before=stack(was), over=(stack(over), stack(over0))) if acc or over else None


# ---------------- one outfit ----------------


def chest_role(slot, pts, src):
    """How a garment is worn on the chest: 'inner' (next to the skin: bras, tops, bodysuits, pasties in a chest
    slot), 'outer' (worn over other clothes: jackets, coats) or 'other' (not a chest-slot item: the bare chest shows
    under it unless a chest item is worn too). From the item's outfit slot; without one, from how close the mesh
    sits to the chest (median height under 12 mm over the skin within 12 cm of the breast tips = inner).
    ponytail: one median for the whole mesh; a per-item answer needs the item list of the 2.0 plan."""
    if slot:
        group = LAYER_SLOTS[slot][0]
        if group == "legs":
            return "other"
        return (
            "inner"
            if slot in ("TorsoUnder", "TorsoInner", "BodyUnder", "BodyInner")
            else "outer"
        )
    tips = breast_tips(src)
    near = pts[np.linalg.norm(pts[:, None] - tips[None], axis=2).min(1) < 0.12]
    if len(near) < 20:
        return "outer"
    return "inner" if np.median(np.abs(skin_height(near, src)[0])) < 0.012 else "outer"


def creator_key(cage):
    """'|cc=small' / '|cc=big' for a body whose own chest has that size whatever the character creator says (bodies.json
    'creator_breast': VTK Small / Big): V has to be set to it, else the game's nipples, tattoos and scars stay where
    the normal chest is (up to 15 mm in front of the small one, 25 mm inside the big one; set to it: 1 - 4 mm over it)."""
    size = body_opt(cage, "creator_breast")
    return "|cc=" + size if size else ""


def with_nipples(cage, key):
    """The body shape `cage` plus the nipple mesh the game shows on V (the 'nipples' folder of the body's cage): the base
    game's own small patch, which the Hyst bodies leave at the vanilla chest's place, so on Angel it sticks out of
    the upper breast by up to 2.6 mm (5.3 mm over the natural chest). Part of the surface a garment must clear."""
    g = sorted(
        glob.glob(
            os.path.join(
                os.path.dirname(spec_opts(cage.split(";")[0])[0]), "nipples", "*.glb"
            )
        )
    )
    if body_opt(cage, "no_nipples"):
        return cage
    return cage + ";" + g[0] + "|extra" + creator_key(cage) if g else cage


def leg_shapes(cage):
    """The lower legs / feet meshes the game shows on body shape `cage` instead of its full body's own (the 'legs'
    folder of its cage, core.ensure_legs), one spec each: the game shows one at a time (by the shoes), so each is a
    shape of its own; as one surface the nearest of two overlapping ones would hide the other."""
    if not cage:
        return []
    return sorted(glob.glob(os.path.join(os.path.dirname(spec_opts(cage.split(";")[0])[0]), "legs", "*.glb")))


HULL_R, HULL_SKIN_R, HULL_REACH, HULL_FACING = 0.02, 0.008, 0.06, 0.3  # m, m, m, cos: see make_hull


def make_hull(cage, van, shells, groups, out_dir):
    """The outer hull of a body with cyber shells (bodies.json 'shells': Songbird's back plate, leg and arm mechanics:
    open shapes with cavities and gaps between their plates), as the vanilla body shape `van` shrink-wrapped onto it:
    every vanilla vertex moved along its normal to the outermost vertex of body shape `cage` on that line (within
    HULL_REACH out or in, facing the same way within HULL_FACING; across it within HULL_R for a shell vertex, so the
    hull spans the cavities and gaps, HULL_SKIN_R for skin; of the same body part: an arm never covers the torso);
    with none there, onto the nearest point of `cage`. The vanilla mesh keeps the hull smooth, its UVs match every
    VTK body. shells: {file stem: [submesh numbers]}; groups: {file stem of cage: file stem of van}.
    Writes out_dir/<van's glb names>."""
    P, N = surface(cage)[:2]
    _, part, keys = surface_uv(cage)
    shell = np.array([k[1] in shells.get(k[0], ()) for k in keys] + [False])[part]
    grp = np.array([groups.get(k[0], k[0]) for k in keys] + [""], dtype=object)[part]
    V, NV = surface(van)[:2]
    _, vpart, vkeys = surface_uv(van)
    vgrp = np.array([k[0] for k in vkeys] + [""], dtype=object)[vpart]
    t = -skin_height(V, cage)[0]
    for g in set(vgrp) - {""}:
        c = np.nonzero(grp == g)[0]
        if not len(c):
            continue
        tree = cKDTree(P[c])
        for b in np.array_split(np.nonzero(vgrp == g)[0], max(1, (vgrp == g).sum() // 20000)):
            nn = np.hstack([tree.query(V[b] + NV[b] * x, k=24)[1] for x in np.arange(-HULL_REACH, HULL_REACH, 0.01)])
            Q = P[c[nn]] - V[b][:, None]
            hc = (Q * NV[b][:, None]).sum(-1)
            lat = np.linalg.norm(Q - hc[..., None] * NV[b][:, None], axis=-1)
            ok = (
                (lat < np.where(shell[c[nn]], HULL_R, HULL_SKIN_R))
                & (np.abs(hc) < HULL_REACH)
                & ((N[c[nn]] * NV[b][:, None]).sum(-1) > HULL_FACING)
            )
            top = np.where(ok, hc, -np.inf).max(1)
            t[b] = np.where(np.isfinite(top), top, t[b])
    H = V + NV * t[:, None]
    os.makedirs(out_dir, exist_ok=True)
    o = 0
    for p in van.split(";"):
        d, j, b, ms = lod1(p)
        for m in ms:
            for pr in m["primitives"]:
                n = j["accessors"][pr["attributes"]["POSITION"]]["count"]
                write(d, j, b, pr["attributes"]["POSITION"], H[o : o + n])
                o += n
        save_glb(os.path.join(out_dir, os.path.basename(spec_opts(p)[0])), d, j)


def with_shells(cage):
    """[the outer hull of the cyber shells of the body whose shape `cage` is (make_hull; its cage folder's 'hull',
    made once from the vanilla shape)] for a body with 'shells', else []: one more shown shape a garment must clear,
    and the shape fit2.fit carries the garment onto (spec ending in '|hull')."""
    import core

    key = body_key(cage)
    b = bodies()["bodies"].get(key, {})
    if not b.get("shells"):
        return []
    van = ";".join(sorted(glob.glob(os.path.join(core.cage_dir("vanilla"), "*.glb"))))
    od = os.path.join(os.path.dirname(spec_opts(cage.split(";")[0])[0]), "hull")
    stamp = json.dumps([b["shells"], HULL_R, HULL_SKIN_R, HULL_REACH, HULL_FACING, cage, van], sort_keys=True)
    try:
        ok = open(od + ".txt", encoding="utf-8").read() == stamp
    except OSError:
        ok = False
    if not ok:
        if not van:
            return []
        stem = lambda m: os.path.splitext(os.path.basename(m))[0].lower()
        full = stem(bodies()["meshes"][0])
        shutil.rmtree(od, ignore_errors=True)
        groups = {stem(m): full for m in b.get("extra_meshes", [])}
        make_hull(";".join(p for p in cage.split(";") if not spec_opts(p)[3]), van, b["shells"], groups, od)
        open(od + ".txt", "w", encoding="utf-8").write(stamp)
    return [";".join(os.path.join(od, os.path.basename(spec_opts(p)[0])) for p in van.split(";")) + "|hull"]


def skin_mesh(path):
    """True for a mesh with V's skin material (base\\characters\\common\\skin\\ in its local materials): a body part an
    outfit shows instead of the body's own (the fishnet stockings' thighs, swapped in by a visual tag). V's tattoos
    go over it, so it doesn't clear them (ink=False). ponytail: any skin material counts; a garment with a skin part would also
    keep its old fit under the tattoos."""
    try:
        head, segs = rdar.loose_mesh(path)
        mat = mesh_facts(head)[2]
        return mat is not None and b"common\\skin\\" in rdar.seg_raw(*segs[mat]).lower()
    except Exception:
        return False


def decal_layer(cage):
    """V's tattoo and scar decal layers the game shows on the body whose shape is `cage` (the 'decals' folder of its
    cage, core.ensure_decals), as one 'extra' spec, or None. Where a garment comes closer to them than it was to the
    base game's (1.0 mm over the vanilla skin), the ink draws through it (Kriostech bodysuit on Hyst EBB, Solo, Siren;
    fishnet stocking band on Angel / EVE: in game 2026-12)."""
    g = sorted(
        glob.glob(
            os.path.join(
                os.path.dirname(spec_opts(cage.split(";")[0])[0]), "decals", "*.glb"
            )
        )
    )
    return ";".join(p + "|extra" + creator_key(cage) for p in g) or None


SHAPE_TAG = re.compile(r"\bhyst_boobs_[a-z]+\b")
MESH_PATH = re.compile(r"\*?[A-Za-z0-9_\\/.\-{}]+\.mesh")
ENT_PATH = re.compile(r"\*?[A-Za-z0-9_\\/.\-{}]+\.ent\b")


def appearances(js):
    """Every appearance with a visual tag list in the serialized .app / .ent JSON in folder js, as (JSON file, its
    content, the appearance, function -> its mesh paths as written). The appearance's meshes are its own components
    and those of the mesh .ent files it names as parts."""
    ents = {}
    files = glob.glob(os.path.join(js, "**", "*.json"), recursive=True)
    for f in files:  # mesh .ent (relative path as the game writes it) -> its mesh paths
        if f.lower().endswith(".ent.json"):
            rel = os.path.relpath(f, js)[: -len(".json")].lower()
            txt = (
                open(f, encoding="utf-8", errors="ignore").read().replace("\\\\", "\\")
            )
            ents[rel] = MESH_PATH.findall(txt)

    def meshes_of(o):
        txt = json.dumps(o).replace("\\\\", "\\")
        found = MESH_PATH.findall(txt)
        for e in ENT_PATH.findall(txt):
            found += ents.get(e.lstrip("*").replace("/", "\\").lower(), [])
        return found

    def walk(o):
        if isinstance(o, dict):
            if "visualTags" in o:
                yield o
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)

    for f in files:
        try:
            doc = json.load(open(f, encoding="utf-8", errors="ignore"))
        except ValueError:
            continue
        for o in walk(doc):
            yield f, doc, o, lambda o=o: meshes_of(o)


def shapes_by_mesh(js):
    """{mesh path as written in the outfit (lower case, {body} kept): chest shape tag} from the serialized .app /
    .ent JSON in folder js: every appearance with a visual tag like hyst_boobs_squish makes the body mod show that
    chest shape while it is worn (the body's .xl hides the normal chest, shows the add-on)."""
    out = {}
    for _, _, o, found in appearances(js):
        tags = SHAPE_TAG.findall(json.dumps(o["visualTags"]))
        for m in found() if tags else ():
            out.setdefault(norm_mesh(m), tags[0])
    return out


def only_for(js, v):
    """The meshes (norm_mesh paths) that the outfit's serialized .ent / .app files in folder js name only in appearances
    of V v ("m" / "w": '&Male' / '&Female' of the game's suffixes, '&gender=m' of ArchiveXL): the other V never sees
    them, whatever is refit."""
    says = lambda n: next((w for w, rx in (("m", r"&(Male|gender=m)\b"), ("w", r"&(Female|gender=w)\b")) if re.search(rx, n)), None)
    text = lambda o, k: str((o.get(k) or {}).get("$value", ""))
    used = {}  # (.app, its appearance) -> the V of the .ent appearances that take it
    for f in glob.glob(os.path.join(js, "**", "*.ent.json"), recursive=True):
        try:
            looks = json.load(open(f, encoding="utf-8", errors="ignore"))["Data"]["RootChunk"].get("appearances") or []
        except (ValueError, KeyError, TypeError):
            continue
        for a in looks:
            res = ((a.get("appearanceResource") or {}).get("DepotPath") or {}).get("$value")
            n = text(a, "appearanceName")
            used.setdefault((norm_path(str(res)), text(a, "name") if n in ("", "None") else n), set()).add(says(text(a, "name")))
    seen = {}
    for f, _, o, found in appearances(js):
        n = text(o, "name")
        vs = {says(n)} if says(n) else used.get((norm_path(os.path.relpath(f, js)[: -len(".json")]), n), {None})
        for m in found():
            seen.setdefault(norm_mesh(m), set()).update(vs)
    return {m for m, vs in seen.items() if vs == {v}}


def names_mesh(pat, rel, xls):
    """Does path pat of an appearance (norm_mesh; may hold ArchiveXL tokens) mean mesh rel for one of the {body} names xls?"""
    if "{" not in pat:
        return pat == rel.lower()
    rx = re.escape(pat).replace(re.escape("{body}"), "(%s)" % "|".join(map(re.escape, xls)))
    return bool(re.fullmatch(re.sub(r"\\\{\w+\\\}", "[a-z0-9_]+", rx), rel.lower()))


def on_chest(pts, src):
    """Does a garment (points pts, made for body shape src) cover the chest?"""
    d = cKDTree(breast_tips(src)).query(pts)[0]
    return int((d < 0.12).sum()) >= 20


def retag(js, src, pack, want, meshes, xls, wk, game, tmp):
    """'Chest shape': the game shows the chest an appearance's visual tag names, so the refit of an outfit whose chest
    shape was changed carries the outfit's .app / .ent files again with that tag. Every appearance in js that shows one
    of meshes gets the chest tag want (None: no chest tag, the body's normal chest); other tags stay. The changed
    files go from their folder src to pack. xls: the bodies' {body} names. -> the changed files' paths.
    Raises ToolError when a file read back after writing isn't exactly the outfit's with the new tags."""
    docs = {}
    for f, doc, o, found in appearances(js):
        have = o["visualTags"]
        tags = have.get("tags") if isinstance(have, dict) else None
        if tags is None:
            continue
        keep = [t for t in tags if not SHAPE_TAG.search(json.dumps(t))]
        new = keep + ([{"$type": "CName", "$storage": "string", "$value": want}] if want else [])
        if new == tags:
            continue
        if any(names_mesh(k, m, xls) for k in set(map(norm_mesh, found())) for m in meshes):
            have["tags"] = new
            docs[f] = doc
    out = []
    for n, (f, doc) in enumerate(docs.items()):
        rel = os.path.relpath(f, js)[: -len(".json")]
        d = os.path.join(tmp, str(n))
        os.makedirs(os.path.join(d, "back"))
        jf = os.path.join(d, os.path.basename(f))
        with open(jf, "w", encoding="utf-8") as h:
            json.dump(doc, h)
        try:
            run([wk, "convert", "deserialize", jf, "-o", d], game)
            got = jf[: -len(".json")]
            run([wk, "convert", "serialize", got, "-o", os.path.join(d, "back")], game)
            back = json.load(open(os.path.join(d, "back", os.path.basename(f)), encoding="utf-8"))
        except (RuntimeError, OSError, ValueError):
            back = {}
        if back.get("Data") != doc["Data"]:
            raise ToolError(
                "the outfit's file %s could not be changed safely, so no file was written. Set 'Chest shape' back to "
                "'Automatic' for this outfit." % os.path.basename(rel)
            )
        os.makedirs(os.path.dirname(os.path.join(pack, rel)), exist_ok=True)
        shutil.copy(got, os.path.join(pack, rel))
        out.append(rel)
    return out


def norm_mesh(m):
    return m.lstrip("*").replace("/", "\\").lower().replace("{gender}", "w")


def mesh_shape(tags, rel, body_xl):
    """The chest shape tag for mesh rel (as in the archive) of body body_xl's family, or None."""
    rel = rel.lower()
    for k, tag in tags.items():
        if k == rel or k.replace("{body}", body_xl) == rel:
            return tag
    return None


def family_pairs(pat, meshes, sx, tx, to=None):
    """ArchiveXL dynamic path pat ({body} and maybe other tokens such as {feet}) -> (regex of the whole family,
    [(source path, target path)]). {body} is the source body sx in the source path and tx in the target; every other
    token takes each value the outfit ships a source-body mesh for (..._{body}_{feet}: _base_body_flat ->
    _angel_flat, _base_body_lifted -> _angel_lifted, ...). Only {body}: one pair, the source may be missing.
    to: the target's path when it differs in more than {body} (the other V's {gender})."""
    to = to or pat
    esc = re.escape(pat)
    fam = re.sub(r"\\\{\w+\\\}", "[a-z0-9_]+", esc)
    if not re.search(r"\{(?!body\})", pat):
        return fam, [(pat.replace("{body}", sx), to.replace("{body}", tx))]
    # ponytail: a token used twice in one path (duplicate group name) raises re.error; the caller skips that family
    src = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[a-z0-9_]+)", esc.replace(re.escape("{body}"), re.escape(sx)))
    pairs = []
    for k in sorted(meshes):
        m = re.fullmatch(src, k)
        if m:
            pairs.append((k, re.sub(r"\{(\w+)\}", lambda g: tx if g.group(1) == "body" else m.group(g.group(1)), to)))
    return fam, pairs


def unread_warning(unread, jobs, skipped):
    """The warning for .ent / .app files WolvenKit can't read: ArchiveXL {body} families in them are not known, so
    their meshes were planned as fixed files (refit in place, or left as they are by their names)."""
    fixed = sorted({os.path.basename(s) for s, t in jobs if s == t})
    left = sorted({os.path.basename(k) for k, w in skipped if w.startswith("its name ends in")})
    name = lambda xs: ", ".join(xs[:10]) + (" and %d more" % (len(xs) - 10) if len(xs) > 10 else "")
    return "could not read %s (WolvenKit can't read this file); if it switches meshes by body, that was missed: %s%s" % (
        ", ".join(unread),
        "these meshes were refit as fixed files: %s" % name(fixed) if fixed else "no mesh was refit as a fixed file",
        "; left as they are by their names: %s" % name(left) if left else "",
    )


def plan_jobs(meshes, dyn, sx, tx, replace_own=False, own_version="the mod already has a version for that body", g="w", made=None):
    """Which meshes to refit: meshes {rel path: file}, dyn: the outfit's ArchiveXL {body} paths, sx / tx: the {body}
    names of the source and target body, g: ArchiveXL {gender} of the target V ("w" female, "m" male: then the
    outfit's female meshes are skipped instead of its male ones).
    made: {gender} of the V the outfit is made for, when that is the other one: what the outfit has for that V only is
    refit, to the path ArchiveXL looks for on the target V; what it also has for the target V is left alone.
    -> (jobs [(source rel path, target rel path)], skipped [(path, why)])."""
    jobs, covered, skipped = [], set(), []
    made = made or g
    his, word = (is_female, "female") if g == "m" else (is_male, "male")  # the other V's meshes
    hers, mine = (is_male, "male") if g == "m" else (is_female, "female")  # the target V's
    both = made != g and any(hers(k, meshes) for k in meshes)

    def skip(k):
        """Why mesh k is none to refit (False: it is one), as far as V goes."""
        if made == g:
            return his(k, meshes) and word + " mesh"
        if hers(k, meshes):
            return mine + " mesh"
        if other_v(k, g) != k and other_v(k, g) in meshes:
            return "the outfit has its own version of it for %s V" % mine
        return both and not his(k, meshes) and "its name doesn't say which V it is for, and the outfit has clothes for both"

    for pat in sorted(dyn):
        to = pat.replace("{gender}", g)  # ArchiveXL: female V -> "w", male V -> "m"
        pat = pat.replace("{gender}", made)
        try:
            fam, pairs = family_pairs(pat, meshes, sx, tx, to)
        except re.error:
            skipped.append((pat, "uses an ArchiveXL token twice"))
            continue
        covered |= {k for k in meshes if re.fullmatch(fam, k)}
        if not pairs:
            skipped.append((pat, "no %s mesh to start from" % sx))
        for s, t in pairs:
            if skip(s):
                skipped.append((s, skip(s)))
            elif t in meshes and not (replace_own and s in meshes) and t != s:  # t == s: a file for both V, or a body without a {body} name of its own (Freyja)
                skipped.append((t, own_version))
            elif s in meshes:
                jobs.append((s, t))
            else:
                skipped.append((pat, "no %s mesh to start from" % sx))
    named = {k for job in jobs for k in job} | {k for k, _ in skipped}  # a replaced own version is not 'left as it is'
    for k in sorted(covered - named):
        skipped.append((k, "the outfit's own file for another body (or state) of an ArchiveXL family, left as it is"))
    body_files = {m.lower() for m in bodies()["meshes"] + bodies().get("meshes_male", [])} | {
        m.lower()
        for b in bodies()["bodies"].values()
        for m in b.get("shapes", {}).values()
    }
    for k in meshes:
        stem = os.path.splitext(os.path.basename(k))[0]
        if k in covered:
            continue
        if HELPER.search(k):
            skipped.append((k, "a material / shadow / prop helper file, not clothing"))
            continue
        if (
            k in body_files
        ):  # bundled with the outfit: refit, it would replace the user's own body
            skipped.append((k, "a body file, not clothing (left out of the refit)"))
            continue
        if skip(k):
            skipped.append((k, skip(k)))
            continue
        if stem.endswith(
            "_" + sx
        ):  # family whose {body} path is only stored hashed: add the sibling
            t = k[: -len(sx) - 5] + tx + ".mesh"
            if t not in meshes or replace_own or t == k:
                jobs.append((k, t))
            else:
                skipped.append((t, own_version))
            continue
        if body_end(k, meshes):
            skipped.append((k, "its name ends in a body or chest-size word (%s), left as it is" % body_end(k, meshes)))
            continue
        jobs.append((k, k))  # static: override in place
    return jobs, skipped


ATTACH_DRIFT = 0.002  # m: a strap is held to the hard part only when its first fit left it this far (90 % of the contacts)


def attach_soft(runs, log, tick=lambda n: None):
    """Fit 2.0: a soft mesh (straps) fastened to a hard part of the same outfit (a backpack: every piece on one
    bone, stats 'hard') is fit again so it stays on it, and keeps its own skin weights even with 'Make clothes move
    with the body' (with the chest's weights the straps, and the pack hanging on them, bounce with breast physics): the two are refit one by one, the strap follows the skin, the
    hard part keeps its own shape and hardly moves, and the strap's end would leave the buckle in the air.
    runs: {mesh path: (refit_glb arguments up to red_cap, (extra, shift), stats of the first fit)}.
    ponytail: the soft mesh is fit twice; inner layers of later meshes saw its first fit"""
    import fit2

    hard = {t: r[2].get("hard", 0.0) for t, r in runs.items()}
    held = {}  # a hard part's points before and after, read once
    for t, h in hard.items():
        if h >= 0.9:
            A0 = glb_points(runs[t][0][0])
            held[t] = A0, glb_points(runs[t][0][1]), A0.min(0), A0.max(0)
    for n, (t, (args, more, _, judge)) in enumerate(runs.items()):
        tick(n)
        if hard[t] >= 0.5:
            continue
        S0 = glb_points(args[0])
        tree, lo, hi = cKDTree(S0), S0.min(0) - fit2.ATTACH, S0.max(0) + fit2.ATTACH
        Pa, Da = [], []
        for t2, (A0, A1, a, b) in held.items():
            if t2 != t and (a <= hi).all() and (b >= lo).all():  # else it is too far away to touch it
                near = tree.query(A0)[0] < fit2.ATTACH
                Pa.append(A0[near])
                Da.append(A1[near] - A0[near])
        if sum(map(len, Pa)) < 4:
            continue
        # only when the first fit really took the strap off the hard part (Zenitex backpack: 13 mm at 90 %)
        S0, S1 = glb_points(args[0]), glb_points(args[1])
        A0, D = np.vstack(Pa), np.vstack(Da)
        k = tree.query(A0)[1]
        if np.percentile(np.linalg.norm((S1[k] - S0[k]) - D, axis=1), 90) < ATTACH_DRIFT:
            continue
        st = {}
        refit_glb(*args[:5], False, *args[6:], st, *more, anchor=(np.vstack(Pa), np.vstack(Da)), judge=judge)
        log(
            "  %s: %d vertices kept on the hard parts it is fastened to%s"
            % (
                os.path.basename(t),
                st.get("attached", 0),
                "; it keeps its own movement (with the body's it would bounce with the chest)" if args[5] else "",
            )
        )


GS_ADDON = re.compile(r"garment[ _-]?support|(^|[^a-z])gs([^a-z]|$)", re.I)


# ponytail: all mods could be read in one call (5 - 20 times faster), but it finds more names than a call per folder (the
# .app and the .ent files of a mod in different folders), so a refit could come out differently. Of 359 clothing archives
# the one with the most folders has 18.
MANY_FOLDERS = 100


def one_by_one(files, od, wk, game, tick=None):
    """Serialize a folder's .ent / .app files into od with few WolvenKit calls. -> those still to do one at a time."""
    os.makedirs(od, exist_ok=True)
    out = {f: os.path.join(od, os.path.basename(f) + ".json") for f in files}
    done = run_group(lambda fs: [wk, "convert", "serialize", *fs, "-o", od], out, game, tick)
    return [f for f in files if f not in done]


def serialize_all(src, js, wk, game, tick=lambda n: None):
    """Every .ent / .app file in folder src as JSON in js, which mirrors src (two .app files of the same name don't overwrite each other).
    -> names of those WolvenKit can't read. A folder at a time; with more than MANY_FOLDERS all in one WolvenKit call,
    as starting it takes longer than hundreds of files ('Wear NPC Clothing', 1,900 folders: minutes instead of 3 hours).
    That call reads them from one folder of numbered links, the .ent files first: a path stored as a number only gets
    its name when a file read before in the same call spells it out. When the call dies, what it did is kept and it goes
    on behind the file it died at, which is tried once more alone."""
    files = [f for end in ("ent", "app") for f in glob.glob(os.path.join(src, "**", "*." + end), recursive=True)]
    folders = {}
    for f in files:
        folders.setdefault(os.path.join(js, os.path.dirname(os.path.relpath(f, src))), []).append(f)
    if len(folders) <= MANY_FOLDERS:
        say, unread = lambda: tick(lambda: count_files(js, ".json")), []
        for od, f in ((od, f) for od, fs in folders.items() for f in one_by_one(fs, od, wk, game, say)):
            try:
                run([wk, "convert", "serialize", f, "-o", od], game, tick=say)
            except RuntimeError:
                unread.append(os.path.basename(f))
        return unread
    to = {f: os.path.join(js, os.path.relpath(f, src) + ".json") for f in files}
    todo, alone, tmp = files, [], js.rstrip("\\/") + "_links"

    def read(fs):
        """-> did WolvenKit get through?"""
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        at = {}
        for i, f in enumerate(fs):
            link = os.path.join(tmp, "%06d%s" % (i, f[-4:].lower()))
            at[f] = link + ".json"  # WolvenKit writes each beside its file
            try:
                os.link(f, link)
            except OSError:  # a disk without links
                shutil.copy(f, link)
        had = len(files) - len(fs)
        ok = True
        try:
            run([wk, "convert", "serialize", tmp, "-r", r"\.(ent|app)$"], game,
                tick=lambda: tick(lambda: had + count_files(tmp, ".json")))
        except (RuntimeError, ToolError):  # ToolError: it took too long
            stop_here()
            ok = False
        for f, p in at.items():
            if os.path.isfile(p):
                try:
                    if not ok:  # the one it was writing may be cut short
                        with open(p, encoding="utf-8") as h:
                            json.load(h)
                    os.makedirs(os.path.dirname(to[f]), exist_ok=True)
                    os.replace(p, to[f])
                except ValueError:
                    os.remove(p)
        return ok

    while todo:
        ok = read(todo)
        todo = [f for f in todo if not os.path.isfile(to[f])]
        if ok:
            break
        alone += todo[:1]
        todo = todo[1:]
    for f in alone + todo:
        read([f])
    shutil.rmtree(tmp, ignore_errors=True)
    return [os.path.basename(f) for f in files if not os.path.isfile(to[f])]


def export_meshes(files, d, wk, game, log=lambda m: None, progress=lambda f: None):
    """Export .mesh files with few WolvenKit calls. -> {file: its .glb}; missing: to be exported on its own."""
    say = step(log, STEPS[3], len(files), progress, 0.1, 0.2)
    tick = lambda: say(lambda: count_files(d, ".glb"))
    sets = []  # a call writes into one folder: files of the same name go into different ones
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0].lower()
        s = next((s for s in sets if name not in s), None)
        if s is None:
            s = {}
            sets.append(s)
        s[name] = f
    glbs = {}
    for i, s in enumerate(sets):
        od = os.path.join(d, "set%d" % i)
        os.makedirs(od, exist_ok=True)
        out = {f: os.path.join(od, os.path.splitext(os.path.basename(f))[0] + ".glb") for f in s.values()}
        for f in run_group(lambda fs: [wk, "export", *fs, "-o", od, "-gp", game], out, game, tick):
            glbs[f] = out[f]
    return glbs


def failed_pieces(skipped):
    """The skipped meshes that should have been refit but could not be (the others are left alone on purpose)."""
    return [
        (s, w)
        for s, w in skipped
        if any(k in w for k in ("WolvenKit", "rebuilt", "safely", "could not be refit"))
    ]


def gs_data(archive, path):
    """Does mesh `path` in `archive` carry GarmentSupport data (the squashed shape of a garment-support mesh)?"""
    try:
        head = rdar.find_file([archive], path)[0]
        return bool(head) and "garmentMeshParamGarment" in mesh_facts(head)[0]
    except Exception:
        return False


def shown_versions(arcs, game):
    """Meshes of the outfit's archives that an installed archive overrides in game (archive/pc/mod, loading earlier
    by name, not a refit of this tool, not the same file): {that archive: [mesh paths]}. A Garment Support add-on
    ('0_...') ships the outfit's meshes again with the GarmentSupport shape; a refit made from the main file's meshes
    lost it and clipped under other clothes ('the refit breaks garment support').
    ponytail: reads the index of every mod archive that sorts before the outfit's"""
    if not game:
        return {}
    own, names = {}, {os.path.basename(a).lower() for a in arcs}
    for a in arcs:
        for n in rdar.Rdar(a).names:
            if n.lower().endswith(".mesh"):
                own.setdefault(rdar.fnv(n), (n, os.path.basename(a)))
    out = {}
    for g in sorted(glob.glob(os.path.join(glob.escape(os.path.join(game, "archive", "pc", "mod")), "*.archive"))):
        b = os.path.basename(g)
        if b.lower() in names or REFIT_NAME.match(b) or not own or b >= max(x[1] for x in own.values()):
            continue
        # only a Garment Support add-on of this outfit: named so and after the outfit's own archive (never a refit
        # or another body's version: those carry other shapes)
        if not GS_ADDON.search(b) or not any(
            os.path.splitext(x)[0].lower() in b.lower() for x in names
        ):
            continue
        try:
            hs = {f[0] for f in rdar.Rdar(g).files}
        except Exception:
            continue
        for h in hs & set(own):
            n, mine = own.pop(h)
            if b < mine and gs_data(g, n) and not gs_data(next(a for a in arcs if os.path.basename(a) == mine), n):
                out.setdefault(g, []).append(n)
            else:
                own[h] = (n, mine)
    return out


def put_out(arch, final, xl_text):
    """Copy a packed archive to its final name, with its .xl (text or None) beside it: both or, when one can't be written,
    none. -> the .xl's path"""
    final_xl, put = xl_beside(final), {final: arch}
    if xl_text:
        put[final_xl] = xl_beside(arch)
        with open(put[final_xl], "w", encoding="utf-8", newline="\n") as f:
            f.write(xl_text)
    change_files(put, [final_xl])  # without xl_text an .xl there is left from an earlier refit of this outfit
    return final_xl


def pack_refits(parts, name, tgt, out, work, wk, game, log):
    """'Put all refits into one .archive': parts = [(outfit as shown, folder its refit was packed from, its finished
    refit .archive)] -> (the one archive with everything, [per outfit: "" or what another one of them replaces]).
    A game file two outfits claim is in it once: the one of the outfit that comes first. Every mesh must be stored
    exactly as in the refits, which passed the safety check."""
    all_, tmp = os.path.join(work, "all"), os.path.join(work, "packout")
    os.makedirs(tmp)
    owner, clash, want, hashes = {}, [], {}, set()

    def stored(a):  # {mesh path: checksum of everything the archive holds of it}
        for n, head, segs in rdar.archive_meshes(a):
            h = hashlib.sha1(head or b"")
            for b, size in segs:
                h.update(b"%d %d " % (len(b), size) + b)
            yield rdar.low(n), h.digest()

    for i, (_, folder, arch) in enumerate(parts):
        lost = {}
        for p in sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.*"), recursive=True)):
            if not os.path.isfile(p):
                continue
            rel = os.path.relpath(p, folder)
            dst = os.path.join(all_, rel)
            j = owner.setdefault(rdar.low(rel), i)
            if j == i:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(p, dst)
            elif not filecmp.cmp(p, dst, shallow=False):
                lost.setdefault(j, []).append(os.path.basename(rel))
        clash.append("; ".join(
            "%s also replaces %s: only one can show, the one of %s is used (it comes first in the list)"
            % (parts[j][0], ", ".join(names[:3]) + (", ..." if len(names) > 3 else ""), parts[j][0])
            for j, names in lost.items()))
        if clash[-1]:
            log("Warning, %s: %s" % (parts[i][0], clash[-1]))
        for n, h in stored(arch):
            want.setdefault(n, h)
        hashes |= rdar.Rdar(arch).hashes()
    run([wk, "pack", all_, "-o", tmp], game, ok="Finished packing")
    arch = (glob.glob(os.path.join(tmp, "*.archive")) or [None])[0]
    if not arch:
        raise ToolError("WolvenKit could not pack the refits into one .archive file.")
    if dict(stored(arch)) != want or rdar.Rdar(arch).hashes() != hashes or not rdar.Rdar(arch).crc_ok:
        raise ToolError("the safety check found that the one .archive is not the same as the single refits, so no file was written.")
    patch, fix = {}, {}
    for _, _, a in parts:  # each .xl as it is: the game applies all of them, also for a mesh two outfits claim
        x = xl_beside(a)
        info = xl_info([x] if os.path.isfile(x) else [])
        if info["noyaml"] or info["unreadable"]:
            raise ToolError("%s could not be read, so no file was written." % os.path.basename(x))
        for src, tg, props, order in info["patch"]:
            have = patch.setdefault((src, props, order), [])
            have += sorted(tg - set(have))
        for k, v in info["fix"].items():
            fix.setdefault(k, v)
    first = "!!!" if any(os.path.basename(a).startswith("!") for _, _, a in parts) else ""
    final = os.path.join(out, "%s%sRefit_%s.archive" % (first, tgt.capitalize(), name))
    xl_text = xl_dump(patch, fix)
    final_xl = put_out(arch, final, xl_text)
    log("")
    log("All in one: %s holds the refits of %d outfits: %s" % (os.path.basename(final), len(parts), ", ".join(p[0] for p in parts)))
    if xl_text:
        log("  with %s: the two files belong together, copy BOTH into archive\\pc\\mod." % os.path.basename(final_xl))
    return final, clash


def refit_mod(
    arcs,
    name,
    work,
    out,
    src_body,
    tgt,
    cages,
    wk,
    game,
    log,
    progress=lambda f: None,
    origin=None,
    replace_own=False,
    copy_moves=False,
    chest_room=0,
    pasties_shift=0,
    incomplete=None,
    warnings=None,
    butt_room=0,
    pasties_side=0,
    chest="",
    other_name="",
    clothes=None,
):
    """arcs: the outfit's .archive files, made for body src_body; refit to body tgt (body tags; cages: {tag: glbs}).
    incomplete: a list that gets a line for every part that was left out although it belongs to the refit (it could
    not be read, refit or written, or its
    materials come from an .xl file the tool could not get at): the refit then works but is not the whole outfit.
    origin: files whose surroundings hold the outfit's r6\\tweaks .yaml (default arcs), for the garment layers.
    replace_own: also refit {body} parts the mod already has a target-body version of, and replace that version
    (the output then loads first: '!!!').
    copy_moves: clothing close to the body gets the body's skin weights (copy_weights), so it moves with the body,
    also with rig / breast physics mods. Meshes written without WolvenKit's import (own reader, rebuilt big
    buffers) keep their own weights; the log says so.
    chest_room: 'Adjust room at the chest' in mm (-2 .. +6, 0 = the normal fit): every part over the chest sits that
    much further from the skin (negative: closer, never below the hard minimum), see fit2.chest_room (fit 2.0 only).
    pasties_shift: 'Move pasties up / down' in mm (-30 .. +30, positive = up): meshes that are small chest pieces
    (fit2.chest_pieces) slide that far along the skin; the log names them (fit 2.0 only). pasties_side: the same
    sideways, away from the body's middle on both sides (negative: towards it).
    butt_room: 'Adjust room at the butt' in mm (-2 .. +6), the same around the butt (fit2.chest_room with
    butt_tips).
    clothes: the game's own clothes (gameclothes.unpack): their meshes are in work\\src already (arcs is empty), all of
    them are refit in place. ({mesh path: clothing layer}, the meshes whose layers are kept apart).
    chest: 'Chest shape': "" = the shape the outfit's own files ask for; "natural" = tops are fit to the body's natural
    chest (bodies.json 'uncovered') and the game shows it while they are worn; "normal" = the body's normal chest, also
    for an outfit that asks for another shape. The refit then holds the outfit's .app files with the changed tag
    (retag), and the outfit's own version for tgt is refit too. Only with a choice may src_body be tgt: just the tops
    whose shape changes are refit.
    other_name: used instead of name when a refit called name already holds other clothes (core.free_name).
    -> path of the written refit archive, or None if nothing needed a refit.
    Raises ToolError when nothing could be refit or the final safety check fails."""
    # A body that bends elsewhere than the game's (bodies.json 'weights_differ') needs its own weights on the clothes
    # whatever the option says: a suit 1 mm over Ishtar's butt went 1 - 3 mm under it per 10 degrees the spine turns, and
    # with no GarmentSupport key that body doesn't shrink under clothes: skin showed. (Here, not in refit_glb: attach_soft
    # leaves a strap its own weights on purpose.)
    if not copy_moves and bodies()["bodies"][tgt].get("weights_differ"):
        copy_moves = True
        log("Clothes move with the body: used although it is off, %s bends differently from the game's body." % bodies()["bodies"][tgt]["name"])
    chest = chest if bodies()["bodies"][tgt].get("uncovered") else ""
    sx, tx = xl_name(src_body), xl_name(tgt)
    cross = male_body(src_body) != male_body(tgt)  # an outfit for one V, worn by the other
    # fit2.fit's room: a plain number (the chest) as before, (chest, butt) only when the butt is adjusted
    room = (chest_room / 1000.0, butt_room / 1000.0) if butt_room else chest_room / 1000.0
    slide_by = (pasties_shift / 1000.0, pasties_side / 1000.0)
    if butt_room:
        log("  Room at the butt: %+.1f mm" % butt_room)
    src, glbd, raw, pack = (
        os.path.join(work, x) for x in ("src", "glb", "raw", "pack")
    )
    for d in (src, glbd, raw, pack, out):
        os.makedirs(d, exist_ok=True)
    check_space(arcs, work, log)
    nameless = [os.path.basename(a) for a in arcs if not rdar.Rdar(a).names]
    # the game loads the archives by name and the first one wins (a '0_' Garment Support add-on beats the main file):
    # unpacked in reverse order, the version the game shows is written last. ponytail: plain name order
    say = step(log, STEPS[1], sum(len(rdar.Rdar(a).files) for a in arcs), progress, 0.0, 0.05)
    for a in sorted(arcs, key=os.path.basename, reverse=True):
        unbundle(wk, a, src, game, tick=lambda: say(lambda: count_files(src)))
    for a, paths in shown_versions(arcs, game).items():
        try:
            check_names(a)
        except ToolError as e:
            log("  Warning: %s" % e)
            continue
        unbundle(wk, a, src, game, "^(" + "|".join(re.escape(x) for x in paths) + ")$")
        log(
            "  %s: the game shows the version in %s (it loads first, e.g. a Garment Support add-on); the refit starts "
            "from that one" % (", ".join(os.path.basename(x) for x in paths), os.path.basename(a))
        )
    if nameless:
        found, left = recover_names(src, arcs)
        log(
            "%s has no file names inside (an older way of packing); found %d of them from the other files%s."
            % (
                ", ".join(nameless),
                found,
                ", %d stay unnamed (not needed for the refit)" % left if left else "",
            )
        )
    meshes = {
        norm_path(os.path.relpath(p, src)): p
        for p in glob.glob(os.path.join(src, "**", "*.mesh"), recursive=True)
    }
    if not meshes:
        if nameless:
            raise ToolError(
                "Couldn't find the clothing inside %s (it's packed without file names and no other file "
                "points to the clothing). This outfit can't be refit."
                % ", ".join(nameless)
            )
        log("No clothing meshes in this mod.")
        return None
    # ArchiveXL dynamic families: paths are hashed in the binary files, WolvenKit resolves them when serializing
    dyn = set()
    js = os.path.join(work, "json")
    os.makedirs(js, exist_ok=True)
    unread = serialize_all(src, js, wk, game, step(log, STEPS[2], count_files(src, (".ent", ".app")), progress, 0.05, 0.1))
    for f in glob.glob(os.path.join(js, "**", "*.json"), recursive=True):
        text = open(f, encoding="utf-8", errors="ignore").read()
        if "{body}" not in text and not (cross and "{gender}" in text):
            continue  # most files: the search below is slow
        for m in re.finditer(
            r"\*?[A-Za-z0-9_\\/.\-{}]+\{%s\}[A-Za-z0-9_\\/.\-{}]*\.mesh" % ("(?:body|gender)" if cross else "body"),
            text,
        ):
            dyn.add(norm_path(m.group()))
    shape_tags = shapes_by_mesh(js)
    # 'natural' needs an appearance of the outfit's own to hold the tag
    shown_by = {norm_mesh(m) for _, _, _, found in appearances(js) for m in found()} if chest == "natural" else ()
    changed = set()  # meshes refit for another chest shape than the outfit asks for
    xl = xl_info(xl_files(origin or arcs, set(meshes)), log)
    # only a real file counts as the outfit's own version for the target body. A path its .xl merely links to
    # another body's mesh (..._angel -> ..._ebb) is refit like a missing one: the real file takes the link's place
    own_version = "the mod already has a %s version%s" % (
        body_name(tgt),
        ""
        if replace_own
        else " (tick 'Replace the outfit's own version' to refit it anyway)",
    )
    g = "m" if male_body(tgt) else "w"
    made = "m" if male_body(src_body) else "w"
    if clothes:
        jobs, skipped = [(k, k) for k in sorted(meshes)], []
    else:
        jobs, skipped = plan_jobs(meshes, dyn, sx, tx, replace_own or bool(chest), own_version, g, made)
    unseen = only_for(js, made) if cross else ()
    for s, t in list(jobs):
        if any(names_mesh(k, m, (sx, tx)) for k in unseen for m in (s, t)):
            jobs.remove((s, t))
            skipped.append((s, "the outfit shows it on %s only, a refit can't change that" % ("male V" if made == "m" else "female V")))
    if unread:
        w = unread_warning(unread, jobs, skipped)
        log("Warning: " + w)
        if warnings is not None:
            warnings.append(w)
    seen_src, archives = {}, []

    def delivers(p):
        """Can patch file p add appearances to a mesh? True / False; None: the file is neither in the outfit nor in
        the game (it comes with another mod).
        ponytail: reads every archive index of the game until the file is found, once per patch file"""
        if p not in seen_src:
            head = None
            try:
                if p in meshes:
                    head = rdar.loose_mesh(meshes[p])[0]
                elif game:
                    archives[:] = archives or game_archives(game)
                    head = rdar.find_file(archives, p)[0]
                seen_src[p] = head and mesh_facts(head)[1]["appearances"] > 0
            except Exception:
                seen_src[p] = None
        return seen_src[p]

    def app_state(*paths):
        """Do the .xl patches give one of these paths appearances? 'yes'; 'no': their patch files hold none;
        'unknown': a patch file is not to be found; 'none': the paths are in no patch list."""
        got = [delivers(p) for k in paths for p in xl_sources(xl, k)]
        return (
            "yes"
            if True in got
            else "unknown"
            if None in got
            else "no"
            if got
            else "none"
        )

    needs = {}  # patch file that is not to be found: the new meshes that depend on it
    # 'Replace own' on the outfit's own mesh that its .xl takes the other meshes' materials from (Buckle High Heels:
    # ..._angel.mesh holds them for ..._base_body.mesh): the refit at that path would hold none, nor would the meshes
    # that get theirs from it, and the game crashes when the item is put on. That own version stays.
    carriers = {norm_path(src) for src, tg, _, _ in xl["patch"] if tg}
    for s, t in list(jobs):
        if s != t and norm_path(t) in carriers:
            jobs.remove((s, t))
            skipped.append(
                (
                    t,
                    "the outfit's own %s version is where its .xl gets the materials of its other meshes from; "
                    "a refit in its place would leave them without, so it stays as it is" % body_name(tgt),
                )
            )
    for s, t in list(jobs):
        try:
            classes, lists, _ = mesh_facts(rdar.loose_mesh(meshes[s])[0])
        except Exception:  # not readable this way: WolvenKit / the own reader decide below, the final check judges
            continue
        why = None
        if "rendRenderMeshBlob" not in classes:
            why = "it holds materials only, no shape (nothing to refit)"
        elif s != t and not lists["appearances"]:
            # a copy at a new path has no appearances unless an .xl patch adds them: without, the game crashes when
            # the item is put on
            st = app_state(s)
            if st == "none":
                why = xl_blind(xl)
                if why and incomplete is not None:
                    incomplete.append(
                        "%s was left out: %s" % (os.path.basename(s), why)
                    )
                why = (
                    why
                    or "it has no materials of its own and the outfit's .xl files give it none"
                )
            elif st == "no":
                why = (
                    "the file the outfit's .xl takes its materials from (%s) holds none"
                    % ", ".join(os.path.basename(p) for p in xl_sources(xl, s))
                )
            elif st == "unknown":
                for p in xl_sources(xl, s):
                    if delivers(p) is None:
                        needs.setdefault(p, []).append(t)
        if why:
            jobs.remove((s, t))
            skipped.append((s, why))
    if not jobs:
        for s, why in skipped:
            log("  skipped %s: %s" % (os.path.basename(s), why))
        log("Nothing to refit in this mod.")
        other = "vanilla" if made == "m" else "vanilla_male"  # the other V's normal body
        if not cross and any(w in ("male mesh", "female mesh") for _, w in skipped) and not bodies()["bodies"][other].get("held"):
            log("It has clothes for the other V only. To wear them, set 'Outfit made for' to %s and refit again." % body_name(other))
        return None
    log(
        "Refitting %d mesh(es) from %s to %s ..."
        % (len(jobs), body_name(src_body), body_name(tgt))
    )
    if cross and any(s == t for s, t in jobs):
        log("  Both V wear the same file here: the refit changes it for %s V too." % ("male" if made == "m" else "female"))
    replaced = [t for s, t in jobs if s != t and t in meshes]
    if replaced and (replace_own or not chest):  # (a chest choice replaces only tops, each named below)
        log(
            "  replacing the outfit's own %s version of: %s"
            % (body_name(tgt), ", ".join(os.path.basename(t) for t in replaced))
        )
    linked = sorted(
        {os.path.basename(xl["link"][t]) for s, t in jobs if s != t and t in xl["link"]}
    )
    if linked:
        log(
            "  The outfit has no %s shape of its own: its .xl file uses %s for that body. The refit of its %s shape "
            "takes that place."
            % (body_name(tgt), ", ".join(linked), body_name(src_body))
        )
    tags = bodies()["bodies"][tgt].get("tag_mod")
    if tags and any(s != t for s, t in jobs):
        log("  Note: the game shows this refit only with %s installed: %s itself does not say which body it is." % (tags, body_name(tgt)))
    for p, ts in needs.items():
        log(
            "  Note: %d mesh(es) of this refit take their materials from %s, which is neither in this outfit nor in your "
            "game. It comes with another mod that the outfit needs (the original outfit needs it just the same). "
            "Install that mod too, or the game crashes when the item is put on."
            % (len(ts), p)
        )
    slots, apart = clothes or ({}, None)
    if not clothes and (len(jobs) > 1 or ENGINE == 2):
        slots = garment_slots(src, js, tweak_items(origin or arcs), sx, wk, game, made)
        slots = {s: slots[s] for s, _ in jobs if s in slots}
    if len(jobs) > 1:
        rank = lambda s: LAYER_SLOTS[slots[s]][1] if s in slots else 0
        jobs.sort(key=lambda st: rank(st[0]))  # inner layers first
        layered = {s: slots[s] for s in slots if apart is None or s in apart}
        if any(under(a, b) for a in layered.values() for b in layered.values()):
            log(
                "Garment layers (inner first): %s. Each layer is kept 1 mm above the ones under it."
                % ", ".join(
                    "%s (%s)" % (os.path.splitext(os.path.basename(s))[0], slots[s])
                    for s, _ in jobs
                    if s in layered
                )
            )
    both_said, said = [], set()
    worn = []  # (slot, [(LOD, refit positions)], [original positions]) of the refit garments with a layer slot
    done, glbs, runs = [], {}, {}

    def as_is(s, t, why):
        """Leave mesh s unchanged. In a {body} family the target body still needs its own file (else ArchiveXL finds
        nothing for that body and the part is invisible): an unchanged copy."""
        if s == t:
            skipped.append((s, why))
            return
        tdir = os.path.join(pack, os.path.dirname(t))
        os.makedirs(tdir, exist_ok=True)
        shutil.copy(meshes[s], os.path.join(pack, t))
        done.append((s, t))
        log("  %s: copied unchanged (%s)" % (os.path.basename(t), why))

    cloth = {s for s, _ in jobs if b"meshMeshParamCloth" in open(meshes[s], "rb").read()}
    exported = export_meshes(list(dict.fromkeys(meshes[s] for s, _ in jobs if s not in cloth)), glbd, wk, game, log, progress)
    say = step(log, STEPS[4], len(jobs))
    for n, (s, t) in enumerate(jobs):
        say(n)
        progress(0.2 + 0.6 * n / len(jobs))
        own = None
        if s in cloth:
            # cloth physics: the simulation keeps its own copy of the shape; a changed mesh can crash the game
            as_is(s, t, "it has cloth physics; changing its shape can crash the game")
            continue
        tag = mesh_shape(shape_tags, s, sx) or mesh_shape(shape_tags, t, tx)

        c_src, c_tgt = (
            shape_cage(cages[src_body], src_body, tag),
            shape_cage(cages[tgt], tgt, None if chest == "normal" else tag),
        )
        # untagged (the game's own chest): also clear the uncovered chest (the character creator's 'Big' chest).
        # In game both show under clothes (Angel: the natural chest is lower at the bottom, the normal one fuller at
        # the front), so a fit to either one alone pokes through where the other sticks out (tested in game).
        also = None
        if c_tgt == cages[tgt]:
            b = bodies()["bodies"][tgt]
            also = shape_cage(cages[tgt], tgt, b.get("uncovered") or b.get("uncovered_key"))
            also = also if also != cages[tgt] else None
        if also and not both_said and ENGINE != 2:
            both_said.append(1)
            log(
                "  Fit to both of %s's chest shapes (under clothes and bare), with extra room under the breasts"
                % body_name(tgt)
            )
        if not chest and tag and (c_src != cages[src_body] or c_tgt != cages[tgt]):
            log(
                "  %s: the outfit switches the chest to its '%s' shape; fit to that shape%s"
                % (
                    os.path.basename(t),
                    tag.replace("hyst_boobs_", ""),
                    ""
                    if c_tgt != cages[tgt]
                    else " of %s (%s has none)" % (body_name(src_body), body_name(tgt)),
                )
            )
        try:
            g = exported.get(meshes[s])
            if not g:
                g = os.path.join(glbd, os.path.splitext(os.path.basename(s))[0] + ".glb")
                if os.path.exists(g):  # same file name in another folder: never read the earlier one's export
                    os.remove(g)
                run([wk, "export", meshes[s], "-o", glbd, "-gp", game], game)
            raw_glb = g
            if cross:  # as the game bends it when the target V wears it
                g = os.path.join(work, "posed", t[:-5] + ".glb")
                if not posed(raw_glb, g, body_rig(cages[tgt])):
                    as_is(s, t, "not worn on the body (same on every body)")
                    continue
            pts = glb_points(g)
        except (
            ToolError
        ):  # stopped (window closed) or timed out: no skipping, the outfit stops
            raise
        except Exception:  # WolvenKit failed, or wrote no / an unreadable glb
            try:  # e.g. game 1.6-era meshes: the own reader needs only the vertex data
                if cross:
                    raise ToolError("without its bones it can't be made for the other V")
                own = OwnMesh(open(meshes[s], "rb").read())
                pts = to_glb(own.positions())
            except Exception:
                skipped.append((s, "WolvenKit can't read this mesh"))
                continue
        if chest == "natural" and on_chest(pts, c_src):
            nat = bodies()["bodies"][tgt]["uncovered"]
            c = shape_cage(cages[tgt], tgt, nat)
            if c == cages[tgt] or not any(names_mesh(k, m, (sx, tx)) for k in shown_by for m in (s, t)):
                w = "%s: 'Chest shape: natural' is not possible, %s; it was refit as with 'Automatic'" % (
                    os.path.basename(t),
                    "your version of %s has no natural chest" % body_name(tgt)
                    if c == cages[tgt]
                    else "the outfit has no file that can tell the game to show that chest",
                )
                log("  " + w)
                if warnings is not None:
                    warnings.append(w)
            else:
                c_tgt, also = c, None
                if tag != nat:
                    changed.add(t)
                    log("  %s: fit to %s's natural chest ('Chest shape'); the game shows it while this is worn" % (os.path.basename(t), body_name(tgt)))
        elif chest == "normal" and shape_cage(cages[tgt], tgt, tag) != cages[tgt]:
            changed.add(t)
            log("  %s: fit to %s's normal chest ('Chest shape') instead of the '%s' shape the outfit asks for" % (os.path.basename(t), body_name(tgt), tag.replace("hyst_boobs_", "")))
        if src_body == tgt and c_src == c_tgt:
            skipped.append((s, "nothing to change for the chest shape you picked"))
            continue
        if chest and not replace_own and s != t and t in meshes and t not in changed:
            skipped.append((t, own_version))
            continue
        stem = os.path.splitext(os.path.basename(s))[0]
        if (
            "_fpp" in stem.lower()
            and (np.abs(pts[:, 0]) > 0.2).mean() > 0.8  # beside the torso: on the arms
            and np.median(np.abs(skin_height(pts, c_src)[0])) > 0.015
        ):
            # first-person arm pieces (gloves, sleeves) are modelled on the first-person arms, which stand 4-7 cm
            # away from the body shape used here; the arms are the same on every body, so they stay as they are
            as_is(
                s, t, "a first-person arm piece (the arms are the same on every body)"
            )
            continue
        if not body_end(s, meshes) and far_from_body(pts, (c_src, c_tgt)):
            as_is(s, t, "not worn on the body (same on every body)")
            continue
        tdir = os.path.dirname(t)
        os.makedirs(os.path.join(raw, tdir), exist_ok=True)
        os.makedirs(os.path.join(pack, tdir), exist_ok=True)
        inner = inner_layers(slots.get(s), worn if apart is None or s in apart else ())
        # fit 2.0: which chest the game shows under this garment
        shown, red_cap, role, judge = None, False, None, None
        skin = skin_mesh(meshes[s])
        if ENGINE == 2:
            role = chest_role(slots.get(s), pts, c_src)
            nip = lambda c: with_nipples(c, tgt)
            if also and role == "inner":
                # an innermost chest garment: the game shows the normal chest under a chest item (tested in game on
                # Angel and EVE), so the garment fits that shape alone, as tight as its author made it
                shown, red_cap = (
                    [nip(c_tgt)] + with_shells(c_tgt),
                    PAINT_CAP and bool(bodies()["bodies"][tgt].get("cap_red")),
                )
            else:
                shown = [nip(c_tgt)] + ([nip(also)] if also else []) + with_shells(c_tgt)
            # what the guard of follow / attach measures
            judge = [nip(c_tgt)] + ([nip(also)] if also else []) + with_shells(c_tgt)
            if also and role not in said:
                said.add(role)
                log(
                    "  %s: %s"
                    % (
                        os.path.basename(t),
                        "worn next to the skin on the chest: fit to %s's normal chest (the game shows that shape "
                        "under a chest item)" % body_name(tgt)
                        if role == "inner"
                        else "fit to both of %s's chest shapes (under clothes and bare)"
                        % body_name(tgt),
                    )
                )
        lift = lambda k: ", %d lifted over the layer under it" % k if k else ""
        if own:  # split by render chunk: each chunk's LOD meets the same LOD of the inner layers
            cut = np.cumsum([n for _, _, n in own.spans])[:-1]
            parts = list(zip(own.lods, np.split(pts, cut)))
            if ENGINE == 2:
                Qs, pushed, lifted = refit_lods(
                    [dict(lod=lod, P=P) for lod, P in parts],
                    c_src,
                    c_tgt,
                    inner,
                    shown,
                    room,
                    slide_by,
                    ink=not skin,
                )[:3]
            else:
                Qs, pushed, lifted = refit_parts(parts, c_src, c_tgt, inner, also)
            try:
                data = own_refit(own, from_glb_space(np.vstack(Qs)))
            except Exception as e:
                if stopped():
                    raise
                skipped.append((s, "could not be written safely (%s)" % str(e)[:200]))
                continue
            open(os.path.join(pack, t), "wb").write(data)
            log(
                "  %s: %d vertices moved, %d pushed out of the skin%s (read with the tool's own reader, old file "
                "format%s)"
                % (
                    os.path.basename(t),
                    len(pts),
                    pushed,
                    lift(lifted),
                    "; its movement can't be copied" if copy_moves else "",
                )
            )
            done.append((s, t))
            if s in slots and (apart is None or s in apart):
                worn.append((slots[s], [(lod, Q) for (lod, _), Q in zip(parts, Qs)], [P for _, P in parts]))
            continue
        tglb = os.path.join(raw, os.path.splitext(t)[0] + ".glb")
        g2 = os.path.join(
            work, "srcglb", t[:-5] + ".glb"
        )  # own copy: glbd is keyed by basename
        os.makedirs(os.path.dirname(g2), exist_ok=True)
        shutil.copy(raw_glb, g2)
        try:
            stats = {}
            nv, pushed, lifted, parts, copied, gs = refit_glb(
                g,
                tglb,
                c_src,
                c_tgt,
                inner,
                copy_moves,
                also,
                shown,
                red_cap,
                stats,
                room,
                slide_by,
                not skin,
                judge=judge,
            )
        except Exception as e:  # one odd mesh (or too little memory for it) never costs the rest of the outfit
            if stopped():  # 'Stop' ends the whole outfit
                raise
            skipped.append(
                (s, "could not be refit (%s)" % (str(e) or type(e).__name__)[:200])
            )
            if os.path.exists(tglb):
                os.remove(tglb)
            continue
        glbs[t] = (g2, tglb)
        runs[t] = ((g if cross else g2, tglb, c_src, c_tgt, inner, copy_moves, also, shown, red_cap), (room, slide_by, not skin), stats, judge)
        log(
            "  %s: %d vertices moved, %d pushed out of the skin%s%s"
            % (
                os.path.basename(t),
                nv,
                pushed,
                lift(lifted),
                (", %d now move with the body" % copied if copied else "")
                + (", its squashed shape (garment support) refit too" if gs else ""),
            )
        )
        if stats:
            import fit2

            log("    " + fit2.report_text(stats))
            if stats.get("slide_skipped"):
                log(
                    "    (too many vertices for the sliding step: placed by the skin spots alone)"
                )
            if stats.get("shifted"):
                log(
                    "    a small chest piece: moved %s along the skin"
                    % " and ".join(
                        "%d mm %s" % (abs(v), w[v > 0])
                        for v, w in ((pasties_shift, ("down", "up")), (pasties_side, ("inwards", "outwards")))
                        if v
                    )
                )
        shutil.copy(meshes[s], os.path.join(pack, t))
        done.append((s, t))
        if s in slots and (apart is None or s in apart):
            worn.append((slots[s], parts, np.split(pts, np.cumsum([len(Q) for _, Q in parts])[:-1])))
    if ENGINE == 2:
        attach_soft(runs, log, step(log, STEPS[4], len(runs)))
    if glbs:
        since, say = time.time(), step(log, STEPS[5], len(glbs), progress, 0.8, 0.85)
        imp = run([wk, "import", raw, "-o", pack, "-k"], game, ok="Imported", tick=lambda: say(lambda: count_files(pack, ".mesh", since)))
        m = re.search(r"Imported (\d+)/(\d+)", imp)
        if not m:
            raise ToolError(
                "WolvenKit could not import the refit meshes:\n" + imp[-500:]
            )
        for s, t in list(
            done
        ):  # a mesh WolvenKit could not re-import is still the unrefit copy -> drop it
            if (
                t in glbs
                and open(os.path.join(pack, t), "rb").read()
                == open(meshes[s], "rb").read()
            ):
                os.remove(os.path.join(pack, t))
                done.remove((s, t))
                skipped.append((s, "WolvenKit can't write this mesh back"))
        progress(0.85)
        repair_buffers(
            done, meshes, pack, glbs, work, wk, game, log, skipped, copy_moves
        )
    for s, why in skipped:
        log("  skipped %s: %s" % (os.path.basename(s), why))
    failed = failed_pieces(skipped)
    changed &= {t for _, t in done}
    retagged = retag(js, src, pack, bodies()["bodies"][tgt]["uncovered"] if chest == "natural" else None, changed, (sx, tx), wk, game, os.path.join(work, "tags")) if changed else []
    if retagged:
        log("  the chest shape is set in: %s" % ", ".join(os.path.basename(x) for x in retagged))
    if not done:
        if failed:
            raise ToolError("none of the meshes could be refit (see the list above).")
        log("Nothing needed a refit.")
        return None
    if incomplete is not None:
        incomplete.extend("%s keeps its old shape: %s" % (os.path.basename(s), why) for s, why in failed)
    static = any(
        s == t or t in meshes for s, t in done
    ) or bool(retagged)  # an existing path is replaced: load first
    tmp = os.path.join(work, "packout")
    os.makedirs(tmp, exist_ok=True)
    say = step(log, STEPS[7])
    run([wk, "pack", pack, "-o", tmp], game, ok="Finished packing", tick=lambda: say(lambda: sum(os.path.getsize(p) for p in glob.glob(os.path.join(tmp, "*")))))
    arch = (glob.glob(os.path.join(tmp, "*.archive")) or [None])[0]
    if not arch:
        raise ToolError("WolvenKit could not pack the refit into an .archive file.")
    progress(0.95)
    # appearances: a mesh that stays at its own path keeps what the game gives that path; a new path needs its own
    # appearances or a place in an .xl patch list (the outfit's, or the one written beside the refit)
    xl_text, xl_new = xl_extra(xl, done)
    # (the new path gets the patches of the mesh it was made from; a patch file that holds no appearances gives none)
    patched = {t for s, t in done if s == t or app_state(s, t) in ("yes", "unknown")}
    bad = buffer_gate(arch, {t: meshes[s] for s, t in done}, patched, step(log, STEPS[6], len(done)))
    if bad:  # never hand out an archive with broken buffers
        raise ToolError(
            "the safety check found broken data, so no file was written: "
            + "; ".join(bad)
        )
    prefix = ("!!!" if static else "") + tgt.capitalize() + "Refit_"
    final = os.path.join(out, prefix + free_name(arch, name, other_name, prefix, out, game) + ".archive")
    final_xl = put_out(arch, final, xl_text)
    log(
        "Done: %s (%d mesh(es) refit%s)"
        % (
            os.path.basename(final),
            len(done),
            ", replaces the original meshes" if static else "",
        )
    )
    if xl_text:
        log(
            "  with %s: it gives the %d new mesh(es) the outfit's materials. The two files belong together: copy BOTH into archive\\pc\\mod (without the .xl "
            "the game crashes when the item is put on)."
            % (os.path.basename(final_xl), len(xl_new))
        )
    return final
