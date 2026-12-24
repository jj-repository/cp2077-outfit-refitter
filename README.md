# Outfit Refitter for Cyberpunk 2077

Make clothing mods fit the body mod you use, yourself, in a few clicks.

It supports the normal (vanilla) body and these body mods for female V: **Hyst Angel**, **EVE**, **EBB** and **EBBP** (each EBB
also with **RB**), **Siren** (also with Cinch), **RB**, **VTK Vanilla HD Small Breasts** and **Big Breasts**, **Flat Chest**, **SLIM THIN**,
**Solo Body 2.0**, **Solo Ultimate**, **LUSH**, **ELEGY** and **VTK Ishtar**. In every direction: vanilla → body mod, body mod → vanilla, and one body
mod → another.

## Quick start

1. Download **OutfitRefitter.zip** from the [Releases page](https://github.com/jj-repository/cp2077-outfit-refitter/releases).
2. Unzip it anywhere, for example on your Desktop. **Unzip first**: started from inside the zip, it can't find
   its own files.
3. Double-click **OutfitRefitter.exe** in the `OutfitRefitter` folder.

- **Windows SmartScreen** may say "Windows protected your PC", because the tool is new and not signed.
  Click **More info**, then **Run anyway**. Windows 11's **Smart App Control**, when it is on, blocks unsigned
  programs completely; then the tool can't run on that PC.
- If the tool says the **.NET 10 Runtime** is missing, install Microsoft's free
  [.NET 10 Runtime](https://dotnet.microsoft.com/download/dotnet/10.0) and start the tool again.
  WolvenKit needs it (the 64-bit / x64 one; the WolvenKit app itself brings its own .NET, so it starting fine
  doesn't mean .NET 10 is installed). Since 1.7 the tool also finds an installed .NET 10 that WolvenKit misses
  because of a leftover `DOTNET_ROOT` setting, and otherwise lists which .NET versions it found.
- Tell the tool which body the outfit is made for (**Outfit made for**, usually *Vanilla*). It fills this in from the
  outfit's name when the name says a supported body.

WolvenKit (GPL-3.0) is downloaded from its official GitHub release on first run. It is not included in the download.

This repo contains only the tool. It contains **no body files, no clothing and no game files**.
Everything it needs is read from your own game and your own downloaded mods.

---

## What problem does this solve?

Body mods like Angel or EVE change the shape of V's body. Clothing has to be made for that exact
shape, or it doesn't fit: skin pokes through the shirt, or the clothes float around the body.

Most clothing mods are made for the normal (vanilla) body. Making a version for another body is
called a **refit**, and it is real work for the clothing author. There are many popular body mods,
so authors get asked again and again: "Can you make an Angel version? An EVE version? ..."
Many outfits never get one.

## What does this tool do?

You give it a clothing mod and say which body it is made for. It gives you back a small extra file that
reshapes that clothing to your body. That file goes into your game next to the original
outfit. If you let it, the tool puts both into your game for you. That's it.

- Most outfits are made for the normal body: refit them to your body mod.
- An outfit made only for one of the supported bodies can be refit to the normal body (if you play without a body mod)
  or to any other supported body.
- The original outfit is not changed. Delete the extra file and everything is back to normal.
- It works on the download as it comes: a zip, 7z or rar (also a zip inside a zip), an unpacked folder, or a single
  .archive file.
- If a download has several versions (for example "Vanilla", "Angel", "EBB" folders), it uses the one for the body
  you picked under **Outfit made for**, else the vanilla one.

It is automatic, so it is not as perfect as a refit made by hand. Most outfits look right; some
need a hand-made refit. Always look at the result in game.

## What you need

- Cyberpunk 2077 (Steam, GOG, Epic or the Xbox app) on Windows.
- The body mod you use, installed normally: one of the supported bodies (list above, links under Credits). Nothing, if you
  refit to the normal body.
- For an outfit made for a body you don't have installed (for example an Angel outfit while you use EVE): that
  body mod's download (zip / 7z / rar) or its `.archive`. The tool only reads the body shape from it; it installs nothing.
- [ArchiveXL](https://www.nexusmods.com/cyberpunk2077/mods/4198), which most clothing mods already need.
- An internet connection the first time (the tool downloads WolvenKit, see below).
- Microsoft's free [.NET 10 Runtime](https://dotnet.microsoft.com/download/dotnet/10.0). WolvenKit
  needs it. If it is missing, the tool tells you.

## How to use it

1. Install your body mod as usual. The clothing mod too, or let the tool install it (step 5).
2. Unzip Outfit Refitter anywhere (for example on your Desktop) and start **OutfitRefitter.exe**.
3. Check the top of the window:
   - **Game folder** is found automatically. If not, click **Change...** and pick your Cyberpunk 2077 folder.
   - **Outfit made for**: the body the outfit was made for. Leave it on *Vanilla (normal body)* for normal outfits.
     When you add an outfit whose name says a supported body (`ANGEL`, `EVE`, `EBB` ...), the tool sets it for you (the log says so);
     change it if that's wrong. A body the tool can't refit from is shown in red in the list. It counts for the outfits selected in the list, or for all when none is selected.
     If the outfit's body mod is not installed in your game, click **Body file...** next
     to it and pick that body mod's download (zip / 7z / rar) or its `.archive`. It is read once and kept as a body
     shape; nothing is installed.
   - **Your body mod**: the body you use, or *Vanilla (normal body)* if you play without a body mod.
     It should say "found: ...". If it doesn't, the body mod is not installed in the game; install it, or click
     **Body file...** and pick its download or `.archive`.
   - **Output folder** is where the refits are saved. Click **Change...** to pick another folder. If you pick the
     game's own mod folder, refits are installed there like with **Install**, and a copy is kept in
     `Documents\Outfit Refitter`.
4. Drag the clothing mod's download (zip / 7z / rar / folder / .archive) into the window,
   or click **Add outfit...**. You can add several at once, also for different bodies: the list
   shows for each one which body it is made for. If that's wrong, click the outfit in the list and change
   **Outfit made for** at the top.
5. Tick **Install into the game when done** if you want the tool to copy the result into your game.
   It also checks whether the original outfit is in your game. If it is not, the tool installs it too,
   from the same download. An original that is already installed is left as it is.
   The tick is off at first, so nothing goes into your game unless you ask for it.
   On a small screen the options below are behind the button **More options...**.
   - **Replace the outfit's own version** (off at first): some outfit downloads already contain a ready-made version
     for the body you picked under *Your body mod* (for example an Angel version made by the outfit's author). The
     tool leaves that version alone, unless you tick this box; then it refits those parts too and its refit is used
     instead of the author's version. Uninstall the refit to get it back.
   - **Make clothes move with the body** (on by default since 1.9): tight clothes then follow the body exactly when V moves,
     also with rig or breast physics mods. Loose parts like a hanging skirt, and rigid parts like a knife or a bag,
     keep their own movement.
   - **Also pack each refit into its own zip** (off at first): for Vortex or Mod Organizer 2. The zip
     (`archive\pc\mod\<refit>.archive` inside) is saved next to the refit in the output folder; add it to your mod
     manager like any other mod to turn the refit on and off there. Leave **Install** unticked then.
   - **Put all refits into one .archive** (off at first): all outfits in the list go into one refit file (plus one `.xl` when
     it needs one) instead of one file each. **Uninstall...** and **Refit again...** then treat it as one. If two outfits
     replace the same game file, the one higher in the list is used and the log names both. The file holds the clothing
     authors' meshes: keep it for your own game and don't share it without their permission.
6. Click **Refit**.
   - The **first time** it downloads WolvenKit (about 45 MB) and reads the body shapes from your game.
     This takes a few minutes and only happens once.
   - After that, each outfit usually takes from a few seconds to a few minutes. Big outfits with many pieces can take 10 minutes or more.
   - At the end the log has one line per outfit: done, partly done (and what is missing), or failed (and why).
7. Start the game and look at the outfit.

The results are saved in `Documents\Outfit Refitter` (or the folder you picked). Click **Open output folder** to see them.
They are named after the body they fit, like `AngelRefit_<outfit>.archive`, `!!!EveRefit_<outfit>.archive` or
`!!!VanillaRefit_<outfit>.archive`. Some refits come with an `.xl` file of the same name: keep the two together
(the `.xl` gives the new meshes the outfit's materials; without it the game crashes when the item is put on).

If you did not let the tool install them: copy the files into `<game folder>\archive\pc\mod`.
The original outfit must be in your game as well. If it is missing, the log says so.

## Refit again after an update

Your body mod or this tool got an update, or you changed your body? Click **Refit again...** under the outfit list.
It shows the refits the tool put into your game. The ones you pick are made again for **Your body mod**, each with the
options it had (chest shape, room, pasties, "made for"). The old refit stays in the game until the new one is ready.
The tool reads the outfit's download again, so keep it where it was. The list says which refits can't be made again:
the download is gone, or the refit was made before the tool could do this (add the download and refit it once).
Refits you only saved to the output folder are not listed.

## The game's own clothes

Click **Game clothes...** under the outfit list to refit clothes the game itself has: netrunner suits, tank tops,
trousers, coats, shoes, also those of patch 2.5. Pick your body mod first. The list shows each garment with the items
in the game that use it. Search for an item's name, pick what you wear and click **Refit selected**. All of it becomes one refit
file, which **Uninstall...** and **Refit again...** treat like any other.

- Clothes you wear over each other, for example the netrunner suit under a tank top and a coat: refit just those together, at
  most one bodysuit, top, jacket and trousers. The tool then keeps them apart, so the lower one doesn't poke through.
- Clothes that a mod in your game already replaces, for example your body mod's own pack, stay with that mod and are not
  in the list. Untick **Only clothes no installed mod already replaces** to see them and refit them too.
- Grey lines can't be refit: other people in the game wear the same clothes, and theirs would change with V's.
- Only for female V.

## Removing refits

Click **Uninstall...**. The list shows everything the tool put into your game:
**Refit** (the reshaped file) and **Original outfit** (outfits it installed because they were missing).
Select what you want to remove and click **Remove selected**.
The tool only removes files it installed itself, and only while they are unchanged: a file that changed since
(for example the same mod installed again with a mod manager) is kept, and the log says so.
When you refit an outfit again (for example for the other body), the new refit replaces the tool's older refit of
that outfit in the game, so the old one can't win over it. (Only **Refit again...** keeps a complete old refit when the new
one could not be made completely; the log says so.) That works for a new version of the outfit too, and for
refits made with an older version of this tool. Outfits downloaded from Nexus have their mod's number in the refit's
name (`AngelRefit_Main_File_1234.archive`), so two mods that both call their file "Main File" don't replace each other.
Two versions of one outfit in the same list: only the newest is refit. Two different files of one mod page that have the
same name are two outfits.

Should the list of installed files ever get damaged, the tool keeps it as `installed_<date>.bad` in its data folder and
tells you. The files it named stay in your game; remove them by hand from `archive\pc\mod`.

## Having a problem?

Click **Report Issues** and send the file it makes to the mod author: open a
[new issue](https://github.com/jj-repository/cp2077-outfit-refitter/issues) and attach the file, or upload it to
pastebin.com and post the link in the comments on the Nexus page.
It is a plain text file, saved in your output folder; the tool opens that folder for you.
It lists what you did in the tool, the log, any errors, your settings, and what the tool finds in your game folder
(game, ArchiveXL, TweakXL, Codeware, RED4ext, body mods, rig / breast physics mods, the outfits' files, the refits),
and things on your PC that can get in the way: Windows version and language, free space, whether the tool can write
to its folders, your antivirus' name, Smart App Control, 7-Zip, whether WolvenKit starts, .NET, the game's store,
Vortex / Mod Organizer 2.
It contains no file contents; your Windows user name is replaced and your PC's name is not in it. You can open it
first to see what's inside.

### Common problems

- **Game folder not found**: click **Change...** and pick the `Cyberpunk 2077` folder (Xbox app:
  `XboxGames\Cyberpunk 2077\Content`). A folder one level off (`bin\x64`, or the Xbox app's outer folder) is
  corrected by itself.
- **"Windows did not let the tool use ..."**: close the game and anything that might have the file open (a mod
  manager, an archive tool), then try again. A game in a protected folder (Program Files): untick Install and copy
  the refit yourself. If installing or uninstalling fails, nothing in the game was changed: the old refit is still
  there as it was, and a new one is in the output folder.
- **"WolvenKit does not start"**: usually an antivirus. The tool downloads WolvenKit again once by itself; if that
  doesn't help, allow the folder named in the message.
- **.7z / .rar**: Windows 11 opens them itself (the tool uses Windows' own `tar`); 7-Zip is used when it is
  installed. Otherwise install 7-Zip, or unpack the download and add the folder.
- **Mod Organizer 2**: its mods are not in the game folder, so the tool can't see your body mod there: pick it with
  **Body file...**.

## Good to know

- **Pick the right "Outfit made for".** If an outfit made for Angel is refit as if it were made for the normal
  body, it is reshaped twice and won't fit. When the outfit's name says another body than the one you picked, the
  log warns you (the refit still runs, in case the name is wrong). Outfits for bodies that
  are not in the list can't be used as the source yet; use their vanilla version.
- **Refitting from a body mod** works best when the outfit was really made on that body. Each direction is a
  single step (for example Angel → EVE goes straight from one body shape to the other, not over vanilla).
- **The refit needs the original outfit.** It only reshapes the original, so both must be in the game.
  With Install ticked, the tool looks for the original's `.archive` file(s) anywhere in `archive\pc\mod`
  (also in subfolders, where Vortex or MO2 may put them). If they are missing, it installs the original from
  your download: files that are already in an `archive\pc\mod`, `r6`, `red4ext` or `bin` folder keep that
  place, a loose `.archive` / `.xl` goes to `archive\pc\mod`. It never replaces a different file that is
  already there; the log says so instead. Without Install, the tool only tells you when the original is missing.
- **Some parts are skipped on purpose**, and the log says why: glasses, hats and other things that don't
  touch the body, male meshes, versions for other bodies (EBB, RB, ...), and parts the mod already ships
  a version for your body of (unless **Replace the outfit's own version** is ticked).
- **Old outfits work too** (since 1.3): many outfits from before game 2.0 were packed without file names.
  The tool finds the names again from the outfit's other files and refits them like any other outfit. If it
  gives you a version made for another body (EBB, RB, ...), the log warns you; get the vanilla one if there is one.
  Since 1.4, meshes in an old file format that WolvenKit can't read are read and refit by the tool itself
  (the log says "read with the tool's own reader").
- **Some parts can't be refit**: a few meshes neither WolvenKit nor the tool's own reader can read, meshes
  WolvenKit can't write, and clothing in old outfits that no other file points to. The tool skips those parts, tells you, and refits the rest.
- **Safety check**: before writing a file, the tool checks every mesh in it. If anything is broken, it
  writes nothing and tells you, instead of giving you a file that could crash the game.
- **Files starting with `!!!`** replace the outfit's meshes. They load before most mods. If another mod
  also replaces the same clothing, whichever loads first wins.
- **Re-run after updates**: if your body mod gets updated, use **Refit again...**; if the clothing mod gets updated, refit its new download.
- **Known issue: tops under jackets.** A refit top worn under a jacket can poke through the jacket in small spots. The top alone is fine.
- **Gloves and tight hands** can look a little puffy, because the tool pushes clothing slightly out of the skin.
- **Layered outfits** (since 1.6): when an outfit has several layers, for example a top, a shirt over it and a
  jacket, the tool keeps each layer 1 mm above the ones under it, so inner layers don't poke through. It reads the
  order from the outfit's own files (ArchiveXL outfit slots like TorsoUnder / TorsoMiddle / TorsoOuter in its
  `r6\tweaks` file). Add the whole download (or the `.archive` from your game folder), not a loose `.archive`
  without its tweak file, so the tool can find them. Outfits without that information are refit as before.
- **Chest size**: Hyst tells you to set V's chest size (*Breast*) to *Big* for Angel and EVE. With *Big* the game shows
  the bare chest shape under clothes too, together with the normal one. Refits fit both and leave a little more room
  under the breasts, so nothing pokes through, also when V moves. With another chest size tops can sit a little looser
  under the breasts.
- **Chest shape add-ons**: some outfits switch Angel's or EVE's chest to its *natural* or *squish* shape while they are
  worn. The tool sees that and fits those outfits to that shape (the log says so).
- **Chest shape** (per outfit, like *Outfit made for*; command line `--chest-shape natural|normal`): *Automatic* is
  what the outfit asks for. *Natural chest* refits tops to your body's natural (uncovered) chest and makes the game show
  it while they are worn. *Normal chest* gives a top made for the natural or squished chest your body's normal chest.
  For bodies with a second chest shape: Angel, EVE and the EBB bodies. To change only the chest of an outfit that
  already fits your body, set *Outfit made for* to your body.
- **Refits made before 1.9.1** can poke through at the lower breast on Angel / EVE with chest size *Big*. Refit those
  outfits again; the new refit replaces the old one.
- **Colour versions**: if a download has several colours of the same clothes, the tool asks which one you wear
  and refits that one; the one in your game is already picked (otherwise the first one). The game only shows one of them
  at a time anyway. The command line never asks: it takes the picked-by-itself one and says so.
- **Another mod wins**: when a mod in your game replaces the same clothes and is loaded before the refit, the game shows
  that mod and not the refit. The log names it and says what to do. The game loads `archive\pc\mod` by file name (symbols,
  digits, capitals, small letters), or in the order of `modlist.txt` when that file is there.
- **Cloth physics**: parts with cloth physics (some skirts, coats) are left unchanged, because changing them can crash
  the game. They may clip a little on another body.
- **Layered outfits**: when something is worn over a piece, the game squashes that piece toward the body. The tool fits
  that squashed shape to your body too.
- **Rig mods that change the breast area** (for example "All the Rigs") and breast physics mods: Hyst says they make
  some clothes clip with these bodies, mostly when V moves. The tool finds such mods in your game and says so in the
  log; keep **Make clothes move with the body** ticked so tight clothes follow those movements.

## Translations

The window, its tips and the Help come in English, Deutsch, Français, Español, Português (Brasil), Polski, Русский, 简体中文, 日本語 and Italiano. The tool starts in your Windows language; pick another one with the list at the top right of the window. The log of a refit stays in English, so support reports stay readable.

To add or improve a language, copy `lang/en.json` to `lang/<code>.json` (for example `nl.json`), set `"_language"` to the language's own name and translate every value; keep the keys, and keep each `%s` / `%d`. `"@help"` is the whole Help text. Put the file into the tool's `lang` folder (in the Windows version: `_internal\lang`), restart, pick it. Texts you leave out stay English. Send the file as a GitHub issue or pull request.

## Please respect the authors

- **Refits are for your own game.** Please do **not** upload refits of other people's outfits
  without the outfit author's permission. The outfit belongs to its author, also when it's refit.
- The body shapes are read from **your own** copy of the body mod. The tool contains nothing of the body
  mods and never uploads anything.

## Credits

- **Hyst** (and xBaebsae) for the Angel, EVE, EBB, EBBP and RB body mods, **Menace** for Siren, and **xBaebsae** for the VTK
  base they build on. This tool only works because of their bodies.
  Thanks to Hyst for the permission to support Angel and EVE.
  Body mod pages: [Angel](https://www.nexusmods.com/cyberpunk2077/mods/14896),
  [EVE](https://www.nexusmods.com/cyberpunk2077/mods/29810),
  [EBB](https://www.nexusmods.com/cyberpunk2077/mods/4654) (also with RB),
  [EBBP](https://www.nexusmods.com/cyberpunk2077/mods/9083) (also with RB),
  [Siren](https://www.nexusmods.com/cyberpunk2077/mods/26927),
  [RB](https://www.nexusmods.com/cyberpunk2077/mods/4420),
  [VTK Small / Big Breasts](https://www.nexusmods.com/cyberpunk2077/mods/7482) by xBaebsae,
  [Flat Chest](https://www.nexusmods.com/cyberpunk2077/mods/6883) by Na and Wash,
  [SLIM THIN](https://www.nexusmods.com/cyberpunk2077/mods/33451) by mizzydizzy,
  [Solo Body 2.0](https://www.nexusmods.com/cyberpunk2077/mods/15869) by Zosoab70 and AllKnowingLion,
  [Solo Ultimate](https://www.nexusmods.com/cyberpunk2077/mods/6944) by Zosoab70,
  [LUSH](https://www.nexusmods.com/cyberpunk2077/mods/4901) by AllKnowingLion,
  [ELEGY](https://www.nexusmods.com/cyberpunk2077/mods/19821) by IWBLTATT,
  [VTK Ishtar](https://www.nexusmods.com/cyberpunk2077/mods/24846) by DISCO,
  [VTK Vanilla HD](https://www.nexusmods.com/cyberpunk2077/mods/7054),
  [refit resources](https://www.nexusmods.com/cyberpunk2077/mods/17544).
- **The WolvenKit team** for [WolvenKit](https://github.com/WolvenKit/WolvenKit) (GPL-3.0), which does all
  the reading and writing of game files. It is downloaded from its official GitHub release, not included here.
- **psiberx** for ArchiveXL.

This tool is a fan project. It is **not affiliated with** or endorsed by CD PROJEKT RED, Hyst, xBaebsae,
the WolvenKit team or Nexus Mods.

---

## Technical details

### How a refit is made

1. WolvenKit unpacks the outfit's `.archive`.
2. The tool reads the outfit's `.ent` / `.app` files to find ArchiveXL *dynamic* meshes
   (`*..._{body}.mesh`).
3. Every mesh is exported to glTF. Meshes with fewer than 20 vertices within 3 cm of the source or target body
   (glasses, hats, props) are left alone. The source body is what the user picks under **Outfit made for**
   (default vanilla, pre-filled from the outfit's file name: `ANGEL`, `EVE`, `Vanilla`, or this tool's own
   `<Body>Refit_` names). It is not guessed from the geometry: Angel and EVE are too close to vanilla for a
   distance test to tell reliably which body a mesh was made for. In a download with several versions, the
   version for the source body is used (folders/files named after it), else the vanilla one. When the chosen
   files' names say another body than the source, the log warns (never blocks).
4. Each vertex is moved by the difference between the source body and the target body: every source body vertex
   gets the offset to the nearest vertex of the target body, smoothed over its neighbours, and each
   clothing vertex moves by the inverse-distance-weighted offset of its 8 nearest source body vertices.
   Vertices that end up inside the target body are pushed out to 4 mm above the skin: first along the nearest
   body vertex's normal, then (1.7) vertices within 1 cm of the skin are checked against the exact surface
   (closest point on the body's triangles) and lifted to 4 mm where they are lower than 2 mm. The vertex normal
   alone left up to 2.6 mm inside on EVE's crotch and on tights' soles; hidden parts deeper than 1.5 cm inside
   the body (an outfit's own) are left alone.
   Only positions change: UVs, skin weights, normals and morph targets stay the same.
   Every pair is one direct step (Angel → EVE does not go over vanilla, which would add the error and the
   push-out twice).
   - **Garment layers** (1.6): the outfit's TweakXL records (`r6\tweaks\*.yaml` of the download, or of the game
     folder for an installed `.archive`) give each item its ArchiveXL / Equipment-EX outfit slot (`placementSlots`,
     else the slot Equipment-EX gives its base item: inner chest → TorsoInner, outer chest → TorsoOuter, legs →
     LegsMiddle). Item → meshes: `entityName` → the ArchiveXL factory `.csv` → `.ent` → every `.ent` / `.app` it
     refers to → meshes (`{gender}` = `w`, `{body}` = the source body). Layer order = Equipment-EX's
     `garmentOffset`. Torso slots are layered among themselves, legs among themselves (a top can be tucked in or
     worn over the trousers, so inner / middle tops vs legs are left alone), Body slots with both, and outer torso
     garments (TorsoOuter / TorsoAux: coats, jackets) over every legs garment (2.1.1: the Pt28 skirt came through the
     coat's back on EBB + RB, the skirt following the bigger butt further out than the coat's loose hem). Items that
     share one `.app` get only the meshes of the appearance their `.ent` names (2.1.1: before, the shared `.app` gave
     every item every mesh, so no mesh had a slot and nothing was layered). Garments are refit inner first;
     each outer vertex is lifted along the target body's normal to 1 mm above the highest inner-layer vertex over
     the same skin spot (at least 3 inner vertices whose foot point on the skin is within 6 mm; up to 4 passes; same
     LOD). Meshes without a known slot, or claimed by items with different slots (one `.app` shared by several
     items), are not layered. Works the same for static and `{body}` outfits and for the own mesh reader
     (old-format meshes; LOD from each render chunk's `lodMask`).
   - **Chest size** (checked for 1.6). Target: the body mesh as it is = V's clothed chest, with every chest size
     setting; same as 1.0-1.5. Evidence (2026-11, from files; not checked in game): hand-made Angel garments clear
     the full mesh as it is and not the morphed chest. Over 309,000 chest-band vertices of Peachu's ANGEL tops, the
     JoyToy minidress and xBaebsae's (Angel co-author) vanilla-clothing refits, 2.1 % are deeper than 1 mm inside the
     full mesh (Peachu's nine current tops: 0.0 % each), 4.3 % inside full + the character creator's `breast_big`
     morph, 6.2 % inside full + 2 x it; Hyst's own Angel garments: 0.0 % vs 2.0-6.3 %. Their authors use Hyst's
     recommended chest size *Big*, so with *Big* the clothed chest is the full mesh; with *Default* (morph weight 0)
     the nude chest is the full mesh, and morph weights can't go below 0, so the clothed chest is the full mesh too
     (full minus the Big morph, tried as a 'Default' target, folds the under-bust crease: 62 inverted triangles).
     *Big* only changes V nude (full + Big has the same chest as Angel's `femv_boobs_natural` mesh), which is the
     "toggleable chest" Hyst asks for *Big* for. Angel's body mesh has a `GarmentSupport` shape key equal to
     `breast_big` (max difference 0.04 mm); vanilla's points the other way (about minus `breast_big` on the chest).
     Angel's other chest meshes (`femv_boobs_squish` / `femv_boobs_natural`) replace the chest only under garments
     that carry the visual tags `hyst_boobs_*` (`ANGEL.xl`), which vanilla clothing doesn't. EVE: no GarmentSupport
     shape key, `breast_big` at most 6.8 mm (median 1.1 mm).
   - **Clothes move with the body** (1.7, option): V's skin moves by its bone weights; rig and breast physics mods
     move the chest bones (`l/r_chest_front_*_JNT`, driven by `woman_base_breasts.rig`). Clothing that isn't
     weighted to them stays behind and the skin pokes through. With the option, every clothing vertex within 4 cm
     of the target body gets the body's weights at the closest point of its skin (triangle-exact, barycentric over
     the 3 corners' 8 influences): fully within 1.5 cm, blended with its own weights out to 4 cm; the 8 strongest
     influences are kept and normalized. A body bone the garment's skin lacks falls back to its nearest parent the
     garment has. Rigid parts (every vertex led by one of at most 2 bones: knives, buckles, bags) keep theirs.
     Written through WolvenKit's glb import (checked: it writes changed JOINTS / WEIGHTS, bone list unchanged);
     meshes written without it (own reader, rebuilt big buffers) keep their weights and the log says so. Offline
     check (chest bones moved 2 cm, linear blend skinning): Maniekk Pt5 1,324 clothing vertices inside the moved body
     without the option, 0 with it; Peachu Mini Bra 66 -> 0.
   - **Rig / breast physics mods** (1.7): mods in `archive\pc\mod` (subfolders too) that replace one of V's body rigs
     (`woman_base.rig`, `woman_base_deformations.rig`, `woman_base_breasts.rig`, by hash) or hold breast / body physics
     files (by name inside the archive; an archive without a name list is judged by its file name). Listed in the log
     (Angel / EVE targets) and in the report.
5. WolvenKit imports the moved positions back into a copy of the original mesh.
6. WolvenKit 9.1.1 can write very big mesh buffers (over ~1.4 MB) in a way the game can't read.
   Those meshes are rebuilt directly (positions written into the original render buffer, compressed
   with the game's own Oodle library) and verified with a WolvenKit round trip. If that fails, the mesh is skipped.
7. A mesh WolvenKit can't read at all (seen with game 1.6-era meshes: WolvenKit 9.1.1 and 10.0 beta fail
   on their material list) is read by the tool itself: it parses only the CR2W tables, the bounding box
   and the render blob header (quantization, per-chunk vertex counts, offsets and strides), skips every
   other property by its stored size, and decodes the positions straight from the render buffer. The
   moved positions are written back into the same buffer (same size and layout), compressed with the
   game's Oodle library. Before writing, the unchanged positions must give back the same content byte for
   byte; the result may differ from the source only in position bytes and the patched quantization /
   bounding-box floats. WolvenKit is not used for that mesh's import.
8. WolvenKit packs the archive. The final check decodes every buffer of every mesh with the game's
   Oodle library, compares zero-filled tails against the source mesh, and checks the archive index
   checksum (a wrong one crashes the game at startup). Any problem = no file is written.
   The archive gets its final name only once it is complete (written as `.part`, then renamed; the same for files
   copied into the game, the install list and the settings).

Fit details (1.8):
- **Chest shape add-ons**: an appearance with the visual tag `hyst_boobs_natural` / `hyst_boobs_squish` (EVE also
  `hyst_boobs_nipple`) makes the body's `.xl` hide submeshes 0-2 of the full body and show `base\vtk\femv_boobs_*.mesh`
  instead. The tool extracts those meshes with the body (`bodies.json` `shapes`, `cages\<body>\shapes\<tag>`), reads
  the tags from the outfit's serialized `.app` (the appearance's own components and the mesh `.ent` files it names
  as parts) and uses "full body without submeshes 0-2 + add-on" as source and/or target for those meshes (only for a
  body that has that add-on). Measured: a garment refit to the normal Angel body had 153 vertices up to 13.2 mm
  inside the squish body (EVE: 15, 2.5 mm); refit to the add-on: 0. Checked on real tagged outfits (Kiki's Little
  Dove Top: natural; Hyst Halter Lace Up: squish).
- **Garment support**: the `GarmentSupport` morph target (the squashed shape shown while a higher layer is worn) is
  refit as well: new delta = refit(base + delta) - refit(base). WolvenKit's import writes it into the mesh (checked
  by re-export). Polly Dress: squashed shape 652 vertices up to 7.7 mm inside Angel before, 0 after. Meshes rebuilt
  by the tool itself (big buffers, own reader) keep the original delta.
- **Breast tips / nipples**: Angel and EVE show nipple meshes (`base\vtk\nipples\pwa_nipples_*`, moved by chest-size
  morph targets WolvenKit can't export) that stick out of the body shape, also under clothes; with clothing at the
  4 mm floor they poked through (reported with a screenshot). Hyst's own Angel vanilla refits sit 4.0-9.3 mm
  (typically 5-6 mm) over the breast tips, down to 1.6 mm elsewhere on the chest. So near the tips (the most forward
  chest point per side of the target shape, also for chest add-ons) the floor rises by `nipple_room` (3 mm,
  `bodies.json`), fading out over 3 cm: our refits of the same six vanilla tops now sit 4.4-6.0 mm there (before:
  4.0 everywhere). Coarse garments matter here too: a flat triangle over the curved tip dips ~1 mm below its corners.
- **Feet**: the body shape has flat feet; shoes for raised feet overlap them by design (Casual Pt.5 shoes: 5,086
  vertices up to 25 mm inside the vanilla body in the original). Below 35 cm, vertices that were inside the source
  body stay where the field puts them (a refit moves the feet 1-4 mm); before, 4,990 of them were pushed out.

Fit details (2.0; `fit2.py`, `refit.ENGINE = 2`, the 1.9 engine stays as
`ENGINE = 1`):
- **Body to body by UV** (`fit2.corr`): the bodies share their skin textures, so the same UV in the same body part is
  the same spot of the body. Every source body point goes to the target point with the same UV (located in the
  target's UV triangles; among triangles that share a UV the nearest in 3D). The nearest-3D mapping of 1.0-1.9 was up
  to 77 mm off on the chest (vanilla to Angel: the vanilla nipple landed 4 cm too high). Nearest-3D is only used where
  the UV layouts differ (vanilla's lower legs and feet, Angel's and EVE's extra geometry), blended over 2 cm.
- **Height-preserving** (`fit2.bind`, `carry`): a clothing vertex near the skin goes to the same spot of the target
  body at its own original height over the skin; the offset turns with the skin's normal. Stacked layers keep their
  order, second-skin items their 1 mm.
- **Mesh-aware** (`fit2.solve`): that carry is a constraint only where it is reliable (within 0.5-2 cm of the skin, one
  clear closest skin point, the height really kept on the target, no edge torn or reversed); the rest of the garment
  follows on its own connectivity (Laplacian of the displacement, coincident vertices welded per LOD, short edges
  stiffer). Triangles that turn over where a part is squeezed are ironed out (`unfold`).
- **Sliding** (`fit2.slide`): skin is not cloth. The skin of a bigger breast is stretched very unevenly against a
  smaller one's, and a garment locked to the same skin spots inherits that (Night Butterfly Dress: fishnet triangles
  x0.47 .. x2.35 in area, the author's own Angel version x1.05 .. x1.36). An as-rigid-as-possible solve lets every
  vertex slide along the skin on the plane of its own height, with a weak pull to its anatomical place (pasties stay
  on the nipple): x0.73 .. x1.81, unevenly stretched triangles 45 % -> 16 % (author's: 5 %), and the hand-made
  versions get closer (16 garments: 6.75 -> 6.08 mm).
- **Rigid parts** (`fit2.rigid_parts`): a connected part whose vertices all have the same skin weights moves by one
  best-fit rigid transform when it is small (under 6 cm) or when its soft fit is rigid anyway (within 2 mm: a knife,
  a bag); if it would still clip, it gets the soft fit. A bra hanging on one bone is soft (it ended 34-39 % inside
  Angel as a rigid part).
- **Squashed shape** (`fit2.squashed`): the GarmentSupport morph is made in the same fit as the rest shape: rest
  result + the author's squash turned as the skin under it turned, scaled with the garment's own stretch, shortened
  where it would fold more than the author's or go below the body as it shows crushed. Triangles turned between rest
  and squashed shape: Shoulder twist top 167 (original 352, 1.9 engine 783), Polly Dress 691 (1,567 / 1,913).
- **Layers**: an outer layer's lift over the inner layers is spread over its mesh (`refit.layer_push_mesh`). Its own
  stacked parts over one skin spot (shell, lining, hood) can rise by the same amount (`refit.stack_lift`, 2.1.1):
  that push is kept only when it turns fewer triangles + flips fewer stacked layers than the plain one (Pt28
  coat on EBB + RB: 110 -> 18 flips; the Pt5 jacket on Angel keeps the plain push, stack lift would turn 1152
  triangles instead of 223).
- **The body as the game shows it**: heights are measured over the source body as authored, visibility over the body
  as shown (crushed by its GarmentSupport key where the garment's cap paint is black). A vertex the game showed
  never gets a negative height on the target (floor 0.5-1 mm, `fit2.floors`); hidden parts stay hidden. The
  squashed (garment-support) shape is cleared against the target body with its key applied.
- **Chest** (`chest_role`, bodies.json `cap_red`): a garment worn next to the skin on the chest (outfit slot
  Under / Inner, or without a slot a median height under 12 mm) is fit to the normal chest alone. Outer layers
  and items of other slots clear both chest shapes. Tested in game (2026-11, Angel and EVE): under a chest item
  the game shows the normal chest; the same top with its cap painted red, with the author's black cap and without
  any garment support looked the same, so the author's garment-support paint is left as it is (`refit.PAINT_CAP =
  False`; with True the cap is painted red over the part of the body its GarmentSupport key moves, which
  WolvenKit's import writes: checked by re-export).
- **Clothes only the other V has** (`refit.posed`, `body_for_other`, `other_v`, `only_for`; not offered in the window yet,
  like the male bodies: command line `--from vanilla_male --body angel`). Male and female V share bones, submeshes and
  UVs, but the bones sit elsewhere (hips 7 cm, elbows 6 cm). A mesh stores where its bones were, so the game bends a male
  jacket into female V's build by its skin weights. The refit does the same first, with the garment and with the male body,
  then fits from that body to the target as usual, and writes the target's bones into the mesh. Target path: `{gender}`
  and `{body}` filled in for the target V; a path without `{gender}` is one file for both V. Left alone: pieces the outfit
  also has for the target V, and pieces that only appearances of the other V show (`&Male`, `&gender=m`). Checked against
  an outfit whose author made both: 25 → 8 mm (jacket), 35 → 4 mm (belt) mean distance to the author's female version.
- **Nipples** (`with_nipples`, bodies.json `nipples`): the surface to clear includes the base game's nipple patch,
  which the Hyst bodies leave at the vanilla chest's place (up to 2.6 mm out of Angel's upper breast). No radial
  `nipple_room`, no `underbreast_room`, no 4 mm floor in this engine.
- **Decals** (`core.ensure_decals`, `refit.decal_layer`, `fit2.ink_lift`, bodies.json `decals` / `decals_male`,
  per-body switch `decals`): V's five body tattoos and her scars (character creator) are thin shells over the skin,
  drawn as decals: the ink draws through a garment that comes closer to them than it was to the base game's (1.0 mm
  over the vanilla skin). Each is read once into the shape folder (`decals\`, `decals.txt` says own / game): the body
  mod's own (Hyst EBB: 0.5-3.5 mm over its legs, Angel up to 5 mm, Siren up to 3.7 mm at the lower belly), else the
  game's, which the game then shows on it (over Solo Ultimate up to 13 mm out, sunk into Elegy); as its
  `.morphtarget` (what V's .ent shows), else its `.mesh` (WolvenKit can't export the morph targets of Angel, EVE,
  Siren, Ishtar). Every visible vertex keeps its original gap over the base game's layer over the target's: up to
  `fit2.INK_GAP` (2 mm), at least `INK_MIN` (0.6 mm; below it on a gentle slope so stacked parts keep their order). The
  lift goes along the skin's normal and every vertex over the same skin spot rises as much (`INK_STACK`). Left out:
  the layer across a valley (crotch, butt cleft), layer parts more than `INK_FAR` (6 mm) off the skin (Ishtar ships
  the vanilla body's layer shape: 10-54 mm inside its torso, 20-56 mm out at the upper back and below the
  collarbones), lifts of more than
  `INK_MOVE` (4 mm, also the most any vertex rises in all), lifts that would turn a triangle over (`fit2.no_turn`,
  against its current or its original facing; damped by the same share for the whole stack: EBB's Kriostech crotch
  went to 5.5x stretch), and meshes with V's skin material (`refit.skin_mesh`: the fishnet stockings' thighs, which the tattoos
  go over). With the switch `decals` (Lush, Solo Ultimate, Songbird 2.0: their layers stand far out of the body and
  poke through clothes) only the valley rule applies. In game (2026-12-07) the Kriostech bodysuit showed the leg
  tattoos through it on EBB / Solo, the belly tattoo on Siren, and the fishnet stocking band showed them in jagged
  streaks on Angel / EVE.
- **Adjust room at the chest** (option, off by default; `fit2.chest_room`, `--chest-room`): -2.0 .. +6.0 mm in 0.5 mm
  steps. Every vertex over the chest zone (within 9 cm of a breast tip, fading out to 14 cm) moves that much further
  from (or closer to) the skin, all layers and the squashed shape alike; outside the zone nothing moves. Tighter stops
  at 0.2 mm over every shown chest shape. Unticked or 0.0 is exactly the normal fit.
- **Calm fit** (2.3, `fit2.drape`): carried at its own height over every skin point, a garment took over 50 - 90 % of the new
  skin's relief of 0.5 - 1.5 cm (abs, spine, shoulder blades, collarbones). Now its displacement is evened out over 76 mm of
  skin (`DRAPE_SIZE`; about half of that on breasts and buttocks, which it follows more closely), lifted as evenly where
  the skin would come closer than it was, then lowered again until it rests on the bumps. Everything over one spot moves
  alike, so stacked layers keep their order. The price: a little more room over dips.
- **Chest shape** (`refit_mod(chest=)`, `retag`): the target shape is picked with the same `shape_cage` as for tagged
  outfits: `natural` = the body's `uncovered` shape (EVE: `hyst_boobs_nipple`) for meshes over the chest (`on_chest`),
  `normal` = no add-on. The source shape stays what the outfit's tag says. The game picks the chest by the
  appearance's visual tag, so the refit also holds the outfit's `.app` / `.ent` with that tag added or removed; the file
  is read back and must match, else nothing is written. A mesh no appearance of the outfit shows (a replacer of a game
  item) can't get the tag: it is refit as with *Automatic*, with a warning. Only tops whose shape changes replace the
  outfit's own version for the body.
- **Move pasties up / down** (option, off by default; `fit2.chest_pieces`, `shift_pieces`, `--pasties-shift`): -30 ..
  +30 mm. Only for a mesh that as a whole lies over the chest and is under 12 cm per breast side (pasties, nipple
  covers, tape): the piece slides that far along the skin (the skin point under its centre walks up the surface in
  1 mm steps, the piece follows as a rigid body and every vertex gets its own height back). Tops and bras are never
  touched; the log names the moved pieces.
- **All refits in one .archive** (option, off by default; `refit.pack_refits`, `--one-archive`): every outfit is refit and
  checked as usual, then WolvenKit packs all their files once, and the `.xl` files are merged. Each mesh must be stored
  exactly as in the single refit, else nothing is written. The name says how many outfits are in it
  (`!!!AngelRefit_zz_3_outfits_<checksum>.archive`); the same outfits give the same name. It loads after the single
  refits, so an outfit of it that is refit alone later shows. The uninstall list keeps how each
  outfit was made, so *Refit again* makes the whole file again, and only when none of its outfits fails.
- **The game's own clothes** (`gameclothes.py`, `--game-clothes`): the list is read from the game itself, without WolvenKit,
  in one or two seconds. TweakDB names each clothing item and its look, the look's `.app` file names the meshes it needs
  (first person and shadow meshes too), the language file has the item's name. A choice of clothes is a small `.gameclothes` file in
  the data folder that goes through the same steps as a download, so installing, uninstalling and *Refit again* are the same.
  - Meshes that other people in the game wear too are never refit, their clothes would change with V's
    (`gameclothes.SHARED`, made by `dev/npc_scan.py`, which reads every file of the game). That keeps these out: the plain tank
    (`t1_011`), the open tank (`t1_012`), the casual T-shirt (`t1_079`), the slim Harford jacket (`t2_148`), cropped jeans
    (`l1_012`, only that version), leather trousers (`l1_063`), suit trousers (`l1_081`), some shoes (`s1_027`, `s1_056`, `s1_059`,
    `s1_063`, `s1_066`, `s1_088`, `s1_204`), the trauma gloves (`g1_012`) and the netrunner devices (`i1_122`).
  - What a mod in the game already replaces is left to that mod (`--covered` refits it too). A mod whose name says it's for
    another body doesn't count.
  - Layers: the kind of garment says what is worn over what (`t0` under `t1` under `t2`, `l1` over `t0`). When a choice has at most
    one of each, every upper piece clears the ones under it like in an outfit with ArchiveXL slots; with two tops in it each
    garment is refit for itself, because they are not worn together.
  - A garment is only ever in one refit: a newer one takes it out of the older one.
  - The far-away shapes that some looks name (`proxyMesh`) are not in the game's files, so there is nothing to refit.
  - Only female V's clothes for now.
- **Move pasties sideways** (the second value of the same option; `refit.shift_aside`, `--pasties-side`): the same pieces
  slide -30 .. +30 mm away from the body's middle, mirrored left / right, each as a rigid body at its own height; a second
  small fit then clears the shapes the game shows there. A piece that spans both breasts is left alone.
- **Normals and tangents** turn with the per-vertex rotation of the deformation (`fit2.rotations`).
- **Fit report** per mesh in the log (`fit2.report`): % inside the shown body, lowest / median clearance, worst edge
  stretch, triangles turned, layer flips, rigid parts.
- First-person arm pieces (`_fpp` meshes more than 15 mm off the body shape) are copied unchanged.
- Self-test: `fitcheck.py` (one check per fix on garments made from the body shapes) runs after each body shape.

Details (2.0):
- **New fit** (fit 2.0, see 'Fit details (2.0)' above) with a fit report per mesh in the log.
- **Two options**, both off by default: 'Adjust room at the chest' (-2.0 .. +6.0 mm) and 'Move pasties up / down'
  (-30 .. +30 mm).
- **The refit's `.xl` file**: new mesh paths get the outfit's ArchiveXL patches, a final check refuses a mesh that
  would crash the game, `.xl` / `.archive` pairs are installed, zipped and uninstalled together, an incomplete
  refit is reported as such (see 'Output' below). PyYAML is a new dependency (bundled in the Windows version).

Details (1.9.2):
- **Zip per refit** (`make_zip`, GUI box, CLI `--zip`): `run_batch` writes `<refit>.zip` next to the refit with the
  archive at `archive/pc/mod/` (written as `.part`, then renamed).
- **WolvenKit...**: `core.find_wk_cli` accepts the .exe, its folder, or a folder up to 3 levels above it; otherwise
  `WK_NOT_FOUND` names the console download. Same check in the GUI and in `ensure_wolvenkit`.
- WolvenKit **10.0.0-beta.1** (`--wolvenkit <folder>`): the full self-test passes (source and exe); its
  `appsettings.json` keys match ours. 9.1.1 stays the downloaded, checksum-pinned version.

Fit details (1.9.1):
- **Both chest shapes**: full body + the character creator's *Big* chest morph (`t0_000_pwa_base__full.morphtarget`,
  `breast_big`) is identical (0.0 mm) to Angel's `femv_boobs_natural` and EVE's `femv_boobs_nipple` mesh
  (`bodies.json` `uncovered`). In game (Angel, chest size *Big*, 2026-11-24) tops poked through at the lower breast
  with a fit to the full mesh (the 1.6 note below was wrong), and at the front with a fit to the natural chest alone
  (1.9's 'Worn without a top'): both show. Every untagged mesh now clears both (`move(..., also=uncovered)`); tagged
  meshes (squish / natural) fit their shape only. Ruled out in game: Equipment-EX and its 8 dependent mods off,
  breast physics mods off.
- **Under-breast room** (`bodies.json` `underbreast_room`, 4 mm): with both shapes cleared, small holes remained under
  the breasts that moved with the inventory animations (bigger without the copied movement); every rest shape and the
  garment-support shape were 0 inside. The floor rises by 4 mm from the tip to 7 cm below it, 4 cm sideways (fading
  over 2-3 cm): clean in game.
- 'Worn without a top' (1.9) is removed: every refit now gets that fit.

Fit details (1.9):
- **Make clothes move with the body** is on by default (new settings key, so the old saved default doesn't stick).
- Which outfit a refit belongs to (`core.nexus_parts`, `core.outfit_id`): the file's own name + the Nexus mod id, for
  both name styles (`Name-<id>-<version>-<time>` and `Name <id> <version> <date>Z <code>`) and a browser's ` (1)`. The
  version is left out, so an updated outfit replaces its old refit. Without both mod ids the refits must also replace a
  same game file.
- Archives of one download that share mesh paths are alternatives (colour / FOMOD options): one is refit, the one
  picked in the window, else the installed one, else the first by name (archives load by name; the first loaded wins).
  `core.find_versions` looks for them before the refit starts; a download with only one `.archive` isn't unpacked for it.
- Meshes that are the body itself (`bodies.json` `meshes` and chest shapes) are never refit, even when bundled.
- Meshes with `meshMeshParamCloth` (cloth physics) are copied unchanged: the wiki notes a changed cloth mesh crashes
  the game, even for a refit.
- REDmod installs (`mods\<name>\archives`) count as installed.

Robustness (1.8):
- A mesh that fails in the refit step (an exception, too little memory) is skipped and listed; the rest of the outfit
  is still refit. WolvenKit / 7-Zip calls time out after 30 minutes; after the window is closed, a running refit
  starts no new tool.
- A `{body}` family member that isn't worn on the body (far from both bodies) is **copied unchanged** to the target
  body's name, so that body gets its own file. (ArchiveXL falls back to the `_base_body` member, and for `{feet}` to
  `flat`, only when the substituted path does not exist: `s_fallbackAttrs` in ArchiveXL's
  `src/App/Extensions/Garment/Dynamic.cpp`. Paths with more tokens than `{body}`, like `..._{body}_{feet}.mesh`, get
  one refit per value the outfit ships for the source body: `_base_body_flat` -> `_angel_flat`, ...) First-person (`_fpp`) meshes are refit like any other: they sit on the body, and Hyst's
  own per-body first-person meshes are shaped to Angel / EVE (measured on two outfits: our refit is within 11.8 mm of
  Hyst's version for 95 % of points, unchanged it is 33.9 mm).
- Body-shape caches are cleared when a body is read again from a changed body file.
- Install: the tool's older refit of the same outfit is taken out when it would win (`!!!` prefix) or is the same body
  (1.8 shortens long outfit names with a checksum, so two downloads with the same first 60 characters can't collide).
  Uninstall removes a file only while its size and time still match what was installed, and waits for a running
  install (one lock for the install list, `installed.lock`, also between two open windows).
- The `.archive`, its `.xl`, the refit they replace and the uninstall list change together or not at all
  (`core.change_files`): new files are copied first, old ones renamed aside, and any error puts everything back.
- Plain messages for Windows file errors (access denied / file in use, disk full, path too long); an install that
  fails keeps the refit in the output folder. A WolvenKit that doesn't start (not a .NET problem) is downloaded
  again once.
- An `.archive` is only unpacked when every file name inside stays in its folder (`core.unbundle`, the one place that
  starts WolvenKit's unbundle); another one is refused with a message, the rest of the outfit is refit.
- `.7z` / `.rar` without 7-Zip: Windows' own `tar.exe` (libarchive); 7-Zip is also found through its registry entry.
- Game folder: the Xbox app's `XboxGames\Cyberpunk 2077\Content` is searched; a picked folder one level off is
  corrected.

Output (`<Body>` = the target: `Angel`, `Eve`, `Vanilla`):
- Dynamic meshes (`*_{body}.mesh`): the source body's member (`_base_body` for vanilla, `_angel`, `_eve`) is refit
  and written as a **new** file for the target body, which ArchiveXL picks automatically when that body is
  installed: `<path>_angel.mesh` / `<path>_eve.mesh`, or `<path>_base_body.mesh` for vanilla (ArchiveXL's name for
  "no body mod"). Archive: `<Body>Refit_<outfit>.archive`. A member the mod already has is left alone (most
  `{body}` outfits already ship `_base_body`, so refitting those to vanilla has nothing to do; the log says so),
  unless **Replace the outfit's own version** is ticked: then it is refit from the source member as well and the
  archive is named `!!!<Body>Refit_<outfit>.archive`, so it loads before the outfit.
- Static meshes (no `{body}` support in the mod) are replaced in place: `!!!<Body>Refit_<outfit>.archive`. For
  vanilla this is how an Angel-only or EVE-only outfit fits the normal body.
- ArchiveXL resource patches: many outfits keep the appearances and materials of all body versions in one small
  mesh that the outfit's `.xl` patches into a list of mesh paths (`resource: patch:`). ArchiveXL matches that list
  by exact path, so a refit at a new path gets nothing and a mesh without appearances crashes the game when worn.
  The tool reads the outfit's `.xl` files (next to the `.archive`) and writes `<refit>.xl` that adds each new path
  to the patches (and `fix`) of the mesh it was made from. The `.xl` is read the way ArchiveXL reads it (every value
  is text, a key written twice counts twice, scopes, both `link` forms). A patch counts only when its file can give
  appearances: it is looked up in the outfit and then in the game's archives; if it holds none the mesh is skipped,
  if it is nowhere (it comes with another mod the outfit needs) the mesh is refit and the log names the file.
  A new mesh without appearances whose patch is not known (the `.xl` was not next to a lone `.archive`, or it could
  not be read) is left out, and the log and the result say that the refit is incomplete and why.
  Only a real file counts as the outfit's own version for a body: a path the `.xl` merely links to another body's
  mesh (`resource: link:`, e.g. `..._angel.mesh` to `..._ebb.mesh`) is refit from the source body like a missing
  one; the real file then takes the link's place (ArchiveXL writes "Link ... is an existing resource" into its log
  and uses the file). The final check compares appearances, material lists and the material buffer of every refit
  mesh with its source and refuses an archive with an unpatched mesh without appearances.

### Body shapes, WolvenKit and the Oodle DLL

- Body shapes are exported when first needed from the user's own files into
  `%LOCALAPPDATA%\OutfitRefitter\cages\<body>\` (`van` for vanilla): the vanilla female body + arms from the base
  game, and the same three meshes from a body mod's `.archive`, either installed in `archive\pc\mod` or picked with
  **Body file...** (an `.archive`, or the body mod's download: zip / 7z / rar / folder; only its `.archive` files are
  extracted, into a temporary folder, and the one holding the three body meshes is used). They are re-read when the
  source file changes. Nothing is shipped, and a picked body file is never installed.
- WolvenKit.CLI **9.1.1** (`WolvenKit.Console-9.1.1.zip`) is downloaded from
  `github.com/WolvenKit/WolvenKit/releases`, checked against its SHA-256
  (`a14eae46931251635256e7b209cd4aa998ae5039a5fbd506fefaab671bf7f451`) and unpacked to
  `%LOCALAPPDATA%\OutfitRefitter\wolvenkit\`. Its `appsettings.json` is set to export meshes without
  materials and with all LODs. **WolvenKit...** in the window copies an existing WolvenKit install instead
  (since 1.9.2 also when you pick a folder up to 3 levels above `WolvenKit.CLI.exe`).
- The game's `oo2ext_7_win64.dll` is copied from `<game>\bin\x64` to `%LOCALAPPDATA%`, where WolvenKit
  9.1.1 looks for it. Without it, WolvenKit silently uses a fallback that breaks big buffers.
- Work runs at below-normal priority, so it can run while the game is open.

### Files

| File | What it does |
| --- | --- |
| `outfit_refitter.py` | Entry point: window, `--refit` command line, `--selftest` |
| `gui.py` | The window (Python's built-in tkinter) |
| `core.py` | Game detection, WolvenKit download, body shapes, unpacking downloads, install list |
| `refit.py` | The refit itself (incl. garment layers), the WolvenKit buffer repair, the own mesh reader (old meshes), the final safety check |
| `gameclothes.py` | The game's own clothes: the list, what other mods cover, their meshes |
| `rdar.py` | Reading `.archive` / CR2W files, the game's Oodle library, buffer checks |
| `bodies.json` | Supported bodies (source and target): names, ArchiveXL names, body file patterns, name hints |
| `support.py` | The session record and the support report |
| `selftest.py` | Headless test |
| `build_exe.bat` | Builds the Windows version |

### Running from source

```
python -m pip install numpy scipy pyyaml
python outfit_refitter.py                                   (window)
python outfit_refitter.py --refit "C:\Downloads\Some Outfit.zip" --body angel [--from vanilla] [--install]
python outfit_refitter.py --refit "Some Outfit-ANGEL.archive" --from angel --body eve --body-file eve="EVE BODY.zip"
python outfit_refitter.py --game-clothes --list --body eve
python outfit_refitter.py --game-clothes t0_005 "trench coat" --body eve [--covered] [--install]
```

`--body`: the body to refit to; `--from`: the body the outfit is made for (any key of `bodies.json`; default
`vanilla`); `--body-file TAG=FILE`: a body's `.archive` or download when it is not installed in the game;
`slimthin` (SLIM THIN, Nexus 33451: one entry for its VTK and its KS-UV download);
`rb` (Hyst RB "More Realistic Butt", Nexus 4420);
`small` (VTK Vanilla HD Small Breasts, Nexus 7482; set the character creator's breast size to small, and install the Small Bodytag, Nexus 19286);
`big` (VTK Vanilla HD Big Breasts, Nexus 7482; the same with big and the Big Bodytag);
`flat` (Flat Chest, Nexus 6883: one entry for its vanilla and its KS-UV download);
`freyja` (The Body Of Freyja, Nexus 10783; it has no body tag, so its refits replace the outfit's normal files) is not offered in the window yet;
`--game-clothes NAME ...`: clothes of the game itself, by a part of their name in `--list` or of an item's name in the
game (`--new`: only those of patch 2.5); `--replace-own`: also refit and replace the outfit's own version for that body; `--copy-moves`: clothes move with the body. Bodies with the switch `weights_differ` (Ishtar, ELEGY, Songbird, Lush, Freyja) always get it.

### Building the Windows version

```
build_exe.bat
```

This creates a local `.venv`, installs numpy 2.4.4, scipy 1.17.1 (the versions the self-test ran with), PyYAML and PyInstaller, and runs
`PyInstaller --onedir --windowed --name OutfitRefitter --version-file version_info.txt --add-data "bodies.json;." --add-data "lang;lang" --add-data "README.md;." --add-data "LICENSE;." --add-data "THIRD_PARTY_LICENSES.txt;." outfit_refitter.py`.
`THIRD_PARTY_LICENSES.txt` holds the licences of Python, numpy, scipy, PyYAML and what they bring; look at it again when their versions change.
The result is `dist\OutfitRefitter\` (zip that folder for release).

### Self-test

```
python outfit_refitter.py --selftest --home <empty folder> --out <folder>
       [--body-archive eve=<path to 05_Hyst_EVE_BODY.archive>]
       [--case angel=<outfit>=<a refit you trust.archive>[=exact]] [--case angel>vanilla=<Angel outfit>[=<reference>]] ...
       [--compare <a.archive>=<b.archive>] [--roundtrip angel=<vanilla outfit>[=<max mean mm>]]
       [--layers angel=<vanilla outfit>=<inner stem>,<stem>,<outer stem>] [--chest angel=<vanilla outfit>]
       [--replace-own angel=<outfit with its own Angel version>] [--motion angel=<vanilla outfit>]
       [--gui-source-own <outfit with its own Angel version>]
       [--chest-shape "vanilla>ebb:natural=<outfit>"] [--chest-shape "vanilla>ebb:normal=<outfit with a chest tag>"]
```

`--selftest --quick` runs only what needs no game, WolvenKit or body mod (about a minute). `--parts N` in front of the
options above cuts the whole test into parts that run in processes of their own, N at a time, and sums them up; started
again with the same `--out` it goes on with the parts that have no result yet. `--part NAME` runs one part again,
`--list-parts` shows them.

`--layers` refits a layered outfit and counts outer-layer vertices below an inner layer, in the 1.5 result
(recomputed) and in the output (must be 0); `--chest` refits an outfit and counts garment vertices inside the
body as the game shows it in clothes (must be 0); `--replace-own` checks that an outfit's own version is left alone
without the option and refit into a `!!!` archive with it; `--motion` moves the body's chest bones 2 cm and counts
clothing vertices inside the moved body without and with **Make clothes move with the body** (must be 0 with it);
`--chest-shape` refits with **Chest shape** and checks the `.app`'s tag and that tops clear the chest the game then shows;
`--gui-source-own` ticks **Replace the outfit's own version** in the real window. It also checks the rig / breast
physics mod detection and the rigid-part rule.

It checks the download-variant selection and the source-body logic (name guess, wrong-body warning, picking a
download's version, body file checks), detects the game, downloads and checks WolvenKit into `--home`
(a real first run), extracts the body shapes, refits each `--case` (`SRC>TGT`, source default vanilla), runs the
safety check, lists the output archive and, if a reference refit is given, prints the vertex distance per mesh
(`exact`: must be 0). `--compare a=b` prints the distance between two archives (information; with
`=<max mean mm>` at the end it is a check); `--roundtrip` refits vanilla → body →
vanilla and compares with the original. `--gui-source <folder> --gui-source-outfit <Angel outfit>
[--gui-source-body eve=<EVE download>]` tests **Outfit made for** in the real window (pre-fill, wrong source,
same body twice, missing source body, body from a download, **Body file...**, closing mid-refit). `--gui` also opens
the window for two seconds and tests the two chest options' controls (tick boxes, value lists, wrong input, saved
settings). `--gui-install <folder> --gui-install-outfit <outfit>=><expected file>;...` runs the
Install tests in the real window on a fake game folder it makes in `<folder>` (original missing, original already
there, Install unticked, Uninstall, closing the window mid-refit); the real game folder is only read.
`--support <folder> --support-outfit <outfit>` (three times) tests **Report Issues** in the real window on two
fake game folders (with and without ArchiveXL etc.), including a restart. `--own-reader <outfit>` checks the
own mesh reader on every mesh of an outfit: same positions as WolvenKit's export, byte-exact round trip, and a
displaced write that WolvenKit reads back as written. Exit code 0 = passed. In the windowed `.exe`, the text goes to
`%TEMP%\OutfitRefitter_console.log`.

### Adding a body

Add one entry to `bodies.json`; it then works as source and as target. Key: the tool's name for the body (also the
output name, `<Key>Refit_`); `name`: shown in the window; `xl`: the ArchiveXL body name (`{body}` →
`_<xl>.mesh`, default = the key); `archives`: file-name patterns of the body's `.archive`; `page`: its mod page;
`hints`: words in an outfit's file name that mean "made for this body" (lower case = any case, with capitals =
exactly). The body archive must replace the vanilla female body meshes listed under `meshes` and keep the vanilla
topology. **Only add bodies whose authors allow their bodies to be used this way.**

### Data folder

`%LOCALAPPDATA%\OutfitRefitter\`: `settings.json` (game folder, body, picked body files, output folder, install tick, the replace-own-version and move-with-the-body ticks; "Outfit made for" is not saved, it starts on Vanilla), `installed.json` (the uninstall list: refits and original outfits the tool installed), `wolvenkit\`,
`cages\`, `game_clothes\` (what you picked under the game's clothes, needed for *Refit again*), `work\` (temporary), `last_session.txt` and `previous_session.txt` (what happened in the window in this
and the last run, for the support report). Delete the folder to reset the tool.
