r"""Everything around the refit itself: settings, finding the game, getting WolvenKit, extracting the body shapes
from the user's own installed files, unpacking outfit downloads, installing/uninstalling refits.
No widgets here: the GUI and the --selftest both call run_batch()."""

import calendar, contextlib, filecmp, fnmatch, glob, hashlib, http.client, json, msvcrt, os, re, shutil, subprocess, struct, sys, tempfile, threading, time, urllib.request, zipfile, zlib

import rdar

APP_DIR = getattr(
    sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))
)  # PyInstaller unpack dir or source
DATA = os.environ.get("BODYREFIT_HOME") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "OutfitRefitter"
)
_OLD_DATA = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "BodyRefitter"
)
if (
    not os.environ.get("BODYREFIT_HOME")
    and not os.path.exists(DATA)
    and os.path.isdir(_OLD_DATA)
):
    try:  # the tool was called Body Refitter in 1.0: move its data folder over once
        os.rename(_OLD_DATA, DATA)
    except OSError:
        DATA = _OLD_DATA

VERSION = "2.3"  # also in version_info.txt (the exe's properties)


CHEST_SHAPES = ("", "natural", "normal")  # 'Chest shape' of an outfit: automatic, natural chest, normal chest


def pasties_value(on, text):
    """'Move pasties up / down' or 'sideways' as whole mm: 0 when the box is unticked or the text is no number; else the number
    rounded and kept within -30 .. +30."""
    if not on:
        return 0
    try:
        v = float(str(text).replace(",", ".").replace("mm", "").strip())
    except (ValueError, OverflowError):
        return 0
    if v != v or v in (float("inf"), float("-inf")):  # nan, inf: no number
        return 0
    return int(min(30, max(-30, round(v))))


def chest_room_value(on, text):
    """'Adjust room at the chest' as mm: 0.0 when the box is unticked or the text is no number; else the number
    (decimal comma allowed) rounded to 0.5 and kept within -2 .. +6."""
    if not on:
        return 0.0
    try:
        v = float(str(text).replace(",", ".").replace("mm", "").strip())
    except (ValueError, OverflowError):
        return 0.0
    if v != v or v in (float("inf"), float("-inf")):  # nan, inf: no number
        return 0.0
    return min(6.0, max(-2.0, round(v * 2) / 2))


def documents_dir():
    r"""The real Documents folder, also when OneDrive (or the user) moved it. Falls back to %USERPROFILE%\Documents,
    then to the folder the tool runs from."""
    try:
        import ctypes, uuid
        from ctypes import wintypes

        fid = uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")  # FOLDERID_Documents
        guid = (ctypes.c_byte * 16).from_buffer_copy(fid.bytes_le)
        p = ctypes.c_wchar_p()
        sh = ctypes.windll.shell32
        sh.SHGetKnownFolderPath.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        if sh.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(p)) == 0:
            d = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            if d and os.path.isdir(d):
                return d
    except Exception:
        pass
    d = os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "Documents"
    )
    if os.path.isdir(d):
        return d
    return os.path.dirname(
        sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
    )


DEFAULT_OUT = os.path.join(documents_dir(), "Outfit Refitter")

WK_VERSION = "9.1.1"
WK_URL = (
    "https://github.com/WolvenKit/WolvenKit/releases/download/%s/WolvenKit.Console-%s.zip"
    % ((WK_VERSION,) * 2)
)
WK_SHA256 = "a14eae46931251635256e7b209cd4aa998ae5039a5fbd506fefaab671bf7f451"  # from the GitHub release page
# MeshExportArgs our refit is proven with: no materials, every LOD exported (the body shape uses LOD 1)
WK_APPSETTINGS = {
    "Logging": {"LogLevel": {"Default": "Information", "Microsoft": "Warning"}},
    "XbmExportArgs": {"UncookExtension": "dds"},
    "MeshExportArgs": {"withMaterials": False, "isGLBinary": True, "lodFilter": False},
}
DOTNET_URL = "https://dotnet.microsoft.com/download/dotnet/10.0"


class ToolError(Exception):
    """A problem the user can understand and maybe fix; the message is shown as-is."""


def explain(e):
    """Plain words for Windows file errors a user can fix (access denied, disk full, path too long). -> text or
    None for anything else."""
    if isinstance(e, ToolError):
        return str(e)
    if not isinstance(e, OSError):
        return None
    f = e.filename or e.filename2 or ""
    win = getattr(e, "winerror", None)
    if isinstance(e, PermissionError) or win in (5, 32, 33):
        return (
            "Windows did not let the tool use %s. Close the game and any program that may have it open (a mod "
            "manager, WolvenKit, an archive tool, a file window) and try again. If it is in a protected folder "
            "(like Program Files), pick another output folder or install the refit yourself; an antivirus can "
            "block it too." % (f or "a file")
        )
    if e.errno == 28 or win in (39, 112):
        return "The disk is full (%s). Free some space and try again." % (
            f or "no file name"
        )
    if isinstance(e, FileNotFoundError) and len(f) >= 240 or win == 206:
        return (
            "A file path got too long for Windows (%d characters). Move the download to a short folder like "
            "C:\\Mods and try again." % len(f)
        )
    return None


def bodies():
    return json.load(open(os.path.join(APP_DIR, "bodies.json"), encoding="utf-8"))


def body_name(tag):
    return bodies()["bodies"][tag]["name"]


def xl_name(tag):
    """The ArchiveXL {body} name of a body: vanilla = base_body, Angel = angel, ..."""
    return bodies()["bodies"][tag].get("xl", tag)


def known_bodies(*use):
    """The bodies whose words in a file name count: those the window offers and those in use now. One that is still 'held'
    (bodies.json) must not change what happens for the others: 'Jacket (Fem and Male)' beside a 'Vanilla' dress is no
    version for another body. BODYREFIT_ALL_BODIES=1 offers them all."""
    every = os.environ.get("BODYREFIT_ALL_BODIES")
    return [t for t, b in bodies()["bodies"].items() if every or not b.get("held") or t in use]


def hint_rx(tag, use=()):
    """Words in a file name that mean 'made for this body'. A hint in lower case matches any case, one with capitals
    only exactly ('EVE' = the body, 'Eve' = often just a character's name). ponytail: 'vanilla' matches anywhere
    (as in 1.0-1.4, e.g. 'VanillaButt'); other hints only as a whole word, so 'eve' never matches 'Evelyn'."""
    words = "|".join(
        ("(?i:%s)" if w.islower() else "%s") % "[ _+-]?".join(map(re.escape, w.split(" ")))
        for w in bodies()["bodies"][tag].get("hints", [tag])
    )
    if tag == "vanilla":  # but not in another body's name: 'Vanilla Small', 'Big Vanilla'
        two = {tuple(re.split("[ _]?vanilla[ _]?", h)) for t in known_bodies(*use) if t != tag for h in bodies()["bodies"][t].get("hints", []) if "vanilla" in h}
        no = "".join(r"(?<!%s[ _])" % a if a else r"(?!vanilla[ _]%s(?![a-z]))" % b for a, b in sorted(two))
        return re.compile("(?i:%s)(?:%s)" % (no, words))
    return re.compile(r"(^|[^a-zA-Z])(%s)([^a-zA-Z]|$)" % words)


# ---------------- settings ----------------


def _settings_path():
    return os.path.join(DATA, "settings.json")


_SETTINGS = {  # what each one must be; anything else in the file is ignored, the window then starts with its default
    **dict.fromkeys(("game", "body", "sex", "out", "lang", "wk_existing"), str),
    **dict.fromkeys(("install", "replace_own", "move_with_body", "make_zip", "one_archive", "chest_room_on", "butt_room_on", "pasties_on"), int),
    **dict.fromkeys(("chest_room", "butt_room", "pasties_shift", "pasties_side"), (int, float, str)),
    **dict.fromkeys(("body_archive", "chest_shape"), dict),
}


def load_settings():
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return {}
    s = {k: v for k, v in s.items() if isinstance(v, _SETTINGS.get(k, object))} if isinstance(s, dict) else {}
    for k in ("body_archive", "chest_shape"):
        if k in s:
            s[k] = {a: b for a, b in s[k].items() if isinstance(b, str)}
    return s


def save_settings(s):
    os.makedirs(DATA, exist_ok=True)
    tmp = _settings_path() + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, _settings_path())  # an interrupted save never loses the settings


# ---------------- game folder ----------------


def is_game_dir(p):
    return bool(p) and os.path.isfile(
        os.path.join(p, "bin", "x64", "Cyberpunk2077.exe")
    )


def game_root(p):
    r"""The game folder for a folder the user picked one level off: 'bin\x64' or 'bin' inside it, or the Xbox app's
    outer folder (the game is in its 'Content'). -> path or None."""
    if not p:
        return None
    p = os.path.normpath(p)
    for c in (
        p,
        os.path.join(p, "Content"),
        os.path.join(p, "Cyberpunk 2077"),
        os.path.join(p, "Cyberpunk 2077", "Content"),
        os.path.dirname(p),
        os.path.dirname(os.path.dirname(p)),
    ):
        if is_game_dir(c):
            return c
    return None


