r"""The game's own clothes: what V can wear, read from the game's files, and their refit.

No WolvenKit is needed for the list:
- TweakDB (r6\cache\tweakdb*.bin) names every clothing item: appearanceName 't1_jumpsuit_01_basic_02_' = look 'basic_02'
  of ...\player\items\<area>\t1_jumpsuit_01.app, displayName = the key of its name in the game's language files.
- each look in such an .app ('basic_02_w' = female V, '..._w_fpp' = first person) lists the files it needs, with full
  paths, also for clothes of newer game patches that WolvenKit's name list doesn't know.

A choice of clothes is a small file (clothes_file) that goes through core.run_batch like a download: install, uninstall,
'Refit again' and 'one .archive' work as for every outfit.
"""

import glob, hashlib, json, os, re, shutil, struct, zlib

import numpy as np

import core, rdar

ARCHIVES = (  # where V's clothes are
    ("content", "basegame_4_appearance.archive"),
    ("ep1", "ep1_2_gamedata.archive"),
    ("ep1", "ep1_1_nightcity.archive"),
)
ITEMS = "%s\\characters\\appearances\\player\\items\\%s%s.app"
AREAS = ("", "feet\\", "head\\", "legs\\", "outfit\\", "torso\\")
GARMENT = re.compile(r"^(?:base|ep1)\\characters\\garment\\player_equipment\\(\w+)\\([^\\]+)\\[^\\]+\.mesh$")
SHADOW = re.compile(r"_shadow(?:mesh)?\.mesh$")
NEW = {"h1_086_mask__high_tech", "h1_087_specs__king", "l1_103_pants__military", "s1_088_boot__military"}  # patch 2.5, besides every garment number from 200 on
# Meshes other people in the game wear too (patch 2.5): made by dev/npc_scan.py, which reads every game file.
SHARED = set(
    """
    g1_012_pwa_gloves__trauma_no_protection i1_122_pwa_full__devices i1_122_pwa_full__devices_dec_sticker
    l1_012_pwa_pants__jeans_above_ankle l1_063_pwa_pants__leather l1_081_pwa_pants__suit l1_pwa_pants__basic_shadow
    s1_027_pwa_shoe__heel_pointy s1_056_pwa_boot__biker s1_059_pwa_shoe__judy s1_063_pwa_shoe__mexican
    s1_063_pwa_shoe__mexican_harness s1_066_pwa_boot__bovver s1_066_pwa_boot__bovver_laces_01
    s1_066_pwa_boot__bovver_metal_tip_01 s1_088_pwa_boot__military s1_204_pwa_shoes__iconamerica
    s1_pwa_boot__ankle_shadow s1_pwa_boot__biker_shadow s1_pwa_boots__formal_shadow s1_pwa_casual_basic_shadow
    s1_pwa_formal__heels_shadow t1_011_pwa_tank__plain t1_012_pwa_tank__open_sides t1_079_pwa_tshirt__casual
    t2_148_pwa_jacket__harford_slim t2_pma_formal__basic_shadow t2_pwa_formal__basic_shadow
    """.split()
)
SECONDS_PER_MB = 25  # for the time estimate; measured: 8 garments, 10.8 MB of meshes, 5 min on one core
END = ".gameclothes"  # a choice of clothes, see clothes_file


# ---------------- reading the game's files ----------------


def _string(d, o):
    """A length-prefixed string at o -> (bytes, where it ends)."""
    b = d[o]
    o += 1
    n, shift, more = b & 63, 6, b & 64
    while more:
        b = d[o]
        o += 1
        n |= (b & 127) << shift
        shift, more = shift + 7, b & 128
    return d[o : o + n], o + n


KEYS = np.dtype([("k", "<u8"), ("i", "<u4")])
CNAMES, LOCKEYS = 0xA5E23DE2A2657AF9, 0xC5527AD607D034ED  # the TweakDB value types used here


