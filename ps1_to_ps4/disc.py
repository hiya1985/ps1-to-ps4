"""PS1 disc image handling: CUE parsing, multi-track merge, game ID detection."""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field

RAW_SECTOR = 2352
MSF_FRAMES = 75


@dataclass
class Track:
    number: int
    mode: str               # AUDIO, MODE1/2352, MODE2/2352 ...
    file: str               # absolute path of the BIN this track lives in
    indexes: dict = field(default_factory=dict)  # index no -> frame offset inside its file
    pregap: int = 0         # PREGAP frames (not stored in file)


@dataclass
class Disc:
    cue_path: str
    tracks: list
    files: list             # unique BIN paths in order

    @property
    def is_single_bin(self) -> bool:
        return len(self.files) == 1

    @property
    def data_bin(self) -> str:
        return self.tracks[0].file


def msf_to_frames(msf: str) -> int:
    m, s, f = (int(x) for x in msf.split(":"))
    return (m * 60 + s) * MSF_FRAMES + f


def frames_to_msf(frames: int) -> str:
    m, rem = divmod(frames, 60 * MSF_FRAMES)
    s, f = divmod(rem, MSF_FRAMES)
    return f"{m:02d}:{s:02d}:{f:02d}"


def parse_cue(cue_path: str) -> Disc:
    base = os.path.dirname(os.path.abspath(cue_path))
    tracks, files, cur_file, cur = [], [], None, None
    with open(cue_path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            up = line.upper()
            if up.startswith("FILE"):
                m = re.match(r'FILE\s+"(.+)"\s+\w+', line, re.I) or re.match(r"FILE\s+(\S+)\s+\w+", line, re.I)
                if not m:
                    raise ValueError(f"Bad FILE line: {line}")
                cur_file = os.path.join(base, m.group(1))
                if not os.path.isfile(cur_file):
                    raise FileNotFoundError(f"CUE references missing file: {cur_file}")
                files.append(cur_file)
            elif up.startswith("TRACK"):
                parts = line.split()
                cur = Track(int(parts[1]), parts[2].upper(), cur_file)
                tracks.append(cur)
            elif up.startswith("INDEX") and cur:
                parts = line.split()
                cur.indexes[int(parts[1])] = msf_to_frames(parts[2])
            elif up.startswith("PREGAP") and cur:
                cur.pregap = msf_to_frames(line.split()[1])
    if not tracks:
        raise ValueError("CUE has no tracks")
    return Disc(os.path.abspath(cue_path), tracks, files)


def merge_bins(disc: Disc, out_dir: str, name: str, progress=None) -> str:
    """Merge a multi-BIN disc into one BIN + CUE. Returns new CUE path."""
    os.makedirs(out_dir, exist_ok=True)
    out_bin = os.path.join(out_dir, name + ".bin")
    out_cue = os.path.join(out_dir, name + ".cue")
    offsets, pos = {}, 0
    total = sum(os.path.getsize(f) for f in disc.files)
    done = 0
    with open(out_bin, "wb") as out:
        for f in disc.files:
            offsets[f] = pos // RAW_SECTOR
            with open(f, "rb") as src:
                while chunk := src.read(8 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done / total)
            pos += os.path.getsize(f)
    lines = [f'FILE "{os.path.basename(out_bin)}" BINARY']
    for t in disc.tracks:
        lines.append(f"  TRACK {t.number:02d} {t.mode}")
        if t.pregap:
            lines.append(f"    PREGAP {frames_to_msf(t.pregap)}")
        for idx, fr in sorted(t.indexes.items()):
            lines.append(f"    INDEX {idx:02d} {frames_to_msf(fr + offsets[t.file])}")
    with open(out_cue, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return out_cue


# ---------------------------------------------------------------- ISO9660 ---

def _user_data(raw: bytes) -> bytes:
    """Return the 2048 user bytes of a raw 2352 sector (Mode1 or Mode2 Form1)."""
    mode = raw[15]
    return raw[16:16 + 2048] if mode == 1 else raw[24:24 + 2048]


def read_sector(fh, lba: int) -> bytes:
    fh.seek(lba * RAW_SECTOR)
    raw = fh.read(RAW_SECTOR)
    if len(raw) < RAW_SECTOR:
        raise ValueError("Sector beyond end of image")
    return _user_data(raw)


def _find_in_dir(fh, lba: int, size: int, wanted: str):
    wanted = wanted.upper()
    for i in range((size + 2047) // 2048):
        data = read_sector(fh, lba + i)
        p = 0
        while p < 2048:
            ln = data[p]
            if ln == 0:
                break
            rec = data[p:p + ln]
            name_len = rec[32]
            name = rec[33:33 + name_len].decode("ascii", "replace").split(";")[0].upper()
            if name == wanted:
                return int.from_bytes(rec[2:6], "little"), int.from_bytes(rec[10:14], "little")
            p += ln
    return None


def read_file(bin_path: str, iso_path: str) -> bytes | None:
    """Read a file (e.g. 'SYSTEM.CNF') from the ISO9660 FS of a raw PS1 BIN."""
    with open(bin_path, "rb") as fh:
        pvd = read_sector(fh, 16)
        if pvd[1:6] != b"CD001":
            return None
        root = pvd[156:156 + 34]
        lba, size = int.from_bytes(root[2:6], "little"), int.from_bytes(root[10:14], "little")
        parts = [p for p in re.split(r"[\\/]", iso_path) if p]
        for i, part in enumerate(parts):
            hit = _find_in_dir(fh, lba, size, part)
            if not hit:
                return None
            lba, size = hit
        out = bytearray()
        for i in range((size + 2047) // 2048):
            out += read_sector(fh, lba + i)
        return bytes(out[:size])


def detect_game_id(bin_path: str) -> str | None:
    """Return the serial like 'SLPS01234' from SYSTEM.CNF (or PSX.EXE fallback)."""
    cnf = read_file(bin_path, "SYSTEM.CNF")
    if cnf:
        m = re.search(rb"BOOT\s*=\s*cdrom:\\?\\?([^;\r\n]+)", cnf, re.I)
        if m:
            exe = m.group(1).decode("ascii", "replace").split("\\")[-1]
            sid = re.sub(r"[^A-Za-z0-9]", "", exe).upper()
            m2 = re.match(r"([A-Z]{4})(\d{5})", sid)
            if m2:
                return m2.group(1) + m2.group(2)
    return None


_TITLES: dict | None = None


def lookup_title(serial: str | None) -> str | None:
    """Game name for a serial like 'SCPS10048', from a ps1.idlst title list if one is on
    this PC (PSX-FPKG ships one: lines like  SCPS-10048 "Game Name")."""
    global _TITLES
    if not serial:
        return None
    if _TITLES is None:
        _TITLES = {}
        import glob
        home = os.path.expanduser("~")
        pats = [os.path.join(home, d, "**", "ps1.idlst") for d in ("Downloads", "Desktop", "Documents")]
        for pat in pats:
            for path in glob.glob(pat, recursive=True)[:1]:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        m = re.match(r'\s*([A-Z]{4})-?(\d{5})\s+"(.+)"', line)
                        if m:
                            _TITLES.setdefault(m.group(1) + m.group(2), m.group(3))
                break
    name = _TITLES.get(serial.upper())
    if name:
        name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name)   # drop "[Playstation The Best]" style tags
    return name


def copy_disc(disc: Disc, out_dir: str, name: str, progress=None) -> str:
    """Copy (or merge) a disc into out_dir as a single BIN. Returns BIN path."""
    if disc.is_single_bin:
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, name + ".bin")
        shutil.copyfile(disc.data_bin, dst)
        if progress:
            progress(1.0)
        return dst
    cue = merge_bins(disc, out_dir, name, progress)
    return cue[:-4] + ".bin"
