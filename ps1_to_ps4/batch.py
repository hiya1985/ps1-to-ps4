"""Build one PKG per game for a whole folder of PS1 images (.chd or .cue).

Discs of the same game ("... (Disc 1 - ...)", "... (Disc 2 - ...)") are grouped into one
multi-disc PKG. Each game gets a stable Title ID: the real serial for BIN/CUE (read from the
disc), or PSXC + 5 digits derived from the file name for CHD (the same file name always
gives the same ID, so rebuilding updates the same game and keeps its saves).
"""
from __future__ import annotations

import os
import re
import time
import zlib
from dataclasses import dataclass, field

from . import builder, disc as discmod, sfo

DISC_RE = re.compile(r"\bDisc\s*(\d+)\b\s*(?:-\s*)?", re.I)


@dataclass
class Game:
    key: str                       # file name without disc number / extension
    title: str
    title_id: str = ""
    discs: list = field(default_factory=list)   # (disc_no, path)
    ppf: str | None = None


def disc_number(name: str) -> int:
    m = DISC_RE.search(name)
    return int(m.group(1)) if m else 1


def game_key(name: str) -> str:
    """'Grandia (NA - Disc 1 - Undub Patch, Rev 2).chd' -> 'Grandia (NA - Undub Patch, Rev 2)'"""
    stem = os.path.splitext(name)[0]
    stem = DISC_RE.sub("", stem)
    stem = re.sub(r"\(\s*-\s*", "(", stem)
    stem = re.sub(r"\s*-\s*\)", ")", stem)
    stem = re.sub(r"\(\s*\)", "", stem)
    return re.sub(r"\s{2,}", " ", stem).strip()


def short_title(key: str) -> str:
    t = key.split(" (")[0].strip()
    # "Legend of Dragoon, The" -> "The Legend of Dragoon"
    m = re.match(r"^(.*), (The|A|An)$", t)
    return f"{m.group(2)} {m.group(1)}" if m else t


def variant(key: str) -> str:
    """Short tag for the patch/version inside the parentheses, for telling variants apart."""
    m = re.search(r"\((.*)\)", key)
    if not m:
        return ""
    inner = m.group(1)
    tags = [t for t in ("Undub", "Re-Dub", "Uncensored", "Retranslation", "Dubbed", "NTSC",
                        "Prime Edition", "Lion War", "Epic Turismo", "A-Spec", "Combined",
                        "Master Edition", "True Analogs", "Un-Working Designs", "English")
            if t.lower() in inner.lower()]
    if tags:
        return " + ".join(tags[:2])
    return inner.split(" - ")[-1][:24]


def hashed_id(key: str, taken: set) -> str:
    n = zlib.crc32(key.encode("utf-8")) % 100000
    while f"PSXC{n:05d}" in taken:
        n = (n + 1) % 100000
    return f"PSXC{n:05d}"


def _game_dirs(folder: str) -> list[str]:
    """The folder and its subfolders up to 3 levels down, so games can be sorted like
    <folder>/PS1/<game>/. Folders named 'cheats' are skipped."""
    dirs = []
    base = folder.rstrip("\\/").count(os.sep)
    for root, subs, _ in os.walk(folder):
        subs[:] = sorted(s for s in subs if s.lower() != "cheats")
        if root.rstrip("\\/").count(os.sep) - base >= 3:
            subs[:] = []
        dirs.append(root)
    return dirs


def scan(folder: str) -> list[Game]:
    games: dict[str, Game] = {}
    for d in _game_dirs(folder):
        _scan_dir(d, games)
    return _finish(list(games.values()))


def _scan_dir(folder: str, games: dict) -> None:
    files = sorted(os.listdir(folder))
    cue_stems = {os.path.splitext(f)[0] for f in files if f.lower().endswith(".cue")}
    for f in files:
        low = f.lower()
        if not low.endswith((".chd", ".cue")):
            continue
        if low.endswith(".chd") and os.path.splitext(f)[0] in cue_stems:
            continue   # prefer the BIN/CUE when both exist
        key = game_key(f)
        g = games.setdefault(key, Game(key=key, title=short_title(key)))
        g.discs.append((disc_number(f), os.path.join(folder, f)))
        ppf = os.path.join(folder, os.path.splitext(f)[0] + ".ppf")
        if low.endswith(".cue") and os.path.isfile(ppf) and len(g.discs) == 1:
            g.ppf = ppf


