r"""Support report: the window records what happens (in memory, always on), and 'Report Issues' writes one plain
text file with that record, the settings and a check of the game folder. No file contents, and the Windows user
name / profile path is replaced everywhere. Nothing here may crash the window: every check that fails writes its
reason into the report instead."""

import collections, fnmatch, glob, os, platform, re, shutil, subprocess, sys, tempfile, threading, time, traceback, zipfile

import core

MAX_ENTRIES = 5000  # per session; older entries are dropped
LAST, PREVIOUS = "last_session.txt", "previous_session.txt"


class Session:
    """What happened in this window: actions, log lines, errors, message boxes. Thread-safe (a lock), although the
    window only records from the Tk thread (the worker's lines arrive through the queue)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = collections.deque(maxlen=MAX_ENTRIES)
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        self.actions = 0

    def add(self, kind, text):
        with self.lock:
            self.entries.append((time.strftime("%H:%M:%S"), kind, str(text)[:8000]))
            self.actions += kind == "action"

    def text(self, kinds=None):
        with self.lock:
            entries = list(self.entries)
        out = []
        for t, kind, text in entries:
            if kinds and kind not in kinds:
                continue
            lines = text.splitlines() or [""]
            out.append("%s [%s] %s" % (t, kind, lines[0]))
            out += ["           " + l for l in lines[1:]]
        return "\n".join(out)

    def save(self):
        """Write this session to the data folder (after each refit and when the window closes)."""
        try:
            os.makedirs(core.DATA, exist_ok=True)
            p = os.path.join(core.DATA, LAST)
            with open(p + ".part", "w", encoding="utf-8") as f:
                f.write("Session started %s\n%s\n" % (self.started, self.text()))
            os.replace(p + ".part", p)
        except OSError:
            pass


def rotate_sessions():
    """New window: the session file of the last run becomes the previous one (only current + previous are kept)."""
    try:
        p = os.path.join(core.DATA, LAST)
        if os.path.isfile(p):
            os.replace(p, os.path.join(core.DATA, PREVIOUS))
    except OSError:
        pass


# ---------------- privacy ----------------


def _user_paths():
    """The profile folder in every spelling it can show up in (long, 8.3 short, either slash)."""
    paths = {os.environ.get("USERPROFILE") or "", os.path.expanduser("~")}
    for p in list(paths):
        try:
            import ctypes

            b = ctypes.create_unicode_buffer(1024)
            if p and ctypes.windll.kernel32.GetShortPathNameW(p, b, 1024):
                paths.add(b.value)
        except Exception:
            pass
    return sorted(
        (p.rstrip("\\/") for p in paths if len(p.rstrip("\\/")) > 3),
        key=len,
        reverse=True,
    )


def scrub(text):
    r"""C:\Users\<name>\... -> %USERPROFILE%\..., and the user name itself -> <user>."""
    for p in _user_paths():
        rx = r"[\\/]".join(re.escape(x) for x in re.split(r"[\\/]", p))
        text = re.sub(rx, "%USERPROFILE%", text, flags=re.I)
    names = {os.environ.get("USERNAME") or ""}
    names |= {os.path.basename(p) for p in _user_paths()}
    for n in sorted((n for n in names if n), key=len, reverse=True):
        # ponytail: a 1-2 letter name is only replaced as a whole word, or every 'a' in the report would go
        rx = (
            re.escape(n)
            if len(n) >= 3
            else r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(n)
        )
        text = re.sub(rx, "<user>", text, flags=re.I)
    return text


# ---------------- game folder check ----------------


def file_version(path):
    """'1.28.8.0' from a DLL/EXE's version resource, or None."""
    try:
        import ctypes
        from ctypes import wintypes

        v = ctypes.windll.version
        n = v.GetFileVersionInfoSizeW(path, None)
        if not n:
            return None
        buf = ctypes.create_string_buffer(n)
        if not v.GetFileVersionInfoW(path, 0, n, buf):
            return None
        p, ln = ctypes.c_void_p(), wintypes.UINT()
        if (
            not v.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(ln))
            or ln.value < 52
        ):
            return None
        ms, ls = (ctypes.c_uint32 * 4).from_address(p.value)[2:4]
        return "%d.%d.%d" % (
            ms >> 16,
            ms & 0xFFFF,
            ls >> 16,
        )  # the 4th part is often a cut-off build date
    except Exception:
        return None


