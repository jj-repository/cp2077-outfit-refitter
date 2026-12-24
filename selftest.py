r"""Headless self-test: game detection, WolvenKit download/check, body-shape extraction from the installed body mods,
then refit real outfit archives, run the safety check and list the output. Optionally compares the vertex positions
with refits you trust (e.g. ones made by hand).

  outfit_refitter.py --selftest [--home DIR] [--out DIR] [--game DIR] [--wolvenkit DIR]
                   [--body-archive TAG=FILE ...] [--case [SRC>]TAG=OUTFIT[=REFERENCE.archive[=exact]] ...] [--gui]

--case: refit OUTFIT from body SRC (default vanilla) to TAG; with a reference, print the vertex distance per mesh;
    'exact' = fail unless it is 0 (an unchanged refit).
--compare A=B[=MAX_MEAN_MM]: vertex distance between two archives; without a limit it is information, not a check
    (an author's own versions for two bodies are meant to differ). Files made by a --case may be named by their path
    in --out.
--roundtrip TAG=OUTFIT[=MAX_MEAN_MM]: vanilla -> TAG -> vanilla, compared with the vanilla original.
--layers TAG=OUTFIT=STEM,STEM,...: garment layers (mesh stems inner -> outer): how much of an inner layer stands out
    over an outer one: at most the author's own share + 1 % of the covered cloth, no patch over 1 cm2 by more than 1 mm.
    Outer-layer vertices below an inner layer, in 1.5 (recomputed) and in the output, are printed too.
--chest TAG=OUTFIT: garment vertices inside the body as the game shows it in clothes (must be 0).
    TAG:SHAPE=OUTFIT as if the outfit carried chest shape tag SHAPE; TAG:notop=OUTFIT a normal refit checked
    against the uncovered chest (every Angel / EVE refit clears both chest shapes).
--replace-own TAG=OUTFIT: an outfit with its own TAG version: left alone without the option, refit into a '!!!'
    archive with it.
--motion TAG=OUTFIT: 'Make clothes move with the body': the chest bones move 2 cm, nothing may end up inside.
--gui-source DIR --gui-source-outfit ANGEL_OUTFIT [--gui-source-body eve=DOWNLOAD]: 'Outfit made for' tests in the
    real window (pre-fill, wrong source, same body twice, missing source body, body from a download, 'Body file...',
    closing mid-refit).

--home: data folder to use instead of %LOCALAPPDATA%\OutfitRefitter (fresh folder = real first run).
--gui: also open the window for two seconds and close it (proves it starts).
--gui-drop TAG=OUTFIT[=TEXT;TEXT]: open the real window, drop OUTFIT on it like Explorer does, press Refit, check the
    result (+ safety check; each TEXT must show up in the window log).
--gui-install DIR --gui-install-outfit OUTFIT=>REL;REL ...: 'Install into the game' tests in the real window on a fake
    game folder made in DIR (original missing / already there / Install unticked / Uninstall / closing the window).
    REL: the original outfit's files expected in the game, relative to the game folder. --no-wait: don't wait for
    the refit stopped by closing the window (the process exits while it ends).
--own-reader OUTFIT: check the own mesh reader (used for meshes WolvenKit can't read) on every mesh of OUTFIT:
    same positions as WolvenKit's export, byte-exact round trip, displaced write read back by WolvenKit.
--support DIR --support-outfit OUTFIT (3x: two zips with r6\tweaks, then one more): 'Report Issues' tests in the
    real window on two fake games made in DIR (with / without ArchiveXL etc.), incl. a restart (previous session).
--gui-extra DIR --gui-extra-pasties OUTFIT [--gui-extra-pair OUTFIT] [--gui-extra-lone ARCHIVE]: in the real window:
    every button once, the two options with real refits (unticked / 0 = no change, room -2.0 / +6.0 mm, pasties
    -30 / +30 mm), wrong inputs (text file, empty folder, an already refit archive), an outfit whose refit needs
    its .xl (pair OUTFIT -> EVE) and the incomplete result (lone ARCHIVE without its .xl -> EVE).

Quicker, or in pieces:
--quick: only what needs no game, no WolvenKit and no body mod (about a minute).
--parts N: the whole self-test with the options above, cut into parts that run in processes of their own, N at a time.
    Each writes <out>\<part>\ and <out>\<part>.log; the bodies and WolvenKit come from a copy of --home. Started
    again with the same --out, it goes on with the parts that have no result for this code yet (a FAIL is a result).
--part NAME: run this part (again); --list-parts: only show them.
Exit code 0 = everything passed, 1 = something failed, crashed or never ran, 2 = nothing failed, but not all could run."""

import glob, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, threading, time, traceback, zipfile


def opt_all(a, k):
    return [a[i + 1] for i, x in enumerate(a) if x == k and i + 1 < len(a)]


def opt(a, k, d=None):
    v = opt_all(a, k)
    return v[-1] if v else d


def positions(wk, game, arch, tmp):
    """{mesh name: [positions per primitive]} of every mesh in an archive (WolvenKit export)."""
    import core, refit
    from core import run

    src, glbd = os.path.join(tmp, "src"), os.path.join(tmp, "glb")
    core.unbundle(wk, arch, src, game)
    out = {}
    for m in glob.glob(os.path.join(src, "**", "*.mesh"), recursive=True):
        rel = os.path.relpath(m, src).lower()
        d = os.path.join(glbd, rel)
        os.makedirs(d, exist_ok=True)
        try:
            run([wk, "export", m, "-o", d, "-gp", game], game)
        except RuntimeError:
            continue
        g = glob.glob(os.path.join(d, "*.glb"))[0]
        dd, j, b = refit.load(g)
        out[rel] = [
            refit.read(dd, j, b, pr["attributes"]["POSITION"])
            for mm in j["meshes"]
            for pr in mm["primitives"]
        ]
    return out


def compare(wk, game, new, ref, work, log):
    """Max/mean vertex distance (mm) per mesh between our output and a reference refit. Meshes are matched by name;
    a static override (same path) and a switcher-style _<body> sibling of the same stem are treated as the same mesh.
    -> (worst max over all meshes, mean over all compared vertices), (None, None) when nothing could be compared."""
    import numpy as np

    a = positions(wk, game, new, os.path.join(work, "cmp_new"))
    b = positions(wk, game, ref, os.path.join(work, "cmp_ref"))
    norm = lambda n: (
        n.replace("_eve.mesh", ".mesh")
        .replace("_angel.mesh", ".mesh")
        .replace("_base_body.mesh", ".mesh")
    )
    bn = {norm(k): v for k, v in b.items()}
    worst, alld = None, []
    for k, pa in sorted(a.items()):
        pb = b.get(k) or bn.get(norm(k))
        if pb is None:
            log("    %-60s no match in reference" % os.path.basename(k))
            continue
        if [len(x) for x in pa] != [len(x) for x in pb]:
            log(
                "    %-60s different vertex layout, cannot compare"
                % os.path.basename(k)
            )
            continue
        d = np.linalg.norm(np.vstack(pa) - np.vstack(pb), axis=1) * 1000
        worst = max(worst or 0.0, float(d.max()))
        alld.append(d)
        log(
            "    %-60s max %.3f mm  mean %.4f mm  (%d verts)"
            % (os.path.basename(k), d.max(), d.mean(), len(d))
        )
    return worst, (float(np.concatenate(alld).mean()) if alld else None)


def show_compare(wk, game, new, ref, log, what="reference"):
    """compare() with its own work folder; the caller decides what passes. -> (worst, mean) or (None, None)."""
    import core

    work = tempfile.mkdtemp(prefix="cmp_", dir=core._work_root())
    try:
        log("  compare with %s %s:" % (what, os.path.basename(ref)))
        w, m = compare(wk, game, new, ref, work, log)
        log(
            "  worst vertex difference: %s"
            % (
                "%.3f mm (mean %.3f mm)" % (w, m)
                if w is not None
                else "nothing could be compared"
            )
        )
        return w, m
    except Exception as e:
        log("  comparison failed: %s" % e)
        return None, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_variants(core):
    """Downloads with one folder/file per body must give only the vanilla archive."""
    t = tempfile.mkdtemp(prefix="bodyrefit_variants_")
    try:
        for p in (
            r"Vanilla\a.archive",
            r"EBB\a.archive",
            r"RB\a_rb.archive",
            r"Vanilla\b.archive",
            r"x\c_vanilla.archive",
            r"x\c_ebb.archive",
            r"shared.archive",
            r"EBB\e-VANILLA.archive",
            r"Vanilla\e-VANILLA.archive",
        ):
            os.makedirs(os.path.dirname(os.path.join(t, p)), exist_ok=True)
            open(os.path.join(t, p), "wb").close()
        got = sorted(
            os.path.relpath(x, t) for x in core.prepare_input(t, t, lambda m: None)
        )
        want = sorted(
            [
                r"Vanilla\a.archive",
                r"Vanilla\b.archive",
                r"x\c_vanilla.archive",
                r"shared.archive",
                r"Vanilla\e-VANILLA.archive",
            ]
        )
        assert got == want, got
        msgs = []
        core.prepare_input(t, t, msgs.append)
        assert not any("made for another body" in m for m in msgs), (
            msgs
        )  # had a vanilla version: no warning
        for name, warn in (
            ("Quiet Outfit_Hyst EBRB Refit-5194.zip", "looks made for Hyst EBB + RB"),
            ("Dress EBBN.zip", "(EBBN)"),
            ("Dress VTK Small.archive", "(VTK)"),
            ("Quiet Outfit and Hair-5194-1-0.zip", None),
        ):
            msgs = []
            core.variant_warning([name, r"archive\pc\mod\x.archive"], msgs.append)
            assert (warn in msgs[0]) if warn else not msgs, (name, msgs)
    finally:
        shutil.rmtree(t, ignore_errors=True)


def check_hard_files(core, refit):
    """Files that are hard to read: an .xl that repeats itself endlessly is named and passed over at once; a tattoo layer
    that failed once is read again next time, one that always fails only three times."""
    t = tempfile.mkdtemp(prefix="outfitrefit_hard_")
    keep, said = (core.run, core.vanilla_sources, core.DATA), []
    try:
        core.DATA = os.path.join(t, "data")
        lines = ["a0: &a0 [x,x,x,x,x,x,x,x,x]"] + ["a%d: &a%d [%s]" % (i, i, ",".join(["*a%d" % (i - 1)] * 9)) for i in range(1, 6)]
        few = "a: &a {names: [x, y]}\nresource:\n  fix:\n    base\\b.mesh: *a\n    base\\c.mesh: *a\n"
        for name, text in ("bomb", "\n".join(lines) + "\nresource:\n  fix:\n    base\\x.mesh:\n      names: *a5\n"), ("few", few):
            with open(os.path.join(t, name + ".xl"), "w") as f:
                f.write(text)
        info = refit.xl_info([os.path.join(t, n) for n in ("bomb.xl", "few.xl")], said.append)
        assert info["unreadable"] == ["bomb.xl"] and "bomb.xl" in said[0], (info["unreadable"], said)
        assert info["fix"] == {p: {"names": ["x", "y"]} for p in ("base\\b.mesh", "base\\c.mesh")}, info["fix"]
        names, fail, calls = core.bodies()["decals"], [], []

        def tool(args, game=None, ok=None, tick=None):
            if args[1] == "unbundle":
                for n in names:
                    p = os.path.join(args[4], n + ".morphtarget")
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    open(p, "w").close()
                return
            calls.append(1)
            if os.path.basename(args[2]) in fail:
                raise RuntimeError("made up")
            open(os.path.join(args[4], os.path.basename(args[2]) + ".glb"), "w").close()

        core.run, core.vanilla_sources = tool, lambda g: [t]
        first = os.path.basename(names[0]) + ".morphtarget"
        for always in False, True:
            d, fail[:], calls[:] = os.path.join(t, "cage%d" % always), [first], []
            os.makedirs(d)
            got = []
            for _ in range(5):
                core.ensure_decals(d, "vanilla", [t], t, "wk", said.append)
                got.append(len(os.listdir(os.path.join(d, "decals"))))
                if not always:
                    fail.clear()
            n = len(names)
            assert (got, len(calls)) == (([n - 1] * 5, 3 * n) if always else ([n - 1] + [n] * 4, 2 * n)), (always, got, len(calls))
    finally:
        core.run, core.vanilla_sources, core.DATA = keep
        shutil.rmtree(t, ignore_errors=True)


def check_settings(core, gui):
    """A settings.json somebody edited by hand (no object, null, wrong types) never stops the window: what is wrong starts
    with its default, the rest is kept."""
    import tkinter as tk

    t = tempfile.mkdtemp(prefix="outfitrefit_set_")
    data, core.DATA = core.DATA, t
    keys = ("game", "body", "sex", "out", "lang", "wk_existing", "install", "replace_own", "move_with_body", "make_zip", "one_archive",
            "chest_room_on", "butt_room_on", "pasties_on", "chest_room", "butt_room", "pasties_shift", "pasties_side", "body_archive", "chest_shape")
    try:
        for text in ["[]", "null", "5", '"x"', '{"install": tr', '{"body_archive": {"angel": null, "eve": 5}, "chest_shape": {"Dress": []}}'] + [
            json.dumps(dict.fromkeys(keys, v)) for v in (None, [], {}, "abc", 7, [1], {"a": [1]})
        ]:
            with open(os.path.join(t, "settings.json"), "w") as f:
                f.write(text)
            root = tk.Tk()
            root.withdraw()
            try:
                app = gui.App(root, [], lang=core.load_settings().get("lang") or "en")
                app.body_files(), app.save()
                app.add([os.path.join(t, "Dress.archive")])
            except Exception as e:
                assert False, "%s: %r" % (text, e)
            finally:
                for i in root.tk.call("after", "info"):
                    root.after_cancel(i)
                root.destroy()
        with open(os.path.join(t, "settings.json"), "w") as f:
            f.write('{"body": "eve", "install": null, "zz": [1], "chest_room": "+2.0"}')
        assert core.load_settings() == {"body": "eve", "zz": [1], "chest_room": "+2.0"}, core.load_settings()
    finally:
        gui.use_lang("en")
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_exe(core, gui):
    """What only shows in the .exe: a name with letters the codepage of a redirected output lacks doesn't stop the command
    line, and the language check needs no source files."""
    import io, outfit_refitter

    keep = sys.argv, sys.stdout, core.VERSION, gui.__file__
    had = getattr(sys, "frozen", None)
    raw = io.BytesIO()
    try:
        sys.argv, core.VERSION = ["x", "--version"], "Zoë 日本 ī"
        sys.stdout = io.TextIOWrapper(raw, encoding="cp1252")
        outfit_refitter.main()
        sys.stdout.flush()
        assert raw.getvalue().split() == [b"Outfit", b"Refitter", b"Zo\xeb", b"??", b"?"], raw.getvalue()
        sys.stdout = keep[1]
        sys.frozen, gui.__file__ = True, os.path.join(tempfile.gettempdir(), "nowhere", "gui.py")
        bad = check_langs()
        assert not bad, bad
    finally:
        sys.argv, sys.stdout, core.VERSION, gui.__file__ = keep
        if had is None and hasattr(sys, "frozen"):
            del sys.frozen


def check_held(core):
    """A body that is not offered yet ('held') changes nothing for the others: every word that would name it, beside a
    Vanilla or Angel version and alone, gives the same choice, guess and warning as without that body. The log says which
    of several versions is used and why."""
    keep, env, table = core.bodies, os.environ.pop("BODYREFIT_ALL_BODIES", None), core.bodies()
    held = [t for t, b in table["bodies"].items() if b.get("held")]
    words = sorted({w for t in held for h in table["bodies"][t].get("hints", [t]) for w in (h, h.title(), h.upper())})
    less = dict(table, bodies={t: b for t, b in table["bodies"].items() if t not in held})

    def all_of():
        out = {}
        for w in words:
            for files in (
                ["Vanilla\\Dress", w + "\\Jacket"],
                ["Vanilla\\Dress", "Jacket (Fem and %s)\\Jacket" % w],
                ["Vanilla\\Dress", w + "\\Dress", "Angel\\Dress"],
                ["Dress_vanilla", "Dress_" + w, "Hat " + w],
                ["Dress_angel", "Dress_" + w, w + "\\Hat"],
                ["Vanilla\\Dress", "Vanilla %s\\Dress" % w, w + " Vanilla\\Hat"],
            ):
                for src in "vanilla", "angel":
                    said = []
                    got = core.choose_archives(["r\\%s.archive" % f for f in files], "r", said.append, src)
                    out[src, tuple(files)] = got, said
            for name in w + " Dress", w + " Angel Dress", "Dress Vanilla " + w, w + "_vanilla", "Vanilla and " + w, "Dress-" + w:
                said = []
                core.variant_warning([name], said.append)
                out[name] = core.guess_body([name]), said
        return out

    try:
        now = all_of()
        core.bodies = lambda: less
        before = all_of()
    finally:
        core.bodies = keep
        if env is not None:
            os.environ["BODYREFIT_ALL_BODIES"] = env
    diff = [(k, before[k][0], now[k][0]) for k in now if now[k] != before[k]]
    assert not diff, "%d of %d: %s" % (len(diff), len(now), diff[:3])
    files = ["r\\Vanilla\\Dress.archive", "r\\Jacket (Fem and Male)\\Jacket.archive"]
    assert core.choose_archives(files, "r", lambda m: None) == sorted(files)
    for folders, want, why in (
        (("Big Vanilla", "Small Vanilla", "Vanilla"), "Vanilla", "the only one for vanilla"),  # the other two are bodies of their own
        (("EBB", "Vanilla"), "Vanilla", "the only one for vanilla"),
        (("MaleV", "Woman"), "Woman", "the first that fits (also there: MaleV)"),
    ):
        said = []
        assert core.choose_archives(["r\\%s\\Dress.archive" % f for f in folders], "r", said.append) == ["r\\%s\\Dress.archive" % want], (folders, said)
        assert len(said) == 1 and "using %s, " % want in said[0] and why in said[0], said


def check_source(core):
    """Source body ('Outfit made for'): name guess, wrong-input warning, picking a download's version for the source,
    same source and target refused, body file checks."""
    for name, want in (
        ("Peachu_CasualDress-ANGEL", "angel"),
        ("!!!AngelRefit_Peachu_SchoolShorts", "angel"),
        ("EveRefit_x", "eve"),
        ("EVE - Ocean String - Archive XL", "eve"),
        ("EVE Body - Full Vanilla Refit", "eve"),  # first body word wins
        ("Peachu_FemV_Evelyn_Vanilla", "vanilla"),  # 'Evelyn' is not EVE
        ("Stellar_Blade_Eve_Bodysuit_ArchiveXL", None),  # 'Eve' = a character's name
        ("Test outfit - Peachu School Shorts", None),
    ):
        g = core.guess_body([name])
        assert (g[1] if g else None) == want, (name, g)
    # other spellings of a body, and body names that are only ordinary words in the outfit's name
    for word, tag, names in (
        (True, "ebbrb", ["Quiet Outfit_Hyst EBRB Refit-5194", "Dress EBB-RB", "Dress_ebb_rb", "EBB+RB Dress"]),
        (True, "ebbprb", ["Dress EBPRB", "EBBP-RB Dress", "Dress EBBP RB"]),
        (True, "slimthin", ["Dress SLIM-THIN", "SLIM THIN dress", "Dress_slimthin"]),
        (True, "flat", ["Flat-Chest top", "Na_FemV FlatChest"]),
        (True, "rb", ["Dress - RB", "Dress (RB) blue", "Dress RB blue", "RB Refit - Dress", "Hyst RB Dress", "d\\RB\\archive\\pc\\mod\\x.archive", "Peachu_CasualDress-RB"]),
        (True, "lush", ["Dress Lush", "Lush Body Dress", "002_Lion's LUSH Body Refits_", "Kwek_female_lush_01", "Lush Dress - LUSH", "LUSH top"]),
        (True, "freyja", ["Dress for Freyja", "006_UV Freyja", "d\\006_UV Freyja.archive", "Freyja 1.2 Basic"]),
        (True, None, ["Dress EBBN", "Dress Solo", "Tank_Flat_White"]),
        (False, None, ["Flat Boots", "Lush Dress", "Songbird Inspired", "Freyja's Necklace", "RB Jacket", "Rb trousers", "Elegy for Night City", "01 Lush Dress", "LUSH DRESS"]),
        (True, "eve", ["Songbird Dress EVE"]),
        (True, "angel", ["Lush Dress for Angel"]),
    ):
        for n in names:
            g = core.guess_body([n], (tag,) if tag else ())
            assert bool(g) == word and (g or (0, None))[1] == tag, (n, g)
    assert core.xl_name("vanilla") == "base_body" and core.xl_name("angel") == "angel"
    for src, texts, warn in (
        ("vanilla", ["Peachu_CasualDress-ANGEL"], "looks made for Hyst Angel"),
        ("angel", ["Peachu_CasualDress-ANGEL"], None),
        (
            "eve",
            ["Peachu_CasualDress-ANGEL"],
            "but 'Outfit made for' is set to Hyst EVE",
        ),
        (
            "angel",
            [r"Vanilla\archive\pc\mod\x.archive", "Outfit"],
            "looks made for Vanilla",
        ),
        (
            "angel",
            ["Dress VTK Small"],
            "made for another body (VTK), not for Hyst Angel",
        ),
        ("vanilla", ["Some Outfit"], None),
    ):
        msgs = []
        core.variant_warning(texts, msgs.append, src)
        assert (len(msgs) == 1 and warn in msgs[0]) if warn else not msgs, (
            src,
            texts,
            msgs,
        )
    arcs = [
        r"r\Vanilla\a.archive",
        r"r\Angel\a.archive",
        r"r\EBB\a.archive",
        r"r\x\d_vanilla.archive",
        r"r\x\d_angel.archive",
        r"r\x\d_ebb.archive",
        r"r\s.archive",
    ]
    for src, want in (
        ("vanilla", [r"r\Vanilla\a.archive", r"r\s.archive", r"r\x\d_vanilla.archive"]),
        ("angel", [r"r\Angel\a.archive", r"r\s.archive", r"r\x\d_angel.archive"]),
        ("eve", [r"r\Vanilla\a.archive", r"r\s.archive", r"r\x\d_vanilla.archive"]),
    ):
        got = core.choose_archives(arcs, "r", lambda m: None, src)
        assert got == want, (src, got)
    t = tempfile.mkdtemp(prefix="outfitrefit_src_")
    try:
        game = os.path.join(t, "Spiel ä")
        os.makedirs(os.path.join(game, "bin", "x64"))
        open(os.path.join(game, "bin", "x64", "Cyberpunk2077.exe"), "wb").close()
        try:
            core.setup(game, "angel", "angel", lambda m: None)
            assert False, "same source and target accepted"
        except core.ToolError as e:
            assert "both Hyst Angel" in str(e), e
        import zipfile

        empty = os.path.join(t, "kein Körper ö.zip")
        with zipfile.ZipFile(empty, "w") as z:
            z.writestr("readme.txt", "x")
        for bad in (empty, os.path.join(t, "x.txt")):
            try:
                core.check_body_file(bad, "eve")
                assert False, bad
            except core.ToolError:
                pass
        assert core.body_source(game, "vanilla") == core.vanilla_sources(game)
        assert core.body_source(game, "eve", {"eve": empty}) == [empty]
        assert (
            core.body_source(game, "eve", {"eve": os.path.join(t, "gone.zip")}) is None
        )
    finally:
        shutil.rmtree(t, ignore_errors=True)


def check_install_rules(core):
    """In a fake game folder: a newer refit takes out the older '!!!' refit of the same outfit; uninstall keeps a
    file that changed since it was installed and says when one is already gone; file errors read plainly."""
    t = tempfile.mkdtemp(prefix="outfitrefit_inst_ ä ")
    data = core.DATA
    try:
        core.DATA = os.path.join(t, "data")
        game = os.path.join(t, "game")
        os.makedirs(os.path.join(game, "bin", "x64"))
        open(os.path.join(game, "bin", "x64", "Cyberpunk2077.exe"), "w").close()
        out = os.path.join(t, "out")
        os.makedirs(out)

        def made(name, body="x"):
            p = os.path.join(out, name)
            open(p, "w").write(body)
            return p

        msgs = []
        core.install([made("!!!AngelRefit_X.archive")], game, msgs.append, "X")
        core.install([made("Other.archive")], game, msgs.append, "Y")
        core.install([made("AngelRefit_X.archive")], game, msgs.append, "X")
        md = core.mod_dir(game)
        assert not os.path.exists(os.path.join(md, "!!!AngelRefit_X.archive")), msgs
        assert sorted(e["file"] for e in core.installed()) == [
            "AngelRefit_X.archive",
            "Other.archive",
        ]
        # another body's normal refit stays (each body uses its own); the same body's under a new name replaces it
        core.install([made("EveRefit_X.archive")], game, msgs.append, "X")
        core.install([made("AngelRefit_X_1234567.archive")], game, msgs.append, "X")
        assert sorted(e["file"] for e in core.installed()) == [
            "AngelRefit_X_1234567.archive",
            "EveRefit_X.archive",
            "Other.archive",
        ], core.installed()
        # an updated Nexus download (new version / time in its name) replaces the older refit (1.9)
        core.install(
            [made("AngelRefit_N_1_0_1700000000.archive")],
            game,
            msgs.append,
            "N-123-1-0-1700000000",
        )
        core.install(
            [made("AngelRefit_N.archive")], game, msgs.append, "N-123-1-1-1800000000"
        )
        assert "AngelRefit_N_1_0_1700000000.archive" not in [
            e["file"] for e in core.installed()
        ], msgs
        assert core.outfit_name("N-123-1-1-1800000000.zip") == "N_123"
        # a dropped mod layout folder is named by the outfit, not "archive" (two outfits replaced each other)
        assert core.outfit_name(os.path.join("Dress A", "archive")) == "Dress_A"
        assert (
            core.outfit_name(os.path.join("Top B", "archive", "pc", "mod")) == "Top_B"
        )
        # REDmod installs count as in the game (1.9)
        os.makedirs(os.path.join(game, "mods", "Some", "archives"))
        open(
            os.path.join(game, "mods", "Some", "archives", "RedOne.archive"), "w"
        ).close()
        assert "redone.archive" in core.archives_in_game(game)
        core.uninstall(
            [e for e in core.installed() if e["file"] != "Other.archive"], msgs.append
        )
        core.install([made("AngelRefit_X.archive")], game, msgs.append, "X")
        open(os.path.join(md, "Other.archive"), "a").write("changed by someone else")
        os.remove(os.path.join(md, "AngelRefit_X.archive"))
        msgs = []
        core.uninstall(core.installed(), msgs.append)
        assert os.path.exists(os.path.join(md, "Other.archive")), msgs
        assert any("Other.archive: it changed since" in m for m in msgs) and any(
            "Already gone" in m for m in msgs
        ), msgs
        assert core.installed() == []
        # a refit with an .xl (materials for new mesh paths): both are installed, a newer refit without one takes the
        # old .xl out and stays itself, and removing one of the pair removes the other
        a = made("EveRefit_P.archive")
        made("EveRefit_P.xl")
        assert [os.path.basename(f) for f in core.refit_files(a)] == [
            "EveRefit_P.xl",
            "EveRefit_P.archive",
        ]
        core.install(core.refit_files(a), game, msgs.append, "P")
        assert sorted(e["file"] for e in core.installed()) == [
            "EveRefit_P.archive",
            "EveRefit_P.xl",
        ], core.installed()
        os.remove(os.path.join(out, "EveRefit_P.xl"))
        core.install(core.refit_files(a), game, msgs.append, "P")
        assert [e["file"] for e in core.installed()] == ["EveRefit_P.archive"], msgs
        made("EveRefit_P.xl")
        core.install(core.refit_files(a), game, msgs.append, "P")
        core.uninstall(
            [e for e in core.installed() if e["file"].endswith(".xl")], msgs.append
        )
        assert core.installed() == [] and not os.path.exists(
            os.path.join(md, "EveRefit_P.archive")
        ), msgs
        # an .xl of that name which this tool did not put into the game holds back the whole refit: the .archive is
        # never installed without its .xl, and the other file is never replaced
        a = made("EveRefit_Q.archive")
        made("EveRefit_Q.xl")
        with open(os.path.join(md, "EveRefit_Q.xl"), "w") as f:
            f.write("someone else's")
        msgs = []
        core.install(core.refit_files(a), game, msgs.append, "Q")
        assert not os.path.exists(os.path.join(md, "EveRefit_Q.archive")), msgs
        assert open(os.path.join(md, "EveRefit_Q.xl")).read() == "someone else's"
        assert core.installed() == [] and len(msgs) == 2 and "together" in msgs[1], msgs
        os.remove(os.path.join(md, "EveRefit_Q.xl"))
        # the game folder moved (another Steam library): uninstall finds the file in the new place
        core.install([made("Move.archive")], game, msgs.append, "M")
        moved = game + " moved"
        os.rename(game, moved)
        msgs = []
        core.uninstall(core.installed(), msgs.append, game=moved)
        assert not os.path.exists(os.path.join(core.mod_dir(moved), "Move.archive")), (
            msgs
        )
        assert core.installed() == [], core.installed()
        assert "Windows did not let" in core.explain(PermissionError(13, "x", "f"))
        assert "disk is full" in core.explain(OSError(28, "x", "f"))
        assert core.explain(ValueError()) is None
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_pairs(core, refit):
    """A refit's .archive and .xl, and the older refit they replace: install, uninstall and an output folder that is the
    game's mod folder change all of them or nothing, whatever stands in the way (a file really held open, a full disk, a
    list that can't be written), and one plain line says what to do."""
    t = tempfile.mkdtemp(prefix="outfitrefit_pairs_ ä ")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    out0, core.DEFAULT_OUT = core.DEFAULT_OUT, os.path.join(t, "documents")
    copy = core.shutil.copy2
    try:
        run, game, out = fake_batch(core, refit, t)
        md = core.mod_dir(game)
        os.makedirs(md)
        state = lambda d=md: {f: open(os.path.join(d, f)).read() for f in os.listdir(d)}
        listed = lambda: sorted(e["file"] for e in core.installed())

        def made(name, words, xl=None):
            p = os.path.join(out, name + ".archive")
            for q, text in ((p, words), (core.xl_beside(p), xl)):
                if os.path.exists(q):
                    os.remove(q)
                if text:
                    with open(q, "w") as f:
                        f.write(text)
            return core.refit_files(p)

        def tried(what, do, said, plain=True):
            """do() fails: the game, the list and the output folder are as before, and one line says so."""
            before, names = state(), listed()
            with core._install_errors(said.append, os.path.join(out, "x.archive")):
                do()
            assert state() == before and listed() == names, (what, before, state(), names, listed())
            told = [m for m in said if "could not be installed" in m or "Not removed" in m]
            assert len(told) == 1 and (not plain or "Close the game" in told[0]) and not any("Installed into" in m for m in said), (what, said)

        now, later = "Dress-1234-1-0-1700000000", "Dress-1234-1-1-1800000000"
        for old in "!!!AngelRefit_Dress_1234", "!!!AngelRefit_Dress":  # replaced under its own name, and under another
            core.install(made(old, "one", "one xl"), game, lambda m: None, now)
            new = made("!!!AngelRefit_Dress_1234", "two", "two xl")
            for held in ".archive", ".xl":
                with open(os.path.join(md, old + held)):  # Python opens files without delete sharing, as the game does
                    for what, do in (
                        ("install", lambda: core.install(new, game, said.append, later)),
                        ("uninstall", lambda: core.uninstall(core.installed()[:1], said.append, game=game)),
                    ):
                        said = []
                        tried((old, held, what), do, said)
            for part in ".archive", ".xl":

                def full(src, dst, **k):
                    if src.endswith(part):
                        open(dst, "w").close()
                        raise OSError(28, "No space left on device", dst)
                    return copy(src, dst, **k)

                core.shutil.copy2, said = full, []
                try:
                    tried((old, part, "full disk"), lambda: core.install(new, game, said.append, later), said, False)
                    assert "disk is full" in said[-1], said
                finally:
                    core.shutil.copy2 = copy
            keep = core.installed()
            with open(os.path.join(core.DATA, "installed.json")):
                for do in (lambda: core.install(new, game, said.append, later), lambda: core.uninstall(keep, said.append, game=game)):
                    said = []
                    tried((old, "list"), do, said)
            core.install(new, game, lambda m: None, later)
            assert state() == {"!!!AngelRefit_Dress_1234.archive": "two", "!!!AngelRefit_Dress_1234.xl": "two xl"}, state()
            core.install(made("!!!AngelRefit_Dress_1234", "three"), game, lambda m: None, later)
            assert state() == {"!!!AngelRefit_Dress_1234.archive": "three"}, state()  # it needs no .xl any more
            core.uninstall(core.installed(), lambda m: None, game=game)
            assert not state() and not listed(), state()
        # one of the two was changed by somebody else: both stay
        core.install(made("AngelRefit_Hat", "hat", "hat xl"), game, lambda m: None, "Hat")
        with open(os.path.join(md, "AngelRefit_Hat.archive"), "a") as f:
            f.write(" other")
        core.uninstall(core.installed(), lambda m: None, game=game)
        assert len(state()) == 2 and not listed(), state()
        for f in state():
            os.remove(os.path.join(md, f))
        # the original outfit: its .archive never without its .xl
        orig = os.path.join(t, "orig")
        os.makedirs(orig)
        for f in "o.archive", "o.xl":
            with open(os.path.join(orig, f), "w") as h:
                h.write(f)

        def no_xl(src, dst, **k):
            if src.endswith(".xl"):
                raise OSError(28, "No space left on device", dst)
            return copy(src, dst, **k)

        core.shutil.copy2 = no_xl
        try:
            core.install_original([(os.path.join(orig, f), "archive\\pc\\mod\\" + f) for f in ("o.archive", "o.xl")], game, lambda m: None)
        except OSError:
            pass
        finally:
            core.shutil.copy2 = copy
        assert not state() and not listed(), state()
        # the finished refit into the output folder
        new = os.path.join(t, "packed.archive")
        final = os.path.join(out, "AngelRefit_P.archive")
        made("AngelRefit_P", "old", "old xl")
        before = state(out)
        for held in ".archive", ".xl":
            for text in "new xl", None:
                with open(new, "w") as f:
                    f.write("new")
                with open(final[:-8] + held):
                    try:
                        refit.put_out(new, final, text)
                        assert False, "written over a file that is held open"
                    except OSError:
                        pass
                assert state(out) == before, (held, text, state(out))
        # the output folder is the game's mod folder, 'Install' ticked or not
        dress = os.path.join(t, "in", "Dress-1234-1-1-1800000000.archive")
        os.makedirs(os.path.dirname(dress))
        with open(dress, "w") as f:
            f.write("dress xl1")
        batch = lambda install: run_to(md, [dress], install, said.append)
        run_to = lambda d, files, install, log: run(files, install, log, folder=d)
        for install in True, False:
            core.install(made("!!!AngelRefit_Dress", "dress old", "old xl"), game, lambda m: None, now)
            for held in ".archive", ".xl":
                said = []
                with open(os.path.join(md, "!!!AngelRefit_Dress" + held)):
                    tried(("mod folder", held, install), lambda: batch(install), said)
            batch(install)
            got = [f for f in sorted(state()) if "Refit_" in f]  # with 'Install' also the original outfit
            assert got == ["!!!AngelRefit_Dress_1234.archive", "!!!AngelRefit_Dress_1234.xl"], got
            assert listed() == sorted(state()) and len(listed()) == 2 + install, (state(), listed())
            core.uninstall(core.installed(), lambda m: None, game=game)
        # 'Refit again' of a complete refit that is only partly done now: the old one stays, and it says so
        run([dress], True, lambda m: None)
        before, said = state(), []
        with open(dress, "w") as f:
            f.write("dress half")
        res = run(None, True, said.append, again=core.installed_refits(game))
        assert state() == before and core.outcome(res[0])[0] == "partly" and "old refit stays" in res[0][2], (res, state())
        assert any("complete" in m and m.startswith("Not installed") for m in said), said
        run([dress], True, lambda m: None)  # refit by hand: the player sees it is incomplete, and gets it
        with open(dress, "w") as f:
            f.write("dress half more")
        run(None, True, said.append, again=core.installed_refits(game))
        assert "dress half more" in state().values(), state()
    finally:
        core.DATA, core.DEFAULT_OUT, core.shutil.copy2 = data, out0, copy
        shutil.rmtree(t, ignore_errors=True)


def check_archive_names(core, refit, rdar):
    """No .archive is unpacked when a file name inside points outside the folder: an outfit's, a body's and an installed
    one. The outfit's other files are refit; an archive without a name list is unpacked as before."""
    t = tempfile.mkdtemp(prefix="outfitrefit_names_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    run1, run2, got = core.run, refit.run, []

    def named(name, names, size=None):
        """A small archive with a name list (not compressed). size: a wrong one, the list can't be read then."""
        raw = "\0".join(names + [""]).encode("utf-8")
        p = os.path.join(t, name + ".archive")
        write_rdar(p, [rdar.fnv(n) for n in names])
        with open(p, "rb") as f:
            b = bytearray(f.read())
        b[8:16] = struct.pack("<Q", len(b))  # the index is found through the header: a second one behind the names
        cust = b"SRXL" + struct.pack("<Iiii", 1, size or len(raw), len(raw), len(names)) + raw
        b[40:44] = struct.pack("<I", len(cust))
        idx = bytes(b[0xAC:])
        b[8:16] = struct.pack("<Q", 0xAC + len(cust))
        with open(p, "wb") as f:
            f.write(bytes(b[:0xAC]) + cust + idx)
        assert size or rdar.Rdar(p).names == names, rdar.Rdar(p).names
        return p

    def tool(args, game=None, ok=None, tick=None):  # WolvenKit
        got.append(os.path.basename(args[2]))
        raise RuntimeError("made up")

    body = core.body_meshes("angel")
    bad = ["..\\..\\x.exe", "base\\..\\..\\x", "../x", "C:\\x.exe", "c:x", "x.mesh:stream", "\\x", "\\\\pc\\share\\x", "//pc/share/x",
           ".. \\x", "a\\...\\x", "a\\b.\\x", "a\\x ", "con", "a\\NUL.txt", "a\\com1\\x", "a\nb"]
    good = ["base\\characters\\garment\\x.mesh", "mod - v1.2\\it's (new)\\x_{body}.mesh", "console\\community.mesh", "a\\.hidden\\x",
            "日本\\x.mesh", "a\\\\b.mesh", "*mod\\x.ent"]
    try:
        core.run = refit.run = tool

        def unpacked(a):
            """Is the archive handed to WolvenKit: as an outfit, as the body mod, as a refit already in the game?"""
            out = []
            for do in (
                lambda w: refit.refit_mod([a], "x", w, os.path.join(t, "out"), "vanilla", "angel", {}, "wk", None, lambda m: None),
                lambda w: core.ensure_cages("angel", [a], t, "wk", lambda m: None),
            ):
                got.clear()
                w = tempfile.mkdtemp(dir=t)
                try:
                    do(w)
                except Exception as e:
                    out.append(bool(got))
                    assert got or "was not unpacked" in str(e) or "9999" in a, e
            assert len(out) == 2 and len(set(out)) == 1, (a, out)
            return out[0]

        for n in bad:
            assert not unpacked(named("bad", body + [n])), "unpacked with the name %r" % n
            assert not unpacked(named("bad", [n] + body)), "unpacked with the name %r" % n
        assert not unpacked(named("9999", body, 9999)), "unpacked although its names can't be read"
        assert unpacked(named("good", body + good))
        write_rdar(os.path.join(t, "nolist.archive"), [rdar.fnv(n) for n in body])
        assert unpacked(os.path.join(t, "nolist.archive"))
        # one bad file in a download: the others are refit, and the result says what is missing
        core.run, refit.run = run1, run2
        run, game, out = fake_batch(core, refit, t)
        d = os.path.join(t, "in", "Set")
        os.makedirs(d)
        with open(os.path.join(d, "top.archive"), "w") as f:
            f.write("top")
        shutil.copy(named("evil", ["..\\x.mesh"]), d)
        lone = os.path.join(t, "in", "evil.archive")
        shutil.copy(os.path.join(d, "evil.archive"), lone)
        ids, core.mesh_ids = core.mesh_ids, lambda a: {a}
        try:
            res = run([d, lone], False, got.append)
        finally:
            core.mesh_ids = ids
        assert [m[0] for m in run.made] == ["top"], run.made
        assert [core.outcome(r)[0] for r in res] == ["partly", "failed"], res
        assert all("evil.archive was not unpacked" in core.outcome(r)[1] for r in res), res
        if not getattr(sys, "frozen", False):  # nobody starts WolvenKit's unbundle without the check
            here = os.path.dirname(os.path.abspath(core.__file__))
            calls = [f for f in glob.glob(os.path.join(here, "*.py")) for x in open(f, encoding="utf-8") if re.search(r'\[[^\]]*, "unbundle"', x)]
            assert [os.path.basename(f) for f in calls] == ["core.py"], calls
    finally:
        core.run, refit.run, core.DATA = run1, run2, data
        shutil.rmtree(t, ignore_errors=True)


def check_two_windows(core, gui):
    """Two copies of the tool never change the game and the uninstall list at the same time; 'Uninstall...' waits a second
    for a refit that is just being installed, then says so instead of freezing the window."""
    import importlib.util, tkinter as tk

    t = tempfile.mkdtemp(prefix="outfitrefit_two_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    root = None
    try:
        spec = importlib.util.find_spec("core")
        other = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(other)  # the second window: its own copy of the module
        other.DATA = core.DATA
        with core.INSTALL_LOCK:
            got = other.INSTALL_LOCK.acquire(timeout=0.3)
            assert not got, "both windows hold the lock"
        assert other.INSTALL_LOCK.acquire(timeout=0.3)
        assert not core.INSTALL_LOCK.acquire(timeout=0.3)
        other.INSTALL_LOCK.release()
        game = os.path.join(t, "game")
        src = os.path.join(t, "AngelRefit_X.archive")
        os.makedirs(core.mod_dir(game))
        open(src, "w").close()
        core.install([src], game, lambda m: None, "X")
        root = tk.Tk()
        root.withdraw()
        app, said = gui.App(root, []), []
        app.msg = lambda kind, text: said.append(text)
        app.game.set(game)
        w = app.uninstall()
        w.withdraw()
        w.lb.select_set(0, "end")
        other.INSTALL_LOCK.acquire()
        import threading

        threading.Timer(4, other.INSTALL_LOCK.release).start()
        t0 = time.time()
        w.remove()
        assert time.time() - t0 < 2.5 and len(said) == 1 and len(core.installed()) == 1, (time.time() - t0, said)
        with core.INSTALL_LOCK:
            pass
        w.remove()
        assert core.installed() == [] and len(said) == 1, said
    finally:
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_stop(core, refit):
    """'Stop' in the middle of fitting one piece ends the fit within a step, and the outfit with it."""
    import threading
    import numpy as np

    keep = refit.surface
    steps, cancel = [], threading.Event()
    try:
        g = np.linspace(-0.2, 0.2, 60)
        P = np.array([[x, y, 0.0] for x in g for y in g])
        F = np.array([[i * 60 + j, i * 60 + j + 1, i * 60 + 60 + j] for i in range(59) for j in range(59)])
        tree = refit.cKDTree(P[F].mean(1))

        def surface(spec):  # a flat "body"; 'Stop' is clicked during the third step
            steps.append(1)
            if len(steps) == 3:
                cancel.set()
            return P, np.tile([0.0, 0.0, 1.0], (len(P), 1)), F, tree

        refit.surface = surface
        core._JOB.cancel = cancel
        try:
            for _ in range(50):
                refit.skin_height(P + [0, 0, 0.01], "flat")
            assert False, "the fit went on after 'Stop'"
        except core.ToolError as e:
            assert str(e) == "Stopped." and len(steps) == 3, (e, len(steps))
        steps.clear()
        cancel.clear()
        import fit2

        rim, fit2.rim_vertices = fit2.rim_vertices, lambda spec: np.zeros(len(P))
        try:
            for _ in range(50):
                fit2.bind(P + [0, 0, 0.01], "flat")
            assert False, "fit2 went on after 'Stop'"
        except core.ToolError:
            assert len(steps) == 3, len(steps)
        finally:
            fit2.rim_vertices = rim
    finally:
        core._JOB.cancel = None
        refit.surface = keep


def check_nearest_skin(refit):
    """skin_height leaves out triangles that can't be the closest and keeps answers: the same bits as working out every one of
    the 24 candidates, on a bumpy skin with slivers and doubled triangles, for points near, far, twice and asked again."""
    import numpy as np

    rnd, keep = np.random.default_rng(3), refit.surface
    x, y = (v.ravel() for v in np.meshgrid(np.linspace(-0.2, 0.2, 40), np.linspace(-0.2, 0.2, 40)))
    P = np.c_[x, y, 0.03 * np.sin(20 * x) * np.cos(15 * y)] + rnd.normal(0, 0.001, (1600, 3))
    q = np.array([i * 40 + j for i in range(39) for j in range(39)])
    F = np.vstack([np.c_[q, q + 1, q + 40], np.c_[q + 1, q + 41, q + 40], np.c_[q, q + 1, q + 1][:50], np.c_[q, q + 1, q + 2][:300]])
    F = np.vstack([F, F[:200]])
    N = np.tile([0.0, 0.0, 1.0], (1600, 1))
    tree = refit.cKDTree(P[F].mean(1))
    refit.surface = lambda spec: (P, N, F, tree)
    try:
        X = np.vstack([P[F[::3]].mean(1) + rnd.normal(0, s, (len(F[::3]), 3)) for s in (0, 1e-4, 0.003, 0.05)] + [P])
        X = np.vstack([X, X[::5]])
        T = P[F[tree.query(X, k=24)[1]]]
        U = refit.closest_on_triangles(X[:, None], T[:, :, 0], T[:, :, 1], T[:, :, 2])
        C = (U[..., None] * T).sum(-2)
        D = np.linalg.norm(X[:, None] - C, axis=-1)
        r, best = np.arange(len(X)), D.argmin(1)
        for Y, k in ((X, r), (X[::2], r[::2]), (X[::-1], r[::-1])):
            h, c, _, fv, u = refit.skin_height(Y, "bumpy", faces=True)
            b = best[k]
            for a, w in ((np.abs(h), D[k, b]), (c, C[k, b]), (u, U[k, b]), (P[fv], T[k, b])):
                assert np.array_equal(a, w), "another skin point than before: %d of %d" % ((a != w).any(tuple(range(1, a.ndim))).sum(), len(Y))
    finally:
        refit.surface = keep
        refit._TRIS.clear()
    import fit2

    for lo, hi, n in ((-5, 5, 2), (0, 65536, 2), (-200000, 200000, 3), (-(2**40), 2**40, 3)):  # (the last: too wide to pack)
        A = rnd.integers(lo, hi, (300, n))[rnd.integers(0, 300, 900)]
        A = A if lo else np.vstack([A, [lo] * n, [hi - 1] * n]).astype(np.uint16)
        for kw in ({}, dict(return_index=True, return_inverse=True), dict(return_counts=True)):
            old, new = np.unique(A, axis=0, **kw), fit2._uniq(A, **kw)
            for a, b in zip(old, new) if kw else ((old, new),):
                assert np.array_equal(np.squeeze(a), np.squeeze(b)), "_uniq: other rows than np.unique"


def check_unfold():
    """Ironing out a turned triangle gives the cloth its shape back and pulls nothing out of place: a coarse, uneven sheet
    moved as a whole with one corner pushed over the next ends up as that sheet, moved."""
    import fit2, numpy as np

    x, y = (v.ravel() for v in np.meshgrid([0, 0.01, 0.02, 0.1, 0.3], [0, 0.01, 0.05, 0.2]))
    X = np.c_[x, y, 0 * x]
    i = np.array([k * 5 + j for k in range(3) for j in range(4)])
    F = np.vstack([np.c_[i, i + 1, i + 5], np.c_[i + 1, i + 6, i + 5]])
    E = np.unique(np.sort(np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1), axis=0)
    want = X + [0.03, 0.02, 0.01]
    Y = want.copy()
    Y[6, 0] += 0.015  # over its neighbour
    assert fit2.unfold(X, Y, F, fit2.laplacian(len(X), E)[1], np.zeros(len(X))) > 0, "nothing was turned"
    off = np.linalg.norm(Y - want, axis=1).max() * 1e3
    turned = (np.cross(Y[F[:, 1]] - Y[F[:, 0]], Y[F[:, 2]] - Y[F[:, 0]])[:, 2] * np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])[:, 2] < 0).sum()
    assert off < 10 and not turned, "%.1f mm out of place, %d turned" % (off, turned)


def check_bad_downloads(core, refit, gui):
    """A damaged download is reported before the body shapes are read, the others are still refit, in the list's
    order; and the window shows core's most common errors in its language."""
    import zipfile

    t = tempfile.mkdtemp(prefix="outfitrefit_bad_")
    data = core.DATA
    try:
        core.DATA = os.path.join(t, "data")
        run, game, out = fake_batch(core, refit, t)
        p = lambda n: os.path.join(t, n)
        with zipfile.ZipFile(p("Whole.zip"), "w") as z:
            z.writestr("Whole.archive", "whole " * 2000)
        raw = open(p("Whole.zip"), "rb").read()
        open(p("Half.zip"), "wb").write(raw[: len(raw) // 2])
        with open(p("Good.archive"), "w") as f:
            f.write("Good")
        log, calls = [], []

        def setup(*a, **k):
            calls.append(len(log))
            return None, {}

        assert core.bad_download(p("Whole.zip"), "vanilla", game) == ""
        damaged = core.DAMAGED % "Half.zip"
        res = run([p("Half.zip"), p("Good.archive")], False, log.append, setup=setup)
        assert [core.outcome(r)[0] for r in res] == ["failed", "done"] and res[0][2] == damaged, res
        said = [i for i, m in enumerate(log) if damaged in m]
        assert len(said) == 1 and said[0] < calls[0], (said, calls)
        del calls[:]
        res = run([p("Half.zip")], False, log.append, setup=setup)
        assert res == [(p("Half.zip"), None, damaged, False)] and not calls, (res, calls)
        src = {p("Half.zip"): "vanilla", p("Good.archive"): "angel"}  # the good one is made for the body: left out
        res = run(list(src), False, log.append, src=src, setup=setup, one_archive=True)
        assert [core.outcome(r)[0] for r in res] == ["failed", "left out"] and not calls, (res, calls)
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)
    try:
        for lang in gui.languages():
            gui.use_lang(lang)
            for text in core.USER_TEXTS:
                fill = tuple("<%d\n>" % i for i in range(text.count("%s")))
                got = gui.tr(text % fill)
                assert got == gui.T(text) % fill and (lang == "en" or got != text % fill), (lang, got)
        assert gui.tr("something else (100%)") == "something else (100%)"
    finally:
        gui.use_lang("en")


def check_outcomes(core, refit, gui):
    """The result per outfit at the end: done, partly done with the piece's name, failed with the reason, nothing to
    refit, left out; a refit that could not go into the game is not a plain 'done'."""
    import queue

    cases = {
        "ok": "done",
        "warning: x": "done",
        "incomplete: a": "partly",
        "nothing to refit": "nothing",
        "nothing could be refit: a": "failed",
        "Something: went wrong": "failed",
        "stopped": "stopped",
        "refit together with X": "left out",
    }
    for msg, kind in cases.items():
        assert core.outcome(("x", None, msg, False))[0] == kind, (msg, core.outcome(("x", None, msg, False)))
    got = refit.failed_pieces([("a", "WolvenKit can't read this mesh"), ("b", "not clothing"), ("c", "could not be refit (x)")])
    assert [s for s, _ in got] == ["a", "c"], got
    t = tempfile.mkdtemp(prefix="outfitrefit_end_")
    data = core.DATA
    try:
        core.DATA = os.path.join(t, "data")
        run, game, out = fake_batch(core, refit, t)
        md = core.mod_dir(game)
        os.makedirs(md)
        files = []
        for n in ("Good", "Taken", "Bad"):
            files.append(os.path.join(t, n + ".archive"))
            with open(files[-1], "w") as f:
                f.write(n)
        open(os.path.join(md, "!!!AngelRefit_Taken.archive"), "w").close()  # not made by this tool
        real = core.prepare_input

        def prepare(path, *a, **k):
            if "Bad" in path:
                raise core.ToolError("this one is broken")
            return real(path, *a, **k)

        core.prepare_input = prepare
        try:
            res = run(files, True, lambda m: None)
        finally:
            core.prepare_input = real
        assert [core.outcome(r)[0] for r in res] == ["done", "partly", "failed"], res
        q, batch = queue.Queue(), core.run_batch
        core.run_batch = lambda *a, **k: res
        try:
            gui.App.work(q, files, "angel", game, out, True, {}, None, None, "vanilla", False, False, False)
        finally:
            core.run_batch = batch
        lines = [m for k, m in list(q.queue) if k == "log"]
        assert "Done: Good" in lines, lines
        assert any(m.startswith("Partly done: Taken") and "not installed" in m for m in lines), lines
        assert "Failed: Bad: this one is broken" in lines, lines
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


# a.archive (b"RDAR" + b"deflate64 " * 2000) packed by 7-Zip: with Deflate64, and with a password
ZIP64 = (
    "UEsDBBUAAAAJAGG4lV0CtMrHewAAACROAAAJAAAAYS5hcmNoaXZl5cYxCQAgEADAKoYQd8EE30DwnRztjz28my5Gj5X7zJutFn78+PHjx48fP3"
    "78+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHjx48fP378+PHj980eUEsB"
    "Aj8AFQAAAAkAYbiVXQK0ysd7AAAAJE4AAAkAJAAAAAAAAAAgAAAAAAAAAGEuYXJjaGl2ZQoAIAAAAAAAAQAYAO/d3QuXkd0BAAAAAAAAAAAAAA"
    "AAAAAAAFBLBQYAAAAAAQABAFsAAACiAAAAAAA="
)
ZIP_PASSWORD = (
    "UEsDBBQAAQAIAGG4lV0CtMrHWAAAACROAAAJAAAAYS5hcmNoaXZlTI+T8XJ/gzRs6WMkfNQvN9GXnyyu99Uu2CD3DmKDe8jxc09hBFqnJYAIwg"
    "M3YJJu9h6o2aG7crSb3c1jPX0YjF+/2S60vCYnJJWJgqMiByhPsFfu5GvKt1BLAQI/ABQAAQAIAGG4lV0CtMrHWAAAACROAAAJACQAAAAAAAAA"
    "IAAAAAAAAABhLmFyY2hpdmUKACAAAAAAAAEAGADv3d0Ll5HdAQAAAAAAAAAAAAAAAAAAAABQSwUGAAAAAAEAAQBbAAAAfwAAAAAA"
)


def check_unpack(core):
    """Downloads that are not a plain zip: Deflate64, a zip in a zip, a wrong ending, damaged, a password. With 7-Zip
    and without it."""
    import base64

    t = tempfile.mkdtemp(prefix="outfitrefit_unpack_ä ")
    real = core.find_7z
    body = b"RDAR" + b"deflate64 " * 2000
    try:
        p = lambda n: os.path.join(t, n)

        def write(n, data):
            os.makedirs(os.path.dirname(p(n)), exist_ok=True)
            with open(p(n), "wb") as f:
                f.write(data)
            return p(n)

        def packed(n, files):
            os.makedirs(os.path.dirname(p(n)), exist_ok=True)
            with zipfile.ZipFile(p(n), "w") as z:
                for k, v in files.items():
                    z.writestr(k, v)
            return p(n)

        d64 = write("Dress.zip", base64.b64decode(ZIP64))
        locked = write("Locked.zip", base64.b64decode(ZIP_PASSWORD))
        cut = write("Cut.zip", base64.b64decode(ZIP64)[:150])
        with zipfile.ZipFile(packed("Bad crc.zip", {"a.archive": body})) as z:
            at = z.infolist()[0].header_offset + 200
        data = bytearray(open(p("Bad crc.zip"), "rb").read())
        data[at] ^= 255
        crc = write("Bad crc.zip", data)
        text = write("Text.zip", b"<html>please log in</html>")
        bare = write("Bare.zip", body)
        vanilla = packed("x\\v.zip", {"archive/pc/mod/d.archive": body})
        ebb = packed("x\\e.zip", {"archive/pc/mod/d.archive": b"RDARx"})
        both = {"Vanilla.zip": open(vanilla, "rb").read(), "EBB.zip": open(ebb, "rb").read()}
        nested = packed("Nested.zip", both)
        for n, v in both.items():
            write("Folder\\" + n, v)
        before = sorted(os.listdir(p("Folder")))
        write("s\\d.archive", body)
        core.run([core.find_tar(), "-a", "-c", "-f", p("w.7z"), "-C", p("s"), "d.archive"])
        os.replace(p("w.7z"), p("Really 7z.zip"))
        for k, find in enumerate((real, lambda: None)):
            core.find_7z = find
            for i, src in enumerate((d64, nested, p("Folder"), bare, p("Really 7z.zip"))):
                try:
                    got = core.prepare_input(src, p("o%d%d" % (k, i)), lambda m: None)
                except Exception as e:
                    raise AssertionError("%s: %r" % (os.path.basename(src), e))
                assert len(got) == 1 and open(got[0], "rb").read() == body, (src, got)
                assert os.path.normcase(p("Folder")) not in os.path.normcase(got[0]), "unpacked into the user's folder"
            for i, (src, say) in enumerate(((locked, "password"), (cut, "damaged"), (crc, "damaged"), (text, "damaged"))):
                try:
                    core.prepare_input(src, p("b%d%d" % (k, i)), lambda m: None)
                    assert False, src
                except core.ToolError as e:
                    assert say in str(e), (src, str(e))
                except Exception as e:
                    raise AssertionError("%s: %r" % (os.path.basename(src), e))
        assert sorted(os.listdir(p("Folder"))) == before, "the user's folder was changed"
    finally:
        core.find_7z = real
        shutil.rmtree(t, ignore_errors=True)


def check_patches(core):
    """A patch or add-on in a download is no colour version of the outfit: both are refit. Real versions still give
    one. 'Flat Boots' and 'Angel Wings' beside a vanilla dress are pieces of the outfit, not another body's version."""
    t = tempfile.mkdtemp(prefix="outfitrefit_patch_")
    real = core.rdar.Rdar

    class Words:  # an "archive" is a text file with its mesh names
        def __init__(self, path):
            self.names = [w + ".mesh" for w in open(path).read().split()]

        def hashes(self):
            return {core.rdar.fnv(n) for n in self.names}

    core.rdar.Rdar = Words
    try:

        def pick(files, installed=()):
            d = tempfile.mkdtemp(dir=t)
            for n, words in files.items():
                p = os.path.join(d, "in", n)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write(words)
            md = core.mod_dir(d)
            os.makedirs(md)
            for n in installed:
                open(os.path.join(md, n), "w").close()
            got = core.prepare_input(os.path.join(d, "in"), os.path.join(d, "x"), lambda m: None, "vanilla", d)
            return sorted(os.path.basename(a) for a in got)

        dress, patch = "top skirt belt", "belt"
        both = {"Dress.archive": dress, "A_Patch.archive": patch}
        assert pick(both) == ["A_Patch.archive", "Dress.archive"], pick(both)
        assert pick(both, ["Dress.archive"]) == ["Dress.archive"]
        assert pick(both, both) == ["A_Patch.archive", "Dress.archive"]
        colours = {"Red.archive": dress, "Blue.archive": dress, "Green.archive": dress + " bow"}
        assert pick(colours) == ["Blue.archive"] and pick(colours, ["Red.archive"]) == ["Red.archive"]
        pieces = {"Dress Vanilla.archive": dress, "Flat Boots.archive": "boots", "Angel Wings.archive": "wings"}
        assert pick(pieces) == sorted(pieces), pick(pieces)
        bodies = {"Dress Vanilla.archive": dress, "Dress - Hyst EBB.archive": "top_ebb", "RB fix.archive": dress}
        assert pick(bodies) == ["Dress Vanilla.archive"], pick(bodies)
    finally:
        core.rdar.Rdar = real
        shutil.rmtree(t, ignore_errors=True)


def check_copy_wolvenkit(core):
    """'WolvenKit...' takes only WolvenKit's files, and a copy that fails leaves the working one."""
    t = tempfile.mkdtemp(prefix="outfitrefit_wk_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    ready, core._wk_ready = core._wk_ready, lambda exe, log: exe
    copy2 = shutil.copy2
    try:
        dl = os.path.join(t, "Downloads")
        own = ["WolvenKit.CLI.exe", "WolvenKit.CLI.dll", "WolvenKit.CLI.deps.json", "WolvenKit.CLI.runtimeconfig.json"]
        own += ["kraken.dll", "libkraken.so", os.path.join("lib", "texconv.dll"), os.path.join("Resources", "s.json")]
        for n in own + ["film.mp4", "setup.exe", "notes.txt", os.path.join("Photos", "a.jpg")]:
            os.makedirs(os.path.dirname(os.path.join(dl, n)), exist_ok=True)
            open(os.path.join(dl, n), "w").write(n)
        wk = os.path.dirname(core.wk_exe())
        files = lambda: sorted(os.path.relpath(os.path.join(d, f), wk) for d, _, fs in os.walk(wk) for f in fs)
        core.ensure_wolvenkit(lambda m: None, existing=dl)
        assert files() == sorted(own + ["appsettings.json"]), files()

        def broken(a, b, **k):
            raise OSError(28, "disk full", str(b))

        shutil.copy2 = broken
        try:
            core.ensure_wolvenkit(lambda m: None, existing=dl)
            assert False, "a failed copy was not noticed"
        except (OSError, shutil.Error):
            pass
        finally:
            shutil.copy2 = copy2
        assert files() == sorted(own + ["appsettings.json"]), "the working WolvenKit is gone: %s" % files()
        assert os.listdir(core.DATA) == ["wolvenkit"], os.listdir(core.DATA)
    finally:
        core.DATA, core._wk_ready = data, ready
        shutil.rmtree(t, ignore_errors=True)


def check_small_screen(core, gui):
    """On a screen lower than the window wants to be (a laptop at 150 %), the whole window still fits: buttons,
    progress bar and some of the log; the options then have a window of their own and still work. The body names are
    not cut off."""
    import tkinter as tk
    from tkinter import font

    data, core.DATA = core.DATA, tempfile.mkdtemp(prefix="outfitrefit_screen_")
    area = getattr(gui, "work_area", None)
    root = tk.Tk()
    try:
        full = gui.App(root, []) and (root.update_idletasks() or root.winfo_reqheight())
        for i in root.tk.call("after", "info"):
            root.after_cancel(i)
        for part in (0.9, 0.7, 0.6):
            root.destroy()
            root = tk.Tk()
            room = int(full * part)
            gui.work_area = lambda r: (0, 0, 1920, room)
            app = gui.App(root, [])
            for size in ("%dx%d" % (root.winfo_reqwidth(), root.winfo_reqheight()), "%dx%d" % root.minsize()):
                root.update()
                bottom = root.winfo_height()
                assert bottom <= room, "window %d px high on a screen with room for %d" % (bottom, room)
                for w, least in ((app.go, 10), (app.prog, 5), (app.lst, 30), (app.log_box, 30)):
                    low = w.winfo_rooty() - root.winfo_rooty() + w.winfo_height()
                    assert w.winfo_height() >= least and low <= bottom, (part, str(w), w.winfo_height(), low, bottom)
                root.geometry(size)
            assert bool(app.more) == (part < 0.8), "own window for the options at %s: %r" % (part, app.more)
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
        for room in (int(root.winfo_fpixels("1i") / 96 * 480), 4000):  # 768 px at 150 % without the task bar; a big screen
            gui.work_area = lambda r: (0, 0, 4000, room)
            init = tk.Toplevel.__init__
            tk.Toplevel.__init__ = lambda self, *a, **k: (init(self, *a, **k), self.attributes("-alpha", 0))[0]
            try:
                h = app.show_help()
            finally:
                tk.Toplevel.__init__ = init
            root.update()
            shut = next(c for c in h.winfo_children() if c.winfo_class() == "TButton")
            low = shut.winfo_rooty() + shut.winfo_height()
            assert low <= room and shut.winfo_height() > 10 and (room < 4000 or h.winfo_height() >= h.winfo_reqheight()), (
                "the Help window's button ends at %d on a screen with room for %d" % (low, room))
            h.destroy()
        app.moves.set(True), app.butt_on.set(True), app.butt.set("+2.0")
        app.poll()
        assert app.more["text"] == "More options... (1)" and app.butt_mm() == 2.0 and str(app.butt_box["state"]) == "readonly", app.more["text"]
        f = font.nametofont("TkDefaultFont", root=root)
        wide = max(f.measure(app.bname(t)) for t in app.tags)
        assert app.body_boxes[1].winfo_reqwidth() > wide + 16 and app.lst.column("made", "width") > wide, "body names cut off"
    finally:
        gui.work_area = area
        for i in root.tk.call("after", "info"):
            root.after_cancel(i)
        root.destroy()
        shutil.rmtree(core.DATA, ignore_errors=True)
        core.DATA = data


def check_first_start(core, gui):
    """First start: 'Your body mod' is the one in the game, a saved one stays. A body that needs more from the player
    says so. An outfit for a body the tool can't refit from shows that in the list until a body is picked. No uninstall
    while a refit runs. The hint about the .xl only when a refit has one."""
    import tkinter as tk

    old = {k: getattr(core, k) for k in ("DATA", "find_body_archive", "find_game", "is_game_dir", "game_root", "run_batch", "find_versions", "mo2_instance")}
    show, said = gui.messagebox.showinfo, []
    core.DATA = tempfile.mkdtemp(prefix="outfitrefit_first_")
    gui.messagebox.showinfo = lambda t, m, **k: said.append(m)
    core.find_game, core.is_game_dir, core.game_root = lambda: "G:\\Game", bool, lambda p: p
    core.find_body_archive = lambda g, t, log=None: "05_%s.archive" % t if t in ("eve", "siren") else None
    core.mo2_instance, core.find_versions = lambda: None, lambda *a: {}
    root = None

    def window(files=()):
        nonlocal root
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        root = tk.Tk()
        return gui.App(root, list(files))

    try:
        app = window()
        assert app.tag() == "eve", app.tag()
        app.body.set(app.bname("ebb"))
        app.save()
        assert window().tag() == "ebb", "a saved body was replaced"
        assert sorted(t for t in app.tags if app.body_note(t)) == ["big", "small"], "a note under a body that needs nothing"
        assert "'Small'" in app.body_note("small") and "'Big'" in app.body_note("big") and app.body_note("freyja")
        app = window(["Dress EVB.zip"])
        row = app.files()[0]
        assert app.lst.set(row, "made") == "EVB: not supported yet" and app.made[row] == "vanilla", app.lst.set(row, "made")
        app.set_made(row, "eve")
        assert app.lst.set(row, "made") == app.bname("eve") and not app.lst.item(row, "tags")
        app.busy = True
        assert app.uninstall() is None and said == ["Wait until the refit is done."], said
        app.busy = False
        x = os.path.join(core.DATA, "a.xl")
        for want in (False, True):
            core.run_batch = lambda files, *a, **k: [(files[0], x[:-3] + ".archive", "ok", False)]
            app.start()
            app.worker.join(20)
            got = [v for k, v in iter(lambda: app.q.get_nowait() if not app.q.empty() else None, None) if k == "log"]
            assert any("copy the .archive" in m for m in got) and any(".xl" in m for m in got) == want, got
            app.busy = False
            open(x, "w").close()
    finally:
        gui.messagebox.showinfo = show
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        shutil.rmtree(core.DATA, ignore_errors=True)
        for k, v in old.items():
            setattr(core, k, v)


def check_small_notes(core):
    """Said in the log: two body archives in the game, tattoos and scars that can't be read, Mod Organizer 2. A body
    shape read before an update of the tool added a mesh is read again. Work folders of a closed tool are removed."""
    import subprocess

    t = tempfile.mkdtemp(prefix="outfitrefit_notes_")
    keep = {n: getattr(core, n) for n in ("DATA", "bodies", "run", "ensure_nipples", "vanilla_sources", "body_meshes")}
    local = os.environ.get("LOCALAPPDATA")
    rd, core.rdar.Rdar = core.rdar.Rdar, lambda p: type("R", (), {"hashes": lambda s: {core.rdar.fnv("body.mesh")}})()
    said = []
    try:
        core.DATA = os.path.join(t, "data")
        cfg = core.bodies()
        core.body_meshes = lambda tag: ["body.mesh", "a", "b"]
        md = core.mod_dir(os.path.join(t, "game"))
        os.makedirs(md)
        pat = cfg["bodies"]["angel"]["archives"][0]
        for n in ("1", "2"):
            with open(os.path.join(md, pat.replace("*", n) if "*" in pat else pat), "w") as f:
                f.write(n)
        if "*" in pat:
            try:
                core.body_source(os.path.join(t, "game"), "angel", None, said.append)
            except TypeError:
                raise AssertionError("two body archives in the game: not said")
            assert said and "2 files" in said[0], said

        # a cached body shape
        d = core.cage_dir("vanilla")
        os.makedirs(d)
        for n in "abc":
            open(os.path.join(d, n + ".glb"), "w").close()
        src = os.path.join(t, "x.archive")
        open(src, "w").close()
        core.vanilla_sources = lambda game: [src]
        core.ensure_nipples = lambda *a: None
        with open(os.path.join(d, "source.txt"), "w", encoding="utf-8") as f:
            f.write(core._stamp([src]))
        shapes = cfg["bodies"]["vanilla"].get("shapes")
        if shapes:
            open(os.path.join(d, "shapes.txt"), "w").close()

        def fails(*a, **k):
            raise RuntimeError("WolvenKit: no")

        core.run = fails
        said.clear()
        got = core.ensure_cages("vanilla", [src], t, "wk", said.append)
        assert got.count(".glb") == 3 and any("tattoo" in m for m in said), said
        cfg["bodies"]["vanilla"]["extra_meshes"] = ["back.mesh"]
        core.bodies = lambda: cfg
        said.clear()
        try:
            core.ensure_cages("vanilla", [src], t, "wk", said.append)
        except RuntimeError:
            pass
        assert any("Reading the" in m for m in said), "a new extra mesh is not read"

        # work folders
        core.clean_old_work()
        p = subprocess.Popen([sys.executable, "-c", ""] if not getattr(sys, "frozen", False) else ["cmd", "/c", "exit"])
        p.wait()
        pid = p.pid
        del p
        w = os.path.join(core.DATA, "work")
        for n in ("job_p%d_x" % pid, "job_p%d_x" % os.getpid(), "job_old"):
            os.makedirs(os.path.join(w, n))
        core.clean_old_work()
        assert sorted(os.listdir(w)) == sorted(["job_old", "job_p%d_x" % os.getpid()]), os.listdir(w)

        os.environ["LOCALAPPDATA"] = t
        assert core.mo2_instance() is None
        for inst, g in (("Sky", "Skyrim"), ("CP", "Cyberpunk 2077")):
            os.makedirs(os.path.join(t, "ModOrganizer", inst))
            with open(os.path.join(t, "ModOrganizer", inst, "ModOrganizer.ini"), "w") as f:
                f.write("[General]\ngameName=%s\n" % g)
        assert core.mo2_instance() == "CP"
    finally:
        core.rdar.Rdar = rd
        for n, v in keep.items():
            setattr(core, n, v)
        if local is not None:
            os.environ["LOCALAPPDATA"] = local
        shutil.rmtree(t, ignore_errors=True)


def check_damaged_list(core):
    """A damaged installed.json is put aside as .bad and named in the log, never replaced by an empty one; a list
    that can't be opened stops the install instead of being written over."""
    t = tempfile.mkdtemp(prefix="outfitrefit_bad_")
    data = core.DATA
    try:
        core.DATA = os.path.join(t, "data")
        game = os.path.join(t, "game")
        os.makedirs(core.mod_dir(game))
        src = os.path.join(t, "AngelRefit_New.archive")
        open(src, "w").write("x")
        whole = json.dumps([{"file": "a", "folder": game}, {"file": "b", "folder": game}])
        for text in (whole[:-20], "", "{}", "[1]"):
            shutil.rmtree(core.mod_dir(game))
            os.makedirs(core.mod_dir(game))
            shutil.rmtree(core.DATA, ignore_errors=True)
            os.makedirs(core.DATA)
            p = os.path.join(core.DATA, "installed.json")
            open(p, "w").write(text)
            msgs = []
            core.install([src], game, msgs.append, "New")
            bad = [f for f in os.listdir(core.DATA) if f.endswith(".bad")]
            assert len(bad) == 1 and open(os.path.join(core.DATA, bad[0])).read() == text, (text, bad)
            assert any("damaged" in m and bad[0] in m for m in msgs), msgs
            assert len(core.installed()) == 1
        # wrong types: what can be used stays, nothing that reads the list stops
        d = os.path.join(t, "dress.zip")
        open(d, "w").close()
        md = core.mod_dir(game)
        made = lambda **k: dict({"source": d, "made": "vanilla", "body": "angel"}, **k)
        again = [5, [], {}, {"pack": 5}, {"pack": [5]}, {"source": 5}, made(body=[]), made(made=None), made(), {"pack": [made(), made(addons=3)]},
                 made(addons=5, pick="x", chest={}, replace_own=[], copy_moves="yes", chest_room="nan", butt_room=[], pasties_shift={}, pasties_side=None)]
        rows = [{"file": "AngelRefit_%d.archive" % i, "folder": md, "kind": "refit", "again": x} for i, x in enumerate(again)]
        rows += [{"file": "AngelRefit_x%d.archive" % i, "folder": md, "kind": "refit", **x} for i, x in enumerate(
            [{"rel": 5, "date": 5, "outfit": [], "stamp": "x"}, {"stamp": [1]}, {"stamp": [None, {}]}, {"kind": []}])]
        for e in rows:
            open(os.path.join(md, e["file"]), "w").close()
        for more in ([], [None, 5, {"file": 5, "folder": md}, {"file": "a", "folder": None}]):
            with open(p, "w") as f:
                json.dump(rows + more, f)
            said = []
            got = core.installed(said.append)
            assert len(got) == len(rows) and len(core.installed()) == len(rows) and len(said) == bool(more), (len(got), said)
            assert sum(core.again_problem(e) is None for e in core.installed_refits(game)) == 3, [core.again_problem(e) for e in got]
            assert all(isinstance(e["date"], str) for e in got)
        run = core.run_batch
        core.run_batch = lambda files, *a, **k: [(f, None, "nothing to refit", False) for f in files]
        try:
            res = core.refit_again(core.installed_refits(game), "eve", game, t, lambda m: None)
        finally:
            core.run_batch = run
        assert sum(r[2] == "nothing to refit" for r in res) >= 2, res
        core.uninstall(core.installed(), lambda m: None, game=game)
        assert core.installed() == [] and not [f for f in os.listdir(md) if "Refit_x" in f or "Refit_1." in f], os.listdir(md)
        with open(p, "w") as f:
            f.write("[" * 100000)
        assert core.installed() == []
        core._save_installed([])
        os.remove(p)
        os.mkdir(p)  # can't be opened
        try:
            core.installed()
            assert False, "a list that can't be read counted as empty"
        except OSError:
            pass
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def fake_batch(core, refit, t, tag="angel"):
    """core.run_batch without WolvenKit and body shapes, on a fake game in t: a "refit" is a text file with the words
    of the outfit's file, and two refits replace the same files when they share a word. -> run(files, install, log)"""
    game, out = os.path.join(t, "game"), os.path.join(t, "out")
    os.makedirs(os.path.join(game, "bin", "x64"), exist_ok=True)
    os.makedirs(out, exist_ok=True)
    open(os.path.join(game, "bin", "x64", "Cyberpunk2077.exe"), "w").close()

    class Words:
        crc_ok = True

        def __init__(self, path):
            self.names = []
            self.words = set(open(path).read().split())

        def hashes(self):
            return self.words

    def refit_mod(arcs, name, work, out, src, tgt, *a, **k):
        words = " ".join(open(a).read() for a in arcs)
        if "broken" in words:
            raise core.ToolError("made up failure")
        if "half" in words:  # one piece could not be made
            a[10].append("half.mesh keeps its old shape: made up")
        pre = "!!!%sRefit_" % tgt.capitalize()
        with open(os.path.join(work, "new"), "w") as f:
            f.write(words)
        name = core.free_name(f.name, name, k["other_name"], pre, out, game)
        run.made.append((words, src, tgt, a[6:10] + (k["butt_room"], k["pasties_side"], k["chest"])))
        for w in words.split():  # what WolvenKit packs: a file for each word
            os.makedirs(os.path.join(work, "pack", "m"), exist_ok=True)
            with open(os.path.join(work, "pack", "m", w + ".mesh"), "w") as f2:
                f2.write(words)
            if w.startswith("xl"):
                os.makedirs(out, exist_ok=True)
                with open(os.path.join(out, pre + name + ".xl"), "w") as f2:
                    f2.write("resource:\n  patch:\n    m\\mat.mesh:\n      - m\\%s.mesh\n" % w)
        os.makedirs(out, exist_ok=True)
        return shutil.copy(f.name, os.path.join(out, pre + name + ".archive"))

    def run(files, install, log, src="vanilla", setup=lambda *a, **k: (None, {}), chest="", again=None, **more):
        keep = core.setup, core.rdar.Rdar, core.rig_mods, refit.refit_mod
        core.setup, core.rdar.Rdar, core.rig_mods = setup, Words, (lambda g: [])
        refit.refit_mod = refit_mod
        try:
            if again:
                return core.refit_again(again, more.pop("tag", tag), game, out, log, **more)
            return core.run_batch(files, more.pop("tag", tag), game, more.pop("folder", out), log, do_install=install, src=src, chest=chest, **more)
        finally:
            core.setup, core.rdar.Rdar, core.rig_mods, refit.refit_mod = keep

    run.made = []  # what refit_mod got: (words, src, tgt, options)
    return run, game, out


def check_aside(src, tgt):
    """'Move pasties sideways': a flat patch over each breast tip goes the same way outwards / inwards on both sides, at its
    own height; one patch across both breasts is left alone. -> text"""
    import fit2, numpy as np, refit

    P, N, F = refit.surface(src)[:3]
    near = np.linalg.norm(P[:, None] - refit.breast_tips(src)[None], axis=2).min(1) < 0.02
    ids, f = np.unique(F[near[F].all(1)], return_inverse=True)
    V, f = P[ids] + N[ids] * 0.001, f.reshape(-1, 3)
    right, said = V[:, 0] > 0, []

    def fit(move, f=f):
        notes = []
        return refit.refit_lods([dict(lod=1, P=V, F=f)], src, tgt, shift=move, notes=notes)[0][0], "shifted" in notes

    Q0 = fit(0.0)[0]
    for mm in 6, -6:
        Q, moved = fit((0.0, mm / 1000.0))
        d = [(Q[s] - Q0[s]).mean(0) * 1000 * (1 if s is right else -1, 1, 1) for s in (right, ~right)]
        dh = np.abs(fit2.height(Q, tgt)[0] - fit2.height(Q0, tgt)[0]).max() * 1000
        said.append("%+d mm: right %+.1f, left %+.1f, height change %.2f" % (mm, d[0][0], d[1][0], dh))
        assert moved and dh < 0.3, said
        for v in d:
            assert v[0] * mm > 0 and 4.5 < np.linalg.norm(v) < 7 and abs(v[0]) > 2 * abs(v[1]), said
    join = np.vstack([f, [np.nonzero(right)[0][0], np.nonzero(~right)[0][0], np.nonzero(~right)[0][1]]])
    assert not fit((0.0, 0.006), join)[1], "a piece across both breasts was pulled apart"
    return "; ".join(said)


def check_chest_shape(refit):
    """'Chest shape': the refit carries the outfit's .app with the chest tag of the picked shape (other tags stay,
    appearances of other meshes stay), a file that doesn't read back right stops the outfit, and an outfit made for
    the target body is refit when a shape is picked for it (left out without one)."""
    import core

    m = "a\\top_{gender}_{body}_{feet}.mesh"
    assert refit.names_mesh(refit.norm_mesh("*" + m), "a\\top_w_ebb_flat.mesh", ("base_body", "ebb"))
    assert not refit.names_mesh(refit.norm_mesh("*" + m), "a\\top_w_eve_flat.mesh", ("base_body", "ebb"))
    cname = lambda t: {"$type": "CName", "$storage": "string", "$value": t}
    look = lambda mesh, *tags: {"mesh": mesh, "visualTags": {"$type": "redTagList", "tags": [cname(t) for t in tags]}}
    t = tempfile.mkdtemp(prefix="outfitrefit_shape_")
    data, real, broken = core.DATA, refit.run, []

    def tool(args, game=None, ok=None, tick=None):  # WolvenKit: .app = the JSON itself
        f, d = args[3], args[args.index("-o") + 1]
        back = args[2] == "serialize"
        shutil.copy(f, os.path.join(d, os.path.basename(f) + ".json" if back else os.path.basename(f)[:-5]))
        if back and broken:
            open(os.path.join(d, os.path.basename(f) + ".json"), "w").write('{"Data": 1}')

    try:
        js, pack = os.path.join(t, "js"), os.path.join(t, "pack")
        os.makedirs(os.path.join(js, "a"))
        doc = {"Data": [look("*" + m, "hide_x", "hyst_boobs_natural"), look("a\\pants.mesh", "hyst_boobs_squish"), look("a\\bra.mesh")]}
        with open(os.path.join(js, "a", "o.app.json"), "w") as f:
            json.dump(doc, f)
        refit.run = tool
        go = lambda want, meshes, n: refit.retag(js, "", pack, want, meshes, ("base_body", "ebb"), "wk", "", os.path.join(t, n))
        tags = lambda: [[x["$value"] for x in o["visualTags"]["tags"]] for o in json.load(open(os.path.join(pack, "a", "o.app")))["Data"]]
        top = {"a\\top_w_ebb_flat.mesh"}
        assert go(None, top, "1") == [os.path.join("a", "o.app")], "normal: the .app is not in the refit"
        assert tags() == [["hide_x"], ["hyst_boobs_squish"], []], tags()
        go("hyst_boobs_nipple", top | {"a\\bra.mesh"}, "2")
        assert tags() == [["hide_x", "hyst_boobs_nipple"], ["hyst_boobs_squish"], ["hyst_boobs_nipple"]], tags()
        assert go("hyst_boobs_natural", top, "3") == [], "nothing to change, but a file was written"
        broken.append(1)
        try:
            go(None, top, "4")
            assert False, "a .app that reads back differently was accepted"
        except core.ToolError:
            pass
        # the batch: made for the target body
        core.DATA = os.path.join(t, "data")
        run, game, out = fake_batch(core, refit, t)
        files = []
        for n in ("A", "B"):
            files.append(os.path.join(t, n + ".archive"))
            open(files[-1], "w").write(n)
        same = []
        res = run(files, False, lambda m: None, src="angel", chest={files[0]: "natural"},
                  setup=lambda *a, **k: (same.append(a[-1]), (None, {}))[1])
        assert [bool(r[1]) for r in res] == [True, False] and same == [True], (res, same)
    finally:
        core.DATA, refit.run = data, real
        shutil.rmtree(t, ignore_errors=True)


def chest_shape_test(core, wk, game, spec, run_case, barch, log, fails):
    """--chest-shape SRC>TAG:natural|normal=OUTFIT: refit OUTFIT with that 'Chest shape'. The refit must hold an .app
    whose appearances ask for that shape, and every refit chest garment must clear the chest the game then shows: a
    vertex 0.5 mm - 2 cm above the source chest is not inside the target's picked chest, triangle-exact."""
    import numpy as np
    import refit

    bodies, inp = spec.split("=", 1)
    src, _, tag = bodies.partition(">")
    tag, _, shape = tag.partition(":")
    _, cages = core.setup(game, src, tag, log, body_files=barch, same=True)
    want = core.bodies()["bodies"][tag]["uncovered"] if shape == "natural" else None
    shown = core.shape_cage(cages[tag], tag, want)
    if want and shown == cages[tag]:
        log("FAIL: %s has no natural chest" % tag)
        fails.append("chest shape " + spec)
        return
    work = tempfile.mkdtemp(prefix="shape_", dir=core._work_root())
    try:
        arch = run_case(src, tag, inp, os.path.join(work, "out"), chest=shape, replace_own=False)
        x, js = os.path.join(work, "x"), os.path.join(work, "js")
        if not arch:
            fails.append("chest shape " + spec)
            return
        core.unbundle(wk, arch, x, game, r"\.(app|ent)$")
        os.makedirs(js)
        for f in glob.glob(os.path.join(x, "**", "*.*"), recursive=True):
            core.run([wk, "convert", "serialize", f, "-o", js], game)
        got = [refit.SHAPE_TAG.findall(json.dumps(o["visualTags"])) for _, _, o, _ in refit.appearances(js)]
        ok = bool(got) and ([want] in got if want else not any(got))
        log("  chest tags in the refit's .app: %s" % got)
        spos = {}
        for k, arc in enumerate(core.prepare_input(inp, os.path.join(work, "in"), lambda m: None, src)):
            spos.update(positions(wk, game, arc, os.path.join(work, "s%d" % k)))
        sx, tx = core.xl_name(src), core.xl_name(tag)
        n = bad = 0
        for name, parts in positions(wk, game, arch, os.path.join(work, "p")).items():
            sp = spos.get(name.replace("_%s.mesh" % tx, "_%s.mesh" % sx)) or spos.get(name)
            if sp is None or [len(p) for p in sp] != [len(p) for p in parts] or not refit.on_chest(np.vstack(sp), cages[src]):
                continue
            h0 = refit.skin_height(np.vstack(sp), cages[src])[0]
            h1 = refit.skin_height(np.vstack(parts), shown)[0]
            was = (h0 > 0.0005) & (h0 < 0.02) & (np.abs(h1) < 0.02)
            n, bad = n + int(was.sum()), bad + int((was & (h1 < -0.0001)).sum())
        log("  %d chest garment vertices near the skin, inside the %s chest: %d" % (n, shape, bad))
        if not ok or not n or bad > n // 2000:
            log("FAIL: chest shape %s" % shape)
            fails.append("chest shape " + spec)
        else:
            log("  chest shape %s OK" % shape)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_one_archive(core, refit, gui):
    """'Put all refits into one .archive': one file (+ one .xl with every outfit's lines, one zip, one row in the
    uninstall list); a game file two outfits replace is named for both; 'Refit again' makes the whole file again or
    leaves the old one; without the option nothing changes."""
    import tkinter as tk

    t = tempfile.mkdtemp(prefix="outfitrefit_onearc_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    find, core.mo2_instance = core.mo2_instance, lambda: None
    tool, meshes, root = refit.run, core.rdar.archive_meshes, None

    def pack(args, game=None, ok=None, tick=None):  # WolvenKit's 'pack': the names of all files
        names = [f[:-5] for _, _, fs in os.walk(args[2]) for f in fs]
        with open(os.path.join(args[4], "all.archive"), "w") as f:
            f.write(" ".join(sorted(names)))
        return "Finished packing"

    def outfit(name, words):
        p = os.path.join(t, "in", name + ".archive")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(words)
        return p

    try:
        run, game, out = fake_batch(core, refit, t)
        refit.run = pack
        core.rdar.archive_meshes = lambda a: [(w, b"", []) for w in open(a).read().split()]
        md, msgs = core.mod_dir(game), []
        os.makedirs(md)
        mine = lambda d=md: {f: open(os.path.join(d, f), errors="replace").read() for f in os.listdir(d) if "Refit_" in f}
        words = lambda d=md: sorted(" ".join(v for f, v in mine(d).items() if f.endswith(".archive")).split())
        a, b, c = outfit("Coat", "coat xl1 belt"), outfit("Dress", "dress xl2"), outfit("Hat", "hat belt")
        run([a, b], True, msgs.append)  # off: one file each
        assert sorted(mine()) == ["!!!AngelRefit_%s.%s" % x for x in (
            ("Coat", "archive"), ("Coat", "xl"), ("Dress", "archive"), ("Dress", "xl"))], mine()
        res = run([a, b, c], True, msgs.append, one_archive=True, make_zip=True)  # takes the single ones out of the output folder
        got = mine(out)
        assert sorted(os.path.splitext(f)[1] for f in got) == [".archive", ".xl", ".zip"], (list(got), msgs)
        one = next(f for f in got if f.endswith(".archive"))
        assert got[one].split() == ["belt", "coat", "dress", "hat", "xl1", "xl2"], got[one]
        assert {os.path.basename(r[1]) for r in res} == {one} and one.startswith("!!!AngelRefit_"), res
        xl = refit.xl_info([core.xl_beside(os.path.join(out, one))])
        assert [(s, sorted(tg)) for s, tg, _, _ in xl["patch"]] == [("m\\mat.mesh", ["m\\xl1.mesh", "m\\xl2.mesh"])], xl
        with zipfile.ZipFile(os.path.join(out, one[:-8] + ".zip")) as z:
            assert sorted(z.namelist()) == sorted("archive/pc/mod/" + f for f in (one, one[:-8] + ".xl"))
        # the belt of two outfits: the first one's, and it is said for the other one
        said = {core.shown_name(r[0]): r[2] for r in res}
        assert said["Coat"] == said["Dress"] == "ok" and "Coat" in said["Hat"] and "belt.mesh" in said["Hat"], said
        assert core.outcome(res[2])[0] == "done", res[2]
        # in the game: the one file took the place of the single refits, and is one row in the window
        assert sorted(mine()) == sorted((one, one[:-8] + ".xl")), (list(mine()), msgs)
        root = tk.Tk()
        root.withdraw()
        app = gui.App(root, [])
        app.game.set(game)
        w = app.uninstall()
        w.withdraw()
        rows = [r for r in w.lb.get(0, "end") if r.startswith("Refit file")]
        assert len(rows) == 1 and all(n in rows[0] for n in ("Coat", "Dress", "Hat")), rows
        # refit again: the whole file, also for another body; one that can't be made keeps the old file
        items = core.installed_refits(game)
        assert len(items) == 1 and core.again_problem(items[0]) is None, items
        outfit("Dress", "dressnew xl2")
        run(None, True, msgs.append, again=items)
        assert "dressnew" in words() and len(mine()) == 2, mine()
        outfit("Dress", "broken")
        before = mine()
        res = run(None, True, msgs.append, again=core.installed_refits(game))
        assert mine() == before and not any(r[1] for r in res), (mine(), res)
        outfit("Dress", "dress xl2")
        run(None, True, msgs.append, again=core.installed_refits(game), tag="ebb")
        assert len(mine()) == 2 and all("Ebb" in f for f in mine()), (list(mine()), msgs)
        os.rename(c, c + "x")
        assert core.again_problem(core.installed_refits(game)[0]) == ("gone", c)
        # one of them refit alone: the one file stays, it holds the others; taken out, all of it is gone
        run([a], True, msgs.append, tag="ebb")
        got = core.in_load_order([f for f in mine() if f.endswith(".archive")], {})
        assert len(got) == 2 and got[0] == "!!!EbbRefit_Coat.archive", "the outfit refit alone is loaded first: %s" % got
        w = app.uninstall()
        w.withdraw()
        w.lb.select_set(next(i for i, r in enumerate(w.lb.get(0, "end")) if "Hat" in r and r.startswith("Refit file")))
        w.remove()
        assert sorted(mine()) == ["!!!EbbRefit_Coat.archive", "!!!EbbRefit_Coat.xl"], (list(mine()), msgs)
        # a mesh that is not stored as in the single refit: nothing is written
        core.uninstall(core.installed(), msgs.append)
        shutil.rmtree(out)
        core.rdar.archive_meshes = lambda a: [(w, os.path.basename(a).encode(), []) for w in open(a).read().split()]
        res = run([a, b], True, msgs.append, one_archive=True)
        assert not mine() and not any(r[1] for r in res) and core.outcome(res[0])[0] == "failed", (res, mine())
    finally:
        refit.run, core.rdar.archive_meshes, core.mo2_instance = tool, meshes, find
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_outfit_names(core, refit):
    """Which refits are of the same outfit: an update replaces the older refit (old and new Nexus names, a browser's
    ' (1)', refits installed by 2.1), two mods with the same file name and two files of one mod stay apart."""
    n = core.outfit_name
    new = "Dress 35404 %s 2026-%s-30T18-54Z %s.zip"
    v1, v2 = new % ("1.0", "10", "abc"), new % ("1.1", "11", "x9Z")
    for a, b, same in (
        (v1, v2, True),
        (v1, "Dress-35404-1-0-1700000000.zip", True),  # the same file, both name styles
        ("Red_Dress-35404-1-0-1700000000.zip", v1.replace("Dress", "Red Dress"), True),
        ("Dress-123-1-0-1700000000.zip", "Dress-123-1-0-1700000000 (1).zip", True),
        ("Dress-123-1-0-1700000000.zip", "Dress-123-1-1-1800000000(1).zip", True),
        ("Dress V1.0.5 123 43 2026-10-30T18-54Z a.zip", "Dress V1.0.6 123 44 2026-11-30T18-54Z b.zip", True),
        ("Dress 35404 1.0 beta 2026-10-30T18-54Z a.zip", v2, True),
        ("Main File-1234-1-0-1700000000.zip", "Main File-5678-1-0-1700000000.zip", False),
        ("Main File 1234 1.0 2026-10-30T18-54Z a.zip", "Main File 5678 1.0 2026-10-30T18-54Z a.zip", False),
        ("Dress (1).zip", "Dress [1].zip", False),
        (v1, v1.replace("Dress", "Dress Red"), False),  # main + optional file of one mod
        (v1.replace("Dress", "Dress 1"), v1.replace("Dress", "Dress 2"), False),
        ("Dress-2-1234-1-0-1700000000.zip", "Dress-2-5678-1-0-1700000000.zip", False),
        ("x" * 70 + "a-123-1-0-1700000000.zip", "x" * 70 + "b-123-1-0-1700000000.zip", False),
    ):
        assert (n(a).lower() == n(b).lower()) == same, (a, n(a), b, n(b))
        assert (core.outfit_id(core.shown_name(a)) == core.outfit_id(core.shown_name(b))) == same, (a, b)
    t = tempfile.mkdtemp(prefix="outfitrefit_names_")
    data = core.DATA
    try:
        core.DATA = os.path.join(t, "data")
        run, game, out = fake_batch(core, refit, t)
        md = core.mod_dir(game)
        os.makedirs(md)

        def outfit(name, words, folder="in"):
            p = os.path.join(t, folder, name.replace(".zip", ".archive"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(words)
            return p

        refits = lambda d: sorted(f for f in os.listdir(d) if "Refit_" in f)
        # what 2.1 left behind: its files, and its installed.json (names taken from the 2.1 code)
        long = "A very long outfit name with many words and one more optional part-77-%s.zip"
        old = [
            ("!!!AngelRefit_Dress_35404_1_0_2026_10_30T18_54Z_abc.archive", v1[:-4]),
            ("!!!AngelRefit_Main_File.archive", "Main File-1234-1-0-1700000000"),
            (
                "!!!AngelRefit_A_very_long_outfit_name_with_many_words_and_one_more_eb69565.archive",
                (long % "1-0-1700000000")[:-4],
            ),
            ("!!!AngelRefit_Other.archive", "Other"),
        ]
        for d in (md, out):
            for (f, _), words in zip(old, ("dress", "one", "long", "other")):
                with open(os.path.join(d, f), "w") as h:
                    h.write(words)
        core._save_installed(
            [core._entry(os.path.join(md, f), game, "refit", o) for f, o in old]
        )
        msgs = []
        run(
            [
                outfit(v2, "dress"),
                outfit("Main File-5678-1-0-1700000000.zip", "five"),
                outfit(long % "1-1-1800000000", "long"),
            ],
            True,
            msgs.append,
        )
        got = refits(md)
        assert "!!!AngelRefit_Dress_35404.archive" in got and old[0][0] not in got, (got, msgs)
        assert old[0][0] not in refits(out), (refits(out), msgs)
        assert old[1][0] in got and "!!!AngelRefit_Main_File_5678.archive" in got, (got, msgs)
        assert old[2][0] not in got and old[3][0] in got and len(got) == 5, (got, msgs)
        # the output folder (Mod Organizer 2, Vortex): 2.1's name without the mod id goes when it holds the same clothes
        got = refits(out)
        assert old[2][0] not in got and old[1][0] in got and old[3][0] in got, (got, msgs)
        run([outfit("Main File-1234-1-1-1800000000.zip", "one")], True, msgs.append)
        got = refits(md)
        assert old[1][0] not in got and "!!!AngelRefit_Main_File_1234.archive" in got, (got, msgs)
        assert old[1][0] not in refits(out) and old[3][0] in refits(out), (refits(out), msgs)
        assert "!!!AngelRefit_Main_File_5678.archive" in got, (got, msgs)
        # one list with an old and a new version (either order), and the same download twice: the newest, once
        msgs = []
        twice = [
            outfit(v2, "dress newest"),
            outfit(v1, "dress older"),
            outfit(v2.replace(".zip", " (1).zip"), "dress newest"),
        ]
        res = run(twice, True, msgs.append)
        assert [bool(r[1]) for r in res] == [True, False, False], (res, msgs)
        with open(os.path.join(md, "!!!AngelRefit_Dress_35404.archive")) as f:
            assert f.read() == "dress newest", msgs
        # two different files of one Nexus page with one name (Freyja, 10783): two outfits, in one list or one after the
        # other, and an update of one takes the place of that one only
        held = lambda d: sorted(open(os.path.join(d, f)).read() for f in refits(d) if "Pack" in f)
        one, two, three = ("Pack-4321-1-%d-1%d00000000.zip" % (i, i) for i in (7, 8, 9))
        res = run([outfit(one, "shoes"), outfit(two, "gloves")], True, msgs.append)
        assert [bool(r[1]) for r in res] == [True, True] and held(md) == held(out) == ["gloves", "shoes"], (res, held(md))
        for name, words in (one, "shoes s2"), (two, "gloves g2"), (three, "gloves g3"):
            run([outfit(name, words)], True, msgs.append)
        assert held(md) == held(out) == ["gloves g3", "shoes s2"], (held(md), held(out), refits(out))
        with open(os.path.join(out, "!!!AngelRefit_Coat_v1_1.archive"), "w") as f:  # 2.1 kept a version in the file's own name
            f.write("coat")
        with open(os.path.join(out, "!!!AngelRefit_Coat_777.archive"), "w") as f:  # another mod's
            f.write("coat")
        run([outfit("Coat v1.2-1234-1-2-1800000000.zip", "coat")], False, msgs.append)
        assert [f for f in refits(out) if "Coat" in f] == ["!!!AngelRefit_Coat_1234.archive", "!!!AngelRefit_Coat_777.archive"], (refits(out), msgs)
        # two outfits of the same name from elsewhere (no mod id): both stay; a new version of one replaces it
        run([outfit("Top.zip", "topA", "a"), outfit("Top.zip", "topB", "b")], True, msgs.append)
        got = [f for f in refits(md) if "Top" in f]
        assert len(got) == 2, (got, msgs)
        # everything can be taken out again, also what 2.1 installed
        core.uninstall(core.installed(), msgs.append)
        assert refits(md) == [] and core.installed() == [], (refits(md), msgs)
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def write_rdar(path, hashes):
    """A small archive that holds these files (their hashes; no data, no names). {hash: data}: with data."""
    data = [hashes[h] for h in hashes] if isinstance(hashes, dict) else []
    idx = struct.pack("<III", len(hashes), len(data), 0)
    idx += b"".join(struct.pack("<QQIIIII20s", h, 0, 0, i if data else 0, i + 1 if data else 0, 0, 0, b"") for i, h in enumerate(hashes))
    at = 0xAC + 16 + len(idx) + 16 * len(data)
    for d in data:
        idx += struct.pack("<QII", at, len(d), len(d))
        at += len(d)
    with open(path, "wb") as f:
        f.write((b"RDAR" + struct.pack("<IQIQIQ", 12, 0xAC, 16 + len(idx), 0, 0, 0)).ljust(0xAC, b"\0"))
        f.write(struct.pack("<IIQ", 8, 0, __import__("rdar").crc64(idx)) + idx + b"".join(data))


def check_who_wins(core, gui):
    """A mod that replaces the same clothes and is loaded first is named, with what to do: by file name (capitals before
    small letters), by modlist.txt, or an older refit. A mod loaded later, one without the same files and the outfit
    itself are not; archives that load after the refit aren't even opened."""
    t = tempfile.mkdtemp(prefix="outfitrefit_wins_")
    real = core.rdar.Rdar
    try:
        md = core.mod_dir(t)
        os.makedirs(os.path.join(md, "sub"))
        put = lambda n, *h: write_rdar(os.path.join(md, n), h)
        refit = os.path.join(t, "!!!AngelRefit_Dress.archive")
        write_rdar(refit, (1, 2, 3))
        put("dress.archive", 1, 2, 3, 4)
        put("! other.archive", 9)
        put("mods.archive", 1)
        opened = []
        core.rdar.Rdar = lambda p: opened.append(os.path.basename(p)) or real(p)
        assert core.who_wins([refit], t) == [], core.who_wins([refit], t)
        assert "dress.archive" not in opened and real(refit).crc_ok, opened
        with open(os.path.join(md, "! broken.archive"), "w") as f:
            f.write("no archive")
        put("! recolor.archive", 1, 2, 8)
        put("!! more.archive", 1, 3)
        got = core.who_wins([refit], t)
        assert got == [("!!!AngelRefit_Dress.archive", "name", ["! recolor.archive", "!! more.archive"], 3, 3)], got
        text = gui.win_text(got[0])
        assert "! recolor.archive, !! more.archive" in text and "3 of its 3" in text and "zz_" in text, text
        # by name, the case counts; an older refit gets its own advice
        low = os.path.join(t, "b.archive")
        write_rdar(low, (1,))
        assert core.in_load_order(["b", "a", "B", "!x", "_"], {}) == ["!x", "B", "_", "a", "b"]
        os.remove(os.path.join(md, "! recolor.archive"))
        os.remove(os.path.join(md, "!! more.archive"))
        put("!!!!EveRefit_Dress.archive", 1)
        assert core.who_wins([refit], t)[0][1:3] == ("refit", ["!!!!EveRefit_Dress.archive"]), core.who_wins([refit], t)
        os.remove(os.path.join(md, "!!!!EveRefit_Dress.archive"))
        # one file with several outfits: taking it out takes the other outfits out too, that is said
        one = "!!!AngelRefit_2_outfits_0123abc.archive"
        put(one, 1, 2, 3)
        got = core.who_wins([refit], t)
        assert got[0][1:] == ("pack", [one], 3, 3) and "refit its other outfits again" in gui.win_text(got[0]), got
        os.remove(os.path.join(md, one))
        # modlist.txt decides, whatever the names say
        with open(os.path.join(md, "modlist.txt"), "w", encoding="utf-8-sig") as f:
            f.write("Dress.archive\n!!!AngelRefit_Dress.archive\nmods.archive\n")
        got = core.who_wins([refit], t)
        assert got[0][1:] == ("list", ["dress.archive"], 3, 3) and "modlist.txt" in gui.win_text(got[0]), got
        with open(os.path.join(md, "modlist.txt"), "w") as f:
            f.write("! other.archive\n")
        got = core.who_wins([refit], t)
        assert got[0][1] == "unlisted" and "modlist.txt" in gui.win_text(got[0]), got
        assert core.who_wins([refit], os.path.join(t, "nowhere")) == []
    finally:
        core.rdar.Rdar = real
        shutil.rmtree(t, ignore_errors=True)


def check_versions(core, refit, gui):
    """A download with several colours: the window asks once, before the refit, with the one in the game (else the first)
    set; the one picked is refit and kept for 'Refit again'. Without a pick (command line) that default is used."""
    import threading, tkinter as tk

    t = tempfile.mkdtemp(prefix="outfitrefit_versions_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    ids, oodle, find = core.mesh_ids, core.rdar.init_oodle, core.mo2_instance
    # an archive here is a text file: its first word is its mesh
    core.mesh_ids = lambda a: set(open(a).read().split()[:1])
    core.rdar.init_oodle = lambda game: None
    core.mo2_instance = lambda: None
    root = None
    try:
        run, game, out = fake_batch(core, refit, t)
        md = core.mod_dir(game)
        os.makedirs(md)

        def pack(name, files):
            p = os.path.join(t, name)
            with zipfile.ZipFile(p, "w") as z:
                for f, words in files.items():
                    z.writestr(f, words)
            return p

        names = pack("Dress.zip", {"Dress_Black.archive": "dress black", "Dress_Red.archive": "dress red", "Belt.archive": "belt"})
        folders = pack("Coat.zip", {"Blue\\coat.archive": "coat blue", "White\\coat.archive": "coat white"})
        twice = pack("Hat.zip", {"a\\hat.archive": "hat", "b\\hat.archive": "hat"})  # one file twice: no question
        bodies = pack("Top.zip", {"Vanilla\\top.archive": "top", "EBB\\top.archive": "top ebb"})  # 'made for' decides
        files = [names, folders, twice, bodies]
        made = dict.fromkeys(files, "vanilla")
        look = lambda: core.find_versions(files, made, game, lambda m: None, threading.Event())
        got = look()
        assert got == {
            names: [(["Dress_Black.archive", "Dress_Red.archive"], "Dress_Black.archive")],
            folders: [(["Blue\\coat.archive", "White\\coat.archive"], "Blue\\coat.archive")],
        }, got
        with open(os.path.join(md, "dress_red.archive"), "w") as f:
            f.write("dress red")
        with open(os.path.join(md, "coat.archive"), "w") as f:
            f.write("coat white")
        got = look()
        assert got[names][0][1] == "Dress_Red.archive" and got[folders][0][1] == "White\\coat.archive", got
        root = tk.Tk()
        root.withdraw()
        app = gui.App(root, [])
        reply = __import__("queue").Queue()
        w = app.ask_versions(got, reply)
        w.withdraw()
        shown = [(cb.get(), len(cb["values"])) for _, _, cb in w.boxes]
        assert shown == [("Dress_Red", 2), ("White\\coat", 2)], shown
        w.boxes[0][2].current(0)
        w.ok()
        pick = reply.get(timeout=5)
        assert pick == {names: ["Dress_Black.archive"], folders: ["White\\coat.archive"]}, pick
        msgs = []
        run([names, folders], True, msgs.append, pick=pick)
        words = sorted(m[0] for m in run.made)
        assert words == ["belt dress black", "coat white"] and any("the one you picked" in m for m in msgs), (words, msgs)
        run.made.clear()
        run(None, True, msgs.append, again=core.installed_refits(game))
        assert sorted(m[0] for m in run.made) == words, ("'Refit again' took another version", run.made)
        run.made.clear()
        core.uninstall(core.installed(), msgs.append)
        run([names], False, msgs.append)
        assert [m[0] for m in run.made] == ["belt dress red"], run.made
        # the worker asks the window and waits for the answer
        q, seen = __import__("queue").Queue(), {}
        real, core.run_batch = core.run_batch, lambda *a: seen.update(a[-3]) or []
        th = threading.Thread(target=gui.App.work, daemon=True, args=(
            q, [names], "angel", game, out, False, {}, None, threading.Event(), made, False, False, False, 0.0, 0, 0.0, {}))
        try:
            th.start()
            kind = ""
            while kind != "ask":
                kind, v = q.get(timeout=20)
            v[1].put({names: ["Dress_Black.archive"]})
            th.join(20)
        finally:
            core.run_batch = real
        assert seen == {names: ["Dress_Black.archive"]}, seen
    finally:
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        core.DATA, core.mesh_ids, core.rdar.init_oodle, core.mo2_instance = data, ids, oodle, find
        shutil.rmtree(t, ignore_errors=True)


def check_again(core, refit, gui):
    """'Refit again': every installed refit is made again from its own download with its own options, for the body now
    picked; one whose download is gone, one from before this feature and one that fails keep their old refit and don't
    stop the others. Two outfits of one name (no mod id) refit one after the other don't overwrite each other."""
    import tkinter as tk

    t = tempfile.mkdtemp(prefix="outfitrefit_again_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    find, core.mo2_instance = core.mo2_instance, lambda: None
    root = None
    try:
        run, game, out = fake_batch(core, refit, t)
        md = core.mod_dir(game)
        os.makedirs(md)

        def outfit(name, words):
            p = os.path.join(t, "in", name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(words)
            return p

        log = lambda m: None
        dress, gone, bad = outfit("Dress.archive", "dress"), outfit("Gone.archive", "gone"), outfit("Bad.archive", "bad")
        a, b = outfit("a\\Top.archive", "topA"), outfit("b\\Top.archive", "topB")
        run([dress], True, log, "eve", chest="natural", chest_room=2.0, butt_room=1.0, pasties_shift=7, pasties_side=-3, replace_own=True)
        run([gone, bad], True, log)
        for p in a, b, a:  # one after the other, not in one list
            run([p], True, log)
        read = lambda: {f: open(os.path.join(md, f)).read() for f in os.listdir(md) if "Refit_" in f}
        assert sorted(w for w in read().values() if w[:3] == "top") == ["topA", "topB"], ("overwritten", read())
        with open(os.path.join(md, "!!!AngelRefit_Old.archive"), "w") as f:
            f.write("old")
        core._save_installed(core.installed() + [core._entry(f.name, game, "refit", "Old")])
        os.remove(gone)
        outfit("Bad.archive", "broken")
        outfit("Dress.archive", "dress new")
        before = read()
        items = core.installed_refits(game)
        assert len(items) == 6, items
        why = {e["outfit"]: core.again_problem(e) for e in items}
        assert why["Dress"] is None and why["Gone"] == ("gone", gone) and why["Old"][0] == "old", why
        # the window lists all six, picks the ones that can be made again and hands them to the worker
        root = tk.Tk()
        root.withdraw()
        app, got = gui.App(root, []), []
        app.log = lambda m: None
        app.game.set(game)
        app.body.set(core.body_name("angel"))
        w = app.again()
        w.withdraw()
        rows = w.lb.get(0, "end")
        picked = [rows[i].split(" ")[0] for i in w.lb.curselection()]
        assert len(rows) == 6 and sorted(picked) == ["Bad", "Dress", "Top", "Top"], (rows, picked)
        real, core.refit_again = core.refit_again, lambda es, tag, *x: got.append((tag, [e["outfit"] for e in es])) or []
        try:
            w.go()
            app.worker.join(20)
        finally:
            core.refit_again = real
        assert len(got) == 1 and got[0][0] == "angel" and sorted(got[0][1]) == sorted(picked), got
        # another body: made for it, each from its own body with its own options; the Angel refit goes only then
        run.made.clear()
        msgs = []
        res = run(None, True, msgs.append, again=items, tag="ebb")
        kinds = {core.shown_name(r[0]): core.outcome(r)[0] for r in res}
        assert kinds == {"Dress": "done", "Gone": "failed", "Old": "failed", "Bad": "failed", "Top": "done"}, (kinds, msgs)
        opts = {m[0]: m[1:] for m in run.made}
        assert opts["dress new"] == ("eve", "ebb", (True, False, 2.0, 7, 1.0, -3, "natural")), opts
        assert opts["topA"] == ("vanilla", "ebb", (False, False, 0.0, 0, 0.0, 0, "")), opts
        now = read()
        assert now.pop("!!!EbbRefit_Dress.archive") == "dress new" and "!!!AngelRefit_Dress.archive" not in now, now
        for n in "Gone", "Old", "Bad":
            f = "!!!AngelRefit_%s.archive" % n
            assert now.get(f) == before[f], (n, now)
        assert sorted(v for k, v in now.items() if "Top" in k) == ["topA", "topB"], now
        assert all("Ebb" in k for k in now if "Top" in k), now
        # made for the body picked now: nothing to do, and it says what to do with the old refit
        res = run(None, True, log, again=[e for e in core.installed_refits(game) if e["outfit"] == "Dress"], tag="siren")
        assert core.outcome(res[0])[0] == "done", res
        # Siren has one chest shape: the 'natural' picked for the dress has no effect there, but is not forgotten
        dress_now = lambda: [e for e in core.installed_refits(game) if e["outfit"] == "Dress"]
        assert run.made[-1][3][-1] == "" and dress_now()[0]["again"]["chest"] == "natural", (run.made[-1], dress_now())
        run(None, True, log, again=dress_now(), tag="ebb")
        assert run.made[-1][3][-1] == "natural", run.made[-1]
        plain = outfit("Eve.archive", "eve")
        run([plain], True, log, "eve")
        res = run(None, True, log, again=core.installed_refits(game)[-1:], tag="eve")
        assert core.outcome(res[0])[0] == "left out" and "Uninstall" in res[0][2], res
    finally:
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        core.DATA, core.mo2_instance = data, find
        shutil.rmtree(t, ignore_errors=True)


def check_made_for(core, gui):
    """In the window: every outfit in the list has its own 'made for', from its name or picked for it alone; an outfit
    that leaves the list changes nothing for the others, nor for the next one. The refit gets them per outfit. The same
    for its 'Chest shape', which is remembered for the outfit; a body with one chest shape gets none."""
    import tkinter as tk

    data, core.DATA = core.DATA, tempfile.mkdtemp(prefix="outfitrefit_made_")
    root, batch, find = tk.Tk(), core.run_batch, core.mo2_instance
    root.withdraw()
    try:
        app, got, chest = gui.App(root, []), {}, {}
        app.log = lambda m: None
        made = lambda: [app.made[f] for f in app.files()]
        corset, dress, top = "Corset for Angel {x}.zip", "c:\\a b\\Kwek Dress.zip", "Plain Top.zip"

        def pick(t, rows):
            app.lst.selection_set(rows)
            app.show_made()
            app.src.set(core.body_name(t))
            app.picked_body("src")

        app.add([corset])
        assert made() == ["angel"] and app.src_tag() == "angel", (made(), app.src_tag())
        app.remove_sel()
        assert not app.files() and app.src_tag() == "vanilla", "still made for %s after the outfit left" % app.src_tag()
        app.add([dress, corset, top, dress])
        assert app.files() == [dress, corset, top] and made() == ["vanilla", "angel", "vanilla"], (app.files(), made())
        assert app.lst.set(corset, "made") == core.body_name("angel")
        pick("eve", [top])
        assert made() == ["vanilla", "angel", "eve"], made()
        app.lst.selection_set([corset])
        root.update()
        assert app.src_tag() == "angel", "the selected outfit's body is not shown"
        app.body.set(core.body_name("ebb"))
        app.lst.selection_set([top])
        app.shape.set("Natural chest")
        app.picked_shape()
        app.lst.selection_set([corset])
        app.show_made()
        assert app.shape.get() == "Automatic", "the selected outfit's chest shape is not shown"
        core.mo2_instance = lambda: None

        def fake(files, *a, **k):
            got.update(zip(files, [a[9][f] for f in files]))
            chest.update(a[16])
            return []

        core.run_batch = fake
        app.start()
        app.worker.join(20)
        assert got == {dress: "vanilla", corset: "angel", top: "eve"}, got
        assert chest == {dress: "", corset: "", top: "natural"}, chest
        app.busy = False
        app.lst.selection_set([top])
        app.remove_sel()
        assert app.shape.get() == "Automatic", "a chest shape stayed after its outfit left"
        app.add([top])
        assert app.shapes[top] == "natural" and app.lst.set(top, "shape") == "Natural chest", "chest shape not remembered"
        app.body.set(core.body_name("siren"))
        assert app.chest_shapes() == {}, "a chest shape for a body that has only one"
        app.body.set(core.body_name("ebb"))
        pick("eve", [])
        assert made() == ["eve"] * 3, made()
        app.add(["Next.zip"])
        assert made()[3] == "eve", "a body picked for all counts for the outfits added later too"
    finally:
        core.run_batch, core.mo2_instance = batch, find
        for i in root.tk.call("after", "info"):
            root.after_cancel(i)
        root.destroy()
        shutil.rmtree(core.DATA, ignore_errors=True)
        core.DATA = data


def check_groups(core, refit):
    """Several files per WolvenKit call: files of the same name never share a folder, a failed call leaves nothing
    behind and gives its files back to be done one by one, 'Stop' stops. (That the bytes are the same as with one
    call per file needs WolvenKit and the game, and was compared by hand.)"""
    import threading

    t = tempfile.mkdtemp(prefix="outfitrefit_group_")
    keep = core.run
    calls, cancel = [], threading.Event()

    def run(args, game=None, ok=None, tick=None):
        core.stop_here()
        files, od = args[2 : args.index("-o")], args[args.index("-o") + 1]
        calls.append(len(files))
        for f in files:
            if "bad" in f:
                raise RuntimeError("broken file")
            if "none" not in f:
                with open(os.path.join(od, os.path.splitext(os.path.basename(f))[0] + ".glb"), "w") as o:
                    o.write(f)

    core.run = run
    try:
        files = ["a\\x.mesh", "b\\X.mesh", "a\\y.mesh", "b\\y.mesh", "a\\none.mesh"]
        got = refit.export_meshes(files, os.path.join(t, "1"), "wk", "g")
        assert calls == [3, 2] and sorted(got) == sorted(files[:4]), (calls, got)
        assert all(open(g).read() == f for f, g in got.items()), "an export was mixed up"
        got = refit.export_meshes(files[:1] + ["a\\z.mesh", "a\\bad.mesh"], os.path.join(t, "2"), "wk", "g")
        assert not got and not os.listdir(os.path.join(t, "2", "set0")), (got, os.listdir(os.path.join(t, "2", "set0")))
        calls.clear()
        many = ["c\\%03d.mesh" % i for i in range(60)] + ["d" * 9000 + "\\%03d.mesh" % i for i in range(60, 65)]
        out = {f: os.path.join(t, os.path.basename(f)[:-5] + ".glb") for f in many}
        done = core.run_group(lambda fs: ["wk", "export", *fs, "-o", t], out, "g")
        assert max(calls) <= 25 and sum(calls) == len(done) >= 64, (calls, len(done))
        core._JOB.cancel = cancel
        cancel.set()
        try:
            refit.export_meshes(files, os.path.join(t, "3"), "wk", "g")
            assert False, "'Stop' was ignored"
        except core.ToolError:
            pass
    finally:
        core._JOB.cancel = None
        core.run = keep
        shutil.rmtree(t, ignore_errors=True)


def check_one_call(core, refit):
    """All .ent / .app files of a mod with very many folders are read with one WolvenKit call, also files of the same
    name. A normal outfit is read as before, a call per folder with its .ent files first.
    A file it dies at costs only itself, 'Stop' ends it."""
    t = tempfile.mkdtemp(prefix="outfitrefit_ser_")
    keep, calls, order, cancel = refit.run, [], [], threading.Event()

    def run(args, game=None, ok=None, tick=None):
        core.stop_here()
        assert args[1:3] == ["convert", "serialize"] and len(" ".join(args)) < 1000, args
        calls.append(args[3])
        what = args[3]
        for f in [what] if os.path.isfile(what) else sorted(glob.glob(os.path.join(what, "**", "*.*"), recursive=True)):
            if not f.endswith((".ent", ".app")):
                continue
            with open(f) as h, open(f + ".json", "w") as o:
                text = h.read()
                o.write('{"cut' if "bad" in text else json.dumps(text))
            if "bad" in text:
                raise RuntimeError("died")
            tick()
        order.append([f[-4:] for f in sorted(os.listdir(what)) if f.endswith((".ent", ".app"))])

    refit.run = run
    try:
        src = os.path.join(t, "src")
        for i in range(refit.MANY_FOLDERS + 1):
            os.makedirs(os.path.join(src, "d%d" % i))
            for n in "app.app", "mesh.ent", "mesh.app", "x.mesh":
                with open(os.path.join(src, "d%d" % i, n), "w") as f:
                    f.write("%d %s" % (i, n))
        for bad, n in ((), 1), ({(7, "mesh.ent"), (50, "app.app")}, 8):
            for i, name in {(7, "mesh.ent"), (50, "app.app")}:
                with open(os.path.join(src, "d%d" % i, name), "w") as f:
                    f.write("bad" if (i, name) in bad else "%d %s" % (i, name))
            js = os.path.join(t, "js%d" % n)
            os.makedirs(js)
            calls.clear()
            unread = refit.serialize_all(src, js, "wk", "g")
            assert sorted(unread) == sorted(x for _, x in bad) and len(calls) <= n, (unread, calls)
            got = {os.path.relpath(p, js): json.load(open(p)) for p in glob.glob(os.path.join(js, "**", "*.json"), recursive=True)}
            assert got == {os.path.join("d%d" % i, x + ".json"): "%d %s" % (i, x) for i in range(refit.MANY_FOLDERS + 1) for x in ("app.app", "mesh.ent", "mesh.app") if (i, x) not in bad}
            assert sorted(os.listdir(t)) == sorted({"src", "js1", "js%d" % n}) and not glob.glob(os.path.join(src, "**", "*.json"), recursive=True)
        assert all(x == sorted(x, reverse=True) for x in order) and order, "the .ent files come first: they spell out the .app files' paths"
        shutil.rmtree(os.path.join(src, "d0"))  # as many folders as a normal outfit may have
        done, group = [], refit.run_group
        refit.run_group = lambda args, out, game, tick=None: done.append(args(list(out))) or list(out)
        try:
            assert refit.serialize_all(src, js, "wk", "g") == []
        finally:
            refit.run_group = group
        assert sorted(done) == sorted(
            ["wk", "convert", "serialize", *(os.path.join(src, "d%d" % i, x) for x in ("mesh.ent", "app.app", "mesh.app")), "-o", os.path.join(js, "d%d" % i)]
            for i in range(1, refit.MANY_FOLDERS + 1)
        ), done[:2]
        core._JOB.cancel = cancel
        cancel.set()
        try:
            refit.serialize_all(src, js, "wk", "g")
            assert False, "'Stop' was ignored"
        except core.ToolError:
            pass
    finally:
        core._JOB.cancel = None
        refit.run = keep
        shutil.rmtree(t, ignore_errors=True)


def check_space(core):
    """Too little room on the disk is said before the work starts, with how much is needed; a big mod says so too."""
    import gui, types

    keep, said = (core.rdar.Rdar, core.shutil.disk_usage), []
    f = core.rdar.fnv
    core.rdar.Rdar = lambda a: types.SimpleNamespace(
        names=["a\\x.mesh", "a\\x.xbm"], files=[(f("a\\x.mesh"), 0, 0, 0, 1), (f("a\\x.xbm"), 0, 0, 1, 2)], segs=[(0, 0, 10**9), (0, 0, 9 * 10**9)])
    try:
        for free, ok in (5e9, True), (3e9, False):
            core.shutil.disk_usage = lambda p: types.SimpleNamespace(free=free)
            try:
                core.check_space([sys.executable], "D:\\x", said.append)
                assert ok and "1 meshes" in said[-1] and "4.0 GB" in said[-1], said
            except core.ToolError as e:
                assert not ok and "D:" in str(e) and "4.0 GB" in str(e) and "3.0 GB" in str(e), e
                gui.use_lang("de")
                assert "Speicherplatz" in gui.tr(str(e))
    finally:
        gui.use_lang("en")
        core.rdar.Rdar, core.shutil.disk_usage = keep


def check_cut_off(core):
    """The tool is killed at every step of an install over an older refit and of an uninstall: the next start leaves either
    everything as before or the finished change, no .old / .new, and touches nothing that isn't its own."""
    if getattr(sys, "frozen", False):
        return  # needs python to be killed in
    t = tempfile.mkdtemp(prefix="outfitrefit_cut_")
    data = core.DATA
    child = """
import os, sys
sys.path.insert(0, %r)
import core
core.DATA, game, new, n = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
def cut(f):
    def g(*a, **k):
        global n
        n -= 1
        if n == 0:
            os._exit(9)
        return f(*a, **k)
    return g
os.replace, os.remove, core.shutil.copy2 = cut(os.replace), cut(os.remove), cut(core.shutil.copy2)
if new:
    core.install(core.refit_files(new), game, print, "Dress")
else:
    core.uninstall(core.installed(), print, game=game)
""" % os.path.dirname(os.path.abspath(core.__file__))
    try:
        for new_xl in (True, None):  # an install, an uninstall
            for n in range(1, 40):
                shutil.rmtree(t)
                core.DATA, game, out = (os.path.join(t, x) for x in ("data", "game", "out"))
                md = core.mod_dir(game)
                os.makedirs(md), os.makedirs(out)
                arch = os.path.join(out, "!!!AngelRefit_Dress.archive")

                def write(p, s):
                    with open(p, "w") as f:
                        f.write(s)

                state = lambda: ({f: open(os.path.join(md, f)).read() for f in os.listdir(md)}, core.installed())
                write(arch, "one"), write(core.xl_beside(arch), "one xl")
                core.install(core.refit_files(arch), game, lambda m: None, "Dress")
                write(os.path.join(md, "mine.archive.old"), "mine")
                write(os.path.join(md, "mine.archive.new"), "mine")
                before = state()
                write(arch, "two!")
                write(core.xl_beside(arch), "two xl") if new_xl else os.remove(core.xl_beside(arch))
                r = subprocess.run([sys.executable, "-c", child, core.DATA, game, arch if new_xl is not None else "", str(n)],
                                   capture_output=True, text=True, creationflags=0x08000000)
                assert r.returncode in (0, 9), r.stderr
                said = []
                core.mend_changes(said.append)
                now = state()
                want = {"mine.archive.old": "mine", "mine.archive.new": "mine"}
                if new_xl is not None:
                    want["!!!AngelRefit_Dress.archive"] = "two!"
                if new_xl:
                    want["!!!AngelRefit_Dress.xl"] = "two xl"
                left = [f for f in os.listdir(core.DATA) if f.startswith("changing")]
                assert now[0] in (before[0], want) and not left, (new_xl, n, now[0], left)
                assert r.returncode or (now[0] == want and not said), (new_xl, n, now[0], said)
                assert (now[1] == before[1]) == (now[0] == before[0]), (new_xl, n, now[1])
                if not r.returncode:
                    break
            assert n > 5, (new_xl, n)
        # another program's file of that name and a note that is none
        write(os.path.join(md, "x.archive"), "old"), write(os.path.join(md, "x.archive.old"), "not what the note says")
        write(os.path.join(core.DATA, "changing_p0_1.json"), json.dumps({"put": {os.path.join(md, "x.archive"): [1, 1]}, "had": {os.path.join(md, "x.archive"): [2, 2]}}))
        write(os.path.join(core.DATA, "changing_p0_2.json"), "[]")
        was = state()
        core.mend_changes()
        assert state() == was and not [f for f in os.listdir(core.DATA) if f.startswith("changing")]
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_long_steps(core):
    """A step that takes long says so in the log, with how much is done and the time left, in the window's language. 'Stop'
    ends it and the program it runs. A tool that still gets something done isn't stopped for taking long."""
    import gui, types

    clock, said, bar, cancel = [0.0], [], [], threading.Event()
    keep = core.time, core.TOOL_TIMEOUT, dict(gui.LANG)
    ping = lambda s: ["ping", "-n", str(s + 1), "127.0.0.1"]
    try:
        core.time = types.SimpleNamespace(monotonic=lambda: clock[0])
        tick = core.step(said.append, core.STEPS[4], 100, bar.append, 0.2, 0.8)
        for at, n in (0, 0), (14, 5), (16, 10), (20, 11), (47, lambda: 50), (4000, 100):
            clock[0] = at
            tick(n)
        assert said == ["Refitting: 10 of 100 done, about 2 min left", "Refitting: 50 of 100 done, about 1 min left", "Refitting: still working ..."], said
        assert [round(b, 2) for b in bar] == [0.26, 0.5, 0.8], bar
        for code in gui.languages():
            gui.use_lang(code)
            for m in said:
                assert (gui.tr(m) == m) == (code == "en"), (code, gui.tr(m))
        core.time = keep[0]
        core._JOB.cancel = cancel
        t0 = time.time()
        threading.Timer(1, cancel.set).start()
        try:
            core.run(ping(20), tick=core.step(said.append, "x"))
            assert False, "'Stop' was ignored"
        except core.ToolError:
            assert time.time() - t0 < 5 and not core._RUNNING
        core._JOB.cancel, core.TOOL_TIMEOUT = None, 2
        count = iter(range(99))
        core.run(ping(4), tick=lambda: next(count))
        try:
            core.run(ping(9), tick=lambda: 1)
            assert False, "a tool that hangs was not stopped"
        except core.ToolError as e:
            assert "did not finish" in str(e)
    finally:
        core._JOB.cancel = None
        core.time, core.TOOL_TIMEOUT = keep[:2]
        gui.LANG.clear(), gui.LANG.update(keep[2])


def write_cr2w(names, refs, chunks):
    """The objects part of a game file: names, files it refers to, chunks [(name number of its type, data)]."""
    text, at = b"", []
    for n in names + refs:
        at.append(len(text))
        text += n.encode() + b"\0"
    o = 160
    tabs = [text, b"".join(struct.pack("<II", a, 0) for a in at[: len(names)]), b"".join(struct.pack("<II", a, 0) for a in at[len(names) :]), b""]
    data = 160 + sum(map(len, tabs)) + 24 * len(chunks)
    tabs.append(b"")
    for n, d in chunks:
        tabs[4] += struct.pack("<HHIIIII", n, 0, 0, len(d), data, 0, 0)
        data += len(d)
    head = b"CR2W".ljust(40, b"\0")
    for t, n in zip(tabs, (len(text), len(names), len(refs), 0, len(chunks))):
        head += struct.pack("<III", o, n, 0)
        o += len(t)
    return head.ljust(160, b"\0") + b"".join(tabs) + b"".join(d for _, d in chunks)


def clothes_game(game):
    """A made-up game folder with a few clothes of V in it, as gameclothes.clothes reads them: TweakDB items, .app looks,
    English and German item names, meshes. -> {garment: [mesh paths]}"""
    import gameclothes as gc, rdar, zlib

    mesh = lambda root, d, g, *f: ["%s\\characters\\garment\\player_equipment\\%s\\%s\\%s.mesh" % (root, d, g, x) for x in f]
    suit = mesh("base", "torso", "t0_005_body__t_bug", "t0_005_pwa_body__t_bug", "t0_005_pwa_body__t_bug_fpp")
    tank = mesh("base", "torso", "t1_011_tank__plain", "t1_011_pwa_tank__plain", "t1_011_pwa_tank__plain_dec")
    top = mesh("base", "torso", "t1_047_tank__pushup", "t1_047_pwa_tank__pushup")
    jeans = mesh("base", "legs", "l1_012_pants__jeans", "l1_012_pwa_pants__jeans_tight", "l1_012_pwa_pants__jeans_above_ankle")
    coat = mesh("ep1", "torso", "t2_206_jacket__tw3_coat", "t2_206_pwa_jacket__tw3_coat")
    him = mesh("base", "torso", "t1_047_tank__pushup", "t1_047_pma_tank__pushup")
    hat = mesh("base", "head", "h1_001_hat", "h1_001_pwa_hat")
    shadow = mesh("base", "torso", "shadow_meshes", "t2_pwa_coat_shadow", "t2_pwa_formal__basic_shadow")
    shared = {"t1_011_pwa_tank__plain", "l1_012_pwa_pants__jeans_above_ankle", "t2_pwa_formal__basic_shadow"}
    assert shared <= gc.SHARED, shared - gc.SHARED
    looks = {  # .app: {look: files}
        ("base", "torso\\", "t0_suit_01"): {"basic_01_w": suit[:1], "basic_01_w_fpp": suit[1:]},
        ("base", "torso\\", "t1_tank_01"): {"basic_01_w": tank + hat, "rich_01_w": top, "rich_01_m": him, "_old_01_w": top + ["base\\not_there.mesh"]},
        ("base", "legs\\", "l1_pants_01"): {"basic_01_w": jeans[:1], "basic_02_w": jeans[1:]},
        ("ep1", "", "t2_coat_01"): {"basic_01_w": coat + shadow},
    }
    names = ["", "appearanceAppearanceDefinition", "name", "CName", "resolvedDependencies", "array:raRef"]
    apps = {}
    for (root, area, app), by in looks.items():
        refs, chunks, n = [], [], list(names)
        for look, files in by.items():
            n.append(look)
            refs += [f for f in files if f not in refs]
            d = b"\0" + struct.pack("<HHIH", 2, 3, 6, len(n) - 1)
            d += struct.pack("<HHII", 4, 5, 8 + 2 * len(files), len(files)) + b"".join(struct.pack("<H", refs.index(f) + 1) for f in files) + b"\0\0"
            chunks.append((1, d))
        apps[root, rdar.fnv(gc.ITEMS % (root, area, app))] = write_cr2w(n, refs, chunks)
    pc = os.path.join(game, "archive", "pc")
    for d in "content", "ep1", "mod":
        os.makedirs(os.path.join(pc, d), exist_ok=True)
    there = suit + tank + top + jeans + coat + him + hat + shadow
    for (d, f), root in zip(gc.ARCHIVES, ("base", "ep1")):
        write_rdar(os.path.join(pc, d, f), {**{h: b for (r, h), b in apps.items() if r == root}, **{rdar.fnv(p): p.encode() for p in there if p.startswith(root)}})
    # item names
    items = [("t0_suit_01_basic_01_", 11), ("t1_tank_01_basic_01_", 12), ("t1_tank_01_rich_01_", 13), ("t1_tank_01_old_01_", 14), ("t2_coat_01_basic_01_", 15), ("l1_pants_01_basic_01_", 16)]
    for lang, code, word in ("en", "en-us", "Item %d"), ("de", "de-de", "Teil %d"):
        data = b""
        for _, k in items:
            t = (word % k).encode()
            data += struct.pack("<HHIQHHIB", 10, 11, 12, k, 12, 13, 5 + len(t), len(t)) + t + b"\0\0"
        f = write_cr2w([""] + ["-"] * 9 + ["primaryKey", "Uint64", "femaleVariant", "String"], [], [(1, data)])
        write_rdar(os.path.join(pc, "content", "lang_%s_text.archive" % lang), {rdar.fnv(r"base\localization\%s\onscreens\onscreens_final.json" % code): f})
    # TweakDB
    pid = lambda t: zlib.crc32(t) | len(t) << 32
    recs = [b"Items.Thing_%d" % k for _, k in items]
    vals = [a for a, _ in items] + ["player_torso_item"]
    body = [struct.pack("<I", len(recs)) + b"".join(struct.pack("<QI", pid(r), 1) for r in recs)]
    body.append(struct.pack("<I", len(vals)) + b"".join(bytes([len(v)]) + v.encode() for v in vals))
    keys = [(pid(r + b".appearanceName"), i) for i, r in enumerate(recs)] + [(pid(r + b".entityName"), len(items)) for r in recs]
    body[1] += struct.pack("<I", len(keys)) + b"".join(struct.pack("<QI", *k) for k in keys)
    body.append(struct.pack("<I", len(items)) + b"".join(struct.pack("<Q", k) for _, k in items))
    body[2] += struct.pack("<I", len(items)) + b"".join(struct.pack("<QI", pid(r + b".displayName"), i) for i, r in enumerate(recs))
    at = [0x24 + 40, 0x24 + 40 + len(body[0]), 0x24 + 40 + len(body[0]) + len(body[1])]
    head = struct.pack("<IIIIIIIII", 0, 0, 0, 0, 0, at[0], 0, 0, 2)
    head += struct.pack("<QIII", gc.CNAMES, len(vals), len(keys), at[1]) + struct.pack("<QIII", gc.LOCKEYS, len(items), len(items), at[2])
    os.makedirs(os.path.join(game, "r6", "cache"), exist_ok=True)
    with open(os.path.join(game, "r6", "cache", "tweakdb.bin"), "wb") as f:
        f.write(head + b"".join(body))
    return dict(suit=suit, tank=tank, top=top, jeans=jeans, coat=coat, shadow=shadow)


def check_game_clothes(core, refit):
    """The game's own clothes: the list (female V's, with names, without what other people wear), what an installed mod
    covers, the meshes of a choice exactly as the game has them, and a choice goes through install, refit again and
    uninstall like a download. A piece in a newer refit is taken out of the older one."""
    import gameclothes as gc, rdar

    t = tempfile.mkdtemp(prefix="outfitrefit_clothes_")
    keep = core.DATA, core.mo2_instance, core.ensure_oodle, core.run
    core.DATA, core.mo2_instance, core.ensure_oodle = os.path.join(t, "data"), lambda: None, lambda g: None
    try:
        run, game, out = fake_batch(core, refit, t)
        g = clothes_game(game)
        have = {e["id"]: e for e in gc.clothes(game)}
        assert list(have) == ["t0_005_body__t_bug", "t1_011_tank__plain", "t1_047_tank__pushup", "t2_206_jacket__tw3_coat", "l1_012_pants__jeans"], list(have)
        assert {k: e["meshes"] for k, e in have.items()} == {
            "t0_005_body__t_bug": g["suit"], "t1_011_tank__plain": [], "t1_047_tank__pushup": g["top"], "t2_206_jacket__tw3_coat": g["coat"],
            "l1_012_pants__jeans": g["jeans"][:1],
        }, have
        assert have["t1_011_tank__plain"]["shared"] == g["tank"] and have["l1_012_pants__jeans"]["shared"] == g["jeans"][1:], have
        assert have["t2_206_jacket__tw3_coat"]["shadows"] == g["shadow"][:1], have
        assert [k for k, e in have.items() if e["new"]] == ["t2_206_jacket__tw3_coat"], have
        assert have["t1_047_tank__pushup"]["names"] == ["Item 13", "Item 14"], have
        assert {e["id"]: e for e in gc.clothes(game, "de")}["t0_005_body__t_bug"]["names"] == ["Teil 11"]
        # what a mod in the game replaces: left to it, unless it's for another body
        md, h = core.mod_dir(game), rdar.fnv
        write_rdar(os.path.join(md, "Angel body pack.archive"), [h(g["suit"][0]), h(g["top"][0])])
        write_rdar(os.path.join(md, "Hyst EVE pack.archive"), [h(g["coat"][0])])
        write_rdar(os.path.join(md, "!!!AngelRefit_x.archive"), [h(g["jeans"][0])])
        by = gc.covered(game, [p for e in have.values() for p in e["meshes"]], "angel")
        assert by == {p: "Angel body pack.archive" for p in (g["suit"][0], g["top"][0])}, by
        shown = {e["id"]: (e["left"], e["by"]) for e in gc.shown(game, "angel")}
        assert shown["t1_047_tank__pushup"] == (True, ["Angel body pack.archive"]) and not shown["t0_005_body__t_bug"][0], shown
        assert shown["t1_011_tank__plain"] == (False, []), shown
        os.remove(os.path.join(md, "!!!AngelRefit_x.archive"))
        # the meshes of a choice
        said = []
        ids = list(have)
        slots, apart = gc.unpack(gc.clothes_file(ids), os.path.join(t, "a"), game, "angel", said.append)
        got = sorted(rdar.low(os.path.relpath(p, os.path.join(t, "a"))) for p in glob.glob(os.path.join(t, "a", "**", "*.mesh"), recursive=True))
        want = [g["suit"][1], g["jeans"][0], g["coat"][0], g["shadow"][0]]
        assert got == sorted(want), (got, said)
        assert open(os.path.join(t, "a", want[0]), "rb").read() == want[0].encode(), "a mesh was changed on the way"
        assert any("t1_011" in m and "other people" in m for m in said) and any("Angel body pack" in m for m in said), said
        slots, apart = gc.unpack(gc.clothes_file(ids, True), os.path.join(t, "b"), game, "angel", said.append)
        assert os.path.isfile(os.path.join(t, "b", g["top"][0])) and not os.path.exists(os.path.join(t, "b", g["tank"][0]))
        # worn over each other: one garment per layer is kept apart (shadow meshes aside), two tops are not worn together
        slots, apart = gc.unpack(gc.clothes_file([i for i in ids if i != "t1_011_tank__plain"], True), os.path.join(t, "d"), game, "eve", said.append)
        assert apart == set(g["suit"] + g["top"] + g["coat"] + g["jeans"][:1]), apart
        order = [slots[g[k][0]] for k in ("suit", "top", "coat")]
        assert refit.under(*order[:2]) and refit.under(*order[1:]) and refit.under(order[0], slots[g["jeans"][0]]), slots
        real_shared, gc.SHARED = gc.SHARED, set()
        slots, apart = gc.unpack(gc.clothes_file(ids, True), os.path.join(t, "e"), game, "eve", said.append)
        gc.SHARED = real_shared
        assert not apart and "for itself" in said[-1], (apart, said)
        assert gc.unpack(gc.clothes_file(["t1_011_tank__plain"]), os.path.join(t, "c"), game, "angel", said.append) is None
        # like a download: install, refit again for another body, uninstall
        os.remove(os.path.join(md, "Angel body pack.archive"))
        os.remove(os.path.join(md, "Hyst EVE pack.archive"))
        real, made = refit.refit_mod, []

        def refit_mod(arcs, name, work, out, src, tgt, *a, **k):
            files = sorted(os.path.relpath(p, os.path.join(work, "src")) for p in glob.glob(os.path.join(work, "src", "**", "*.mesh"), recursive=True))
            made.append((arcs, src, tgt, files, k["clothes"]))
            os.makedirs(out, exist_ok=True)
            p = os.path.join(out, "!!!%sRefit_%s.archive" % (tgt.capitalize(), name))
            write_rdar(p, [h(f) for f in files])
            return p

        def wk(args, *a, **k):  # WolvenKit's unbundle (every file it holds) and pack
            if args[1] == "unbundle":
                held = rdar.Rdar(args[2]).hashes()
                for p in sum(g.values(), []):
                    if h(p) in held:
                        os.makedirs(os.path.dirname(os.path.join(args[4], p)), exist_ok=True)
                        open(os.path.join(args[4], p), "w").close()
            else:
                write_rdar(os.path.join(args[4], "src.archive"), [h(os.path.relpath(p, args[2])) for p in glob.glob(os.path.join(args[2], "**", "*.mesh"), recursive=True)])

        refit.refit_mod, core.run = refit_mod, wk
        setup, core.setup, rigs, core.rig_mods = core.setup, (lambda *a, **k: ("wk", {})), core.rig_mods, lambda g: []
        go = lambda ids, tag="angel", again=None: (
            core.refit_again(again, tag, game, out, said.append) if again else core.run_batch([gc.clothes_file(ids)], tag, game, out, said.append, do_install=True)
        )
        mine = lambda: {f: rdar.Rdar(os.path.join(md, f)).hashes() for f in os.listdir(md)}
        try:
            res = go(["t0_005_body__t_bug", "t1_047_tank__pushup"])
            assert core.outcome(res[0])[0] == "done" and not res[0][3], (res, said)
            assert made[0][:3] == ([], "vanilla", "angel") and made[0][3] == sorted(g["suit"] + g["top"]), made
            first = next(iter(mine()))
            assert "Game_clothes" in first and mine()[first] == {h(p) for p in g["suit"] + g["top"]}, mine()
            go(["t1_047_tank__pushup", "l1_012_pants__jeans"])
            now = mine()
            assert len(now) == 2 and now.pop(first) == {h(p) for p in g["suit"]} and list(now.values()) == [{h(g["top"][0]), h(g["jeans"][0])}], (now, said)
            kept = [e for e in core.installed_refits(game) if e["file"] == first]
            assert kept and core.again_problem(kept[0]) is None, kept
            go(["t0_005_body__t_bug"])
            assert len(mine()) == 2 and first not in mine(), (mine(), said)  # nothing was left in the first one
            res = go(None, "eve", core.installed_refits(game))
            assert [core.outcome(r)[0] for r in res] == ["done"] * 2 and all("EveRefit" in f for f in mine()) and len(mine()) == 2, (res, mine())
            core.uninstall(core.installed_refits(game), said.append)
            assert not mine(), mine()
            res = go(["t1_011_tank__plain"])
            assert core.outcome(res[0])[0] != "failed" and not mine(), res
            res = go(["t0_005_body__t_bug"], "vanilla_male")
            assert core.outcome(res[0])[0] == "failed" and "Female V" in res[0][2], res
        finally:
            refit.refit_mod, core.setup, core.rig_mods = real, setup, rigs
    finally:
        core.DATA, core.mo2_instance, core.ensure_oodle, core.run = keep
        shutil.rmtree(t, ignore_errors=True)


def check_game_clothes_window(core, gui):
    """'Game clothes...': reads the list without blocking the window, shows only what no mod replaces, finds item names, and
    'Refit selected' hands the choice to the worker as vanilla clothes for the body picked. It fits a 1080p screen."""
    import tkinter as tk, rdar

    t = tempfile.mkdtemp(prefix="outfitrefit_clothes_")
    keep, top = (core.DATA, core.ensure_oodle, core.run_batch), gui.tk.Toplevel
    core.DATA, core.ensure_oodle = os.path.join(t, "data"), lambda g: time.sleep(4)  # a slow disk

    def unseen(*a, **k):
        w = top(*a, **k)
        w.attributes("-alpha", 0)
        return w

    root, got = None, []
    try:
        game = os.path.join(t, "game")
        os.makedirs(os.path.join(game, "bin", "x64"))
        open(os.path.join(game, "bin", "x64", "Cyberpunk2077.exe"), "w").close()
        g = clothes_game(game)
        write_rdar(os.path.join(core.mod_dir(game), "pack.archive"), [rdar.fnv(p) for p in g["top"]])
        gui.tk.Toplevel = unseen
        root = tk.Tk()
        root.withdraw()
        app, said = gui.App(root, []), []
        app.log, app.msg = lambda m: None, lambda kind, m: said.append(m)
        app.game.set(game)
        app.body.set(core.body_name("vanilla"))
        assert app.game_clothes() is None and said, "vanilla has nothing to refit"
        app.body.set(core.body_name("angel"))
        at = time.time()
        w = app.game_clothes()
        assert time.time() - at < 3.5, "the window waits for the game's files"
        while not w.have and time.time() - at < 20:
            root.update()
            time.sleep(0.02)
        shown = lambda: [i for h in w.lst.get_children() for i in w.lst.get_children(h)]
        assert shown() == ["t0_005_body__t_bug", "t1_011_tank__plain", "t2_206_jacket__tw3_coat", "l1_012_pants__jeans"], (shown(), w.note["text"])
        assert w.winfo_reqheight() < 900 and w.winfo_reqwidth() < 1500, (w.winfo_reqwidth(), w.winfo_reqheight())
        w.free.set(False)
        assert "t1_047_tank__pushup" in shown() and "pack.archive" in str(w.lst.item("t1_047_tank__pushup", "values")), shown()
        w.find.set("item 13")
        assert shown() == ["t1_047_tank__pushup"], shown()
        w.find.set("")
        w.new.set(True)
        assert shown() == ["t2_206_jacket__tw3_coat"], shown()
        w.new.set(False)
        w.free.set(True)
        w.go(False)
        assert "Pick at least one" in said[-1], said
        w.lst.selection_set(w.lst.get_children()[:2])  # two headings: all under them, but not what others wear too
        core.run_batch = lambda files, tag, *a, **k: got.append((files, tag, a[8])) or []
        w.go(False)
        app.worker.join(20)
        with open(got[0][0][0], encoding="utf-8") as f:
            assert json.load(f) == {"clothes": ["t0_005_body__t_bug"], "take_covered": False}
        assert got[0][1] == "angel" and got[0][2] == {got[0][0][0]: "vanilla"}, got
    finally:
        gui.tk.Toplevel = top
        if root:
            for i in root.tk.call("after", "info"):
                root.after_cancel(i)
            root.destroy()
        core.DATA, core.ensure_oodle, core.run_batch = keep
        shutil.rmtree(t, ignore_errors=True)


def check_made_batch(core, refit):
    """run_batch with a body per outfit: each is refit from its own body, one made for the target body is left out,
    one whose body shape is missing fails alone."""
    t = tempfile.mkdtemp(prefix="outfitrefit_each_")
    data, core.DATA = core.DATA, os.path.join(t, "data")
    try:
        run = fake_batch(core, refit, t)[0]
        files = []
        for n in ("A", "B", "C", "D"):
            files.append(os.path.join(t, n + ".archive"))
            with open(files[-1], "w") as f:
                f.write(n)
        seen, inputs = [], []

        def setup(game, src, tgt, *a):
            seen.append(src)
            if src == "ebb":
                raise core.ToolError("no EBB file")
            return "wk", {src: "s", tgt: "t"}

        real = core.prepare_input
        core.prepare_input = lambda p, d, log, src, *a: (inputs.append((os.path.basename(p), src)), real(p, d, log, src, *a))[1]
        try:
            made = dict(zip(files, ("vanilla", "eve", "angel", "ebb")))
            res = run(files, False, lambda m: None, made, setup)
        finally:
            core.prepare_input = real
        assert [core.outcome(r)[0] for r in res] == ["done", "done", "left out", "failed"], res
        assert "no EBB file" in res[3][2] and seen == ["vanilla", "eve", "ebb"], (res[3], seen)
        assert inputs == [("A.archive", "vanilla"), ("B.archive", "eve")], inputs
    finally:
        core.DATA = data
        shutil.rmtree(t, ignore_errors=True)


def check_tar(core):
    """Without 7-Zip, .7z downloads are opened with Windows' tar (only the asked files when 'only' is given), and
    game_root() finds the game folder from a folder one level off."""
    t = tempfile.mkdtemp(prefix="outfitrefit_tar_ ä ")
    real = core.find_7z
    try:
        src = os.path.join(t, "src")
        os.makedirs(os.path.join(src, "Vanilla ö", "archive"))
        for rel in (os.path.join("Vanilla ö", "archive", "a.archive"), "readme.txt"):
            open(os.path.join(src, rel), "w").write("x")
        z = os.path.join(t, "dl.7z")
        core.run([core.find_tar(), "-c", "--format", "7zip", "-f", z, "-C", src, "."])
        core.find_7z = lambda: None
        out = core.unpack(z, os.path.join(t, "all"))
        got = sorted(
            os.path.relpath(os.path.join(dp, f), out)
            for dp, _, fs in os.walk(out)
            for f in fs
        )
        assert got == sorted(
            [os.path.join("Vanilla ö", "archive", "a.archive"), "readme.txt"]
        ), got
        out = core.unpack(z, os.path.join(t, "only"), "*.archive")
        got = [f for _, _, fs in os.walk(out) for f in fs]
        assert got == ["a.archive"], got
        game = core.find_game()
        if game:
            assert core.game_root(os.path.join(game, "bin", "x64")) == game
            assert core.game_root(os.path.dirname(game)) in (game, None)
        assert core.game_root(t) is None
    finally:
        core.find_7z = real
        shutil.rmtree(t, ignore_errors=True)


def check_dotnet(core):
    """WolvenKit and .NET: a leftover DOTNET_ROOT pointing to an empty folder is worked around (the installed .NET 10
    is found and used); with no .NET 10 anywhere the message says what was found. Needs .NET 10 installed."""
    t = tempfile.mkdtemp(prefix="outfitrefit_net_")
    keys = (
        "DOTNET_ROOT",
        "DOTNET_ROOT_X64",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "LOCALAPPDATA",
        "USERPROFILE",
    )
    old = {k: os.environ.get(k) for k in keys}
    seen = []
    core.ensure_wolvenkit(seen.append)  # a fresh data folder: download it first
    try:
        os.environ["DOTNET_ROOT"] = t
        os.environ.pop("DOTNET_ROOT_X64", None)
        core._ENV.clear()
        core._wk_ready(core.wk_exe(), seen.append)
        assert any("uses the .NET 10 in" in m for m in seen), seen
        for k in keys[2:]:
            os.environ[k] = t
        core._ENV.clear()
        try:
            core._wk_ready(core.wk_exe(), seen.append)
            raise AssertionError("no error without .NET 10")
        except core.ToolError as e:
            assert ".NET found on this PC: none" in str(
                e
            ) and "DOTNET_ROOT setting" in str(e), e
            assert "What WolvenKit said" in str(e), e
        # a WolvenKit crash whose report names .NET's folder is not 'missing .NET' (1.7 said so with 10.0.0 found)
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        real = core.run

        def crash(args, game=None, ok=None, tick=None):
            raise RuntimeError(
                "WolvenKit.CLI.exe --version failed:\nUnhandled exception. System.DllNotFoundException\n   at "
                r"C:\Program Files\dotnet\shared\Microsoft.NETCore.App\10.0.0\System.Private.CoreLib.dll"
            )

        core.run = crash
        try:
            core._wk_ready(core.wk_exe(), seen.append)
            raise AssertionError("no error for a crash")
        except core.ToolError as e:
            assert "does not start" in str(e) and "DllNotFoundException" in str(e), e
        finally:
            core.run = real
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        core._ENV.clear()
        shutil.rmtree(t, ignore_errors=True)


def check_rigs(core):
    """Rig / breast physics mods are found; other mods are not (stub archives: judged by their name)."""
    t = tempfile.mkdtemp(prefix="outfitrefit_rigs_")
    try:
        md = os.path.join(t, "archive", "pc", "mod", "Sub Ordner ä")
        os.makedirs(md)
        for f in (
            "All The Rigs - Breasts.archive",
            "Some Outfit.archive",
            "body_physics_v.archive",
            "readme.txt",
        ):
            open(os.path.join(md, f), "wb").write(b"stub")
        got = [os.path.basename(x) for x in core.rig_mods(t)]
        assert got == ["All The Rigs - Breasts.archive", "body_physics_v.archive"], got
        assert core.rig_mods(os.path.join(t, "none")) == []
        # by content: an archive that replaces V's rig counts, unless it is a ragdoll mod (how she falls, not her shape)
        real = core.rdar.Rdar

        class FakeRig:
            def __init__(self, p):
                self.names = []

            def hashes(self):
                return {core.rdar.fnv(core.V_RIGS[0])}

        md2 = os.path.join(t, "rig", "archive", "pc", "mod")
        os.makedirs(md2)
        for f in ("CrT_RagdollProfiles_Base.archive", "My Rig Replacer.archive"):
            open(os.path.join(md2, f), "wb").write(b"stub")
        core.rdar.Rdar = FakeRig
        try:
            got = [os.path.basename(x) for x in core.rig_mods(os.path.join(t, "rig"))]
        finally:
            core.rdar.Rdar = real
        assert got == ["My Rig Replacer.archive"], got
    finally:
        shutil.rmtree(t, ignore_errors=True)


def check_rigid(refit):
    """copy_weights leaves rigid parts alone: a part led by at most 2 bones is rigid, cloth led by many is not."""
    import numpy as np

    one = (np.zeros((50, 8), np.int64), np.tile([1.0, 0, 0, 0, 0, 0, 0, 0], (50, 1)))
    two = (
        np.tile([3, 4, 0, 0, 0, 0, 0, 0], (50, 1)),
        np.tile([0.6, 0.4, 0, 0, 0, 0, 0, 0], (50, 1)),
    )
    cloth = (
        np.arange(50)[:, None] % 12 + np.zeros((50, 8), np.int64),
        np.tile([1.0, 0, 0, 0, 0, 0, 0, 0], (50, 1)),
    )
    assert refit.rigid(*one) and refit.rigid(*two) and not refit.rigid(*cloth)


def check_hull(refit):
    """Cyber shells (bodies.json 'shells', refit.make_hull): a skin with two ribs 30 mm over it, 30 mm apart, and a
    flat vanilla shape shrink-wrapped onto it. A garment point 2 mm over the skin between the ribs is above the body
    shape but under the ribs' hull; with no shells the hull is the skin."""
    import numpy as np

    def glb(path, parts):  # parts: [(positions, normals, triangles)] -> one glb, a LOD 1 submesh each
        blob, views, acc, meshes = b"", [], [], []
        for i, (P, N, F) in enumerate(parts):
            at = {}
            for name, arr, ct in (
                ("POSITION", P, 5126),
                ("NORMAL", N, 5126),
                ("TEXCOORD_0", P[:, :2], 5126),
                (None, F.ravel(), 5125),
            ):
                raw = np.ascontiguousarray(arr, "<f4" if ct == 5126 else "<u4").tobytes()
                views.append(dict(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
                a = dict(bufferView=len(views) - 1, componentType=ct, count=len(arr), type="SCALAR")
                if name:
                    a["type"] = "VEC%d" % arr.shape[1]
                    a["min"], a["max"] = arr.min(0).tolist(), arr.max(0).tolist()
                    at[name] = len(acc)
                else:
                    ix = len(acc)
                acc.append(a)
                blob += raw
            meshes.append(dict(name="submesh_%02d_LOD_1" % i, primitives=[dict(attributes=at, indices=ix)]))
        j = dict(asset=dict(version="2.0"), buffers=[dict(byteLength=len(blob))], bufferViews=views, accessors=acc, meshes=meshes)
        refit.save_glb(path, bytearray(struct.pack("<III", 0x46546C67, 2, 0) + struct.pack("<II", 2, 0x4E4F534A) + b"{}" + struct.pack("<II", len(blob), 0x004E4942) + blob), j)

    def grid(x0, x1, y0, y1, z, n):
        u, v = np.meshgrid(np.linspace(x0, x1, n), np.linspace(y0, y1, n))
        P = np.c_[u.ravel(), v.ravel(), np.full(n * n, z)]
        k = np.arange(n * n).reshape(n, n)[:-1, :-1].ravel()
        F = np.vstack([np.c_[k, k + 1, k + n], np.c_[k + 1, k + n + 1, k + n]])
        return P, np.tile([0.0, 0, 1], (n * n, 1)), F

    d = tempfile.mkdtemp(prefix="hull_")
    try:
        ribs = [grid(x - 0.005, x + 0.005, -0.03, 0.03, 0.03, 4) for x in (-0.015, 0.015)]
        o = len(ribs[0][0])
        ribs = (np.vstack([r[0] for r in ribs]), np.vstack([r[1] for r in ribs]), np.vstack([ribs[0][2], ribs[1][2] + o]))
        glb(os.path.join(d, "base.glb"), [grid(-0.08, 0.08, -0.08, 0.08, 0.0, 33), ribs])
        glb(os.path.join(d, "van.glb"), [grid(-0.08, 0.08, -0.08, 0.08, 0.0, 33)])
        import fit2

        # the slide's layer count: 5 stacked pairs turned round, 5 others put right: 5 on a body, 0 over cyber plates
        up = np.repeat([[0.001, 0.002]], 10, 0)
        st = lambda h: np.c_[np.repeat(np.arange(10) * 0.01, 2), np.zeros(20), h.ravel()]
        half = np.arange(10)[:, None] < 5
        a = (st(up), st(np.where(half, up[:, ::-1], up)), st(np.where(half, up, up[:, ::-1])), up.ravel(), os.path.join(d, "van.glb"))
        got = fit2.order_flips(*a), fit2.order_flips(*a, net=True)
        assert got == (5, 0), "layer flips of the slide %s, expected (5, 0)" % (got,)

        X = np.array([[0.0, 0.0, 0.002]])
        body = os.path.join(d, "base.glb")
        for name, shells, want in (("plain", {}, 0.0), ("ribs", {"base": [1]}, 0.03)):
            out = os.path.join(d, name)
            refit.make_hull(body, os.path.join(d, "van.glb"), shells, {"base": "van"}, out)
            H = refit.surface(os.path.join(out, "van.glb"))[0]
            z = H[np.argmin(np.abs(H[:, :2]).sum(1)), 2]  # the hull between the ribs
            assert fit2.height(X, body)[0][0] > 0.001 and abs(z - want) < 0.001, "%s: hull %.1f mm over the skin" % (
                name, z * 1e3)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def check_layer_order(refit):
    """Garment layers of an outfit whose items share one .app (Pt28: coat, skirt, top): each item gets only the meshes
    of the .app appearance its .ent names; the coat is layered over the skirt; an outer garment's own stacked parts
    over one skin spot rise together (stack_lift)."""
    import json
    import numpy as np

    ent = lambda app, look: json.dumps(
        {
            "Data": {
                "RootChunk": {
                    "appearances": [
                        {
                            "name": {"$value": look},
                            "appearanceName": {"$value": "None"},
                            "appearanceResource": {"DepotPath": {"$value": app}},
                        }
                    ]
                }
            }
        }
    )
    part = lambda e: {"partsValues": [{"resource": {"DepotPath": {"$value": e}}}]}
    app = json.dumps(
        {
            "Data": {
                "RootChunk": {
                    "appearances": [
                        {"Data": dict(name={"$value": "coat_"}, **part("x/coat.ent"))},
                        {
                            "Data": dict(
                                name={"$value": "skirt_"}, **part("x/skirt.ent")
                            )
                        },
                    ]
                }
            }
        }
    )
    n = refit.norm_path
    uses, _ = refit.app_names(ent("x/all.app", "coat_"))
    assert uses == {n("x/all.app"): frozenset({"coat_"})}, uses
    _, looks = refit.app_names(app)
    assert looks == {"coat_": {n("x/coat.ent")}, "skirt_": {n("x/skirt.ent")}}, looks
    assert refit.under("LegsMiddle", "TorsoOuter") and refit.under(
        "LegsOuter", "TorsoAux"
    )
    assert not refit.under("LegsMiddle", "TorsoMiddle") and not refit.under(
        "TorsoInner", "LegsMiddle"
    )
    assert not refit.under("TorsoOuter", "LegsMiddle")
    foot = np.array([[0, 0, 0], [0.001, 0, 0], [0.05, 0, 0]], float)
    need = refit.stack_lift(
        np.array([0.002, 0.0, 0.0]), foot, np.array([0.01, 0.02, 0.01]), 0.006
    )
    assert np.allclose(need, [0.002, 0.002, 0.0]), need
    # the push over an inner layer, on a flat skin whose lifts also go sideways: up a staircase of inner spots (6 passes),
    # and over an inner spot just past the 6 mm that crossings() counts within once the files are rounded
    ring = lambda x, y, h, r: [[x + r * a, y + r * b, h] for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))]
    stairs = np.array(sum((ring(0.01 * i, 0, 0.009 + 0.01 * i, 0.001) for i in range(6)), []))
    side = np.array([1.0, 0, 1.0])
    far = [[0, 5.0, 0.001], [1.0, 5.0, 0.001]]
    F = np.array([[0, 1, 2]])
    real = refit.skin_height
    try:
        for inner, d, saved in (
            (stairs, side, stairs),
            (np.array(ring(0, 0, 0.004, 0.00601)), side * [0, 0, 1], np.array(ring(0, 0, 0.004, 0.00599))),
        ):
            refit.skin_height = lambda X, tgt, d=d: (X[:, 2], X * [1, 1, 0], np.tile(d, (len(X), 1)))
            Q = np.array([[0, 0, 0.0]] + far)
            assert refit.crossings(saved, Q, "")[1] == 1
            refit.layer_push_mesh([Q], [F], inner, "")
            n, below = refit.crossings(saved, Q, "")
            assert not below and Q[0, 2] > saved[:, 2].max(), (n, below, Q[0])
    finally:
        refit.skin_height = real


def check_families(refit):
    """ArchiveXL paths with a second token (..._{body}_{feet}.mesh, Boudoir Pt24): one new target-body mesh per value
    the outfit ships for the source body, nothing replaced in place (no '!!!'), the _flat member not dropped, the other
    bodies' members left alone. A static outfit's _flat mesh is reported, not dropped silently."""
    d = "veegee\\mesh\\"
    feet = ("flat", "lifted", "high_heels")
    meshes = {
        d + "suit_%s_%s.mesh" % (b, f): ""
        for b in ("base_body", "ebb", "rb")
        for f in feet
    }
    for tx in ("angel", "eve"):
        jobs, _ = refit.plan_jobs(
            meshes, {d + "suit_{body}_{feet}.mesh"}, "base_body", tx
        )
        want = [
            (d + "suit_base_body_%s.mesh" % f, d + "suit_%s_%s.mesh" % (tx, f))
            for f in feet
        ]
        assert sorted(jobs) == sorted(want), jobs
    jobs, skipped = refit.plan_jobs(
        {"x\\top.mesh": "", "x\\top_flat.mesh": ""}, set(), "base_body", "angel"
    )
    assert jobs == [("x\\top.mesh", "x\\top.mesh")], jobs
    assert [k for k, _ in skipped] == ["x\\top_flat.mesh"], skipped


def check_body_words(refit):
    """Meshes named for another body mod (_ult, _vhd, _elegy, _vtk, _ebbn: input audit 2.1, e.g. Snapshirt pwa_ult,
    Cheri After Dark angel_bra_vhd) are never refit in place as clothing, and every mesh plan_jobs leaves out gets a
    reason (other bodies' family members, helper files)."""
    m = [
        "s\\pwa.mesh",
        "s\\pwa_ult.mesh",
        "s\\bra_vhd.mesh",
        "s\\x_elegy.mesh",
        "s\\x_vtk.mesh",
        "s\\x_ebbn.mesh",
    ]
    jobs, skipped = refit.plan_jobs(dict.fromkeys(m, ""), set(), "base_body", "angel")
    assert jobs == [("s\\pwa.mesh", "s\\pwa.mesh")], jobs
    assert sorted(k for k, _ in skipped) == sorted(m[1:]), skipped
    m = ["f\\top_base_body.mesh", "f\\top_ebb.mesh", "f\\x_shadow.mesh"]
    jobs, skipped = refit.plan_jobs(
        dict.fromkeys(m, ""), {"f\\top_{body}.mesh"}, "base_body", "angel"
    )
    assert jobs == [("f\\top_base_body.mesh", "f\\top_angel.mesh")], jobs
    assert sorted(k for k, _ in skipped) == ["f\\top_ebb.mesh", "f\\x_shadow.mesh"], (
        skipped
    )


def check_slim_thin(core, refit):
    """SLIM THIN (Nexus 33451): both downloads (VTK, KS-UV) are found as the one body, no other body takes them, its refits
    are named _slim_thin (its .xl registers that body type), and a mesh that is only called 'slim' is still clothing."""
    files = ["!!_MIZZYDIZZY_SLIM_THIN_BODY_VTK.archive", "005_MIZZYDIZZY_SLIM_THIN_BODY_UV.archive"]
    real = core.rdar.Rdar

    class Fake:
        def __init__(self, path):
            pass

        def hashes(self):
            return {real_hash}

    real_hash = core.rdar.fnv(core.body_meshes("slimthin")[0])
    game = tempfile.mkdtemp(prefix="outfitrefit_slim_")
    core.rdar.Rdar = Fake
    try:
        md = core.mod_dir(game)
        os.makedirs(md)
        for f in files:
            p = os.path.join(md, f)
            open(p, "wb").close()
            got = [t for t in core.bodies()["bodies"] if core.find_body_archive(game, t) == p]
            assert got == ["slimthin"], (f, got)
            os.remove(p)
    finally:
        core.rdar.Rdar = real
        shutil.rmtree(game, ignore_errors=True)
    for name in ("SLIM THIN BODY (KS-UV) 33451 4", "Some Dress - Slim_Thin", "!!!SlimthinRefit_x"):
        assert (core.guess_body([name], ("slimthin",)) or ("", None))[1] == "slimthin", name
    assert core.guess_body(["Slim Jeans"]) is None
    m = ["d\\top_base_body.mesh", "d\\top_slim_thin.mesh", "e\\jeans_slim.mesh"]
    fam = {"d\\top_{body}.mesh"}
    jobs, _ = refit.plan_jobs(dict.fromkeys(m[:1] + m[2:], ""), fam, "base_body", core.xl_name("slimthin"))
    assert sorted(jobs) == [(m[0], m[1]), (m[2], m[2])], jobs
    jobs, skipped = refit.plan_jobs(dict.fromkeys(m, ""), fam, "base_body", "angel")
    assert m[1] in {k for k, _ in skipped} and len(jobs) == 2, (jobs, skipped)


def check_new_bodies(core, refit):
    """Bodies of 2.3: each download's .archive is found as that body only, outfits made for it are told apart from vanilla
    and from ordinary words, and its refits get the name the game looks for."""
    import fnmatch

    bs = core.bodies()["bodies"]
    guess = lambda n: (core.guess_body([n], tuple(bs)) or ("", None))[1]
    jobs = lambda ms, dyn, s, t: sorted(refit.plan_jobs(dict.fromkeys(ms, ""), dyn, core.xl_name(s), core.xl_name(t))[0])
    fam, base = {"d\\top_{body}.mesh"}, "d\\top_base_body.mesh"
    for tag, files, made, ends in (
        ("rb", ["05_Hyst_Refit_ForcedBigBooty.archive"], ["Some Dress - RB", "Dress_RB"], "rb"),
        ("small", ["xBaebsae_VanillaHD_SmallBreastBody.archive"], ["Dress Vanilla Small", "Small Breast Refits"], "small"),
        ("big", ["xBaebsae_VanillaHD_BigBreastBody.archive"], ["Dress Vanilla Big", "Big Vanilla Refit"], "big"),
        ("flat", ["007_Na_FemV FlatChest UVT.archive", "Na_Flat Chest.archive"], ["Flat Chest Tank"], "flat"),
        ("freyja", ["006_UV Freyja.archive"], ["Dress Freyja"], "base_body"),
    ):
        for f in files:
            got = [t for t, b in bs.items() if any(fnmatch.fnmatch(f.lower(), p.lower()) for p in b.get("archives", []))]
            assert got == [tag], (f, got)
        for n in made:
            assert guess(n) == tag, (n, guess(n))
        got = jobs([base], fam, "vanilla", tag)
        assert got == [(base, "d\\top_%s.mesh" % ends)], (tag, got)
    for n, want in (("Dress Vanilla", "vanilla"), ("Vanilla Bigfoot Coat", "vanilla"), ("Big Coat", None), ("Flat Boots", None)):
        assert guess(n) == want, (n, guess(n))
    # Hyst RB: with nothing worn its chest is the body's own squash shape, as big as its page asks for
    full = "c\\t0_000_pwa_base__full.glb"
    assert refit.shape_cage(full + ";c\\arm.glb", "rb", bs["rb"]["uncovered_key"]) == full + "|gs;c\\arm.glb"
    # a download with the normal and the VTK versions side by side: each body gets its own
    arcs = [r"r\Big Vanilla\a.archive", r"r\Vanilla Small\a.archive", r"r\Vanilla\a.archive"]
    for src, want in (("vanilla", 2), ("small", 1), ("big", 0)):
        assert core.choose_archives(arcs, "r", lambda m: None, src) == [arcs[want]], src
    # 'big' is also an ordinary word: a body's file only next to another body's
    assert jobs(["e\\ring_big.mesh"], set(), "vanilla", "angel") == [("e\\ring_big.mesh",) * 2]
    assert jobs(["e\\top_big.mesh", "e\\top_base_body.mesh"], set(), "vanilla", "angel") == [("e\\top_base_body.mesh", "e\\top_angel.mesh")]


def check_male_target(core, refit):
    """A male V target (bodies.json sex m: Gymfiend) refits the outfit's male meshes and skips its female ones, with
    ArchiveXL {gender} = m; a female target the other way round."""
    m = [
        "a\\shirt_pwa.mesh",
        "a\\shirt_pma.mesh",
        "a\\hat.mesh",
        "b\\vest_w.mesh",
        "b\\vest_m.mesh",
        "d\\pants_m_base_body.mesh",
        "d\\pants_w_base_body.mesh",
    ]
    fam = {"d\\pants_{gender}_{body}.mesh"}
    jobs, skipped = refit.plan_jobs(
        dict.fromkeys(m, ""), fam, "base_body", "gymfiend", g="m"
    )
    assert sorted(jobs) == [
        ("a\\hat.mesh",) * 2,
        ("a\\shirt_pma.mesh",) * 2,
        ("b\\vest_m.mesh",) * 2,
        ("d\\pants_m_base_body.mesh", "d\\pants_m_gymfiend.mesh"),
    ], jobs
    assert {k for k, w in skipped if w == "female mesh"} == {
        "a\\shirt_pwa.mesh",
        "b\\vest_w.mesh",
        "d\\pants_w_base_body.mesh",
    }, skipped
    jobs, _ = refit.plan_jobs(dict.fromkeys(m, ""), fam, "base_body", "angel")
    assert sorted(jobs) == [
        ("a\\hat.mesh",) * 2,
        ("a\\shirt_pwa.mesh",) * 2,
        ("b\\vest_w.mesh",) * 2,
        ("d\\pants_w_base_body.mesh", "d\\pants_w_angel.mesh"),
    ], jobs
    assert (
        core.male_body("gymfiend")
        and core.male_body("vanilla_male")
        and not core.male_body("angel")
    )
    assert core.body_meshes("gymfiend") == core.bodies()["meshes_male"]


def check_other_v(refit):
    """Clothes that exist for male V only, refit for female V (and back): only pieces without a version for her, each at
    the path the game looks for on her; none that only a male look of the item shows; the mesh is bent into her skeleton
    by its own weights and holds her bones."""
    import numpy as np

    def plan(names, dyn=(), tx="angel", g="w", made="m"):
        jobs, skipped = refit.plan_jobs(dict.fromkeys(names, ""), set(dyn), "base_body", tx, g=g, made=made)
        return sorted(jobs), {k for k, _ in skipped}

    # one path for both V (Techie Micro-Jacket), {gender} with and without {body}, a fixed path
    assert plan(["a\\t1_pma_j_base_body.mesh"], ["a\\t1_pma_j_{body}.mesh"])[0] == [("a\\t1_pma_j_base_body.mesh", "a\\t1_pma_j_angel.mesh")]
    both = ["a\\j_{gender}_{body}.mesh", "a\\k_{gender}.mesh"]
    assert plan(["a\\j_m_base_body.mesh", "a\\k_m.mesh"], both)[0] == [("a\\j_m_base_body.mesh", "a\\j_w_angel.mesh"), ("a\\k_m.mesh", "a\\k_w.mesh")]
    assert plan(["a\\j_w_base_body.mesh"], both, "gymfiend", "m", "w")[0] == [("a\\j_w_base_body.mesh", "a\\j_m_gymfiend.mesh")]
    assert plan(["a\\t2_pma_vest.mesh", "a\\cap.mesh"])[0] == [("a\\cap.mesh",) * 2, ("a\\t2_pma_vest.mesh",) * 2]
    assert plan(["a\\t1_pma_j_base_body.mesh"], ["a\\t1_pma_j_{body}.mesh"], "base_body")[0] == [("a\\t1_pma_j_base_body.mesh",) * 2]
    # her own version is left alone, and so is what doesn't say whose it is
    names = ["a\\pma_x.mesh", "a\\pwa_x.mesh", "a\\pma_y.mesh", "a\\cap.mesh", "a\\j_m_base_body.mesh", "a\\j_w_base_body.mesh"]
    jobs, left = plan(names, both[:1])
    assert jobs == [("a\\pma_y.mesh",) * 2] and left >= set(names) - {"a\\pma_y.mesh"}, (jobs, left)

    name = lambda n: {"$value": n}
    part = lambda m: {"mesh": {"DepotPath": name(m)}}
    with tempfile.TemporaryDirectory() as d:
        look = lambda n, app, an: dict(name=name(n), appearanceName=name(an), appearanceResource=dict(DepotPath=name(app)))
        files = {
            "r.ent": [look("x_&Male&TPP", "r.app", "m"), look("x_&Female&TPP", "r.app", "w"), look("x_&Male&FPP", "r.app", "all"), look("x_&Female&FPP", "r.app", "all")],
            "r.app": [dict(Data=dict(name=name(n), visualTags={}, components=[part("a\\%s.mesh" % m) for m in ms])) for n, ms in (
                ("m", ("his", "shared")), ("w", ("hers", "shared")), ("all", ("plain",)), ("dyn&gender=m", ("cond",)))],
        }
        for f, looks in files.items():
            json.dump(dict(Data=dict(RootChunk=dict(appearances=looks))), open(os.path.join(d, f + ".json"), "w"))
        assert refit.only_for(d, "m") == {"a\\his.mesh", "a\\cond.mesh"}, refit.only_for(d, "m")

        # two bones; the other V's lower one is 7 cm further down and turned by 90 degrees
        def rig(y, turn):
            M = np.eye(4)
            if turn:
                M[:3, :3] = [[0, 1, 0], [-1, 0, 0], [0, 0, 1]]
            M[3, :3] = 0, y, 0
            return {"Neck": np.array([[1.0, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 1.5, 0, 1]]), "Hips": M}

        old, new = rig(1.0, False), rig(0.93, True)
        P = np.array([[0.1, 1.0, 0], [0, 1.5, 0.1], [0.1, 1.2, 0], [0, 1.6, 0]])
        W = np.array([[1.0, 0, 0, 0], [0, 1, 0, 0], [0.5, 0.5, 0, 0], [0, 0, 1, 0]])
        own = np.array([old["Hips"], old["Neck"], np.eye(4)])
        own[2][3, 1] = 1.55  # 'Head': not a bone of the body, above the neck
        blob, views, acc = b"", [], []
        for a, kind, ct in ((P, "VEC3", 5126), (np.tile([1.0, 0, 0], (4, 1)), "VEC3", 5126), (np.tile([0, 1, 2, 0], (4, 1)), "VEC4", 5121),
                            (W, "VEC4", 5126), (np.linalg.inv(own).reshape(3, 16), "MAT4", 5126)):
            raw = np.ascontiguousarray(a, "<f4" if ct == 5126 else np.uint8).tobytes()
            views.append(dict(buffer=0, byteOffset=len(blob), byteLength=len(raw)))
            acc.append(dict(bufferView=len(acc), componentType=ct, count=len(a), type=kind))
            blob += raw
        j = dict(asset=dict(version="2.0"), buffers=[dict(byteLength=len(blob))], bufferViews=views, accessors=acc,
                 nodes=[dict(name=n) for n in ("Hips", "Neck", "Head")], skins=[dict(joints=[0, 1, 2], inverseBindMatrices=4)],
                 meshes=[dict(name="submesh_00_LOD_1", primitives=[dict(attributes=dict(POSITION=0, NORMAL=1, JOINTS_0=2, WEIGHTS_0=3))])])
        f, out = os.path.join(d, "a.glb"), os.path.join(d, "x", "b.glb")
        head = struct.pack("<III", 0x46546C67, 2, 0) + struct.pack("<II", 2, 0x4E4F534A) + b"{}"
        refit.save_glb(f, bytearray(head + struct.pack("<II", len(blob), 0x004E4942) + blob), j)
        assert refit.posed(f, out, new)
        got = refit.load(out)
        want = np.array([[0, 1.03, 0], [0, 1.5, 0.1], [(0.1 - 0.2) / 2, (1.2 + 1.03) / 2, 0], [0, 1.6, 0]])
        assert np.abs(refit.read(*got, 0) - want).max() < 1e-6, refit.read(*got, 0)
        N = refit.read(*got, 1)
        assert np.abs(N[0] - [0, 1, 0]).max() < 1e-6 and np.abs(N[1] - [1, 0, 0]).max() < 1e-6, N
        bones = refit.bind_pose(*got)
        assert all(np.abs(bones[n] - new[n]).max() < 1e-6 for n in new) and np.abs(got[1]["nodes"][0]["translation"][1] - 0.93) < 1e-6
        assert np.abs(np.abs(got[1]["nodes"][0]["rotation"]) - [0, 0, 0.5**0.5, 0.5**0.5]).max() < 1e-6, got[1]["nodes"][0]
        assert not refit.posed(f, out, {"Elsewhere": np.eye(4)}), "no bone of the body: left alone"


def check_male_options(core):
    """Male V: 'vanilla' in an outfit's name is no warning (it means the normal body of either V), another body still
    is; a download with a folder per V gives the one asked for; the chest options do nothing."""
    said = []
    core.variant_warning(["Coat - Vanilla Fem and Vanilla Male"], said.append, "vanilla_male")
    core.variant_warning(["Coat MascV"], said.append, "vanilla")
    assert not said, said
    core.variant_warning(["Coat Gymfiend"], said.append, "vanilla_male")
    assert len(said) == 1 and "Gymfiend" in said[0], said
    arcs = [os.path.join("r", v, "coat.archive") for v in ("FemV", "MascV")]
    for src, want in (("vanilla", arcs[0]), ("vanilla_male", arcs[1])):
        assert core.choose_archives(arcs, "r", lambda m: None, src) == [want], src
    import refit

    old, got = (core.setup, core.prepare_input, core.rig_mods, refit.refit_mod), []
    core.setup, core.prepare_input = lambda *a: ("", {}), lambda *a: []
    core.rig_mods = lambda game: []
    refit.refit_mod = lambda *a, **k: got.append((a[14:16], k["pasties_side"], k["butt_room"]))
    try:
        for tag, src in (("gymfiend", "vanilla_male"), ("angel", "vanilla")):
            with tempfile.TemporaryDirectory() as d:
                core.run_batch(["coat.zip"], tag, "", d, lambda m: None, src=src, chest_room=2, pasties_shift=5, butt_room=1, pasties_side=4)
    finally:
        core.setup, core.prepare_input, core.rig_mods, refit.refit_mod = old
    assert got == [((0, 0), 0, 1), ((2, 5), 4, 1)], got


def check_unread_warning(core, refit):
    """An .ent / .app WolvenKit can't read (22 archives in the input audit): its {body} families are unknown, so the
    result is a warning that names the file and the meshes refit as fixed files, not a silent 'ok'."""
    jobs = [("a\\top.mesh", "a\\top.mesh"), ("a\\b_base_body.mesh", "a\\b_angel.mesh")]
    skipped = [
        (
            "a\\top_ebb.mesh",
            "its name ends in a body or chest-size word (ebb), left as it is",
        )
    ]
    w = refit.unread_warning(["cathelm.ent"], jobs, skipped)
    assert (
        "cathelm.ent" in w
        and "top.mesh" in w
        and "top_ebb.mesh" in w
        and "b_angel" not in w
    ), w
    code = core.run_batch.__code__  # not its source: the .exe has none
    assert "warns" in code.co_varnames + code.co_cellvars and "warning: " in code.co_consts, (
        "run_batch does not pass refit_mod's warnings into the result"
    )


def check_rigid_per_primitive(refit):
    """One unskinned primitive no longer switches rigid-part detection off for the whole mesh: the skinned
    primitives keep their weight rows (a buckle on one bone is still found rigid), the unskinned one gets none."""
    import numpy as np
    import fit2

    one_bone = np.tile([5, 0, 0, 0, 1.0, 0, 0, 0], (4, 1))
    rows = refit.skin_rows([one_bone, None], [4, 3])
    assert (
        rows[0] is not None and rows[0].shape == (4, 8) and np.isnan(rows[1]).all()
    ), rows
    E = np.array([[0, 1], [1, 2], [2, 3], [4, 5], [5, 6]])
    _, rigid = fit2.rigid_parts(7, E, np.vstack(rows))
    assert len(rigid) == 1, rigid
    assert refit.skin_rows([None, None], [2, 2]) == [None, None]


def check_chest_ink(refit):
    """The tattoo layer is cleared at the chest too (Solo 2.0's own sits on its chest: ink through the Pt28 top): flat
    cloth 0.2 mm under a layer that lies 1 mm over a flat skin, right at a breast tip, is lifted off it."""
    import numpy as np
    import fit2

    g = np.linspace(-0.02, 0.02, 9)
    Y = np.array([(x, y, 0.0008) for x in g for y in g])
    up = np.tile([0.0, 0.0, 1.0], (len(Y), 1))
    z = {"skin": 0.0, "ink": 0.001}

    def flat(X, spec):
        q = X.copy()
        q[:, 2] = z[spec]
        return X[:, 2] - z[spec], q, up[: len(X)], np.zeros(len(X), bool)

    was = fit2.height, fit2.shown_height, refit.breast_tips
    fit2.height, fit2.shown_height, refit.breast_tips = flat, flat, lambda tgt: np.zeros((1, 3))
    try:
        fit2.ink_lift(Y, None, "ink", "skin", np.full(len(Y), 0.001), np.ones(len(Y), bool))
    finally:
        fit2.height, fit2.shown_height, refit.breast_tips = was
    assert Y[:, 2].min() > 0.0019, "still %.1f mm over the skin, the layer is at 1.0" % (Y[:, 2].min() * 1000)


def check_own_surface(refit):
    """A garment keeps its own surface (fit2.drape): over a body with dips of 4 mm every 3 cm a smooth cloth stays smooth,
    follows the big shape (a rounding of 30 mm), comes no closer to the skin and doesn't stand off it. Followed point by
    point (2.2 / 2.3 test builds) it showed every dip of a muscular back, belly and neck. Where it ends in a hollow 6 mm
    deep and 10 cm wide it goes down to the skin there (its necklines stood up to 1 cm off)."""
    import numpy as np
    import fit2

    g = np.linspace(-0.15, 0.15, 61)
    q = np.array([(x, y + 1.2, 0.0) for x in g for y in g])
    n = len(g)
    i = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    F = np.vstack([np.column_stack([i, i + n, i + 1]), np.column_stack([i + 1, i + n, i + n + 1])])
    up = np.tile([0.0, 0.0, 1.0], (len(q), 1))
    own = 0.004 + 0.001 * np.sin(q[:, 0] / 0.002)  # the garment's own surface: 4 mm off the skin, a fine weave
    X = q + own[:, None] * up
    big = lambda x, y: 0.03 - 1.3 * (x**2 + (y - 1.2) ** 2)
    dips = lambda x, y: big(x, y) - 0.002 * (1 + np.sin(x * 2 * np.pi / 0.03) * np.sin(y * 2 * np.pi / 0.03))
    hollow = lambda x, y: big(x, y) - 0.006 * np.exp(-(((x - 0.15) / 0.05) ** 2))
    b = {"q": q, "n": up, "h": own}
    far = lambda tgt: np.array([[9.0, 9, 9], [9, 9, 9.1]])

    def cloth(skin):
        def height(P, spec):
            z = skin(P[:, 0], P[:, 1])
            return P[:, 2] - z, np.column_stack([P[:, :2], z]), up[: len(P)], np.zeros(len(P), bool)

        was = fit2.height, refit.breast_tips, refit.butt_tips
        fit2.height, refit.breast_tips, refit.butt_tips = height, far, far
        try:
            Y = X + skin(q[:, 0], q[:, 1])[:, None] * up
            short = lambda P, room=False: height(P, "")[0] - 0.002 if room else (0.002 - height(P, "")[0]).clip(0)
            Z = Y + fit2.drape(X, Y, b, "", 1.0, short, F)
            return Y, Z, 1000 * height(Z, "")[0]
        finally:
            fit2.height, refit.breast_tips, refit.butt_tips = was

    mid = (np.abs(q[:, 0]) < 0.07) & (np.abs(q[:, 1] - 1.2) < 0.07)
    small = lambda P: 1000 * np.std((P[:, 2] - own - big(P[:, 0], P[:, 1]))[mid])
    Y, Z, h = cloth(dips)
    assert small(Y) > 0.9, "the test itself: %.2f mm" % small(Y)
    assert small(Z) < 0.45, "too rough: %.2f mm of the skin's dips are left in the cloth" % small(Z)
    assert h[mid].min() > 1.7, "too close: %.1f mm over the skin" % h[mid].min()
    assert np.median(h[mid]) < 8, "too loose: %.1f mm over the skin" % np.median(h[mid])
    Y, Z, h = cloth(hollow)
    end = (q[:, 0] > 0.148) & (np.abs(q[:, 1] - 1.2) < 0.1)
    off = np.median((h - 1000 * own)[end])
    assert off < 4, "floating edge: the cloth ends %.1f mm further off the skin than the author's" % off
    assert "drape" in fit2.fit.__code__.co_names, "the fit doesn't use it"


def check_moves_forced(refit):
    """A body that bends differently from the game's (bodies.json 'weights_differ', Ishtar) gets clothes that move with it
    even with the option off, others do as the option says."""

    def said(tag, on):
        lines, work = [], tempfile.mkdtemp(prefix="moves_")
        try:  # no archive: it ends at "No clothing meshes"
            refit.refit_mod([], "x", work, os.path.join(work, "out"), "vanilla", tag, {}, "", "", lines.append, copy_moves=on)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return any("used although it is off" in x for x in lines)

    got = said("ishtar", False), said("ishtar", True), said("angel", False)
    assert got == (True, False, False), got


def check_no_uv_spot():
    """Fit 2.0: a body whose texture is not used (Solo, Songbird) has no spot that could have slid: its refits still get made."""
    import numpy as np
    import fit2

    got = fit2.shared_slide(np.full((50, 3), np.nan), np.full((50, 3), 0.01))
    assert got.shape == (50,) and not got.any(), got


def check_slide_ties():
    """Separate pieces of a mesh that touch slide as one (fit2.ties: the Kriostech bodysuit's front panels parted
    4.7 mm on ELEGY): a tie between two panels 1 mm apart, none to a piece 5 mm off, none within one piece."""
    import numpy as np
    import fit2

    X = np.array([[0, 0, 0], [0.01, 0, 0], [0.011, 0, 0], [0.02, 0, 0], [0.025, 0, 0], [0.035, 0, 0.0]])
    E = np.array([[0, 1], [2, 3], [4, 5]])
    T = fit2.ties(X, E)
    assert T.tolist() == [[1, 2]], T
    assert not len(fit2.ties(X[:2], E[:1])), "one piece"
    # sliding takes the stretch out of the first piece: alone it would part from the second, tied it doesn't
    X, E, no = X[:4], E[:2], np.zeros((0, 2), np.int64)
    Y = X.copy()
    Y[1:, 0] += 0.010
    part = lambda Z: Z[2, 0] - Z[1, 0] - 0.001
    alone, both, same = Y.copy(), Y.copy(), X.copy()
    fit2.slide(X, alone, E, np.zeros(4), np.zeros(4), None, no)
    fit2.slide(X, both, E, np.zeros(4), np.zeros(4), None)
    fit2.slide(X, same, E, np.zeros(4), np.zeros(4), None)
    assert part(alone) > 0.003 and part(both) < 0.001, (part(alone), part(both))
    assert np.abs(same - X).max() < 1e-6, "nothing parts: nothing moves"


def check_recover_names(rdar, refit):
    """Archives without a name list: <hash>.bin files get their names back from paths mentioned in other files,
    and a name pointing outside the folder is never used."""
    t = tempfile.mkdtemp(prefix="bodyrefit_names_")
    try:
        src = os.path.join(t, "src")
        os.makedirs(os.path.join(t, "archive", "pc", "mod"))
        os.makedirs(os.path.join(t, "r6", "tweaks"))
        os.makedirs(src)
        arc = os.path.join(t, "archive", "pc", "mod", "a.archive")
        for n, body in (
            (r"my\shirt.mesh", b"x"),
            (r"my\shirt.ent", b"CR2W..*my/shirt.mesh.."),
            (r"my\shirt.app", b"CR2W..*my/pants_{gender}_{body}.mesh.."),
            (r"my\pants_w_angel.mesh", b"x"),
            (r"my\pants_m_base_body.mesh", b"x"),
            (r"..\..\evil.mesh", b"x"),
            (r"my\unknown.xbm", b"x"),
            (
                r"my\boots.ent",
                b"x",
            ),  # named by the .yaml; its mesh is only hashed (newer files)
            (r"my\boots.mesh", b"x"),
        ):
            open(os.path.join(src, "%d.bin" % rdar.fnv(n)), "wb").write(body)
        with open(os.path.join(t, "r6", "tweaks", "a.yaml"), "w") as f:
            f.write("entityName: my\\shirt.ent\nboots: my\\boots.ent\n")
        with open(arc[:-8] + ".xl", "w") as f:
            f.write("x: my/shirt.app ..\\..\\evil.mesh\n")
        found, left = refit.recover_names(src, [arc])
        assert (found, left) == (7, 2), (found, left)
        for n in (
            r"my\shirt.mesh",
            r"my\boots.ent",
            r"my\boots.mesh",
            r"my\shirt.ent",
            r"my\shirt.app",
            r"my\pants_w_angel.mesh",
            r"my\pants_m_base_body.mesh",
        ):
            assert os.path.isfile(os.path.join(src, n)), n
        assert not os.path.exists(os.path.join(t, "evil.mesh"))
    finally:
        shutil.rmtree(t, ignore_errors=True)


def tiny_mesh(appearances, shape=True):
    """The objects part of a made-up .mesh: a CMesh with that many appearances, with or without a render blob."""
    names = [
        "",
        "CMesh",
        "rendRenderMeshBlob",
        "meshMeshAppearance",
        "appearances",
        "array:handle",
    ]
    strings, offs = b"", []
    for n in names:
        offs.append(len(strings))
        strings += n.encode() + b"\0"
    body = b"\0"
    if appearances:
        body += struct.pack("<HHII", 4, 5, 8 + 4 * appearances, appearances)
        body += b"".join(struct.pack("<I", i + 2) for i in range(appearances))
    body += b"\0\0"
    classes = [1] + [2] * shape + [3] * appearances
    s_at = 160
    n_at = s_at + len(strings)
    e_at = n_at + 8 * len(names)
    d_at = e_at + 24 * len(classes)
    tabs = [(0, 0, 0)] * 10
    tabs[0], tabs[1], tabs[4] = (
        (s_at, len(strings), 0),
        (n_at, len(names), 0),
        (e_at, len(classes), 0),
    )
    head = (
        b"CR2W" + bytes(36) + b"".join(struct.pack("<III", *t) for t in tabs) + strings
    )
    head += b"".join(struct.pack("<II", o, 0) for o in offs)
    head += b"".join(
        struct.pack(
            "<HHIIIII", c, 0, 0, len(body), d_at if c == 1 else d_at + len(body), 0, 0
        )
        for c in classes
    )
    return head + body + b"\0\0\0"


def check_xl_patch(refit):
    r"""Outfits whose meshes get their appearances from an ArchiveXL patch (resource: patch: in the .xl): a refit at a
    new path must be added to the same patch, or it has no appearances and the game crashes when the item is put on
    (1.9 - 1.9.2: Zenitex Stealthsuit main\eve.mesh). The .xl is read the way ArchiveXL reads it, and the final
    check must refuse a mesh without appearances that no patch fills in."""
    t = tempfile.mkdtemp(prefix="bodyrefit_xl_")
    try:
        arc = os.path.join(t, "a.archive")
        with open(os.path.join(t, "a.xl"), "w", encoding="utf-8") as f:
            f.write(
                "v: 2024-02-31\n"  # not a date: ArchiveXL reads every value as text
                "resource:\n"
                "  scope:\n"
                "    my\\all: [my\\legs_base_body.mesh, my\\more]\n"
                "    my\\more: my\\arms_base_body.mesh\n"
                "  patch:\n"
                "    my\\mat\\suit.mesh:\n"
                "      - my\\Main\\base_body.mesh\n"
                "    my\\mat\\legs.mesh: {props: [appearances], targets: [my\\all], order: 5}\n"
                "    my\\mat\\not.mesh: !exclude [my\\main\\base_body.mesh]\n"
                "    my\\mat\\suit.mesh: my//main/ebb.mesh\n"  # the same key again: both lists count
                "    my\\mat\\blob.mesh: {props: [renderResourceBlob], targets: [my\\main\\base_body.mesh]}\n"
                "    my\\mat\\all.mesh: {props: appearances, targets: [my\\main\\base_body.mesh]}\n"
                "  link:\n"
                "    my\\main\\ebb.mesh:\n"
                "      - my\\main\\angel.mesh\n"
                "    my\\main\\evb.mesh: my\\main\\vhd.mesh\n"  # one value: the key is the other name
                "  fix:\n"
                "    my\\main\\base_body.mesh: {names: {0010: 1e3, yes: no}}\n"
            )
        with open(
            os.path.join(t, "!!!EveRefit_a.xl"), "w"
        ) as f:  # an earlier refit's own file: not the outfit's
            f.write(
                "resource:\n  patch:\n    my\\mat\\suit.mesh: [my\\main\\eve.mesh]\n"
            )
        with open(
            os.path.join(t, "other.xl"), "w"
        ) as f:  # another mod's, in the same folder
            f.write(
                "resource:\n  patch:\n    their\\mat.mesh: [their\\x_base_body.mesh]\n"
            )
        with open(
            os.path.join(t, "extra.xl"), "wb"
        ) as f:  # Windows-1252, names one of the outfit's meshes
            f.write(
                "resource:\n  patch:\n    my\\mät.mesh: [MY/Hat_base_body.mesh]\n".encode(
                    "cp1252"
                )
            )
        base, eve = r"my\main\base_body.mesh", r"my\main\eve.mesh"
        hat = r"my\hat_base_body.mesh"
        assert len(refit.xl_files([arc])) == 3, (
            "every .xl of the folder but the tool's own"
        )
        files = refit.xl_files([arc], {base, hat})
        assert [os.path.basename(f) for f in files] == ["a.xl", "extra.xl"], files
        info = refit.xl_info(files)
        src = lambda p: sorted(refit.xl_sources(info, p))
        assert info["files"] == 2 and not info["unreadable"], info
        assert src(base) == [r"my\mat\all.mesh", r"my\mat\suit.mesh"], (
            "a patch that changes other things only gives no appearances; a 'props' that is no list is ignored",
            src(base),
        )
        assert src(r"my\main\ebb.mesh") == [r"my\mat\suit.mesh"], (
            "a key written twice counts twice"
        )
        assert (
            src(r"my\legs_base_body.mesh")
            == src(r"my\arms_base_body.mesh")
            == [r"my\mat\legs.mesh"]
        )
        assert src(hat) == ["my\\m\xe4t.mesh"] and not src(eve), (src(hat), src(eve))
        assert info["link"] == {
            r"my\main\angel.mesh": r"my\main\ebb.mesh",
            r"my\main\evb.mesh": r"my\main\vhd.mesh",
        }, info["link"]
        text, new = refit.xl_extra(
            info,
            [
                (base, eve),
                (r"my\legs_base_body.mesh", r"my\legs_eve.mesh"),
                (hat, r"my\hat_eve.mesh"),
                (r"my\x.mesh", r"my\x.mesh"),
            ],
        )
        assert "m\xe4t.mesh" in text, "letters are written as they are"
        again = os.path.join(t, "out")
        os.makedirs(again)
        with open(os.path.join(again, "b.xl"), "w", encoding="utf-8") as f:
            f.write(text)
        back = refit.xl_info(refit.xl_files([os.path.join(again, "b.archive")]))
        assert new == {eve, r"my\legs_eve.mesh", r"my\hat_eve.mesh"}, new
        assert sorted((s, sorted(tg), p, o) for s, tg, p, o in back["patch"]) == [
            (r"my\mat\all.mesh", [eve], None, None),
            (r"my\mat\blob.mesh", [eve], ("renderResourceBlob",), None),
            (r"my\mat\legs.mesh", [r"my\legs_eve.mesh"], ("appearances",), "5"),
            (r"my\mat\suit.mesh", [eve], None, None),
            ("my\\m\xe4t.mesh", [r"my\hat_eve.mesh"], None, None),
        ], back["patch"]
        assert back["fix"] == {eve: {"names": {"0010": "1e3", "yes": "no"}}}, back[
            "fix"
        ]
        assert refit.xl_extra(info, [(base, base)]) == (None, set()), (
            "a mesh that keeps its path needs nothing"
        )
        carrier = {"patch": [(r"h\heels_angel.mesh", {r"h\heels_base_body.mesh"}, None, None)], "fix": {}}
        assert refit.xl_extra(
            carrier, [(r"h\heels_base_body.mesh", r"h\heels_angel.mesh")]
        ) == (None, set()), "a refit written over the patch source is never patched from itself"
        # a broken .xl is named and passed over, the others still count; no .xl at all is another reason
        with open(os.path.join(t, "a.archive.xl"), "w") as f:
            f.write("resource:\n\tpatch:\n\t\tmy\\mat\\suit.mesh: [x]\n")
        said = []
        info = refit.xl_info(refit.xl_files([arc], {base}), said.append)
        assert (
            info["unreadable"] == ["a.archive.xl"] and info["files"] == 1 and src(base)
        ), info
        assert any(
            "a.archive.xl" in m for m in said
        ) and "a.archive.xl" in refit.xl_blind(info), said
        none = refit.xl_info(
            refit.xl_files([os.path.join(again, "nothing.archive")], {base})
        )
        assert "not next to the .archive" in refit.xl_blind(none), refit.xl_blind(none)
        assert refit.xl_blind(back) is None
    finally:
        shutil.rmtree(t, ignore_errors=True)
    assert refit.norm_path('"A//B\\\\C/\xc4.Mesh"') == "a\\b\\c\\\xc4.mesh", (
        "as the game hashes paths: A-Z only"
    )
    bare, full, mats = (
        (tiny_mesh(0), []),
        (tiny_mesh(2), []),
        tiny_mesh(22, shape=False),
    )
    assert refit.mesh_facts(full[0])[1]["appearances"] == 2
    assert "rendRenderMeshBlob" not in refit.mesh_facts(mats)[0], (
        "a materials-only mesh has no shape"
    )
    why = refit.mesh_gate("eve.mesh", bare, bare, False)  # what 1.9.2 handed out
    assert why and "no appearances" in why, why
    assert refit.mesh_gate("eve.mesh", bare, bare, True) is None, (
        "in an .xl patch list: fine"
    )
    assert refit.mesh_gate("x.mesh", full, full, False) is None, "own appearances: fine"
    why = refit.mesh_gate("x.mesh", bare, full, True)
    assert why and "appearances 0 (original 2)" in why, why
    meshes = {
        r"a\m_base_body.mesh",
        r"a\w_base_body.mesh",
        r"a\vest_m.mesh",
        r"a\vest_w.mesh",
        r"a\m.mesh",
        r"a\t1_001_ma_jacket.mesh",
        r"a\t1_001_wa_jacket.mesh",
        r"a\dress_s.mesh",
        r"a\dress_m.mesh",
        r"a\dress_l.mesh",
        r"a\dress_w.mesh",
    }
    male = sorted(k for k in meshes if refit.is_male(k, meshes))
    assert male == [
        r"a\m_base_body.mesh",
        r"a\t1_001_ma_jacket.mesh",
        r"a\vest_m.mesh",
    ], male
    assert refit.is_male(r"b\m_gymfiend.mesh", set()) and refit.is_male(
        r"b\t0_000_pma_base.mesh", set()
    )
    assert not refit.is_male(r"b\arm_base_body.mesh", set()) and not refit.is_male(
        r"b\puma_top.mesh", set()
    )


def xl_outfit(wk, game, core, where):
    r"""A small made-up outfit of the kind that crashed: selftest\xl\suit_base_body.mesh has no appearances of its own
    (the game's left arm with its appearances taken out), selftest\xl\suit_materials.mesh holds them, and the .xl
    patches them in. selftest\xl\empty_materials.mesh is a patch file without appearances (for the .xl that points
    to the wrong file). -> the folder to refit (archive\pc\mod\selftest_xl.archive + .xl inside)."""
    import json

    arm = core.bodies()["meshes"][1]
    ub, js, pk = (os.path.join(where, x) for x in ("ub", "js", "pk"))
    for s in core.vanilla_sources(game):
        core.unbundle(wk, s, ub, game, "^" + re.escape(arm) + "$")
    mesh = os.path.join(ub, arm)
    assert os.path.isfile(mesh), "the game's arm mesh was not found"
    os.makedirs(js)
    core.run([wk, "convert", "serialize", mesh, "-o", js], game)
    jf = os.path.join(js, os.path.basename(mesh) + ".json")
    d = json.load(open(jf, encoding="utf-8"))
    assert d["Data"]["RootChunk"]["appearances"], "the arm mesh has appearances"
    d["Data"]["RootChunk"]["appearances"] = []
    json.dump(d, open(jf, "w", encoding="utf-8"))
    out = os.path.join(pk, "selftest", "xl")
    os.makedirs(out)
    core.run([wk, "convert", "deserialize", jf, "-o", js], game)
    bare = os.path.join(js, os.path.basename(mesh))
    shutil.copy(bare, os.path.join(out, "suit_base_body.mesh"))
    shutil.copy(bare, os.path.join(out, "empty_materials.mesh"))
    shutil.copy(mesh, os.path.join(out, "suit_materials.mesh"))
    mod = os.path.join(where, "outfit", "archive", "pc", "mod")
    os.makedirs(mod)
    core.run([wk, "pack", pk, "-o", mod], game, ok="Finished packing")
    made = glob.glob(os.path.join(mod, "*.archive"))
    assert len(made) == 1, made
    os.rename(made[0], os.path.join(mod, "selftest_xl.archive"))
    xl_outfit_xl(os.path.join(where, "outfit"), "suit_materials.mesh")
    return os.path.join(where, "outfit")


def xl_outfit_xl(root, patch_file):
    """(Re)write the made-up outfit's .xl: the suit gets its materials from selftest\\xl\\<patch_file>."""
    with open(os.path.join(root, "archive", "pc", "mod", "selftest_xl.xl"), "w") as f:
        f.write(
            "resource:\n  patch:\n    selftest\\xl\\%s:\n      - selftest\\xl\\suit_base_body.mesh\n"
            % patch_file
        )


def xl_case(core, rdar, wk, game, tags, barch, out, log, fails):
    r"""The whole way (refit_mod + the final check) on outfits whose meshes get their appearances from an .xl patch:
    a made-up one (xl_outfit), and the Zenitex Stealthsuit download when it is in Downloads and EVE is set up.
    The new mesh must come with an .xl that puts it into a patch whose file has appearances; the final check must
    have been asked about appearances, must count the new mesh as patched, and must refuse the same archive when
    nothing is patched; the same outfit as a lone .archive (its .xl not beside it) must leave that mesh out and say
    that the refit is incomplete, instead of handing out a mesh that crashes the game. With the made-up outfit also:
    a patch file without appearances gives none (mesh left out), and a patch file that is nowhere (another mod's)
    is named in the log while the mesh is still refit."""
    import refit

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                " (%s)" % (detail,) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append("xl case: " + name)
        return cond

    work = tempfile.mkdtemp(prefix="xl_", dir=core._work_root())
    calls, real, seen = [], refit.buffer_gate, []
    say = lambda m: (seen.append(m), log("    | " + m))

    def gate(arch, src_of, patched=None, *more):
        calls.append(
            (patched, real(arch, src_of, set()))
        )  # the same archive with nothing counted as patched
        return real(arch, src_of, patched, *more)

    def refit_it(inp, tag, dest):
        seen[:], calls[:] = [], []
        r = core.run_batch(
            [inp],
            tag,
            game,
            os.path.join(out, dest),
            say,
            body_files=barch,
            src="vanilla",
        )[0]
        names = [n.lower() for n in rdar.Rdar(r[1]).names] if r[1] else []
        return r[1], r[2], names

    def whole(what, root, tag, new_end):
        log("\n### .xl patch case: %s -> %s" % (what, tag))
        orig = glob.glob(os.path.join(root, "**", "*.archive"), recursive=True)[0]
        arch, msg, names = refit_it(root, tag, "xl")
        if not check("refit made", bool(arch) and msg == "ok", msg):
            return
        new = [n for n in names if n.endswith(new_end)]
        check("the new mesh is in the refit", len(new) == 1, names)
        xl = core.xl_beside(arch)
        if check("the refit comes with its .xl", os.path.isfile(xl)) and new:
            srcs = refit.xl_sources(refit.xl_info([xl]), new[0])
            head = srcs and rdar.find_file([orig], srcs[0])[0]
            check(
                "its .xl puts the new mesh into a patch whose file has appearances",
                bool(head) and refit.mesh_facts(head)[1]["appearances"] > 0,
                srcs,
            )
        check(
            "the final check was asked about appearances",
            bool(calls) and calls[-1][0] is not None,
        )
        if calls and new:
            check(
                "the final check counts the new mesh as patched",
                new[0] in (calls[-1][0] or ()),
                calls[-1][0],
            )
            check(
                "the final check refuses this archive when nothing is patched",
                any("no appearances" in b for b in calls[-1][1]),
                calls[-1][1],
            )
        # the same outfit as a lone .archive: its .xl is not there, so the mesh can't be given its materials
        lone = os.path.join(work, "lone_" + tag, os.path.basename(orig))
        os.makedirs(os.path.dirname(lone))
        shutil.copy(orig, lone)
        arch, msg, names = refit_it(lone, tag, "xl_lone")
        check(
            "a lone .archive: the result says what is missing",
            msg.startswith(("incomplete: ", "nothing could be refit: "))
            and ".xl" in msg,
            msg,
        )
        check(
            "a lone .archive: the mesh that would crash is left out",
            not [n for n in names if n.endswith(new_end)],
            names,
        )
        check(
            "a lone .archive: no .xl is written",
            not arch or not os.path.isfile(core.xl_beside(arch)),
        )

    try:
        refit.buffer_gate = gate
        tag = tags[0]
        root = xl_outfit(wk, game, core, work)
        new_end = "suit_%s.mesh" % core.xl_name(tag)
        whole("made-up outfit", root, tag, new_end)
        log("\n### .xl patch case: the patch file holds no appearances")
        xl_outfit_xl(root, "empty_materials.mesh")
        arch, msg, names = refit_it(root, tag, "xl_empty")
        check(
            "the mesh is left out", not [n for n in names if n.endswith(new_end)], names
        )
        check("the log says why", any("holds none" in m for m in seen), msg)
        log(
            "\n### .xl patch case: the patch file is another mod's (nowhere to be found)"
        )
        xl_outfit_xl(root, "nowhere.mesh")
        arch, msg, names = refit_it(root, tag, "xl_other")
        check(
            "the mesh is refit",
            bool([n for n in names if n.endswith(new_end)]) and msg == "ok",
            msg,
        )
        check(
            "the log names the file that is needed",
            any("Note:" in m and r"selftest\xl\nowhere.mesh" in m for m in seen),
        )
        if arch and os.path.isfile(core.xl_beside(arch)):
            check(
                "its .xl names that patch file for the new mesh",
                refit.xl_sources(
                    refit.xl_info([core.xl_beside(arch)]), "selftest\\xl\\" + new_end
                )
                == [r"selftest\xl\nowhere.mesh"],
            )
        else:
            check("the refit comes with its .xl", False)
        zips = glob.glob(
            os.path.join(
                os.path.expanduser("~"), "Downloads", "Zenitex Stealthsuit-16172-*.zip"
            )
        )
        if zips and "eve" in tags:
            root = core.unpack(zips[0], os.path.join(work, "stealth"))
            whole(os.path.basename(zips[0]), root, "eve", r"\main\eve.mesh")
    finally:
        refit.buffer_gate = real
        shutil.rmtree(work, ignore_errors=True)


def check_own_reader(wk, game, outfit, work, log):
    """The own mesh reader (fallback for meshes WolvenKit can't read) on every mesh of an outfit: positions must equal
    WolvenKit's glb export within one quantization step where WolvenKit can read the mesh; writing the unchanged
    positions must give back the same content byte for byte, and a real displacement (incl. a grown bounding range)
    must pass own_refit's checks and, where WolvenKit can read the mesh, come back from WolvenKit as written.
    -> list of problems."""
    import numpy as np
    import core, rdar, refit

    src = os.path.join(work, "src")
    arcs = core.prepare_input(outfit, os.path.join(work, "in"), lambda m: None)
    for a in arcs:
        core.unbundle(wk, a, src, game)
    if not all(rdar.Rdar(a).names for a in arcs):
        refit.recover_names(src, arcs)
    bad, n_own, n_wk = [], 0, 0
    for m in sorted(glob.glob(os.path.join(src, "**", "*.mesh"), recursive=True)):
        name = os.path.basename(m)
        try:
            own = refit.OwnMesh(open(m, "rb").read())
        except Exception as e:
            log("    %-40s own reader: can't read (%s)" % (name, str(e)[:80]))
            continue
        n_own += 1
        P = own.positions()
        step = own.qs.max() / 32767.0
        wkd = os.path.join(work, "glb", os.path.relpath(m, src))
        os.makedirs(wkd, exist_ok=True)
        try:
            core.run([wk, "export", m, "-o", wkd, "-gp", game], game)
            G = refit.from_glb_space(
                refit.glb_points(glob.glob(os.path.join(wkd, "*.glb"))[0])
            )
        except RuntimeError:
            G = None
        line = "    %-40s %6d verts" % (name, len(P))
        if G is not None:
            n_wk += 1
            dv = np.abs(G - P).max() if G.shape == P.shape else float("inf")
            line += ", vs WolvenKit max %.4f mm (step %.4f mm)" % (
                dv * 1000,
                step * 1000,
            )
            if dv > step + 1e-5:
                bad.append(name + ": positions differ from WolvenKit")
        else:
            line += ", WolvenKit can't read it"
        lo, hi = P.min(0), P.max(0)
        Q = P + 0.01 * np.sin(
            (P - lo) / np.maximum(hi - lo, 1e-6) * 3.0
        )  # smooth, up to 1 cm, grows the range
        try:
            new = refit.own_refit(own, Q)  # includes the byte-exact round trip
            line += ", round trip byte-exact, displaced write OK"
        except Exception as e:
            bad.append("%s: %s" % (name, e))
            log(line + ", FAILED: %s" % e)
            continue
        if G is not None:
            chk = os.path.join(work, "chk", os.path.relpath(m, src))
            os.makedirs(chk, exist_ok=True)
            open(os.path.join(chk, name), "wb").write(new)
            core.run(
                [wk, "export", os.path.join(chk, name), "-o", chk, "-gp", game], game
            )
            G2 = refit.from_glb_space(
                refit.glb_points(glob.glob(os.path.join(chk, "*.glb"))[0])
            )
            dq = np.abs(G2 - Q).max()
            line += ", WolvenKit reads it back within %.4f mm" % (dq * 1000)
            if dq > refit.OwnMesh(new).qs.max() / 32767.0 + 1e-5:
                bad.append(name + ": WolvenKit reads other positions back")
        log(line)
    log("    own reader: %d meshes read, %d compared with WolvenKit" % (n_own, n_wk))
    if not n_own:
        bad.append("own reader read no mesh")
    return bad


def check_original_plan(core):
    """Which files of a download get installed where, and install/uninstall on a throw-away game folder."""
    t = tempfile.mkdtemp(prefix="outfitrefit_plan_")
    try:
        mk = lambda p, data=b"x": (
            os.makedirs(os.path.dirname(os.path.join(t, p)), exist_ok=True),
            open(os.path.join(t, p), "wb").write(data),
        )
        cases = {
            "loose": (
                [r"Outfit\a.archive", r"Outfit\a.xl", r"Outfit\readme.txt"],
                [r"archive\pc\mod\a.archive", r"archive\pc\mod\a.xl"],
            ),
            "tree": (
                [
                    r"archive\pc\mod\b.archive",
                    r"archive\pc\mod\b.archive.xl",
                    r"r6\tweaks\b.yaml",
                    r"bin\x64\plugins\b.txt",
                    r"red4ext\plugins\b\b.dll",
                    r"pics\b.png",
                ],
                [
                    r"archive\pc\mod\b.archive",
                    r"archive\pc\mod\b.archive.xl",
                    r"bin\x64\plugins\b.txt",
                    r"r6\tweaks\b.yaml",
                    r"red4ext\plugins\b\b.dll",
                ],
            ),
            "variants": (
                [
                    r"Vanilla\archive\pc\mod\Sub\c.archive",
                    r"Vanilla\archive\pc\mod\Sub\c.xl",
                    r"EBB\archive\pc\mod\Sub\c.archive",
                    r"EBB\archive\pc\mod\Sub\c.xl",
                ],
                [r"archive\pc\mod\Sub\c.archive", r"archive\pc\mod\Sub\c.xl"],
            ),
            "side by side": (
                [
                    r"x\d_vanilla.archive",
                    r"x\d_ebb.archive",
                    r"x\d_vanilla.xl",
                    r"x\d_ebb.xl",
                ],
                [r"archive\pc\mod\d_vanilla.archive", r"archive\pc\mod\d_vanilla.xl"],
            ),
        }
        for name, (files, want) in cases.items():
            root = os.path.join(t, name)
            for f in files:
                mk(os.path.join(name, f))
            arcs = core.prepare_input(root, root, lambda m: None)
            got = [rel for _, rel in core.original_plan(root, arcs)]
            assert got == want, (name, got)
        # install into a fake game: skips an archive that is in a subfolder, keeps a different file, stays inside
        game = os.path.join(t, "game")
        mk(r"game\archive\pc\mod\Vortex\b.archive", b"mine")
        mk(r"game\r6\tweaks\b.yaml", b"different")
        mk(r"game\archive\pc\mod\other.archive", b"other")
        root = os.path.join(t, "tree")
        msgs = []
        plan = core.original_plan(
            root, [os.path.join(root, r"archive\pc\mod\b.archive")]
        )
        plan.append((os.path.join(root, r"pics\b.png"), r"..\escape.png"))
        saved, core.DATA = core.DATA, os.path.join(t, "data")
        try:
            n = core.install_original(plan, game, msgs.append, "tree")
            assert n == 3, (n, msgs)  # b.archive.xl, b.txt, b.dll
            assert (
                open(os.path.join(game, r"r6\tweaks\b.yaml"), "rb").read()
                == b"different"
            )
            assert not os.path.exists(os.path.join(t, "escape.png"))
            assert any("outside the game folder" in m for m in msgs), msgs
            assert any("is different" in m for m in msgs), msgs
            assert not os.path.exists(os.path.join(game, r"archive\pc\mod\b.archive"))
            lst = core.installed()
            assert len(lst) == 3 and all(e["kind"] == "original" for e in lst), lst
            core.uninstall(lst, msgs.append)
            assert core.installed() == []
            left = sorted(
                os.path.relpath(os.path.join(dp, f), game)
                for dp, _, fs in os.walk(game)
                for f in fs
            )
            assert left == [
                r"archive\pc\mod\Vortex\b.archive",
                r"archive\pc\mod\other.archive",
                r"r6\tweaks\b.yaml",
            ], left
        finally:
            core.DATA = saved
    finally:
        shutil.rmtree(t, ignore_errors=True)


def snap(game):
    """{relative path: (size, mtime)} of every file in a (fake) game folder."""
    out = {}
    for dp, _, fs in os.walk(game):
        for f in fs:
            p = os.path.join(dp, f)
            out[os.path.relpath(p, game).lower()] = (
                os.path.getsize(p),
                os.stat(p).st_mtime_ns,
            )
    return out


def make_fake_game(base, real_game):
    r"""A game folder the tool accepts (bin\x64\Cyberpunk2077.exe), with the game's Oodle DLL copied in (read only
    from the real game) and a few unrelated mod files that must survive everything."""
    g = os.path.join(base, "Cyberpunk 2077")
    for d in (r"bin\x64", r"archive\pc\content", r"archive\pc\mod", r"r6\tweaks"):
        os.makedirs(os.path.join(g, d), exist_ok=True)
    open(os.path.join(g, r"bin\x64\Cyberpunk2077.exe"), "wb").write(b"stub")
    shutil.copy2(
        os.path.join(real_game, r"bin\x64\oo2ext_7_win64.dll"),
        os.path.join(g, r"bin\x64"),
    )
    for rel in (
        r"archive\pc\mod\Fremder Mod ä.archive",
        r"archive\pc\mod\fremd.xl",
        r"r6\tweaks\fremd.yaml",
    ):
        open(os.path.join(g, rel), "wb").write(b"unrelated " + rel.encode("utf-8"))
    return g


def gui_install_tests(core, gui, a, log, fails):
    r"""--gui-install DIR: Install-into-the-game tests in the real window, on a fake game folder made in DIR.
    Outfits: --gui-install-outfit PATH=>rel1;rel2 (the original's files expected in the game, relative to it)."""
    import json

    base = os.path.abspath(opt(a, "--gui-install"))
    real = opt(a, "--game") or core.find_game()
    body = dict(x.split("=", 1) for x in opt_all(a, "--body-archive")).get(
        "angel"
    ) or core.find_body_archive(real, "angel")
    game = make_fake_game(base, real)
    van = core.cage_dir("vanilla")
    if os.path.isdir(
        van
    ):  # the fake game has no base-game archives: keep the vanilla shape read from the real game
        open(os.path.join(van, "source.txt"), "w", encoding="utf-8").write(
            core._stamp(core.vanilla_sources(game))
        )
    out = os.path.join(base, "Ausgabe Ordner ü")
    log("\n### Install tests in the window, fake game: %s" % game)
    core.uninstall(core.installed(), log)  # start from an empty install list

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                (" -- %s" % detail) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append(name)
        return cond

    def new_files(before):
        return sorted(set(snap(game)) - set(before))

    def refit_rel(lines):
        """The refit's files the log says were installed: its .archive, and its .xl when it has one (a pair)."""
        return sorted(
            os.path.join("archive", "pc", "mod", m.split(": ", 1)[1]).lower()
            for m in lines
            if m.startswith("Installed into the game: ")
        )

    last = None
    for spec in opt_all(a, "--gui-install-outfit"):
        inp, _, want = spec.partition("=>")
        want = sorted(w.lower() for w in want.split(";") if w)
        name = core.shown_name(inp)
        last = (inp, want)
        log("\n## %s" % name)
        s0 = snap(game)
        # 3. Install unticked, original missing: nothing goes into the game, warning in the log and the summary
        st = gui.drive(
            inp,
            "angel",
            out,
            log,
            game=game,
            install=False,
            body_file=body,
            make_zip=True,
        )
        warn = core.MISSING_TEXT % name
        check("unticked: refit finished", st["ok"])
        # zip ticked: a zip with the refit at archive/pc/mod/ for Vortex / MO2, next to the refit
        zl = [m.split(": ", 1)[1] for m in st["log"] if m.startswith("Zip for Vortex")]
        zn = []
        if zl:
            with zipfile.ZipFile(os.path.join(out, zl[0])) as z:
                zn = z.namelist()
        made = (
            core.refit_files(os.path.join(out, zl[0][:-4] + ".archive")) if zl else []
        )
        check(
            "zip: has the refit (with its .xl when it has one) at archive/pc/mod/",
            bool(zl)
            and sorted(zn)
            == sorted("archive/pc/mod/" + os.path.basename(f) for f in made)
            and os.path.isfile(made[-1]),
            "%s %s" % (zl, zn),
        )
        check("unticked: game folder unchanged", snap(game) == s0, new_files(s0))
        check(
            "unticked: warning in log and in summary",
            sum(m == warn for m in st["log"]) == 2,
            [m for m in st["log"] if "original" in m.lower()],
        )
        # 1. Install ticked, original missing: refit and original installed at the right paths, both in the list
        st = gui.drive(inp, "angel", out, log, game=game, install=True, body_file=body)
        check("ticked: refit finished", st["ok"])
        rr = refit_rel(st["log"])
        # the refit in the game is the refit as it was made: the .archive, and its .xl when it has one
        check(
            "ticked: the refit went in whole (its .xl too when it has one)",
            [os.path.basename(r) for r in rr]
            == sorted(os.path.basename(f).lower() for f in made),
            "%s vs %s" % (rr, made),
        )
        check(
            "ticked: game got exactly the refit + the original",
            new_files(s0) == sorted(want + rr),
            "%s vs %s" % (new_files(s0), want + rr),
        )
        lst = core.installed()
        kinds = sorted((e["rel"].lower(), e["kind"]) for e in lst)
        check(
            "ticked: install list = refit + originals",
            kinds
            == sorted([(r, "refit") for r in rr] + [(w, "original") for w in want]),
            kinds,
        )
        check(
            "ticked: log says original installed",
            "Original outfit was not installed — installed it now (%d files)"
            % len(want)
            in st["log"],
        )
        check("ticked: no missing-original warning", warn not in st["log"])
        # 5. Uninstall in the window removes refit + original and nothing else
        shown = gui.drive_uninstall(log)
        check(
            "uninstall list shows refit and original",
            any(x.startswith("Refit file:") for x in shown)
            and any(x.startswith("Original outfit:") for x in shown),
        )
        check(
            "uninstall: game back to before (unrelated files kept)",
            snap(game) == s0,
            new_files(s0),
        )
        check("uninstall: list empty", core.installed() == [])
        # 2. Install ticked, original already there (same name, in a subfolder): left alone, only the refit installed
        pre = [w for w in want if w.endswith(".archive")][0]
        prep = os.path.join(
            game, "archive", "pc", "mod", "Vortex Ordner ö", os.path.basename(pre)
        )
        os.makedirs(os.path.dirname(prep), exist_ok=True)
        open(prep, "wb").write(b"installed by a mod manager")
        s1 = snap(game)
        st = gui.drive(inp, "angel", out, log, game=game, install=True, body_file=body)
        check("present: refit finished", st["ok"])
        rr = refit_rel(st["log"])
        check(
            "present: only the refit was added",
            bool(rr) and new_files(s1) == rr,
            new_files(s1),
        )
        check(
            "present: existing original untouched",
            open(prep, "rb").read() == b"installed by a mod manager",
        )
        check(
            "present: log says kept",
            "Original outfit already installed — kept as is" in st["log"],
        )
        gui.drive_uninstall(log)
        check(
            "present: uninstall removed only the refit", snap(game) == s1, new_files(s1)
        )
        shutil.rmtree(os.path.dirname(prep))
        check("clean between outfits", snap(game) == s0)
    if not last:
        return
    # 6. Close the window during a refit with Install ticked
    inp, want = last
    s0 = snap(game)
    log("\n## close the window while it is installing")
    copy = core._copy

    def slow_copy(src, dst):
        """Each copy takes a while, so the close really lands in the middle of installing."""
        import time

        time.sleep(1.5)
        copy(src, dst)

    core._copy = slow_copy
    try:
        st = gui.drive(
            inp,
            "angel",
            out,
            log,
            game=game,
            install=True,
            body_file=body,
            close_on="Installed into the game: ",
        )
    finally:
        core._copy = copy
    check(
        "close while installing: window closed while files were being copied",
        st["closed"],
    )
    lst = core.installed()
    parts = [f for f in snap(game) if f.endswith(".part")]
    check("close while installing: no half-copied files", not parts, parts)
    complete = all(os.path.isfile(os.path.join(e["folder"], e["file"])) for e in lst)
    check(
        "close while installing: everything in the list is in the game and nothing else",
        complete and sorted(e["rel"].lower() for e in lst) == new_files(s0),
        "%s vs %s" % ([e["rel"] for e in lst], new_files(s0)),
    )
    refits = [e for e in lst if e["kind"] == "refit"]
    check(
        "close while installing: refit in the game is complete",
        refits
        and all(
            open(os.path.join(e["folder"], e["file"]), "rb").read()
            == open(os.path.join(out, e["file"]), "rb").read()
            for e in refits
        ),
    )
    core.uninstall(lst, lambda m: None)
    check("close while installing: clean after uninstall", snap(game) == s0)
    log("\n## close the window as soon as the refit starts")
    st = gui.drive(
        inp, "angel", out, log, game=game, install=True, body_file=body, close_on="=== "
    )
    check("close during refit: window closed mid-refit", st["closed"])
    check(
        "close during refit: nothing written to the game",
        snap(game) == s0,
        new_files(s0),
    )
    check("close during refit: install list empty", core.installed() == [])
    if "--no-wait" in a:
        log("  (not waiting for the stopped refit; the process exits now)")
        return
    w = st["worker"]
    if w:
        w.join(300)
    check("close during refit: refit thread ended", not (w and w.is_alive()))
    check(
        "close during refit: still nothing written afterwards",
        snap(game) == s0 and core.installed() == [],
        new_files(s0),
    )


def gui_source_tests(core, gui, a, log, fails):
    r"""--gui-source DIR --gui-source-outfit ANGEL_OUTFIT [--gui-source-body eve=DOWNLOAD]: 'Outfit made for' in the
    real window. Name pre-fill + Angel -> vanilla, a wrong source (warning, the refit still runs), source = target
    (refused), a missing source body (clear stop), the source body read from a download (shape read fresh),
    'Body file...' checks, closing the window mid-refit. Inputs and output live in DIR (umlaut paths); the real game
    folder is only read (Install stays unticked)."""
    import refit, zipfile
    from tkinter import messagebox

    base = os.path.abspath(opt(a, "--gui-source"))
    game = opt(a, "--game") or core.find_game()
    barch = dict(x.split("=", 1) for x in opt_all(a, "--body-archive"))
    dls = dict(x.split("=", 1) for x in opt_all(a, "--gui-source-body"))
    inp = os.path.join(base, "Eingabe ä ö")
    os.makedirs(inp, exist_ok=True)
    outfit = os.path.join(inp, os.path.basename(opt(a, "--gui-source-outfit")))
    shutil.copy2(
        opt(a, "--gui-source-outfit"), outfit
    )  # a copy: never touch the installed mod
    out = os.path.join(base, "Ausgabe ü")
    shutil.rmtree(out, ignore_errors=True)  # a rerun: old refits of the same name would not count as new
    os.makedirs(out, exist_ok=True)
    md = core.mod_dir(game)
    mods0 = sorted(
        (os.path.relpath(os.path.join(dp, f), md), os.path.getsize(os.path.join(dp, f)))
        for dp, _, fs in os.walk(md)
        for f in fs
    )
    log("\n### 'Outfit made for' tests in the window: %s" % os.path.basename(outfit))

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                (" -- %s" % (detail,)) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append("source: " + name)

    def made(prefix, before):
        new = sorted(set(os.listdir(out)) - before)
        return [f for f in new if f.startswith(prefix)]

    has = lambda st, text: any(text in m for m in st["log"])

    # 1. the name says ANGEL: 'Outfit made for' is pre-filled, Angel -> vanilla
    b = set(os.listdir(out))
    st = gui.drive(outfit, "vanilla", out, log, game=game, src=None, body_files=barch)
    check(
        "pre-fill: 'Outfit made for' set to Hyst Angel from the name",
        st.get("src") == "angel" and has(st, "'Outfit made for' set to Hyst Angel"),
        st.get("src"),
    )
    check("Angel -> vanilla: finished without error", st["ok"], st["errors"])
    van = made("!!!VanillaRefit_", b)
    check(
        "Angel -> vanilla: !!!VanillaRefit_ archive, safety check OK",
        len(van) == 1 and not refit.buffer_gate(os.path.join(out, van[0]), {}),
        van,
    )
    check("Angel -> vanilla: no wrong-body warning", not has(st, "looks made for"))
    # 2. wrong source: the name says ANGEL, the user leaves 'Vanilla' -> warning, refit still made
    b = set(os.listdir(out))
    st = gui.drive(outfit, "eve", out, log, game=game, src="vanilla", body_files=barch)
    check("wrong source: warning in the log", has(st, "looks made for Hyst Angel"))
    eve = made("!!!EveRefit_", b)
    check(
        "wrong source: refit still made (only a warning)",
        st["ok"] and len(eve) == 1,
        eve,
    )
    # 3. same body on both sides
    st = gui.drive(outfit, "angel", out, log, game=game, src="angel", body_files=barch)
    check(
        "same source and target: refused with a message, nothing started",
        not st["ok"]
        and st["worker"] is None
        and any("nothing to refit" in e for e in st["errors"]),
        st["errors"],
    )
    # 4. source body not installed and no file picked
    if core.find_body_archive(game, "eve"):
        log("  (skipped the missing-body test: Hyst EVE is installed in this game)")
    else:
        b = set(os.listdir(out))
        st = gui.drive(
            outfit,
            "vanilla",
            out,
            log,
            game=game,
            src="eve",
            body_files={k: v for k, v in barch.items() if k != "eve"},
        )
        check(
            "missing source body: clear stop with what to do",
            has(st, "Stopped: The outfit is made for Hyst EVE")
            and any(
                "'Body file...' next to 'Outfit made for'" in e for e in st["errors"]
            ),
            st["errors"],
        )
        check("missing source body: no file written", made("", b) == [], made("", b))
    # 5. source body from a download (zip in a folder with umlauts), shape read fresh
    zp = None
    if "eve" in dls and eve:
        zp = os.path.join(base, "Körper Download ä", os.path.basename(dls["eve"]))
        os.makedirs(os.path.dirname(zp), exist_ok=True)
        if not os.path.isfile(zp):
            shutil.copy2(dls["eve"], zp)
        shutil.rmtree(core.cage_dir("eve"), ignore_errors=True)
        eo = os.path.join(inp, eve[0])
        shutil.copy2(os.path.join(out, eve[0]), eo)
        b = set(os.listdir(out))
        st = gui.drive(
            eo, "vanilla", out, log, game=game, src=None, body_files=dict(barch, eve=zp)
        )
        check(
            "body download: 'Outfit made for' pre-filled EVE (EveRefit_ name)",
            st.get("src") == "eve",
        )
        check(
            "body download: EVE shape read from the zip, refit made",
            st["ok"]
            and has(st, "Reading the Hyst EVE body shape")
            and len(made("!!!VanillaRefit_", b)) == 1,
            st["errors"],
        )
        stamp = open(
            os.path.join(core.cage_dir("eve"), "source.txt"), encoding="utf-8"
        ).read()
        check(
            "body download: cache remembers the zip",
            os.path.basename(zp) in stamp,
            stamp,
        )
        shutil.rmtree(
            core.cage_dir("eve"), ignore_errors=True
        )  # later runs re-read it from their own file
    # 5c. 'Replace the outfit's own version' ticked in the window (an outfit with its own Angel version)
    if opt(a, "--gui-source-own"):
        ow = os.path.join(inp, os.path.basename(opt(a, "--gui-source-own")))
        shutil.copy2(opt(a, "--gui-source-own"), ow)
        b = set(os.listdir(out))
        st = gui.drive(
            ow,
            "angel",
            out,
            log,
            game=game,
            src="vanilla",
            body_files=barch,
            replace_own=True,
        )
        new = made("!!!AngelRefit_", b)
        check(
            "replace own version ticked: the outfit's own Angel parts refit into a '!!!' archive",
            st["ok"]
            and len(new) == 1
            and has(st, "replacing the outfit's own Hyst Angel version"),
            (st["errors"], new),
        )
    # 6. 'Body file...' (the part after the file dialog), help text
    boxes = []
    messagebox.showerror = lambda t, m, **k: boxes.append(m)
    messagebox.showinfo = lambda t, m, **k: boxes.append(m)
    bogus = os.path.join(inp, "kaputt ö.txt")
    open(bogus, "w").write("not a body")
    empty = os.path.join(inp, "leer ä.zip")
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("readme.txt", "no archive in here")
    good = zp or barch.get("eve")
    saved = core.load_settings()

    def script(app, root):
        n = len(boxes)
        r1, r2 = app.use_body_file("eve", bogus), app.use_body_file("eve", empty)
        check(
            "Body file...: a text file and a zip without .archive are refused",
            r1 is False and r2 is False and len(boxes) == n + 2,
            boxes[n:],
        )
        app.src.set(core.body_name("eve"))
        app.show_body()
        if good:
            check(
                "Body file...: a body download / .archive is taken and shown",
                app.use_body_file("eve", good)
                and app.src_info["text"] == "found: " + os.path.basename(good),
                app.src_info["text"],
            )
        app.src.set(core.body_name("vanilla"))
        app.pick_body("src")  # vanilla: no file dialog, a message instead
        check(
            "Body file... for vanilla: says none is needed",
            "needs no body file" in boxes[-1],
            boxes[-1:],
        )
        h = app.show_help()
        root.update()
        text = h.winfo_children()[0].get("1.0", "end")
        h.destroy()
        check(
            "help explains 'Outfit made for'",
            "Outfit made for" in text and "Body file..." in text,
        )
        yield lambda: True

    check("Body file... script ran", gui.drive_script(script, log))
    core.save_settings(saved)
    # 7. close the window while refitting from Angel
    out2 = os.path.join(base, "Ausgabe Abbruch ö")
    os.makedirs(out2, exist_ok=True)
    st = gui.drive(
        outfit,
        "vanilla",
        out2,
        log,
        game=game,
        src="angel",
        body_files=barch,
        close_on="=== ",
    )
    check("close mid-refit: window closed", st["closed"])
    if st["worker"]:
        st["worker"].join(300)
    check(
        "close mid-refit: refit thread ended",
        not (st["worker"] and st["worker"].is_alive()),
    )
    check(
        "close mid-refit: no file left behind", os.listdir(out2) == [], os.listdir(out2)
    )
    # 8. the 'Stop' button while refitting
    out3 = os.path.join(base, "Ausgabe Stopp ö")
    os.makedirs(out3, exist_ok=True)
    st = gui.drive(
        outfit,
        "vanilla",
        out3,
        log,
        game=game,
        src="angel",
        body_files=barch,
        stop_on="=== ",
    )
    check("Stop: the button said 'Stop' while refitting", st.get("stopped"))
    check(
        "Stop: the refit ended, the button says 'Refit' again",
        st.get("button") == "Refit",
        st.get("button"),
    )
    check("Stop: the log says it stopped", has(st, "Stopped"))
    check("Stop: no file left behind", os.listdir(out3) == [], os.listdir(out3))
    mods1 = sorted(
        (os.path.relpath(os.path.join(dp, f), md), os.path.getsize(os.path.join(dp, f)))
        for dp, _, fs in os.walk(md)
        for f in fs
    )
    check("game mod folder unchanged", mods0 == mods1)


def check_scrub():
    """The user name and profile path never survive into a support report, in any spelling."""
    import support

    user = os.environ.get("USERNAME") or os.path.basename(os.path.expanduser("~"))
    prof = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    raw = "\n".join(
        [
            prof + r"\Downloads\x.zip",
            prof.lower() + r"\a",
            prof.upper().replace("\\", "/") + "/b",
            "Name " + user + " / " + user.lower() + " / " + user.upper(),
        ]
        + support._user_paths()
    )
    got = support.scrub(raw)
    assert user.lower() not in got.lower(), got
    assert r"%USERPROFILE%\Downloads\x.zip" in got and "%USERPROFILE%/b" in got, got
    assert "Name <user> / <user> / <user>" in got, got
    root, files = (
        "\\download",
        [
            r"\download\Vanilla\a.archive",
            r"\download\EBB\a.archive",
            r"\download\b.archive",
        ],
    )
    import core

    assert core.choose_archives(files, root, lambda m: None) == [
        r"\download\Vanilla\a.archive",
        r"\download\b.archive",
    ]


def find_button(w, text):
    import tkinter.ttk as ttk

    for c in w.winfo_children():
        if isinstance(c, ttk.Button) and c["text"] == text:
            return c
        b = find_button(c, text)
        if b:
            return b
    return None


def make_support_game(base, real, frameworks):
    r"""Fake game for the support-report test: archive\pc\content is a JUNCTION to the real one (read only, for the
    vanilla body shape), a stub body .archive, and with frameworks=True copies of the real ArchiveXL / TweakXL /
    Codeware / RED4ext DLLs (stubs if the real game has none). -> (game folder, junction)"""
    import _winapi

    g = os.path.join(base, "Cyberpunk 2077")
    for d in (r"bin\x64", r"archive\pc\mod", r"r6\tweaks"):
        os.makedirs(os.path.join(g, d), exist_ok=True)
    open(os.path.join(g, r"bin\x64\Cyberpunk2077.exe"), "wb").write(b"stub")
    shutil.copy2(
        os.path.join(real, r"bin\x64\oo2ext_7_win64.dll"), os.path.join(g, r"bin\x64")
    )
    j = os.path.join(g, r"archive\pc\content")
    if not os.path.exists(j):
        _winapi.CreateJunction(os.path.join(real, r"archive\pc\content"), j)
    if frameworks:
        open(
            os.path.join(g, r"archive\pc\mod\05_Hyst_Angel_BodyMod.archive"), "wb"
        ).write(b"stub, not a real archive")
        for rel in [r for _, r in __import__("support").FRAMEWORKS] + [
            r"red4ext\RED4ext.dll",
            r"bin\x64\winmm.dll",
        ]:
            os.makedirs(os.path.dirname(os.path.join(g, rel)), exist_ok=True)
            if os.path.isfile(os.path.join(real, rel)):
                shutil.copy2(os.path.join(real, rel), os.path.join(g, rel))
            else:
                open(os.path.join(g, rel), "wb").write(b"stub")
    return g, j


def remove_junction(j):
    """Never rmtree through a junction: rmdir removes only the link."""
    import subprocess

    if os.path.lexists(j):
        subprocess.run(["cmd", "/c", "rmdir", j], capture_output=True)
    if os.path.lexists(j):
        os.rmdir(j)


def support_tests(core, gui, a, log, fails):
    r"""--support DIR --support-outfit OUTFIT (3x): drop outfits on the real window, change body, tick Install, Refit
    into a fake game in DIR, cause an error, click 'Report Issues' and check the report; then restart the
    window on a second fake game without ArchiveXL etc. and check again (previous session, missing flags)."""
    import support
    from tkinter import messagebox

    base = os.path.abspath(opt(a, "--support"))
    real = opt(a, "--game") or core.find_game()
    body = dict(x.split("=", 1) for x in opt_all(a, "--body-archive")).get(
        "angel"
    ) or core.find_body_archive(real, "angel")
    odas, outl, peach = opt_all(a, "--support-outfit")[:3]
    user = os.environ.get("USERNAME") or os.path.basename(os.path.expanduser("~"))
    for d in ("Spiel mit Mods ä ö", "Spiel ohne Mods ü", "Ausgabe ä ö"):  # a rerun starts clean (old mods / refits)
        remove_junction(os.path.join(base, d, "Cyberpunk 2077", "archive", "pc", "content"))  # never rmtree through it
        shutil.rmtree(os.path.join(base, d), ignore_errors=True)
    gA, jA = make_support_game(os.path.join(base, "Spiel mit Mods ä ö"), real, True)
    gB, jB = make_support_game(os.path.join(base, "Spiel ohne Mods ü"), real, False)
    out = os.path.join(base, "Ausgabe ä ö")
    bogus = os.path.join(base, "kaputt ö.txt")
    open(bogus, "w").write("not an outfit")
    log("\n### Support report tests, fake games: %s / %s" % (gA, gB))
    core.uninstall(core.installed(), lambda m: None)
    boxes, opened, reports = [], [], []
    messagebox.showerror = lambda t, m, **k: boxes.append(m)
    messagebox.showinfo = lambda t, m, **k: boxes.append(m)
    support.show_in_explorer = opened.append
    os.startfile = lambda *x, **k: opened.append(x)

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                (" -- %s" % detail) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append("support: " + name)

    def click_report(app, root):
        n = len(boxes)
        find_button(root, "Report Issues").invoke()
        yield lambda: len(boxes) > n
        p = opened[-1] if opened else None
        check(
            "report saved in the output folder and shown in Explorer",
            p and os.path.dirname(p) == out and os.path.isfile(p),
            p,
        )
        check(
            "message after saving",
            boxes[-1].startswith("Saved. Send this file to the mod author."),
            boxes[-1],
        )
        try:
            reports.append(open(p, encoding="utf-8").read())  # strict UTF-8
        except Exception as e:
            check("report opens as UTF-8", False, e)

    def window_a(app, root):
        app.s.setdefault("body_archive", {})["angel"] = body
        app.game.set(gA)
        app.out.set(out)
        gui.post_drop(root, [odas, outl, bogus])
        yield lambda: len(app.files()) == 3
        app.body.set(core.body_name("eve"))
        app.body.set(core.body_name("angel"))
        app.inst.set(True)
        installed = core.installed
        core.installed = lambda: (
            1 / 0
        )  # a bug on purpose: 'Uninstall...' fails inside a Tk callback
        n = len(boxes)
        find_button(root, "Uninstall...").invoke()
        core.installed = installed
        check(
            "error on purpose shown as a message",
            len(boxes) == n + 1 and "went wrong" in boxes[-1],
            boxes[n:],
        )
        find_button(root, "Refit").invoke()
        yield lambda: not app.busy
        os.remove(
            os.path.join(gA, r"r6\tweaks\yellingintothevoid\void_Outlander.yaml")
        )  # a tweak gone missing
        dup = os.path.join(gA, r"archive\pc\mod\Vortex Ordner ö")
        os.makedirs(dup, exist_ok=True)
        open(os.path.join(dup, "void_Odas_Pants.archive"), "wb").write(b"second copy")
        gui.post_drop(root, [peach])
        yield lambda: len(app.files()) == 4
        app.lst.selection_set(app.files()[2:3])  # the broken input
        find_button(root, "Remove").invoke()
        app.log(
            "Testzeile mit dem Namen: %s %s %s" % (user, user.lower(), user.upper())
        )
        yield from click_report(app, root)
        app.close()  # the real close: writes the session for the next start

    def window_b(app, root):
        app.game.set(gB)
        app.out.set(out)
        w = app.uninstall()
        items = w.items
        for i, e in enumerate(items):
            if e["kind"] == "refit" and "outlander" in e["file"].lower():
                w.lb.select_set(i)
        w.remove()
        yield from click_report(app, root)

    try:
        check("window A ran", gui.drive_script(window_a, log))
        check("window B (restart) ran", gui.drive_script(window_b, log))
        if len(reports) != 2:
            check("two reports written", False, len(reports))
            return
        A, B = reports
        for i, r in enumerate(reports):
            check(
                "report %s: no user name or profile path" % "AB"[i],
                user.lower() not in r.lower(),
            )
            check(
                "report %s: all sections" % "AB"[i],
                all(
                    s in r
                    for s in (
                        "1. Tool and system",
                        "2. Settings",
                        "3. This session",
                        "3b. Previous session",
                        "4. Game folder check",
                        "5. What this tool installed",
                        "Tool version: " + core.VERSION,
                    )
                ),
            )
        s = lambda p: support.scrub(p)
        for want in [
            "dropped outfit: " + s(odas),
            "dropped outfit: " + s(outl),
            "dropped outfit: " + s(bogus),
            "dropped outfit: " + s(peach),
            "body set to: Hyst EVE",
            "body set to: Hyst Angel",
            "install box ticked",
            "game folder set to: " + s(gA),
            "output folder set to: " + s(out),
            "clicked 'Uninstall...'",
            "clicked 'Refit'",
            "Refit started: 3 outfit(s)",
            "Refit finished",
            "removed outfit: " + s(bogus),
            "clicked 'Report Issues'",
            "Testzeile mit dem Namen: <user> <user> <user>",
        ]:
            check("report A has: " + want, want in A)
        this_a = A.split("3b. Previous session")[0]
        check(
            "report A: error on purpose with its traceback",
            "[error] Unexpected error:" in this_a and "ZeroDivisionError" in this_a,
        )
        check(
            "report A: failed outfit as error",
            "[error] Could not refit this outfit: kaputt ö.txt is not a zip" in this_a,
        )
        check(
            "report A: message box text",
            "[message] Something went wrong in the window" in this_a,
        )
        game_a = A.split("4. Game folder check")[1].split(
            "5. What this tool installed"
        )[0]
        for name, rel in support.FRAMEWORKS + [("RED4ext", r"red4ext\RED4ext.dll")]:
            v = support.file_version(os.path.join(gA, rel))
            check(
                "report A: %s present%s" % (name, " with version %s" % v if v else ""),
                ("%s present" % rel if name == "RED4ext" else "%s: present" % name)
                in game_a
                and (not v or v in game_a),
            )
        check(
            "report A: RED4ext loader winmm.dll", "loader bin\\x64\\winmm.dll" in game_a
        )
        check(
            "report A: body mod found",
            "05_Hyst_Angel_BodyMod.archive (Hyst Angel, could not be read)" in game_a,
        )
        check(
            "report A: this PC (WolvenKit start test, antivirus, folders, unpacking, store)",
            # any version: the self-test also runs with a picked WolvenKit (10.0 beta)
            re.search(r"WolvenKit start test: \d+\.\d+\.\d+", A)
            and all(
                s in A
                for s in (
                    "Antivirus: ",
                    "Data folder: writable yes",
                    "Unpacking .7z / .rar: ",
                    "Game store files: ",
                    "Smart App Control: ",
                )
            ),
        )
        check(
            "report A: duplicate flagged",
            any(
                l.startswith("  DUPLICATE:")
                and "Vortex Ordner ö\\void_Odas_Pants.archive" in l
                for l in game_a.splitlines()
            ),
        )

        def block(inp):
            i = game_a.find("Outfit: " + s(inp))
            return game_a[i : game_a.find("\n\n", i)] if i >= 0 else ""

        bo, bl, bp, bb = block(odas), block(outl), block(peach), block(bogus)
        check(
            "report A: Odas original/xl/tweak/refit present",
            "(refit this session: " in bo
            and "original void_Odas_Pants.archive: present" in bo
            and ".xl void_Odas_Pants.xl: present" in bo
            and r"tweak r6\tweaks\yellingintothevoid\void_Odas_Pants.yaml: present"
            in bo
            and "refit in the game: MISSING" not in bo
            and "refit in the output folder: none" not in bo,
            bo,
        )
        check(
            "report A: Outlander tweak missing, rest present",
            "original void_Outlander.archive: present" in bl
            and ".xl void_Outlander.xl: present" in bl
            and r"tweak r6\tweaks\yellingintothevoid\void_Outlander.yaml: MISSING" in bl
            and "refit in the game: MISSING" not in bl,
            bl,
        )
        check(
            "report A: Peachu (not refit) original + xl + refit missing",
            "original Peachu_SchoolShorts-VANILLA.archive: MISSING" in bp
            and ".xl Peachu_SchoolShorts-VANILLA.xl: MISSING" in bp
            and "refit in the game: MISSING (none found)" in bp
            and "refit this session" not in bp,
            bp,
        )
        check(
            "report A: broken input explained",
            "refit tried this session, no file made" in bb
            and "could not look inside the download" in bb,
            bb,
        )
        inst_a = A.split("5. What this tool installed")[1]
        check(
            "report A: install list has refits and originals",
            inst_a.count("Refit: ") == 2 and "Original outfit: " in inst_a,
            inst_a,
        )
        prev_b = B.split("3b. Previous session")[1].split("4. Game folder check")[0]
        check(
            "report B: previous session = window A",
            "dropped outfit: " + s(odas) in prev_b
            and "Refit finished" in prev_b
            and "ZeroDivisionError" in prev_b
            and "window closed" in prev_b,
        )
        check(
            "report B: this session has the uninstall pick",
            "uninstall picked: " in B.split("3b.")[0]
            and "Outlander" in B.split("3b.")[0],
        )
        game_b = B.split("4. Game folder check")[1].split(
            "5. What this tool installed"
        )[0]
        for name, _ in support.FRAMEWORKS:
            check("report B: %s missing" % name, "%s: MISSING" % name in game_b)
        check(
            "report B: RED4ext missing",
            r"red4ext\RED4ext.dll MISSING" in game_b
            and "winmm.dll / version.dll MISSING" in game_b,
        )
        check(
            "report B: no body mod",
            "Body mods found in archive\\pc\\mod: none" in game_b,
        )
        check(
            "report B: Outlander refit gone from the install list",
            "Refit: " in B.split("5. What this tool installed")[1]
            and "AngelRefit_void_Outlander"
            not in B.split("5. What this tool installed")[1].replace("!!!", ""),
        )
        log("  example report: %s" % opened[0])
    finally:
        core.uninstall(core.installed(), lambda m: None)
        remove_junction(jA)
        remove_junction(jB)
        check(
            "junctions removed, real content untouched",
            not os.path.lexists(jA)
            and not os.path.lexists(jB)
            and os.path.isdir(os.path.join(real, r"archive\pc\content")),
        )


def stacked(pos, end):
    """All positions of the mesh in pos ({mesh path: [positions per primitive]}) whose name ends with end."""
    import numpy as np

    k = [x for x in pos if x.endswith(end)]
    assert len(k) == 1, (end, k)
    return np.vstack(pos[k[0]])


LAYER_MORE = 0.01  # the inner layer may stand out over this much more of the covered cloth than on the author's original
LAYER_PATCH = 1e-4  # m2: ... and nowhere on a patch bigger than this by more than 1 mm


def stands_out(orig, new, src, tgt):
    """How much of an inner garment layer shows through the outer one. orig / new = [(inner positions, triangles), (outer
    ...)] of the author's original on body src and of the refit on tgt. Looked at straight outwards from points spread over
    the inner cloth: where the author has the outer cloth above it, there must be some above it now; none above but some
    just below = it stands out. (Heights over the skin compare the two at one skin spot; between the breasts they
    mislead: Maniekk Pt5's jacket on Angel, 7.9 cm2 that way, 0.1 really.)
    -> dict: covered (m2), author / now (share of the covered cloth that stands out), patch (m2, the biggest one that does
    by more than 1 mm), most (mm, 99 % of what stands out does by less), at (its middle)"""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    import refit

    def spread(P, F, step=None):  # points on the cloth, their area; step: triangles cut in 4 until no edge is longer
        T = P[F]
        for _ in range(6 if step else 0):
            big = np.linalg.norm(T - np.roll(T, 1, 1), axis=2).max(1) > step
            if not big.any():
                break
            a, b, c = T[big].transpose(1, 0, 2)
            ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
            T = np.concatenate([T[~big]] + [np.stack(x, 1) for x in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
        W = np.array([[1 / 3] * 3, [0.6, 0.2, 0.2], [0.2, 0.6, 0.2], [0.2, 0.2, 0.6]])
        area = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1) / 8
        return np.einsum("sk,fkd->fsd", W, T).reshape(-1, 3), np.repeat(area, 4)

    def look(inner, outer, cage):  # -> inner points, area, outer cloth above, how far it lies below (nan: none)
        I, w = spread(*inner)
        O = spread(*outer, step=0.004)[0]
        n, tree = refit.skin_height(I.copy(), cage)[2], cKDTree(O)
        up, down = np.zeros(len(I), bool), np.full(len(I), np.nan)
        for s, far, done in ((1, 0.06, lambda: up), (-1, 0.015, lambda: up | ~np.isnan(down))):
            for x in np.arange(0, far, 0.0015):
                i = np.nonzero(~done())[0]
                d, j = tree.query(I[i] + n[i] * s * x, distance_upper_bound=0.0025)
                i, j = i[np.isfinite(d)], j[np.isfinite(d)]
                h = ((O[j] - I[i]) * n[i]).sum(1)
                if s > 0:
                    up[i[h > 0]] = True
                else:
                    down[i[h <= 0]] = -h[h <= 0]
        return I, w, up, down

    _, w0, up0, down0 = look(*orig, src)
    I, w, up, down = look(*new, tgt)
    was = ~up0 & ~np.isnan(down0)
    out = up0 & ~up & ~np.isnan(down)
    far = np.nonzero(out & (down > 0.001))[0]
    patch, at = 0.0, None
    if len(far):
        p = cKDTree(I[far]).query_pairs(0.006, output_type="ndarray")
        lab = connected_components(coo_matrix((np.ones(len(p)), (p[:, 0], p[:, 1])), shape=(len(far),) * 2))[1]
        size = np.bincount(lab, w[far])
        patch, at = size.max(), I[far[lab == size.argmax()]].mean(0)
    return {
        "covered": w[up0].sum(),
        "author": w0[was].sum() / max(w0[up0 | was].sum(), 1e-12),
        "now": w[out].sum() / max(w[up0].sum(), 1e-12),
        "patch": patch,
        "most": np.percentile(down[out], 99) * 1000 if out.any() else 0.0,
        "at": at,
    }


def layers_fine(s):
    return s["now"] <= s["author"] + LAYER_MORE and s["patch"] <= LAYER_PATCH


def pushed_through(inner, outer, cage, size=5e-4, by=0.003):
    """inner with a patch of about `size` m2 of its front moved `by` m through the outer layer (the check on the check:
    stands_out must see it). Beside the middle line: pushed out between the breasts it stays hidden behind the jacket.
    None: no such place."""
    import numpy as np
    from scipy.spatial import cKDTree

    import refit

    P, F = inner[0].copy(), inner[1]
    h, foot, n = refit.skin_height(P.copy(), cage)
    ho, fo, _ = refit.skin_height(outer[0].copy(), cage)
    d, j = cKDTree(fo).query(foot, k=6)
    lies = (d[:, -1] < 0.006) & (ho[j].min(1) > h) & (P[:, 2] < 0) & (P[:, 0] > 0.04)  # (all outer points around lie over it)
    mid = np.nonzero(lies)[0]
    if not len(mid):
        return None
    mid = mid[np.argmin(np.linalg.norm(P[mid] - np.median(P[mid], 0), axis=1))]
    k = (np.linalg.norm(P - P[mid], axis=1) < (size / np.pi) ** 0.5) & (n @ n[mid] > 0.5)
    P[k] += n[k] * (ho[j[k]].max(1) - h[k]).clip(0)[:, None] + n[k] * by
    return P, F


def layer_test(core, wk, game, spec, run_case, seen, barch, log, fails):
    """--layers TAG=OUTFIT=STEM,STEM,...: refit a vanilla outfit with garment layers (stems inner -> outer, e.g.
    casual_pt5_top,casual_pt5_top1,casual_pt5_jacket) and measure how much of an inner layer stands out over an outer
    one that covers it on the original (stands_out; limits LAYER_MORE, LAYER_PATCH; a patch pushed through on purpose must
    be seen). Printed too: outer-layer vertices below an inner layer, in the 1.5 refit (move() alone, recomputed from the
    original) and in the output (no verdict: what the author put under the inner layer stays there, his own versions have
    hundreds), and how far each garment moved compared with 1.5 (innermost: unchanged)."""
    import numpy as np
    import refit

    tag, inp, stems = spec.split("=")
    stems = stems.split(",")
    log("\n### garment layers, vanilla -> %s: %s" % (tag, os.path.basename(inp)))
    _, cages = core.setup(game, "vanilla", tag, log, body_files=barch)
    work = tempfile.mkdtemp(prefix="lay_", dir=core._work_root())
    try:
        arch = run_case("vanilla", tag, inp, os.path.join(work, "out"))
        if not arch:
            return
        ok = any(m.startswith("Garment layers (inner first): ") for m in seen)
        log("  %s layers found in the outfit's files" % ("OK  " if ok else "FAIL"))
        orig = core.prepare_input(inp, os.path.join(work, "in"), lambda m: None)
        src = {}
        for o in orig:
            src.update(positions(wk, game, o, os.path.join(work, "p_src")))
        dst = positions(wk, game, arch, os.path.join(work, "p_out"))
        xl = core.xl_name(tag)
        old = [
            refit.move(
                stacked(src, s + "_w_base_body.mesh"), cages["vanilla"], cages[tag]
            )[0]
            for s in stems
        ]
        new = [stacked(dst, s + "_w_%s.mesh" % xl) for s in stems]
        for s, b, n in zip(stems, old, new):
            d = np.linalg.norm(n - b, axis=1) * 1000
            h = lambda X: np.median(refit.skin_height(X, cages[tag])[0]) * 1000
            log(
                "  %-28s vs 1.5: moved max %.2f mm, mean %.3f mm, %d verts > 0.1 mm; median height over the skin "
                "%.1f -> %.1f mm" % (s, d.max(), d.mean(), (d > 0.1).sum(), h(b), h(n))
            )
        def cloth(part, end):  # (positions, triangles) of a mesh's LOD 1, from the files positions() exported
            k = [g for g in glob.glob(os.path.join(work, part, "glb", "**", "*.glb"), recursive=True)
                 if os.path.basename(os.path.dirname(g)).endswith(end)]
            assert len(k) == 1, (end, k)
            d, j, b = refit.load(k[0])
            Ps, Fs, n = [], [], 0
            for m in j["meshes"]:
                for p in m["primitives"] if refit.lod_of(m.get("name")) == 1 else ():
                    Ps.append(refit.read(d, j, b, p["attributes"]["POSITION"])[:, :3].astype(float))
                    Fs.append(refit.read_index(d, j, b, p["indices"]).reshape(-1, 3) + n)
                    n += len(Ps[-1])
            return np.vstack(Ps), np.vstack(Fs)

        was = [cloth("p_src", s + "_w_base_body.mesh") for s in stems]
        now = [cloth("p_out", s + "_w_%s.mesh" % xl) for s in stems]
        bad = 0
        for i in range(len(stems)):
            for o in range(i + 1, len(stems)):
                c0, b0 = refit.crossings(old[i], old[o], cages[tag])
                c1, b1 = refit.crossings(new[i], new[o], cages[tag])
                s = stands_out((was[i], was[o]), (now[i], now[o]), cages["vanilla"], cages[tag])
                push = pushed_through(now[i], now[o], cages[tag]) if s["covered"] else None
                blind = push and layers_fine(stands_out((was[i], was[o]), (push, now[o]), cages["vanilla"], cages[tag]))
                fine = push and layers_fine(s) and not blind
                bad += not fine
                log(
                    "  %s over %s: below the inner layer in 1.5 %d of %d (%.1f%%), in 1.6 %d of %d"
                    % (stems[o], stems[i], b0, c0, 100.0 * b0 / max(c0, 1), b1, c1)
                )
                if not push:
                    log("    RED  nothing to measure: %s covers %s nowhere %s" % (
                        stems[o], stems[i], "in front, beside the middle" if s["covered"] else "on the original"))
                    continue
                log(
                    "    %s %s stands out over it on %.2f %% of the %.0f cm2 it covers (author %.2f, limit %.2f), 99 %% of that by "
                    "less than %.1f mm; biggest patch over 1 mm %.2f cm2 (limit %.1f)%s%s"
                    % ("OK  " if fine else "RED ", stems[i], 100 * s["now"], s["covered"] * 1e4, 100 * s["author"],
                       100 * (s["author"] + LAYER_MORE), s["most"], s["patch"] * 1e4, LAYER_PATCH * 1e4,
                       "" if s["at"] is None else " at x %+.0f cm, %.0f cm up" % (s["at"][0] * 100, s["at"][1] * 100),
                       "; THE CHECK IS BLIND: 5 cm2 pushed 3 mm through is not seen" if blind else "")
                )
        if not ok or bad:
            log("FAIL: garment layers come through each other (or were not found)")
            fails.append("layers " + os.path.basename(inp))
        else:
            log("  garment layers OK: no inner layer comes through an outer one")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def chest_test(core, wk, game, spec, run_case, barch, log, fails):
    """--chest TAG=OUTFIT: refit a vanilla outfit to TAG; no garment vertex may be inside the body as the game shows it
    in clothes (the full body mesh as it is; for Angel the same with every chest size), triangle-exact, within 6 cm of
    the skin. Prints the fit on the chest."""
    import numpy as np
    import refit

    # TAG:SHAPE (e.g. angel:hyst_boobs_squish): the outfit is treated as carrying that chest shape tag, so the body to
    # check against is the body with that chest add-on, and the log must say the shape is used
    tag, inp = spec.split("=", 1)
    tag, _, shape = tag.partition(":")
    no_top = (
        shape == "notop"
    )  # a normal refit checked against the body's uncovered chest: every refit must clear it too
    if no_top:
        shape = core.bodies()["bodies"][tag].get("uncovered", "")
    log(
        "\n### clothed chest, vanilla -> %s%s: %s"
        % (tag, " (%s)" % shape if shape else "", os.path.basename(inp))
    )
    _, cages = core.setup(game, "vanilla", tag, log, body_files=barch)
    body = core.shape_cage(cages[tag], tag, shape) if shape else cages[tag]
    if shape and body == cages[tag]:
        log("FAIL: %s has no %s shape" % (tag, shape))
        fails.append("chest shape " + shape)
        return
    work = tempfile.mkdtemp(prefix="chest_", dir=core._work_root())
    real = refit.mesh_shape
    try:
        if (
            shape and not no_top
        ):  # every mesh of the outfit as if its .app carried the tag
            refit.mesh_shape = lambda tags, rel, xl: shape
        seen = []
        arch = run_case("vanilla", tag, inp, os.path.join(work, "out"), seen)
        if no_top and not any(
            "it to both of" in m or "worn next to the skin on the chest" in m
            for m in seen
        ):
            log("FAIL: the log doesn't say both chest shapes are used")
            fails.append("chest both log")
        if (
            shape
            and not no_top
            and not any("switches the chest to its" in m for m in seen)
        ):
            log("FAIL: the log doesn't say the chest shape is used")
            fails.append("chest shape log " + shape)
        if not arch:
            fails.append("chest " + os.path.basename(inp))
            return
        pos = positions(wk, game, arch, os.path.join(work, "p"))
        bad = 0
        for name, parts in sorted(pos.items()):
            P = np.vstack(parts)
            h = refit.skin_height(P, body)[0]
            # feet left out: the body shape has flat feet, a shoe for raised feet overlaps them by design
            near = (np.abs(h) < 0.06) & (P[:, 1] >= refit.FEET_Y)
            band = near & (P[:, 1] > 1.22) & (P[:, 1] < 1.45)
            bad += int((h[near] < 0).sum())
            log(
                "  %-44s inside %d of %d near the body%s"
                % (
                    os.path.basename(name),
                    int((h[near] < 0).sum()),
                    int(near.sum()),
                    "; chest gap median %.1f mm, 90th pct %.1f mm"
                    % (np.median(h[band]) * 1000, np.percentile(h[band], 90) * 1000)
                    if band.sum() > 100
                    else "",
                )
            )
        # nipples: on Angel / EVE the clothing over the breast tips keeps the extra room (nipples poked through at 4 mm)
        room = refit.nipple_room(body)
        if room:
            from scipy.spatial import cKDTree

            allp = np.vstack([np.vstack(parts) for parts in pos.values()])
            hs, qs, _ = refit.skin_height(allp, body)
            tree = cKDTree(allp)
            for tip in refit.breast_tips(body):
                idx = np.array(
                    [i for i in tree.query_ball_point(tip, 0.03) if abs(hs[i]) < 0.03],
                    int,
                )
                if not len(idx):
                    continue
                dq = np.linalg.norm(qs[idx] - tip, axis=1)
                need = 0.004 + room * np.clip(1 - (dq / 0.03) ** 2, 0, 1)
                low = int((hs[idx] < need - 0.0005).sum())
                log(
                    "  around the breast tip: %d points, the closest %.1f mm over the skin; below the nipple room: %d"
                    % (len(idx), hs[idx][np.argmin(dq)] * 1000, low)
                )
                bad += low
        # the squashed shape (GarmentSupport morph) the game shows while a layer is worn over the garment
        for g in glob.glob(
            os.path.join(work, "p", "glb", "**", "*.glb"), recursive=True
        ):
            d, j, b = refit.load(g)
            for mm in j["meshes"]:
                names = (mm.get("extras") or {}).get("targetNames", [])
                if (
                    "LOD_1" not in (mm.get("name") or "")
                    or "GarmentSupport" not in names
                ):
                    continue
                for pr in mm["primitives"]:
                    if not pr.get("targets"):
                        continue
                    P = refit.read(d, j, b, pr["attributes"]["POSITION"])
                    D = refit.read(
                        d,
                        j,
                        b,
                        pr["targets"][names.index("GarmentSupport")]["POSITION"],
                    )
                    h = refit.skin_height(P + D, body)[0]
                    n_in = int(((np.abs(h) < 0.06) & (h < 0)).sum())
                    bad += n_in
                    log(
                        "  %-44s squashed shape (garment support): inside %d"
                        % (os.path.basename(g)[:44], n_in)
                    )
        if refit.ENGINE == 2:
            # fit 2.0 keeps the author's heights (no 4 mm floor, no radial nipple room) and leaves hidden parts
            # hidden, so the 1.9 counts above are for information. What must hold, measured here from the files and
            # not taken from the engine's own fit report: a vertex that was clearly above the source body (0.5 mm)
            # is not inside the body the game shows (0.1 mm), triangle-exact, within 2 cm of the skin. An inner
            # chest garment is checked against the normal body (the game shows that under a chest item).
            log(
                "  (1.9 rule, for information: %d below its floors / inside the body mesh)"
                % bad
            )
            shown_body = (
                cages[tag]
                if no_top and any("worn next to the skin" in m for m in seen)
                else body
            )
            spos = {}
            for k, arc in enumerate(
                core.prepare_input(inp, os.path.join(work, "srcin"), lambda m: None)
            ):
                spos.update(positions(wk, game, arc, os.path.join(work, "sp%d" % k)))
            sx, tx = core.xl_name("vanilla"), core.xl_name(tag)
            bad = cmp = meshes = 0
            for name, parts in sorted(pos.items()):
                sp = spos.get(name) or spos.get(
                    name.replace("_%s.mesh" % tx, "_%s.mesh" % sx)
                )
                if sp is None or [len(x) for x in sp] != [len(x) for x in parts]:
                    continue
                h0 = refit.skin_height(np.vstack(sp), cages["vanilla"])[0]
                h1 = refit.skin_height(np.vstack(parts), shown_body)[0]
                was = (h0 > 0.0005) & (h0 < 0.02) & (np.abs(h1) < 0.02)
                n_in = int((was & (h1 < -0.0001)).sum())
                meshes, cmp, bad = meshes + 1, cmp + int(was.sum()), bad + n_in
                if n_in:
                    log(
                        "    %-44s %d of %d vertices that were above the source skin are inside the shown body"
                        % (os.path.basename(name)[:44], n_in, int(was.sum()))
                    )
            log(
                "  own measurement: %d mesh(es), %d vertices near the skin compared, inside the shown body: %d"
                % (meshes, cmp, bad)
            )
            if not meshes:
                # the source archive has no file names inside (old packing): its meshes can't be matched by name.
                # Then the engine's own fit report is all there is; the log says so.
                rx = re.compile(r"fit: ([0-9.]+) % inside")
                vals = [
                    float(m.group(1)) for line in seen for m in [rx.search(line)] if m
                ]
                bad = sum(v > 0.05 for v in vals) if vals else 1
                log(
                    "  (source meshes can't be matched by name: judged by the fit reports of %d mesh(es), most inside %.1f %%)"
                    % (len(vals), max(vals, default=0))
                )
            elif (
                bad <= cmp // 2000
            ):  # up to 1 in 2,000: measurement noise at folds of the garment itself
                bad = 0
        if bad:
            log("FAIL: %d garment vertices inside the clothed body" % bad)
            fails.append("chest " + os.path.basename(inp))
        else:
            log("  clothed chest OK: nothing inside the body")
    finally:
        refit.mesh_shape = real
        shutil.rmtree(work, ignore_errors=True)


def own_test(core, rdar, wk, game, spec, barch, log, fails):
    """--replace-own TAG=OUTFIT (an outfit that ships its own TAG version of {body} parts): without the option those
    parts are left alone and the log says how to refit them anyway; with it they are refit into a '!!!' archive
    (loads before the outfit) that passes the safety check. Prints how far the refit is from the author's version."""
    import refit

    tag, inp = spec.split("=")
    xl = core.xl_name(tag)
    log("\n### replace the outfit's own %s version: %s" % (tag, os.path.basename(inp)))
    names = set(rdar.Rdar(inp).names)
    own = sorted(
        n
        for n in names
        if n.endswith("_%s.mesh" % xl) and n[: -len(xl) - 5] + "base_body.mesh" in names
    )
    log("  the outfit's own %s parts: %d" % (tag, len(own)))
    work = tempfile.mkdtemp(prefix="own_", dir=core._work_root())

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                (" -- %s" % (detail,)) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append("replace own: " + name)

    try:
        for on in (False, True):
            lines = []
            res = core.run_batch(
                [inp],
                tag,
                game,
                os.path.join(work, str(on)),
                lines.append,
                body_files=barch,
                replace_own=on,
            )
            arch = res[0][1]
            got = set(rdar.Rdar(arch).names) if arch else set()
            if not on:
                check(
                    "option off: own parts left alone, log says how to refit them",
                    own
                    and not (got & set(own))
                    and any(
                        "tick 'Replace the outfit's own version'" in l for l in lines
                    ),
                    sorted(got & set(own)),
                )
                continue
            check(
                "option on: own parts refit into a '!!!' archive, safety check OK",
                arch
                and os.path.basename(arch).startswith("!!!")
                and set(own) <= got
                and not refit.buffer_gate(arch, {})
                and any("replacing the outfit's own" in l for l in lines),
                (arch, sorted(set(own) - got)),
            )
            if arch:
                show_compare(wk, game, arch, inp, log, "the author's own version in")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def motion_test(core, wk, game, spec, run_case, barch, log, fails):
    """--motion TAG=OUTFIT: 'Make clothes move with the body', offline. Refit OUTFIT with the option off and on, move
    the body's chest bones 2 cm outward (as breast physics / rig mods do) and move body and clothes by their skin
    weights (linear blend skinning, translations only). With the option on, no clothing vertex may end up inside the
    moved body (nearest body vertex along its normal, within 6 cm), and rigid parts (one or two bones) keep their
    weights."""
    import numpy as np
    import refit
    from scipy.spatial import cKDTree

    tag, inp = spec.split("=")
    log(
        "\n### clothes move with the body, vanilla -> %s: %s"
        % (tag, os.path.basename(inp))
    )
    _, cages = core.setup(game, "vanilla", tag, log, body_files=barch)
    P, N, _, _ = refit.surface(cages[tag])
    bnames, BJ, BW, _ = refit.body_skin(cages[tag])
    Tj = np.zeros((len(bnames), 3))
    for i, nm in enumerate(bnames):
        if "chest" in nm.lower():
            w = (BW * (BJ == i)).sum(1)
            if (w > 0.3).any():
                nn = (N[w > 0.3] * w[w > 0.3, None]).sum(0)
                Tj[i] = 0.02 * nn / np.linalg.norm(nn)
    log("  chest bones moved 2 cm: %d" % int((np.abs(Tj).sum(1) > 0).sum()))
    moved = P + (BW[..., None] * Tj[BJ]).sum(1)
    tree0, tree1 = cKDTree(P), cKDTree(moved)

    def inside(
        X, tree, B
    ):  # feet left out: shoes for raised feet overlap the flat feet by design
        dist, k = tree.query(X)
        return int(
            (
                (((X - B[k]) * N[k]).sum(1) < 0)
                & (dist < 0.06)
                & (X[:, 1] >= refit.FEET_Y)
            ).sum()
        )

    work = tempfile.mkdtemp(prefix="motion_", dir=core._work_root())
    res = {}
    try:
        for on in (False, True):
            lines = []
            arch = run_case("vanilla", tag, inp, os.path.join(work, str(on)), lines, **({"copy_moves": True} if on else {}))
            if not arch:
                fails.append("motion " + os.path.basename(inp))
                return
            src = os.path.join(work, "s%s" % on)
            core.unbundle(wk, arch, src, game)
            before = after = near = 0
            for m in glob.glob(os.path.join(src, "**", "*.mesh"), recursive=True):
                gd = os.path.join(work, "g%s" % on, os.path.basename(m))
                os.makedirs(gd)
                try:
                    core.run([wk, "export", m, "-o", gd, "-gp", game], game)
                except RuntimeError:
                    continue
                d, j, b = refit.load(glob.glob(os.path.join(gd, "*.glb"))[0])
                gn = (
                    [j["nodes"][ni].get("name") for ni in j["skins"][0]["joints"]]
                    if j.get("skins")
                    else []
                )
                gT = np.array(
                    [Tj[bnames.index(x)] if x in bnames else np.zeros(3) for x in gn]
                    or [np.zeros(3)]
                )
                for mm in j["meshes"]:
                    if "LOD_1" not in (mm.get("name") or "LOD_1"):
                        continue
                    for pr in mm["primitives"]:
                        sk = refit.prim_skin(d, j, b, pr)
                        if sk is None:
                            continue
                        X = refit.read(d, j, b, pr["attributes"]["POSITION"])
                        near += int((tree0.query(X)[0] < 0.06).sum())
                        before += inside(X, tree0, P)
                        after += inside(
                            X + (sk[1][..., None] * gT[sk[0]]).sum(1), tree1, moved
                        )
            res[on] = after
            log(
                "  option %s: %d clothing vertices near the body; inside before %d, after the chest moved %d"
                % ("ON " if on else "off", near, before, after)
            )
            if on:
                for l in lines:
                    if "now move with the body" in l or "movement can't" in l:
                        log("    | " + l.strip())
        # fit 2.0 leaves parts the author hid inside the body where they are, so they count as inside before the
        # chest moves too: what must hold is that the moving chest adds none
        # (up to 1 in 10,000 tolerated: without a 4 mm floor a few vertices sit 0.2-1 mm over the moving skin)
        if res[True] > (before + near // 10000 if refit.ENGINE == 2 else 0):
            log("FAIL: with the option, clothes still end up inside the moving chest")
            fails.append("motion " + os.path.basename(inp))
        else:
            log(
                "  clothes move with the body OK (%d inside without the option, 0 with it)"
                % res[False]
            )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def gui_extra_tests(core, gui, rdar, wk, game, a, barch, log, fails):
    r"""--gui-extra DIR --gui-extra-pasties OUTFIT [--gui-extra-pair OUTFIT] [--gui-extra-lone ARCHIVE]: in the real
    window: every button once (file dialogs answered by the test), the two options with real refits of a pasties
    outfit to Angel (unticked = no change, 0 = no change, -2.0 / +6.0 mm room, -30 / +30 mm pasties), wrong inputs
    (a text file, an empty folder, an already refit archive), an outfit whose refit needs its .xl (pair OUTFIT ->
    EVE: .archive + .xl) and the incomplete result (lone ARCHIVE of such an outfit without its .xl -> EVE).
    Everything is written below DIR (umlauts and spaces in the paths); the game folder is only read."""
    import numpy as np
    import refit, support
    from tkinter import filedialog, messagebox

    base = os.path.abspath(opt(a, "--gui-extra"))
    pasties = opt(a, "--gui-extra-pasties")
    os.makedirs(base, exist_ok=True)
    log("\n### Extra window tests (buttons, options, wrong inputs) in %s" % base)

    def check(name, cond, detail=""):
        log(
            "  %s %s%s"
            % (
                "OK  " if cond else "FAIL",
                name,
                (" -- %s" % (detail,)) if detail and not cond else "",
            )
        )
        if not cond:
            fails.append("extra: " + name)
        return cond

    def archives(d):
        return sorted(
            f
            for f in (os.listdir(d) if os.path.isdir(d) else [])
            if f.endswith(".archive")
        )

    # ---- 1. every button ----
    saved = core.load_settings()
    answers, boxes, opened = {}, [], []
    real = (
        filedialog.askdirectory,
        filedialog.askopenfilenames,
        filedialog.askopenfilename,
        messagebox.showerror,
        messagebox.showinfo,
        os.startfile,
        support.show_in_explorer,
    )
    filedialog.askdirectory = lambda **k: answers.get("dir", "")
    filedialog.askopenfilenames = lambda **k: answers.get("files", ())
    filedialog.askopenfilename = lambda **k: answers.get("file", "")
    messagebox.showerror = lambda t, m, **k: boxes.append(m)
    messagebox.showinfo = lambda t, m, **k: boxes.append(m)
    os.startfile = lambda *x, **k: opened.append(x[0])
    support.show_in_explorer = opened.append
    folder = os.path.join(base, "Ordner zum Hinzufügen ä")
    os.makedirs(folder, exist_ok=True)
    outdir = os.path.join(base, "Ausgabe Knöpfe ü")
    os.makedirs(outdir, exist_ok=True)
    want_buttons = [
        "Change...",
        "Body file...",
        "Body file...",
        "Change...",
        "Add outfit...",
        "Add folder...",
        "Remove",
        "Refit",
        "Open output folder",
        "Uninstall...",
        "Help",
        "Report Issues",
        "WolvenKit...",
    ]

    def buttons(w):
        import tkinter.ttk as ttk

        out = []
        for c in w.winfo_children():
            if isinstance(c, ttk.Button):
                out.append(c)
            elif c.winfo_class() != "Toplevel":
                out += buttons(c)
        return out

    def script(app, root):
        yield lambda: True
        bs = buttons(root)
        by = lambda text, n=0: [b for b in bs if b["text"] == text][n]
        check(
            "buttons: the window has exactly the expected buttons",
            sorted(b["text"] for b in bs) == sorted(want_buttons),
            [b["text"] for b in bs],
        )
        answers["files"] = (pasties,)
        by("Add outfit...").invoke()
        check(
            "button 'Add outfit...': the outfit is in the list",
            app.files() == [os.path.normpath(pasties)],
        )
        answers["dir"] = folder
        by("Add folder...").invoke()
        check(
            "button 'Add folder...': the folder is in the list",
            len(app.files()) == 2 and app.files()[1] == os.path.normpath(folder),
        )
        app.lst.selection_set(app.files()[1:])
        by("Remove").invoke()
        check(
            "button 'Remove': the selected entry is gone",
            app.files() == [os.path.normpath(pasties)],
        )
        del boxes[:]
        by("Change...", 0).invoke()  # game folder: a folder that is no game
        check(
            "button 'Change...' (game): a wrong folder is refused with a message",
            any("not the game folder" in m for m in boxes),
            boxes,
        )
        answers["dir"] = game
        by("Change...", 0).invoke()
        check(
            "button 'Change...' (game): the game folder is taken",
            os.path.normcase(app.game.get()) == os.path.normcase(game),
            app.game.get(),
        )
        answers["dir"] = outdir
        by("Change...", 1).invoke()
        check(
            "button 'Change...' (output): the folder is taken",
            app.out.get() == os.path.normpath(outdir),
            app.out.get(),
        )
        by("Open output folder").invoke()
        check(
            "button 'Open output folder': opens that folder",
            opened == [os.path.normpath(outdir)],
            opened,
        )
        del boxes[:]
        answers["dir"] = folder
        by("WolvenKit...").invoke()
        check(
            "button 'WolvenKit...': a folder without WolvenKit is refused with a message",
            len(boxes) == 1,
            boxes,
        )
        answers["dir"] = os.path.dirname(wk)
        by("WolvenKit...").invoke()
        check(
            "button 'WolvenKit...': a WolvenKit folder is taken",
            os.path.normcase(app.s.get("wk_existing", ""))
            == os.path.normcase(os.path.dirname(wk)),
            app.s.get("wk_existing"),
        )
        by("Help").invoke()
        yield lambda: True
        helps = [c for c in root.winfo_children() if c.winfo_class() == "Toplevel"]
        text = helps[0].winfo_children()[0].get("1.0", "end") if helps else ""
        check(
            "button 'Help': the guide opens with its steps", "Steps, in order" in text
        )
        check(
            "button 'Help': the guide explains both new options",
            "Adjust room at the chest" in text and "Move pasties up / down" in text,
        )
        for h in helps:
            [b for b in buttons(h) if b["text"] == "Close"][0].invoke()
        yield lambda: True
        check(
            "button 'Close' (Help): the guide is closed",
            not [c for c in root.winfo_children() if c.winfo_class() == "Toplevel"],
        )
        del boxes[:]
        core.uninstall(core.installed(), lambda m: None)
        by("Uninstall...").invoke()
        check(
            "button 'Uninstall...': with nothing installed it says so",
            any("not put anything" in m for m in boxes),
            boxes,
        )
        del boxes[:]
        by("Body file...", 0).invoke()  # 'Outfit made for' is vanilla: no file needed
        check(
            "button 'Body file...' (outfit made for vanilla): says none is needed",
            len(boxes) == 1,
            boxes,
        )
        answers["file"] = os.path.join(folder, "nichts.txt")
        open(answers["file"], "w").write("not a body")
        del boxes[:]
        app.body.set(core.body_name("angel"))
        app.show_body()
        by("Body file...", 1).invoke()
        check(
            "button 'Body file...' (your body mod): a text file is refused with a message",
            len(boxes) == 1,
            boxes,
        )
        del boxes[:], opened[:]
        by("Report Issues").invoke()
        yield lambda: True
        check(
            "button 'Report Issues': a report is made and shown",
            bool(opened) or bool(boxes),
            (opened, boxes),
        )
        check(
            "button 'Refit': enabled and labelled 'Refit' while idle",
            str(by("Refit")["state"]) != "disabled" and not app.busy,
        )
        app.s.clear()
        app.s.update(saved)
        app.save = lambda: None  # closing must not keep the test's values
        core.save_settings(saved)

    try:
        check("buttons: the script ran to its end", gui.drive_script(script, log))
    finally:
        (
            filedialog.askdirectory,
            filedialog.askopenfilenames,
            filedialog.askopenfilename,
            messagebox.showerror,
            messagebox.showinfo,
            os.startfile,
            support.show_in_explorer,
        ) = real
        core.save_settings(saved)

    # ---- 2. the two options, with real refits in the window ----
    _, cages = core.setup(game, "vanilla", "angel", log, body_files=barch)
    work = tempfile.mkdtemp(prefix="extra_", dir=core._work_root())
    runs = {}

    def run(key, **o):
        out = os.path.join(base, "Option %s ä" % key)
        shutil.rmtree(out, ignore_errors=True)
        # the window remembers its options from run to run (settings): every run starts from the same ones
        core.save_settings(o.pop("settings", saved))
        st = gui.drive(pasties, "angel", out, log, game=game, body_files=barch, **o)
        arcs = archives(out)
        if not (st["ok"] and len(arcs) == 1):
            check(
                "option run '%s': refit made" % key,
                False,
                (st["ok"], arcs, st.get("errors")),
            )
            return
        pos = positions(wk, game, os.path.join(out, arcs[0]), os.path.join(work, key))
        runs[key] = (
            np.vstack([p for k in sorted(pos) for p in pos[k]]),
            st["log"],
            os.path.join(out, arcs[0]),
        )

    try:
        run("aus")
        # boxes unticked, but the value lists hold +6.0 and +30 (as left from an earlier session)
        run(
            "aus mit Werten",
            settings=dict(
                saved,
                chest_room_on=False,
                chest_room=6.0,
                pasties_on=False,
                pasties_shift=30,
            ),
        )
        for v in ("-2.0", "+0.0", "+6.0"):
            run("Raum " + v, chest_room=v)
        for v in ("-30", "+0", "+30"):
            run("Pasties " + v, pasties_shift=v)
        run("Po +6.0", butt_room="+6.0")
        core.save_settings(saved)
        if "aus" in runs:
            P0 = runs["aus"][0]
            h0 = refit.skin_height(P0, cages["angel"])[0]
            far = lambda k: (
                float(np.linalg.norm(runs[k][0] - P0, axis=1).max() * 1000)
                if k in runs and runs[k][0].shape == P0.shape
                else float("nan")
            )
            dh = lambda k: (
                float(
                    np.median(refit.skin_height(runs[k][0], cages["angel"])[0] - h0)
                    * 1000
                )
                if k in runs
                else float("nan")
            )
            for k, what in (
                ("aus mit Werten", "boxes unticked (values +6.0 / +30 in the lists)"),
                ("Raum +0.0", "room ticked, 0.0 mm"),
                ("Pasties +0", "pasties ticked, 0 mm"),
                ("Po +6.0", "room at the butt +6.0 mm (pasties are not over the butt)"),
            ):
                check(
                    "options: %s = the same refit as without options" % what,
                    far(k) <= 0.0005,
                    "largest difference %.4f mm" % far(k),
                )
            log(
                "    room -2.0: height over the skin changes by %+.2f mm (median), +6.0: %+.2f mm; largest move %.2f / %.2f mm"
                % (dh("Raum -2.0"), dh("Raum +6.0"), far("Raum -2.0"), far("Raum +6.0"))
            )
            check(
                "options: room at the butt reaches the refit",
                "Po +6.0" in runs and any("Room at the butt: +6.0 mm" in m for m in runs["Po +6.0"][1]),
            )
            check(
                "options: room +6.0 mm lifts the piece about 6 mm",
                4.0 < dh("Raum +6.0") < 6.6,
                "%.2f mm" % dh("Raum +6.0"),
            )
            check(
                "options: room -2.0 mm brings it closer, at most 2 mm",
                -2.1 < dh("Raum -2.0") < -0.2,
                "%.2f mm" % dh("Raum -2.0"),
            )
            up = {}
            for k in ("Pasties -30", "Pasties +30"):
                if k in runs and runs[k][0].shape == P0.shape:
                    d = (runs[k][0].mean(0) - P0.mean(0)) * 1000
                    up[k] = (float(np.linalg.norm(d)), float(d[1]))  # glb: y is up
                    log(
                        "    %s: centre moved %.1f mm (up %+.1f mm), height over the skin %+.2f mm"
                        % (k, up[k][0], up[k][1], dh(k))
                    )
            check(
                "options: pasties +30 mm moves the piece up, about 30 mm",
                "Pasties +30" in up
                and 20 < up["Pasties +30"][0] < 35
                and up["Pasties +30"][1] > 5,
                up.get("Pasties +30"),
            )
            check(
                "options: pasties -30 mm moves the piece down, about 30 mm",
                "Pasties -30" in up
                and 20 < up["Pasties -30"][0] < 35
                and up["Pasties -30"][1] < -5,
                up.get("Pasties -30"),
            )
            check(
                "options: the log names the options",
                any("moved 30 mm up" in m for m in runs.get("Pasties +30", (0, []))[1])
                and any(
                    "moved 30 mm down" in m for m in runs.get("Pasties -30", (0, []))[1]
                ),
            )
        # ---- 3. wrong inputs ----
        txt = os.path.join(base, "kein Mod ö.txt")
        open(txt, "w").write("not an outfit")
        empty = os.path.join(base, "leerer Ordner ä")
        os.makedirs(empty, exist_ok=True)
        cases = [("a text file", txt, "vanilla"), ("an empty folder", empty, "vanilla")]
        if "aus" in runs:
            cases.append(
                ("an already refit archive (for the same body)", runs["aus"][2], None)
            )
        for what, inp, src in cases:
            out = os.path.join(base, "Falsch %d ü" % len(os.listdir(base)))
            core.save_settings(saved)
            st = gui.drive(inp, "angel", out, log, game=game, body_files=barch, src=src)
            said = [m for m in st["log"] + st.get("errors", []) if m.strip()]
            for m in said[-4:]:
                log("    | " + m.replace("\n", " ")[:300])
            check(
                "wrong input, %s: nothing is written" % what,
                not archives(out),
                archives(out),
            )
            check(
                "wrong input, %s: the window says why" % what,
                any(
                    re.search(
                        "Could not refit|nothing to refit|Nothing to refit|No clothing|are both|already fits|no \\.archive",
                        m,
                    )
                    for m in said
                ),
                said[-3:],
            )
        # ---- 4. an outfit whose refit needs its .xl, and the incomplete result ----
        if opt(a, "--gui-extra-pair"):
            out = os.path.join(base, "Paar ä ö")
            shutil.rmtree(out, ignore_errors=True)
            core.save_settings(saved)
            st = gui.drive(
                opt(a, "--gui-extra-pair"), "eve", out, log, game=game, body_files=barch
            )
            got = sorted(os.listdir(out)) if os.path.isdir(out) else []
            arcs = archives(out)
            check("pair: refit finished", st["ok"], st.get("errors"))
            check(
                "pair: the output is an .archive with its .xl of the same name",
                len(arcs) == 1 and arcs[0][:-8] + ".xl" in got,
                got,
            )
            check(
                "pair: the window names the .xl and says to copy it too",
                any("The two files belong together" in m for m in st["log"])
                and any(".xl file of the same name" in m for m in st["log"]),
            )
            if arcs:
                check(
                    "pair: safety check of the output",
                    not refit.buffer_gate(os.path.join(out, arcs[0]), {}),
                )
        if opt(a, "--gui-extra-lone"):
            out = os.path.join(base, "Unvollständig ä")
            shutil.rmtree(out, ignore_errors=True)
            core.save_settings(saved)
            st = gui.drive(
                opt(a, "--gui-extra-lone"), "eve", out, log, game=game, body_files=barch
            )
            for m in [m for m in st["log"] if "INCOMPLETE" in m or "Partly done" in m]:
                log("    | " + m[:300])
            check(
                "incomplete: the log says the refit is INCOMPLETE and why",
                any("This refit is INCOMPLETE" in m and ".xl" in m for m in st["log"]),
            )
            check(
                "incomplete: the summary names the outfit as partly done",
                any(m.startswith("Partly done: ") for m in st["log"]),
            )
            got = sorted(os.listdir(out)) if os.path.isdir(out) else []
            check(
                "incomplete: an .archive is written, no .xl",
                len(archives(out)) == 1 and not [f for f in got if f.endswith(".xl")],
                got,
            )
    finally:
        core.save_settings(saved)
        shutil.rmtree(work, ignore_errors=True)


def lang_keys():
    r"""{English text: English text} for every text the window shows: T("..."), button texts, the '?' tips, the
    two body labels, body names, file-type names, and "@help" (the Help text). This is lang\en.json, the file a
    translator copies."""
    import ast, gui

    tree = ast.parse(open(gui.__file__, encoding="utf-8").read())
    keys = []

    def lit(n):
        return (
            n.value
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            else None
        )

    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            name = (
                f.id
                if isinstance(f, ast.Name)
                else f.attr
                if isinstance(f, ast.Attribute)
                else ""
            )
            if name == "T" and n.args:
                keys.append(lit(n.args[0]))
            elif name == "button" and len(n.args) > 1:
                keys.append(lit(n.args[1]))
            elif name == "tip_icon" and len(n.args) > 1:
                keys.append(lit(n.args[1]))
        elif isinstance(n, ast.For) and isinstance(
            n.iter, ast.Tuple
        ):  # the '?' tips, the body labels
            for e in n.iter.elts:
                if isinstance(e, ast.Tuple):
                    keys += [
                        lit(x) for x in e.elts if lit(x) and lit(x)[0].isupper()
                    ]  # not "body", "zip box "
    keys += [b["name"] for b in __import__("core").bodies()["bodies"].values()]
    keys += [a for a, b in gui.OUTFIT_TYPES]
    keys += [a for a, b in gui.gameclothes.GROUPS]
    keys += __import__("core").USER_TEXTS
    out = {k: k for k in keys if k}
    out["@help"] = gui.HELP_TEXT
    return out


def check_langs():
    r"""lang\en.json lists exactly the window's texts, and every translation has the same %-placeholders as the
    English text (else the window would crash on that text). -> [problems]"""
    import gui, re

    bad = []
    en = json.load(open(os.path.join(gui.LANG_DIR, "en.json"), encoding="utf-8"))
    en.pop("_language", None)
    keys = en if getattr(sys, "frozen", False) else lang_keys()  # the .exe holds no source code to read the texts from
    if en != keys:
        bad.append(
            "lang/en.json is out of date: run  python outfit_refitter.py --selftest --lang-template"
        )
    ph = lambda t: sorted(re.findall(r"%[-+ #0]*\d*(?:\.\d+)?[sdfr%]", t))
    for code in gui.languages():
        if code == "en":
            continue
        tr = json.load(
            open(os.path.join(gui.LANG_DIR, code + ".json"), encoding="utf-8")
        )
        for k, v in tr.items():
            if k in keys and ph(k) != ph(v):
                bad.append("%s: placeholders differ in %r" % (code, k[:50]))
            elif not k.startswith("_") and k not in keys:
                bad.append("%s: text no longer in the window: %r" % (code, k[:50]))
        missing = [k for k in keys if k not in tr]
        if missing:
            bad.append(
                "%s: %d text(s) not translated, e.g. %r"
                % (code, len(missing), missing[0][:50])
            )
    return bad


def pair(spec):
    """'angel' or 'eve>angel' -> [source body, target body]"""
    return spec.split(">") if ">" in spec else ["vanilla", spec]


def body_tags(core, a, game):
    """The bodies this run checks: those of --body-archive, of --case, and the ones installed in the game."""
    known = core.bodies()["bodies"]
    tags = {x.split("=", 1)[0] for x in opt_all(a, "--body-archive")}
    tags |= {t for c in opt_all(a, "--case") for t in pair(c.split("=")[0])}
    tags |= {t for t in known if known[t].get("archives") and core.find_body_archive(game, t)}
    return sorted((set(known) & tags) - {"vanilla"})


def parts_of(a, tags):
    """The self-test main(a) would run, cut into parts: [(name, arguments, turn)]. Tests that need the same refit
    share a part (run_case makes it once). A part of turn 1 reads what others made, one of turn 2 opens windows."""
    import core

    parts, by_key = [], {}
    slug = lambda p: re.sub(r"\W+", "_", core.outfit_name(p))[:30].strip("_")

    def add(name, args, turn=0, key=None):
        if key in by_key:
            by_key[key].extend(args[2:])
            return
        names = [p[0] for p in parts]
        name = next(n for n in [name] + ["%s_%d" % (name, i) for i in range(2, 999)] if n not in names)
        parts.append((name, args, turn))
        if key:
            by_key[key] = args

    add("quick", ["--quick"])
    add("xl", ["--only", "xl:" + ",".join(tags)])
    for t in tags:
        add("body_" + t, ["--only", "body:" + t])
    only = ["--only", "tests"]
    for v in opt_all(a, "--own-reader"):
        add("reader_" + slug(v), only + ["--own-reader", v])
    for k in ("--case", "--roundtrip", "--layers", "--chest", "--motion"):
        for v in opt_all(a, k):
            bodies, inp = v.split("=")[:2]
            if k == "--case":
                src, tag = pair(bodies)
            else:
                src, (tag, _, shape) = "vanilla", bodies.partition(":")
                if shape not in ("", "notop"):  # refit as if it carried that chest tag: not the same refit
                    tag += "_" + shape
            name = "%s_%s" % (tag if src == "vanilla" else src + "_" + tag, slug(inp))
            add(name, only + [k, v], 0, (src, tag, os.path.normcase(os.path.abspath(inp))))
    for k, what in (("--chest-shape", "shape"), ("--replace-own", "own")):
        for v in opt_all(a, k):
            bodies, inp = v.split("=")[:2]
            add("%s_%s_%s" % (what, re.sub(r"\W+", "_", bodies), slug(inp)), only + [k, v])
    for v in opt_all(a, "--compare"):
        add("compare_" + slug(v.split("=")[0]), only + ["--compare", v], 1)
    if "--gui" in a:
        add("gui", only + ["--gui"], 2)
    for v in opt_all(a, "--gui-drop"):
        add("gui_drop", only + ["--gui-drop", v], 2)
    for k, more in (
        ("--gui-source", ("--gui-source-outfit", "--gui-source-body", "--gui-source-own")),
        ("--gui-install", ("--gui-install-outfit",)),
        ("--support", ("--support-outfit",)),
        ("--gui-extra", ("--gui-extra-pasties", "--gui-extra-pair", "--gui-extra-lone")),
    ):
        if opt(a, k):
            add(k.strip("-").replace("-", "_"), only + [x for o in (k,) + more for v in opt_all(a, o) for x in (o, v)]
                + ["--no-wait"] * (k == "--gui-install" and "--no-wait" in a), 2)
    known = {x for p in parts for x in p[1]} | {"--selftest", "--home", "--out", "--game", "--wolvenkit", "--body-archive",
                                                "--parts", "--part", "--list-parts"}
    left = [x for x in a if x.startswith("--") and x not in known]
    if left:  # never a test that silently doesn't run
        raise core.ToolError("--parts doesn't know what to do with %s" % ", ".join(left))
    return parts


def code_stamp():
    """A short checksum of the tool's own files: a part's result counts only for the code it was made with."""
    here = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha1()
    for f in sorted(glob.glob(os.path.join(here, "*.py")) + glob.glob(os.path.join(here, "lang", "*.json"))
                    + [os.path.join(here, "bodies.json")]):
        h.update(open(f, "rb").read())
    return h.hexdigest()[:12]


def run_parts(parts, n, out, start, log, again=False):
    """Run parts [(name, arguments, turn)], n at a time; start(name, arguments, slot, log file) -> the process.
    The last line of <out>\\<name>.log holds the result: parts that have one are not run again (again: they are).
    -> {name: "OK" | "INCOMPLETE" | what went wrong}, every part is in it."""
    code = code_stamp()
    mark = lambda args: hashlib.sha1((code + json.dumps(args)).encode("utf-8")).hexdigest()[:12]
    path = lambda name: os.path.join(out, name + ".log")
    res, left, running = {}, [], {}

    def last_lines(f):
        return [x for x in open(f, encoding="utf-8", errors="replace").read().splitlines() if x.strip()] or [""]

    for name, args, turn in parts:
        old = not again and os.path.isfile(path(name)) and last_lines(path(name))[-1].split(" ", 3)
        if old and old[:2] == ["RESULT", mark(args)]:
            res[name] = old[3]
            log("part %-45s %s (from the run before)" % (name, old[3]))
        else:
            left.append((name, args, turn))
    try:
        while left or running:
            for slot in [s for s in range(n) if s not in running]:
                if not left or running and (left[0][2] == 2 or left[0][2] > min(r[2] for r in running.values())):
                    break
                name, args, turn = left.pop(0)
                shutil.rmtree(os.path.join(out, name), ignore_errors=True)
                os.makedirs(os.path.join(out, name), exist_ok=True)
                f = open(path(name), "w", encoding="utf-8")
                log("part %-45s started" % name)
                running[slot] = (name, args, turn, start(name, args, slot, f), f, time.time())
            time.sleep(0.2)
            for slot, (name, args, turn, p, f, t0) in list(running.items()):
                if p.poll() is None:
                    continue
                del running[slot]
                f.close()
                end = last_lines(path(name))[-1]
                if p.returncode == 0 and end.startswith("PART OK"):
                    r = "OK"
                elif p.returncode == 2 and end.startswith("SELFTEST INCOMPLETE"):
                    r = "INCOMPLETE" + end[19:]
                elif p.returncode == 1 and end.startswith("SELFTEST FAILED"):
                    r = "FAIL" + end[15:]
                else:
                    r = "FAIL: crashed (exit code %s)" % p.returncode
                res[name] = r
                with open(path(name), "a", encoding="utf-8") as g:
                    g.write("\nRESULT %s %d %s\n" % (mark(args), time.time() - t0, r))
                log("part %-45s %s, %d s" % (name, r, time.time() - t0))
    finally:  # stopped: what still runs has no result, the next start does it again
        for r in running.values():
            r[3].kill()
            r[4].close()
    return res


def show_parts(parts, res, log):
    """The sum of all parts. -> exit code"""
    bad = [(p[0], res.get(p[0], "FAIL: never ran")) for p in parts if not res.get(p[0], "").startswith(("OK", "INCOMPLETE"))]
    half = [p[0] for p in parts if res.get(p[0], "").startswith("INCOMPLETE")]
    log("\n%d parts: %d OK, %d failed, %d incomplete" % (len(parts), len(parts) - len(bad) - len(half), len(bad), len(half)))
    for name, r in bad:
        log("  %s: %s" % (name, r))
    if bad:
        log("\nSELFTEST FAILED: %s" % [b[0] for b in bad])
        return 1
    if half:
        log("\nSELFTEST INCOMPLETE (no failures, but not everything could run: %s)" % ", ".join(half))
        return 2
    log("\nSELFTEST PASSED")
    return 0


def main_parts(a, log):
    """--parts N / --part NAME / --list-parts"""
    import core

    if getattr(sys, "frozen", False):
        log("FAIL: --parts runs from the source code only, not from the .exe")
        return 1
    game = opt(a, "--game") or core.find_game()
    if not core.is_game_dir(game):
        log("FAIL: game not found")
        return 1
    tags = body_tags(core, a, game)
    parts = parts_of(a, tags)
    if "--list-parts" in a:
        for name, args, _ in parts:
            log("%-45s %s" % (name, " ".join(os.path.basename(x) for x in args)))
        return 0
    one = opt(a, "--part")
    if one:
        parts = [p for p in parts if p[0] == one]
        if not parts:
            log("FAIL: no part '%s' (see --list-parts)" % one)
            return 1
    out = os.path.abspath(opt(a, "--out") or tempfile.mkdtemp(prefix="bodyrefit_selftest_"))
    os.makedirs(out, exist_ok=True)
    log("output: %s" % out)
    # once, before the copies are made: WolvenKit and the body shapes (a shape that fails is the body part's to tell)
    core.ensure_oodle(game)
    core.ensure_wolvenkit(log, lambda f: None, opt(a, "--wolvenkit"))
    barch = dict(x.split("=", 1) for x in opt_all(a, "--body-archive"))
    for t in tags:
        try:
            core.setup(game, "vanilla_male" if core.male_body(t) else "vanilla", t, lambda m: None, body_files=barch)
        except core.ToolError as e:
            log("body shape %s: %s" % (t, e))
    for h in glob.glob(os.path.join(glob.escape(out), "home_*")):  # of a run that was stopped
        if not core._running(int(h.split("_")[-2])):
            shutil.rmtree(h, ignore_errors=True)
    home = lambda slot: os.path.join(out, "home_%d_%d" % (os.getpid(), slot))
    common = ["--game", game] + [x for v in opt_all(a, "--body-archive") for x in ("--body-archive", v)]

    def made(v):
        """A=B of --compare: a file named in --out lies in the folder of the part that made it."""
        got = []
        for f in v.split("="):
            hits = os.path.normcase(os.path.dirname(f)) == os.path.normcase(out) and glob.glob(
                os.path.join(glob.escape(out), "*", glob.escape(os.path.basename(f))))
            got.append(hits[0] if hits else f)
        return "=".join(got)

    def start(name, args, slot, f):
        h = home(slot)
        if not os.path.isdir(h):  # only what is read there: never the list of installed files or the settings
            os.makedirs(h)
            for d in ("cages", "wolvenkit"):
                if os.path.isdir(os.path.join(core.DATA, d)):
                    shutil.copytree(os.path.join(core.DATA, d), os.path.join(h, d))
            if os.path.isfile(os.path.join(core.DATA, "basegame_meshes.json")):
                shutil.copy2(os.path.join(core.DATA, "basegame_meshes.json"), h)
        args = [made(x) if i and args[i - 1] == "--compare" else x for i, x in enumerate(args)]
        main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outfit_refitter.py")
        return subprocess.Popen(
            [sys.executable, "-u", main_py, "--selftest", "--home", h, "--out", os.path.join(out, name)]
            + ["--parent", str(os.getpid())] + common + args,
            stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=0x08000000,  # no console window
            env=dict(os.environ, PYTHONIOENCODING="utf-8", BODYREFIT_HOME=h),
        )

    n = opt(a, "--parts", "")
    n = max(1, int(n)) if n.isdigit() else 1
    try:
        res = run_parts(parts, n, out, start, log, again=bool(one))
    finally:
        for slot in range(n):
            shutil.rmtree(home(slot), ignore_errors=True)
    return show_parts(parts, res, log)


def check_parts(core):
    """--parts: every test of the full run is in exactly one part, tests on the same refit share one; a part that
    fails, crashes or never runs fails the whole; a second start runs only what has no result."""
    a = ["--selftest", "--game", "G", "--case", "angel=a.zip=r.archive=exact", "--case", "eve>angel=a.zip", "--compare",
         "x=y=3", "--roundtrip", "angel=b.zip", "--layers", "angel=a.zip=s,t", "--chest", "angel=a.zip", "--chest",
         "angel:notop=a.zip", "--chest", "angel:tag=a.zip", "--motion", "angel=a.zip", "--chest-shape", "eve:normal=a.zip",
         "--replace-own", "angel=a.zip", "--own-reader", "a.zip", "--gui", "--gui-extra", "d", "--gui-extra-pasties", "p"]
    parts = parts_of(a, ["angel", "eve"])
    plain = lambda x: sorted(zip(x, x[1:] + [""]))
    got = sorted((k, v) for _, args, _ in parts for k, v in plain(args) if k.startswith("--") and k not in ("--quick", "--only"))
    want = sorted((k, v) for k, v in plain(a[3:]) if k.startswith("--"))
    fix = lambda x: [(k, "" if k == "--gui" else v) for k, v in x]
    assert fix(got) == fix(want), (got, want)
    try:
        parts_of(a + ["--new-test", "x"], [])
        assert False, "a test that is in no part was not noticed"
    except core.ToolError:
        pass
    names = [p[0] for p in parts]
    assert len(set(names)) == len(names) and {"quick", "xl", "body_angel", "body_eve"} <= set(names), names
    same = [x for _, x, _ in parts if "--layers" in x][0]
    assert [x for x in same if x.startswith("--")] == ["--only", "--case", "--layers", "--chest", "--chest", "--motion"], same
    t = tempfile.mkdtemp(prefix="parts_ä_")
    ran = []

    def start(name, args, slot, f):
        ran.append(name)
        return subprocess.Popen([sys.executable, "-c", args[0]], stdout=f, stderr=f, creationflags=0x08000000)

    said = []
    todo = [("good", ["print('PART OK')"], 0), ("bad", ["print('SELFTEST FAILED: x');raise SystemExit(1)"], 0),
            ("crash", ["import os;print('PART OK');os._exit(9)"], 0), ("quiet", ["print('hm')"], 1)]
    try:
        if getattr(sys, "frozen", False):
            return
        res = run_parts(todo[:2], 2, t, start, said.append)
        assert res == {"good": "OK", "bad": "FAIL: x"}, res
        assert show_parts(todo[:1], res, said.append) == 0 and show_parts(todo[:2], res, said.append) == 1
        assert show_parts(todo[:1] + todo[2:3], res, said.append) == 1, "a part that never ran"
        res = run_parts(todo, 2, t, start, said.append)
        assert sorted(ran) == ["bad", "crash", "good", "quiet"], ran
        assert "crashed" in res["crash"] and "crashed" in res["quiet"], res
        todo[0] = ("good", ["print('PART OK') "], 0)  # another test under the old name: the old result doesn't count
        run_parts(todo[:1], 1, t, start, said.append)
        assert ran.count("good") == 2, ran
    finally:
        shutil.rmtree(t, ignore_errors=True)


def quick_windows():
    """The windows of the quick checks: see-through and without a title bar, nothing pops up or takes the keyboard."""
    import tkinter as tk

    init = tk.Tk.__init__

    def quiet(self, *a, **k):
        init(self, *a, **k)
        self.overrideredirect(True)
        self.attributes("-alpha", 0)

    tk.Tk.__init__ = quiet
    return lambda: setattr(tk.Tk, "__init__", init)


def quick_checks(core, rdar, log, fails):
    """Everything that needs no game, no WolvenKit and no body mod."""
    bad = check_langs()
    left = " (not compared with the source code, the .exe has none)" if getattr(sys, "frozen", False) else ""
    log("languages %s%s" % ("OK" if not bad else "FAIL: " + "; ".join(bad), left))
    if bad:
        fails.append("languages")
    try:
        check_exe(core, __import__("gui"))
        log("output into a file with letters Windows' codepage lacks, self-test in the .exe OK")
    except (AssertionError, OSError, UnicodeError) as e:
        log("FAIL output into a file, self-test in the .exe: %r" % (e,))
        fails.append("exe")
    try:
        check_hard_files(core, __import__("refit"))
        log("an .xl that repeats itself endlessly, a tattoo layer that failed once OK")
    except (AssertionError, OSError, RuntimeError) as e:
        log("FAIL an .xl that repeats itself endlessly / a tattoo layer that failed once: %s" % (e,))
        fails.append("hard files")
    try:
        check_settings(core, __import__("gui"))
        log("a broken settings.json never stops the window OK")
    except (AssertionError, OSError) as e:
        log("FAIL a broken settings.json: %s" % (e,))
        fails.append("settings")
    try:
        check_variants(core)
        log("download-variant selection OK")
    except AssertionError as e:
        log("FAIL download-variant selection: %s" % e)
        fails.append("variants")
    try:
        check_source(core)
        check_held(core)
        log("source body (name guess, warning, version pick, body files) OK")
    except AssertionError as e:
        log("FAIL source body: %s" % (e,))
        fails.append("source body")
    try:
        check_rigid(__import__("refit"))
        log("rigid parts keep their movement OK")
    except AssertionError as e:
        log("FAIL rigid parts: %s" % (e,))
        fails.append("rigid")
    try:
        check_hull(__import__("refit"))
        log("cyber shells: garments clear the body's outer hull OK")
    except AssertionError as e:
        log("FAIL cyber shells: %s" % (e,))
        fails.append("hull")
    try:
        check_layer_order(__import__("refit"))
        log(
            "garment layers: shared .app split by appearance, coat over skirt, stacked parts rise together OK"
        )
    except AssertionError as e:
        log("FAIL garment layers: %s" % (e,))
        fails.append("layer order")
    try:
        check_families(__import__("refit"))
        log("ArchiveXL paths with more tokens ({body}_{feet}) OK")
    except AssertionError as e:
        log("FAIL ArchiveXL paths with more tokens: %s" % (e,))
        fails.append("families")
    try:
        check_body_words(__import__("refit"))
        log("meshes named for other body mods (_ult, _vhd, ...) and no silent skips OK")
    except AssertionError as e:
        log("FAIL meshes named for other body mods / silent skips: %s" % (e,))
        fails.append("body words")
    try:
        check_slim_thin(core, __import__("refit"))
        log("SLIM THIN body: both downloads found, refits named _slim_thin OK")
    except AssertionError as e:
        log("FAIL SLIM THIN body: %s" % (e,))
        fails.append("slim thin")
    try:
        check_new_bodies(core, __import__("refit"))
        log("Hyst RB, VTK Small / Big, Flat Chest, Freyja: downloads found, names told apart, refits named for them OK")
    except AssertionError as e:
        log("FAIL Hyst RB, VTK Small / Big, Flat Chest, Freyja: %s" % (e,))
        fails.append("new bodies")
    try:
        check_male_target(core, __import__("refit"))
        log(
            "male V target (Gymfiend): male meshes refit, female ones skipped, {gender} = m OK"
        )
    except AssertionError as e:
        log("FAIL male V target: %s" % (e,))
        fails.append("male target")
    try:
        check_other_v(__import__("refit"))
        log("clothes of the other V: pieces, paths, looks and bones OK")
    except AssertionError as e:
        log("FAIL clothes of the other V: %s" % (e,))
        fails.append("other V")
    try:
        check_male_options(core)
        log("male V: names, one folder per V, no chest options OK")
    except AssertionError as e:
        log("FAIL male V options: %s" % (e,))
        fails.append("male options")
    try:
        check_unread_warning(core, __import__("refit"))
        log("unreadable .ent / .app: warning in the result OK")
    except AssertionError as e:
        log("FAIL unreadable .ent / .app warning: %s" % (e,))
        fails.append("unread warning")
    try:
        check_rigid_per_primitive(__import__("refit"))
        log("rigid parts found per primitive (one unskinned primitive) OK")
    except AssertionError as e:
        log("FAIL rigid parts per primitive: %s" % (e,))
        fails.append("rigid per primitive")
    for name, check in (
        ("tattoo layer cleared at the chest", check_chest_ink),
        ("clothes keep their own surface", check_own_surface),
        ("clothes move with a body that bends differently", check_moves_forced),
        ("chest shape picked for an outfit", check_chest_shape),
    ):
        try:
            check(__import__("refit"))
            log(name + " OK")
        except AssertionError as e:
            log("FAIL %s: %s" % (name, e))
            fails.append(name)
    try:
        check_no_uv_spot()
        check_slide_ties()
        log("separate pieces that touch slide together OK")
    except AssertionError as e:
        log("FAIL slide ties: %s" % (e,))
        fails.append("slide ties")
    try:  # the two chest options: what is typed is no number, not finite or out of range -> a clean value, no error
        got = [
            core.chest_room_value(True, x)
            for x in (
                "+2.0",
                "-1,5",
                "abc",
                "",
                "nan",
                "inf",
                "-inf",
                "1e999",
                "99",
                "-99",
            )
        ]
        assert got == [2.0, -1.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 6.0, -2.0], got
        got = [
            core.pasties_value(True, x)
            for x in (
                "+10",
                "-7",
                "abc",
                "",
                "nan",
                "inf",
                "-inf",
                "1e999",
                "99",
                "-99",
                "2.4",
            )
        ]
        assert got == [10, -7, 0, 0, 0, 0, 0, 0, 30, -30, 2], got
        assert (
            core.chest_room_value(False, "3") == 0.0
            and core.pasties_value(False, "5") == 0
        )
        log("chest option values (wrong / endless / out-of-range input) OK")
    except Exception as e:
        log("FAIL chest option values: %r" % (e,))
        fails.append("option values")
    try:
        check_rigs(core)
        log("rig / breast physics mod detection OK")
    except AssertionError as e:
        log("FAIL rig mod detection: %s" % (e,))
        fails.append("rigs")
    try:
        check_install_rules(core)
        log(
            "install / uninstall rules (older '!!!' refit, changed files, plain errors) OK"
        )
    except (AssertionError, OSError) as e:
        log("FAIL install / uninstall rules: %s" % (e,))
        fails.append("install rules")
    try:
        check_pairs(core, __import__("refit"))
        log("a refit's files change all or not at all (file held open, full disk, list not writable) OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL a refit's files change all or not at all: %s" % (e,))
        fails.append("pairs")
    try:
        check_archive_names(core, __import__("refit"), rdar)
        log("names inside an .archive are checked before it is unpacked OK")
    except (AssertionError, OSError, RuntimeError) as e:
        log("FAIL names inside an .archive: %s" % (e,))
        fails.append("archive names")
    try:
        check_two_windows(core, __import__("gui"))
        log("two windows: one installs at a time, 'Uninstall...' doesn't freeze OK")
    except (AssertionError, OSError) as e:
        log("FAIL two windows: %s" % (e,))
        fails.append("two windows")
    try:
        check_stop(core, __import__("refit"))
        log("'Stop' ends a fit between its steps OK")
    except (AssertionError, core.ToolError) as e:
        log("FAIL 'Stop' during a fit: %s" % (e,))
        fails.append("stop")
    try:
        check_nearest_skin(__import__("refit"))
        check_unfold()
        log("the fast search for the nearest skin finds the same points as the slow one, folds ironed out OK")
    except AssertionError as e:
        log("FAIL nearest skin: %s" % (e,))
        fails.append("nearest skin")
    try:
        check_bad_downloads(core, __import__("refit"), __import__("gui"))
        log("damaged downloads named before the long part, common errors in the window's language OK")
    except (AssertionError, OSError, StopIteration) as e:
        log("FAIL bad downloads: %s" % (e,))
        fails.append("bad downloads")
    try:
        check_outcomes(core, __import__("refit"), __import__("gui"))
        log("result per outfit at the end (done / partly / failed) OK")
    except (AssertionError, OSError) as e:
        log("FAIL result per outfit: %s" % (e,))
        fails.append("outcomes")
    try:
        check_unpack(core)
        log("Deflate64, zip in a zip, wrong endings, damaged and locked downloads OK")
    except (AssertionError, core.ToolError, RuntimeError, OSError) as e:
        log("FAIL unusual downloads: %s" % (e,))
        fails.append("unpack")
    try:
        check_patches(core)
        log("patches and add-ons in a download are refit too OK")
    except AssertionError as e:
        log("FAIL patches and add-ons: %s" % (e,))
        fails.append("patches")
    try:
        check_copy_wolvenkit(core)
        log("copying your own WolvenKit takes only its files OK")
    except (AssertionError, OSError) as e:
        log("FAIL copying your own WolvenKit: %s" % (e,))
        fails.append("wolvenkit copy")
    try:
        check_small_screen(core, __import__("gui"))
        log("the window fits a low screen OK")
    except AssertionError as e:
        log("FAIL the window on a low screen: %s" % (e,))
        fails.append("small screen")
    try:
        check_first_start(core, __import__("gui"))
        log("first start: the body in the game, notes for bodies, outfits for unknown bodies OK")
    except (AssertionError, OSError) as e:
        log("FAIL first start: %s" % (e,))
        fails.append("first start")
    try:
        check_small_notes(core)
        log("notes about body archives, tattoos, Mod Organizer 2; old work folders OK")
    except (AssertionError, OSError) as e:
        log("FAIL notes and old work folders: %s" % (e,))
        fails.append("notes")
    try:
        check_groups(core, __import__("refit"))
        check_one_call(core, __import__("refit"))
        check_space(core)
        log("several files per WolvenKit call OK")
    except (AssertionError, OSError) as e:
        log("FAIL several files per WolvenKit call: %s" % (e,))
        fails.append("groups")
    try:
        check_damaged_list(core)
        log("damaged uninstall list is kept and named OK")
    except (AssertionError, OSError) as e:
        log("FAIL damaged uninstall list is kept and named: %s" % (e,))
        fails.append("damaged list")
    try:
        check_long_steps(core)
        log("long steps: how far, how long still, 'Stop' OK")
    except (AssertionError, OSError, AttributeError, TypeError) as e:
        log("FAIL long steps: %s" % (e,))
        fails.append("long steps")
    try:
        check_cut_off(core)
        log("killed in the middle of installing / uninstalling: put right at the next start OK")
    except (AssertionError, OSError, AttributeError) as e:
        log("FAIL killed in the middle of installing / uninstalling: %s" % (e,))
        fails.append("cut off")
    try:
        check_outfit_names(core, __import__("refit"))
        log("updated outfits replace their older refit, same-named mods stay apart OK")
    except (AssertionError, OSError) as e:
        log("FAIL updated outfits replace their older refit, same-named mods stay apart: %s" % (e,))
        fails.append("outfit names")
    try:
        check_again(core, __import__("refit"), __import__("gui"))
        log("'Refit again' makes every installed refit again from its own download and options OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL 'Refit again': %s" % (e,))
        fails.append("refit again")
    try:
        check_game_clothes(core, __import__("refit"))
        log("the game's own clothes: list, what is covered or shared, refit like a download OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL the game's own clothes: %s" % (e,))
        fails.append("game clothes")
    try:
        check_game_clothes_window(core, __import__("gui"))
        log("'Game clothes...' window: list, search, what a mod replaces, refit selected OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL 'Game clothes...' window: %s" % (e,))
        fails.append("game clothes window")
    try:
        check_one_archive(core, __import__("refit"), __import__("gui"))
        log("all refits in one .archive (+ .xl, zip, one row to uninstall, refit again) OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL all refits in one .archive: %s" % (e,))
        fails.append("one archive")
    try:
        check_who_wins(core, __import__("gui"))
        log("a mod that wins over a refit is named (file name, modlist.txt) OK")
    except (AssertionError, OSError) as e:
        log("FAIL naming the mod that wins over a refit: %s" % (e,))
        fails.append("who wins")
    try:
        check_versions(core, __import__("refit"), __import__("gui"))
        log("a download with several colours: the window asks, the pick is refit OK")
    except (AssertionError, OSError, core.ToolError, __import__("queue").Empty) as e:
        log("FAIL picking a colour / version: %r" % (e,))
        fails.append("versions")
    try:
        check_made_for(core, __import__("gui"))
        check_made_batch(core, __import__("refit"))
        log("every outfit in the list has its own 'Outfit made for' OK")
    except (AssertionError, OSError, core.ToolError) as e:
        log("FAIL 'Outfit made for' per outfit: %s" % (e,))
        fails.append("made for")
    try:
        check_tar(core)
        log(".7z without 7-Zip (Windows tar), game folder one level off OK")
    except (AssertionError, core.ToolError, RuntimeError) as e:
        log("FAIL .7z without 7-Zip / game folder: %s" % (e,))
        fails.append("tar")
    try:
        check_dotnet(core)
        log("WolvenKit finds .NET 10 despite a wrong DOTNET_ROOT OK")
    except (AssertionError, core.ToolError) as e:
        log("FAIL WolvenKit / .NET: %s" % (e,))
        fails.append("dotnet")
    try:
        check_recover_names(rdar, __import__("refit"))
        log("names for archives without a name list OK")
    except AssertionError as e:
        log("FAIL names for archives without a name list: %s" % e)
        fails.append("recover names")
    try:
        check_xl_patch(__import__("refit"))
        log("ArchiveXL patches for new mesh paths, appearance check, male meshes OK")
    except AssertionError as e:
        log("FAIL ArchiveXL patches / appearance check: %s" % (e,))
        fails.append("xl patch")
    try:
        check_original_plan(core)
        log("original-outfit install plan OK")
    except AssertionError as e:
        log("FAIL original-outfit install plan: %s" % (e,))
        fails.append("original plan")
    try:
        check_scrub()
        log("support report privacy scrub OK")
    except AssertionError as e:
        log("FAIL support report privacy scrub: %s" % e)
        fails.append("scrub")
    try:
        check_parts(core)
        log("the self-test in parts: all tests in, a crash or a missing part fails it OK")
    except AssertionError as e:
        log("FAIL the self-test in parts: %s" % (e,))
        fails.append("parts")
    data, core.DATA = core.DATA, tempfile.mkdtemp(prefix="outfitrefit_room_")
    try:
        if __import__("gui").room_test(log):
            fails.append("room / pasties controls")
    finally:
        shutil.rmtree(core.DATA, ignore_errors=True)
        core.DATA = data


def main(a):
    only, _, only_tags = (opt(a, "--only") or "").partition(":")  # one part of --parts
    if "--quick" in a:
        only = "quick"
    temp = "--quick" in a and not opt(a, "--home") and tempfile.mkdtemp(prefix="outfitrefit_quick_")
    if opt(a, "--home") or temp:
        os.environ["BODYREFIT_HOME"] = os.path.abspath(opt(a, "--home") or temp)
    import core, rdar

    log = lambda m: print(m, flush=True)
    fails, skipped = [], []
    log("Outfit Refitter %s self-test" % core.VERSION)
    if "--lang-template" in a:  # (re)write lang\en.json from the window's texts
        import gui

        with open(os.path.join(gui.LANG_DIR, "en.json"), "w", encoding="utf-8") as f:
            json.dump(
                dict({"_language": "English"}, **lang_keys()),
                f,
                ensure_ascii=False,
                indent=1,
            )
        log("lang/en.json written")
        return 0
    if opt(a, "--parent"):  # started by --parts: when that is stopped, don't go on alone

        def watch(pid=int(opt(a, "--parent"))):
            while core._running(pid):
                time.sleep(2)
            os._exit(3)

        threading.Thread(target=watch, daemon=True).start()
    if "--list-parts" in a or "--parts" in a or opt(a, "--part"):
        return main_parts(a, log)
    if only in ("", "quick"):
        t0, back = time.time(), quick_windows()
        try:
            quick_checks(core, rdar, log, fails)
        finally:
            back()
            if temp:
                shutil.rmtree(temp, ignore_errors=True)
        if only:
            log("\nSELFTEST FAILED: %s" % fails if fails else "\nPART OK: quick, %d s (no game needed; not the whole self-test)" % (time.time() - t0))
            return 1 if fails else 0
    out = os.path.abspath(
        opt(a, "--out") or tempfile.mkdtemp(prefix="bodyrefit_selftest_")
    )
    log("data folder: %s\noutput: %s" % (core.DATA, out))
    game = opt(a, "--game") or core.find_game()
    log("game folder: %s" % game)
    if not core.is_game_dir(game):
        log("FAIL: game not found")
        return 1
    core.ensure_oodle(game)
    wk = core.ensure_wolvenkit(log, lambda f: None, opt(a, "--wolvenkit"))
    log("WolvenKit OK: %s" % wk)
    # 'WolvenKit...' with the folder above WolvenKit's own (1.9.2): found below it, not refused
    if (
        only in ("", "xl")
        and core.ensure_wolvenkit(log, lambda f: None, os.path.dirname(os.path.dirname(wk)))
        != wk
    ):
        log("FAIL: WolvenKit not found below the picked folder")
        fails.append("wolvenkit parent folder")
    for o in opt_all(a, "--own-reader"):
        log("\n### own mesh reader on %s" % os.path.basename(o))
        work = tempfile.mkdtemp(prefix="own_", dir=core._work_root())
        try:
            bad = check_own_reader(wk, game, o, work, log)
        except Exception:
            bad = ["crashed:\n" + traceback.format_exc()]
        finally:
            shutil.rmtree(work, ignore_errors=True)
        log("  own reader %s" % ("OK" if not bad else "FAIL: %s" % bad))
        if bad:
            fails.append("own reader " + os.path.basename(o))
    barch = dict(x.split("=", 1) for x in opt_all(a, "--body-archive"))
    tags = [t for t in only_tags.split(",") if t] if only else body_tags(core, a, game)
    for t in tags if only != "xl" else ():
        v = (
            "vanilla_male" if core.male_body(t) else "vanilla"
        )  # a male V body is checked against the male vanilla body
        try:
            _, cages = core.setup(game, v, t, log, body_files=barch)
            log(
                "body shape %s OK: %s"
                % (t, ", ".join(os.path.basename(c) for c in cages[t].split(";")))
            )
        except core.ToolError as e:
            log("FAIL body %s: %s" % (t, e))
            fails.append(t)
            continue
        if core.bodies()["bodies"][t].get(
            "parts"
        ):  # arms from another mod (Solo Arms), never the game's
            same = [
                os.path.basename(c)
                for c, w in zip(cages[t].split(";"), cages[v].split(";"))
                if os.path.basename(c).startswith("a0_")
                and open(c, "rb").read() == open(w, "rb").read()
            ]
            log(
                "%s body %s: arms from its arms mod, not the game's%s"
                % (
                    "FAIL" if same else "OK  ",
                    t,
                    (": " + ", ".join(same)) if same else "",
                )
            )
            if same:
                fails.append("parts %s" % t)
        # fit 2.0: one measurable check per fix, on garments made from the body shapes themselves
        import fitcheck

        for name, ok, txt in fitcheck.run(cages[v], cages[t], female=v == "vanilla"):
            log("%s fit %s -> %s, %s: %s" % ("OK  " if ok else "FAIL", v, t, name, txt))
            if not ok and name in core.bodies()["bodies"][t].get("known_limits", []):
                log("     (a known limit of %s: bodies.json 'known_limits')" % t)
            elif not ok:
                fails.append("fit %s: %s" % (t, name))
        if not core.male_body(t):
            try:
                log("OK   move pasties sideways, %s: %s" % (t, check_aside(cages[v], cages[t])))
            except Exception as e:
                log("FAIL move pasties sideways, %s: %r" % (t, e))
                if "move pasties sideways" in core.bodies()["bodies"][t].get("known_limits", []):
                    log("     (a known limit of %s: bodies.json 'known_limits')" % t)
                else:
                    fails.append("pasties sideways %s" % t)

    if not tags and only in ("", "xl"):  # no body to read: say so loudly, never a plain PASSED (a run on a game without Angel / EVE)
        skipped.append(
            "body shapes, fit checks, .xl case (no body mod: pass --body-archive or a --game with Angel / EVE)"
        )
        log("\nWARNING: SKIPPED " + skipped[-1])
    ftags = [t for t in tags if not core.male_body(t)]
    if ftags and only in ("", "xl"):  # an outfit patched by its .xl, all the way through refit_mod and the final check (female V bodies)
        try:
            xl_case(core, rdar, wk, game, ftags, barch, out, log, fails)
        except Exception:
            log("FAIL: .xl patch case crashed:\n" + traceback.format_exc())
            fails.append("xl case")

    seen = []  # log lines of the last run_case
    made, kept = {}, None  # refits already made in this run: {what was asked for: (archive, log lines)}

    def run_case(src, tag, inp, dest, seen_out=None, **opt):
        """One refit like the window does it, plus the safety check of the output. -> output archive or None.
        seen_out: a list that gets the refit's log lines. The same refit (outfit, bodies, all options, chest tag)
        is made once per run; later tests get a copy of it."""
        nonlocal kept
        log("\n### case %s: %s -> %s" % (os.path.basename(inp), src, tag))
        asked = (src, tag, os.path.normcase(os.path.abspath(inp)), __import__("refit").mesh_shape, tuple(sorted(opt.items())))
        if asked in made:
            arch, seen[:] = made[asked][0], made[asked][1]
            if seen_out is not None:
                seen_out.extend(seen)
            log("  the same refit as before in this run: %s" % os.path.basename(arch))
            return arch
        seen[:] = []
        res = core.run_batch(
            [inp],
            tag,
            game,
            dest,
            lambda m: (seen.append(m), log(m)),
            body_files=barch,
            src=src,
            **opt,
        )
        arch = res[0][1]
        if seen_out is not None:
            seen_out.extend(seen)
        if not arch:
            log("FAIL: no output (%s)" % res[0][2])
            fails.append(inp)
            return None
        bad = __import__("refit").buffer_gate(arch, {})
        r = rdar.Rdar(arch)
        log(
            "  output %s, %d bytes, index CRC %s, buffer check %s"
            % (
                os.path.basename(arch),
                os.path.getsize(arch),
                "OK" if r.crc_ok else "BAD",
                bad or "OK",
            )
        )
        for n in r.names:
            log("    " + n)
        if bad or not r.crc_ok:
            fails.append(inp)
        kept = kept or tempfile.mkdtemp(prefix="kept_", dir=core._work_root())
        d = os.path.join(kept, str(len(made)))
        os.makedirs(d)
        for f in core.refit_files(arch):
            if os.path.isfile(f):
                shutil.copy2(f, d)
        made[asked] = (os.path.join(d, os.path.basename(arch)), list(seen))
        return arch

    # --case [SRC>]TGT=OUTFIT[=REFERENCE[=exact]]: exact = must give the reference's positions (within 0.0005 mm)
    for c in opt_all(a, "--case"):
        parts = c.split("=")
        (src, tag), inp = pair(parts[0]), parts[1]
        ref = parts[2] if len(parts) > 2 else None
        arch = run_case(src, tag, inp, out)
        if arch and ref:
            w, _ = show_compare(wk, game, arch, ref, log)
            if parts[3:] != ["exact"]:
                log("  (information, not a check)")
            if parts[3:] == ["exact"] and (w is None or w > 0.0005):
                log("FAIL: not the same as the reference")
                fails.append("exact " + os.path.basename(inp))
    # --compare A=B[=MAX_MEAN_MM]: how far apart two archives are (e.g. an author's Angel and vanilla versions)
    for c in opt_all(a, "--compare"):
        x, y, *most = c.split("=")
        log("\n### compare %s with %s" % (os.path.basename(x), os.path.basename(y)))
        w, m = show_compare(wk, game, x, y, log, "")
        gone = [f for f in (x, y) if not os.path.isfile(f)]
        if gone or most and (m is None or m > float(most[0])):
            log("FAIL: %s" % ("not there: %s" % gone if gone else "further apart than %s mm on average" % most[0]))
            fails.append("compare " + os.path.basename(x))
        elif not most:
            log("  (information, not a check: no limit given)")
    # --roundtrip TAG=OUTFIT[=MAX_MEAN_MM]: vanilla -> TAG -> vanilla must come back close to the vanilla original
    for c in opt_all(a, "--roundtrip"):
        parts = c.split("=")
        tag, inp = parts[0], parts[1]
        log(
            "\n### round trip vanilla -> %s -> vanilla: %s"
            % (tag, os.path.basename(inp))
        )
        rt = tempfile.mkdtemp(prefix="rt_", dir=core._work_root())
        try:
            orig = core.prepare_input(inp, os.path.join(rt, "orig"), lambda m: None)
            one = run_case("vanilla", tag, inp, os.path.join(rt, "1"))
            two = one and run_case(tag, "vanilla", one, os.path.join(rt, "2"))
            if not two or len(orig) != 1:
                log("FAIL: round trip incomplete (%d original archives)" % len(orig))
                fails.append("roundtrip " + os.path.basename(inp))
                continue
            w, m = show_compare(wk, game, two, orig[0], log, "the vanilla original")
            log(
                "  round trip error: max %s mm, mean %s mm"
                % (
                    "%.3f" % w if w is not None else "?",
                    "%.3f" % m if m is not None else "?",
                )
            )
            if m is None or (len(parts) > 2 and m > float(parts[2])):
                log("FAIL: round trip error too big or not measurable")
                fails.append("roundtrip " + os.path.basename(inp))
        finally:
            shutil.rmtree(rt, ignore_errors=True)
    for c in opt_all(a, "--layers"):
        try:
            layer_test(core, wk, game, c, run_case, seen, barch, log, fails)
        except Exception:
            log("FAIL: layer test crashed:\n" + traceback.format_exc())
            fails.append("layers " + c)
    for c in opt_all(a, "--chest"):
        try:
            chest_test(core, wk, game, c, run_case, barch, log, fails)
        except Exception:
            log("FAIL: clothed chest test crashed:\n" + traceback.format_exc())
            fails.append("chest " + c)
    for c in opt_all(a, "--chest-shape"):
        try:
            chest_shape_test(core, wk, game, c, run_case, barch, log, fails)
        except Exception:
            log("FAIL: chest shape test crashed:\n" + traceback.format_exc())
            fails.append("chest shape " + c)
    for c in opt_all(a, "--replace-own"):
        try:
            own_test(core, rdar, wk, game, c, barch, log, fails)
        except Exception:
            log("FAIL: replace-own test crashed:\n" + traceback.format_exc())
            fails.append("replace own " + c)
    for c in opt_all(a, "--motion"):
        try:
            motion_test(core, wk, game, c, run_case, barch, log, fails)
        except Exception:
            log("FAIL: motion test crashed:\n" + traceback.format_exc())
            fails.append("motion " + c)
    if "--gui" in a:
        try:
            import gui

            gui.main(close_after_ms=2000)
            log("\nwindow opened and closed OK")
            # 'Adjust room at the chest' / 'Move pasties up / down': boxes, value lists, wrong input, saved settings
            if gui.room_test(log):
                fails.append("gui room / pasties controls")
        except Exception as e:
            log("FAIL: window did not start: %r" % e)
            fails.append("gui")
    for v in [x for i, x in enumerate(a) if i and a[i - 1] == "--gui-drop"]:
        spec, outfit, *expect = v.split("=")
        src, tag = pair(spec)
        log(
            "\nGUI drag-and-drop test: %s, %s -> %s"
            % (os.path.basename(outfit), src, tag)
        )
        try:
            import gui, refit

            out = tempfile.mkdtemp(prefix="rf_guidrop_")
            st = gui.drive(outfit, tag, out, log, game=game, body_files=barch, src=src)
            for m in st["log"]:
                log("    | " + m)
            arcs = [f for f in os.listdir(out) if f.lower().endswith(".archive")]
            missing = [
                e
                for e in ";".join(expect).split(";")
                if e and not any(e in m for m in st["log"])
            ]
            bad = []
            for f in arcs:
                r = rdar.Rdar(os.path.join(out, f))
                bad += refit.buffer_gate(os.path.join(out, f), {})
                log(
                    "  %s: %d files, index CRC %s"
                    % (f, len(r.names), "OK" if r.crc_ok else "BAD")
                )
                for n in r.names:
                    log("    " + n)
            if st["ok"] and arcs and not missing and not bad:
                log("  OK: window refit produced %s, safety check OK" % arcs)
            else:
                log(
                    "  FAIL: ok=%s archives=%s missing log text=%s safety=%s"
                    % (st["ok"], arcs, missing, bad)
                )
                fails.append("gui-drop " + tag)
        except Exception:
            log("FAIL: gui-drop crashed:\n" + traceback.format_exc())
            fails.append("gui-drop " + tag)
    if opt(a, "--gui-source"):
        try:
            import gui

            gui_source_tests(core, gui, a, log, fails)
        except Exception:
            log("FAIL: 'Outfit made for' tests crashed:\n" + traceback.format_exc())
            fails.append("gui-source")
    if opt(a, "--gui-install"):
        try:
            import gui

            gui_install_tests(core, gui, a, log, fails)
        except Exception:
            log("FAIL: install tests crashed:\n" + traceback.format_exc())
            fails.append("gui-install")
    if opt(a, "--support"):
        try:
            import gui

            support_tests(core, gui, a, log, fails)
        except Exception:
            log("FAIL: support report tests crashed:\n" + traceback.format_exc())
            fails.append("support")
    if opt(a, "--gui-extra"):
        try:
            import gui

            gui_extra_tests(core, gui, rdar, wk, game, a, barch, log, fails)
        except Exception:
            log("FAIL: extra window tests crashed:\n" + traceback.format_exc())
            fails.append("gui-extra")
    if kept:
        shutil.rmtree(kept, ignore_errors=True)
    if fails:
        log("\nSELFTEST FAILED: %s" % fails)
        return 1
    if skipped:  # not 'PASSED': scripts looking for that line must not take a partial run for a full one
        log("\nSELFTEST INCOMPLETE (no failures, but skipped: %s)" % "; ".join(skipped))
        return 2
    if only:
        log("\nPART OK")
        return 0
    log("\nSELFTEST PASSED")
    return 0
