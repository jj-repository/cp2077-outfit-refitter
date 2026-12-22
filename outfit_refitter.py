r"""Outfit Refitter: refit Cyberpunk 2077 clothing mods to the body mod you use.

outfit_refitter.py [outfit ...]                      open the window (files dropped on the exe are pre-added)
outfit_refitter.py --refit OUTFIT... --body angel [--from vanilla] [--body-file TAG=FILE] [--install] [--out DIR]
                   [--game DIR] [--replace-own] [--copy-moves] [--zip] [--one-archive] [--chest-room MM] [--butt-room MM]
                   [--pasties-shift MM] [--pasties-side MM] [--chest-shape natural|normal]
    --body: the body to refit to, --from: the body the outfit is made for (vanilla, angel, eve; default vanilla),
    --body-file: a body's .archive or download when it is not installed in the game,
    --replace-own: also refit parts the outfit already has a version for that body of, and replace that version,
    --copy-moves: clothing close to the body gets the body's movement (helps with rig / breast physics mods),
    --zip: also pack each refit into its own zip for Vortex / Mod Organizer 2,
    --one-archive: put the refits of all these outfits into one .archive (for yourself: it holds the clothing authors'
    meshes, don't share it without their permission),
    --chest-room: room at the chest in mm, -2 .. +6 (positive = looser, negative = tighter; default 0),
    --butt-room: room at the butt in mm, -2 .. +6 (the same as --chest-room, around the butt),
    --pasties-shift: move pasties (small chest pieces) along the skin, -30 .. +30 mm (positive = up; default 0),
    --pasties-side: the same sideways, on both breasts alike (positive = outwards, negative = towards the middle),
    --chest-shape: natural = fit the tops to the body's natural chest and let the game show it, normal = use the body's
    normal chest also for outfits made for another chest shape (default: what the outfit asks for). With it, --from may
    be the same body as --body: only the tops whose chest shape changes are refit.
outfit_refitter.py --refit-again [--body angel] [--body-file TAG=FILE] [--out DIR] [--game DIR] [--zip]
    make every refit this tool installed into the game once more (after an update of the body mod or the tool), each
    with the options it had; with --body: for that body, otherwise each for the body it has now
outfit_refitter.py --game-clothes NAME... --body angel [--list] [--new] [--covered] [--install] [the options of --refit]
    refit clothes of the game itself (female V) into one .archive. NAME: a part of the garment's name in the list, its
    kind and number (t0_005) or an item's name in the game; every garment that fits one of them is taken.
    --list: only list them (with the body mod or mod that already replaces each), --new: only those of patch 2.5,
    --covered: also refit what an installed mod already replaces (default: left to that mod).
    Clothes other people in the game wear too are never refit: theirs would change with V's.
outfit_refitter.py --selftest ...                    see selftest.py
outfit_refitter.py --version
In the windowed .exe, --refit / --selftest / --version output goes to %TEMP%\OutfitRefitter_console.log.
"""

import os, sys


