"""Box art for games, from the libretro-thumbnails PS1 set (the covers RetroArch uses).

Matching: the game's title (from its file name) is compared to the box-art names after
normalising (case, punctuation, "The" moved, "&"/"and"). Among equal titles the region from
the file name wins (NA -> USA, JP -> Japan, EU -> Europe), then disc 1, and demos/betas lose.
Covers are cached in <out>/covers/<game key>.png, so each is downloaded only once, and you
can drop your own <game key>.png there to override one.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import urllib.parse
import urllib.request

REPO = "libretro-thumbnails/Sony_-_PlayStation"
UA = {"User-Agent": "ps1-to-ps4"}
REGION = {"NA": "USA", "US": "USA", "USA": "USA", "JP": "Japan", "EU": "Europe", "PAL": "Europe"}


def _get_json(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
        return json.load(r)


def fetch_index(cache: str) -> list[str]:
    """List of Named_Boxarts file names (cached in a JSON file)."""
    if os.path.isfile(cache):
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)
    root = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/master")
    sha = next(t["sha"] for t in root["tree"] if t["path"] == "Named_Boxarts")
    sub = _get_json(f"https://api.github.com/repos/{REPO}/git/trees/{sha}")
    names = [t["path"] for t in sub["tree"] if t["path"].endswith(".png")]
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, "w", encoding="utf-8") as fh:
        json.dump(names, fh)
    return names


def norm(title: str) -> str:
    t = title.lower()
    t = re.sub(r"^(.*), (the|a|an)$", r"\2 \1", t.strip())
    t = t.replace("&", " and ").replace("_", " ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"^(the|a|an) ", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _base(name: str) -> str:
    # strip only real extensions: splitext would cut "Biohazard 1.5 (JP ...)" at ".5"
    name = re.sub(r"\.(png|cht|chd|cue|bin|iso)$", "", name, flags=re.I)
    return name.split(" (")[0]


def _region(key: str) -> str | None:
    m = re.search(r"\((\w+)", key)
    return REGION.get(m.group(1).upper()) if m else None


def serial_regions(serial: str, title: str = "") -> tuple:
    """Regions to prefer, best first, for a disc serial like SLES01256. European discs
    come in language versions with different code addresses, so the language in the
    title ('Alundra (Deutsch)', from ps1.idlst) picks Germany/France/... first."""
    s = (serial or "").upper()
    if s.startswith(("SLUS", "SCUS", "PAPX")):
        return ("USA",)
    if s.startswith(("SLPS", "SCPS", "SLPM", "SIPS", "SCPM", "SLKA")):
        return ("Japan",)
    if s.startswith(("SLES", "SCES", "SCED")):
        t = title.lower()
        for word, reg in (("deutsch", "Germany"), ("german", "Germany"), ("fran", "France"),
                          ("ital", "Italy"), ("espa", "Spain"), ("spanish", "Spain")):
            if word in t:
                return (reg, "Europe")
        return ("Europe",)
    return ()


def _rank(name: str, region, rev: str | None = None) -> tuple:
    low = name.lower()
    # disc revision: "Alundra (USA) (Rev 1)" needs the Rev 1 codes, an unrevised disc the plain ones
    rev_miss = (f"(rev {rev.lower()})" not in low) if rev else ("(rev" in low)
    bad = any(w in low for w in ("(demo", "(beta", "(proto", "(kiosk", "(sample", "(trial"))
    disc = re.search(r"\(disc (\d+)\)", low)
    regions = (region,) if isinstance(region, str) else tuple(region or ())
    hit = [i for i, r in enumerate(regions) if f"({r.lower()}" in low or f", {r.lower()}" in low]
    return (
        bad,
        hit[0] if hit else len(regions),
        int(disc.group(1)) if disc else 0,
        rev_miss,
        len(name),
    )


def match(key: str, index: list[str], by_base: dict | None = None, regions=None) -> str | None:
    """Best box-art file name for a game key like 'Grandia (NA - Undub Patch, Rev 2)'."""
    if by_base is None:
        by_base = build_lookup(index)
    want = norm(_base(key))
    cands = by_base.get(want)
    if not cands:
        # close spelling only counts if the numbers agree: "Biohazard 1.5" must never become
        # "Biohazard 2" (wrong cheat codes can crash a game)
        digits = re.findall(r"\d+", want)
        close = [c for c in difflib.get_close_matches(want, list(by_base), n=5, cutoff=0.88)
                 if re.findall(r"\d+", c) == digits]
        if not close:
            return None
        cands = by_base[close[0]]
    region = _region(key) or regions
    # only a No-Intro style "(Rev 1)" group is the disc revision; "Undub Patch, Rev 2" is the patch's
    m = re.search(r"\(Rev ([\w.]+)\)", key, re.I)
    rev = m.group(1) if m else None
    return sorted(cands, key=lambda n: _rank(n, region, rev))[0]


def build_lookup(index: list[str]) -> dict:
    by_base: dict[str, list[str]] = {}
    for n in index:
        by_base.setdefault(norm(_base(n)), []).append(n)
    return by_base


def download(name: str, dest: str) -> None:
    url = (f"https://raw.githubusercontent.com/{REPO}/master/Named_Boxarts/"
           + urllib.parse.quote(name))
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        data = r.read()
    if not data.startswith(b"\x89PNG"):
        raise ValueError("not a PNG")
    tmp = dest + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, dest)


def cover_path(covers_dir: str, key: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*]', "_", key)
    return os.path.join(covers_dir, safe + ".png")


def get_covers(keys: list[str], covers_dir: str, log=print) -> dict:
    """Download (or reuse cached) covers for game keys. Returns key -> png path."""
    index = fetch_index(os.path.join(covers_dir, "_index.json"))
    lookup = build_lookup(index)
    out = {}
    for key in keys:
        dest = cover_path(covers_dir, key)
        if os.path.isfile(dest):
            out[key] = dest
            continue
        name = match(key, index, lookup)
        if not name:
            log(f"  no cover found: {key}")
            continue
        try:
            download(name, dest)
            out[key] = dest
            log(f"  cover: {key}  <-  {name}")
        except Exception as e:  # noqa: BLE001
            log(f"  cover download failed ({name}): {e}")
    return out