def _have(game, rel):
    p = os.path.join(game, rel)
    if not os.path.isfile(p):
        return "MISSING"
    v = file_version(p)
    return "present" + (" (version %s)" % v if v else "")


FRAMEWORKS = [
    ("ArchiveXL", r"red4ext\plugins\ArchiveXL\ArchiveXL.dll"),
    ("TweakXL", r"red4ext\plugins\TweakXL\TweakXL.dll"),
    ("Codeware", r"red4ext\plugins\Codeware\Codeware.dll"),
]


def input_files(path):
    """(root, [file paths under root]) of an outfit download, without unpacking it."""
    low = path.lower()
    if os.path.isdir(path):
        return path, [os.path.join(dp, f) for dp, _, fs in os.walk(path) for f in fs]
    if low.endswith(".archive"):
        return os.path.dirname(path), [path]
    root = "\\download"  # the names inside a zip / 7z are placed under a made-up root (never touched on disk)
    if low.endswith(".zip"):
        names = [i.filename for i in zipfile.ZipFile(path).infolist() if not i.is_dir()]
    elif low.endswith((".7z", ".rar")):
        z = core.find_7z()
        if z:
            out = core.run([z, "l", "-slt", "-ba", path])
            names, cur = [], {}
            for line in out.splitlines() + [""]:
                if not line.strip():
                    if cur.get("Path") and "D" not in cur.get("Attributes", ""):
                        names.append(cur["Path"])
                    cur = {}
                elif " = " in line:
                    k, _, v = line.partition(" = ")
                    cur[k.strip()] = v
        elif core.find_tar():
            names = [
                n
                for n in core.run([core.find_tar(), "-t", "-f", path]).splitlines()
                if n.strip() and not n.endswith(("/", "\\"))
            ]
        else:
            raise core.ToolError("no 7-Zip and no Windows tar, cannot look inside")
    else:
        raise core.ToolError("not a zip, 7z, rar, folder or .archive")
    return root, [os.path.join(root, os.path.normpath(n)) for n in names]


def outfit_parts(path):
    """-> (original .archive names, .xl names, r6\\tweaks paths relative to the game) the download would install."""
    if path.lower().endswith(".gameclothes"):  # the game's own clothes
        return [], [], []
    root, files = input_files(path)
    arcs = core.choose_archives(
        [f for f in files if f.lower().endswith(".archive")], root, lambda m: None
    )
    dirs = {os.path.normcase(os.path.dirname(a)) for a in arcs}
    xls = sorted(
        os.path.basename(f)
        for f in files
        if f.lower().endswith(".xl") and os.path.normcase(os.path.dirname(f)) in dirs
    )
    if any(
        "vanilla" in x.lower() for x in xls
    ):  # e.g. a_vanilla.xl beside a_ebb.xl: only the vanilla one counts
        xls = [
            x for x in xls if "vanilla" in x.lower() or not core.VARIANT_BODY.search(x)
        ]
    tweaks = []
    for f in files:
        parts = os.path.relpath(f, root).split(os.sep)
        low = [x.lower() for x in parts]
        i = next(
            (k for k in range(len(low) - 2) if low[k : k + 2] == ["r6", "tweaks"]), None
        )
        if i is not None and low[-1].endswith((".yaml", ".yml")):
            tweaks.append(os.path.join(*parts[i:]))
    return [os.path.basename(a) for a in arcs], xls, sorted(tweaks)


def mod_files(game):
    r"""{lower-case file name: [paths relative to archive\pc\mod]} for every file under archive\pc\mod."""
    md, found = core.mod_dir(game), {}
    for dp, _, fs in os.walk(md):
        for f in fs:
            found.setdefault(f.lower(), []).append(
                os.path.relpath(os.path.join(dp, f), md)
            )
    return found


def _where(found, name):
    hits = found.get(name.lower())
    return ("present: " + ", ".join(hits)) if hits else "MISSING"