def _reg(root, key, value):
    try:
        import winreg

        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def find_game():
    """Steam libraries, GOG and Epic installs, then common folders. -> path or None."""
    import winreg

    cands = []
    steam = _reg(
        winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"
    ) or _reg(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"
    )
    if steam:
        libs = [steam]
        try:
            vdf = open(
                os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8"
            ).read()
            libs += [
                p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', vdf)
            ]
        except OSError:
            pass
        cands += [
            os.path.join(l, "steamapps", "common", "Cyberpunk 2077") for l in libs
        ]
    for key in (
        r"SOFTWARE\WOW6432Node\GOG.com\Games\1423049311",
        r"SOFTWARE\GOG.com\Games\1423049311",
    ):
        cands.append(_reg(winreg.HKEY_LOCAL_MACHINE, key, "path"))
    for m in glob.glob(r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests\*.item"):
        try:
            j = json.load(open(m, encoding="utf-8"))
            if "cyberpunk" in j.get("DisplayName", "").lower():
                cands.append(j.get("InstallLocation"))
        except (OSError, ValueError):
            pass
    for drive in "CDEFGH":
        for sub in (
            r"Program Files (x86)\Steam\steamapps\common",
            r"SteamLibrary\steamapps\common",
            r"GOG Galaxy\Games",
            r"Program Files\Epic Games",
            r"Games",
            r"XboxGames",  # Xbox app / Game Pass: the game is in its Content folder
        ):
            cands.append(os.path.join(drive + ":\\", sub, "Cyberpunk 2077"))
    return next((game_root(c) for c in cands if game_root(c)), None)


def mod_dir(game):
    return os.path.join(game, "archive", "pc", "mod")


# ---------------- running tools quietly ----------------

_FLAGS = (
    0x08000000 | 0x00004000
)  # CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS (keeps a running game smooth)


def step(log, what, total=0, progress=None, a=0.0, b=0.0):
    """For a step of the work that can take long: -> tick(n), to be called often with how many of total are done (a number, or
    a function that counts them). After 15 seconds and then every now and again it says in the log how far the step is
    and about how long it still takes; progress goes from a to b. A step that can't be counted has total 0.
    tick returns the last n, so run() sees that something still happens."""
    t0 = last = time.monotonic()
    wait, seen = 15, 0

    def tick(n=0):
        nonlocal last, wait, seen
        stop_here()
        now = time.monotonic()
        if now - last < wait:
            return seen
        seen = n() if callable(n) else n
        last = time.monotonic()  # counting takes time as well
        wait = min(600, max(30, (last - t0) / 20))
        if total and progress:
            progress(a + (b - a) * min(1.0, seen / total))
        if total and 0 < seen < total:
            log(STEP_LEFT % (what, seen, total, max(1, round((last - t0) * (total - seen) / seen / 60))))
        else:
            log(STEP_ON % what)
        return seen

    return tick


def check_space(arcs, work, log):
    """Is there room for the temporary files of refitting these archives? Said before the work starts, not after hours. They are unpacked
    (about as big as the archives, 20 KB more for each file and its .json), and each mesh is there four times: its
    export, a copy, the refit one and in the packed refit (measured: Maniekk Pt5, 'Wear NPC Clothing')."""
    need = meshes = 0
    for a in arcs:
        r = rdar.Rdar(a)
        mesh = {rdar.fnv(n) for n in r.names if n.lower().endswith(".mesh")}
        size = sum(s[2] for f in r.files if f[0] in mesh or not r.names for s in r.segs[f[3] : f[4]])
        need += os.path.getsize(a) + 20000 * len(r.files) + 4 * size
        meshes += len(mesh)
    free = shutil.disk_usage(work).free
    gb = lambda n: "%.1f" % (n / 1e9)
    if free < need:
        raise ToolError(NO_SPACE % (os.path.splitdrive(os.path.abspath(work))[0] or work, gb(need), gb(free)))
    if need > 2e9:
        log("This is a big mod: %d meshes. It needs about %s GB of temporary files on %s (%s GB are free)." % (meshes, gb(need), os.path.splitdrive(os.path.abspath(work))[0], gb(free)))


def count_files(folder, end="", since=0.0):
    """How many files with that ending are in folder, written at or after the time since."""
    return sum(
        1
        for dp, _, fs in os.walk(folder)
        for f in fs
        if f.lower().endswith(end) and (not since or os.path.getmtime(os.path.join(dp, f)) >= since)
    )


def run(args, game=None, ok=None, tick=None):
    """Run a tool hidden at low priority. ok: text that marks success even on a non-zero exit (WolvenKit import).
    tick: called every second while it works (step()); a tool that still gets something done is never stopped."""
    stop_here()
    env = dict(os.environ, **_ENV)
    if game:
        env["CP77_DIR"] = game
    p = subprocess.Popen(
        [str(a) for a in args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        env=env,
        creationflags=_FLAGS,
        stdin=subprocess.DEVNULL,
    )
    _RUNNING.add(p)
    end, was = time.monotonic() + TOOL_TIMEOUT, None
    try:
        while True:
            try:
                out, err = p.communicate(timeout=min(1, TOOL_TIMEOUT) if tick else TOOL_TIMEOUT)
                break
            except subprocess.TimeoutExpired:
                n = tick() if tick else None
                if n != was:
                    end, was = time.monotonic() + TOOL_TIMEOUT, n
                if not tick or time.monotonic() > end:
                    raise
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise ToolError(
            "%s did not finish within %d minutes and was stopped. Try again; if it happens again, use "
            "'Report Issues'." % (os.path.basename(str(args[0])), TOOL_TIMEOUT // 60)
        )
    except BaseException:  # 'Stop' seen by tick
        p.kill()
        p.communicate()
        raise
    finally:
        _RUNNING.discard(p)
    if p.returncode and not (ok and ok in out):
        raise RuntimeError(
            "%s %s failed:\n%s%s"
            % (os.path.basename(str(args[0])), args[1], out[-1500:], err[-1500:])
        )
    return out


def check_names(archive):
    """Raises a ToolError when a file name inside an .archive points outside the folder it is unpacked into."""
    try:
        bad = rdar.unsafe_names(archive)
    except Exception:
        bad = ["a list of names that can't be read"]
    if bad:
        raise ToolError(
            "%s was not unpacked: it holds file names that a clothing or body mod never has (%s) and that could write files "
            "anywhere on your PC. Better don't use this file; get the mod again from its own page."
            % (os.path.basename(archive), ascii(bad[0][:80]))
        )


def unbundle(wk, archive, dest, game, only=None, tick=None):
    """The one way to unpack an .archive (or the game's own content folder) into dest, its file names checked first.
    only: an expression for the names wanted."""
    if not os.path.isdir(archive):
        check_names(archive)
    return run([wk, "unbundle", archive, "-o", dest] + (["-r", only] if only else []), game, tick=tick)


def run_group(cmd, files, game, tick=None):
    """One WolvenKit call for many files: starting it reads the game's whole file list, far longer than one file takes.
    cmd: paths -> arguments; files: {file: the output it gives}, outputs not there yet. -> the files that were done.
    When a call fails or takes too long, its outputs are thrown away: the caller then does the files one by one, so a
    bad file costs only itself."""
    todo, done = list(files), set()
    while todo:
        n = 1  # Windows takes at most 32767 characters
        while n < min(len(todo), 25) and sum(len(str(f)) + 3 for f in todo[: n + 1]) < 25000:
            n += 1
        part, todo = todo[:n], todo[n:]
        if n == 1:
            continue
        try:
            run(cmd(part), game, tick=tick)
        except (RuntimeError, ToolError):  # ToolError: it took too long
            stop_here()
            for f in part:
                if os.path.exists(files[f]):
                    os.remove(files[f])
        done.update(f for f in part if os.path.isfile(files[f]))
    return done


_RUNNING = set()  # tools started by run() that are still working
_JOB = threading.local()  # .cancel: the Event of the refit running in this thread (run() starts nothing once set)
TOOL_TIMEOUT = (
    30 * 60
)  # ponytail: one WolvenKit / 7-Zip call; the biggest meshes seen take a few minutes


def stopped():
    """Was 'Stop' clicked (or the window closed) for the refit running in this thread?"""
    return bool(getattr(_JOB, "cancel", None)) and _JOB.cancel.is_set()


def stop_here():
    """Called between the steps of a refit: ends it once 'Stop' was clicked."""
    if stopped():
        raise ToolError("Stopped.")


def stop_tools():
    """Stop running WolvenKit / 7-Zip processes (the window is closing); the refit they belong to then fails."""
    for p in list(_RUNNING):
        try:
            p.kill()
        except OSError:
            pass


# ---------------- WolvenKit ----------------


def wk_exe():
    return os.path.join(DATA, "wolvenkit", "WolvenKit.CLI.exe")


_ENV = {}  # extra environment for the tools (a working DOTNET_ROOT, see _wk_ready)
# .NET's own "no fitting .NET" message always starts like this. ponytail: not "Microsoft.NETCore.App" alone: a
# WolvenKit crash report names .NET's folder too, and 1.7 then blamed .NET for any crash (reported with 10.0.0 found)
_NO_NET = (
    "You must install .NET",
    "You must install or update .NET",
)


def net_runtimes():
    """[(version, .NET folder, 64-bit)] of the .NET runtimes in the usual places (the installer's, a user install,
    and any DOTNET_ROOT that is set)."""
    roots = [
        os.environ.get(k, "")
        for k in ("DOTNET_ROOT_X64", "DOTNET_ROOT", "DOTNET_ROOT(x86)")
    ]
    roots += [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "dotnet"),
        os.path.join(
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "dotnet"
        ),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "dotnet"),
        os.path.join(os.path.expanduser("~"), ".dotnet"),
    ]
    out, seen = [], set()
    for r in roots:
        if not r or os.path.normcase(os.path.abspath(r)) in seen:
            continue
        seen.add(os.path.normcase(os.path.abspath(r)))
        for v in sorted(
            glob.glob(os.path.join(r, "shared", "Microsoft.NETCore.App", "*"))
        ):
            out.append((os.path.basename(v), r, "(x86)" not in r))
    return out


def _wk_ready(exe, log):
    try:
        v = run([exe, "--version"]).strip()
    except (RuntimeError, OSError) as e:
        if not any(m in str(e) for m in _NO_NET):
            raise ToolError(
                "WolvenKit does not start. An antivirus may have blocked or removed one of its files: allow the "
                "folder %s in your antivirus and press Refit again.\n\n%s"
                % (os.path.dirname(exe), str(e)[-1500:])
            )
        # WolvenKit can't find .NET 10. Often it is installed but a leftover DOTNET_ROOT setting (from developer
        # tools or game engines) sends WolvenKit to another folder: try every 64-bit .NET 10 found ourselves.
        rts = net_runtimes()
        for root in dict.fromkeys(
            r for ver, r, x64 in rts if x64 and re.match(r"10\.\d+\.\d+$", ver)
        ):
            _ENV.update(DOTNET_ROOT=root, DOTNET_ROOT_X64=root)
            try:
                v = run([exe, "--version"]).strip()
                log("Note: WolvenKit uses the .NET 10 in %s." % root)
                break
            except (RuntimeError, OSError):
                _ENV.clear()
        else:
            found = ", ".join(
                "%s%s in %s" % (ver, "" if x64 else " (32-bit)", r)
                for ver, r, x64 in rts
            )
            raise ToolError(
                NO_DOTNET
                % (
                    DOTNET_URL,
                    found or "none",
                    "\nA DOTNET_ROOT setting is set on this PC (%s); WolvenKit looks only there."
                    % (
                        os.environ.get("DOTNET_ROOT_X64")
                        or os.environ.get("DOTNET_ROOT")
                    )
                    if os.environ.get("DOTNET_ROOT_X64")
                    or os.environ.get("DOTNET_ROOT")
                    else "",
                    str(e)[-600:],
                )
            )
    if not v.startswith(WK_VERSION):
        log(
            "Note: WolvenKit %s found; this tool is tested with %s."
            % ((v.splitlines() or ["?"])[0][:20], WK_VERSION)
        )
    return exe


def find_wk_cli(path):
    """WolvenKit.CLI.exe in a picked folder or a few levels below it (people often pick the folder above the
    unzipped one), or the picked .exe itself; None if there is none."""
    if path.lower().endswith(".exe"):
        return path if os.path.isfile(path) else None
    root = os.path.abspath(path)
    for d, subs, files in os.walk(root):
        if "WolvenKit.CLI.exe" in files:
            return os.path.join(d, "WolvenKit.CLI.exe")
        if d[len(root) :].count(os.sep) >= 3:
            subs[
                :
            ] = []  # ponytail: 3 levels deep is enough for 'Downloads\WolvenKit\WolvenKit.Console-x\'
    return None


WK_DIRS = {"lib", "opus-tools", "resources", "runtimes"}  # the folders of WolvenKit's console version


def copy_wolvenkit(src, dst):
    """Copy WolvenKit's own files from folder src over the working copy dst. Someone may have unzipped it straight into
    Downloads: other files there are left out. The old copy goes only once the new one is complete."""

    def mine(name, is_dir):
        low = name.lower()
        if is_dir:  # a folder of its own ('WolvenKit.Console-9.1.1'): also folders a newer version may add
            return low in WK_DIRS or "wolvenkit" in os.path.basename(src).lower()
        ext = os.path.splitext(low)[1]
        return (
            ext in (".dll", ".so", ".dylib")
            or low.startswith(("wolvenkit.cli.", "createdump"))
            or low == "appsettings.json"
        )

    tmp, old = dst + "_new", dst + "_old"
    for d in (tmp, old):
        shutil.rmtree(d, ignore_errors=True)
    try:
        os.makedirs(tmp)
        for e in os.scandir(src):
            if mine(e.name, e.is_dir()):
                (shutil.copytree if e.is_dir() else shutil.copy2)(e.path, os.path.join(tmp, e.name))
        if os.path.isdir(dst):
            os.replace(dst, old)
        try:
            os.replace(tmp, dst)
        except OSError:
            if os.path.isdir(old):
                os.replace(old, dst)
            raise
    finally:
        for d in (tmp, old):
            shutil.rmtree(d, ignore_errors=True)


WK_NOT_FOUND = (
    "No WolvenKit.CLI.exe in %s.\n\nThe tool needs WolvenKit's console version (the file "
    "WolvenKit.Console-<version>.zip, unzipped). The download of the WolvenKit app may not have it. You can also leave "
    "this empty: the tool then downloads WolvenKit %s by itself.\n\n" + WK_URL
)


def ensure_wolvenkit(log, progress=lambda f: None, existing=None, retry=True):
    """WolvenKit.CLI in our data folder. existing: a WolvenKit folder the user already has (copied, never changed).
    Otherwise the official release zip is downloaded once and checked against its SHA-256."""
    exe = wk_exe()
    if existing:
        src = find_wk_cli(existing)
        if not src:
            raise ToolError(WK_NOT_FOUND % (existing, WK_VERSION))
        if os.path.normcase(os.path.abspath(src)) != os.path.normcase(exe):
            log("Copying your WolvenKit from %s ..." % os.path.dirname(src))
            copy_wolvenkit(os.path.dirname(src), os.path.dirname(exe))
    if not os.path.isfile(exe):
        os.makedirs(DATA, exist_ok=True)
        zp = os.path.join(DATA, "WolvenKit.Console-%s.zip" % WK_VERSION)
        log(
            "First run: downloading WolvenKit %s from its official GitHub page (about 45 MB) ..."
            % WK_VERSION
        )
        try:
            with (
                urllib.request.urlopen(
                    urllib.request.Request(
                        WK_URL, headers={"User-Agent": "OutfitRefitter"}
                    ),
                    timeout=60,
                ) as r,
                open(zp + ".part", "wb") as f,
            ):
                total, got = int(r.headers.get("Content-Length") or 0), 0
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    got += len(b)
                    if total:
                        progress(got / total)
        except (
            OSError,
            http.client.HTTPException,
        ) as e:  # also a connection cut mid-download
            raise ToolError(
                "Could not download WolvenKit (%s). Check your internet connection, or download\n%s\n"
                "yourself, unzip it, and choose that folder under 'WolvenKit...'."
                % (e, WK_URL)
            )
        h = hashlib.sha256(open(zp + ".part", "rb").read()).hexdigest()
        if h != WK_SHA256:
            os.remove(zp + ".part")
            raise ToolError(
                "The WolvenKit download is damaged (checksum mismatch). Please try again."
            )
        os.replace(zp + ".part", zp)
        tmp = os.path.join(DATA, "wolvenkit_tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        zipfile.ZipFile(zp).extractall(tmp)
        found = glob.glob(os.path.join(tmp, "**", "WolvenKit.CLI.exe"), recursive=True)
        if not found:
            raise ToolError("The WolvenKit download has no WolvenKit.CLI.exe.")
        shutil.rmtree(os.path.dirname(exe), ignore_errors=True)
        shutil.move(os.path.dirname(found[0]), os.path.dirname(exe))
        shutil.rmtree(tmp, ignore_errors=True)
        os.remove(zp)
        log("WolvenKit installed (checksum OK).")
    json.dump(
        WK_APPSETTINGS,
        open(os.path.join(os.path.dirname(exe), "appsettings.json"), "w"),
        indent=1,
    )
    try:
        return _wk_ready(exe, log)
    except ToolError as e:
        # a broken copy of our own download (a file removed by an antivirus, a cut-off unzip): get it fresh once
        if existing or "does not start" not in str(e) or not retry:
            raise
        log("WolvenKit does not start; downloading it again ...")
        shutil.rmtree(os.path.dirname(exe), ignore_errors=True)
        return ensure_wolvenkit(log, progress, retry=False)


def ensure_oodle(game):
    """WolvenKit 9.1.1 loads the game's Oodle DLL only from %LOCALAPPDATA%. Without it, it silently falls back to a
    compressor that breaks big mesh buffers. Copy it from the user's own game (never shipped with this tool)."""
    src = os.path.join(game, "bin", "x64", "oo2ext_7_win64.dll")
    if not os.path.isfile(src):
        raise ToolError(
            "oo2ext_7_win64.dll is missing in your game folder (bin\\x64). Verify the game files."
        )
    dst = os.path.join(os.environ.get("LOCALAPPDATA", ""), "oo2ext_7_win64.dll")
    if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
        shutil.copy2(src, dst)
    rdar.init_oodle(game)


# ---------------- body shapes ("cages") ----------------


def male_body(tag):
    """Is body tag a male V body (bodies.json "sex": "m")?"""
    return bodies()["bodies"][tag].get("sex") == "m"


def body_meshes(tag):
    """The game's body meshes of body tag's sex (bodies.json 'meshes' for female V, 'meshes_male' for male V): full body
    first, then the arms."""
    return bodies()["meshes_male" if male_body(tag) else "meshes"]


def mo2_instance():
    """The name of a Mod Organizer 2 instance for Cyberpunk on this PC, or None. (A portable one is not found.)"""
    top = os.path.join(glob.escape(os.environ.get("LOCALAPPDATA", "")), "ModOrganizer", "*", "ModOrganizer.ini")
    for ini in sorted(glob.glob(top)):
        try:
            with open(ini, encoding="utf-8", errors="replace") as f:
                if re.search(r"^gameName=.*cyberpunk", f.read(), re.I | re.M):
                    return os.path.basename(os.path.dirname(ini))
        except OSError:
            pass
    return None


def find_body_archive(game, tag, log=lambda m: None):
    """The installed body mod's .archive that replaces the vanilla body meshes of its sex. log hears about several."""
    cfg = bodies()
    want = rdar.fnv(body_meshes(tag)[0])
    md = mod_dir(game)
    hits = []
    for f in sorted(os.listdir(md)) if os.path.isdir(md) else []:
        if any(
            fnmatch.fnmatch(f.lower(), p.lower())
            for p in cfg["bodies"][tag].get("archives", [])
        ):
            p = os.path.join(md, f)
            try:
                if want in rdar.Rdar(p).hashes():
                    hits.append(p)
            except (
                Exception
            ):  # a broken or cut-off archive (struct.error too) is just not the body
                pass
    pick = max(hits, key=os.path.getsize) if hits else None
    if len(hits) > 1:
        log(
            "Your game has %d files with a %s body (%s). The shape is read from %s, the game shows the first one by "
            "name. If the refit doesn't fit, take the one you don't use out of the game."
            % (len(hits), body_name(tag), ", ".join(os.path.basename(h) for h in hits), os.path.basename(pick))
        )
    return pick


def is_part(path, tag):
    """True for an .archive named like one of body tag's 'parts' (bodies.json: another mod that adds the body's arms,
    e.g. Solo Arms) that holds one of the body meshes the body archive may lack (the arms)."""
    pats = bodies()["bodies"][tag].get("parts", [])
    if not any(fnmatch.fnmatch(os.path.basename(path).lower(), q.lower()) for q in pats):
        return False
    try:
        return bool({rdar.fnv(m) for m in body_meshes(tag)[1:]} & set(rdar.Rdar(path).hashes()))
    except Exception:  # a broken archive is not a part
        return False


def find_parts(game, tag):
    """The installed archives of body tag's 'parts' (sorted; [] for a body without parts)."""
    md = mod_dir(game)
    if not bodies()["bodies"][tag].get("parts") or not os.path.isdir(md):
        return []
    return [os.path.join(md, f) for f in sorted(os.listdir(md)) if is_part(os.path.join(md, f), tag)]


def check_body_archive(path, tag=None):
    cfg = bodies()
    hs = rdar.Rdar(path).hashes()
    full = body_meshes(tag)[0] if tag else cfg["meshes"][0]
    if rdar.fnv(full) not in hs:  # the full body; arms it keeps come from the game (ensure_cages)
        raise ToolError(
            "%s does not contain the body meshes this tool needs. Pick the body mod's main .archive."
            % os.path.basename(path)
        )


def check_body_file(path, tag):
    """Quick check of a body file the user picked (the window waits for it). An .archive must hold the body meshes;
    a download (zip / 7z / rar / folder) is only looked into on Refit, see body_archive_in()."""
    if os.path.isdir(path):
        return
    kind = file_kind(path)
    if kind == "zip":
        with zipfile.ZipFile(path) as z:
            if not any(n.lower().endswith((".archive", ".zip", ".7z", ".rar")) for n in z.namelist()):
                raise ToolError(
                    "%s has no .archive file inside. Pick the %s download or its main .archive."
                    % (os.path.basename(path), body_name(tag))
                )
    elif kind in ("7z", "rar"):
        if not (find_7z() or find_tar()):
            raise ToolError(
                "To read a .7z or .rar, install 7-Zip (7-zip.org), or unpack the download yourself and pick "
                "the body mod's .archive instead."
            )
    elif kind == "archive":
        check_body_archive(path, tag)
    else:
        raise ToolError(
            "%s is not a zip, 7z, rar or .archive." % os.path.basename(path)
        )


def body_archive_in(path, dest, tag):
    """The body mod's .archive: path itself, or the one inside a body mod download (zip / 7z / rar / folder; only its
    .archive files are extracted, into dest). Never installed, only read for the body shape."""
    if not os.path.isdir(path) and path.lower().endswith(".archive"):
        return path
    root = unpack(path, dest, "*.archive")
    want = {rdar.fnv(body_meshes(tag)[0])}
    found = []
    for a in sorted(glob.glob(os.path.join(root, "**", "*.archive"), recursive=True)):
        try:
            if want <= set(rdar.Rdar(a).hashes()):
                found.append(a)
        except Exception:  # a broken archive is just not the body
            pass
    pats = bodies()["bodies"][tag].get("archives", [])
    named = [
        a
        for a in found
        if any(fnmatch.fnmatch(os.path.basename(a).lower(), p.lower()) for p in pats)
    ] or found
    if not named:
        raise ToolError(
            "No %s body file found in %s. Pick the body mod's download or its main .archive."
            % (body_name(tag), os.path.basename(path))
        )
    kinds = sorted({os.path.basename(a) for a in named}, key=str.lower)
    if len(kinds) > 1:
        raise ToolError(
            "%s has several body files (%s). Unpack it and pick the one you use with 'Body file...'."
            % (os.path.basename(path), ", ".join(kinds))
        )
    return max(named, key=os.path.getsize)


def _stamp(paths):
    """Changes when a source file changes (a folder counts as its .archive files: the top level, or every
    subfolder when the top level has none, as in an unpacked body mod download)."""
    files = []
    for p in paths:
        files += (
            (
                sorted(glob.glob(os.path.join(p, "*.archive")))
                or sorted(glob.glob(os.path.join(p, "**", "*.archive"), recursive=True))
            )
            if os.path.isdir(p)
            else [p]
        )
    return ";".join(
        "%s|%d|%d" % (os.path.basename(f), os.path.getsize(f), int(os.path.getmtime(f)))
        for f in files
    )


def cage_dir(tag):
    """DATA\\cages\\<tag>; the vanilla shape keeps its 1.0-1.4 folder name 'van' (no re-read after the update)."""
    return os.path.join(DATA, "cages", "van" if tag == "vanilla" else tag)


def ensure_nipples(d, game, wk, key=None):
    """The base game's nipple mesh as a glb in the 'nipples' folder of cage folder d (bodies.json 'nipples',
    'nipples_male' for a male body key), read once from the game's own archives. Without it (not found, WolvenKit
    fails) the fit goes on without that surface."""
    m = bodies().get("nipples_male" if key and male_body(key) else "nipples")
    if key and bodies()["bodies"][key].get("creator_breast"):  # holds the creator's chest sizes (refit.creator_key)
        m = m[: -len(".mesh")] + ".morphtarget"
    od = os.path.join(d, "nipples")
    if not m or glob.glob(os.path.join(od, "*.glb")):
        return
    tmp = _work_dir("nip")
    try:
        for s in vanilla_sources(game):
            unbundle(wk, s, tmp, game, "^" + re.escape(m) + "$")
        os.makedirs(od, exist_ok=True)
        run([wk, "export", os.path.join(tmp, m), "-o", od, "-gp", game], game)
    except (RuntimeError, OSError):
        shutil.rmtree(od, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_decals(d, key, sources, game, wk, log):
    """V's tattoo and scar decal layers the game shows over body key (bodies.json 'decals', 'decals_male'), as glbs in
    the 'decals' folder of cage folder d: the body mod's own versions (read from sources[0], its archive or download),
    the base game's where it ships none (the game shows those on it). Each is its .morphtarget (what V's .ent shows)
    or, where WolvenKit can't export that (Angel, Siren, Ishtar), its .mesh. Read once ('decals.txt': own / game per
    layer); without them (WolvenKit fails) the fit goes on without that surface and tries again next time. When only
    some layers fail they are read again the next two times ('failed N'), then left: some mods' files never work."""
    od, tries = os.path.join(d, "decals"), 0
    if os.path.isfile(od + ".txt"):
        with open(od + ".txt", encoding="utf-8") as f:
            m = re.search(r"^failed (\d+)", f.read(), re.M)
        tries = int(m[1]) if m else 3
        if tries >= 3:
            return
    names = bodies().get("decals_male" if male_body(key) else "decals", [])
    if not names:
        return
    kinds = (".morphtarget", ".mesh")
    tmp = _work_dir("ink")
    try:
        ub = os.path.join(tmp, "x")
        rx = lambda ns: "^(" + "|".join(re.escape(n + k) for n in ns for k in kinds) + ")$"
        has = lambda n: any(os.path.isfile(os.path.join(ub, n + k)) for k in kinds)
        own = []
        if not bodies()["bodies"][key].get("game"):
            s = body_archive_in(sources[0], os.path.join(tmp, "dl"), key)
            unbundle(wk, s, ub, game, rx(names))
            own = [n for n in names if has(n)]
        rest = [n for n in names if n not in own]
        if rest:
            for s in vanilla_sources(game):
                unbundle(wk, s, ub, game, rx(rest))
        shutil.rmtree(od, ignore_errors=True)
        os.makedirs(od)
        got, bad = [], []
        for n in names:
            for k in kinds:
                p = os.path.join(ub, n + k)
                if not os.path.isfile(p):
                    continue
                try:
                    run([wk, "export", p, "-o", od, "-gp", game], game)
                    got.append("%s %s\n" % ("own" if n in own else "game", os.path.basename(n + k)))
                    bad = [b for b in bad if b != n]
                    break
                except RuntimeError:  # e.g. 'JOINTS_0 out of bounds' on a mod's morph target: its .mesh instead
                    bad.append(n)
                    for g in glob.glob(os.path.join(od, glob.escape(os.path.basename(n + k)) + "*.glb")):
                        os.remove(g)
        if bad:
            log(NO_DECALS % body_name(key))
            got.append("failed %d\n" % (tries + 1))
        with open(od + ".txt", "w", encoding="utf-8") as f:
            f.write("".join(got))
    except (RuntimeError, OSError, ToolError):
        if stopped():
            raise
        log(NO_DECALS % body_name(key))
        shutil.rmtree(od, ignore_errors=True)
        _drop(od + ".txt")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


NO_DECALS = (
    "V's tattoos and scars could not be read for the %s body. The refit goes on; where clothing sits very close, a "
    "tattoo or scar may show through it."
)


def ensure_legs(d, key, sources, game, wk):
    """V's lower legs and feet as the game shows them on body key, as glbs in the 'legs' folder of cage folder d: the
    full body's own lower legs are a stand-in, the game shows a legs mesh by the shoes worn (l0_000_pwa_base__*.mesh,
    from the knee down). All the body mod's own (read from sources[0]), and the base game's (bodies.json 'legs') where
    it ships none of that name: Solo Ultimate's flat legs stand up to 3.4 mm out of its full body's shins, Lush's heel
    legs up to 7 mm, the game's flat legs up to 3.3 mm out of Siren's (Angel's own match its full body within 0.6 mm
    above the ankle). Read once ('legs.txt': own / game per mesh); without them (WolvenKit fails) the fit goes on
    without that surface and tries again next time."""
    od = os.path.join(d, "legs")
    if os.path.isfile(od + ".txt"):
        return
    names = [] if male_body(key) else bodies().get("legs", [])
    tmp = _work_dir("legs")
    try:
        ub = os.path.join(tmp, "x")
        own = []
        if names and not bodies()["bodies"][key].get("game"):
            s = body_archive_in(sources[0], os.path.join(tmp, "dl"), key)
            leg = os.path.dirname(names[0]) + "\\l0_000_pwa_base__"
            unbundle(wk, s, ub, game, "^" + re.escape(leg) + r"[^\\]+\.mesh$")
            own = sorted(glob.glob(os.path.join(ub, glob.escape(leg) + "*.mesh")))
        rest = [n for n in names if os.path.basename(n).lower() not in {os.path.basename(p).lower() for p in own}]
        if rest:
            for s in vanilla_sources(game):
                unbundle(wk, s, ub, game, "^(" + "|".join(re.escape(n) for n in rest) + ")$")
        shutil.rmtree(od, ignore_errors=True)
        got = []
        for p, kind in [(p, "own") for p in own] + [(os.path.join(ub, n), "game") for n in rest]:
            if os.path.isfile(p):
                os.makedirs(od, exist_ok=True)
                run([wk, "export", p, "-o", od, "-gp", game], game)
                got.append("%s %s\n" % (kind, os.path.basename(p)))
        open(od + ".txt", "w", encoding="utf-8").write("".join(got))
    except (RuntimeError, OSError, ToolError):
        if stopped():
            raise
        shutil.rmtree(od, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_cages(key, sources, game, wk, log):
    """Body shape glbs for body tag key in cage_dir(key), extracted with WolvenKit from sources (the base game's
    content folder, or the user's body mod: an installed .archive or a picked download). Re-extracted when the source
    file changes."""
    d = cage_dir(key)
    extra = bodies()["bodies"][key].get("extra_meshes", [])
    stamp = _stamp(sources) + "".join("\n" + m for m in extra)  # an update of the tool may add meshes to read
    glbs = sorted(glob.glob(os.path.join(d, "*.glb")))
    shapes = bodies()["bodies"][key].get("shapes", {})
    try:
        if (
            len(glbs) == 3
            and open(os.path.join(d, "source.txt"), encoding="utf-8").read() == stamp
            and (not shapes or os.path.isfile(os.path.join(d, "shapes.txt")))
        ):
            ensure_nipples(d, game, wk, key)
            ensure_decals(d, key, sources, game, wk, log)
            ensure_legs(d, key, sources, game, wk)
            return ";".join(glbs + sorted(glob.glob(os.path.join(d, "extra", "*.glb"))))
    except (OSError, ValueError):
        pass
    log(
        "Reading the %s body shape from your files (one time, a few minutes) ..."
        % ("vanilla" if key == "vanilla" else body_name(key))
    )
    shutil.rmtree(d, ignore_errors=True)
    import refit

    refit.forget_bodies()  # the same file names get the new shape: drop what was cached from the old one
    tmp = _work_dir("cage")
    try:
        meshes = body_meshes(key)
        # 'game_arms': arms WolvenKit can't read (Freyja's: the game's own arms plus a few stray points)
        own = meshes[:1] if bodies()["bodies"][key].get("game_arms") else meshes
        rx = (
            "^(" + "|".join(re.escape(m) for m in own + list(shapes.values()) + extra) + ")$"
        )
        ub = os.path.join(tmp, "x")
        parts = list(sources[1:])  # installed archives of the body's 'parts' (body_source)
        for s in sources[:1]:
            if not bodies()["bodies"][key].get("game"):
                s = body_archive_in(s, os.path.join(tmp, "dl"), key)
                check_body_archive(s, key)
                beside = sorted(glob.glob(os.path.join(os.path.dirname(s), "*.archive")))
                parts = [a for a in beside if a != s and is_part(a, key)] + [a for a in parts if a not in beside]
            unbundle(wk, s, ub, game, rx)
        missing = [m for m in meshes if not os.path.isfile(os.path.join(ub, m))]
        for s in parts:  # the body's arms from another mod (Solo Arms): only what the body archive lacks
            if missing:
                unbundle(wk, s, ub, game, "^(" + "|".join(re.escape(m) for m in missing) + ")$")
                missing = [m for m in meshes if not os.path.isfile(os.path.join(ub, m))]
        if missing and not bodies()["bodies"][key].get("game"):
            # a body mod that keeps some of the game's meshes (Lush: the arms): V shows the game's own there
            for s in vanilla_sources(game):
                unbundle(wk, s, ub, game, "^(" + "|".join(re.escape(m) for m in missing) + ")$")
        os.makedirs(d)
        for m in meshes:
            mp = os.path.join(ub, m)
            if not os.path.isfile(mp):
                raise ToolError(
                    "Could not find %s in %s."
                    % (os.path.basename(m), ", ".join(map(os.path.basename, sources)))
                )
            run([wk, "export", mp, "-o", d, "-gp", game], game)
        glbs = sorted(glob.glob(os.path.join(d, "*.glb")))
        if len(glbs) != 3:
            raise ToolError("WolvenKit could not export the body shape.")
        got = []
        for (
            tag,
            m,
        ) in (
            shapes.items()
        ):  # chest shape add-ons; an older body version may not have them
            mp = os.path.join(ub, m)
            if os.path.isfile(mp):
                try:
                    od = os.path.join(d, "shapes", tag)
                    os.makedirs(od)
                    run([wk, "export", mp, "-o", od, "-gp", game], game)
                    got.append(tag)
                except RuntimeError:
                    pass
        if shapes:
            open(os.path.join(d, "shapes.txt"), "w", encoding="utf-8").write(
                " ".join(got)
            )
        open(os.path.join(d, "source.txt"), "w", encoding="utf-8").write(stamp)
        for m in extra:  # more of the skin the game shows (Songbird's upper back); an older version may lack it
            if os.path.isfile(os.path.join(ub, m)):
                os.makedirs(os.path.join(d, "extra"), exist_ok=True)
                run([wk, "export", os.path.join(ub, m), "-o", os.path.join(d, "extra"), "-gp", game], game)
        ensure_nipples(d, game, wk, key)
        ensure_decals(d, key, sources, game, wk, log)
        ensure_legs(d, key, sources, game, wk)
        return ";".join(glbs + sorted(glob.glob(os.path.join(d, "extra", "*.glb"))))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def shape_cage(cage, key, tag):
    """The body shape of body key while an outfit with visual tag `tag` is worn: the chest add-on mesh replaces the
    full body's chest submeshes (hide=...), as the body mod's .xl does. The normal shape when the body has no such
    add-on (or tag is None)."""
    b = bodies()["bodies"][key]
    if tag == "GarmentSupport":  # bodies.json 'uncovered_key': the chest is a shape key of the full body itself
        return ";".join(p + "|gs" if os.path.basename(p).lower() == "t0_000_pwa_base__full.glb" else p for p in cage.split(";"))
    g = (
        glob.glob(
            os.path.join(os.path.dirname(cage.split(";")[0]), "shapes", tag, "*.glb")
        )
        if tag in b.get("shapes", {})
        else []
    )
    if not g:
        return cage
    hide = "|hide=" + ",".join(map(str, b["shape_hide"]))
    parts = [
        p + hide if os.path.basename(p).lower() == "t0_000_pwa_base__full.glb" else p
        for p in cage.split(";")
    ]
    return ";".join(parts + [g[0]])


_WB = "base\\characters\\base_entities\\woman_base\\"
V_RIGS = (  # V's body rigs; a mod that replaces one changes how her body (and chest) moves
    _WB + "woman_base.rig",
    _WB + "deformations_rigs\\woman_base_deformations.rig",
    _WB + "deformations_rigs\\woman_base_breasts.rig",
)
RIG_NAME = re.compile(
    r"all.?the.?rigs|(breast|boob|body|chest).?(physic|jiggle|bounce|rig)", re.I
)
RIG_PATH = re.compile(r"(physic|jiggle|bounce)", re.I)


def rig_mods(game):
    """Mods in archive\\pc\\mod (subfolders too) that change how V's body moves: they replace one of V's body rigs,
    hold breast / body physics files, or are named like a rig / physics mod. -> sorted relative paths.
    ponytail: by content where the archive says (rig hashes, file names), by its name otherwise; a few seconds for
    hundreds of mods."""
    want = {rdar.fnv(p) for p in V_RIGS}
    md, hits = mod_dir(game), set()
    for dp, _, fs in os.walk(md):
        for f in fs:
            if not f.lower().endswith(".archive"):
                continue
            p = os.path.join(dp, f)
            try:
                r = rdar.Rdar(p)
                names = r.names
                hit = bool(want & set(r.hashes())) or (
                    any(
                        RIG_PATH.search(n)
                        and re.search(r"breast|boob|body|chest", n, re.I)
                        for n in names
                    )
                    if names  # the files say what it is (an NPC physics mod is not one)
                    else bool(RIG_NAME.search(f))
                )
            except Exception:  # a broken archive: only its name can tell
                hit = bool(RIG_NAME.search(f))
            # ragdoll mods replace V's rig only for how she falls, not her shape (reported: CrT_RagdollProfiles)
            if hit and re.search(r"ragdoll", f, re.I) and not RIG_NAME.search(f):
                hit = False
            if hit:
                hits.add(os.path.relpath(p, md))
    return sorted(hits, key=str.lower)


MOVES_HINT = "Tip: tick 'Make clothes move with the body' so tight clothes follow those mods' movements better."
RIG_NOTE = (
    "Note: %s change%s how V's body moves (rig / breast physics). Hyst says such mods make some clothes clip with "
    "Angel and EVE, mostly when V moves."
)


def vanilla_sources(game):
    return [os.path.join(game, "archive", "pc", "content")]


# ---------------- outfit input ----------------


def _work_root():
    d = os.path.join(DATA, "work")
    os.makedirs(d, exist_ok=True)
    return d


def _work_dir(what):
    """A new temporary folder that carries this program's process id, see clean_old_work()."""
    return tempfile.mkdtemp(prefix="%s_p%d_" % (what, os.getpid()), dir=_work_root())


def _running(pid):
    """Is there a process with this id?"""
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5  # there, but not ours to look at
    try:
        code = ctypes.c_ulong()
        return bool(k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def clean_old_work():
    """Remove temporary folders left behind when the tool was closed during a refit: those of a copy of the tool that
    is not running any more, and any older than 12 hours (a second running copy keeps its own)."""
    for p in glob.glob(os.path.join(_work_root(), "*_*")):
        try:
            m = re.match(r"[a-z]+_p(\d+)_", os.path.basename(p))
            gone = m and not os.environ.get("BODYREFIT_KEEP_WORK") and not _running(int(m.group(1)))
            if gone or time.time() - os.path.getmtime(p) > 12 * 3600:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def find_7z():
    """7-Zip's 7z.exe: on PATH, in its usual folders, or where its installer says (any folder)."""
    import winreg

    reg = [
        _reg(root, r"SOFTWARE\7-Zip", v)
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER)
        for v in ("Path64", "Path")
    ]
    for p in (
        [shutil.which("7z")]
        + [os.path.join(r, "7z.exe") for r in reg if r]
        + [
            r"C:\Program Files\7-Zip\7z.exe",
            r"C:\Program Files (x86)\7-Zip\7z.exe",
        ]
    ):
        if p and os.path.isfile(p):
            return p
    return None


def find_tar():
    """Windows' own tar.exe (libarchive). Windows 11 builds read .7z and .rar too, so most people need no 7-Zip."""
    p = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
    return p if os.path.isfile(p) else None


NO_7Z = (
    "To open .7z or .rar files, install 7-Zip (free, 7-zip.org), or unpack the download yourself "
    "and add the folder instead."
)


VARIANT_BODY = re.compile(
    r"(^|[^a-z])(ebb|ebbp|ebbn|ebbrb|ebbprb|ebrb|rb|evb|angel|eve|lush|solo|spawn0|songbird|gymfiend|siren|slim[ _-]?thin|"
    r"vtk|flat|big ?boobs|small ?boobs|freyja|elegy)([^a-z]|$)",
    re.I,
)


# folders a mod is laid out in; a dropped "<Outfit>\archive" or "<Outfit>\archive\pc\mod" is named by <Outfit>
LAYOUT_DIRS = {"archive", "pc", "mod", "mods", "archives", "r6", "tweaks"}


def shown_name(path):
    """The outfit's name as the user sees it: the download's name without .zip / .7z / .rar / .archive."""
    p = os.path.normpath(path)
    while os.path.basename(p).lower() in LAYOUT_DIRS and os.path.dirname(p) != p:
        p = os.path.dirname(p)  # ponytail: a dropped game mod folder ends at the game folder's name
    n = os.path.basename(p)
    return re.sub(r"\.(zip|7z|rar|archive|gameclothes)$", "", n, flags=re.I)


# A Nexus download's name: old 'Name-<mod id>-<version>-<unix time>', new 'Name <mod id> <version> <date>Z <code>'.
# Mod ids have 3 to 6 digits; the fallbacks take what is left ('2077' is usually a part of the name, not an id).
NEXUS_NAMES = [
    re.compile(p, re.I)
    for p in (
        r"(?P<n>.+?)-(?!2077-)(?P<id>\d{3,6})(?P<v>(?:-\w+)*)-(?P<t>\d{9,11})",
        r"(?P<n>.+?)-(?P<id>\d+)(?P<v>(?:-\w+)*)-(?P<t>\d{9,11})",
        r"(?P<n>.+)[ _+](?P<id>\d{3,6})[ _+](?P<v>[^ _+]+)"
        r"[ _+](?P<t>\d{4}-\d\d-\d\dT\d\d-\d\dZ)[ _+][\w-]+",
        r"(?P<n>.+)[ _+](?P<id>\d{3,6})(?P<v>(?:[ _+][^ _+]+){0,4})"
        r"[ _+](?P<t>\d{4}-\d\d-\d\dT\d\d-\d\dZ)[ _+][\w-]+",
        r"(?P<n>.+)[ _+](?P<id>\d+)[ _+](?P<v>[^ _+]+)"
        r"[ _+](?P<t>\d{4}-\d\d-\d\dT\d\d-\d\dZ)[ _+][\w-]+",
    )
]
COPY_TAIL = re.compile(r" ?\(\d+\)$")  # a browser's ' (1)' for a second download of the same file
VERSION_WORD = re.compile(r"(?<![^\W_])v?\d+(?:\.\d+)+[a-z]?(?![^\W_]|\.\d)", re.I)


def nexus_parts(shown):
    """An outfit's name as shown -> (the file's own name, mod id, upload time). Not a Nexus download: (name, "", 0).
    A version inside the file's name ('Dress v1.1', or the number the download gives as its version) is cut off, so
    the next version of that file has the same name."""
    shown = shown or ""
    for rx in NEXUS_NAMES:
        m = rx.fullmatch(COPY_TAIL.sub("", shown))
        if m:
            break
    else:
        return shown, "", 0
    num = lambda t: re.sub(r"(\D+0+)+$", "", re.sub(r"[^\d]+", ".", t).strip("."))  # 'v1.0' = '1' = '1-0-0'
    cut = VERSION_WORD.sub(
        lambda w: "" if w[0][0] in "vV" or num(w[0]) == num(m["v"]) else w[0], m["n"]
    ).strip(" _-.+")
    t = m["t"]
    t = int(t) if t.isdigit() else calendar.timegm(time.strptime(t, "%Y-%m-%dT%H-%MZ"))
    return cut or m["n"], m["id"], t


def outfit_id(shown):
    """(name, mod id) that say which outfit this is, whatever its version; the mod id is "" when it is not known.
    Nexus writes '_' as a space in its new names, so separators and upper / lower case don't count."""
    name, mod, _ = nexus_parts(shown)
    return re.sub(r"[\s_.+-]+", " ", name).strip().lower(), mod


def outfit_name(path):
    """The outfit's part of its refit's file name: the same for every version of it, different for every other
    outfit (the mod id is in it, two mods both have a 'Main File')."""
    shown = shown_name(path)
    name, mod, _ = nexus_parts(shown)
    n = re.sub(r"\W+", "_", name).strip("_") or "outfit"
    key = outfit_id(shown)[0]
    # cut long names, with a short checksum so two downloads with the same start (main + optional file) differ; the
    # checksum also keeps 'Dress (1)' and 'Dress [1]' apart
    if re.search(r"[^\w ]", key):
        n = n[:52] + "_" + hashlib.sha1(key.encode()).hexdigest()[:7]
    elif len(n) > 60:
        n = n[:52] + "_" + hashlib.sha1(n.encode()).hexdigest()[:7]
    return n + ("_" + mod if mod else "")


def _same_files(a, b):
    """Do two refit archives replace a same game file? Unreadable ones count as the same."""
    try:
        return bool(rdar.Rdar(a).hashes() & rdar.Rdar(b).hashes())
    except Exception:
        return True


def free_name(arch, name, other, prefix, out, game):
    """The name for the finished refit arch: name, or other when a refit called name (in the output folder, or put into
    the game by this tool) holds other clothes: two outfits can have the same file name, and their
    refits must not overwrite each other. An update of the same outfit shares files with its old refit and keeps the
    name."""
    if not other:
        return name
    there = [os.path.join(d, prefix + name + ".archive") for d in (out, mod_dir(game))]
    mine = {_key(e) for e in installed()}
    there = [p for i, p in enumerate(there) if os.path.isfile(p) and (i == 0 or os.path.normcase(p) in mine)]
    return name if all(_same_files(arch, p) for p in there) else other


def _download_files(path):
    """The game files (hashes) the .archive files of a download hold; empty when it can't be read."""
    work, out = _work_dir("same"), set()
    try:
        lone = os.path.isfile(path) and path.lower().endswith(".archive")
        root = None if lone else unpack(path, os.path.join(work, "in"), "*.archive")
        for a in [path] if lone else glob.glob(os.path.join(root, "**", "*.archive"), recursive=True):
            out |= rdar.Rdar(a).hashes()
    except Exception:  # its refit says what is wrong with it
        return set()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def older_downloads(inputs):
    """{input: the newer one} for downloads of one and the same file in the list (an older version, or the same one
    downloaded twice): they would only overwrite each other's refit. Two files of one Nexus page can have the same name
    and mod id and still be two outfits: those hold different game files (looked at only when the names are the same)."""
    groups, out = {}, {}
    for a in dict.fromkeys(inputs):
        k = outfit_id(shown_name(a))
        if k[1]:
            groups.setdefault(k, []).append(a)
    for g in groups.values():
        if len(g) == 1:
            continue
        has, stay = {a: _download_files(a) for a in g}, []
        for a in sorted(g, key=lambda a: -nexus_parts(shown_name(a))[2]):
            newer = next((b for b in stay if has[a] & has[b] or not has[a] or not has[b]), None)
            if newer:
                out[a] = newer
            else:
                stay.append(a)
    return out


def _output_beside(game, out_dir):
    r"""The output folder is the game's own mod folder: the refits then go there the way 'Install' does it (the pair and
    the older refit it replaces, all or nothing), from this other folder. None: it is any other folder."""
    try:
        if not os.path.samefile(out_dir, mod_dir(game)):
            return None
    except OSError:  # one of them is not there
        return None
    for d in (DEFAULT_OUT, os.path.join(DATA, "refits")):
        try:
            os.makedirs(d, exist_ok=True)
            tempfile.TemporaryFile(dir=d).close()
            break
        except OSError:  # e.g. Windows' protection of the Documents folder
            pass
    return d


def drop_old_output(res, shown, log):
    """Take older refits of this outfit out of the output folder. The tool up to 2.1 kept the version of a new-style
    Nexus name in the file name and left out the mod id of an old-style one, so its refits would stay beside the new one,
    and the older one wins in the game. Only a readable .archive that holds the same clothes goes (with its .xl and
    .zip): two mods can both have a 'Main File'."""
    d, me = os.path.dirname(res), os.path.splitext(os.path.basename(res))[0]
    m = re.match(r"!*([A-Za-z]+Refit_)(.+)$", me)
    if not m or not outfit_id(shown)[1]:
        return
    n = re.sub(r"\W+", "_", nexus_parts(shown)[0]).strip("_") or "outfit"  # the name 2.1 gave it
    n = n if len(n) <= 60 else n[:52] + "_" + hashlib.sha1(n.encode()).hexdigest()[:7]
    old = re.compile(r"!*%s(%s(_\w+)?|%s(_v?\d{1,2}(_\d{1,2}[a-z]?)+)?)\.(archive|xl|zip)" % (m[1], re.escape(outfit_name(shown)), re.escape(n)), re.I)

    def same_clothes(p):
        """Is at least half of what p replaces in the new refit too?"""
        try:
            has = rdar.Rdar(p).hashes()
            return bool(has) and 2 * len(has & rdar.Rdar(res).hashes()) >= len(has)
        except Exception:
            return False

    try:
        there = {}
        for f in sorted(os.listdir(d)):
            if old.fullmatch(f) and os.path.splitext(f)[0].lower() != me.lower():
                there.setdefault(os.path.splitext(f)[0].lower(), []).append(f)
        for fs in there.values():  # an .archive and its .xl go together
            if not any(f.lower().endswith(".archive") and same_clothes(os.path.join(d, f)) for f in fs):
                continue
            change_files({}, [os.path.join(d, f) for f in fs])
            log("Took the older refit of this outfit out of the output folder: %s" % ", ".join(fs))
    except OSError as e:  # the new refit is fine all the same
        log("An older refit of this outfit may still be in the output folder: %s" % (explain(e) or e))


DAMAGED = "%s is damaged or was not downloaded completely. Please download it again."
NO_DOTNET = (
    "WolvenKit needs the free Microsoft .NET 10 Runtime (64-bit / x64). Install it from %s "
    "(pick '.NET Runtime 10', x64), then press Refit again.\n\n.NET found on this PC: %s.%s"
    "\n\nWhat WolvenKit said:\n%s"
)
NO_BODY = (
    "%s is not installed in the game (archive\\pc\\mod). Install the body mod first (%s), "
    "or pick its download or .archive file with 'Body file...' next to 'Your body mod'. (With Mod "
    "Organizer 2 your mods are not in the game folder, so always pick the body file that way.)"
)
NO_SOURCE_BODY = (
    "The outfit is made for %s, so the tool needs the %s body shape, but %s is not installed in the game. "
    "Click 'Body file...' next to 'Outfit made for' and pick the %s download (zip / 7z / rar) or its "
    ".archive%s. It is only read, never installed."
)
STEP_LEFT = "%s: %s of %s done, about %s min left"
STEP_ON = "%s: still working ..."
NO_SPACE = "Not enough free disk space on %s: this outfit needs about %s GB while it is refit, %s GB are free. Free some space and try again."
STEPS = (
    "Unpacking the download",
    "Unpacking the outfit",
    "Reading the outfit's files",
    "Reading the clothes",
    "Refitting",
    "Writing the clothes",
    "Checking the refit",
    "Packing the refit",
)
USER_TEXTS = (DAMAGED, NO_DOTNET, NO_BODY, NO_SOURCE_BODY, STEP_LEFT, STEP_ON, NO_SPACE) + STEPS  # the window shows these in its language (gui.tr)
PASSWORD = "%s is locked with a password. Unpack it yourself and add the unpacked folder."


def file_kind(path):
    """'zip', '7z', 'rar' or 'archive' by what is in the file: downloads are often named wrongly. None: none of them."""
    if not os.path.isfile(path):
        raise ToolError("%s is not there any more." % path)
    with open(path, "rb") as f:
        head = f.read(8)
    for magic, kind in ((b"PK", "zip"), (b"7z\xbc\xaf\x27\x1c", "7z"), (b"Rar!", "rar"), (b"RDAR", "archive")):
        if head.startswith(magic):
            return kind
    return "zip" if zipfile.is_zipfile(path) else None


def inflate64(data):
    """Unpack Deflate64 (zips other tools make for big files; neither Python nor Windows' tar reads it).
    ponytail: plain Python, a few MB per second; an installed 7-Zip is used first."""
    out, pos, hold, n = bytearray(), 0, 0, 0

    def need(k):
        nonlocal pos, hold, n
        while n < k:
            hold |= (data[pos] if pos < len(data) else 0) << n
            pos += 1
            n += 8
            if pos > len(data) + 8:
                raise zipfile.BadZipFile("cut short")

    def bits(k):
        nonlocal hold, n
        need(k)
        v = hold & ((1 << k) - 1)
        hold >>= k
        n -= k
        return v

    def table(lens):  # code bits, last one first -> (length, symbol)
        top = max(lens) or 1
        t, code = [None] * (1 << top), 0
        for ln in range(1, top + 1):
            for sym, x in enumerate(lens):
                if x == ln:
                    r = int(format(code, "0%db" % ln)[::-1], 2)
                    t[r :: 1 << ln] = [(ln, sym)] * (1 << (top - ln))
                    code += 1
            code <<= 1
        return t, top

    def symbol(tab):
        nonlocal hold, n
        t, top = tab
        need(top)
        got = t[hold & ((1 << top) - 1)]
        if not got:
            raise zipfile.BadZipFile("bad code")
        hold >>= got[0]
        n -= got[0]
        return got[1]

    # length codes 257..285 and distance codes 0..31: (base, extra bits)
    size = [(3 + i, 0) for i in range(8)]
    for i in range(8, 28):
        e = (i - 4) // 4
        size.append(((4 + i % 4 << e) + 3, e))
    size.append((3, 16))
    far = [(1 + i, 0) for i in range(4)]
    for i in range(4, 32):
        e = (i - 2) // 2
        far.append(((2 + i % 2 << e) + 1, e))
    last = 0
    while not last:
        stop_here()
        last, how = bits(1), bits(2)
        if how == 0:
            bits(n % 8)
            ln = bits(16)
            bits(16)
            while n and ln:
                out.append(bits(8))
                ln -= 1
            out += data[pos : pos + ln]
            pos += ln
            continue
        if how == 1:
            lit, dist = table([8] * 144 + [9] * 112 + [7] * 24 + [8] * 8), table([5] * 32)
        elif how == 2:
            hl, hd, hc = bits(5) + 257, bits(5) + 1, bits(4) + 4
            cl = [0] * 19
            for k in (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)[:hc]:
                cl[k] = bits(3)
            ct, lens = table(cl), []
            while len(lens) < hl + hd:
                x = symbol(ct)
                if x < 16:
                    lens.append(x)
                elif x == 16:
                    lens += lens[-1:] * (3 + bits(2))
                else:
                    lens += [0] * (3 + bits(3) if x == 17 else 11 + bits(7))
            lit, dist = table(lens[:hl]), table(lens[hl : hl + hd])
        else:
            raise zipfile.BadZipFile("bad block")
        while True:
            x = symbol(lit)
            if x < 256:
                out.append(x)
                continue
            if x == 256:
                break
            base, e = size[x - 257]
            ln = base + bits(e)
            base, e = far[symbol(dist)]
            d = base + bits(e)
            if d > len(out):
                raise zipfile.BadZipFile("bad distance")
            part = out[-d:][:ln] if d > ln else (out[-d:] * (ln // d + 1))[:ln]
            out += part
    return bytes(out)


def _unzip64(path, dest, names):
    """Extract the names of a zip that holds Deflate64 files: written again as a plain zip first."""
    tmp = dest.rstrip("\\/") + "_plain.zip"
    try:
        with zipfile.ZipFile(path) as z, zipfile.ZipFile(tmp, "w") as new:
            for n in names:
                i = z.getinfo(n)
                if i.compress_type == 9:
                    with open(path, "rb") as f:
                        f.seek(i.header_offset + 26)
                        a, b = struct.unpack("<HH", f.read(4))
                        f.seek(a + b, 1)
                        data = inflate64(f.read(i.compress_size))
                    if zlib.crc32(data) != i.CRC:
                        raise zipfile.BadZipFile("Bad CRC-32 for %s" % n)
                else:
                    data = z.read(n)
                new.writestr(n, data)
        with zipfile.ZipFile(tmp) as z:
            z.extractall(dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _extract(path, dest, only, kind, log=lambda m: None):
    """One download's files into dest, whatever its name says it is."""
    tick = step(log, STEPS[0])
    name = os.path.basename(path)
    os.makedirs(dest, exist_ok=True)
    if kind == "archive":  # a bare .archive with another ending
        shutil.copy(path, os.path.join(dest, shown_name(path) + ".archive"))
        return
    if kind == "zip":
        want = lambda n: not only or fnmatch.fnmatch(os.path.basename(n).lower(), only)
        try:
            with zipfile.ZipFile(path) as z:
                if any(i.flag_bits & 1 for i in z.infolist()):
                    raise ToolError(PASSWORD % name)
                names = [n for n in z.namelist() if want(n)]
                big = any(z.getinfo(n).compress_type == 9 for n in names)
                if not (big and find_7z()):
                    if big:
                        _unzip64(path, dest, names)
                    else:
                        for n in names:
                            tick()
                            z.extract(n, dest)
                    return
        except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error, struct.error, IndexError):
            pass  # perhaps 7-Zip or Windows can still read it
    z = find_7z()
    tar = None if z else find_tar()
    if not (z or tar):
        raise ToolError(DAMAGED % name if kind == "zip" else NO_7Z)
    try:
        if z:
            run([z, "x", "-y", "-o" + dest, path] + ([only, "-r"] if only else []), tick=tick)
        else:  # tar matches --include against the whole path inside the download
            run([tar, "-x", "-f", path, "-C", dest] + (["--include", "*" + only] if only else []), tick=tick)
    except RuntimeError as e:
        if re.search(r"password|passphrase|encrypted", str(e), re.I):
            raise ToolError(PASSWORD % name)
        if tar and kind != "zip" and "Not found in archive" not in str(e):
            raise ToolError("%s\n(Windows could not open it: %s)" % (NO_7Z, str(e)[-300:]))
        if "Not found in archive" not in str(e):  # tar's word for 'nothing in it is named like only'
            raise ToolError(DAMAGED % name)


def unpack(path, dest, only=None, log=lambda m: None, depth=0):
    """zip / 7z / rar -> extracted into dest; a folder is used as it is. only: e.g. '*.archive' to extract just those
    files. No .archive file in it but more downloads (a zip in a zip): those are unpacked too, each into a folder with
    its own name. -> the folder to look in."""
    if os.path.isdir(path):
        root = path
    else:
        kind = file_kind(path)
        if not kind:
            known = path.lower().endswith((".zip", ".7z", ".rar", ".archive"))
            raise ToolError(
                DAMAGED % os.path.basename(path)
                if known
                else "%s is not a zip, 7z, rar, folder or .archive." % os.path.basename(path)
            )
        _extract(path, dest, only, kind, log)
        root = dest
    every = lambda: [os.path.join(dp, f) for dp, _, fs in os.walk(root) for f in fs]
    if depth >= 3 or any(f.lower().endswith(".archive") for f in every()):
        return root
    if only and root == dest:  # the downloads inside were not unpacked with the pattern
        _extract(path, dest, None, kind, log)
    inner = sorted(f for f in every() if f.lower().endswith((".zip", ".7z", ".rar")))
    wrong = None
    for f in inner:
        to = os.path.join(dest, "in%d" % depth, os.path.splitext(os.path.basename(f))[0].strip(" ."))
        while os.path.exists(to):
            to += "_"
        try:
            unpack(f, to, only, log, depth + 1)
        except ToolError as e:  # a password on one of them must not cost the others
            if stopped():
                raise
            wrong = wrong or e
            log("%s inside %s could not be opened: %s" % (os.path.basename(f), os.path.basename(path), e))
    if wrong and not glob.glob(os.path.join(glob.escape(dest), "**", "*.archive"), recursive=True):
        raise wrong
    return dest if inner else root


def mesh_ids(a):
    """The hashes of an archive's meshes (of every file when it has no name list); empty when it can't be read."""
    try:
        r = rdar.Rdar(a)
        return {rdar.fnv(n) for n in r.names if n.lower().endswith(".mesh")} or r.hashes()
    except Exception:
        return set()


def pick_variants(arcs, game, log, ask=lambda group, default: default):
    """Archives holding (nearly) the same meshes are alternatives (colour / FOMOD options); the game loads only one of
    them. -> arcs with one per such group: the one in the game (the first in load order if several), else the first by
    name. Refitting every colour is pointless: their refits replace the same files, so again only one would show.
    An archive that shares only a few meshes with another one (a patch, an add-on) is no version of it: both are
    refit, unless only one of them is in the game.
    ask(versions, the one this picks) -> the one to use."""
    ids = {a: mesh_ids(a) for a in arcs}
    version = lambda a, b: len(ids[a] & ids[b]) >= 0.75 * max(len(ids[a]), len(ids[b]))
    groups = []
    for a in arcs:
        g = next((g for g in groups if any(ids[a] & ids[b] for b in g)), None)
        g.append(a) if g else groups.append([a])
    if all(len(g) == 1 for g in groups):
        return arcs
    have = archives_in_game(game) if game else set()
    name = lambda a: os.path.basename(a).lower()
    keep = set()
    import refit

    stem = lambda a: os.path.splitext(name(a))[0]
    for g in groups:
        # a Garment Support add-on of the main file is not another version: both are refit, the add-on's meshes win
        gs = [a for a in g if refit.GS_ADDON.search(name(a)) and any(stem(b) in name(a) for b in g if b != a)]
        if gs:
            mains = [b for b in g if b not in gs and any(stem(b) in name(a) for a in gs)]
            keep.update(gs + mains)
            log(
                "%s: the Garment Support add-on of %s; both are refit together, the add-on's meshes (with garment "
                "support) take the place of the main file's."
                % (", ".join(os.path.basename(a) for a in gs), ", ".join(os.path.basename(b) for b in mains))
            )
            if len(gs + mains) == len(g):
                continue
            g = [a for a in g if a not in gs and a not in mains]
        kinds = []
        for a in g:
            k = next((k for k in kinds if any(version(a, b) for b in k)), None)
            k.append(a) if k else kinds.append([a])
        picks, there = [], []  # there: the picks of which a version is in the game
        for g in kinds:
            inst = [a for a in g if name(a) in have]
            first = min(
                inst or g, key=lambda a: (bool(SECOND.search(name(a))), name(a))
            )  # archives load by name; the first one loaded wins
            pick = ask(g, first) if len(g) > 1 else first
            picks.append(pick)
            if inst:
                there.append(pick)
            if len(g) == 1:
                continue
            log(
                "This download has %d versions of the same clothes (%s); the game shows only one. Refitting %s, %s."
                % (
                    len(g),
                    ", ".join(sorted(os.path.basename(a) for a in g)),
                    os.path.basename(pick),
                    "the one you picked"
                    if pick != first
                    else "the one in your game"
                    if inst
                    else "the first one. For another one, install that one first, or pick its .archive file",
                )
            )
        inst = there
        if inst and len(inst) < len(picks):
            log(
                "Skipping %s: it changes some of the same pieces as %s, and only that is in your game."
                % (
                    ", ".join(os.path.basename(a) for a in picks if a not in inst),
                    ", ".join(os.path.basename(a) for a in inst),
                )
            )
        elif len(picks) > 1:
            log(
                "%s change some of the same pieces (a patch or add-on); all of them are refit. Where two hold the same "
                "piece, the game shows the one of the first by name."
                % ", ".join(os.path.basename(a) for a in sorted(picks, key=name))
            )
        keep.update(inst or picks)
    return [a for a in arcs if a in keep]


def prepare_input(path, dest, log, src="vanilla", game=None, pick=(), seen=None, only=None):
    """zip/7z/rar/folder/.archive -> list of the .archive files to refit (copied/extracted under dest).
    Downloads with several body versions (Vanilla / EBB / Angel folders with the same files) -> the one for src
    (the body the outfit is made for), else the vanilla one. Warns when the chosen files look made for another body.
    Several colour versions of the same clothes -> one (pick_variants): the one named in pick (paths inside the
    download), else the one in the game, else the first. seen: a list that gets ([those versions], the one used), as
    paths inside the download. only: see unpack()."""
    os.makedirs(dest, exist_ok=True)
    if not os.path.isdir(path) and path.lower().endswith(".archive") and file_kind(path) in ("archive", None):
        shutil.copy(path, dest)
        variant_warning([shown_name(path)], log, src)
        return [os.path.join(dest, os.path.basename(path))]
    root = unpack(path, dest, only, log)
    arcs = sorted(glob.glob(os.path.join(root, "**", "*.archive"), recursive=True))
    if not arcs:
        raise ToolError("No .archive file found in %s." % os.path.basename(path))
    ids = {a: mesh_ids(a) for a in arcs}
    shares = lambda a, b: bool(ids[a] & ids[b])

    def ask(group, default):
        same = lambda a, b: os.path.getsize(a) == os.path.getsize(b) and filecmp.cmp(a, b, shallow=False)
        if all(same(a, group[0]) for a in group[1:]):  # the same file several times
            return default
        there = os.path.join(mod_dir(game), os.path.basename(default)) if game else ""
        if os.path.isfile(there) and len({os.path.basename(a).lower() for a in group}) == 1:
            default = next((a for a in group if same(a, there)), default)  # one name in several folders
        rel = {a: os.path.relpath(a, root) for a in group}
        got = next((a for a in group if rel[a] in pick), default)
        if seen is not None:
            seen.append((sorted(rel.values(), key=str.lower), rel[got]))
        return got

    chosen = pick_variants(choose_archives(arcs, root, log, src, shares, ask), game, log, ask)
    # the chosen files' own paths say more than the download's name, so they are looked at first
    variant_warning(
        [os.path.relpath(a, root) for a in chosen] + [shown_name(path)], log, src
    )
    return chosen


def find_versions(inputs, made, game, log, cancel):
    """Which of these downloads hold several versions of the same clothes: {input: [([versions], the one used without
    asking), ...]}, paths inside the download, for prepare_input's pick. made: {input: body it is made for}.
    ponytail: such a download is unpacked twice (only its .archive files here); one with a single .archive is not."""
    import support

    _JOB.cancel = cancel
    out, older = {}, older_downloads(inputs)
    try:
        rdar.init_oodle(game)  # to read the file names in the archives
    except Exception:
        return out  # the refit says what is wrong with the game folder
    for inp in inputs:
        if inp in older or (os.path.isfile(inp) and inp.lower().endswith((".archive", ".gameclothes"))):
            continue
        try:
            n = sum(f.lower().endswith(".archive") for f in support.input_files(inp)[1])
        except Exception:
            n = 0  # named wrongly or damaged: unpacking it tells
        if n == 1:
            continue
        stop_here()
        log("Looking for several versions in %s ..." % os.path.basename(inp))
        work, seen = _work_dir("look"), []
        try:
            prepare_input(inp, os.path.join(work, "in"), lambda m: None, made[inp], game, (), seen, "*.archive")
        except Exception:
            stop_here()
            seen = []  # the refit of this outfit says why
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if seen:
            out[inp] = seen
    return out


REFIT_NAME = re.compile(
    r"^!*([a-z]+)Refit_", re.I
)  # this tool's own output: AngelRefit_x, !!!EveRefit_x
PACK_NAME = re.compile(REFIT_NAME.pattern + r"(zz_)?\d+_outfits_[0-9a-f]{7}\.archive$", re.I)  # 'All refits in one .archive'


BODY_AFTER = re.compile(r"(?i)[^a-z']*($|[\\/]|(archive|zip|7z|rar)$|(?<=\d\.\d)|(refits?|body|base_?mod|versions?|ver|v|uvt?|vtk|ks|edit)(?![a-z]))")


def says_body(t, m):
    """Is the body word m found in t meant as a body? Most always are. One that is also an ordinary word (bodies.json:
    ordinary_words) is not when it only describes the clothes: first in the name, a word like 'Dress' after it, and not
    in capitals ('LUSH top')."""
    n = 2 if m.re.groups else 0
    word, rest = m.group(n), t[m.end(n) :]
    if word.lower() not in bodies()["ordinary_words"] or BODY_AFTER.match(rest):
        return True
    if len(word) > 2 and word.isupper() and not re.match(r"[\W_]*[A-Z]{2}", rest):
        return True
    return bool(re.search(r"[A-Za-z][^\\/]*$", t[: m.start(n)]))


def guess_body(texts, use=()):
    """The body an outfit looks made for, from file / folder names: -> (word, body tag) for a body this tool knows,
    (word, None) for another body (EBB, RB, ...), None when the names don't say. Earlier texts win. use: see known_bodies."""
    tags = known_bodies(*use)
    for t in texts:
        m = REFIT_NAME.match(os.path.basename(t))
        if m and m.group(1).lower() in bodies()["bodies"]:
            return m.group(1), m.group(1).lower()
    for t in texts:  # the body word that comes first in a name wins ('EVE Body - Full Vanilla Refit' = EVE)
        hits = [
            (m.start(2 if m.re.groups else 0), m, tag)
            for tag in tags
            for m in [next((m for m in hint_rx(tag, use).finditer(t) if says_body(t, m)), None)]
            if m
        ]
        if hits:
            _, m, tag = min(hits, key=lambda h: h[0])
            return m.group(2 if m.re.groups else 0), tag
    for t in texts:  # another body; 'Eve' / 'angel' that aren't hints above (e.g. a character's name) don't count
        for m in VARIANT_BODY.finditer(t):
            if says_body(t, m) and (m.group(2).lower() not in tags or bodies()["bodies"][m.group(2).lower()].get("held") or m.group(2).lower() in bodies()["ordinary_words"]):
                return m.group(2), None
    return None


def variant_warning(texts, log, src="vanilla"):
    """Warn (never block) when the outfit's name or folders say it was made for another body than src."""
    g = guess_body(texts, (src,))
    if not g or g[1] == src:
        return
    word, tag = g
    if tag and {bodies()["bodies"][t].get("game") for t in (tag, src)} == {True}:
        return  # 'vanilla' = the normal body of either V (a download for both: 'Vanilla Fem and Vanilla Male')
    if tag and bodies()["bodies"][tag].get("held"):
        tag = None  # not offered in the window yet: 'Outfit made for' can't be set to it
    if tag is None and src == "vanilla":
        log(
            "This looks like a version made for another body (%s). Refits work best from the outfit's normal "
            "(vanilla) version — download that one if the outfit has it." % word
        )
    elif tag is None:
        log(
            "This looks like a version made for another body (%s), not for %s. This tool can't refit from %s "
            "yet; use the outfit's vanilla or %s version if it has one."
            % (word, body_name(src), word, body_name(src))
        )
    else:
        log(
            "Warning: this outfit looks made for %s ('%s' in its name), but 'Outfit made for' is set to %s. "
            "If the name is right, set 'Outfit made for' to %s and refit again — otherwise the outfit is reshaped "
            "from the wrong body and won't fit."
            % (body_name(tag), word, body_name(src), body_name(tag))
        )


# versions that are not the first choice when nothing else tells several apart: VTK's vanilla body with other breasts, male V
SECOND = re.compile(r"(big|small)[ _]?vanilla|vanilla[ _]?(big|small)(?![a-z])|(?<![a-z])(male|masc)v?(?![a-z])", re.I)


def _plain_stem(path, use=()):
    """An archive's name without the words that only say which body it is for: 'Dress_EBB' = 'Dress - Vanilla'."""
    words = set("vanilla hyst body version refit big small boobs bigboobs smallboobs".split())
    words |= {w for b in known_bodies(*use) for h in bodies()["bodies"][b].get("hints", [b]) for w in re.split(r"\W+", h.lower())}
    s = re.split(r"[\W_]+", os.path.splitext(os.path.basename(path))[0].lower())
    return "".join(w for w in s if w not in words and not VARIANT_BODY.fullmatch(w))


def choose_archives(arcs, root, log, src="vanilla", shares=lambda a, b: False, ask=lambda group, default: default):
    """The .archive files to use out of a download's (paths under root, sorted). Several body versions -> the one
    for src, else the vanilla one. Works on names only (the support report uses it on a zip's file list); shares: do
    two of them hold a same mesh? (when the files can be read); ask: see pick_variants"""
    arcs = sorted(arcs)
    rx = lambda t: hint_rx(t, (src,))
    want = rx(src)
    others = [rx(t) for t in known_bodies(src) if t != src]
    other_body = lambda s: VARIANT_BODY.search(s) or any(r.search(s) for r in others)
    label = "vanilla" if src == "vanilla" else body_name(src)
    groups = {}
    for a in arcs:
        groups.setdefault(os.path.basename(a).lower(), []).append(a)
    chosen = []
    for same in groups.values():
        if len(same) == 1:
            chosen.append(same[0])
            continue
        rel = lambda a: os.path.relpath(a, root)
        folder = lambda a: os.path.dirname(
            rel(a)
        )  # same file name: only the folder tells the versions apart
        van = (
            [a for a in same if want.search(folder(a))]
            or [a for a in same if re.search("vanilla", folder(a), re.I)]
            or [a for a in same if not other_body(folder(a))]
            or same
        )
        van.sort(key=lambda a: bool(SECOND.search(folder(a))))
        use = ask(van, van[0]) if len(van) > 1 else van[0]
        chosen.append(use)
        at = lambda a: folder(a) or "the main one"
        log(
            "This download has %d versions of %s; using %s, %s."
            % (
                len(same),
                os.path.basename(use),
                at(use),
                ("it is the only one for %s" % label if want.search(folder(use)) else "none is named for %s and this one names no other body" % label)
                if len(van) == 1
                else "the one in your game or the one you picked"
                if use != van[0]
                else "the first that fits (also there: %s). For another one, add its .archive file by itself"
                % ", ".join(at(a) for a in van if a != use),
            )
        )
    # different names per body (Vanilla\a.archive + EBB\a_ebb.archive, or a_vanilla / a_rb side by side)
    rels = {a: os.path.relpath(a, root) for a in chosen}
    if not any(
        want.search(r) for r in rels.values()
    ):  # no version for src: fall back to the vanilla one
        want, label = rx("vanilla"), "vanilla"
        other_body = lambda s: (
            VARIANT_BODY.search(s)
            or any(rx(t).search(s) for t in known_bodies(src) if t != "vanilla")
        )
    if any(want.search(r) for r in rels.values()):
        mine = [a for a, r in rels.items() if want.search(r)]
        # a body word only in the file's own name can be an ordinary word ('Flat Boots', 'Angel Wings'): it is another
        # body's version when the file is otherwise named like a wanted one or holds the same meshes
        drop = [
            a
            for a, r in rels.items()
            if other_body(r)
            and not want.search(r)
            and (
                other_body(os.path.dirname(r))
                or any(_plain_stem(a, (src,)) == _plain_stem(b, (src,)) or shares(a, b) for b in mine)
            )
        ]
        for a in drop:
            log(
                "Skipping %s (a version for another body; the %s one is used)."
                % (rels[a], label)
            )
        chosen = [a for a in chosen if a not in drop]
    return chosen


# ---------------- install / uninstall ----------------


class _InstallLock:
    """Held while the game's mod folder and the uninstall list are changed. The window takes it before closing, so closing
    never cuts a copy in half. It also counts between two copies of the tool: a lock on a file, which Windows lifts when
    the program that has it ends."""

    def __init__(self):
        self._here, self._file = threading.Lock(), None

    def acquire(self, timeout=-1):
        end = time.monotonic() + timeout
        if not self._here.acquire(timeout=timeout):
            return False
        try:
            os.makedirs(DATA, exist_ok=True)
            f = open(os.path.join(DATA, "installed.lock"), "ab")
        except OSError:  # then only this window is locked, writing the list will say what is wrong
            return True
        while True:
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                self._file = f
                return True
            except OSError:
                if 0 <= timeout and time.monotonic() >= end:
                    f.close()
                    self._here.release()
                    return False
                time.sleep(0.05)

    def release(self):
        f, self._file = self._file, None
        if f:
            f.close()
        self._here.release()

    def __enter__(self):
        self.acquire()

    def __exit__(self, *_):
        self.release()


INSTALL_LOCK = _InstallLock()
GAME_TOP = (
    "r6",
    "red4ext",
    "bin",
)  # folders of a download that go to the same place in the game folder


def _installed_path():
    return os.path.join(DATA, "installed.json")


BAD_LIST = (
    "The list of what this tool installed into your game was damaged and could not be read. It is kept as %s. Files "
    "installed before today are still in the game but not in the list any more: remove them by hand from "
    "<game>\\archive\\pc\\mod (refits are named like AngelRefit_... or !!!AngelRefit_...)."
)


def bad_list():
    """Path of the damaged uninstall list that was put aside, None if there is none."""
    return next(iter(sorted(glob.glob(glob.escape(_installed_path()[:-5]) + "*.bad"), reverse=True)), None)


def installed(log=lambda m: None):
    """The uninstall list. A damaged one is put aside (.bad) and named in the log, never quietly replaced; one that
    can't be opened right now raises, so nothing overwrites it."""
    p = _installed_path()
    try:
        with open(p, encoding="utf-8") as f:
            lst = json.load(f)
        good = [_whole(e) for e in lst if _usable(e)] if isinstance(lst, list) else []
        if isinstance(lst, list) and len(good) == len(lst):
            return good
    except FileNotFoundError:
        return []
    except (ValueError, RecursionError):  # cut short, or not text
        good = []
    bad = p[:-5] + time.strftime("_%Y-%m-%d_%H%M%S") + ".bad"
    os.replace(p, bad)
    if good:
        _save_installed(good)
        log("%d of %d lines in the list of what this tool installed were damaged and are left out. The list as it was: %s" % (len(lst) - len(good), len(lst), bad))
    else:
        log(BAD_LIST % bad)
    return good


def _usable(e):
    """Does an entry of the uninstall list say which file it is about?"""
    return isinstance(e, dict) and all(isinstance(e.get(k), str) and e[k] and "\0" not in e[k] for k in ("file", "folder"))


def _whole(e):
    """An entry of the uninstall list (edited by hand, damaged) without what has the wrong type, so nothing that reads it stops."""
    e = {k: v for k, v in e.items() if k not in ("rel", "kind", "outfit", "date") or isinstance(v, str)}
    e.setdefault("date", "")
    st = e.get("stamp")
    if st is not None and not (isinstance(st, list) and len(st) == 2 and all(isinstance(x, (int, float)) for x in st)):
        del e["stamp"]
    if "again" in e:
        rs = again_parts(e["again"])
        rs = [_whole_part(r) for r in rs] if isinstance(rs, list) else [None]
        if None in rs:
            del e["again"]  # then it counts as one the list says nothing about
        elif e["again"].get("pack"):
            e["again"] = {**e["again"], "pack": rs}
        else:
            e["again"] = rs[0]
    return e


def _whole_part(r):
    """The same for how one refit was made: a wrong option is as not picked. None: what it was made from is not to be read."""
    if not isinstance(r, dict) or not all(isinstance(r.get(k), str) and "\0" not in r[k] for k in ("source", "made", "body")):
        return None
    out = dict(r)
    for k in "addons", "pick":
        out[k] = [x for x in r.get(k) or () if isinstance(x, str) and "\0" not in x] if isinstance(r.get(k), list) else []
    for k in "replace_own", "copy_moves", "partly":
        out[k] = bool(r.get(k)) if isinstance(r.get(k), (bool, int)) else False
    for k in "chest_room", "butt_room":
        out[k] = chest_room_value(True, r.get(k))
    for k in "pasties_shift", "pasties_side":
        out[k] = pasties_value(True, r.get(k))
    out["chest"] = r["chest"] if r.get("chest") in CHEST_SHAPES else ""
    return out


def _save_installed(lst):
    os.makedirs(DATA, exist_ok=True)
    tmp = _installed_path() + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lst, f, indent=1)
        f.flush()
        os.fsync(f.fileno())  # on the disk before the old list goes: a power cut leaves one of the two whole
    os.replace(tmp, _installed_path())


def _copy(src, dst):
    """Copy under a temporary name, then rename: a file in the game is either complete or not there."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        shutil.copy2(src, dst + ".part")
        os.replace(dst + ".part", dst)
    except OSError:  # e.g. the game holds the old file open, or the disk is full: leave nothing half-done behind
        if os.path.exists(dst + ".part"):
            os.remove(dst + ".part")
        raise


def _drop(p):
    """Delete a file, also a write-protected one. One that can't go right now stays: its name says it is a leftover."""
    try:
        os.chmod(p, 0o600)
        os.remove(p)
    except OSError:
        pass


def change_files(put, gone=(), then=lambda: None):
    """The one way to write or delete files that belong together (a refit's .archive with its .xl, and the older refit they
    replace): all of it happens, or nothing. put: {place: the new file, copied there}; gone: files to take away; then: the
    last step (saving the uninstall list). When anything fails (the game holds a file open, the disk is full, the list
    can't be written) everything is as before and the error goes on to the caller.
    The .archive goes first and comes last, so not even a crash in between leaves one without its .xl.
    A note in the tool's folder names the files while it goes on, so mend_changes() can put them right after such a crash."""
    last = lambda p: p.lower().endswith(".archive")
    aside, new = [], []
    note = os.path.join(DATA, "changing_p%d_%d.json" % (os.getpid(), threading.get_ident()))
    plan = {
        "put": {os.path.abspath(p): _stamp_of(src) for p, src in put.items()},
        "had": {os.path.abspath(p): _stamp_of(p) for p in [*put, *gone] if os.path.exists(p)},
    }
    try:
        _write_note(note, plan)
        for dst, src in put.items():
            _copy(src, dst + ".new")
        for p in sorted(dict.fromkeys([*put, *gone]), key=last, reverse=True):
            if os.path.exists(p):
                os.replace(p, p + ".old")
                aside.append(p)
        for p in sorted(put, key=last):
            os.replace(p + ".new", p)
            new.append(p)
        then()
        _write_note(note, {**plan, "done": True})
    except BaseException:
        for p in reversed(new):
            _drop(p)
        for p in reversed(aside):
            os.replace(p + ".old", p)
        for p in put:
            _drop(p + ".new")
        _drop(note)
        raise
    for p in aside:
        _drop(p + ".old")
    _drop(note)


def _write_note(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(d, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".part", path)


def mend_changes(log=lambda m: None):
    """Files a hard stop (power cut, Task Manager) in the middle of change_files() left as .old / .new: back to how it was
    before or, when only the cleaning up was missing, that is done. Only files its note names and that still are, by size
    and time, what the note says; when one is in use now, the next start tries again."""
    is_ = lambda p, stamp: os.path.isfile(p) and _stamp_of(p) == stamp
    count = []

    def away(p):
        os.chmod(p, 0o600)
        os.remove(p)
        count.append(p)

    for note in glob.glob(os.path.join(glob.escape(DATA), "changing_p*_*.json*")):
        try:
            if _running(int(os.path.basename(note).split("_")[1][1:])):
                continue
            if note.endswith(".part"):  # stopped while writing it: nothing was changed yet
                _drop(note)
                continue
            with INSTALL_LOCK:
                with open(note, encoding="utf-8") as f:
                    d = json.load(f)
                put, had = d["put"], d["had"]
                lst = {_key(e): e.get("stamp") for e in installed(log)}  # it is written last: with it the change is done
                key = os.path.normcase
                done = d.get("done") or (all(lst.get(key(p)) == s for p, s in put.items()) if put else not any(key(p) in lst for p in had))
                files = sorted({*put, *had}, key=lambda p: p.lower().endswith(".archive"))  # an .archive goes first and comes last
                for p in reversed(files):
                    if p in put and not done and not os.path.exists(p + ".new") and is_(p, put[p]) and (p not in had or is_(p + ".old", had[p])):
                        away(p)  # the new file, already in its place
                for p in files:
                    if p in had and is_(p + ".old", had[p]):
                        if done:
                            away(p + ".old")
                        elif not os.path.exists(p):
                            os.replace(p + ".old", p)
                            count.append(p)
                    for q in (p + ".new", p + ".new.part") if p in put else ():
                        if os.path.isfile(q):
                            away(q)
                _drop(note)
        except OSError as e:
            log("Files of a change that was cut off can't be put right yet: %s" % (explain(e) or e))
        except (ValueError, LookupError, TypeError, AttributeError):  # not a note of ours any more
            _drop(note)
    if count:
        log("The tool was stopped in the middle of changing files last time: %d file(s) put right." % len(count))


def _inside(path, folder):
    a, b = (os.path.normcase(os.path.abspath(x)) for x in (path, folder))
    try:
        return a != b and os.path.commonpath([a, b]) == b
    except ValueError:  # two drives
        return False


def _entry(dst, game, kind, outfit, again=None):
    return {
        **({"again": again} if again else {}),
        "file": os.path.basename(dst),
        "folder": os.path.dirname(dst),
        "rel": os.path.relpath(dst, game),
        "kind": kind,
        "outfit": outfit,
        "date": time.strftime("%Y-%m-%d %H:%M"),
        "stamp": _stamp_of(dst),
    }


def _stamp_of(p):
    """Size and change time of an installed file: uninstall only removes it while it is still the tool's copy."""
    st = os.stat(p)
    return [st.st_size, int(st.st_mtime)]


def restamp(entry, p, log):
    """File p of an entry of the uninstall list was changed by this tool itself: it stays this tool's."""
    lst = installed(log)
    for e in lst:
        if _key(e) == _key(entry):
            e["stamp"] = _stamp_of(p)
    _save_installed(lst)


def _key(e):
    return os.path.normcase(os.path.join(e["folder"], e["file"]))


@contextlib.contextmanager
def _install_errors(log, res):
    """with-block around installing a finished refit: a Windows file error there doesn't lose the refit, it is
    reported in plain words and the outfit still counts as refit (the file is in the output folder)."""
    try:
        yield
    except OSError as e:
        log(
            "The refit is made but could not be installed, nothing was changed in the game: %s\nThe refit is in %s; you can also "
            "copy it into <game>\\archive\\pc\\mod yourself."
            % (explain(e) or e, os.path.dirname(res))
        )


def _refit_body(name):
    """'eve' for !!!EveRefit_x.archive, None for a file that isn't this tool's refit."""
    m = REFIT_NAME.match(os.path.basename(name))
    return m.group(1).lower() if m else None


def xl_beside(archive):
    """The .xl file a refit .archive can come with (refit.xl_extra), whether it is there or not. It gives new mesh
    paths the outfit's materials; without it those meshes crash the game, so the two always travel together."""
    return archive[: -len(".archive")] + ".xl"


def refit_files(archive):
    """A finished refit as the files to hand out: its .xl first (when it has one), then the .archive."""
    x = xl_beside(archive)
    return ([x] if os.path.isfile(x) else []) + [archive]


def _pair(path):
    """The same for an .archive and the .xl beside it, for any other file its own path."""
    k = os.path.normcase(path)
    return os.path.splitext(k)[0] if k.endswith((".archive", ".xl")) else k


def _leaving(entries, game, log):
    """{file: name to show} of these entries of the uninstall list that may be taken out of the game. One that changed since it was
    installed (e.g. the same mod installed again by a mod manager) stays, and its .xl / .archive with it."""
    at = {}
    for e in entries:
        p = os.path.join(e["folder"], e["file"])
        if not os.path.exists(p) and game and e.get("rel"):  # the game folder moved (e.g. another Steam library)
            p = os.path.join(game, e["rel"])
        at[p] = e
    there = {p for p in at if os.path.exists(p)}
    changed = {p for p in there if at[p].get("stamp") and _stamp_of(p) != at[p]["stamp"]}
    out = {}
    for p, e in at.items():
        name = e.get("rel", e["file"])
        if p not in there:
            log("Already gone from the game: %s" % name)
        elif p in changed:
            log("Kept %s: it changed since this tool installed it (another install?)." % name)
        elif _pair(p) in {_pair(c) for c in changed}:
            log("Kept %s: it belongs to the changed file of the same name." % name)
        else:
            out[p] = name
    return out


def install(files, game, log, outfit="", again=None, over=False):
    r"""Copy a refit (its .xl + .archive) into archive\pc\mod, take out the older refit it replaces and note it in the
    uninstall list: all of it or, with an OSError, nothing. -> True, or False when it was held back (the log says why).
    again: how the refit was made, kept in the list for refit_again(). over: a file of the same name is replaced even
    when this tool's list doesn't have it (the user picked the mod folder as output folder)."""
    lst = installed(log)
    mine = {_key(e) for e in lst}
    put = {os.path.join(mod_dir(game), os.path.basename(f)): f for f in files}
    now = {os.path.normcase(p) for p in put}
    # the files of one call are one refit (.xl + .archive): all of them are installed or none. A file of the same name
    # that this tool did not put there is never replaced, so it holds back its partner as well (an .archive without
    # its .xl crashes the game)
    foreign = [os.path.basename(p) for p in put if os.path.exists(p) and os.path.normcase(p) not in mine and not over]
    for f in files if foreign else ():
        name = os.path.basename(f)
        log(
            "Not installed: %s already exists in the game and was not made by this tool."
            % name
            if name in foreign
            else "Not installed: %s (it only works together with %s)."
            % (name, ", ".join(foreign))
        )
    if foreign:
        return False
    held = lambda again, outfit: [shown_name(r["source"]) for r in again_parts(again) or ()] or [outfit]
    new = [outfit_id(o) for o in held(again, outfit)]
    arch = next((f for f in files if f.lower().endswith(".archive")), files[-1])

    def same_outfit(e):
        """Is list entry e a refit of this outfit (one .archive of several: are they all in the new one)? The name alone
        can lie ('Main File'), the mod id too (two files of one page): the refits must also replace the same files."""
        p = os.path.join(e["folder"], e["file"])
        p = p[:-3] + ".archive" if p.lower().endswith(".xl") else p
        return all(
            any(n == name and (m == mod or not (m and mod)) for name, mod in new)
            for n, m in map(outfit_id, held(e.get("again"), e.get("outfit")))
        ) and _same_files(arch, p)

    # an older refit of this outfit that replaces the game's files ('!!!', e.g. made for the other body or with
    # 'Replace the outfit's own version') would win over this one, and one for the same body (1.7 named long
    # outfits differently) is the same thing twice: take it out
    old = {
        _pair(_key(e))
        for e in lst
        if e.get("kind") == "refit"
        and outfit
        and _key(e) not in now
        and (e["file"].startswith("!") or (_refit_body(arch) and _refit_body(e["file"]) == _refit_body(arch)))
        and same_outfit(e)
    } | {_pair(k) for k in now}  # the .xl of the refit this one replaces, when it has none itself
    old = [e for e in lst if _pair(_key(e)) in old and _key(e) not in now]
    said = []
    gone = _leaving(old, game, said.append)
    out = {_key(e) for e in old} | now

    change_files(
        put,
        gone,
        lambda: _save_installed([e for e in lst if _key(e) not in out] + [_entry(p, game, "refit", outfit, again) for p in put]),
    )
    for f in files:
        log("Installed into the game: %s" % os.path.basename(f))
    if old:
        log("Taking out the older refit of this outfit, it would win over the new one:")
        for m in said + ["Removed from the game: %s" % n for n in gone.values()]:
            log(m)
    return True


def archives_in_game(game):
    r"""Lower-case names of every .archive under archive\pc\mod, subfolders included (Vortex / MO2 installs), and
    under mods\<name>\archives (REDmod installs)."""
    names = set()
    for top in (mod_dir(game), os.path.join(game, "mods")):
        for dp, _, fs in os.walk(top):
            names.update(f.lower() for f in fs if f.lower().endswith(".archive"))
    return names


def in_load_order(names, listed):
    """Archive names in the order the game loads them: those in modlist.txt (listed: {lower-case name: place}) as they
    stand there, then the others by name, capitals before small letters. The first one that holds a file wins.
    ponytail: nobody documents what the game does with archives missing in the list; last is the common reading."""
    return sorted(names, key=lambda n: (listed.get(n.lower(), len(listed)), n))


def mod_list(game):
    r"""archive\pc\mod\modlist.txt as {lower-case archive name: place}; None when there is none."""
    try:
        with open(os.path.join(mod_dir(game), "modlist.txt"), encoding="utf-8-sig", errors="replace") as f:
            return {n.lower(): i for i, n in enumerate(x.strip() for x in f) if n}
    except OSError:
        return None


def who_wins(refits, game):
    """Refits (.archive files, in the game or about to go there) that the game doesn't show, or not all of: another
    archive in archive\\pc\\mod holds the same files and is loaded first. -> [(refit's name, kind, the other archives,
    files lost, files in the refit)]; kind: how they win: 'list' (modlist.txt), 'name', 'refit' (an older refit), 'pack'
    (an older one with the refits of several outfits), or
    'unlisted': nothing wins, but there is a modlist.txt and the refit is not in it.
    Reads only the lists of contents, and only of archives that load before a refit. REDmods load after all of these."""
    md, listed = mod_dir(game), mod_list(game)
    try:
        names = {f for f in os.listdir(md) if f.lower().endswith(".archive")}
    except OSError:
        return []
    left, size, lost = {}, {}, {}
    for p in refits:
        n = os.path.basename(p)
        try:
            left[n] = rdar.Rdar(p).hashes()
        except Exception:
            continue
        size[n], lost[n] = len(left[n]), {}
        names = {x for x in names if x.lower() != n.lower()} | {n}
    mine, todo = {n: set(h) for n, h in left.items()}, set(left)
    for n in in_load_order(names, listed or {}):
        todo.discard(n)
        if not todo:
            break
        try:
            has = mine[n] if n in mine else rdar.Rdar(os.path.join(md, n)).hashes()
        except Exception:  # broken: the game shows nothing of it
            continue
        for r in todo:
            both = left[r] & has
            if both:
                lost[r][n] = len(both)
                left[r] = left[r] - both
    out = []
    for r, by in lost.items():
        win = sorted(by, key=lambda n: -by[n])
        if win:
            kind = "pack" if PACK_NAME.match(win[0]) else "refit" if REFIT_NAME.match(win[0]) else "list" if win[0].lower() in (listed or {}) else "name"
            out.append((r, kind, win, sum(by.values()), size[r]))
        elif listed and r.lower() not in listed:
            out.append((r, "unlisted", [], 0, size[r]))
    return out


def original_missing(arcs, game):
    """True when one of the outfit's .archive files is nowhere in the game's mod folder."""
    have = archives_in_game(game)
    return any(os.path.basename(a).lower() not in have for a in arcs)


def original_plan(root, arcs):
    r"""How to install the original outfit: -> [(source file, path relative to the game folder)].
    arcs: the .archive files prepare_input picked (the vanilla version), under root. Files already under
    archive\pc\mod\... keep that path; a loose .archive and the .xl files next to it go to archive\pc\mod;
    r6, red4ext and bin folders beside them keep their path."""
    every = glob.glob(os.path.join(root, "**", "*.archive"), recursive=True)
    picked = {os.path.normcase(a) for a in arcs}
    mixed = {
        os.path.normcase(os.path.dirname(a))
        for a in every
        if os.path.normcase(a) not in picked
    }
    plan, roots = {}, set()
    for a in arcs:
        parts = os.path.relpath(a, root).split(os.sep)
        low = [p.lower() for p in parts]
        i = next(
            (
                k
                for k in range(len(low) - 3)
                if low[k : k + 3] == ["archive", "pc", "mod"]
            ),
            None,
        )
        if i is None:  # loose in the download
            dest, groot = os.path.join("archive", "pc", "mod"), os.path.dirname(a)
        else:
            dest, groot = os.path.join(*parts[i:-1]), os.path.join(root, *parts[:i])
        roots.add(groot)
        d = os.path.dirname(a)
        for f in os.listdir(d):
            p, fl = os.path.join(d, f), f.lower()
            other_body = (  # e.g. outfit_ebb.xl beside outfit_vanilla.xl
                os.path.normcase(d) in mixed
                and VARIANT_BODY.search(f)
                and "vanilla" not in fl
            )
            if os.path.normcase(p) == os.path.normcase(a) or (
                fl.endswith(".xl") and os.path.isfile(p) and not other_body
            ):
                plan[os.path.normcase(os.path.join(dest, f))] = (
                    p,
                    os.path.join(dest, f),
                )
    for g in roots:
        for top in os.listdir(g):
            if top.lower() in GAME_TOP and os.path.isdir(os.path.join(g, top)):
                for dp, _, fs in os.walk(os.path.join(g, top)):
                    for f in fs:
                        rel = os.path.relpath(os.path.join(dp, f), g)
                        plan[os.path.normcase(rel)] = (os.path.join(dp, f), rel)
    return sorted(plan.values(), key=lambda x: x[1].lower())


def install_original(plan, game, log, outfit=""):
    """Copy the original outfit into the game and add it to the uninstall list. Skips archives that are already
    somewhere in the mod folder and never overwrites a different file. -> number of files copied."""
    have = archives_in_game(game)
    lst = installed(log)
    put = {}
    for src, rel in plan:
        dst = os.path.normpath(os.path.join(game, rel))
        if not _inside(dst, game):
            log("Not copied: %s would land outside the game folder." % rel)
            continue
        if rel.lower().endswith(".archive") and os.path.basename(rel).lower() in have:
            continue
        if os.path.exists(dst):
            if not filecmp.cmp(src, dst, shallow=False):
                log(
                    "Not copied: %s is already in the game and is different. Kept the one in the game."
                    % rel
                )
            continue
        put[dst] = src
    if put:
        change_files(put, (), lambda: _save_installed(lst + [_entry(p, game, "original", outfit) for p in put]))
    return len(put)


def uninstall(entries, log, locked=False, game=None):
    """Remove the given install-list entries (refits, or originals this tool installed) from the game. An .archive and its
    .xl go together or not at all (without its .xl it would crash the game). A file that changed since (e.g. the same mod
    installed again by a mod manager) is kept. locked: INSTALL_LOCK already held."""
    if not locked:
        with INSTALL_LOCK:  # never at the same time as a refit being installed (both write the list)
            return uninstall(entries, log, True, game)
    failed, why = [], None
    for k in dict.fromkeys(_pair(_key(e)) for e in entries):
        said, both = [], []
        try:
            lst = installed(log)
            both = [e for e in lst if _pair(_key(e)) == k]
            gone = _leaving(both, game, said.append)
            if both:
                change_files({}, gone, lambda: _save_installed([e for e in lst if e not in both]))
        except OSError as x:  # e.g. the game is running: it stays, in the game and on the list; go on with the rest
            failed.append(os.path.basename(k) if not both else both[-1].get("rel", both[-1]["file"]))
            why = x
            continue
        for m in said + ["Removed from the game: %s" % n for n in gone.values()]:
            log(m)
    if failed:
        log("Not removed, still as before: %s. %s" % (", ".join(failed), explain(why) or why))


# ---------------- the whole job ----------------


def body_source(game, tag, body_files=None, log=lambda m: None):
    """Where a body's shape is read from: [the game's content folder] for vanilla, else [the body file the user picked
    (an .archive or a download), or the body mod's .archive installed in the game]. None = not found."""
    if bodies()["bodies"][tag].get("game"):
        return vanilla_sources(game)
    p = (body_files or {}).get(tag)
    if p and os.path.exists(p):
        return [p] + find_parts(game, tag)
    p = find_body_archive(game, tag, log)
    return [p] + find_parts(game, tag) if p else None


def setup(
    game, src, tgt, log, progress=lambda f: None, body_files=None, wk_existing=None, same=False
):
    """Everything needed before refitting from body src to body tgt: -> (wolvenkit exe, {body tag: glb list}).
    body_files: {body tag: file the user picked}. same: src may be tgt (only the chest shape changes)."""
    if not is_game_dir(game):
        raise ToolError(
            "Please choose your Cyberpunk 2077 game folder (the one with the 'bin' and 'archive' folders)."
        )
    if src == tgt and not same:
        raise ToolError(
            "'Outfit made for' and 'Your body mod' are both %s, so there is nothing to refit. Set 'Outfit made for' "
            "to the body the outfit was made for." % body_name(src)
        )
    ensure_oodle(game)
    wk = ensure_wolvenkit(log, progress, wk_existing)
    found = {t: body_source(game, t, body_files, log) for t in (src, tgt)}
    if not found[tgt]:
        raise ToolError(
            NO_BODY
            % (body_name(tgt), bodies()["bodies"][tgt].get("page", ""))
        )
    if not found[src]:
        raise ToolError(
            NO_SOURCE_BODY
            % (
                body_name(src),
                body_name(src),
                body_name(src),
                body_name(src),
                " (%s)" % bodies()["bodies"][src]["page"]
                if bodies()["bodies"][src].get("page")
                else "",
            )
        )
    cages = {}
    for t in found:
        if found[t][0].lower().endswith(".archive"):
            check_body_archive(found[t][0], t)
        cages[t] = ensure_cages(t, found[t], game, wk, log)
    if male_body(src) != male_body(tgt):  # clothes one V has and the other doesn't
        import refit

        cages[src] = refit.body_for_other(cages[src], cages[tgt])
    return wk, cages


MISSING_TEXT = "The original outfit '%s' is not in your game yet. Install it too — the refit only works together with it."


def bad_download(inp, src, game):
    """Why nothing can be taken out of this download (damaged, no .archive in it ...), or "". Quick: only a download
    whose list of files is unreadable or names no .archive is really unpacked."""
    import support

    if os.path.isdir(inp) or inp.lower().endswith((".archive", ".gameclothes")):
        return ""
    try:
        if any(f.lower().endswith(".archive") for f in support.input_files(inp)[1]):
            return ""
    except Exception:
        stop_here()  # else: unpacking it says what is wrong
    work = _work_dir("look")
    try:
        prepare_input(inp, os.path.join(work, "in"), lambda m: None, src, game, (), None, "*.archive")
    except ToolError as e:
        stop_here()
        return str(e)
    except Exception:
        stop_here()  # the refit says why
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return ""


def outcome(r):
    """One line of run_batch's results -> (kind, detail), what the player is told at the end. kind: 'done', 'partly'
    (detail: which pieces are missing), 'failed' (why), 'nothing', 'left out' (why), 'stopped'."""
    _, res, msg, _ = r
    head, _, rest = msg.partition(": ")
    if msg == "ok" or head == "warning":
        return "done", ""
    if msg == "stopped":
        return "stopped", ""
    if head == "incomplete":
        return "partly", rest
    if msg == "nothing to refit":
        return "nothing", ""
    if head == "left out" or msg.startswith("refit together with "):
        return "left out", rest or msg
    return "failed", (rest if head == "nothing could be refit" else msg).strip().split("\n")[0]


def run_batch(
    inputs,
    tag,
    game,
    out_dir,
    log,
    progress=lambda f: None,
    do_install=False,
    body_files=None,
    wk_existing=None,
    cancel=None,
    src="vanilla",
    replace_own=False,
    copy_moves=False,
    make_zip=False,
    chest_room=0.0,
    pasties_shift=0,
    butt_room=0.0,
    chest="",
    pick=None,
    one_archive=False,
    pasties_side=0,
    keep=(),
):
    """Refit every input from body src (the body the outfits are made for) to body tag. -> list of (input, output
    archive or None, message, original missing).
    src: one body for all, or {input: body}. A body whose shape can't be read then fails only its own outfits, and an
    outfit already made for tag is left out.
    original missing: True when the original outfit is not in the game (and was not installed now).
    body_files: {body tag: body file the user picked}.
    cancel: a threading.Event; once set, nothing more is installed and no further outfit is started.
    replace_own: also refit parts the outfit already ships a version for body tag of, replacing that version.
    copy_moves: clothing close to the body gets the body's movement (skin weights), see refit.copy_weights.
    make_zip: also pack each refit into its own zip (archive/pc/mod/...) for Vortex / Mod Organizer 2.
    chest_room: 'Adjust room at the chest' in mm (-2 .. +6, 0 = the normal fit), see refit.refit_mod.
    pasties_shift: 'Move pasties up / down' in mm (-30 .. +30, 0 = the normal place), see refit.refit_mod.
    pasties_side: the same sideways (positive = outwards on both sides).
    butt_room: 'Adjust room at the butt' in mm (-2 .. +6, 0 = the normal fit), see refit.refit_mod.
    chest: 'Chest shape', one of CHEST_SHAPES for all or {input: one}, see refit.refit_mod. With a choice an outfit made
    for tag isn't left out: its tops are refit to the body's other chest shape.
    pick: {input: [versions to use]} for downloads with several versions of the same clothes, see find_versions.
    An input can also be a choice of the game's own clothes (gameclothes.clothes_file).
    one_archive: all refits of this call go into one .archive (+ one .xl), see refit.pack_refits; "whole": only when
    every one of them could be made. With a single outfit there is nothing to put together.
    keep: inputs whose refit in the game is complete: a new one that is only partly done doesn't take its place."""
    import gameclothes, refit

    cancel = cancel or threading.Event()
    _JOB.cancel = cancel
    clean_old_work()
    mend_changes(log)
    if do_install:
        installed(log)  # a damaged list is named before anything is refit
    made = src if isinstance(src, dict) else dict.fromkeys(inputs, src)
    if male_body(tag):  # as in the window: these three are for female V
        chest_room = pasties_shift = pasties_side = 0
    asked = chests = chest if isinstance(chest, dict) else dict.fromkeys(inputs, chest)
    if any(chests.values()) and not bodies()["bodies"][tag].get("uncovered"):
        log("'Chest shape' has no effect: %s has only one chest shape this tool knows." % body_name(tag))
        chests = {}
    reshape = {i for i in inputs if made[i] == tag and chests.get(i)}  # made for tag, but for its other chest
    older = older_downloads(inputs)
    bad = {}  # said now, not after the minutes the body shapes take
    for i in inputs:
        if i in older or (made[i] == tag and i not in reshape) or refit.GS_ADDON.search(shown_name(i)):
            continue
        why = bad_download(i, made[i], game)
        if why:
            bad[i] = why
            log("")
            log("=== %s ===" % os.path.basename(i))
            log("Could not refit this outfit: %s" % why)
    ready, wrong = {}, {}  # body the outfits are made for -> (wolvenkit exe, cages) / why it can't be used
    want = list(dict.fromkeys(made[i] for i in inputs if i not in bad))
    todo = [s for s in want if s != tag or reshape] or ([] if bad else want)  # only outfits made for tag: setup says so
    for s in todo:
        try:
            ready[s] = setup(game, s, tag, log, progress, body_files, None if ready else wk_existing, bool(reshape))
            log("Changing the chest shape of outfits made for %s." % body_name(tag) if s == tag else "Refitting from %s to %s." % (body_name(s), body_name(tag)))
        except ToolError as e:
            if stopped():
                raise
            wrong[s] = e
    if todo and not ready:
        raise next(iter(wrong.values()))
    for s, e in wrong.items():
        log("Outfits made for %s can't be refit now: %s" % (body_name(s), e))
    if not bodies()["bodies"][tag].get("game"):
        rigs = rig_mods(game)
        if rigs:
            log(RIG_NOTE % (", ".join(rigs), "s" if len(rigs) == 1 else ""))
            if not copy_moves:
                log(MOVES_HINT)
    os.makedirs(out_dir, exist_ok=True)
    beside = _output_beside(game, out_dir)
    direct, out_dir = bool(beside), beside or out_dir
    if direct:
        log("Your output folder is the game's mod folder. The refits go there; a copy of each is in %s." % out_dir)
    results = []
    # a Garment Support add-on dropped next to its main file's download joins that refit
    key = lambda p: re.sub(r"[^a-z0-9]", "", outfit_id(shown_name(p))[0])
    used = set()  # output names of this batch
    originals = {}  # one_archive: {place in results: what add_original needs}
    addon = {}
    for a in inputs:
        if a not in older and refit.GS_ADDON.search(shown_name(a)):
            m = [b for b in inputs if b != a and b not in older and key(b) and key(a).startswith(key(b)) and not refit.GS_ADDON.search(shown_name(b))]
            if m:
                addon[a] = max(m, key=lambda b: len(key(b)))
    stage = _work_dir("one") if one_archive and len(set(inputs) - set(older) - set(addon)) > 1 else None
    single_out, parts = out_dir, []  # parts: what the one archive is made of
    if stage:
        out_dir = os.path.join(stage, "out")
    for i, inp in enumerate(inputs):
        if inp in addon:
            log("")
            log("=== %s ===" % os.path.basename(inp))
            log("The Garment Support add-on of %s: refit together with it (one refit)." % os.path.basename(addon[inp]))
            results.append((inp, None, "refit together with %s" % shown_name(addon[inp]), False))
            continue
        if inp in older:
            log("")
            log("=== %s ===" % os.path.basename(inp))
            log("Left out: %s in this list is the same outfit, %s." % (
                os.path.basename(older[inp]),
                "only newer" if nexus_parts(shown_name(older[inp]))[2] > nexus_parts(shown_name(inp))[2]
                else "downloaded twice"))
            results.append((inp, None, "left out: the same outfit as %s" % shown_name(older[inp]), False))
            continue
        if cancel.is_set():
            break
        src = made[inp]
        if src == tag and inp not in reshape:
            log("")
            log("=== %s ===" % os.path.basename(inp))
            log("Left out: it is made for %s, so it already fits." % body_name(tag))
            results.append((inp, None, "left out: already made for %s" % body_name(tag), False))
            continue
        if inp in bad or src in wrong:
            results.append((inp, None, bad.get(inp) or str(wrong[src]), False))
            continue
        wk, cages = ready[src]
        name = outfit_name(inp)
        shown = shown_name(inp)
        # two downloads of the same name: from other places than Nexus, or two different files of one Nexus page
        other = name + "_" + hashlib.sha1(os.path.abspath(inp).encode()).hexdigest()[:7]
        if name.lower() in used:
            name = other
        used.add(name.lower())
        log("")
        log("=== %s ===" % os.path.basename(inp))
        work = _work_dir("job")
        try:
            mine, seen = (pick or {}).get(inp) or (), []
            own = gameclothes.is_choice(inp)
            if own and (src != "vanilla" or male_body(tag)):
                raise ToolError("The game's own clothes are made for the normal female body: 'Outfit made for' must be Vanilla, and 'V:' Female V.")
            clothes = gameclothes.unpack(inp, os.path.join(work, "src"), game, tag, log) if own else None
            arcs = [] if own else prepare_input(inp, os.path.join(work, "in"), log, src, game, mine, seen)
            extra = [a for a, m in addon.items() if m == inp]
            for k, a in enumerate(extra):
                arcs += prepare_input(a, os.path.join(work, "in%d" % (k + 1)), log, src, game, (pick or {}).get(a) or ())
            if extra:
                arcs = pick_variants(arcs, game, log)
            left_out = []  # parts that belong to the refit but could not be made (refit_mod's 'incomplete')
            for a in list(arcs):
                try:
                    check_names(a)
                except ToolError as e:  # the outfit's other files are refit without it
                    arcs.remove(a)
                    if not arcs:
                        raise
                    log("Warning: %s" % e)
                    left_out.append(str(e))
            warns = []  # refit_mod's warnings: the refit is made, but something about it may be wrong
            res = None if own and not clothes else refit.refit_mod(
                arcs,
                name,
                work,
                out_dir,
                src,
                tag,
                cages,
                wk,
                game,
                log,
                lambda f: progress((i + f) / len(inputs)),
                # a single .archive is copied: its yaml (garment layers) is beside the original
                [inp]
                if os.path.isfile(inp) and inp.lower().endswith(".archive")
                else arcs,
                replace_own,
                copy_moves,
                chest_room,
                pasties_shift,
                left_out,
                warns,
                butt_room=butt_room,
                pasties_side=pasties_side,
                chest=chests.get(inp) or "",
                other_name=other,
                clothes=clothes,
            )
            if left_out:
                log(
                    "%s: %s"
                    % (
                        "This refit is INCOMPLETE" if res else "Nothing could be refit",
                        "; ".join(left_out),
                    )
                )
            if res and not stage:
                drop_old_output(res, shown, log)
            missing = bool(res) and not own and original_missing(arcs, game)
            again = dict(
                source=os.path.abspath(inp),
                addons=[os.path.abspath(a) for a in extra],
                pick=[used_one for _, used_one in seen],
                made=src,
                body=tag,
                chest=asked.get(inp) or "",  # kept also while this body has one chest shape, for a later body
                replace_own=replace_own,
                copy_moves=copy_moves,
                chest_room=chest_room,
                pasties_shift=pasties_shift,
                butt_room=butt_room,
                pasties_side=pasties_side,
                partly=bool(left_out),
            )
            if res and stage:  # everything else happens once all are made, in _one_archive
                os.rename(os.path.join(work, "pack"), os.path.join(stage, str(i)))
                parts.append((i, shown, os.path.join(stage, str(i)), res, again))
            if res and make_zip and not stage:
                zip_refit(res, log)
            put_in = not (res and (do_install or direct)) or stage
            if res and left_out and inp in keep:
                log("Not installed: the refit in your game is complete and this new one is not, so the old one stays. The new one is in %s." % out_dir)
                results.append((inp, None, "incomplete: %s; the complete old refit stays in the game" % "; ".join(left_out), missing))
                continue
            if res and (do_install or direct) and not stage:
                with INSTALL_LOCK, _install_errors(log, res):
                    if cancel.is_set():
                        log("Stopped before installing.")
                        break
                    put_in = install(refit_files(res), game, log, shown, again, direct)
                    if own and put_in:
                        gameclothes.take_out_of_older(res, game, wk, log)
                    if direct:  # refits this tool's list doesn't have
                        drop_old_output(os.path.join(mod_dir(game), os.path.basename(res)), shown, log)
                    if do_install:
                        missing = not own and add_original(inp, arcs, work, game, log, shown)
            elif missing and not (stage and do_install):
                log(MISSING_TEXT % shown)
            if not put_in:
                left_out.append("the refit is made but not installed into the game (the log says why)")
            msg = "ok" if res else "nothing to refit"
            if not res and refit.GS_ADDON.search(shown):
                log(
                    "%s looks like a Garment Support add-on. Refit it together with its main file (add both), or refit "
                    "just the main file while this add-on is installed: the refit then starts from the add-on's meshes."
                    % shown
                )
            if left_out:
                msg = ("incomplete: " if res else "nothing could be refit: ") + "; ".join(left_out)
            elif warns:
                msg = "warning: " + "; ".join(warns)
            results.append((inp, res, msg, missing))
        except (
            Exception
        ) as e:  # keep going with the next outfit; full detail goes to the log
            if cancel.is_set():  # 'Stop' clicked or the window closed: a killed tool's error is just that
                log("Stopped. Nothing was kept from this outfit.")
                results.append((inp, None, "stopped", False))
                break
            why = explain(
                e
            )  # a ToolError's own text, or plain words for Windows file errors
            log(
                "Could not refit this outfit: %s" % why
                if why
                else "Could not refit this outfit (unexpected error): %r" % e
            )
            results.append((inp, None, why or repr(e), False))
        finally:
            if stage and do_install and results and results[-1][0] == inp and results[-1][3]:
                originals[len(results) - 1] = (inp, arcs, work, game, log, shown)  # installed after the refits
            elif not os.environ.get("BODYREFIT_KEEP_WORK"):
                shutil.rmtree(work, ignore_errors=True)
        progress((i + 1) / len(inputs))
    if stage:
        try:
            return _one_archive(results, parts, inputs, originals, tag, single_out, stage, next(iter(ready.values()), [""])[0], game, log, do_install,
                                make_zip, cancel, one_archive == "whole", direct)
        finally:
            for d in [stage] + [o[2] for o in originals.values()]:
                shutil.rmtree(d, ignore_errors=True)
    return results


def zip_refit(res, log):
    """The finished refit res in a zip of its own for a mod manager."""
    zp = os.path.splitext(res)[0] + ".zip"
    with zipfile.ZipFile(zp + ".part", "w", zipfile.ZIP_DEFLATED) as z:
        for f in refit_files(res):
            z.write(f, "archive/pc/mod/" + os.path.basename(f))
    os.replace(zp + ".part", zp)
    log("Zip for Vortex / Mod Organizer 2: %s" % os.path.basename(zp))


def add_original(inp, arcs, work, game, log, shown):
    """The original outfit into the game when it is not there. -> is it still missing?"""
    if not original_missing(arcs, game):
        log("Original outfit already installed — kept as is")
        return False
    root = inp if all(_inside(a, inp) for a in arcs) else os.path.join(work, "in")
    try:
        n = install_original(original_plan(root, arcs), game, log, shown)
    except OSError as e:
        log("The original outfit could not be installed: %s" % (explain(e) or e))
        return True
    missing = original_missing(arcs, game)
    if n and not missing:
        log("Original outfit was not installed — installed it now (%d files)" % n)
    else:
        log("The original outfit could not be installed completely (see above). Please install it yourself.")
    return missing


def _one_archive(results, parts, inputs, originals, tag, out_dir, stage, wk, game, log, do_install, make_zip, cancel, whole, direct=False):
    """The end of run_batch with one_archive: the finished refits become one, which is zipped and installed like a
    single one. -> run_batch's results; the archive of every outfit in it is the one."""
    import gameclothes, refit

    made = {inputs[p[0]]: k for k, p in enumerate(parts)}
    fail = lambda why: [(r[0], None, why, False) if r[0] in made else r for r in results]
    if not parts:
        return results
    if cancel.is_set():
        log("Stopped: the refits made so far were not put together, nothing was kept.")
        return fail("stopped")
    if whole and any(outcome(r)[0] in ("failed", "partly") for r in results):
        why = "not every outfit of this .archive could be refit, so the old one stays"
        log("%s." % why.capitalize())
        return fail(why)
    names = sorted(outfit_name(inputs[p[0]]).lower() for p in parts)
    # zz_: loaded after the single refits, so an outfit that is refit alone later shows
    name = "zz_%d_outfits_%s" % (len(parts), hashlib.sha1("|".join(names).encode()).hexdigest()[:7])
    try:
        res, clash = refit.pack_refits([p[1:4] for p in parts], name, tag, out_dir, stage, wk, game, log)
    except Exception as e:
        if cancel.is_set():
            return fail("stopped")
        why = explain(e) or repr(e)
        log("Could not put the refits into one .archive: %s" % why)
        return fail(why)
    for p in parts:  # its single refit from before would win over the new one when the output folder is copied
        old = os.path.join(out_dir, os.path.basename(p[3]))
        try:
            if os.path.isfile(old) and rdar.Rdar(old).hashes() <= rdar.Rdar(res).hashes():
                change_files({}, [f for f in refit_files(old) + [old[:-8] + ".zip"] if os.path.isfile(f)])
                log("Took the older refit of this outfit out of the output folder: %s" % os.path.basename(old))
        except Exception as e:  # the new refit is fine all the same
            log("An older refit of this outfit may still be in the output folder: %s" % (explain(e) or e))
    if make_zip:
        zip_refit(res, log)
    note, still = "", {}
    if do_install or direct:
        put_in = False
        with INSTALL_LOCK, _install_errors(log, res):
            if cancel.is_set():
                log("Stopped before installing.")
                return fail("stopped")
            shown = "%d outfits: %s" % (len(parts), ", ".join(p[1] for p in parts))
            put_in = install(refit_files(res), game, log, shown, {"body": tag, "pack": [p[4] for p in parts]}, direct)
            if put_in and any(gameclothes.is_choice(inputs[p[0]]) for p in parts):
                gameclothes.take_out_of_older(res, game, wk, log)
            still = {k: add_original(*o) for k, o in originals.items()}
        if not put_in:
            note = "the refit is made but not installed into the game (the log says why)"
    out = []
    for k, r in enumerate(results):
        if r[0] in made:
            head, _, rest = r[2].partition(": ")
            c = clash[made[r[0]]]
            if head == "incomplete" or note:
                msg = "incomplete: " + "; ".join(x for x in (rest if head == "incomplete" else "", note) if x)
            else:
                msg = "warning: " + "; ".join(x for x in (rest, c) if x) if rest or c else r[2]
            r = (r[0], res, msg, still.get(k, r[3]))
        out.append(r)
    return out


# ---------------- refit again ----------------


def installed_refits(game, log=lambda m: None):
    """The uninstall list's refits (their .archive entries) that are still in this game, oldest first."""
    return [
        e
        for e in installed(log)
        if e.get("kind") == "refit"
        and e["file"].lower().endswith(".archive")
        and os.path.isfile(os.path.join(mod_dir(game), e["file"]))
    ]


def again_problem(e):
    """Why the installed refit e can't be made again: ("old", "") = the list doesn't say how it was made (a version of
    the tool before "Refit again"), ("gone", path) = its download is not there any more. None: it can."""
    rs = again_parts(e.get("again"))
    if not rs or not all(r.get("source") and {r.get("made"), r.get("body")} <= set(bodies()["bodies"]) for r in rs):
        return "old", ""
    return next((("gone", p) for r in rs for p in _parts_of(r) if not os.path.exists(p)), None)


def again_parts(again):
    """How a refit in the uninstall list was made, as a list with one entry per outfit in it (one .archive can hold the
    refits of several); None when the list doesn't say."""
    return (again.get("pack") or [again]) if isinstance(again, dict) else None


def _parts_of(r):
    """The downloads one refit was made from: the outfit, and its Garment Support add-ons."""
    return [r["source"]] + (r.get("addons") or [])


def refit_again(
    entries,
    tag,
    game,
    out_dir,
    log,
    progress=lambda f: None,
    body_files=None,
    wk_existing=None,
    cancel=None,
    make_zip=False,
):
    """Make installed refits (entries of installed_refits) once more, for body tag, each from its own download with the
    options it had, and install them. A refit for the other V (tag is male, the refit female) keeps its body.
    The old refit stays in the game until the new one is there; one that can't be made again is named and left alone.
    -> results like run_batch's."""
    cancel = cancel or threading.Event()
    results, todo = [], {}
    for e in entries:
        why = again_problem(e)
        name = e.get("outfit") or e["file"]
        if why:
            why = (
                "its download is not there any more (%s). The old refit stays. Put the download back, or add it to the "
                "list from where it is now and refit it" % why[1]
                if why[0] == "gone"
                else "it was made before the tool could refit again. The old refit stays. Add its download to the list "
                "and refit it once; from then on it works"
            )
            log("%s: %s." % (name, why))
            results.append((name, None, why, False))
            continue
        rs = again_parts(e["again"])
        to = tag if male_body(tag) == male_body(rs[0]["body"]) else rs[0]["body"]
        if all(r["made"] == to and not (r.get("chest") and bodies()["bodies"][to].get("uncovered")) for r in rs):
            why = "it is made for %s, so it needs no refit. Take its old refit out with 'Uninstall...'" % body_name(to)
            log("%s: %s." % (name, why))
            results.append((name, None, "left out: " + why, False))
            continue
        pack = e["file"] if len(rs) > 1 else ""  # its outfits stay together in one .archive
        for r in rs:
            todo.pop((to, r["source"], pack), None)
            todo[to, r["source"], pack] = r  # two refits of one download (for two bodies): once, as the newer one was made
    groups = {}  # run_batch takes these options once for all its outfits
    keys = ("replace_own", "copy_moves", "chest_room", "pasties_shift", "butt_room", "pasties_side")
    for (to, _, pack), r in todo.items():
        groups.setdefault((to, pack) + tuple(r.get(k) or 0 for k in keys), []).append(r)
    done = 0
    for (to, pack, own, moves, chest_room, pasties, butt, aside), rs in groups.items():
        if cancel.is_set():
            break
        each = lambda k: {p: r.get(k) for r in rs for p in _parts_of(r)}
        try:
            res = run_batch(
                list(each("made")),
                to,
                game,
                out_dir,
                log,
                lambda f: progress((done + f * len(rs)) / len(todo)),
                True,
                body_files,
                wk_existing,
                cancel,
                each("made"),
                bool(own),
                bool(moves),
                make_zip,
                chest_room,
                pasties,
                butt,
                each("chest"),
                each("pick"),
                pack and "whole",
                aside,
                [p for r in rs if not r.get("partly") for p in _parts_of(r)],
            )
        except ToolError as e:  # e.g. the body mod is not found: the others may still work
            if cancel.is_set():
                raise
            log("Could not refit again for %s: %s" % (body_name(to), e))
            res = [(r["source"], None, str(e), False) for r in rs]
        done += len(rs)
        results += res
        # the refits the new ones replace that install() left, e.g. the one for the body used before
        key = lambda r: os.path.normcase(os.path.join(mod_dir(game), os.path.basename(r[1])))
        there = {_key(e) for e in installed(log)}
        new = {key(r) for r in res if r[1] and key(r) in there}
        fresh = {r[0] for r in res if r[1] and key(r) in there}
        fits = {r[0] for r in res if outcome(r)[0] == "left out"}  # made for that body: needs no refit any more
        old = [
            e
            for e in entries
            for src in [{r.get("source") for r in again_parts(e.get("again")) or ()}]
            if src & fresh and src <= fresh | fits and _key(e) in there and _key(e) not in new
        ]
        if old:
            log("Taking out the older refit, the new one takes its place:")
            uninstall(old, log, game=game)
    return results