def tweak_looks(d):
    """TweakDB file content d -> [(an item's appearanceName, language key of its name or 0)] of V's clothing items."""
    types = {}
    for i in range(struct.unpack_from("<I", d, 0x20)[0]):
        h, nv, nk, off = struct.unpack_from("<QIII", d, 0x24 + i * 20)
        types[h] = nv, nk, off

    def table(h):
        nv, nk, off = types[h]
        o, vals = off + 4, []
        if h == LOCKEYS:
            vals, o = struct.unpack_from("<%dQ" % nv, d, o), o + 8 * nv
        else:
            for _ in range(nv):
                s, o = _string(d, o)
                vals.append(s.decode("utf-8", "replace"))
        k = np.frombuffer(d, KEYS, nk, o + 4)
        return vals, dict(zip(k["k"].tolist(), k["i"].tolist()))

    (names, name_of), (keys, key_of) = table(CNAMES), table(LOCKEYS)
    recs = struct.unpack_from("<I", d, 20)[0]
    # a value's id is the checksum and length of '<record>.<field>', and the checksum goes on from the record's
    field = lambda k, f: zlib.crc32(f, k & 0xFFFFFFFF) | ((k >> 32 & 0xFF) + len(f)) << 32
    out = []
    for k in np.frombuffer(d, KEYS, struct.unpack_from("<I", d, recs)[0], recs + 4)["k"].tolist():
        a, e = name_of.get(field(k, b".appearanceName")), name_of.get(field(k, b".entityName"))
        if a is not None and e is not None and names[e].startswith("player_"):
            i = key_of.get(field(k, b".displayName"))
            out.append((names[a], 0 if i is None else keys[i]))
    return out


def _tables(h):
    """The names and the chunks (exports) of a CR2W file's objects part h, and the files it refers to."""
    t = [struct.unpack_from("<II", h, 40 + 12 * i) for i in range(5)]

    def text(o):
        o += t[0][0]
        return h[o : h.index(b"\0", o)].decode("utf-8", "replace")

    names = [text(struct.unpack_from("<I", h, t[1][0] + 8 * i)[0]) for i in range(t[1][1])]
    refs = [text(struct.unpack_from("<I", h, t[2][0] + 8 * i)[0]) for i in range(t[2][1])]
    chunks = [struct.unpack_from("<HHIIIII", h, t[4][0] + 24 * i) for i in range(t[4][1])]
    return names, refs, [(names[c[0]], c[4], c[3]) for c in chunks]


def app_looks(h):
    """{appearance name (set_01.app writes '_media_01_t1_w'): [files it needs]} of an .app file's objects part."""
    names, refs, chunks = _tables(h)
    out = {}
    for cls, at, size in chunks:
        if cls != "appearanceAppearanceDefinition":
            continue
        o, name, need = at + 1, "", []
        while o + 8 <= at + size:
            n, _, sz = struct.unpack_from("<HHI", h, o)
            if not n:
                break
            if names[n] == "name":
                name = names[struct.unpack_from("<H", h, o + 8)[0]]
            elif names[n] == "resolvedDependencies":
                c = struct.unpack_from("<I", h, o + 8)[0]
                need = [refs[i - 1] for i in struct.unpack_from("<%dH" % c, h, o + 12) if i]
            # (proxyMesh, a look's shape from far away: patch 2.5 names 92 for female V, none of them is in the game)
            o += 4 + sz
        out[name.strip("_")] = [rdar.low(p) for p in need]
    return out


ENTRY = re.compile(rb"\n\0\x0b\0\x0c\0\0\0(.{8})", re.S)  # primaryKey: Uint64


def item_names(game, lang):
    """{language key: the text the game shows for female V} in the language lang ('de', 'pt-BR'), else English."""
    out = {}
    code = {"es": "es-es", "pt-BR": "pt-br", "zh-CN": "zh-cn", "en": "en-us", "ja": "jp-jp", "ko": "kr-kr"}.get(lang, "%s-%s" % (lang, lang))
    for top, root in ("content", "base"), ("ep1", "ep1"):
        for a, c in ((_text_archive(lang), code), ("en", "en-us")):
            b, _ = rdar.find_file(
                [os.path.join(game, "archive", "pc", top, "lang_%s_text.archive" % a)],
                r"%s\localization\%s\onscreens\onscreens_final.json" % (root, c),
            )
            if b:
                break
        if not b:
            continue
        names, _, _ = _tables(b)
        for m in ENTRY.finditer(b):
            o, text = m.end(), {}
            while o + 8 <= len(b):  # its fields: secondaryKey, femaleVariant, maleVariant; the entry ends with a 0
                n, _, sz = struct.unpack_from("<HHI", b, o)
                if not n or n >= len(names) or names[n] == "primaryKey":
                    break
                text[names[n]] = _string(b, o + 8)[0]
                o += 4 + sz
            t = text.get("femaleVariant") or text.get("maleVariant")
            if t:
                out[struct.unpack("<Q", m[1])[0]] = t.decode("utf-8", "replace")
    return out


