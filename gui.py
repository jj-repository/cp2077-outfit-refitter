"""The small window. All real work is in core.run_batch (same code the --selftest uses)."""

import os, queue, threading, traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

import json, re, subprocess, sys

import core, gameclothes, support

# ---------------- languages ----------------
# lang\<code>.json next to the tool: {"_language": "<its own name>", "<English text>": "<translation>", ...,
# "@help": "<the whole Help text>"}. A translator ships only that file; missing texts stay English. The log lines
# from the refit itself stay English, so support reports stay readable for the author.
LANG_DIR = os.path.join(core.APP_DIR, "lang")
LANG = {}
TEST_LANG = None  # the self-test always runs in English


def T(text):
    """text in the picked language (English when there is no translation)."""
    return LANG.get(text) or text


def tr(text):
    """A message of core in the picked language; one that is not in core.USER_TEXTS stays English."""
    for t in core.USER_TEXTS:
        m = re.fullmatch(re.escape(t).replace("%s", "(.*?)"), text, re.S)
        if m:
            return T(t) % tuple(T(g) for g in m.groups())
    return text


def languages():
    """{code: the language's own name}, English first."""
    out = {"en": "English"}
    try:
        for f in sorted(os.listdir(LANG_DIR)):
            code = f[:-5]
            if f.endswith(".json") and code != "en":
                try:
                    out[code] = json.load(
                        open(os.path.join(LANG_DIR, f), encoding="utf-8")
                    )["_language"]
                except (OSError, ValueError, KeyError):
                    pass  # a broken file: that language just isn't offered
    except OSError:
        pass
    return out


def use_lang(code):
    LANG.clear()
    if code and code != "en":
        try:
            LANG.update(
                json.load(
                    open(os.path.join(LANG_DIR, code + ".json"), encoding="utf-8")
                )
            )
        except (OSError, ValueError):
            pass


def windows_lang():
    """Windows' display language as one of ours ('pt' for any Portuguese, ...), else 'en'."""
    try:
        import ctypes, locale

        name = locale.windows_locale.get(
            ctypes.windll.kernel32.GetUserDefaultUILanguage(), ""
        )
    except Exception:
        return "en"
    have = languages()
    if name.replace("_", "-") in have:
        return name.replace("_", "-")
    for code in have:  # pt_PT -> pt-BR, de_AT -> de
        if code.split("-")[0] == name.split("_")[0]:
            return code
    return "en"


OUTFIT_TYPES = [
    ("Outfit downloads", "*.zip *.7z *.rar *.archive"),
    ("All files", "*.*"),
]


def enable_drop(root, callback):
    """Let files be dropped from Explorer onto the window (WM_DROPFILES; stdlib tkinter has no drag and drop).
    Fails silently: 'Add outfit...' still works."""
    try:
        import ctypes
        from ctypes import wintypes

        u, sh = ctypes.windll.user32, ctypes.windll.shell32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(
            LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        )
        u.SetWindowLongPtrW.restype = ctypes.c_void_p
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        u.CallWindowProcW.restype = LRESULT
        u.CallWindowProcW.argtypes = [
            ctypes.c_void_p,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        sh.DragQueryFileW.argtypes = [
            ctypes.c_void_p,
            wintypes.UINT,
            ctypes.c_wchar_p,
            wintypes.UINT,
        ]
        sh.DragFinish.argtypes = [ctypes.c_void_p]
        root.update_idletasks()
        hwnd = int(root.wm_frame(), 16)
        for msg in (
            0x233,
            0x4A,
            0x49,
        ):  # allow drops from a non-admin Explorer if we run as admin
            u.ChangeWindowMessageFilterEx(hwnd, msg, 1, None)
        sh.DragAcceptFiles(hwnd, True)

        def proc(h, msg, wp, lp):
            if msg == 0x233:  # WM_DROPFILES
                files = []
                for i in range(sh.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)):
                    n = sh.DragQueryFileW(wp, i, None, 0) + 1
                    b = ctypes.create_unicode_buffer(n)
                    sh.DragQueryFileW(wp, i, b, n)
                    files.append(b.value)
                sh.DragFinish(wp)
                # Never call Tk from inside this Windows callback: Tcl runs it with the GIL
                # released and any tkinter call here aborts the process (0xc0000409).
                # Hand the files over and let a Tk timer pick them up.
                pending.append(files)
                return 0
            return u.CallWindowProcW(old, h, msg, wp, lp)

        pending = []

        def poll():
            while pending:
                callback(pending.pop(0))
            root.after(150, poll)

        root._drop_proc = WNDPROC(
            proc
        )  # keep a reference or Windows calls freed memory
        old = u.SetWindowLongPtrW(
            hwnd, -4, ctypes.cast(root._drop_proc, ctypes.c_void_p)
        )
        poll()
        return True
    except Exception:
        return False


HELP_TEXT = """What this tool does
An outfit only fits the body it was made for. This tool reshapes an outfit from one body to another: from the normal (vanilla) body to a supported body mod, from a body mod back to vanilla, or between two body mods. It makes one small extra file; the original outfit stays untouched.
Supported bodies for female V: Hyst Angel, Hyst EVE, Hyst EBB, EBBP, EBB + RB, EBBP + RB, Siren, RB (More Realistic Butt), VTK Vanilla HD Small Breasts / Big Breasts, Flat Chest, SLIM THIN, Solo Body 2.0, Solo Ultimate, LUSH, ELEGY, VTK Ishtar. More bodies come in an update.

Steps, in order
1. Game folder: check that the top line shows your Cyberpunk 2077 folder. If not, click 'Change...' next to it and pick the folder that contains 'bin' and 'archive'.

2. Outfit made for: the body the outfit was made for. Most outfits are made for the normal body: leave it on 'Vanilla (normal body)'. When you add an outfit whose name says a body (for example 'Angel', 'EVE' or 'Vanilla'), the tool sets this for you; check it and change it if it's wrong.
   If the outfit is made for a body mod and that body mod is NOT in your game (for example you use EVE and the outfit is for Angel), click 'Body file...' next to it and pick that body mod's download (zip / 7z / rar) or its .archive. The tool only reads the body shape from it, once. It installs nothing.

3. Your body mod: the body you use and want the outfit to fit: one of the supported body mods (list at the top), or 'Vanilla (normal body)' if you play without a body mod. Below it you should see 'found: ...'. If it says 'not found', install that body mod first, or click 'Body file...' and pick its download or .archive. Some bodies need something more (for example a breast size or another small mod): then a second line says what.

4. Output folder: where the finished refits are saved. Click 'Change...' to pick another folder.

5. Add the outfit: drag its download (zip / 7z / rar), its unpacked folder or its .archive file into the big list. Or use 'Add outfit...' / 'Add folder...'. You can add several outfits at once. The list shows for each one which body it is made for: click an outfit in the list (hold Ctrl for several) and change 'Outfit made for' at the top if it's wrong. If a download has versions for several bodies, the tool uses the one for 'Outfit made for' (or the vanilla one).

6. Install: tick 'Install into the game when done' if the tool should put the refit straight into your game. If the original outfit is not in your game yet, the tool installs it too, from the same download. Leave it unticked to only save the file in the output folder; then nothing goes into your game. On a small screen the options that follow are behind 'More options...' next to it.
   Some outfit downloads already contain a ready-made version for the body you picked under 'Your body mod' (for example an Angel version made by the outfit's author). The tool leaves that version alone and only refits the parts that have none. If the author's version doesn't fit well (for example it clips), tick 'Replace the outfit's own version': the tool then refits those parts too, and its version is used instead. Uninstall the refit to get the outfit's own version back.
   'Make clothes move with the body': tight clothes then follow the body exactly when V moves, also with rig or breast physics mods (the log tells you if you have such mods). Loose parts like a hanging skirt keep their own movement. It's on by default; untick it only if a part moves wrong (for example a skirt sticks to the legs).
   'Chest shape': which chest the game shows while the outfit is worn. It belongs to the outfits selected in the list, like 'Outfit made for', and the tool remembers it for each outfit. It is only active for a body mod with a second chest shape (Angel, EVE and the EBB bodies).
   - Automatic: what the outfit asks for. Right for most outfits.
   - Natural chest: tops are refit to your body's natural chest, as it looks without clothes, and the game shows that shape while they are worn. For tops you want in a 'natural state' version.
   - Normal chest: your body's normal chest under clothes, also for an outfit that was made for the natural (or squished) chest.
   With Natural or Normal the tool also refits the outfit's own version of a top for your body when that one has the other chest. If the outfit already fits your body and only the chest should change, set 'Outfit made for' to your body mod.
   'Adjust room at the chest': only for when the chest still pokes through after a refit, or a top sits too loose there. Tick it, pick a value from -2.0 to +6.0 mm and refit the outfit again. Plus makes the clothing looser over the chest, minus makes it tighter than the tool's normal fit; nothing else changes. Tighter can clip when V moves. Unticked, or 0.0, is the normal fit.
   'Adjust room at the butt': only for when the butt still pokes through after a refit, or the clothing sits too loose there. Tick it, pick a value from -2.0 to +6.0 mm and refit the outfit again. Plus makes the clothing looser over the butt, minus makes it tighter than the tool's normal fit; nothing else changes. Tighter can clip when V moves. Unticked, or 0.0, is the normal fit.
   'Move pasties up / down': only for pasties and other small pieces that sit on the breast. If they sit too high or too low after a refit, tick it, pick how far to move them (from -30 to +30 mm, plus is up) and refit again. They slide along the skin and stay as close to it as before; tops, bras and everything else are not changed. The log says which pieces were moved. Unticked, or 0, is the normal place. The second value moves them sideways, the same on both breasts: plus = outwards, minus = towards the middle.
   'Also pack each refit into its own zip': for Vortex or Mod Organizer 2. The zip is saved next to the refit in the output folder; add it to your mod manager like any other mod, then you can turn the refit on and off there. Leave 'Install into the game' unticked then.
   'Put all refits into one .archive': all outfits in the list go into one refit file (plus one .xl file when it needs one) instead of one file each. Handy for many outfits. 'Uninstall...' and 'Refit again...' then treat it as one. If two outfits replace the same game file, the one higher in the list is used and the log names both. The file holds the clothing authors' meshes: keep it for your own game and don't share it without their permission.
   Not sure what an option does? Move the mouse over the small '?' next to it.

7. Click 'Refit'. The bar and the log below show the progress. The first run takes longer: the tool downloads WolvenKit (about 45 MB) and reads the body shapes once. While it runs, the button says 'Stop': click it to stop; nothing is kept from the outfit it was working on.

8. Done. If you didn't tick Install, click 'Open output folder' and copy the .archive file(s), and the .xl file of the same name when there is one, into <game folder>\\archive\\pc\\mod. The original outfit must be in your game as well; the refit only reshapes it. The log tells you if it is missing.

Refit again
When your body mod or this tool got an update, or when you changed your body: click 'Refit again...' under the list. It shows the refits this tool put into your game; the ones you pick are made again for 'Your body mod', each with the options it had. The old refit stays in the game until the new one is ready. The tool needs the outfit's download for this, so keep it where it was. If a download is gone, or the refit was made with an older version of the tool, the list says so: add the download and refit it once.

The game's own clothes
Click 'Game clothes...' under the list to refit clothes the game itself has, for example the netrunner suits, tank tops, trousers, coats and the clothes of patch 2.5. Pick your body mod first. The list shows each garment with the items in the game that use it: search for an item's name, pick what you wear and click 'Refit selected'. All of it becomes one refit file. Tick 'Install into the game when done' in the main window to put it straight into your game. When you refit a garment again later, it's taken out of the older refit, so it's never in two.
Clothes that a mod in your game already replaces (for example your body mod's pack) stay with that mod and are not listed. Untick 'Only clothes no installed mod already replaces' to see them and to refit them too.
Grey lines can't be refit: other people in the game wear the same clothes, and theirs would change with V's. 'Uninstall...' and 'Refit again...' work as for every other refit. Only for female V.

Undo
'Uninstall...' lists what this tool put into your game: refits, and original outfits it installed because they were missing. Select what to remove. Or delete the AngelRefit_ / EveRefit_ / VanillaRefit_ / ... file from archive\\pc\\mod yourself. If a file was changed since the tool installed it (for example you installed the same mod again with a mod manager), the tool leaves it alone and tells you.
When you refit an outfit again, for example for the other body, the new refit replaces the tool's older refit of that outfit in your game, so the old one can't win over it.

Good to know
- Pick the right 'Outfit made for'. If an Angel outfit is refit as if it were vanilla, it gets reshaped twice and won't fit. The log warns you when the outfit's name says another body than the one you picked.
- The refit only works together with the original outfit. With Install ticked, the tool checks your game and installs the original if it is missing. An original that is already installed is left as it is.
- Refits are for your own game. Don't upload refits of other people's outfits without the outfit author's permission.
- If something is skipped (for example glasses or props), the log says so; the rest of the outfit is still refit.
- Outfits with several layers (for example a top, a shirt and a jacket): the tool keeps each layer 1 mm above the one under it, so the shirt doesn't poke through the jacket. It knows the order from the outfit's own files (when the outfit uses ArchiveXL outfit slots such as TorsoUnder / TorsoMiddle / TorsoOuter). Add the outfit's download, not only its .archive, so the tool can read them.
- Chest size: Hyst tells you to set V's chest size ('Breast') to 'Big' for Angel and EVE. With 'Big', the game shows the bare chest shape also under clothes, together with the normal one. Refits fit both shapes and leave a little more room under the breasts, so nothing pokes through, also when V moves. With another chest size, tops can sit a little looser under the breasts.
- Some outfits switch Angel's or EVE's chest to a different shape while they're worn ('natural' or 'squish', Hyst's shape add-ons). The tool sees that and fits those outfits to that shape; the log says so. With 'Chest shape' you can pick another one.
- A download with several colours of the same clothes: the tool asks which one you wear and refits that one. The one in your game is already picked (otherwise the first one).
- If another mod in your game replaces the same clothes and is loaded first, the refit can't show. The log then names that mod and says what to do. The game loads mods by file name, or in the order of modlist.txt when that file is in archive\\pc\\mod.
- Parts with cloth physics (some skirts and coats) stay unchanged, because changing them can crash the game. They may clip a little.
- Layered outfits: when something is worn over a piece, the game squashes that piece toward the body. The tool fits that squashed shape to your body too.
- Angel and EVE show nipples also under clothes. Refits leave a little more room over the breast tips so they don't poke through.
- Hyst says that rig mods which change the breast area (for example "All the Rigs") and breast physics mods make some clothes clip with Angel and EVE, mostly when V moves. The tool tells you in the log if you have such mods; keep 'Make clothes move with the body' ticked so tight clothes follow those movements.
- 'WolvenKit...' lets you use a WolvenKit you already have instead of downloading it. Pick the folder of WolvenKit's console version (WolvenKit.Console-<version>.zip, unzipped) or a folder above it; the tool finds WolvenKit.CLI.exe inside. It's copied on the next refit.

Common problems
- The game folder isn't found: click 'Change...' and pick your 'Cyberpunk 2077' folder. For the Xbox app it's XboxGames\\Cyberpunk 2077\\Content.
- 'WolvenKit needs .NET 10': install Microsoft's free '.NET Runtime 10' (64-bit / x64) from the link in the message. The tool also finds a .NET 10 that WolvenKit misses because of an old Windows setting, and lists what it found.
- 'Windows did not let the tool use ...': close the game and anything that might have the file open (a mod manager, an archive tool), then try again. If your game is in a protected folder like Program Files, untick Install and copy the refit yourself.
- 'WolvenKit does not start': an antivirus may have blocked it. The tool downloads WolvenKit again once by itself; if that doesn't help, allow the folder named in the message in your antivirus.
- .7z and .rar downloads: Windows 11 opens them by itself. If yours can't, install 7-Zip (free), or unpack the download and add the folder.
- Mod Organizer 2: your mods are not in the game folder, so the tool can't see your body mod there. Pick the body mod's file with 'Body file...'.

Having a problem?
Click 'Report Issues' and send the file it makes to the mod author: open a new issue at https://github.com/jj-repository/cp2077-outfit-refitter/issues and attach the file there, or upload it to pastebin.com and post the link in the comments on the Nexus page. It lists what you did in the tool, the log, what the tool finds in your game folder, and things on your PC that can get in the way (Windows version, free space, your antivirus' name, whether WolvenKit starts). Your Windows user name and your PC's name are left out, and no file contents are included. You can open the file first to see what's inside.
"""


