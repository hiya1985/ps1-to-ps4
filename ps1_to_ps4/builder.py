"""Assemble a PS4 fPKG project from PS1 disc(s) + a user-supplied donor emulator."""
from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from xml.sax.saxutils import quoteattr

from . import art, disc as discmod, ppf as ppfmod, sfo

DISC_EXTS = (".bin", ".iso", ".img")
MIN_DISC_SIZE = 8 << 20
TITLE_ID_RE = re.compile(r"^[A-Z]{4}\d{5}$")
PLAYER_MARKER = "ps1-to-ps4-player.txt"
PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_player_dir() -> str | None:
    """The built-in player (player/out next to the app), if it has been built."""
    p = os.path.join(PKG_ROOT, "player", "out")
    if not os.path.isfile(os.path.join(p, PLAYER_MARKER)):
        return None
    ensure_player_modules(p)
    return p


# Support files every OpenOrbis app ships. Release downloads contain only the player's
# eboot.bin, so these are copied from the user's own OpenOrbis toolchain the first time.
PLAYER_MODULES = {"sce_module/libc.prx": "libc.prx", "sce_module/libSceFios2.prx": "libSceFios2.prx",
                  "sce_sys/about/right.sprx": "right.sprx"}


def ensure_player_modules(player_dir: str) -> list[str]:
    """Copy missing OpenOrbis support files into the player folder. Returns what's still missing."""
    missing = [rel for rel in PLAYER_MODULES if not os.path.isfile(os.path.join(player_dir, rel))]
    tc = os.environ.get("OO_PS4_TOOLCHAIN")
    if not missing or not tc or not os.path.isdir(os.path.join(tc, "samples")):
        return missing
    found = {}
    for root, _, files in os.walk(os.path.join(tc, "samples")):
        for f in files:
            found.setdefault(f, os.path.join(root, f))
    still = []
    for rel in missing:
        src = found.get(PLAYER_MODULES[rel])
        if src:
            dest = os.path.join(player_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(src, dest)
        else:
            still.append(rel)
    return still


def default_pkg_tool() -> str | None:
    tc = os.environ.get("OO_PS4_TOOLCHAIN")
    if tc:
        p = os.path.join(tc, "bin", "windows", "PkgTool.Core.exe")
        if os.path.isfile(p):
            return p
    return None


def is_player(donor_dir: str | None) -> bool:
    return bool(donor_dir) and os.path.isfile(os.path.join(donor_dir, PLAYER_MARKER))


@dataclass
class Job:
    cues: list                       # CUE path per disc, in order
    title: str
    title_id: str                    # e.g. SLPS01234 (4 letters + 5 digits)
    out_dir: str
    donor_dir: str | None = None     # extracted official PS4 PS1-emulator app (your own)
    disc_template: str | None = None # e.g. "image/disc{n:02d}.bin"; auto-detected if None
    ppfs: dict = field(default_factory=dict)  # disc index (0-based) -> PPF path
    cover: str | None = None
    pkg_tool: str | None = None      # PkgTool.Core.exe or orbis-pub-cmd.exe
    publisher: str = "UP9000"
    keep_staging: bool = False
    bios: list = field(default_factory=list)      # built-in player only: scph*.bin to include
    options: dict = field(default_factory=dict)   # built-in player only: core option overrides
    cheats: str | None = None                     # built-in player only: RetroArch .cht file


def log_default(msg):
    print(msg)


# ------------------------------------------------------------- donor ---------

def detect_disc_template(donor_dir: str) -> tuple[str, list[str]]:
    """Find the donor's disc image(s); return (template, rel paths to drop)."""
    found = []
    for root, _, files in os.walk(donor_dir):
        for f in files:
            p = os.path.join(root, f)
            if f.lower().endswith(DISC_EXTS) and os.path.getsize(p) >= MIN_DISC_SIZE:
                found.append(os.path.relpath(p, donor_dir).replace("\\", "/"))
    if not found:
        raise RuntimeError("No disc image (>8 MB .bin/.iso/.img) found in the donor folder. "
                           "Set the disc path template manually, e.g. image/disc{n:02d}.bin")
    found.sort()
    first = found[0]
    m = re.match(r"^(.*?)(0?1)(\.\w+)$", first)
    if m:
        width = len(m.group(2))
        tmpl = m.group(1) + ("{n:0%dd}" % width if width > 1 else "{n}") + m.group(3)
    else:
        if len(found) > 1:
            raise RuntimeError(f"Several disc images in donor ({found}); set the template manually.")
        tmpl = first
    return tmpl, found


def _copy_tree(src, dst, skip_rel: set, log):
    for root, dirs, files in os.walk(src):
        rel_root = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel_root), exist_ok=True)
        for f in files:
            rel = os.path.normpath(os.path.join(rel_root, f)).replace("\\", "/")
            if rel in skip_rel:
                continue
            shutil.copy2(os.path.join(root, f), os.path.join(dst, rel))


