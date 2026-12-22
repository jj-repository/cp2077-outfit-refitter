r"""Which of V's garment meshes do other people in the game wear? Makes gameclothes.SHARED anew after a game patch.

python dev\npc_scan.py "<game folder>" [folder for the results, one .json per archive: a stopped scan goes on there]
Reads every file of the game's archives (about 10 minutes, one CPU core, nothing is unpacked to disk). An .app file names
its meshes by path or only by hash, deep inside its compiled data, so each file is searched for both.
"""

import json, os, re, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core, gameclothes as gc, rdar

# types without people in them (textures, meshes, animations ...): most of the game's size
SKIP = set(
    "CMesh CBitmapTexture Multilayer_Mask Multilayer_Setup CMaterialInstance CMaterialTemplate animAnimSet animRig "
    "CTextureArray CCubeTexture CGIDataResource worldNavigationTileResource physicsSectorCacheArtifact worldEffect "
    "CMaterialLayerLibrary CTerrainSetup worldTerrainCollisionResource CEnvProbeResource rendFont "
    "CReflectionProbeDataResource".split()
)
# V herself besides the clothing items
OWN = (
    "base\\characters\\appearances\\player\\replacer\\cyberspace_wa.app",
    "base\\characters\\common\\player_base_bodies\\appearances\\t0_000_base__full.app",
    "base\\characters\\common\\player_base_bodies\\appearances\\t0_000_base__full_censored.app",
)
TAIL = re.compile(rb"[A-Za-z0-9_\\/ .\-]+$")


def finder(paths):
    """-> f(bytes) = the paths named in them, by text or by hash"""
    want = {rdar.fnv(p): p for p in paths}
    text = {p.encode(): p for p in paths}
    W = np.array(sorted(want), np.uint64)
    low = np.zeros(65536, bool)
    low[(W & np.uint64(0xFFFF)).astype(int)] = True

    def find(b):
        out = set()
        if len(b) >= 8:
            a = np.frombuffer(b, np.uint8)
            i = np.flatnonzero(low[a[:-7].astype(np.uint16) | (a[1:-6].astype(np.uint16) << 8)])
            if len(i):
                v = a[i[:, None] + np.arange(8)].copy().view(np.uint64).ravel()
                out |= {want[h] for h in v[W[np.minimum(np.searchsorted(W, v), len(W) - 1)] == v].tolist()}
        i = b.find(b".mesh") if b"player_equipment" in b else -1
        while i >= 0:
            m = TAIL.search(b[max(0, i - 260) : i])
            if m and m[0].lower() + b".mesh" in text:
                out.add(text[m[0].lower() + b".mesh"])
            i = b.find(b".mesh", i + 5)
        return out

    return find


def scan(archive, find):
    """{file hash: [its type, [the garment meshes it names]]} of one game archive"""
    r, out = rdar.Rdar(archive), {}
    with open(archive, "rb") as f:

        def part(k):
            o, z, size = r.segs[k]
            f.seek(o)
            return rdar.seg_raw(f.read(z), size)

        for x in r.files:
            if x[3] >= x[4]:
                continue
            b = part(x[3])
            kind = gc._tables(b)[2][:1] if b[:4] == b"CR2W" else ()
            kind = kind[0][0] if kind else "?"
            if kind in SKIP:
                continue
            got = find(b)
            for k in range(x[3] + 1, x[4]) if kind != "?" else ():
                got |= find(part(k))
            if got:
                out[str(x[0])] = [kind, sorted(got)]
    return out


def main(game, dest="npc_scan"):
    core.ensure_oodle(game)
    where = gc._index(game)
    paths = {p for need, _ in gc.looks(game, where) for p in need if gc.GARMENT.match(p) and "\\head\\" not in p and rdar.fnv(p) in where}
    own = {rdar.fnv(p) for p in OWN}
    with open(os.path.join(game, "r6", "cache", "tweakdb_ep1.bin"), "rb") as f:
        for app in {m[1] for a, _ in gc.tweak_looks(f.read()) for m in [re.match(r"(.+?_\d\d)_", a)] if m}:
            own |= {rdar.fnv(gc.ITEMS % (r, a, app)) for r in ("base", "ep1") for a in gc.AREAS}
    find, shared, other = finder(paths), set(), {}
    os.makedirs(dest, exist_ok=True)
    for d in "content", "ep1":
        for a in sorted(os.listdir(os.path.join(game, "archive", "pc", d))):
            if not a.endswith(".archive") or re.search("^lang_|^audio_|_video|_gi|_terrain|_animation", a):
                continue
            save, t = os.path.join(dest, a + ".json"), time.time()
            if not os.path.exists(save):
                res = scan(os.path.join(game, "archive", "pc", d, a), find)
                with open(save, "w") as f:
                    json.dump(res, f)
                print("%s: %d s" % (a, time.time() - t), flush=True)
            with open(save) as f:
                for h, (kind, ms) in json.load(f).items():
                    if kind == "appearanceAppearanceResource" and int(h) not in own:
                        shared |= {os.path.basename(m)[:-5] for m in ms if m in paths}
                    elif kind != "appearanceAppearanceResource":
                        other.setdefault(kind, set()).update(os.path.basename(m)[:-5] for m in ms)
    print("worn by other people too (gameclothes.SHARED):\n" + " ".join(sorted(shared)))
    for kind, ms in other.items():  # .ent files of V's own items and pieces lying around in the world
        print("also named in %s: %d meshes" % (kind, len(ms)))
    gone = gc.SHARED - shared
    print("new: %s\nno longer: %s" % (sorted(shared - gc.SHARED), sorted(gone)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