# log lines that are errors in the support report
ERROR_LINES = (
    "Warning",
    "Unexpected error",
    "Could not refit",
    "Stopped",
    "Not installed",
    "Not copied",
    "The original outfit could not",
    "could not be installed",
    "Not removed",
    "Could not save the settings",
)


def win_text(row):
    """One row of core.who_wins in words: which mod wins over a refit, and what to do."""
    refit, kind, by, lost, size = row
    by = ", ".join(by[:3]) + (", ..." if len(by) > 3 else "")
    if kind == "unlisted":
        text = T(
            "it is not in the load order file modlist.txt (in archive\\pc\\mod), so other mods may win over it. Add its "
            "name at the top of that file, or sort it in your mod manager."
        )
    else:
        text = T("the game shows %s instead of the refit (%d of its %d files), because that is loaded first.") % (by, lost, size)
        text += " " + (
            T("It is an older refit: take it out with 'Uninstall...', or delete the file.")
            if kind == "refit"
            else T("It holds the refits of several outfits: take it out with 'Uninstall...', then refit its other outfits again.")
            if kind == "pack"
            else T("To see the refit, move it above that mod in modlist.txt (in archive\\pc\\mod) or in your mod manager, or take that mod out.")
            if kind == "list"
            else T("To see the refit, take that mod out, or rename its .archive so its name comes later (for example with zz_ in front).")
        )
    return T("Warning, %s: %s") % (refit, text)


def tip_icon(parent, text):
    """A small '?' after an option; hovering over it shows text (translated here)."""
    text = T(text)
    q = ttk.Label(parent, text=" ? ", foreground="#1a5fb4", cursor="question_arrow")
    q.pack(side="left")
    pop = []

    def show(e):
        t = tk.Toplevel(q)
        t.wm_overrideredirect(True)
        t.wm_geometry("+%d+%d" % (e.x_root + 12, e.y_root + 12))
        tk.Label(
            t,
            text=text,
            wraplength=360,
            justify="left",
            background="#ffffe0",
            relief="solid",
            borderwidth=1,
            padx=6,
            pady=4,
        ).pack()
        pop.append(t)

    def hide(e):
        while pop:
            pop.pop().destroy()

    q.bind("<Enter>", show)
    q.bind("<Leave>", hide)
    return q


def work_area(root):
    """(x, y, width, height) of the main screen without the task bar."""
    try:
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


