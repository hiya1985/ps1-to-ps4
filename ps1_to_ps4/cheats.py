"""Cheat codes per game from the libretro-database PS1 set (RetroArch .cht files).

Matched to games by name exactly like the covers (see covers.match). Cached in
<out>/cheats/<game key>.cht; put your own .cht there (same name) to override one, or next to
the game file with the same base name to have it used first.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request

from . import covers

REPO = "libretro/libretro-database"
SUBDIR = "Sony - PlayStation"
UA = {"User-Agent": "ps1-to-ps4"}


def _fetch(url: str, timeout: int = 60) -> bytes:
    """GET with a few retries (GitHub sometimes times out)."""
    import time
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (attempt + 1))
    raise last


def _get_json(url: str):
    return json.loads(_fetch(url, 90))


def fetch_index(cache: str) -> list[str]:
    if os.path.isfile(cache):
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)
    root = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/master")
    cht = next(t["sha"] for t in root["tree"] if t["path"] == "cht")
    sub = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/{cht}")
    ps1 = next(t["sha"] for t in sub["tree"] if t["path"] == SUBDIR)
    lst = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/{ps1}")
    names = [t["path"] for t in lst["tree"] if t["path"].endswith(".cht")]
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, "w", encoding="utf-8") as fh:
        json.dump(names, fh)
    return names


def parse_cht(path: str) -> list[dict]:
    """RetroArch .cht -> [{'desc':..., 'code':...}] (entries without a code are dropped)."""
    vals = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = re.match(r'\s*(cheat(\d+)_(desc|code|enable))\s*=\s*"?(.*?)"?\s*$', line)
            if m:
                vals.setdefault(int(m.group(2)), {})[m.group(3)] = m.group(4)
    out = []
    for i in sorted(vals):
        code = vals[i].get("code", "").strip()
        if code:
            out.append({"desc": vals[i].get("desc", f"Cheat {i + 1}").strip() or f"Cheat {i + 1}",
                        "code": code})
    return out


def code_ok(code: str) -> bool:
    """True if a GameShark-style code is pairs of 8-hex-digit address + 4-hex-digit value.
    libretro .cht files join everything with '+' or spaces ('801E9F3A+008C+...'); PCSX
    ReARMed turns alternate separators into ' ' and '\\n'. Codes with placeholders like
    '????' (values you're meant to fill in) are rejected: the emulator can't parse them, and
    one failed code made the player lose track of which later cheats were on."""
    if not code.strip() or re.search(r"[^0-9A-Fa-f+\s]", code):
        return False
    tokens = [t for t in re.split(r"[+\s]+", code.strip()) if t]
    if not tokens or len(tokens) % 2:
        return False
    return all(len(a) == 8 and len(v) == 4 for a, v in zip(tokens[0::2], tokens[1::2]))


def write_clean_cht(src: str, dest: str) -> tuple[int, int]:
    """Copy a .cht keeping only cheats whose codes the emulator can use.
    Returns (kept, dropped)."""
    entries = parse_cht(src)
    keep = [e for e in entries if code_ok(e["code"])]
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"cheats = {len(keep)}\n\n")
        for i, e in enumerate(keep):
            desc = e["desc"].replace('"', "'")
            code = e["code"].strip()
            fh.write(f'cheat{i}_desc = "{desc}"\ncheat{i}_code = "{code}"\ncheat{i}_enable = false\n\n')
    return len(keep), len(entries) - len(keep)


def write_player_cheats(entries: list[dict], dest: str) -> None:
    """Simple file the PS4 player reads: one 'description<TAB>code' per line."""
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        for e in entries:
            desc = e["desc"].replace("\t", " ").replace("\n", " ")
            fh.write(f"{desc}\t{e['code']}\n")


def download(name: str, dest: str) -> None:
    url = (f"https://raw.githubusercontent.com/{REPO}/master/cht/"
           + urllib.parse.quote(SUBDIR) + "/" + urllib.parse.quote(name))
    data = _fetch(url)
    if b"cheats" not in data[:200]:
        raise ValueError("not a .cht file")
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, dest)


def cht_path(cheats_dir: str, key: str) -> str:
    return os.path.join(cheats_dir, re.sub(r'[<>:"/\\|?*]', "_", key) + ".cht")


MODES = ("auto", "manual", "off")   # auto: own .cht, else download; manual: own .cht only


def own_cht(disc_path: str) -> str:
    """The game's own cheat file: next to the disc, same base name."""
    return os.path.splitext(disc_path)[0] + ".cht"


def save_cht(entries: list[dict], dest: str) -> None:
    """Write [{'desc','code'}] as a RetroArch .cht (quotes in names become ')."""
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"cheats = {len(entries)}\n\n")
        for i, e in enumerate(entries):
            desc = e["desc"].replace('"', "'").replace("\n", " ").strip()
            fh.write(f'cheat{i}_desc = "{desc}"\ncheat{i}_code = "{e["code"].strip()}"\n'
                     f"cheat{i}_enable = false\n\n")
    os.replace(tmp, dest)


def normalize_code(text: str) -> str:
    """'8009 7BB0 03E7' / '80097BB0 03E7\n...' -> '80097BB0+03E7+...' (no check)."""
    hexes = re.sub(r"[^0-9A-Fa-f]", "", text).upper()
    if len(hexes) % 12:
        return "+".join(t for t in re.split(r"[+\s]+", text.strip().upper()) if t)
    return "+".join(f"{hexes[i:i + 8]}+{hexes[i + 8:i + 12]}" for i in range(0, len(hexes), 12))


def get_cheats(games: list, cheats_dir: str, log=print, mode: str = "auto") -> dict:
    """games: objects with .key and .discs [(n, path)]. Returns key -> .cht path.
    mode 'manual' uses only each game's own .cht (no download), 'off' returns nothing."""
    out, need = {}, []
    if mode == "off":
        return out
    for g in games:
        own = own_cht(g.discs[0][1])
        cached = cht_path(cheats_dir, g.key)
        if os.path.isfile(own):
            out[g.key] = own
        elif os.path.isfile(cached):
            out[g.key] = cached
        elif mode == "auto":
            need.append(g)
        else:
            log(f"  no cheat file for {g.key} (manual mode: add cheats with Edit cheats…)")
    if need:
        index = fetch_index(os.path.join(cheats_dir, "_index.json"))
        lookup = covers.build_lookup(index)
        for g in need:
            # no region in the file name ("Alundra.cue"): use the disc's serial, since
            # USA codes write to the wrong addresses on a European/German disc
            regions = covers.serial_regions(getattr(g, "title_id", ""), getattr(g, "title", ""))
            name = covers.match(g.key, index, lookup, regions)
            if not name:
                log(f"  no cheats found: {g.key}  (the libretro database has no file for this "
                    "version; use Find cheat… to make your own)")
                continue
            dest = cht_path(cheats_dir, g.key)
            try:
                download(name, dest)
                out[g.key] = dest
                log(f"  cheats: {g.key}  <-  {name}")
            except Exception as e:  # noqa: BLE001
                log(f"  cheat download failed ({name}): {e}")
    return out
