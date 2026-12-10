# ps1-to-ps4

Turns your own PS1 disc dumps (BIN/CUE) into PS4 fake PKGs for a GoldHEN console.

**Download:** get the latest zip from [Releases](https://github.com/hiya1985/ps1-to-ps4/releases),
unzip it, and double-click `ps1-to-ps4.bat`. You also need Python 3.10+ with Pillow
(`pip install pillow`) and the [OpenOrbis toolchain](https://github.com/OpenOrbis/OpenOrbis-PS4-Toolchain)
with `OO_PS4_TOOLCHAIN` set (the app uses its PKG tool, and copies the player's support files from it
the first time). The PS4 player comes ready-built in the zip.

[![Watch the video](docs/video.jpg)](https://github.com/hiya1985/ps1-to-ps4/releases/download/v1.1.0/ps1-to-ps4-promo.mp4)

*Click the picture to watch the 1-minute video: how to use it, the controls, and the cheats.*

## Quick start
1. Put each game (`.cue` + `.bin`, or `.chd`) in its own folder, e.g. `PS1\Game Name\`
2. On the PS4, start GoldHEN and turn on its FTP server
3. In the app, type the PS4's IP, tick **Upload to the PS4 after building**, and pick **Cheats**
   (Auto, Manual or Off)
4. Click **Build whole folder…** (or add one disc and click **Build**)
5. On the PS4, install the PKGs from GoldHEN's **Package Installer** (`/data/pkg`)
6. Each game now has its own icon on the home screen

## Controls on the PS4
The controller works like a PS1 pad: **OPTIONS** = START, **tap the touchpad** = SELECT.
Hold the **touchpad** and press:

| Button | Does |
|---|---|
| R1 | Save state |
| L1 | Load state |
| Square | Cheat menu (the game pauses) |
| Circle | Graphics: HD SMOOTH / ORIGINAL |
| R2 | Game faster (up to 3x) |
| L2 | Game slower (down to 0.5x) |
| Triangle | Next disc (multi-disc games) |

In the cheat menu: **X** turns a cheat on/off, **Up/Down** moves, **L1/R1** pages, **O** closes.
Cheat choices, graphics mode, speed and saves are remembered per game.

Double-click `ps1-to-ps4.bat` to open the app, or use the CLI:

```
python -m ps1_to_ps4 info game.cue
python -m ps1_to_ps4 build game.cue --title "Game" --out OUT ^
       --donor DONOR_DIR --pkg-tool PkgTool.Core.exe [--ppf patch.ppf] [--cover art.png] [--ps4 192.168.1.50]
```

![Main window](docs/main.png)

*Build one game, a whole folder, or test it on PC first. The PKG can upload straight to the PS4.*

![Find cheat window](docs/find-cheat.png)

*Find cheat: makes working codes for patched or translated games by comparing two save states.*

![Cheat editor](docs/cheat-editor.png)

*Cheat editor: make your own cheat list, or change one from the database, and send it to the PS4.*

Get the code with the emulator core: `git clone --recursive https://github.com/hiya1985/ps1-to-ps4`

Needs Python 3.10+ and Pillow (`pip install pillow`).

## Standalone PKG (like PSX-FPKG): default
Each game becomes its own PKG with its own home-screen icon, and nothing else needs to be installed.
Inside each PKG is our own PS4 player: the open-source **PCSX ReARMed** emulator (GPL-2.0,
`third_party/pcsx_rearmed`) plus a small PS4 frontend (`player/src/main.c`). No Sony files are used.

- Release zips include the built player. From source, build it once:
  `powershell -ExecutionPolicy Bypass -File player\build.ps1` (needs OpenOrbis + LLVM)
- The app then picks `player\out` and the toolchain's `PkgTool.Core.exe` automatically
- On the PS4, saves go to `/data/ps1-to-ps4/<TitleID>/` (memory card `card1.mcd`, `state0.bin`, `log.txt`)
- Controls: everything maps 1:1 to the PS1 pad. **Touchpad tap = SELECT**.
  Hold touchpad + **R1** to save state, + **L1** to load state, + **Triangle** for the next disc
  (an on-screen message confirms it: STATE SAVED / STATE LOADED / DISC 2 / 4, in red if it
  failed; multi-disc games show DISC 1 / N at start)
- **Graphics** (touchpad + **Circle** switches, shown on screen, remembered per game):
  - **HD SMOOTH** (default): the xBR pixel-art upscaler (`player/src/xbr.h`) redraws every
    frame at 2x, so blocky pixels, sprites, text and textures get smooth, clean edges
  - **ORIGINAL**: exactly what the PS1 drew
  - Start a game in another mode with `ps4_graphics=original|smooth` in `game/launch.txt`
  - Real HD textures (redrawn art) would need per-game texture packs and a GPU renderer,
    which this player doesn't have
- **Game speed**: touchpad + **R2** faster, touchpad + **L2** slower (0.5x, 0.75x, 1x, 1.5x, 2x, 3x;
  shows SPEED 2X etc.). Sound plays at the same speed. Start a game at another speed with
  `ps4_speed=1.5` in `game/launch.txt`
- Cheats are matched to the disc's region: a European/German disc (SLES) gets the
  Germany/Europe codes, not the USA ones, which use other addresses
- A red screen at startup means the game couldn't load; see `log.txt`
- Per-game core options: add `key=value` lines to `game/launch.txt`
  (e.g. `pcsx_rearmed_region=NTSC-J`, `ps4_pad=dualshock`)
- Game names come from a `ps1.idlst` list if one is on this PC (PSX-FPKG has one)

Status (tested on a PS4, firmware 11.00 + GoldHEN, Rurouni Kenshin SCPS-10048 with the English PPF):
a steady **60 fps** with about 4 ms of emulation and 2.8 ms of drawing per frame, full 44.1 kHz audio
with no dropouts, and memory card saves working. Speed comes from the Lightrec JIT (the player checks at
startup that the PS4 allows it; otherwise it uses the slower interpreter) and threaded GPU rendering.
`log.txt` gets a `perf:` line every 5 s and a `watchdog:` line if the game ever freezes.

PS4 fixes in `player/src/ps4fix.c`: `stat`/`fstat` file sizes (the PS4 kernel's struct layout differs
from the toolchain headers) and `sysconf` CPU count.

## Whole folders and CHD
`.chd` images work as well as BIN/CUE; the player reads them directly, so PKGs stay compressed.
**Build whole folder…** (or `python -m ps1_to_ps4 batch <folder> --out "D:\PS4 PKGs" --bios scph1001.bin`)
makes one PKG per game:
- Discs of one game ("Disc 1", "Disc 2", …) become one multi-disc PKG (touchpad + Triangle swaps discs)
- Patch variants get different names, e.g. "Bloody Roar II (Undub)" and "Bloody Roar II (Re-Dub)"
- Title IDs: the disc's serial for BIN/CUE, or `PSXC#####` from the file name for CHD.
  The same file always gets the same ID, so rebuilding updates the game and keeps its saves
- Games can sit in their own folders, e.g. `PS1\<game>\<game>.cue` (up to 3 levels deep)
- Games already built are skipped (`--rebuild` forces them); `--list` only shows what would be built

Tested on a PS4: Gunbird (CHD) and Ace Combat 3 (2-disc CHD).

## Cheats
Hold the **touchpad** and press **Square** in a game to open the cheat menu (the game pauses):
**X** turns a cheat on/off, **O** closes, **L1/R1** pages. Choices are remembered per game.

Choose how each build gets its cheats in the app (**Cheats** row, or `--cheats` for `batch`):
- **Auto** (default): the game's own list if it has one, otherwise one downloaded from libretro-database
- **Manual**: only your own list, nothing is downloaded
- **Off**: no cheats

**Edit cheats…** opens the cheat editor for the game in the disc list (or asks for a game file).
Add, change, delete and reorder cheats; type codes as `80097BB0 03E7` lines, with `+` or spaces.
**Get from database** and **Import .cht…** add existing lists, and **Save + send to PS4** updates
the game on the PS4 right away (restart it there). The list is saved next to the disc as
`<game>.cht`, which every build uses before the database. Codes the emulator can't use (like `????`
placeholders) are marked ⚠ and left out.

Codes are RetroArch `.cht` files from libretro-database, matched by name like the covers
(35 of the 47 test games have some). Cheats that patch game code (like walk-through-walls) work too:
the player tells the JIT to re-translate any code a cheat changes (`player/corefix/cheatfix.c`). The player reads them from
`/data/ps1-to-ps4/<TitleID>/cheats.cht` on the PS4 first, so you can add or change cheats
**without rebuilding**:

```
python -m ps1_to_ps4 send-cheats "<games folder>" --out "D:\PS4 PKGs" --ps4 <PS4 IP>
```

To use your own codes, put a `.cht` next to the game file (same name) or replace the one in
`D:\PS4 PKGs\cheats\`, then run `send-cheats`. Codes are written for the retail release; on
heavily modded or translated versions some may not work.

**Patched or translated games** often keep values at different addresses, so database codes
write to the wrong place. The app's **Find cheat…** button makes a working code for your version:
pick the game, save a state in the game and type the number on screen, change the number,
save again and type the new one (repeat until one match is left), then **Add cheat & send to
PS4**. The cheat is added to the game's list, switched on, and used after the game restarts.

Under the hood it compares save states
(`ps1_to_ps4/cheatfind.py`): save a state, change the value in game (money 5 -> 16), save again;
`cheatfind.search([(a, 5), (b, 16)])` lists the addresses, `make_code()` builds the code and
`add_to_cht()` adds it. Tested: Alundra (Un-Working Designs patch) money is at `0x1DD824`
(retail `0x1DD5C4` + 0x260), giving `801DD824+270F` = 9999 money.

GoldHEN's own cheat system can't be used: it patches native PS4 game code once, while PS1
codes have to be re-applied by the emulator every frame.

## Other modes

**RetroArch on PS4 (recommended, no donor needed).** Needs the RetroArch homebrew PKG installed on the PS4.
The app writes the patched game, BIOS, playlist and thumbnails in RetroArch's folder layout
(`/data/retroarch` by default; change it if your build uses another path). It can upload them
over FTP and adds to the PS4's existing playlist instead of overwriting it. The game then shows
under *Playlists > Sony - PlayStation*. Core: the default lets RetroArch ask on first launch;
pick **PCSX ReARMed** (fast and has a built-in BIOS). SwanStation and Beetle PSX are more accurate
but heavier, and need a BIOS from the game's region (JP: scph5500, US: scph5501/1001, EU: scph5502).

```
python -m ps1_to_ps4 retroarch game.cue --title "Game" --out OUT [--ppf p.ppf] [--bios scph1001.bin] [--ps4 IP]
```

**Native PKG (donor).** One home-screen icon per game, using Sony's emulator (details below).

**Test on PC.** The *Test on PC (DuckStation)* button builds the patched game and opens it in
DuckStation, so you can check that the patch works before you send it.

## What it does itself
- Reads CUE sheets and merges multi-track games (separate audio-track BINs) into one BIN + CUE
- Reads the game serial (e.g. `SCPS10048`) from SYSTEM.CNF and uses it as the PS4 Title ID
- Applies PPF 1/2/3 patches (translations, fixes) to a copy, never to your original
- Supports multi-disc games (disc01, disc02, ... in order)
- Writes `param.sfo` (patches the donor's, or creates a new one) plus `icon0.png` and `pic1.png` from a cover
- Writes a `.gp4` project and calls your PKG tool
- Optionally uploads the PKG to the PS4 over GoldHEN FTP (port 2121, `/data/pkg`)

## What you supply (not included)
1. **Donor folder**: the extracted app folder of an official PS1 Classic for PS4 that you own
   (eboot.bin, sce_sys, emulator files, disc image). The app finds the donor's disc image and
   swaps in yours. If auto-detect picks the wrong file, set **Disc path** yourself,
   e.g. `image/disc{n:02d}.bin`.
2. **PKG tool**: `PkgTool.Core.exe` from LibOrbisPkg (runs `pkg_build <gp4> <outdir>`) or
   `orbis-pub-cmd.exe` (runs `img_create`). Leave it blank to get only the project folder.

## Notes
- Each game needs a unique Title ID, or installs overwrite each other.
- Compatibility depends on Sony's emulator. Some games need per-game emulator config from the donor.

## License
GPL-2.0 (see `LICENSE`), the same as the PCSX ReARMed core it is built with
(`third_party/pcsx_rearmed`, a git submodule of https://github.com/libretro/pcsx_rearmed).
No games, BIOS files or Sony files are included: bring your own discs and BIOS.
Cheat codes and box art are downloaded from libretro-database and libretro-thumbnails.