def _text_archive(lang):
    return {"es": "es-es", "pt-BR": "pt", "zh-CN": "zh-cn"}.get(lang, lang)


# ---------------- the list ----------------


def _index(game):
    """{path hash: (the archive's Rdar, its file entry)} of the game archives with V's clothes."""
    out = {}
    for d, f in ARCHIVES:
        a = os.path.join(game, "archive", "pc", d, f)
        if os.path.isfile(a):
            r = rdar.Rdar(a)
            for x in r.files:
                out.setdefault(x[0], (r, x))
    return out


def _objects(where, path):
    """The objects part of game file `path`, None when the game has no such file."""
    r, x = where.get(rdar.fnv(path), (None, None))
    if not r:
        return None
    off, zs, size = r.segs[x[3]]
    with open(r.path, "rb") as f:
        f.seek(off)
        return rdar.seg_raw(f.read(zs), size)


def looks(game, where):
    """[(files the look needs, [language keys of the items that show it])] of every look of female V's clothes."""
    db = os.path.join(game, "r6", "cache", "tweakdb%s.bin")
    db = db % "_ep1" if os.path.isdir(os.path.join(game, "archive", "pc", "ep1")) and os.path.isfile(db % "_ep1") else db % ""
    with open(db, "rb") as f:
        items = tweak_looks(f.read())
    keys = {}  # .app name -> {look: language keys}
    for name, key in items:
        m = re.match(r"(.+?_\d\d)_(.+?)_*$", name)
        if m:
            keys.setdefault(m[1], {}).setdefault(m[2], set()).add(key)
    out = []
    for app, by in keys.items():
        for root in "base", "ep1":
            for area in AREAS:
                h = _objects(where, ITEMS % (root, area, app))
                for look, need in app_looks(h).items() if h else ():
                    m = re.fullmatch(r"(.+)_w(_fpp|_buzz|_dreads|_short|_long|_partial)*", look)
                    if m:
                        out.append((need, sorted(by.get(m[1], ()))))
    return out


LAYERS = {"t0": "BodyUnder", "t1": "TorsoInner", "t2": "TorsoOuter", "l1": "LegsMiddle"}  # refit.LAYER_SLOTS
WHOLE = {"t1": "BodyInner", "t2": "BodyOuter"}  # overalls and suits: they cover the legs too
GROUPS = (  # as the window lists them: heading, start of the garment's name
    ("Bodysuits", "t0"),
    ("Tops", "t1"),
    ("Jackets and coats", "t2"),
    ("Trousers and skirts", "l"),
    ("Shoes", "s"),
    ("Gloves and extras", ""),
)


def layer_slot(garment):
    """The clothing layer of a garment or mesh by its name ('t2_206_jacket__tw3_coat'), None: shoes and extras."""
    k = garment[:2]
    return WHOLE.get(k) if re.search(r"_(full|body|jumpsuit)__", garment) and k in WHOLE else LAYERS.get(k)