class App:
    def __init__(self, root, files, lang="en"):
        support.rotate_sessions()
        self.session, self.results = support.Session(), []
        self.root, self.q, self.busy = root, queue.Queue(), False
        self.cancel, self.worker = threading.Event(), None
        self.asking = None  # the open 'Which version?' window
        self.more = None  # the 'More options...' button on a small screen (fit_screen)
        self.high = 0  # room for the window on the screen
        root.report_callback_exception = self.on_error
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.s = core.load_settings()
        use_lang(lang)  # the self-test opens the window in English
        self.lang = lang
        # bodies.json "held": in the code, not offered in the window yet (not passed the in-game test); the
        # command line and BODYREFIT_ALL_BODIES=1 still see them
        self.tags = [
            t
            for t, b in core.bodies()["bodies"].items()
            if not b.get("held") or os.environ.get("BODYREFIT_ALL_BODIES")
        ]
        root.title("Outfit Refitter %s" % core.VERSION)
        root.minsize(560, 600)
        pad = dict(padx=8, pady=3)

        langs = languages()
        if len(langs) > 1:  # top right: the language list, every language under its own name
            lf0 = ttk.Frame(root)
            lf0.pack(fill="x", padx=8, pady=(4, 0))
            self.lang_box = ttk.Combobox(
                lf0, values=list(langs.values()), state="readonly", width=18
            )
            self.lang_box.set(langs.get(lang, "English"))
            self.lang_box.pack(side="right")
            word = T("Language")
            ttk.Label(
                lf0, text=word + ("" if word == "Language" else " (Language)") + ":"
            ).pack(side="right", padx=4)
            self.lang_box.bind(
                "<<ComboboxSelected>>",
                lambda e: self.pick_lang(
                    [c for c, n in langs.items() if n == self.lang_box.get()][0]
                ),
            )

        f = ttk.Frame(root)
        f.pack(fill="x", **pad)
        ttk.Label(f, text=T("Game folder:")).grid(row=0, column=0, sticky="w")
        # a saved folder the game was moved away from is looked for again
        self.game = tk.StringVar(
            value=core.game_root(self.s.get("game")) or core.find_game() or ""
        )
        ttk.Entry(f, textvariable=self.game, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=4
        )
        self.button(f, "Change...", self.pick_game).grid(row=0, column=2)
        # one V at a time: female V bodies, or male V bodies (bodies.json "sex": "m"); 'Outfit made for' also has the
        # other V's normal body, for clothes that exist only for that V
        self.sex = tk.StringVar(
            value=(
                T("Male V")
                if self.s.get("sex") == "m" and any(core.male_body(t) for t in self.tags)
                else T("Female V")
            )
        )
        body = self.s.get("body") or self.body_in_game()
        self.src = tk.StringVar(value=self.bname(self.sex_tags()[0]))
        self.body = tk.StringVar(
            value=self.bname(body if body in self.sex_tags() else self.sex_tags()[1])
        )
        vl = ttk.Label(f, text=T("V:"))
        vl.grid(row=1, column=0, sticky="w", pady=(6, 0))
        sx = ttk.Combobox(
            f,
            textvariable=self.sex,
            values=(T("Female V"), T("Male V")),
            state="readonly",
            width=22,
        )
        sx.grid(row=1, column=1, sticky="w", padx=4, pady=(6, 0))
        sx.bind("<<ComboboxSelected>>", lambda e: self.switch_sex())
        if not any(core.male_body(t) for t in self.tags):  # no male body offered: no V choice
            vl.grid_remove()
            sx.grid_remove()
        self.body_boxes = []
        names = [self.bname(t) for t in self.tags]
        font = tkfont.nametofont("TkDefaultFont")
        wide = lambda texts, least: max(least, max(map(font.measure, texts)) // font.measure("0") + 2)
        self.src_info, self.body_info = (
            ttk.Label(f, text="", foreground="#555", wraplength=font.measure("0") * 64) for _ in range(2)
        )
        for row, label, var, info, role in (
            (2, "Outfit made for:", self.src, self.src_info, "src"),
            (5, "Your body mod:", self.body, self.body_info, "body"),
        ):
            ttk.Label(f, text=T(label)).grid(
                row=row, column=0, sticky="w", pady=(6, 0)
            )
            cb = ttk.Combobox(
                f, textvariable=var, state="readonly", width=wide(names, 22),
                values=[self.bname(t) for t in (self.src_tags() if role == "src" else self.sex_tags())],
            )
            cb.grid(row=row, column=1, sticky="w", padx=4, pady=(6, 0))
            cb.bind("<<ComboboxSelected>>", lambda e, r=role: self.picked_body(r))
            self.body_boxes.append(cb)
            self.button(f, "Body file...", lambda r=role: self.pick_body(r)).grid(
                row=row, column=2, pady=(6, 0)
            )
            info.grid(row=row + 1, column=1, columnspan=2, sticky="w", padx=4)
        # 'Chest shape': like 'Outfit made for' for the outfits selected in the list (active / greyed out by poll())
        self.shape_names = [T("Automatic"), T("Natural chest"), T("Normal chest")]  # core.CHEST_SHAPES
        cf = ttk.Frame(f)
        self.shape_row = (ttk.Label(f, text=T("Chest shape:")), cf)
        self.shape_row[0].grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.shape = tk.StringVar(value=self.shape_names[0])
        self.shape_box = ttk.Combobox(cf, textvariable=self.shape, values=self.shape_names, state="readonly", width=wide(names, 22))
        self.shape_box.pack(side="left")
        self.shape_box.bind("<<ComboboxSelected>>", lambda e: self.picked_shape())
        cf.grid(row=4, column=1, columnspan=2, sticky="w", padx=4, pady=(6, 0))
        ttk.Label(f, text=T("Output folder:")).grid(
            row=7, column=0, sticky="w", pady=(6, 0)
        )
        self.out = tk.StringVar(value=self.s.get("out") or core.DEFAULT_OUT)
        ttk.Entry(f, textvariable=self.out, state="readonly").grid(
            row=7, column=1, sticky="ew", padx=4, pady=(6, 0)
        )
        self.button(f, "Change...", self.pick_out).grid(row=7, column=2, pady=(6, 0))
        f.columnconfigure(1, weight=1)
        self.made = {}  # outfit in the list -> body tag it is made for
        self.shapes = {}  # outfit in the list -> its 'Chest shape' (core.CHEST_SHAPES)
        self.src_new = self.src_tag()  # the same for outfits added next whose name says nothing

        box = ttk.LabelFrame(
            root, text=T("Outfits to refit: drop zip / 7z / rar / folder / .archive here")
        )
        ttk.Style().configure("Outfits.Treeview", rowheight=tkfont.nametofont("TkDefaultFont").metrics("linespace") + 5)
        lb = ttk.Frame(box)
        # one row per outfit (its id is the path): the name, the body it is made for, its chest shape
        self.lst = ttk.Treeview(lb, height=6, columns=("made", "shape"), style="Outfits.Treeview")
        self.lst.column("#0", width=215, stretch=True)
        self.lst.heading("#0", text=T("Outfit"), anchor="w")
        room = lambda texts, least: max(least, max(map(font.measure, texts)) + 16)
        self.lst.column("shape", width=room(self.shape_names, 125), stretch=False)
        self.lst.heading("shape", text=T("Chest shape:").rstrip(" :\u00a0\uff1a"), anchor="w")
        self.lst.column("made", width=room(names, 170), stretch=False)
        self.lst.heading("made", text=T("Outfit made for:").rstrip(" :\u00a0\uff1a"), anchor="w")
        self.lst.tag_configure("warn", foreground="#b00020")
        lsb = ttk.Scrollbar(lb, command=self.lst.yview)
        self.lst["yscrollcommand"] = lsb.set
        lsb.pack(side="right", fill="y")
        self.lst.pack(side="left", fill="both", expand=True)
        self.lst.bind("<<TreeviewSelect>>", lambda e: self.show_made())
        self.lst.bind(  # a click below the last row: nothing selected
            "<Button-1>", lambda e: self.lst.identify_row(e.y) or self.lst.selection_set([])
        )
        self.list_note = ttk.Label(
            box,
            text=T("'Outfit made for' and 'Chest shape' above change the outfits selected here; with none selected, all of them."),
            foreground="#555",
        )
        b = ttk.Frame(box)  # from the bottom up: a low window cuts the list, not the buttons
        b.pack(side="bottom", fill="x", padx=6, pady=(0, 6))
        self.list_note.pack(side="bottom", anchor="w", padx=6)
        lb.pack(fill="both", expand=True, padx=6, pady=(4, 0))
        self.button(b, "Add outfit...", self.add_files).pack(side="left")
        self.button(b, "Add folder...", self.add_folder).pack(side="left", padx=4)
        self.button(b, "Remove", self.remove_sel).pack(side="left")
        self.button(b, "Refit again...", self.again).pack(side="right")
        self.button(b, "Game clothes...", self.game_clothes).pack(side="right", padx=4)

        o = ttk.Frame(root)
        self.inst = tk.BooleanVar(value=self.s.get("install", False))
        ttk.Checkbutton(
            o, text=T("Install into the game when done"), variable=self.inst
        ).pack(side="left")
        for fr, txt in (
            (
                cf,
                "Which chest the game shows while the outfit is worn. Automatic = what the outfit asks for. Natural "
                "chest = tops are refit to your body's natural chest, as it looks without clothes, and the game shows "
                "that shape while they are worn. Normal chest = your body's normal chest under clothes, also for an "
                "outfit made for another shape. To change only the chest of an outfit that already fits your body, "
                "set 'Outfit made for' to your body mod.",
            ),
            (
                o,
                "Puts the finished outfit into your game for you. If the original outfit is missing, "
                "it's added too. You can take it out again with 'Uninstall'.",
            ),
        ):
            tip_icon(fr, txt)

        self.opts = ttk.Frame(root)
        self.options(self.opts)

        a = ttk.Frame(root)
        self.go = self.button(a, "Refit", self.start)
        self.go.pack(side="left")
        self.button(a, "Open output folder", self.open_out).pack(side="left", padx=4)
        self.button(a, "Uninstall...", self.uninstall).pack(side="left")
        self.button(a, "Help", self.show_help).pack(side="right")
        self.button(a, "Report Issues", self.support_report).pack(
            side="right", padx=(4, 0)
        )
        self.button(a, "WolvenKit...", self.pick_wk).pack(side="right", padx=4)

        self.prog = ttk.Progressbar(root, maximum=1.0)
        lf = ttk.Frame(root)
        self.log_box = tk.Text(
            lf, height=12, wrap=self.wrap(), state="disabled", font=("Segoe UI", 9)
        )
        sb = ttk.Scrollbar(lf, command=self.log_box.yview)
        self.log_box["yscrollcommand"] = sb.set
        sb.pack(side="right", fill="y")
        self.log_box.pack(fill="both", expand=True)
        # packed from the bottom up and before the list: a window that is too low takes the room from the list, never
        # from the Refit button, the bar and the log
        lf.pack(side="bottom", fill="both", expand=True, **pad)
        for w in self.prog, a, self.opts, o:
            w.pack(side="bottom", fill="x", **(pad if w is not self.opts else {}))
        box.pack(fill="both", expand=True, **pad)

        # record every change of these, also from the self-test; the traces are removed with the window, or
        # Tcl keeps them (and this whole window) alive and fires its old timers into the next window
        traces = [
            (
                var,
                var.trace_add(
                    "write",
                    lambda *x, n=name, v=var: self.rec(
                        "action", "%s set to: %s" % (n, v.get())
                    ),
                ),
            )
            for name, var in (
                ("game folder", self.game),
                ("V", self.sex),
                ("body", self.body),
                ("output folder", self.out),
            )
        ]
        for var, what in (
            (self.inst, "install box "),
            (self.own, "replace own version box "),
            (self.moves, "move with the body box "),
            (self.zip, "zip box "),
            (self.one, "one archive box "),
            (self.room_on, "room at the chest box "),
            (self.butt_on, "room at the butt box "),
            (self.pasties_on, "move pasties box "),
        ):
            traces.append(
                (
                    var,
                    var.trace_add(
                        "write",
                        lambda *x, v=var, w=what: self.rec(
                            "action", w + ("ticked" if v.get() else "unticked")
                        ),
                    ),
                )
            )
        root.bind(
            "<Destroy>",
            lambda e: (
                [v.trace_remove("write", t) for v, t in traces]
                if e.widget is root
                else None
            ),
            add="+",
        )
        if not enable_drop(root, lambda f: self.add(f, "dropped")):
            box["text"] = T("Outfits to refit (zip / 7z / rar / folder / .archive)")
        self.add(files, "added from the command line")
        self.show_body()
        try:
            core.mend_changes(self.log)
            core.installed(self.log)  # a damaged list is named right away
        except OSError as e:
            self.log(core.explain(e) or str(e))
        if not core.is_game_dir(self.game.get()):
            self.log(
                T(
                    "Game folder not found automatically. Click 'Change...' and pick your Cyberpunk 2077 folder."
                )
            )
        else:
            self.log(
                T(
                    "Ready. Add outfits, check 'Outfit made for' and your body, then press Refit."
                )
            )
        self.fit_screen(o, a)
        root.after(100, self.poll)

    def fit_screen(self, o, a):
        """Never lower than the screen: a shorter list and log first; when that is not enough, the options move into a
        window of their own ('More options...' next to 'Install'). The window can't be made so small that the button or
        the log are cut off."""
        root = self.root
        x, y, _, h = work_area(root)
        h -= 40 * root.winfo_fpixels("1i") // 96  # the title bar

        self.high, need = int(h), self.need
        full = need(6, 12)
        if need(3, 5) > h:
            self.opts.destroy()
            w = self.opts = tk.Toplevel(root)
            w.withdraw()
            w.title(T("More options"))
            w.transient(root)
            w.resizable(False, False)
            w.protocol("WM_DELETE_WINDOW", w.withdraw)
            self.options(w)
            ttk.Button(w, text=T("Close"), command=w.withdraw).pack(anchor="e", padx=8, pady=6)
            self.more = self.button(o, "More options...", self.show_options)
            self.more.pack(side="right")
            full = need(6, 12)
            if need(2, 3) > h:  # 1366 x 768 at 150 %
                self.list_note.pack_forget()
        root.minsize(max(560, a.winfo_reqwidth() + 16), min(self.fit_rows(1), self.high))
        if full <= h:
            need(6, 12)
        else:
            root.geometry("%dx%d+%d+%d" % (max(root.winfo_reqwidth(), root.minsize()[0]), h, x + 20, y))

    def need(self, rows, lines):
        """How high the window wants to be with that many rows in the list and lines in the log."""
        self.lst["height"], self.log_box["height"] = rows, lines
        self.root.update_idletasks()
        return self.root.winfo_reqheight()

    def fit_rows(self, small=0):
        """The largest list / log sizes that fit the screen (small=1: only the small ones). -> the height the window needs then"""
        for rows, lines in ((6, 12), (3, 5), (2, 3), (1, 2))[small:]:
            high = self.need(rows, lines)
            if high <= self.high:
                break
        return high

    def show_options(self):
        """'More options...' over the main window, all of it on the screen."""
        x, y, w, h = work_area(self.root)
        o = self.opts
        o.update_idletasks()
        at = lambda want, low, room, size: max(low, min(want, low + room - size))
        o.geometry("+%d+%d" % (
            at(self.root.winfo_rootx() + 30, x, w, o.winfo_reqwidth() + 16),
            at(self.root.winfo_rooty() + 60, y, h, o.winfo_reqheight() + 50),
        ))
        o.deiconify()
        o.lift()

    def options(self, parent):
        """The options below 'Install', one per row: in the window, or in the 'More options...' window (fit_screen)."""
        pad = dict(padx=8, pady=3)
        o2 = ttk.Frame(parent)
        o2.pack(fill="x", **pad)
        # off by default: parts the outfit already has a version for your body of are left alone
        self.own = tk.BooleanVar(value=self.s.get("replace_own", False))
        ttk.Checkbutton(
            o2,
            text=T(
                "Replace the outfit's own version (if it already comes with one for 'Your body mod')"
            ),
            variable=self.own,
        ).pack(side="left")
        o3 = ttk.Frame(parent)
        o3.pack(fill="x", **pad)
        # on by default since 1.9; new key so 1.7/1.8's saved "off" (the old default) doesn't stick
        self.moves = tk.BooleanVar(value=self.s.get("move_with_body", True))
        ttk.Checkbutton(
            o3,
            text=T(
                "Make clothes move with the body (helps with rig / breast physics mods)"
            ),
            variable=self.moves,
        ).pack(side="left")
        o4 = ttk.Frame(parent)
        o4.pack(fill="x", **pad)
        self.zip = tk.BooleanVar(value=self.s.get("make_zip", False))
        ttk.Checkbutton(
            o4,
            text=T(
                "Also pack each refit into its own zip (for Vortex / Mod Organizer 2)"
            ),
            variable=self.zip,
        ).pack(side="left")
        o4b = ttk.Frame(parent)
        o4b.pack(fill="x", **pad)
        self.one = tk.BooleanVar(value=self.s.get("one_archive", False))
        ttk.Checkbutton(
            o4b, text=T("Put all refits into one .archive"), variable=self.one
        ).pack(side="left")
        # 'Adjust room at the chest': a tick box and a list of values; the list is only active when ticked
        # (its state follows the box in poll(), never from inside a Tk callback)
        o5 = ttk.Frame(parent)
        o5.pack(fill="x", **pad)
        self.room_on = tk.BooleanVar(value=bool(self.s.get("chest_room_on", False)))
        self.room_tick = ttk.Checkbutton(
            o5, text=T("Adjust room at the chest"), variable=self.room_on
        )
        self.room_tick.pack(side="left")
        self.room = tk.StringVar(
            value="%+.1f" % core.chest_room_value(True, self.s.get("chest_room", 0.0))
        )
        self.room_box = ttk.Combobox(
            o5,
            textvariable=self.room,
            values=[
                "-2.0",
                "-1.5",
                "-1.0",
                "-0.5",
                "+0.0",
                "+0.5",
                "+1.0",
                "+1.5",
                "+2.0",
                "+2.5",
                "+3.0",
                "+3.5",
                "+4.0",
                "+4.5",
                "+5.0",
                "+5.5",
                "+6.0",
            ],
            width=6,
            state="disabled",
        )
        self.room_box.pack(side="left", padx=(6, 2))
        ttk.Label(o5, text=T("mm")).pack(side="left")
        self.room_state = None
        # 'Adjust room at the butt': the same pattern and values (a Nexus request: a rig that enlarges the body clips
        # at the butt); for Female and Male V
        o5b = ttk.Frame(parent)
        o5b.pack(fill="x", **pad)
        self.butt_on = tk.BooleanVar(value=bool(self.s.get("butt_room_on", False)))
        ttk.Checkbutton(
            o5b, text=T("Adjust room at the butt"), variable=self.butt_on
        ).pack(side="left")
        self.butt = tk.StringVar(
            value="%+.1f" % core.chest_room_value(True, self.s.get("butt_room", 0.0))
        )
        self.butt_box = ttk.Combobox(
            o5b,
            textvariable=self.butt,
            values=list(self.room_box.cget("values")),
            width=6,
            state="disabled",
        )
        self.butt_box.pack(side="left", padx=(6, 2))
        ttk.Label(o5b, text=T("mm")).pack(side="left")
        self.butt_state = None
        # 'Move pasties up / down': the same pattern
        o6 = ttk.Frame(parent)
        o6.pack(fill="x", **pad)
        self.pasties_on = tk.BooleanVar(value=bool(self.s.get("pasties_on", False)))
        self.pasties_tick = ttk.Checkbutton(
            o6, text=T("Move pasties up / down"), variable=self.pasties_on
        )
        self.pasties_tick.pack(side="left")
        self.pasties = tk.StringVar(
            value="%+d" % core.pasties_value(True, self.s.get("pasties_shift", 0))
        )
        self.pasties_box = ttk.Combobox(
            o6,
            textvariable=self.pasties,
            values=["%+d" % v for v in range(-30, 31)],
            width=6,
            state="disabled",
        )
        self.pasties_box.pack(side="left", padx=(6, 2))
        ttk.Label(o6, text=T("mm (+ is up)")).pack(side="left")
        ttk.Label(o6, text=T("sideways")).pack(side="left", padx=(12, 0))
        self.aside = tk.StringVar(
            value="%+d" % core.pasties_value(True, self.s.get("pasties_side", 0))
        )
        self.aside_box = ttk.Combobox(o6, textvariable=self.aside, values=self.pasties_box["values"], width=6, state="disabled")
        self.aside_box.pack(side="left", padx=(6, 2))
        ttk.Label(o6, text=T("mm (+ is outwards)")).pack(side="left")
        self.pasties_state = None
        for fr, txt in (
            (
                o2,
                "Some outfit downloads already contain a ready-made version for the body you picked under "
                "'Your body mod' (for example an Angel version made by the outfit's author). "
                "Normally the tool doesn't touch that version and only refits the parts that have none. "
                "Tick this if the author's version doesn't fit well: the tool then refits those parts too, "
                "and its version is used instead of the author's.",
            ),
            (
                o3,
                "Clothes close to the body move along with it, like skin. Keep this ticked. "
                "Only untick it if something moves wrong, for example a skirt sticks to the legs.",
            ),
            (
                o4,
                "Puts a zip next to each refit in the output folder. Add that zip to Vortex or Mod Organizer 2 "
                "like any other mod: then you can turn the refit on and off there. Leave 'Install into the game' "
                "unticked if you use a mod manager.",
            ),
            (
                o4b,
                "All outfits in the list go into one refit file instead of one file each. Remove or refit them only "
                "together. If two outfits replace the same game file, the one higher in the list is used and the log "
                "names both. The file holds the clothing authors' meshes: don't share it without their permission.",
            ),
            (
                o5,
                "Only if the chest still pokes through (or a top sits too loose) after a refit: tick it, pick a "
                "value and refit again. Plus = looser (more room over the chest), minus = tighter than the tool's "
                "normal fit. Only the chest area changes. Tighter can clip when V moves; the clothing never ends "
                "up inside the skin of the standing body. Unticked or 0.0 = the normal fit.",
            ),
            (
                o5b,
                "Only if the butt still pokes through (or the clothing sits too loose there) after a refit: tick"
                " it, pick a value and refit again. Plus = looser, minus = tighter than the tool's normal fit. "
                "Only the clothing over the butt changes. Tighter can clip when V moves. Unticked or 0.0 = the "
                "normal fit.",
            ),
            (
                o6,
                "Only for pasties and other small pieces that sit on the breast: if they sit too high or too low "
                "after a refit, tick it, pick how far to move them (plus = up, minus = down) and refit again. "
                "They slide along the skin and stay as close to it as before. Tops, bras and everything else "
                "are not changed; the log says which pieces were moved. Unticked or 0 = the normal place. The second value "
                "moves them sideways, the same on both breasts: plus = outwards, minus = towards the middle.",
            ),
        ):
            tip_icon(fr, txt)

    # ---- helpers ----
    def wrap(self):
        """Text boxes break lines at words; Chinese has no spaces, so there at any character."""
        return "char" if self.lang.split("-")[0] in ("zh", "ja", "ko") else "word"

    def bname(self, t):
        """Body t's name as shown in the window (translated)."""
        return T(core.body_name(t))

    def tag(self):
        """The body to refit to ('Your body mod')."""
        return self.tags[[self.bname(t) for t in self.tags].index(self.body.get())]

    def src_tag(self):
        """The body the outfits are made for ('Outfit made for')."""
        return self.tags[[self.bname(t) for t in self.tags].index(self.src.get())]

    def rec(self, kind, text):
        self.session.add(kind, text)

    def button(self, parent, text, cmd):
        """A button (text: English, shown translated) whose clicks go into the session record (in English)."""
        return ttk.Button(
            parent,
            text=T(text),
            command=lambda: (self.rec("action", "clicked '%s'" % text), cmd()),
        )

    def msg(self, kind, text):
        """Message box (kind: error / info), recorded."""
        self.rec("message", text)
        (messagebox.showerror if kind == "error" else messagebox.showinfo)(
            "Outfit Refitter", text
        )

    def log(self, msg):
        ends = ("Partly done: %s. Not everything worked: %s", "Failed: %s: %s")  # of the result per outfit
        err = msg.startswith(ERROR_LINES + tuple(T(x).split("%s")[0] for x in ERROR_LINES + ends))
        self.rec("error" if err else "log", msg)
        self.log_box["state"] = "normal"
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box["state"] = "disabled"

    def save(self):
        self.s.update(
            game=self.game.get(),
            body=self.tag(),
            sex="m" if self.male() else "w",
            install=self.inst.get(),
            replace_own=self.own.get(),
            move_with_body=self.moves.get(),
            make_zip=self.zip.get(),
            one_archive=self.one.get(),
            chest_room_on=self.room_on.get(),
            chest_room=core.chest_room_value(True, self.room.get()),
            butt_room_on=self.butt_on.get(),
            butt_room=core.chest_room_value(True, self.butt.get()),
            pasties_on=self.pasties_on.get(),
            pasties_shift=core.pasties_value(True, self.pasties.get()),
            pasties_side=core.pasties_value(True, self.aside.get()),
        )
        try:
            core.save_settings(self.s)
        except OSError as e:  # settings are a convenience: never stop the tool for them
            self.log(T("Could not save the settings: %s") % (core.explain(e) or e))

    def ask_versions(self, found, reply):
        """One question for all downloads that hold several colours / versions of the same clothes (core.find_versions):
        a list for each, set to the one the tool would take. reply gets {outfit: [the ones picked]}; closing the window
        takes them as they stand."""
        w = self.asking = tk.Toplevel(self.root)
        w.title(T("Which version?"))
        w.transient(self.root)
        ttk.Label(
            w,
            text=T(
                "These downloads have several colours or versions of the same clothes. The game shows only one of them: "
                "pick the one you wear. Already picked: the one in your game, otherwise the first one."
            ),
            wraplength=560,
            justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=6)
        boxes = []
        # ponytail: no scrolling, a list of more than about 25 rows would leave the screen
        for f, groups in found.items():
            for versions, default in groups:
                files = [os.path.basename(v)[: -len(".archive")] for v in versions]
                if len(set(files)) < len(files):  # one file name: the folders tell them apart
                    files = [v[: -len(".archive")] for v in versions]
                n = core.shown_name(f)
                ttk.Label(w, text=n if len(n) < 45 else n[:42] + "...").grid(row=len(boxes) + 1, column=0, sticky="w", padx=8)
                cb = ttk.Combobox(w, values=files, state="readonly", width=min(70, max(map(len, files)) + 2))
                cb.current(versions.index(default))
                cb.grid(row=len(boxes) + 1, column=1, sticky="ew", padx=8, pady=2)
                boxes.append((f, versions, cb))

        def ok():
            got = {}
            for f, versions, cb in boxes:
                got.setdefault(f, []).append(versions[cb.current()])
            self.rec("action", "versions picked: %s" % "; ".join(v for vs in got.values() for v in vs))
            self.asking = None
            w.destroy()
            reply.put(got)

        w.protocol("WM_DELETE_WINDOW", ok)
        ttk.Button(w, text=T("Go on"), command=ok).grid(row=len(boxes) + 1, column=1, sticky="e", padx=8, pady=6)
        w.columnconfigure(1, weight=1)
        w.boxes, w.ok = boxes, ok  # for the self-test
        return w

    def body_files(self):
        """{body tag: body file the user picked} (plain copy, safe to hand to the worker)."""
        return dict(self.s.get("body_archive", {}))

    def body_file(self):
        return self.body_files().get(self.tag())

    def male(self):
        """'V:' is on Male V."""
        return self.sex.get() == T("Male V")

    def sex_tags(self):
        """The body tags of the V picked under 'V:', the game's own (vanilla) body first."""
        ts = [t for t in self.tags if core.male_body(t) == self.male()]
        return sorted(ts, key=lambda t: not core.bodies()["bodies"][t].get("game"))

    def src_tags(self):
        """The bodies in 'Outfit made for': sex_tags and, last, the other V's normal body."""
        ts = self.sex_tags()
        return ts + [t for t in self.tags if t not in ts and core.bodies()["bodies"][t].get("game")]

    def switch_sex(self):
        """'V:' changed: both lists show that V's bodies; outfit made for its vanilla body, your body its first mod."""
        ts = self.sex_tags()
        for cb, tags in zip(self.body_boxes, (self.src_tags(), ts)):
            cb["values"] = [self.bname(t) for t in tags]
        self.src_new = ts[0]
        self.body.set(self.bname(ts[1]))
        for f in self.made:
            t = (core.guess_body([core.shown_name(f)]) or (None, None))[1]
            self.set_made(f, t if t in ts else ts[0])
        self.src.set(self.bname(ts[0]))
        self.show_made()

    def body_in_game(self):
        """First start: the first body mod this tool supports that is in the game, None when there is none."""
        g = self.game.get()
        if core.is_game_dir(g):
            return next((t for t in self.sex_tags() if core.find_body_archive(g, t)), None)

    def show_body(self):
        g = self.game.get()
        for info, t, src in (
            (self.src_info, self.src_tag(), True),
            (self.body_info, self.tag(), False),
        ):
            if core.bodies()["bodies"][t].get("game"):
                info["text"] = T("comes from your game, nothing to install")
                continue
            p = self.body_files().get(t)
            if not (p and os.path.exists(p)):
                p = core.find_body_archive(g, t) if core.is_game_dir(g) else None
            text = (
                (T("found: %s") % os.path.basename(p))
                if p
                else T(
                    "not in the game - pick its download or .archive with 'Body file...' (only read)"
                )
                if src
                else T("not found in the game - install %s or use 'Body file...'")
                % core.body_name(t)
            )
            note = "" if src else self.body_note(t)
            if note and self.more:  # a small screen: one of the two, the note once the body is there
                info["text"] = note if p else text
            else:
                info["text"] = text + ("\n" + note if note else "")
        if self.more:  # nor is there room for a choice this body doesn't have
            for w in self.shape_row:
                w.grid() if self.has_shapes() else w.grid_remove()
        if self.high:
            self.fit_rows()

    def body_note(self, t):
        """What the player has to know or do for body t, "" when nothing."""
        b = core.bodies()["bodies"][t]
        if b.get("creator_breast"):  # its refits show only with this breast size and that body tag
            small = b["creator_breast"] == "small"
            return T(
                "Set V's breast size to '%s' (character creator) and install the %s Bodytag (Nexus 19286), "
                "or refits won't fit."
            ) % (T("Small") if small else T("Big"), "Small" if small else "Big")
        if b.get("xl") == "base_body" and not b.get("game"):
            return T(
                "No body tag: these refits replace the outfit's normal version. Uninstall them when you change your body."
            )
        return ""

    def add(self, files, how="added"):
        new = [f for f in dict.fromkeys(files) if f not in self.made]
        for f in new:
            self.lst.insert("", "end", iid=f, text=os.path.basename(f))
            self.set_made(f, self.src_new)
            self.set_shape(f, self.s.get("chest_shape", {}).get(core.outfit_name(f), ""))
            self.rec("action", "%s outfit: %s" % (how, f))
            self.guess_source(f)
        if new:  # selected, so 'Outfit made for' is about them
            self.lst.selection_set(new)
            self.lst.see(new[-1])
            self.show_made()

    def files(self):
        """The outfits in the list, top to bottom."""
        return list(self.lst.get_children())

    def set_made(self, f, t):
        self.made[f] = t
        self.lst.set(f, "made", self.bname(t))
        self.lst.item(f, tags=())

    def show_made(self):
        """'Outfit made for' shows the body of the selected outfits (of the first when they differ)."""
        sel = [f for f in self.files() if f in self.lst.selection()]
        t = self.made[sel[0]] if sel else self.src_new
        if t != self.src_tag():
            self.src.set(self.bname(t))
        self.shape.set(self.shape_names[core.CHEST_SHAPES.index(self.shapes[sel[0]] if sel else "")])
        self.show_body()

    def set_shape(self, f, c):
        c = c if c in core.CHEST_SHAPES else ""  # from the settings file
        self.shapes[f] = c
        self.lst.set(f, "shape", self.shape_names[core.CHEST_SHAPES.index(c)])

    def picked_shape(self):
        """'Chest shape' picked: for the selected outfits, with none selected for all; kept for the next time the same
        outfit is added."""
        c, sel = core.CHEST_SHAPES[self.shape_names.index(self.shape.get())], list(self.lst.selection())
        keep = self.s.setdefault("chest_shape", {})
        for f in sel or self.files():
            self.set_shape(f, c)
            keep.pop(core.outfit_name(f), None)
            if c:
                keep[core.outfit_name(f)] = c
        self.rec("action", "chest shape set to: %s (%s)" % (c or "automatic", ", ".join(map(core.shown_name, sel)) or "all"))
        self.save()

    def guess_source(self, f):
        """Set 'made for' of an added outfit from its name (the user can change it). Names that say nothing leave it."""
        g = core.guess_body([core.shown_name(f)])
        if not g:
            return
        word, t = g
        if t and core.bodies()["bodies"][t].get("game") and t not in self.sex_tags():
            return  # 'vanilla' / 'male' alone don't say which V is played
        if t not in self.tags:  # None, or a body that is not offered yet
            self.lst.set(f, "made", T("%s: not supported yet") % word)  # until a body is picked for it
            self.lst.item(f, tags=("warn",))
            self.log(
                T(
                    "%s looks made for %s, which this tool can't refit from yet. Use the outfit's vanilla version if "
                    "it has one."
                )
                % (core.shown_name(f), word)
            )
            return
        if t not in self.sex_tags():
            self.log(
                T("%s looks made for %s, a body of the other V: switch 'V:' if that is right.")
                % (core.shown_name(f), self.bname(t))
            )
            return
        if t != self.made[f]:
            self.set_made(f, t)
            self.log(
                T(
                    "'Outfit made for' set to %s ('%s' in the name of %s). Change it if that's wrong."
                )
                % (self.bname(t), word, core.shown_name(f))
            )
        if t == self.tag():
            self.log(
                T(
                    "That is also 'Your body mod': this outfit already fits %s. Pick another body under "
                    "'Your body mod' to refit it."
                )
                % self.bname(t)
            )

    def picked_body(self, role):
        """A body picked in one of the two lists. 'Outfit made for' counts for the selected outfits; with none
        selected for all of them and those added later."""
        if role == "src":
            t, sel = self.src_tag(), list(self.lst.selection())
            if not sel:
                self.src_new = t
            for f in sel or self.files():
                self.set_made(f, t)
            self.rec("action", "outfit made for set to: %s (%s)" % (core.body_name(t), ", ".join(
                core.shown_name(f) for f in sel) or "all"))
        self.show_body()

    # ---- buttons ----
    def pick_lang(self, code):
        """Language picked: saved, and the window opens again in it (the outfit list is kept)."""
        if code == self.lang:
            return
        if self.busy:
            self.lang_box.set(languages().get(self.lang, "English"))
            self.msg("info", T("Wait until the refit is done, then switch the language."))
            return
        self.rec("action", "language picked: %s" % code)
        self.s["lang"] = code
        self.save()
        files = self.files()
        self.close()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable]
        else:
            here = os.path.dirname(os.path.abspath(__file__))
            cmd = [sys.executable, os.path.join(here, "outfit_refitter.py")]
        subprocess.Popen(cmd + files)

    def pick_game(self):
        d = filedialog.askdirectory(title=T("Choose your Cyberpunk 2077 folder"))
        if d:
            d = core.game_root(d)
            if not d:
                self.msg(
                    "error",
                    T(
                        "That is not the game folder (no bin\\x64\\Cyberpunk2077.exe). Pick the 'Cyberpunk 2077' "
                        "folder (for the Xbox app: XboxGames\\Cyberpunk 2077\\Content)."
                    ),
                )
                return
            self.game.set(d)
            t = not self.s.get("body") and self.body_in_game()
            if t:
                self.body.set(self.bname(t))
            self.save()
            self.show_body()

    def pick_out(self):
        d = filedialog.askdirectory(
            title=T("Choose where to save the refits"), initialdir=self.out_dir()
        )
        if d:
            self.out.set(os.path.normpath(d))
            self.s["out"] = self.out.get()
            self.save()

    def pick_body(self, role="body"):
        """'Body file...' next to 'Outfit made for' (role src) or 'Your body mod' (role body)."""
        t = self.src_tag() if role == "src" else self.tag()
        if core.bodies()["bodies"][t].get("game"):
            self.msg(
                "info",
                T("%s needs no body file: its shape comes from your game.")
                % self.bname(t),
            )
            return
        f = filedialog.askopenfilename(
            title=T("Choose the %s download or its .archive") % core.body_name(t),
            filetypes=[
                (T("Body mod download or .archive"), "*.zip *.7z *.rar *.archive"),
                (T("All files"), "*.*"),
            ],
        )
        if f:
            self.use_body_file(t, f)

    def use_body_file(self, t, f):
        """Check and remember a body file for body t (the part of 'Body file...' after the file dialog)."""
        f = os.path.normpath(f)
        self.rec("action", "body file picked for %s: %s" % (t, f))
        try:
            core.check_body_file(f, t)
        except core.ToolError as e:
            self.msg("error", tr(str(e)))
            return False
        except Exception as e:  # a broken zip or archive
            self.msg(
                "error",
                T(
                    "Could not read %s (%s). Pick the body mod's download or its main .archive."
                )
                % (os.path.basename(f), e),
            )
            return False
        self.s.setdefault("body_archive", {})[t] = f
        self.save()
        self.show_body()
        return True

    def pick_wk(self):
        d = filedialog.askdirectory(
            title=T(
                "Choose a folder with WolvenKit.CLI.exe (optional, otherwise it is downloaded)"
            )
        )
        if d:
            exe = core.find_wk_cli(d)
            if not exe:
                self.msg("error", core.WK_NOT_FOUND % (d, core.WK_VERSION))
                return
            d = os.path.dirname(exe)
            self.s["wk_existing"] = os.path.normpath(d)
            self.rec("action", "WolvenKit folder picked: %s" % d)
            self.save()
            self.log(T("WolvenKit will be copied from %s on the next refit.") % d)

    def add_files(self):
        self.add(
            [
                os.path.normpath(f)
                for f in filedialog.askopenfilenames(
                    filetypes=[(T(a), b) for a, b in OUTFIT_TYPES]
                )
            ]
        )

    def add_folder(self):
        d = filedialog.askdirectory(title=T("Choose an unpacked outfit folder"))
        if d:
            self.add([os.path.normpath(d)])

    def remove_sel(self):
        for f in self.lst.selection():
            self.rec("action", "removed outfit: %s" % f)
            self.lst.delete(f)
            del self.made[f], self.shapes[f]
        self.show_made()

    def out_dir(self):
        return self.out.get()

    def show_help(self):
        w = tk.Toplevel(self.root)
        w.withdraw()
        w.title(T("Outfit Refitter - Help"))
        w.transient(self.root)
        t = tk.Text(
            w, width=74, height=30, wrap=self.wrap(), font=("Segoe UI", 10), padx=10, pady=8
        )
        sb = ttk.Scrollbar(w, command=t.yview)
        t["yscrollcommand"] = sb.set
        ttk.Button(w, text=T("Close"), command=w.destroy).pack(side="bottom", pady=6)
        sb.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        t.insert("end", LANG.get("@help") or HELP_TEXT)
        t["state"] = "disabled"
        w.update_idletasks()
        x, y, wide, high = work_area(self.root)  # 1366 x 768 at 150 %: all of it on the screen, its title bar too
        high -= int(48 * self.root.winfo_fpixels("1i") / 96)
        a, b = min(w.winfo_reqwidth(), wide - 16), min(w.winfo_reqheight(), high)
        at = lambda want, low, room: max(low, min(want, low + room))
        w.geometry("%dx%d+%d+%d" % (a, b, at(self.root.winfo_rootx() + 30, x, wide - 16 - a), at(self.root.winfo_rooty(), y, high - b)))
        w.deiconify()
        return w

    def support_report(self):
        """Write the support report into the output folder, show it in Explorer. Never raises."""
        try:
            settings = dict(
                self.s,
                body=self.tag(),
                install=self.inst.get(),
                replace_own=self.own.get(),
                copy_moves=self.moves.get(),
                make_zip=self.zip.get(),
                one_archive=self.one.get(),
                chest_room=self.room_mm(),
                butt_room=self.butt_mm(),
                pasties_shift=self.pasties_mm(),
                pasties_side=self.pasties_mm(self.aside),
                **{"from": self.src_new, "made": dict(self.made), "chest": self.chest_shapes()},
            )
            text = support.build(
                self.session,
                settings,
                self.game.get(),
                self.out_dir(),
                self.files(),
                list(self.results),
            )
            p = support.write(self.out_dir(), text)
        except Exception as e:
            self.rec("error", "support report failed:\n" + traceback.format_exc())
            self.msg("error", T("Could not write the support report: %s") % e)
            return None
        self.rec("action", "support report saved: %s" % p)
        try:
            support.show_in_explorer(p)
        except Exception as e:
            self.rec("error", "could not open Explorer: %r" % e)
        self.msg(
            "info",
            T(
                "Saved. Send this file to the mod author. You can open it first to see what's inside."
            )
            + "\n\n"
            + p,
        )
        return p

    def open_out(self):
        os.makedirs(self.out_dir(), exist_ok=True)
        os.startfile(self.out_dir())

    def uninstall(self):
        if self.busy:
            self.msg("info", T("Wait until the refit is done."))
            return None
        items = core.installed(self.log)
        # a refit's .xl goes with its .archive: one row for both
        both = {core.xl_beside(core._key(e)) for e in items if e["file"].lower().endswith(".archive")}
        items = [e for e in items if core._key(e) not in both]
        if not items:
            self.msg(
                "info",
                T(
                    "The list of what this tool put into your game was damaged, so there is nothing to show here. It is "
                    "kept as %s. Remove the refits by hand from <game>\\archive\\pc\\mod: they are named like "
                    "AngelRefit_... or !!!AngelRefit_..."
                )
                % core.bad_list()
                if core.bad_list()
                else T("This tool has not put anything into your game."),
            )
            return None
        w = tk.Toplevel(self.root)
        w.title(T("Installed by Outfit Refitter"))
        ttk.Label(
            w,
            text=T("Select what to remove from the game.")
            + "\n"
            + T("Refit = the reshaped file this tool made.")
            + "\n"
            + T(
                "Original outfit = the outfit itself; this tool installed it because it was missing."
            ),
            justify="left",
        ).pack(anchor="w", padx=8, pady=4)
        lb = tk.Listbox(w, selectmode="extended", width=90, height=12)
        for e in items:
            lb.insert(
                "end",
                "%s:  %s   (%s%s)"
                % (
                    T("Original outfit") if e.get("kind") == "original" else T("Refit file"),
                    e.get("rel", e["file"]),
                    e["outfit"] + ", " if e.get("outfit") else "",
                    e["date"],
                ),
            )
        lb.pack(fill="both", expand=True, padx=8)

        def rm():
            if self.busy:  # a refit started while this window was open
                self.msg("info", T("Wait until the refit is done."))
                return
            sel = [items[i] for i in lb.curselection()]
            self.rec(
                "action",
                "uninstall picked: %s"
                % ("; ".join(e.get("rel", e["file"]) for e in sel) or "nothing"),
            )
            if sel:  # held while a finished refit goes into the game, that can take long: don't freeze the window
                if not core.INSTALL_LOCK.acquire(timeout=1):
                    self.msg("info", T("Wait until the refit is done."))
                    return
                try:
                    core.uninstall(sel, self.log, True, self.game.get())
                finally:
                    core.INSTALL_LOCK.release()
            w.destroy()

        bf = ttk.Frame(w)
        bf.pack(fill="x", padx=8, pady=6)
        ttk.Button(bf, text=T("Remove selected"), command=rm).pack(side="left")
        ttk.Button(bf, text=T("Select all"), command=lambda: lb.select_set(0, "end")).pack(
            side="left", padx=4
        )
        ttk.Button(bf, text=T("Close"), command=w.destroy).pack(side="right")
        w.lb, w.remove, w.items = lb, rm, items  # for the self-test
        return w

    def on_error(self, exc, val, tb):
        """A bug in a button or timer: write it to the log and say so plainly instead of failing silently."""
        try:
            self.log(
                "Unexpected error:\n"
                + "".join(traceback.format_exception(exc, val, tb))
            )
            self.msg(
                "error",
                T(
                    "Something went wrong in the window. The details are in the log at the bottom."
                ),
            )
        except Exception:
            pass

    def close(self):
        """Window closed: stop the refit, but let a copy into the game finish first, so the game never keeps a
        half-copied file (the uninstall list is saved after every file)."""
        self.cancel.set()
        if (
            self.session.actions
        ):  # an empty run must not push the last real session out of 'previous'
            self.rec("action", "window closed")
            self.session.save()
        core.stop_tools()
        got = core.INSTALL_LOCK.acquire(timeout=120)
        try:
            for i in self.root.tk.call(
                "after", "info"
            ):  # no timer may fire once the window is gone
                self.root.after_cancel(i)
            self.root.destroy()
        finally:
            if got:
                core.INSTALL_LOCK.release()

    def start(self):
        if self.busy:  # the button says 'Stop' while a refit runs
            self.rec("action", "Stop clicked")
            self.log(T("Stopping ..."))
            self.cancel.set()
            core.stop_tools()
            self.go["state"] = "disabled"
            return
        files = self.files()
        if not files:
            self.msg("info", T("Add at least one outfit first."))
            return
        if all(self.made[f] == self.tag() and not self.chest_shapes().get(f) for f in files):
            self.msg(
                "info",
                T(
                    "'Outfit made for' and 'Your body mod' are both %s, so there is nothing to refit."
                )
                % self.body.get()
                + "\n\n"
                + T("Set 'Outfit made for' to the body the outfit was made for."),
            )
            return
        self.rec(
            "action",
            "Refit started: %d outfit(s), made for %s, body %s, install %s, replace own version %s, move with the body %s, zip %s, one archive %s, chest shape %s, room at the chest %s, room at the butt %s, move pasties %s, sideways %s, game %s, "
            "output %s"
            % (
                len(files),
                ", ".join(sorted({core.body_name(self.made[f]) for f in files})),
                self.body.get(),
                "ticked" if self.inst.get() else "unticked",
                "ticked" if self.own.get() else "unticked",
                "ticked" if self.moves.get() else "unticked",
                "ticked" if self.zip.get() else "unticked",
                "ticked" if self.one.get() else "unticked",
                ", ".join(self.chest_shapes().get(f) or "automatic" for f in files),
                "%+.1f mm" % self.room_mm() if self.room_mm() else "not adjusted",
                "%+.1f mm" % self.butt_mm() if self.butt_mm() else "not adjusted",
                "%+d mm" % self.pasties_mm() if self.pasties_mm() else "no",
                "%+d mm" % self.pasties_mm(self.aside) if self.pasties_mm(self.aside) else "no",
                self.game.get(),
                self.out_dir(),
            ),
        )
        self.run(files, self.inst.get())

    def again(self):
        """'Refit again...': the refits in the game, all that can be made again picked; made for 'Your body mod' now."""
        if self.busy:
            self.msg("info", T("Wait until the refit is done."))
            return None
        items = core.installed_refits(self.game.get(), self.log)
        if not items:
            self.msg("info", T("No refit made by this tool is in your game. Refits show up here once the tool installed them."))
            return None
        w = tk.Toplevel(self.root)
        w.title(T("Refit again"))
        w.transient(self.root)
        ttk.Label(
            w,
            text=T(
                "For after an update of your body mod or of this tool, or when you changed your body. The refits you pick "
                "are made again for %s, each with the options it had. The old refit stays in the game until the new one "
                "is ready."
            )
            % self.body.get(),
            wraplength=620,
            justify="left",
        ).pack(anchor="w", padx=8, pady=4)
        fr = ttk.Frame(w)
        fr.pack(fill="both", expand=True, padx=8)
        lb = tk.Listbox(fr, selectmode="extended", width=100, height=12)
        for a, side, fill, view in ("y", "right", "y", lb.yview), ("x", "bottom", "x", lb.xview):
            sb = ttk.Scrollbar(fr, orient="vertical" if a == "y" else "horizontal", command=view)
            sb.pack(side=side, fill=fill)
            lb[a + "scrollcommand"] = sb.set
        for i, e in enumerate(items):
            why = core.again_problem(e)
            text = "%s   (%s)" % (e.get("outfit") or e["file"], self.bname(e["again"]["body"]) if not why else e["date"])
            if why:
                text += " - " + (
                    T("not possible: its download is gone (%s)") % why[1]
                    if why[0] == "gone"
                    else T("not possible yet: made with an older version of the tool. Add its download and refit it once")
                )
            lb.insert("end", text)
            if why:
                lb.itemconfig(i, foreground="#888")
            else:
                lb.select_set(i)
        lb.pack(fill="both", expand=True)

        def go():
            sel = [items[i] for i in lb.curselection()]
            w.destroy()
            if sel and not self.busy:
                self.rec("action", "Refit again started: %s, body %s" % (", ".join(e["file"] for e in sel), self.body.get()))
                self.run([], True, sel)

        bf = ttk.Frame(w)
        bf.pack(fill="x", padx=8, pady=6)
        ttk.Button(bf, text=T("Refit again"), command=go).pack(side="left")
        ttk.Button(bf, text=T("Close"), command=w.destroy).pack(side="right")
        w.lb, w.go = lb, go  # for the self-test
        return w

    def game_clothes(self):
        """'Game clothes...': what V can wear from the game itself, to pick from and refit for 'Your body mod'."""
        if self.busy:
            self.msg("info", T("Wait until the refit is done."))
            return None
        game, tag = self.game.get(), self.tag()
        if self.male() or core.bodies()["bodies"][tag].get("game"):
            self.msg("info", T("Pick your body mod under 'Your body mod' first. The game's own clothes can only be refit for a body mod for female V."))
            return None
        if not core.is_game_dir(game):
            self.msg("info", T("Game folder not found automatically. Click 'Change...' and pick your Cyberpunk 2077 folder."))
            return None
        w = tk.Toplevel(self.root)
        w.title(T("Game clothes"))
        w.transient(self.root)
        ttk.Label(
            w,
            text=T(
                "The clothes the game itself has, to refit for %s. Pick what you wear (hold Ctrl for several, click a "
                "heading for all under it). All of it becomes one refit file. The options of the main window count here too."
            )
            % self.body.get(),
            wraplength=860,
            justify="left",
        ).pack(anchor="w", padx=8, pady=4)
        ttk.Label(
            w,
            text=T(
                "Clothes you wear over each other: refit just those together, at most one bodysuit, top, jacket and trousers. "
                "The tool then keeps them apart, so the lower one doesn't poke through."
            ),
            wraplength=860,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 4))
        fr = ttk.Frame(w)
        fr.pack(fill="x", padx=8, pady=2)
        ttk.Label(fr, text=T("Search:")).pack(side="left")
        find, free, new = tk.StringVar(w), tk.BooleanVar(w, value=True), tk.BooleanVar(w)
        ttk.Entry(fr, textvariable=find, width=28).pack(side="left", padx=(4, 12))
        ttk.Checkbutton(fr, text=T("Only clothes no installed mod already replaces"), variable=free).pack(side="left")
        tip_icon(
            fr,
            "Body mods often have a pack that already refits many of the game's clothes. Those are better left to the pack, "
            "so they are not in the list. Untick this to see them and to refit them too: the refit then takes the place "
            "of the pack's version.",
        )
        ttk.Checkbutton(fr, text=T("New in patch 2.5"), variable=new).pack(side="left", padx=(12, 0))
        bf = ttk.Frame(w)  # below the list; packed first, so a small window cuts the list, not the buttons
        bf.pack(side="bottom", fill="x", padx=8, pady=6)
        note = ttk.Label(w, text=T("Reading the game's files ..."))
        note.pack(side="bottom", anchor="w", padx=8)
        lf = ttk.Frame(w)
        lf.pack(fill="both", expand=True, padx=8)
        lst = ttk.Treeview(lf, columns=("names", "state"), selectmode="extended", height=18, style="Outfits.Treeview")
        for col, text, width in ("#0", T("Garment"), 260), ("names", T("Items in the game"), 380), ("state", T("Now"), 260):
            lst.heading(col, text=text, anchor="w")
            lst.column(col, width=width, stretch=True)
        sb = ttk.Scrollbar(lf, command=lst.yview)
        lst["yscrollcommand"] = sb.set
        sb.pack(side="right", fill="y")
        lst.pack(fill="both", expand=True)
        lst.tag_configure("no", foreground="#888")
        got, have = queue.Queue(), []  # have: gameclothes.clothes() once the thread has read them

        def read():
            try:
                got.put(gameclothes.shown(game, tag, self.lang))
            except Exception as e:
                got.put(e)

        def wait():
            if not w.winfo_exists():
                return
            try:
                r = got.get_nowait()
            except queue.Empty:
                self.root.after(100, wait)
                return
            if isinstance(r, Exception):
                note["text"] = T("Could not read the game's clothes: %s") % (core.explain(r) or r)
                self.rec("error", "game clothes: %r" % r)
                return
            have.extend(r)
            fill()

        def label(i):  # 't1_047_tank__pushup' -> 'tank: pushup  (t1_047)'
            return "%s  (%s)" % (i[7:].replace("__", ": ", 1).replace("_", " "), i[:6])

        def fill(*_):
            keep = set(lst.selection())
            lst.delete(*lst.get_children())
            words = find.get().lower().split()
            for e in have:
                if (free.get() and e["left"]) or (new.get() and not e["new"]):
                    continue
                if not all(x in (e["id"] + " " + " ".join(e["names"])).lower() for x in words):
                    continue
                g = "group%d" % e["group"]
                if not lst.exists(g):
                    lst.insert("", "end", iid=g, text=T(gameclothes.GROUPS[e["group"]][0]), open=True)
                state = (
                    T("stays as it is: other people in the game wear it too")
                    if not e["meshes"]
                    else T("refit for %s by this tool") % self.bname(e["refit"])
                    if e["refit"]
                    else (T("replaced by %s") if e["left"] else T("some parts replaced by %s")) % ", ".join(e["by"])
                    if e["by"]
                    else ""
                )
                names = ", ".join(e["names"][:3]) + (" (+%d)" % (len(e["names"]) - 3) if len(e["names"]) > 3 else "")
                lst.insert(g, "end", iid=e["id"], text=label(e["id"]), values=(names, state), tags=() if e["meshes"] else ("no",))
            lst.selection_set([i for i in keep if lst.exists(i)])
            count()

        def ids(all_):
            """The garments picked (a heading = all under it), or all shown, without those that can't be refit."""
            rows = lst.get_children() if all_ else lst.selection()
            rows = [i for r in rows for i in (lst.get_children(r) or (r,))]
            return [i for i in dict.fromkeys(rows) if lst.exists(i) and not i.startswith("group") and "no" not in lst.item(i, "tags")]

        def minutes(some):
            return max(1, round(sum(e["size"] for e in have if e["id"] in some) / 1e6 * gameclothes.SECONDS_PER_MB / 60 + 1))

        def count(*_):
            if have:
                a, b = ids(False), ids(True)
                note["text"] = T("%d picked: about %d min. All %d shown: about %d min.") % (len(a), minutes(a) if a else 0, len(b), minutes(b) if b else 0)

        def go(all_):
            some = ids(all_)
            if not some:
                self.msg("info", T("Pick at least one garment first."))
                return
            if self.busy:
                self.msg("info", T("Wait until the refit is done."))
                return
            w.destroy()
            f = gameclothes.clothes_file(some, not free.get())
            self.rec("action", "Game clothes refit started: %s, body %s, also those a mod replaces %s" % (", ".join(some), self.body.get(), not free.get()))
            self.run([f], self.inst.get(), made={f: "vanilla"})

        for v in find, free, new:
            v.trace_add("write", fill)
        lst.bind("<<TreeviewSelect>>", count)
        ttk.Button(bf, text=T("Refit selected"), command=lambda: go(False)).pack(side="left")
        ttk.Button(bf, text=T("Refit all shown"), command=lambda: go(True)).pack(side="left", padx=4)
        ttk.Button(bf, text=T("Close"), command=w.destroy).pack(side="right")
        x, y, _, h = work_area(self.root)
        w.update_idletasks()
        if w.winfo_reqheight() > h - 60:
            w.geometry("%dx%d+%d+%d" % (w.winfo_reqwidth(), h - 60, x + 40, y + 10))
        threading.Thread(target=read, daemon=True).start()
        wait()
        w.lst, w.go, w.find, w.free, w.new, w.note, w.have = lst, go, find, free, new, note, have  # for the self-test
        return w

    def run(self, files, install, again=None, made=None):
        """Start the worker: refit files, or with again (entries of core.installed_refits) those once more.
        made: {file: body it is made for} when the files are not in the list of outfits."""
        self.save()
        if install and core.mo2_instance():
            self.log(
                T(
                    "You seem to use Mod Organizer 2, and 'Install into the game' is ticked: the refit goes into the"
                    " real game folder, where Mod Organizer 2 doesn't see it, and the original outfit may be copied "
                    "there too. Better: untick 'Install', tick 'Also pack each refit into its own zip' and add that "
                    "zip to Mod Organizer 2."
                )
            )
        self.busy = True
        self.go.config(text=T("Stop"))
        self.prog["value"] = 0
        self.cancel = threading.Event()
        args = (
            files,
            self.tag(),
            self.game.get(),
            self.out_dir(),
            install,
            self.body_files(),
            self.s.get("wk_existing"),  # forgotten only once a refit worked with it
            self.cancel,
            made or dict(self.made),
            self.own.get(),
            self.moves.get(),
            self.zip.get(),
            self.room_mm(),
            self.pasties_mm(),
            self.butt_mm(),
            self.chest_shapes(),
            again,
            self.one.get(),
            self.pasties_mm(self.aside),
        )
        # the worker gets only the queue and plain values, never the window objects (Tk is not thread-safe)
        self.worker = threading.Thread(
            target=App.work, args=(self.q,) + args, daemon=True
        )
        self.worker.start()

    @staticmethod
    def work(
        q,
        files,
        tag,
        game,
        out,
        inst,
        body_files,
        wk_existing,
        cancel,
        src,
        own,
        moves,
        make_zip,
        chest_room=0.0,
        pasties_shift=0,
        butt_room=0.0,
        chest="",
        again=None,
        one_archive=False,
        pasties_side=0,
    ):
        put = lambda m: q.put(("log", tr(m)))  # the lines about a long step are in the window's language
        try:
            pick = {}
            if not again:  # which colour / version, before the long work starts; the window answers through reply
                made = src if isinstance(src, dict) else dict.fromkeys(files, src)
                todo = [f for f in files if made[f] != tag or (chest and chest.get(f))]  # the others are left out
                found = core.find_versions(todo, made, game, put, cancel)
                if found:
                    reply = queue.Queue()
                    q.put(("ask", (found, reply)))
                    while True:
                        core.stop_here()
                        try:
                            pick = reply.get(timeout=0.2)
                            break
                        except queue.Empty:
                            pass
            res = core.refit_again(
                again,
                tag,
                game,
                out,
                put,
                lambda f: q.put(("prog", f)),
                body_files,
                wk_existing,
                cancel,
                make_zip,
            ) if again else core.run_batch(
                files,
                tag,
                game,
                out,
                put,
                lambda f: q.put(("prog", f)),
                inst,
                body_files,
                wk_existing,
                cancel,
                src,
                own,
                moves,
                make_zip,
                chest_room,
                pasties_shift,
                butt_room,
                chest,
                pick,
                one_archive,
                pasties_side,
            )
            ok = [r for r in res if r[1]]
            put("")
            put(
                T("Finished: %d of %d outfit(s) refit. Files are in: %s")
                % (len(ok), len(res), out)
            )
            if ok and not inst:
                put(
                    T(
                        "To use them, copy the .archive files AND the .xl file of the same name into "
                        "<game>\\archive\\pc\\mod (or tick 'Install'). Without its .xl a refit crashes the game."
                    )
                    if any(os.path.exists(core.xl_beside(r[1])) for r in ok)
                    else T("To use them, copy the .archive files into <game>\\archive\\pc\\mod (or tick 'Install').")
                )
            put(T("Result for each outfit:"))
            for r in res:
                kind, why = core.outcome((r[0], r[1], tr(r[2]), r[3]))
                name = core.shown_name(r[0])
                if kind == "done":
                    put(T("Done: %s") % name)
                elif kind == "partly":
                    put(T("Partly done: %s. Not everything worked: %s") % (name, why))
                elif kind == "nothing":
                    put(T("Nothing to refit: %s") % name)
                elif kind == "left out":
                    put(T("Left out: %s (%s)") % (name, why))
                elif kind == "stopped":
                    put(T("Stopped: %s") % name)
                else:
                    put(T("Failed: %s: %s") % (name, why))
                if r[2].startswith("warning: "):
                    put(
                        T("Warning, %s: %s")
                        % (core.shown_name(r[0]), r[2].split(": ", 1)[1])
                    )
            for r in res:
                if r[3]:
                    put(core.MISSING_TEXT % core.shown_name(r[0]))
            for row in core.who_wins([r[1] for r in ok], game):
                put(win_text(row))
            if ok:
                put(
                    T(
                        "Refits are for your own game only. Please don't upload refits of other people's outfits "
                        "without the outfit author's permission."
                    )
                )
            q.put(("done", [(r[0], r[1]) for r in res]))
        except core.ToolError as e:
            put(T("Stopped: %s") % tr(str(e)))
            q.put(("error", tr(str(e))))
        except Exception as e:
            why = core.explain(e)
            put(
                (T("Stopped: %s") % why + "\n" if why else T("Unexpected error:") + "\n")
                + traceback.format_exc()
            )
            q.put(("error", why or T("Unexpected error, see the log.")))

    def chest_options(self):
        """Room at the chest / pasties are female V options: off for Male V (whatever a female session saved)."""
        return not self.male()

    def has_shapes(self):
        """Does 'Your body mod' have another chest shape than its normal one?"""
        return bool(core.bodies()["bodies"][self.tag()].get("uncovered"))

    def chest_shapes(self):
        """{outfit: its 'Chest shape'}; empty when 'Your body mod' has only one."""
        return dict(self.shapes) if self.has_shapes() else {}

    def room_mm(self):
        """'Adjust room at the chest' in mm: 0.0 when unticked, the text is no number, or Male V."""
        return core.chest_room_value(self.room_on.get() and self.chest_options(), self.room.get())

    def butt_mm(self):
        """'Adjust room at the butt' in mm: 0.0 when unticked or the text is no number (any V)."""
        return core.chest_room_value(self.butt_on.get(), self.butt.get())

    def pasties_mm(self, value=None):
        """'Move pasties up / down' in mm (value=self.aside: sideways): 0 when unticked, the text is no number, or Male V."""
        return core.pasties_value(self.pasties_on.get() and self.chest_options(), (value or self.pasties).get())

    def poll(self):
        if self.more:  # the options are in their own window: the button says how many are in use
            n = sum(v.get() for v in (self.own, self.zip, self.one, self.room_on, self.butt_on, self.pasties_on)) + (not self.moves.get())
            text = T("More options...") + (" (%d)" % n if n else "")
            if text != self.more["text"]:
                self.more["text"] = text
        want = "readonly" if self.has_shapes() else "disabled"
        if want != str(self.shape_box.cget("state")):
            self.shape_box.config(state=want)
        f = self.chest_options()
        want = "readonly" if self.pasties_on.get() and f else "disabled"
        if want != self.pasties_state:
            self.pasties_state = want
            self.pasties_box.config(state=want)
            self.aside_box.config(state=want)
        want = "readonly" if self.room_on.get() and f else "disabled"
        if (
            want != self.room_state
        ):  # the value list is only active while the box is ticked
            self.room_state = want
            self.room_box.config(state=want)
        want = "readonly" if self.butt_on.get() else "disabled"
        if want != self.butt_state:
            self.butt_state = want
            self.butt_box.config(state=want)
        want = "normal" if f else "disabled"  # the tick boxes: greyed out for Male V
        if want != getattr(self, "tick_state", "normal"):
            self.tick_state = want
            self.room_tick.config(state=want)
            self.pasties_tick.config(state=want)
        try:
            while True:
                kind, v = self.q.get_nowait()
                if kind == "log":
                    self.log(v)
                elif kind == "prog":
                    self.prog["value"] = v
                elif kind == "ask":
                    self.ask_versions(*v)
                else:
                    if self.asking:  # stopped while the question was open
                        self.asking.destroy()
                        self.asking = None
                    self.busy = False
                    self.go.config(text=T("Refit"), state="normal")
                    self.prog["value"] = 1.0 if kind == "done" else self.prog["value"]
                    if (
                        kind == "done"
                    ):  # the picked WolvenKit is copied now; later runs use the copy
                        self.s.pop("wk_existing", None)
                    self.save()
                    if kind == "done":
                        self.results += v
                    self.rec(
                        "action",
                        "Refit finished" if kind == "done" else "Refit stopped: %s" % v,
                    )
                    self.session.save()
                    if kind == "error":
                        self.msg("error", v)
        except queue.Empty:
            pass
        finally:  # whatever fails above (shown by on_error), the window keeps listening to the worker
            self.root.after(100, self.poll)


