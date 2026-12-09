"""RetroArch-for-PS4 mode: no donor needed.

Builds a folder that mirrors RetroArch's data folder on the PS4:
  <out>/retroarch/
      roms/psx/<Title>/<Title>.cue + .bin   (patched, merged, .m3u for multi-disc)
      system/scph*.bin                       (your BIOS)
      playlists/Sony - PlayStation.lpl       (games show up in RetroArch's menu)
      thumbnails/Sony - PlayStation/Named_Boxarts|Named_Titles/<Title>.png
and can upload it to the PS4 over GoldHEN FTP.
"""
from __future__ import annotations

import json
import os
import re
import shutil

from PIL import Image

from . import disc as discmod, ppf as ppfmod

PLAYLIST = "Sony - PlayStation.lpl"
DEFAULT_REMOTE = "/data/retroarch"

# Cores you can pick in the app. "DETECT" lets RetroArch ask on first launch.
CORES = {
    "Ask on first launch (DETECT)": ("DETECT", "DETECT"),
    "PCSX ReARMed (fast, recommended on PS4)": ("pcsx_rearmed", "Sony - PlayStation (PCSX ReARMed)"),
    "SwanStation (accurate, heavier)": ("swanstation", "Sony - PlayStation (SwanStation)"),
    "Beetle PSX (most accurate, slowest)": ("mednafen_psx", "Sony - PlayStation (Beetle PSX)"),
}

# BIOS files by region; JP games want SCPH-5500, US 5501/1001, EU 5502.
BIOS_REGION = {"scph5500.bin": "JP", "scph5501.bin": "US", "scph1001.bin": "US",
               "scph7001.bin": "US", "scph5502.bin": "EU", "scph1002.bin": "EU"}
SERIAL_REGION = {"SLPS": "JP", "SCPS": "JP", "SLPM": "JP", "SIPS": "JP", "PAPX": "JP",
                 "SLUS": "US", "SCUS": "US", "SLES": "EU", "SCES": "EU", "SCED": "EU"}