def clothes(game, lang="en"):
    """V's clothes: [{"id": 't2_206_jacket__tw3_coat', "group", "names": [item names in lang], "meshes", "shadows",
    "shared": [mesh paths], "new": came with patch 2.5, "size": bytes}], in the window's order.
    shared: meshes other people in the game wear too, and what V wears together with them. Other people's clothes would
    change with V's, so these are not in "meshes" and never refit; a garment that is all shared has no "meshes".
    ponytail: female V only; male V needs his own SHARED list (dev/npc_scan.py)"""
    core.ensure_oodle(game)
    where = _index(game)
    out, texts = {}, item_names(game, lang)
    for need, keys in looks(game, where):
        mine = [p for p in need if GARMENT.match(p) and rdar.fnv(p) in where]
        worn = [p for p in mine if not SHADOW.search(p) and not GARMENT.match(p)[1] == "head"]
        for p in worn:
            m = GARMENT.match(p)
            g = re.sub(r"_p?[mw]a_", "_", m[2], count=1)
            e = out.setdefault(g, dict(id=g, names={}, meshes=set(), shared=set(), shadows=set()))
            e["meshes"].add(p)
            if any(os.path.basename(q)[:-5] in SHARED and GARMENT.match(q)[2] == m[2] for q in worn):
                e["shared"].add(p)
            letter = os.path.basename(p)[:2]
            e["shadows"] |= {s for s in mine if SHADOW.search(s) and os.path.basename(s)[:2] == letter}
            for k in keys:
                if k in texts:
                    e["names"].setdefault(texts[k])
    size = lambda p: sum(z for _, z, _ in (lambda r, x: r.segs[x[3] : x[4]])(*where[rdar.fnv(p)]))
    for g, e in out.items():
        e["meshes"], e["shared"] = sorted(e["meshes"] - e["shared"]), sorted(e["shared"])
        e["shadows"] = sorted(p for p in e["shadows"] if os.path.basename(p)[:-5] not in SHARED)
        e["names"] = list(e["names"])
        e["new"] = bool(re.match(r"\w\d_2\d\d_", g)) or g in NEW
        e["size"] = sum(map(size, e["meshes"] + e["shadows"]))
        e["group"] = next(i for i, (_, k) in enumerate(GROUPS) if g.startswith(k))
    return sorted(out.values(), key=lambda e: (e["group"], e["id"]))


def covered(game, paths, tag):
    """{mesh path: installed mod that replaces it and is left alone}: made for body tag, or its name says no body. One
    made for another body doesn't count: the refit is loaded before it. This tool's own refits don't count either."""
    want, out = {rdar.fnv(p): p for p in paths}, {}
    for a in sorted(glob.glob(os.path.join(glob.escape(core.mod_dir(game)), "**", "*.archive"), recursive=True)):
        name = os.path.basename(a)
        if core.REFIT_NAME.match(name):
            continue
        try:
            hit = rdar.Rdar(a).hashes() & want.keys()
        except Exception:  # broken: the game shows nothing of it
            continue
        body = core.guess_body([name]) if hit else None
        if hit and (not body or body[1] == tag):
            for h in hit:
                out.setdefault(want[h], name)
    return out


def shown(game, tag, lang="en"):
    """clothes() for the window, each with what is in the game now: "by": mods that replace it, "left": all of it is
    replaced and stays with that mod, "refit": the body of this tool's refit of it, or ""."""
    have = clothes(game, lang)
    taken = covered(game, [p for e in have for p in e["meshes"]], tag)
    mine = {}
    for r in core.installed_refits(game):
        try:
            for h in rdar.Rdar(os.path.join(core.mod_dir(game), r["file"])).hashes():
                mine.setdefault(h, core._refit_body(r["file"]) or "")
        except Exception:  # broken: the game shows nothing of it
            pass
    for e in have:
        e["by"] = sorted({taken[p] for p in e["meshes"] if p in taken})
        e["left"] = bool(e["meshes"]) and all(p in taken for p in e["meshes"])
        e["refit"] = next((mine[rdar.fnv(p)] for p in e["meshes"] if rdar.fnv(p) in mine), "")
    return have


# ---------------- a choice of clothes, as a "download" ----------------


def is_choice(path):
    return path.lower().endswith(END)


def clothes_file(ids, take_covered=False):
    """Save a choice of clothes (garment ids) -> the file to refit. take_covered: also what an installed mod already
    replaces. The same choice is the same file, so its next refit takes the place of the last one."""
    ids = sorted(set(ids))
    name = "Game clothes " + (ids[0] if len(ids) == 1 else "%d_items_%s" % (len(ids), hashlib.sha1("|".join(ids).encode()).hexdigest()[:7]))
    d = os.path.join(core.DATA, "game_clothes")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name + END)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"clothes": ids, "take_covered": bool(take_covered)}, f, indent=1)
    return p


