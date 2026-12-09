"""Find cheat addresses for YOUR version of a game by comparing save states.

The PS1's 2 MB of RAM is stored inside every PCSX ReARMed save state. Save a state with a
value you can see (money = 5), change it in the game (money = 40), save again: the address
that went 5 -> 40 is where the game keeps money. More states narrow it down further.

  python -m ps1_to_ps4 cheatfind fetch PSXC68245 cheatfind\\b.bin --ps4 <PS4 IP>
  python -m ps1_to_ps4 cheatfind search cheatfind\\a.bin=5 cheatfind\\b.bin=40
"""
from __future__ import annotations

import ftplib
import struct

RAM_OFFSET = 32 + 4 + 1 + 128 * 96 * 3      # state header, version, HLE flag, old screenshot
RAM_SIZE = 0x200000


def fetch_state(host: str, title_id: str, dest: str, slot: str = "state0.bin") -> str:
    """Download a save state from the PS4. Returns its timestamp."""
    f = ftplib.FTP()
    f.connect(host, 2121, timeout=30)
    f.login()
    path = f"/data/ps1-to-ps4/{title_id}/{slot}"
    stamp = f.sendcmd("MDTM " + path).split()[1]
    with open(dest, "wb") as fh:
        f.retrbinary("RETR " + path, fh.write)
    f.quit()
    return stamp


def load_ram(path: str) -> bytes:
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(b"STv4 PCSX"):
        raise ValueError(f"{path} is not a PCSX ReARMed save state")
    return data[RAM_OFFSET: RAM_OFFSET + RAM_SIZE]


FMT = {1: "<B", 2: "<H", 4: "<I"}


def search(pairs: list[tuple[str, int]], sizes=(2, 4, 1)) -> list[tuple[int, int]]:
    """pairs: [(state path, value seen in game), ...] -> [(address, size), ...]
    Address must hold each state's value. Values can also be stored as BCD-free decimal
    digits, but plain binary numbers cover most games."""
    rams = [(load_ram(p), v) for p, v in pairs]
    hits = []
    for size in sizes:
        if any(v >= 1 << (8 * size) for _, v in rams):
            continue
        fmt = FMT[size]
        first, v0 = rams[0]
        needle = struct.pack(fmt, v0)
        start = 0
        while True:
            a = first.find(needle, start)
            if a < 0:
                break
            start = a + 1
            if a % size:
                continue          # PS1 code reads aligned values
            if all(struct.unpack_from(fmt, ram, a)[0] == v for ram, v in rams[1:]):
                hits.append((a, size))
    return hits


def make_code(addr: int, size: int, value: int) -> str:
    """GameShark code that keeps `value` at `addr` (libretro .cht style, '+'-joined)."""
    if size == 1:
        return f"30{addr:06X}+00{value & 0xFF:02X}"
    if size == 2:
        return f"80{addr:06X}+{value & 0xFFFF:04X}"
    return f"80{addr:06X}+{value & 0xFFFF:04X}+80{addr + 2:06X}+{(value >> 16) & 0xFFFF:04X}"


DESC_MAX = 79      # the PS4 player keeps cheat names in char[80]


def clean_name(name: str) -> str:
    """Cheat name exactly as the PS4 player will see it, so cheats_on.txt matches:
    one line, no double quotes, at most DESC_MAX bytes (cut on a whole character)."""
    name = " ".join(name.replace('"', "'").split()) or "My cheat"
    raw = name.encode("utf-8")[:DESC_MAX]
    return raw.decode("utf-8", "ignore").rstrip()


def add_to_cht(cht_path: str, desc: str, code: str) -> None:
    """Put a cheat at the top of a .cht (replacing one with the same name)."""
    from .cheats import parse_cht
    entries = [e for e in parse_cht(cht_path) if e["desc"] != desc] if _exists(cht_path) else []
    entries.insert(0, {"desc": desc, "code": code})
    with open(cht_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"cheats = {len(entries)}\n\n")
        for i, e in enumerate(entries):
            d = e["desc"].replace('"', "'")
            fh.write(f'cheat{i}_desc = "{d}"\ncheat{i}_code = "{e["code"]}"\ncheat{i}_enable = false\n\n')


def _exists(p: str) -> bool:
    import os
    return os.path.isfile(p)


def cht_for_game(out_dir: str, title_id: str) -> str:
    """The .cht that send-cheats uses for this game (so a cheat you make isn't lost):
    your own .cht next to the game file if there is one, else the cached database file."""
    import os
    from . import batch, cheats
    info = batch.load_index(out_dir).get(title_id)
    if info:
        own = os.path.splitext(info["discs"][0])[0] + ".cht"
        if os.path.isfile(own):
            return own
        return cheats.cht_path(os.path.join(out_dir, "cheats"), info["key"])
    return cheats.cht_path(os.path.join(out_dir, "cheats"), title_id)


def send_game_cheats(host: str, title_id: str, cht_path: str, switch_on: str | None = None) -> int:
    """Upload one game's cheats (cleaned) to the PS4; optionally add a cheat to its
    switched-on list (keeping the others). Returns the number of usable cheats sent."""
    import io
    import os
    from .cheats import write_clean_cht
    clean = cht_path + ".clean"
    kept, _ = write_clean_cht(cht_path, clean)
    remote = f"/data/ps1-to-ps4/{title_id}"
    f = ftplib.FTP()
    f.connect(host, 2121, timeout=20)
    f.login()
    for d in ("/data/ps1-to-ps4", remote):
        try:
            f.mkd(d)
        except ftplib.error_perm:
            pass
    with open(clean, "rb") as fh:
        f.storbinary(f"STOR {remote}/cheats.cht", fh)
    os.remove(clean)
    if switch_on:
        cur = io.BytesIO()
        try:
            f.retrbinary(f"RETR {remote}/cheats_on.txt", cur.write)
        except ftplib.error_perm:
            pass
        names = [n for n in cur.getvalue().decode("utf-8", "replace").splitlines() if n.strip()]
        if switch_on not in names:
            names.append(switch_on)
        f.storbinary(f"STOR {remote}/cheats_on.txt", io.BytesIO(("\n".join(names) + "\n").encode()))
    f.quit()
    return kept


def list_ps4_games(host: str) -> list[str]:
    """Title IDs that have a folder in /data/ps1-to-ps4 (games that were started at least once)."""
    f = ftplib.FTP()
    f.connect(host, 2121, timeout=15)
    f.login()
    rows = []
    try:
        f.retrlines("LIST /data/ps1-to-ps4", rows.append)
    except ftplib.error_perm:
        rows = []          # folder not made yet: no game has been started
    f.quit()
    out = []
    for r in rows:
        p = r.split(None, 8)
        if len(p) == 9 and r.startswith("d") and p[8] not in (".", ".."):
            out.append(p[8])
    return sorted(out)