def safe_name(s: str) -> str:
    """RetroArch thumbnail / file-safe name (&*/:`<>?\\| become _)."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", s).strip()


def region_note(game_id: str | None, bios_files: list[str]) -> str | None:
    if not game_id:
        return None
    need = SERIAL_REGION.get(game_id[:4])
    have = {BIOS_REGION.get(os.path.basename(b).lower()) for b in bios_files}
    if need and need not in have:
        want = {"JP": "scph5500.bin", "US": "scph5501.bin", "EU": "scph5502.bin"}[need]
        return (f"{game_id} is a {need} game but no {need} BIOS was given. PCSX ReARMed still works "
                f"(it has a built-in BIOS); for SwanStation/Beetle add {want}.")
    return None


def _cue_text_for(bin_name: str, src: discmod.Disc, merged_cue: str | None) -> str:
    if merged_cue:
        return open(merged_cue, encoding="utf-8").read()
    txt = open(src.cue_path, encoding="utf-8", errors="replace").read()
    return re.sub(r'FILE\s+".*?"', f'FILE "{bin_name}"', txt, count=1)


def prepare(cues: list, title: str, out_dir: str, ppfs: dict | None = None, bios: list | None = None,
            cover: str | None = None, core: str = "Ask on first launch (DETECT)",
            remote_base: str = DEFAULT_REMOTE, log=print, progress=lambda p: None) -> dict:
    ppfs = ppfs or {}
    bios = [b for b in (bios or []) if b]
    root = os.path.join(out_dir, "retroarch")
    name = safe_name(title)
    game_dir = os.path.join(root, "roms", "psx", name)
    if os.path.isdir(game_dir):
        shutil.rmtree(game_dir)
    os.makedirs(game_dir)

    n = len(cues)
    disc_cues, game_ids = [], []
    for i, cue in enumerate(cues):
        d = discmod.parse_cue(cue)
        base = name if n == 1 else f"{name} (Disc {i + 1})"
        log(f"Disc {i + 1}/{n}: {os.path.basename(cue)} ({len(d.tracks)} track(s))")
        bin_path = discmod.copy_disc(d, game_dir, base, lambda p, i=i: progress((i + p * 0.7) / n))
        merged = None if d.is_single_bin else os.path.join(game_dir, base + ".cue")
        if ppfs.get(i):
            info = ppfmod.ppf_info(ppfs[i])
            log(f"  Applying PPF: {info['description'] or os.path.basename(ppfs[i])}")
            cnt = ppfmod.apply_ppf(bin_path, ppfs[i], lambda p, i=i: progress((i + 0.7 + p * 0.3) / n))
            log(f"  Patched {cnt} records.")
        cue_out = os.path.join(game_dir, base + ".cue")
        text = _cue_text_for(os.path.basename(bin_path), d, merged)
        with open(cue_out, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write(text.replace("\r\n", "\n"))
        disc_cues.append(os.path.basename(cue_out))
        gid = discmod.detect_game_id(bin_path)
        if gid:
            game_ids.append(gid)
            log(f"  Game ID: {gid}")

    if n > 1:
        launch = name + ".m3u"
        with open(os.path.join(game_dir, launch), "w", encoding="utf-8") as fh:
            fh.write("\n".join(disc_cues) + "\n")
        log(f"Multi-disc: wrote {launch} (swap discs from RetroArch's Quick Menu > Disc Control).")
    else:
        launch = disc_cues[0]

    # BIOS
    if bios:
        sysdir = os.path.join(root, "system")
        os.makedirs(sysdir, exist_ok=True)
        for b in bios:
            dst = os.path.join(sysdir, os.path.basename(b).lower())
            shutil.copyfile(b, dst)
            log(f"BIOS: {os.path.basename(dst)}")
    note = region_note(game_ids[0] if game_ids else None, bios)
    if note:
        log("Note: " + note)

    # thumbnails
    if cover:
        img = Image.open(cover).convert("RGB")
        img.thumbnail((512, 512))
        for kind in ("Named_Boxarts", "Named_Titles"):
            tdir = os.path.join(root, "thumbnails", "Sony - PlayStation", kind)
            os.makedirs(tdir, exist_ok=True)
            img.save(os.path.join(tdir, safe_name(title) + ".png"), "PNG")
        log("Thumbnails added.")

    # playlist (merge with an existing one in the output folder)
    pl_dir = os.path.join(root, "playlists")
    os.makedirs(pl_dir, exist_ok=True)
    pl_path = os.path.join(pl_dir, PLAYLIST)
    try:
        pl = json.load(open(pl_path, encoding="utf-8"))
    except (OSError, ValueError):
        pl = {"version": "1.5", "default_core_path": "", "default_core_name": "",
              "label_display_mode": 0, "right_thumbnail_mode": 0, "left_thumbnail_mode": 0,
              "sort_mode": 0, "items": []}
    remote_rom = f"{remote_base.rstrip('/')}/roms/psx/{name}/{launch}"
    core_id, core_name = CORES.get(core, CORES["Ask on first launch (DETECT)"])
    core_path = "DETECT" if core_id == "DETECT" else f"{remote_base.rstrip('/')}/cores/{core_id}_libretro_ps4.self"
    pl["items"] = [it for it in pl["items"] if it.get("label") != title]
    pl["items"].append({"path": remote_rom, "label": title, "core_path": core_path,
                        "core_name": core_name, "crc32": "DETECT", "db_name": PLAYLIST})
    with open(pl_path, "w", encoding="utf-8") as fh:
        json.dump(pl, fh, indent=2)
    log(f"Playlist: {PLAYLIST} -> {remote_rom}")
    progress(1.0)
    return {"root": root, "game_dir": game_dir, "launch": launch, "remote_rom": remote_rom,
            "game_ids": game_ids, "note": note}