def unpack(path, dest, game, tag, log):
    """The meshes of a choice of clothes, read from the game's archives into dest (under their game paths).
    -> ({mesh path: clothing layer}, the mesh paths whose layers are kept apart), for refit.refit_mod; None: nothing to do."""
    with open(path, encoding="utf-8") as f:
        want = json.load(f)
    have = {e["id"]: e for e in clothes(game)}
    gone = [g for g in want["clothes"] if g not in have]
    if gone:
        log("Not in this version of the game (any more): %s" % ", ".join(gone))
    pick = [have[g] for g in want["clothes"] if g in have]
    for e in pick:
        if e["shared"]:
            log("  %s%s: left as it is, other people in the game wear it too and their clothes would change with V's" % (e["id"], " (some of its versions)" if e["meshes"] else ""))
    taken = {} if want.get("take_covered") else covered(game, [p for e in pick for p in e["meshes"]], tag)
    for e in pick:
        by = sorted({taken[p] for p in e["meshes"] if p in taken})
        if by:
            all_ = all(p in taken for p in e["meshes"])
            log("  %s%s: %s already replaces it, left to that mod" % (e["id"], "" if all_ else " (some of its parts)", ", ".join(by)))
    todo = {}
    for e in pick:
        mine = [p for p in e["meshes"] if p not in taken]
        todo.update(dict.fromkeys(mine, e["id"]))
        todo.update(dict.fromkeys(e["shadows"] if mine else (), ""))
    where = _index(game)
    for p in todo:
        r, x = where[rdar.fnv(p)]
        to = os.path.join(dest, p)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        with open(r.path, "rb") as f, open(to, "wb") as out:  # the file as it was before packing: only its objects part unpacked
            for i, (off, zs, size) in enumerate(r.segs[x[3] : x[4]]):
                f.seek(off)
                b = f.read(zs)
                out.write(b if i else rdar.seg_raw(b, size))
    if not todo:
        return None
    # two garments of one layer are not worn together, so with those there is no 'over' and 'under'
    layers = [g[:2] for g in dict.fromkeys(todo.values()) if g[:2] in LAYERS]
    together = 1 < len(layers) == len(set(layers))
    if len(layers) > 1 and not together:
        log("  Each garment is refit for itself. (To keep clothes you wear over each other apart, refit just those together: at most one bodysuit, top, jacket and trousers.)")
    slots = {p: layer_slot(os.path.basename(p).replace("_pwa_", "_").replace("_pma_", "_")) for p in todo}
    return {p: s for p, s in slots.items() if s}, {p for p, g in todo.items() if g and together}


def take_out_of_older(archive, game, wk, log):
    """The meshes of the refit `archive`, just installed, are taken out of the older game clothes refits in the game: of
    two archives with the same mesh the game shows the one that comes first by name, whichever is newer. An older refit
    with nothing else in it goes. (INSTALL_LOCK is held.)"""
    mine, name = rdar.Rdar(archive).hashes(), os.path.basename(archive)
    for e in core.installed_refits(game):
        parts = core.again_parts(e.get("again")) or [{}]
        p = os.path.join(core.mod_dir(game), e["file"])
        if e["file"].lower() == name.lower() or not all(is_choice(r.get("source") or "") for r in parts):
            continue
        both = rdar.Rdar(p).hashes() & mine
        if not both:
            continue
        if both == rdar.Rdar(p).hashes():
            log("Taking out the older refit of these clothes: %s" % e["file"])
            core.uninstall([e], log, locked=True)
            continue
        work = core._work_dir("older")
        try:
            src, out = os.path.join(work, "src"), os.path.join(work, "out")
            os.makedirs(src), os.makedirs(out)
            core.run([wk, "unbundle", p, "-o", src], game)
            for f in glob.glob(os.path.join(glob.escape(src), "**", "*.mesh"), recursive=True):
                if rdar.fnv(os.path.relpath(f, src)) in both:
                    os.remove(f)
            core.run([wk, "pack", src, "-o", out], game, ok="Finished packing")
            new = (glob.glob(os.path.join(out, "*.archive")) or [None])[0]
            if not new or rdar.Rdar(new).hashes() != rdar.Rdar(p).hashes() - both or not rdar.Rdar(new).crc_ok:
                raise core.ToolError("the rest of it could not be packed again")
            core.change_files({p: new}, (), lambda: core.restamp(e, p, log))
            log("%d piece(s) of this refit were also in the older %s: taken out there" % (len(both), e["file"]))
        except (RuntimeError, OSError, core.ToolError) as x:
            log("Warning: the older %s also holds %d piece(s) of this refit and could not be changed (%s). Take it out with 'Uninstall...'." % (e["file"], len(both), str(x)[:200]))
        finally:
            shutil.rmtree(work, ignore_errors=True)