def cli_refit(a):
    import core
    from selftest import opt

    from selftest import opt_all

    s = core.load_settings()
    game = opt(a, "--game") or s.get("game") or core.find_game()
    tag = opt(a, "--body", "angel")
    valued = ("--game", "--body", "--out", "--from", "--body-file", "--chest-room", "--butt-room", "--pasties-shift", "--pasties-side", "--chest-shape")
    files = [
        x
        for i, x in enumerate(a)
        if not x.startswith("--") and (i == 0 or a[i - 1] not in valued)
    ]
    body_files = dict(s.get("body_archive", {}))
    body_files.update(x.split("=", 1) for x in opt_all(a, "--body-file"))
    out = opt(a, "--out") or core.DEFAULT_OUT
    if "--refit-again" in a:
        each = {}
        for e in core.installed_refits(game, print):
            each.setdefault(opt(a, "--body") or (e.get("again") or {}).get("body", tag), []).append(e)
        res = []
        for t, es in each.items():
            res += core.refit_again(es, t, game, out, print, body_files=body_files, make_zip="--zip" in a)
        return cli_result(core, res, game)
    if "--game-clothes" in a:
        import gameclothes

        core.ensure_oodle(game)
        have, words = gameclothes.clothes(game), [w.lower() for w in files]
        have = [
            e
            for e in have
            if (not words or any(w in e["id"] or any(w in n.lower() for n in e["names"]) for w in words))
            and (e["new"] or "--new" not in a)
        ]
        if "--list" in a:
            taken = gameclothes.covered(game, [p for e in have for p in e["meshes"]], tag)
            for e in have:
                by = sorted({taken[p] for p in e["meshes"] if p in taken})
                print(
                    "%s%s%s  %s"
                    % (
                        e["id"],
                        " [2.5]" if e["new"] else "",
                        " [worn by other people too: not refit]" if not e["meshes"] else " [%s]" % ", ".join(by) if by else "",
                        "; ".join(e["names"]),
                    )
                )
            return 0
        if not have or not (words or "--new" in a):
            raise core.ToolError("Name the clothes to refit (--game-clothes --list shows them all).")
        files = [gameclothes.clothes_file([e["id"] for e in have], "--covered" in a)]
    chest = opt(a, "--chest-shape", "")
    if chest not in core.CHEST_SHAPES:
        raise core.ToolError("--chest-shape is 'natural' or 'normal', not '%s'." % chest)
    res = core.run_batch(
        files,
        tag,
        game,
        out,
        print,
        do_install="--install" in a,
        body_files=body_files,
        src=opt(a, "--from", "vanilla"),
        replace_own="--replace-own" in a,
        copy_moves="--copy-moves" in a,
        make_zip="--zip" in a,
        chest_room=core.chest_room_value(True, opt(a, "--chest-room", "0")),
        pasties_shift=core.pasties_value(True, opt(a, "--pasties-shift", "0")),
        butt_room=core.chest_room_value(True, opt(a, "--butt-room", "0")),
        chest=chest,
        one_archive="--one-archive" in a,
        pasties_side=core.pasties_value(True, opt(a, "--pasties-side", "0")),
    )
    return cli_result(core, res, game)


def cli_result(core, res, game):
    from gui import win_text

    print("\nResult for each outfit:")
    for r in res:
        kind, why = core.outcome(r)
        print("  %s: %s%s" % (kind, core.shown_name(r[0]), " - " + why if why else ""))
    for row in core.who_wins([r[1] for r in res if r[1]], game):
        print(win_text(row))
    return 0 if all(core.outcome(r)[0] in ("done", "nothing", "left out") for r in res) else 1


def main():
    a = sys.argv[1:]
    import ctypes  # below-normal priority: refitting while the game runs must not make it stutter

    ctypes.windll.kernel32.SetPriorityClass(
        ctypes.windll.kernel32.GetCurrentProcess(), 0x4000
    )
    if (sys.stdout is None or sys.stderr is None) and (
        "--selftest" in a or "--refit" in a or "--refit-again" in a or "--game-clothes" in a or "--version" in a
    ):
        # the windowed exe has no console: write the text to %TEMP%\OutfitRefitter_console.log instead
        import tempfile

        sys.stdout = sys.stderr = open(
            os.path.join(tempfile.gettempdir(), "OutfitRefitter_console.log"),
            "w",
            encoding="utf-8",
            buffering=1,
        )
    for f in (sys.stdout, sys.stderr):  # '> list.txt' has Windows' old codepage: a letter it lacks becomes '?'
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    if "--version" in a:
        import core

        print("Outfit Refitter", core.VERSION)
        return 0
    try:
        if "--selftest" in a:
            import selftest

            return selftest.main(a)
        if "--refit" in a or "--refit-again" in a or "--game-clothes" in a:
            return cli_refit([x for x in a if x != "--refit"])
    except Exception as e:  # ToolError messages are meant for people
        print("ERROR:", e)
        return 1
    import gui

    gui.main(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