def post_drop(root, paths):
    """Self-test helper: send a real WM_DROPFILES to the window, exactly what Explorer sends."""
    import ctypes
    from ctypes import wintypes

    k, u = ctypes.windll.kernel32, ctypes.windll.user32
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    data = ("\0".join(paths) + "\0\0").encode("utf-16-le")
    h = k.GlobalAlloc(0x42, 20 + len(data))  # DROPFILES header + wide file list
    p = k.GlobalLock(h)
    ctypes.memmove(p, (ctypes.c_uint32 * 5)(20, 0, 0, 0, 1), 20)
    ctypes.memmove(p + 20, data, len(data))
    k.GlobalUnlock(h)
    u.PostMessageW(int(root.wm_frame(), 16), 0x233, h, 0)


def drive(
    outfit,
    tag,
    out,
    log,
    timeout_s=900,
    game=None,
    install=False,
    body_file=None,
    close_on=None,
    src="vanilla",
    body_files=None,
    replace_own=False,
    copy_moves=False,
    stop_on=None,
    make_zip=False,
    chest_room=None,
    pasties_shift=None,
    butt_room=None,
):
    """Self-test: open the real window, drop an outfit on it, pick the body (and game folder, body file, Install
    tick, 'Replace the outfit's own version' tick), press Refit, wait for the result. close_on: text; when it shows up in the log, the window gets a real
    WM_CLOSE (the user clicking X) in the middle of the refit. stop_on: text; when it shows up, the 'Stop' button is
    clicked (state: "stopped", and "button": the button's text after the refit ended).
    -> {"ok": finished without error, "log": [window log lines], "worker": the refit thread}"""
    import ctypes, gc, time

    gc.collect()  # drop Tk objects of an earlier window while we are still on the main thread
    root = tk.Tk()
    app = App(root, [])
    app.ask_versions = lambda found, reply: reply.put({})  # nobody there to answer: the default
    errors, lines = [], []
    messagebox.showerror = lambda title, msg, **kw: errors.append(
        msg
    )  # no modal dialogs in a test
    messagebox.showinfo = lambda title, msg, **kw: errors.append(msg)
    show = app.log
    app.log = lambda m: (lines.append(m), show(m))
    if game:
        app.game.set(game)
    if body_files is not None:
        app.s["body_archive"] = dict(body_files)
    if body_file:
        app.s.setdefault("body_archive", {})[tag] = body_file
    app.out.set(out)
    app.inst.set(install)
    app.own.set(replace_own)
    app.moves.set(copy_moves)
    app.zip.set(make_zip)
    if chest_room is not None:  # the value as text, as a user would pick or type it
        app.room_on.set(True)
        app.room.set(str(chest_room))
    if butt_room is not None:
        app.butt_on.set(True)
        app.butt.set(str(butt_room))
    if pasties_shift is not None:
        app.pasties_on.set(True)
        app.pasties.set(str(pasties_shift))
    v = T("Male V") if core.male_body(tag) else T("Female V")  # the body's V under 'V:', as a user would pick it
    if app.sex.get() != v:
        app.sex.set(v)
        app.switch_sex()
    app.body.set(core.body_name(tag))
    app.show_body()
    t0 = time.time()
    state = {"step": "drop", "ok": False, "log": lines, "worker": None, "closed": False}
    state["errors"] = errors

    def tick():
        if state["step"] == "drop":
            h = app.show_help()
            root.update()
            ok_help = "Steps, in order" in h.winfo_children()[0].get("1.0", "end")
            h.destroy()
            log("  help window %s" % ("OK" if ok_help else "EMPTY"))
            if not ok_help:
                errors.append("help window empty")
            post_drop(root, [outfit])
            state["step"] = "wait_list"
        elif state["step"] == "wait_list":
            if app.files():
                log("  drop arrived in the list: %s" % app.files()[0])
                if src:  # None: keep what the window pre-filled from the outfit's name
                    app.src.set(core.body_name(src))
                    app.picked_body("src")
                state["src"] = app.src_tag()
                app.start()
                state["worker"] = app.worker
                state["step"] = "wait_done"
            elif time.time() - t0 > 10:
                log("  FAIL: dropped file never showed up in the list")
                root.destroy()
                return
        elif state["step"] == "wait_done":
            if (
                stop_on
                and app.busy
                and not state.get("stopped")
                and any(stop_on in m for m in lines)
            ):
                log("  clicking 'Stop' during the refit")
                state["stopped"] = app.go["text"] == T("Stop")
                app.go.invoke()
            elif close_on and app.busy and any(close_on in m for m in lines):
                log("  closing the window during the refit (WM_CLOSE)")
                ctypes.windll.user32.PostMessageW(int(root.wm_frame(), 16), 0x10, 0, 0)
                state["step"] = "closing"
                state["closed"] = True
            elif not app.busy:
                state["button"] = app.go["text"]
                state["ok"] = not errors
                if errors:
                    log("  FAIL: %s" % errors)
                root.after(300, root.destroy)
                return
            elif time.time() - t0 > timeout_s:
                log("  FAIL: refit did not finish in time")
                root.destroy()
                return
        elif state["step"] == "closing":
            if time.time() - t0 > timeout_s:
                log("  FAIL: the window did not close")
                root.destroy()
                return
        root.after(200, tick)

    root.after(500, tick)
    root.mainloop()
    if state["step"] == "closing":
        state["ok"] = not errors
    del app, root
    gc.collect()
    return state