def _finish(out: list[Game]) -> list[Game]:
    for g in out:
        g.discs.sort()
    # same short title twice (patch variants): add the variant tag so the PS4 icons differ
    by_title: dict[str, list[Game]] = {}
    for g in out:
        by_title.setdefault(g.title.lower(), []).append(g)
    for group in by_title.values():
        if len(group) > 1:
            for g in group:
                v = variant(g.key)
                if v:
                    g.title = f"{g.title} ({v})"
    # Title IDs
    taken: set = set()
    for g in out:
        tid = None
        first = g.discs[0][1]
        if first.lower().endswith(".cue"):
            try:
                tid = discmod.detect_game_id(discmod.parse_cue(first).data_bin)
            except Exception:  # noqa: BLE001
                tid = None
            if tid and tid in taken:
                tid = None
            known = discmod.lookup_title(tid)
            if known and g.title == short_title(g.key):
                g.title = known
        g.title_id = tid or hashed_id(g.key, taken)
        taken.add(g.title_id)
    return out


def save_index(out_dir: str, games: list[Game]) -> str:
    """games.json in the PKG folder: title id -> name, key and disc files. Used by the
    app's Find cheat window to know which games are on the PS4 and where their cheats live."""
    import json
    path = os.path.join(out_dir, "games.json")
    try:
        with open(path, encoding="utf-8") as fh:
            index = json.load(fh)
    except (OSError, ValueError):
        index = {}
    for g in games:
        index[g.title_id] = {"title": g.title, "key": g.key, "discs": [p for _, p in g.discs]}
    os.makedirs(out_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=1, ensure_ascii=False)
    return path