# ------------------------------------------------------------- gp4 -----------

def write_gp4(app_dir: str, gp4_path: str, content_id: str) -> None:
    files, dirs = [], set()
    for root, ds, fs in os.walk(app_dir):
        for f in sorted(fs):
            full = os.path.join(root, f)
            rel = os.path.relpath(full, app_dir).replace("\\", "/")
            files.append((rel, full))
            parent = os.path.dirname(rel)
            while parent:
                dirs.add(parent)
                parent = os.path.dirname(parent)
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def dir_xml(prefix: str, indent: str) -> str:
        kids = sorted(d for d in dirs if os.path.dirname(d) == prefix)
        out = ""
        for d in kids:
            name = d.rsplit("/", 1)[-1]
            inner = dir_xml(d, indent + "  ")
            if inner:
                out += f"{indent}<dir targ_name={quoteattr(name)}>\n{inner}{indent}</dir>\n"
            else:
                out += f"{indent}<dir targ_name={quoteattr(name)} />\n"
        return out

    file_xml = "".join(f"    <file targ_path={quoteattr(r)} orig_path={quoteattr(o)} />\n" for r, o in files)
    xml = f"""<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<psproject fmt="gp4" version="1000">
  <volume>
    <volume_type>pkg_ps4_app</volume_type>
    <volume_id>PS4VOLUME</volume_id>
    <volume_ts>{ts}</volume_ts>
    <package content_id="{content_id}" passcode="00000000000000000000000000000000" storage_type="digital50" app_type="full" />
    <chunk_info chunk_count="1" scenario_count="1">
      <chunks>
        <chunk id="0" layer_no="0" label="Chunk #0" />
      </chunks>
      <scenarios default_id="0">
        <scenario id="0" type="sp" initial_chunk_count="1" label="Scenario #0">0</scenario>
      </scenarios>
    </chunk_info>
  </volume>
  <files img_no="0">
{file_xml}  </files>
  <rootdir>
{dir_xml("", "    ")}  </rootdir>
</psproject>
"""
    with open(gp4_path, "w", encoding="utf-8") as fh:
        fh.write(xml)


def run_pkg_tool(tool: str, gp4: str, out_dir: str, log) -> None:
    name = os.path.basename(tool).lower()
    if "orbis-pub" in name:
        cmd = [tool, "img_create", "--oformat", "pkg", "--skip_digest", gp4, out_dir]
    else:  # LibOrbisPkg PkgTool / PkgTool.Core
        cmd = [tool, "pkg_build", gp4, out_dir]
    log("Running: " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    env = dict(os.environ, DOTNET_ROLL_FORWARD="Major")   # PkgTool targets .NET Core 3.0
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env=env)
    for line in (proc.stdout + proc.stderr).splitlines():
        if line.strip():
            log("  " + line)
    if proc.returncode != 0:
        err = RuntimeError(f"PKG tool failed (exit {proc.returncode})")
        err.output = proc.stdout + proc.stderr
        raise err


# ------------------------------------------------------------- main ----------

def validate(job: Job) -> list[str]:
    errs = []
    if not job.cues:
        errs.append("Add at least one disc (.cue or .chd).")
    for c in job.cues:
        if not os.path.isfile(c):
            errs.append(f"Missing disc file: {c}")
        elif not c.lower().endswith((".cue", ".chd")):
            errs.append(f"Not a .cue or .chd: {c}")
    if not TITLE_ID_RE.match(job.title_id or ""):
        errs.append("Title ID must be 4 capital letters + 5 digits, e.g. SLUS00594.")
    if not job.title.strip():
        errs.append("Title is empty.")
    if job.donor_dir and not os.path.isdir(job.donor_dir):
        errs.append("Donor folder does not exist.")
    if job.pkg_tool and not os.path.isfile(job.pkg_tool):
        errs.append("PKG tool path does not exist.")
    if job.pkg_tool and not job.donor_dir:
        errs.append("Building a PKG needs a donor emulator folder.")
    if is_player(job.donor_dir):
        miss = ensure_player_modules(job.donor_dir)
        if miss:
            errs.append("The player is missing " + ", ".join(miss) + ". Install the OpenOrbis toolchain "
                        "and set OO_PS4_TOOLCHAIN so the app can copy them from its samples.")
    return errs