def drive_script(script, log, timeout_s=900):
    """Self-test: open the real window and run script(app, root), a generator. Each yield gives a function; the
    script goes on once it returns True, while the window keeps running. -> True when the script got to its end."""
    import gc, time

    gc.collect()
    root = tk.Tk()
    app = App(root, [])
    app.ask_versions = lambda found, reply: reply.put({})
    gen, t0, state = script(app, root), time.time(), {"ok": False}

    def stop(delay=0):
        try:
            root.after(delay, root.destroy)
        except tk.TclError:  # the script closed the window itself
            pass

    def step(wait):
        try:
            if wait is None or wait():
                wait = next(gen)
        except StopIteration:
            state["ok"] = True
            return stop(300)
        except Exception:
            log("  FAIL: test script crashed:\n" + traceback.format_exc())
            return stop()
        if time.time() - t0 > timeout_s:
            log("  FAIL: test script timed out")
            return stop()
        root.after(200, step, wait)

    root.after(500, step, None)
    root.mainloop()
    del app, root, gen
    gc.collect()
    return state["ok"]


def drive_uninstall(log, pick=lambda entry: True):
    """Self-test: open the real window, click 'Uninstall...', select the entries pick() accepts, click
    'Remove selected'. -> list of the dialog's lines."""
    import gc

    gc.collect()
    root = tk.Tk()
    app = App(root, [])
    shown = []
    messagebox.showinfo = lambda title, msg, **kw: log("    message: " + msg)

    def go():
        try:
            w = app.uninstall()
            if w is not None:
                items = w.items
                shown.extend(w.lb.get(0, "end"))
                for i, e in enumerate(items):
                    if pick(e):
                        w.lb.select_set(i)
                w.remove()
        finally:
            root.after(200, root.destroy)

    root.after(300, go)
    root.mainloop()
    del app, root
    gc.collect()
    for x in shown:
        log("    list: " + x)
    return shown