def load_index(out_dir: str) -> dict:
    import json
    try:
        with open(os.path.join(out_dir, "games.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def pkg_path(out_dir: str, g: Game) -> str:
    return os.path.join(out_dir, sfo.make_content_id(g.title_id) + ".pkg")


def upload_cheat(f, title_id: str, path: str) -> tuple[int, int]:
    """Clean a .cht and store it as /data/ps1-to-ps4/<id>/cheats.cht over an open FTP."""
    import ftplib
    import io
    from . import cheats
    remote = f"/data/ps1-to-ps4/{title_id}"
    for d in ("/data/ps1-to-ps4", remote):
        try:
            f.mkd(d)
        except ftplib.error_perm:
            pass   # already exists
    clean = path + ".clean"
    kept, dropped = cheats.write_clean_cht(path, clean)
    try:
        with open(clean, "rb") as fh:
            f.storbinary(f"STOR {remote}/cheats.cht", io.BytesIO(fh.read()))
    finally:
        os.remove(clean)
    return kept, dropped


def send_cheat_file(host: str, title_id: str, path: str, log=print) -> int:
    import ftplib
    f = ftplib.FTP()
    f.connect(host, 2121, timeout=15)
    f.login()
    try:
        kept, dropped = upload_cheat(f, title_id, path)
    finally:
        f.quit()
    log(f"  {title_id}: sent {kept} cheats to the PS4"
        + (f" ({dropped} unusable codes left out)" if dropped else ""))
    return kept


def send_cheats(folder: str, out_dir: str, host: str, log=print, mode: str = "auto",
                only: set | None = None) -> int:
    """Upload each game's .cht to /data/ps1-to-ps4/<title id>/cheats.cht on the PS4.
    The player reads it from there, so cheats change without rebuilding the PKG."""
    import ftplib
    from . import cheats
    games = scan(folder)
    if only is not None:
        games = [g for g in games if g.title_id in only]
    codes = cheats.get_cheats(games, os.path.join(out_dir, "cheats"), log, mode)
    if not codes:
        log("No cheat files to send.")
        return 0
    f = ftplib.FTP()
    f.connect(host, 2121, timeout=15)
    f.login()
    sent = 0
    for g in games:
        path = codes.get(g.key)
        if not path:
            continue
        kept, dropped = upload_cheat(f, g.title_id, path)
        sent += 1
        log(f"  {g.title_id}  {g.title}: {kept} cheats"
            + (f" ({dropped} unusable placeholder codes left out)" if dropped else ""))
    f.quit()
    log(f"Sent cheat files for {sent} game(s).")
    return sent


def build_all(folder: str, out_dir: str, bios: list | None = None, skip_existing: bool = True,
              only: list | None = None, log=print, progress=lambda p: None,
              stop=lambda: False, box_art: bool = True, with_cheats_only: bool = False,
              cheat_mode: str = "auto") -> dict:
    player = builder.default_player_dir()
    tool = builder.default_pkg_tool()
    if not player:
        raise RuntimeError("The built-in player isn't built yet: run player\\build.ps1")
    if not tool:
        raise RuntimeError("PkgTool.Core.exe not found: set OO_PS4_TOOLCHAIN")
    miss = builder.ensure_player_modules(player)
    if miss:
        raise RuntimeError("The player is missing " + ", ".join(miss) + " (copied from the OpenOrbis "
                           "toolchain samples: check OO_PS4_TOOLCHAIN)")
    os.makedirs(out_dir, exist_ok=True)
    games = scan(folder)
    save_index(out_dir, games)
    if only:
        games = [g for g in games if any(o.lower() in g.key.lower() for o in only)]
    art = {}
    if box_art:
        from . import covers
        log("Box art (libretro-thumbnails):")
        try:
            art = covers.get_covers([g.key for g in games], os.path.join(out_dir, "covers"), log)
            log(f"  {len(art)}/{len(games)} games have a cover")
        except Exception as e:  # noqa: BLE001  (offline etc.: build with title cards)
            log(f"  box art unavailable ({e}); using title cards")
    codes = {}
    if cheat_mode != "off" and (box_art or cheat_mode == "manual"):
        from . import cheats
        log("Cheats (" + ("libretro-database + your own .cht files" if cheat_mode == "auto"
                          else "your own .cht files only") + "):")
        try:
            codes = cheats.get_cheats(games, os.path.join(out_dir, "cheats"), log, cheat_mode)
            log(f"  {len(codes)}/{len(games)} games have cheats")
        except Exception as e:  # noqa: BLE001
            log(f"  cheats unavailable ({e})")
    if with_cheats_only:
        games = [g for g in games if g.key in codes]
        log(f"Building only the {len(games)} game(s) that have cheats")
    done, skipped, failed = [], [], []
    t0 = time.time()
    for n, g in enumerate(games):
        if stop():
            log("Stopped.")
            break
        dest = pkg_path(out_dir, g)
        label = f"[{n + 1}/{len(games)}] {g.title}  ({g.title_id}, {len(g.discs)} disc(s))"
        if skip_existing and os.path.isfile(dest):
            log(f"{label}: already built, skipping")
            skipped.append(g)
            continue
        log(label)
        job = builder.Job(cues=[p for _, p in g.discs], title=g.title, title_id=g.title_id,
                          out_dir=out_dir, donor_dir=player, pkg_tool=tool,
                          ppfs={0: g.ppf} if g.ppf else {}, bios=bios or [],
                          cover=art.get(g.key), cheats=codes.get(g.key))
        try:
            res = builder.build(job, lambda m: None,
                                lambda p, n=n: progress((n + p) / max(1, len(games))))
            log(f"    OK -> {os.path.basename(res.get('pkg') or dest)}")
            done.append(g)
        except Exception as e:  # noqa: BLE001
            log(f"    FAILED: {e}")
            failed.append((g, str(e)))
            builder_work = os.path.join(out_dir, f"{g.title_id}_build")
            if os.path.isdir(builder_work):
                import shutil
                shutil.rmtree(builder_work, ignore_errors=True)
    progress(1.0)
    log(f"Done in {(time.time() - t0) / 60:.1f} min: {len(done)} built, {len(skipped)} skipped, "
        f"{len(failed)} failed.")
    return {"built": done, "skipped": skipped, "failed": failed, "games": games}