def _is_body(path):
    """Does this .archive hold the female body mesh (a body mod), not just a body-like name (refits, bodysuits)?
    -> True / False / None (can't be read: broken or cut off, worth showing)."""
    try:
        return (
            core.rdar.fnv(core.bodies()["meshes"][0]) in core.rdar.Rdar(path).hashes()
        )
    except Exception:
        return None


def check_game(game, out_dir, outfits, refits, lines):
    """Append the game folder check to lines. outfits: inputs in the list; refits: [(input, output archive)]."""
    if not core.is_game_dir(game):
        lines.append(
            "Game found: NO (no bin\\x64\\Cyberpunk2077.exe in %s)"
            % (game or "(no folder set)")
        )
        return
    v = file_version(os.path.join(game, "bin", "x64", "Cyberpunk2077.exe"))
    lines.append(
        "Game found: yes (Cyberpunk2077.exe%s)" % (", version %s" % v if v else "")
    )
    loader = [
        x
        for x in ("winmm.dll", "version.dll")
        if os.path.isfile(os.path.join(game, "bin", "x64", x))
    ]
    lines.append(
        "RED4ext: red4ext\\RED4ext.dll %s, loader bin\\x64\\%s"
        % (
            _have(game, r"red4ext\RED4ext.dll"),
            " + ".join(loader) if loader else "winmm.dll / version.dll MISSING",
        )
    )
    for name, rel in FRAMEWORKS:
        lines.append("%s: %s" % (name, _have(game, rel)))
    found = mod_files(game)
    pats = [
        (t, p)
        for t, b in core.bodies()["bodies"].items()
        for p in b.get("archives", [])
    ]
    bodies = sorted(
        {
            "%s (%s%s)" % (r, core.body_name(t), "" if ok else ", could not be read")
            for n, rels in found.items()
            for t, p in pats
            if fnmatch.fnmatch(n, p.lower())
            for r in rels
            for ok in [_is_body(os.path.join(core.mod_dir(game), r))]
            if ok is not False
        }
    )
    lines.append(
        "Body mods found in archive\\pc\\mod: %s"
        % ("; ".join(bodies) if bodies else "none")
    )
    try:
        core.rdar.init_oodle(game)  # archive name lists are Oodle-compressed
    except Exception:
        pass
    rigs = core.rig_mods(game)
    lines.append(
        "Rig / breast physics mods (change how V's body moves): %s"
        % ("; ".join(rigs) if rigs else "none")
    )
    dup = {n: r for n, r in found.items() if n.endswith(".archive") and len(r) > 1}
    lines.append(
        "Same .archive name in more than one folder: %s"
        % ("none" if not dup else "yes, see below")
    )
    for n in sorted(dup):
        lines.append("  DUPLICATE: " + ", ".join(dup[n]))
    lines.append("Load order file modlist.txt: %s" % ("none" if core.mod_list(game) is None else "yes"))
    wins = core.who_wins([os.path.join(core.mod_dir(game), e["file"]) for e in core.installed_refits(game)], game)
    lines.append("Refits another mod wins over: %s" % ("none" if not wins else "yes, see below"))
    for r, kind, by, lost, size in wins:
        lines.append("  %s: %s, %d of %d files %s" % (r, kind, lost, size, ", ".join(by)))
    done = {os.path.normcase(i): o for i, o in refits}
    for inp in list(dict.fromkeys(list(outfits) + [i for i, _ in refits])):
        lines.append("")
        key = os.path.normcase(inp)
        lines.append(
            "Outfit: %s%s"
            % (
                inp,
                ""
                if key not in done
                else "  (refit this session: %s)" % os.path.basename(done[key])
                if done[key]
                else "  (refit tried this session, no file made)",
            )
        )
        try:
            arcs, xls, tweaks = outfit_parts(inp)
            for a in arcs:
                lines.append("  original %s: %s" % (a, _where(found, a)))
            for x in xls:
                lines.append("  .xl %s: %s" % (x, _where(found, x)))
            for t in tweaks:
                exact = os.path.isfile(os.path.join(game, t))
                lines.append("  tweak %s: %s" % (t, "present" if exact else "MISSING"))
            if not (xls or tweaks):
                lines.append("  (no .xl or r6\\tweaks files in this download)")
        except Exception as e:
            lines.append("  could not look inside the download: %s" % (e,))
        out = done.get(os.path.normcase(inp))
        name = core.outfit_name(inp)
        names = (
            [os.path.basename(out)]
            if out
            else [
                pre + t.capitalize() + "Refit_" + name + ".archive"
                for t in core.bodies()["bodies"]
                for pre in ("", "!!!")
            ]
            # installed under another name (an older version of the tool)
            + [
                e["file"]
                for e in core.installed()
                if core.outfit_id(e.get("outfit")) == core.outfit_id(core.shown_name(inp))
                and e["file"].lower().endswith(".archive")
                and e.get("kind") == "refit"
            ]
        )
        hits = [n for n in names if n.lower() in found]
        if hits:
            lines.append(
                "  refit in the game: %s"
                % "; ".join(", ".join(found[n.lower()]) for n in hits)
            )
        else:
            lines.append(
                "  refit in the game: MISSING (%s)"
                % (names[0] if out else "none found")
            )
        mine = [n for n in names if os.path.isfile(os.path.join(out_dir, n))]
        lines.append("  refit in the output folder: %s" % ("; ".join(mine) or "none"))