def room_test(log):
    """Self-test of 'Adjust room at the chest' in the real window: the box is unticked and the value list inactive
    at first; ticking makes it active, unticking inactive again (through poll(), no Tk call from a callback);
    picked values, typed wrong input and values out of range give the right number; the settings are saved.
    -> [problems]"""
    import gc

    gc.collect()
    root = tk.Tk()
    app = App(root, [])
    bad, seen = [], {}
    saved = dict(app.s)
    steps = [
        (lambda: (app.room_on.set(False), app.room.set("+0.0")), None),
        (
            lambda: seen.update(off=str(app.room_box.cget("state")), v0=app.room_mm()),
            None,
        ),
        (lambda: app.room_on.set(True), None),
        (
            lambda: seen.update(
                on=str(app.room_box.cget("state")), n=len(app.room_box.cget("values"))
            ),
            None,
        ),
        (lambda: app.room.set("+2.0"), None),
        (lambda: seen.update(v2=app.room_mm()), None),
        (lambda: app.room.set("abc"), None),
        (lambda: seen.update(vbad=app.room_mm()), None),
        (lambda: app.room.set("99"), None),
        (lambda: seen.update(vhigh=app.room_mm()), None),
        (lambda: app.room.set("-1,5"), None),
        (
            lambda: (
                seen.update(vneg=app.room_mm()),
                app.save(),
                seen.update(
                    s_on=app.s.get("chest_room_on"), s_v=app.s.get("chest_room")
                ),
            ),
            None,
        ),
        (lambda: (app.pasties_on.set(False), app.pasties.set("+0")), None),
        (
            lambda: seen.update(
                p_off=str(app.pasties_box.cget("state")), p0=app.pasties_mm()
            ),
            None,
        ),
        (lambda: (app.pasties_on.set(True), app.pasties.set("+10"), app.aside.set("-4")), None),
        (
            lambda: seen.update(
                p_on=str(app.pasties_box.cget("state")),
                p_n=len(app.pasties_box.cget("values")),
                p10=app.pasties_mm(),
                p_side=(app.pasties_mm(app.aside), str(app.aside_box.cget("state")), len(app.aside_box.cget("values"))),
            ),
            None,
        ),
        (lambda: app.pasties.set("xyz"), None),
        (lambda: seen.update(p_bad=app.pasties_mm()), None),
        (lambda: app.pasties.set("-99"), None),
        (lambda: (seen.update(p_low=app.pasties_mm()), app.pasties.set("-7")), None),
        (
            lambda: (
                app.save(),
                seen.update(
                    ps_on=app.s.get("pasties_on"), ps_v=app.s.get("pasties_shift"), ps_side=app.s.get("pasties_side")
                ),
                app.pasties_on.set(False),
            ),
            None,
        ),
        (
            lambda: seen.update(
                p_off2=str(app.pasties_box.cget("state")), p_voff=app.pasties_mm() or app.pasties_mm(app.aside)
            ),
            None,
        ),
        (lambda: app.room_on.set(False), None),
        (
            lambda: seen.update(
                off2=str(app.room_box.cget("state")), voff=app.room_mm()
            ),
            None,
        ),
    ]

    def step(i):
        if i < len(steps):
            steps[i][0]()
            root.after(350, step, i + 1)  # poll() runs every 100 ms in between
        else:
            app.s.clear()
            app.s.update(saved)
            app.save = lambda: None  # closing must not keep the test's values
            core.save_settings(saved)
            root.destroy()

    root.after(400, step, 0)
    root.mainloop()
    del root
    gc.collect()
    want = dict(
        off="disabled",
        v0=0.0,
        on="readonly",
        n=17,
        v2=2.0,
        vbad=0.0,
        vhigh=6.0,
        vneg=-1.5,
        s_on=True,
        s_v=-1.5,
        off2="disabled",
        voff=0.0,
        p_off="disabled",
        p0=0,
        p_on="readonly",
        p_n=61,
        p10=10,
        p_bad=0,
        p_low=-30,
        ps_on=True,
        ps_v=-7,
        p_side=(-4, "readonly", 61),
        ps_side=-4,
        p_off2="disabled",
        p_voff=0,
    )
    for k, v in want.items():
        if seen.get(k) != v:
            bad.append("%s: %r, expected %r" % (k, seen.get(k), v))
    log(
        "  room at the chest / move pasties controls: %s"
        % ("OK" if not bad else "; ".join(bad))
    )
    return bad


def main(files=(), close_after_ms=None):
    try:  # sharp text on high-DPI screens
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    s = core.load_settings()
    App(
        root,
        [os.path.abspath(f) for f in files if os.path.exists(f)],
        lang=s.get("lang") or windows_lang(),
    )
    if close_after_ms:  # used by the self-test to prove the window starts
        root.after(close_after_ms, root.destroy)
    root.mainloop()
    del root
    import gc

    gc.collect()  # free Tk objects here on the main thread, not later in a worker thread