def build(job: Job, log=log_default, progress=lambda p: None) -> dict:
    errs = validate(job)
    if errs:
        raise ValueError("\n".join(errs))
    content_id = sfo.make_content_id(job.title_id, job.publisher)
    job.out_dir = os.path.abspath(job.out_dir)   # the .gp4 must hold absolute paths
    work = os.path.join(job.out_dir, f"{job.title_id}_build")
    app = os.path.join(work, "app")
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(app)
    result = {"content_id": content_id, "work_dir": work}

    # 1. donor
    tmpl = job.disc_template
    player = is_player(job.donor_dir)
    if player:
        tmpl = "game/disc{n}.bin"
        _copy_tree(job.donor_dir, app, {PLAYER_MARKER}, log)
        log("Using the built-in PS1 player (PCSX ReARMed).")
    elif job.donor_dir:
        drop = []
        if not tmpl:
            tmpl, drop = detect_disc_template(job.donor_dir)
            log(f"Donor disc path: {tmpl}  (replacing {len(drop)} image(s))")
        else:
            for n in range(1, 9):
                drop.append(tmpl.format(n=n))
        _copy_tree(job.donor_dir, app, set(drop), log)
        log("Copied donor emulator files.")
    else:
        tmpl = tmpl or "image/disc{n:02d}.bin"
        log("No donor set: building image + assets only (no PKG).")

    # 2. discs (+ PPF)
    n_discs = len(job.cues)
    for i, cue in enumerate(job.cues):
        if cue.lower().endswith(".chd"):
            # CHD: compressed image the built-in player reads directly; copied as-is
            if not player:
                raise ValueError("CHD images need the built-in player (Standalone PKG) or RetroArch mode. "
                                 "For a Sony donor, convert the CHD to BIN/CUE first.")
            gdir = os.path.join(app, "game")
            os.makedirs(gdir, exist_ok=True)
            name = f"disc{i + 1}.chd"
            log(f"Disc {i + 1}/{n_discs}: {os.path.basename(cue)} (CHD, "
                f"{os.path.getsize(cue) / 2**20:.0f} MB)")
            shutil.copyfile(cue, os.path.join(gdir, name))
            progress((i + 1) / n_discs)
            result.setdefault("cues", []).append(name)
            continue
        d = discmod.parse_cue(cue)
        rel = tmpl.format(n=i + 1)
        dst_dir = os.path.join(app, os.path.dirname(rel))
        base = os.path.splitext(os.path.basename(rel))[0]
        log(f"Disc {i + 1}/{n_discs}: {os.path.basename(cue)} "
            f"({len(d.tracks)} track(s), {len(d.files)} file(s))")
        bin_path = discmod.copy_disc(d, dst_dir, base,
                                     lambda p, i=i: progress((i + p * 0.7) / n_discs))
        want_ext = os.path.splitext(rel)[1]
        if not bin_path.endswith(want_ext):
            final = os.path.join(dst_dir, base + want_ext)
            os.replace(bin_path, final)
            bin_path = final
        if i in job.ppfs and job.ppfs[i]:
            info = ppfmod.ppf_info(job.ppfs[i])
            log(f"  Applying PPF {info['version']}: {info['description'] or os.path.basename(job.ppfs[i])}")
            n = ppfmod.apply_ppf(bin_path, job.ppfs[i],
                                 lambda p, i=i: progress((i + 0.7 + p * 0.3) / n_discs))
            log(f"  Patched {n} records.")
        # the built-in player always boots from a CUE; other donors only need one for audio tracks
        if player:
            cue_dst = os.path.join(dst_dir, base + ".cue")
            if d.is_single_bin:
                txt = open(d.cue_path, encoding="utf-8", errors="replace").read()
                txt = re.sub(r'FILE\s+".*?"', f'FILE "{os.path.basename(bin_path)}"', txt, count=1)
                with open(cue_dst, "w", encoding="utf-8") as fh:
                    fh.write(txt)
            result.setdefault("cues", []).append(os.path.basename(cue_dst))
        elif len(d.tracks) > 1:
            src_cue = d.cue_path if d.is_single_bin else os.path.join(dst_dir, base + ".cue")
            if d.is_single_bin:
                txt = open(src_cue, encoding="utf-8", errors="replace").read()
                txt = re.sub(r'FILE\s+".*?"', f'FILE "{os.path.basename(bin_path)}"', txt, count=1)
                with open(os.path.join(dst_dir, base + ".cue"), "w", encoding="utf-8") as fh:
                    fh.write(txt)
        gid = discmod.detect_game_id(bin_path)
        if gid:
            log(f"  Game ID on disc: {gid}")
            result.setdefault("game_ids", []).append(gid)

    # 2b. built-in player: launch.txt, multi-disc playlist, optional BIOS
    if player:
        gdir = os.path.join(app, "game")
        cues = result.get("cues", [])
        if len(cues) > 1:
            with open(os.path.join(gdir, "game.m3u"), "w", encoding="utf-8") as fh:
                fh.write("\n".join(cues) + "\n")
            launch = "game.m3u"
        else:
            launch = cues[0]
        lines = [f"file={launch}", f"id={job.title_id}"]
        lines += [f"{k}={v}" for k, v in job.options.items()]
        with open(os.path.join(gdir, "launch.txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
        log(f"launch.txt -> {launch} (saves in /data/ps1-to-ps4/{job.title_id}/)")
        if job.cheats and os.path.isfile(job.cheats):
            # fallback copy; the player prefers /data/ps1-to-ps4/<id>/cheats.cht (FTP-updatable)
            from . import cheats as cheatmod
            n, dropped = cheatmod.write_clean_cht(job.cheats, os.path.join(gdir, "cheats.cht"))
            if n:
                log(f"Cheats included: {n} (touchpad + Square in game)"
                    + (f", {dropped} placeholder codes left out" if dropped else ""))
            else:
                os.remove(os.path.join(gdir, "cheats.cht"))
        for b in job.bios or []:
            bdir = os.path.join(app, "bios")
            os.makedirs(bdir, exist_ok=True)
            shutil.copyfile(b, os.path.join(bdir, os.path.basename(b).lower()))
            log(f"BIOS included: {os.path.basename(b).lower()}")

    # 3. sce_sys
    sce = os.path.join(app, "sce_sys")
    os.makedirs(sce, exist_ok=True)
    sfo_path = os.path.join(sce, "param.sfo")
    if os.path.isfile(sfo_path):
        entries = sfo.patch_sfo(sfo.read_sfo(sfo_path), job.title, job.title_id, content_id)
        log("Patched donor param.sfo.")
    else:
        entries = sfo.default_ps4_sfo(job.title, job.title_id, content_id)
        log("Wrote new param.sfo.")
    sfo.write_sfo(entries, sfo_path)
    art.make_icon(job.cover, job.title, os.path.join(sce, "icon0.png"))
    art.make_background(job.cover, job.title, os.path.join(sce, "pic1.png"))
    if os.path.isfile(os.path.join(sce, "pic0.png")):
        art.make_background(job.cover, job.title, os.path.join(sce, "pic0.png"))
    log("Made icon0.png / pic1.png.")

    # 4. gp4 + pkg
    gp4 = os.path.join(work, f"{job.title_id}.gp4")
    write_gp4(app, gp4, content_id)
    result["gp4"] = gp4
    log(f"Wrote project: {gp4}")
    if job.pkg_tool:
        partial = os.path.join(job.out_dir, content_id + ".pkg")
        # LibOrbisPkg bug (found by decompiling PkgBuilder.BuildPkg): it reserves the PlayGo
        # chunk-hash file from an estimate that aligns the PKG *body* (the sce_sys entries:
        # icon0.png, pic1.png, ...) to 512 KB, but checks it against the real body size. When
        # the real body lands past that boundary it throws "Playgo Chunk hash file was not
        # allocated enough space". Game data can't fix it (both sides include it); shrinking
        # the body can, so retry with pic1.png re-saved with fewer colours (same 1920x1080).
        for colors in (0, 256, 64, 16):
            if colors:
                pic1 = os.path.join(sce, "pic1.png")
                art.reduce_colors(pic1, colors)
                write_gp4(app, gp4, content_id)
                log(f"Retrying with pic1.png at {colors} colours "
                    f"({os.path.getsize(pic1) // 1024} KB) for the PkgTool PlayGo size bug")
            try:
                run_pkg_tool(job.pkg_tool, gp4, job.out_dir, log)
                break
            except RuntimeError as e:
                if os.path.isfile(partial):
                    os.remove(partial)   # never leave a half-written PKG behind
                if "Playgo Chunk hash" not in getattr(e, "output", "") or colors == 16:
                    raise
        pkgs = [os.path.join(job.out_dir, f) for f in os.listdir(job.out_dir)
                if f.lower().endswith(".pkg") and content_id in f]
        result["pkg"] = pkgs[0] if pkgs else None
        log(f"PKG: {result['pkg'] or '(tool finished, check output folder)'}")
        if not job.keep_staging and result.get("pkg"):
            shutil.rmtree(work, ignore_errors=True)
            result["work_dir"] = None
    progress(1.0)
    return result