# ---------------- this PC ----------------


def _quiet(args, timeout=30):
    """Output of a small Windows command, or the reason it failed (never raises, never waits forever)."""
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=dict(os.environ, **core._ENV),
            creationflags=0x08000000,
            stdin=subprocess.DEVNULL,
        )
        return (r.stdout + r.stderr).strip() or "exit code %d" % r.returncode
    except Exception as e:
        return "failed: %s" % (e,)


def _writable(d):
    """Can the tool create a file in folder d (made if missing)? Only for the tool's own folders."""
    try:
        os.makedirs(d, exist_ok=True)
        with tempfile.TemporaryFile(dir=d):
            pass
        return "yes"
    except OSError as e:
        return "NO (%s)" % (core.explain(e) or e)


def _free(p):
    while p and not os.path.exists(p):
        p = os.path.dirname(p) if os.path.dirname(p) != p else ""
    try:
        return "%.1f GB free" % (shutil.disk_usage(p).free / 1e9) if p else "unknown"
    except OSError:
        return "unknown"


def pc_lines(game, out, L):
    """What on this PC can stop the tool: Windows, folders, antivirus, the helper programs, the game's store and mod
    managers. Nothing personal (no PC name, no other files)."""
    import ctypes, locale, winreg

    k32 = ctypes.windll.kernel32
    L.append(
        "Windows: %s, %s; language %s, code page %d"
        % (
            platform.machine(),
            platform.version(),
            locale.windows_locale.get(k32.GetUserDefaultUILanguage(), "?"),
            k32.GetACP(),
        )
    )
    for name, d in (("Data folder", core.DATA), ("Output folder", out)):
        L.append(
            "%s: writable %s, %s, path %d characters%s"
            % (
                name,
                _writable(d) if d else "-",
                _free(d),
                len(d or ""),
                ", in OneDrive" if "onedrive" in (d or "").lower() else "",
            )
        )
    if game:
        low = game.lower()
        L.append(
            "Game drive: %s%s"
            % (
                _free(game),
                ", in a protected folder (%s)"
                % ("Program Files" if "program files" in low else "WindowsApps")
                if "program files" in low or "windowsapps" in low
                else "",
            )
        )
        L.append(
            "Game store files: %s"
            % (
                ", ".join(
                    os.path.basename(p)
                    for p in sorted(
                        glob.glob(os.path.join(game, "bin", "x64", "GameServices*.dll"))
                    )
                )
                or "none"
            )
            + (", Xbox app folder" if "xboxgames" in low else "")
        )
        L.append(
            "Vortex: %s"
            % (
                "manages archive\\pc\\mod"
                if glob.glob(
                    os.path.join(core.mod_dir(game), "__folder_managed_by_vortex")
                )
                or glob.glob(os.path.join(game, "vortex.deployment*.json"))
                else "no sign of it"
            )
        )
        oo = os.path.join(game, "bin", "x64", "oo2ext_7_win64.dll")
        cp = os.path.join(os.environ.get("LOCALAPPDATA", ""), "oo2ext_7_win64.dll")
        L.append(
            "Oodle DLL: in the game %s, copy for WolvenKit %s"
            % (
                "present" if os.path.isfile(oo) else "MISSING",
                "present"
                if os.path.isfile(cp)
                and os.path.isfile(oo)
                and os.path.getsize(cp) == os.path.getsize(oo)
                else "missing or different",
            )
        )
    L.append(
        "Mod Organizer 2: %s"
        % (
            "installed (its mods are not in the game folder), Cyberpunk instance: %s" % (core.mo2_instance() or "none found")
            if os.path.isdir(
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "ModOrganizer")
            )
            else "no sign of it"
        )
    )
    running = _quiet(["tasklist", "/FI", "IMAGENAME eq Cyberpunk2077.exe", "/NH"], 15)
    L.append(
        "Game running now: %s" % ("yes" if "Cyberpunk2077.exe" in running else "no")
    )
    L.append(
        "Unpacking .7z / .rar: %s"
        % (
            "7-Zip " + core.find_7z()
            if core.find_7z()
            else "Windows tar (no 7-Zip)"
            if core.find_tar()
            else "NOT POSSIBLE (no 7-Zip, no Windows tar)"
        )
    )
    wk = core.wk_exe()
    L.append(
        "WolvenKit start test: %s"
        % (
            _quiet([wk, "--version"], 60).replace("\n", " | ")[:600]
            if os.path.isfile(wk)
            else "not downloaded yet"
        )
    )
    av = _quiet(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct).displayName",
        ],
        30,
    )
    L.append(
        "Antivirus: %s"
        % ", ".join(l.strip() for l in av.splitlines() if l.strip())[:300]
    )
    sac = core._reg(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\CI\Policy",
        "VerifiedAndReputablePolicyState",
    )
    L.append(
        "Smart App Control: %s"
        % {
            0: "off",
            1: "ON (can block unsigned programs like this tool)",
            2: "evaluation",
        }.get(sac, "not present")
    )
    lp = core._reg(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\FileSystem",
        "LongPathsEnabled",
    )
    L.append("Long paths allowed: %s" % ("yes" if lp == 1 else "no"))


# ---------------- the report ----------------


def build(session, settings, game, out, outfits, refits):
    """The report text (already scrubbed). Every part that fails says so and the rest still comes."""
    L = []

    def part(title, fn):
        L.append("")
        L.append(title)
        L.append("-" * len(title))
        try:
            fn()
        except Exception as e:
            L.append(
                "could not check this: %s"
                % "".join(traceback.format_exception_only(type(e), e)).strip()
            )

    L.append("Outfit Refitter support report")
    L.append(
        "Send this file to the mod author. It holds no file contents; your Windows user name is replaced."
    )

    def system():
        L.append("Tool version: %s" % core.VERSION)
        L.append("Windows: %s" % platform.platform())
        L.append(
            "Python: %s, %s"
            % (
                platform.python_version(),
                "exe build" if getattr(sys, "frozen", False) else "from source",
            )
        )
        L.append("Report made: %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        L.append("Data folder: %s" % core.DATA)
        pc_lines(game, out, L)

    def setting():
        known = core.bodies()["bodies"]
        for label, key in (("Outfit made for (outfits added next)", "from"), ("Body", "body")):
            tag = settings.get(key)
            if tag:
                L.append(
                    "%s: %s" % (label, core.body_name(tag) if tag in known else tag)
                )
        for f, tag in settings.get("made", {}).items():
            L.append("Outfit made for %s: %s" % (core.body_name(tag) if tag in known else tag, os.path.basename(f)))
        for t, p in sorted(settings.get("body_archive", {}).items()):
            L.append(
                "Body file picked for %s: %s (%s)"
                % (t, p, "exists" if os.path.exists(p) else "MISSING")
            )
        L.append(
            "Install into the game: %s"
            % ("ticked" if settings.get("install") else "not ticked")
        )
        L.append(
            "Replace the outfit's own version: %s"
            % ("ticked" if settings.get("replace_own") else "not ticked")
        )
        L.append(
            "Make clothes move with the body: %s"
            % ("ticked" if settings.get("copy_moves") else "not ticked")
        )
        L.append(
            "Zip for Vortex / MO2: %s"
            % ("ticked" if settings.get("make_zip") else "not ticked")
        )
        L.append("All refits in one .archive: %s" % ("ticked" if settings.get("one_archive") else "not ticked"))
        shapes = ["%s = %s" % (core.shown_name(f), c) for f, c in (settings.get("chest") or {}).items() if c]
        L.append("Chest shape: %s" % (", ".join(shapes) or "automatic"))
        L.append("Room at the chest: %s" % ("%+.1f mm" % settings["chest_room"] if settings.get("chest_room") else "not adjusted"))
        L.append("Room at the butt: %s" % ("%+.1f mm" % settings["butt_room"] if settings.get("butt_room") else "not adjusted"))
        L.append("Move pasties up / down: %s" % ("%+d mm" % settings["pasties_shift"] if settings.get("pasties_shift") else "not moved"))
        L.append("Move pasties sideways: %s" % ("%+d mm" % settings["pasties_side"] if settings.get("pasties_side") else "not moved"))
        L.append("Output folder: %s" % out)
        L.append("Game folder: %s" % game)
        wk = core.wk_exe()
        L.append(
            "WolvenKit: %s"
            % (
                "%s (version %s)" % (wk, file_version(wk) or "unknown")
                if os.path.isfile(wk)
                else "not downloaded yet"
            )
        )
        if settings.get("wk_existing"):
            L.append(
                "WolvenKit to copy on the next refit: %s" % settings["wk_existing"]
            )
        L.append(
            ".NET runtimes (WolvenKit needs 10, 64-bit): %s"
            % (
                ", ".join(
                    "%s%s in %s" % (v, "" if x64 else " (32-bit)", r)
                    for v, r, x64 in core.net_runtimes()
                )
                or "none found"
            )
        )
        for k in ("DOTNET_ROOT", "DOTNET_ROOT_X64"):
            if os.environ.get(k):
                L.append("%s setting: %s" % (k, os.environ[k]))

    def this():
        L.append("Started: %s" % session.started)
        L.append("Errors and message boxes:")
        L.append(session.text({"error", "message"}) or "  none")
        L.append("")
        L.append("Everything, in order:")
        L.append(session.text())

    def previous():
        p = os.path.join(core.DATA, PREVIOUS)
        if not os.path.isfile(p):
            L.append("none recorded")
            return
        L.extend(
            open(p, encoding="utf-8", errors="replace")
            .read()
            .splitlines()[-MAX_ENTRIES:]
        )

    def install_list():
        lst = core.installed(L.append)
        if core.bad_list():
            L.append("a damaged list was put aside: %s" % core.bad_list())
        if not lst:
            L.append("nothing")
        for e in lst:
            L.append(
                (
                    "%s: %s  (%s, %s) %s"
                    % (
                        "Original outfit" if e.get("kind") == "original" else "Refit",
                        os.path.join(e.get("folder", ""), e.get("file", "")),
                        e.get("outfit", ""),
                        e.get("date", ""),
                        ""
                        if os.path.isfile(
                            os.path.join(e.get("folder", ""), e.get("file", ""))
                        )
                        else "-- file is GONE",
                    )
                ).rstrip()
            )

    part("1. Tool and system", system)
    part("2. Settings", setting)
    part("3. This session", this)
    part("3b. Previous session", previous)
    part("4. Game folder check", lambda: check_game(game, out, outfits, refits, L))
    part("5. What this tool installed", install_list)
    return scrub("\n".join(L) + "\n")


def write(folder, text):
    """Save the report in folder (the data folder if that fails). -> path."""
    name = "OutfitRefitter_support_%s.txt" % time.strftime("%Y-%m-%d_%H%M%S")
    for d in (folder, core.DATA):
        try:
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            return p
        except OSError:
            continue
    raise OSError("could not write the report to %s or %s" % (folder, core.DATA))


def show_in_explorer(path):
    """Open the file's folder with the file selected."""
    subprocess.Popen('explorer /select,"%s"' % path)
