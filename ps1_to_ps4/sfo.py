"""PARAM.SFO reader/writer (PS4 format)."""
from __future__ import annotations

import struct

FMT_UTF8_SPECIAL = 0x0004
FMT_UTF8 = 0x0204
FMT_INT32 = 0x0404

# max lengths used by Sony tools for common PS4 keys
MAX_LEN = {"TITLE": 128, "TITLE_ID": 12, "CONTENT_ID": 48, "CATEGORY": 4,
           "APP_VER": 8, "VERSION": 8, "FORMAT": 4}


def read_sfo(path_or_bytes) -> dict:
    data = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    if data[:4] != b"\x00PSF":
        raise ValueError("Not a PARAM.SFO")
    _, key_tab, data_tab, count = struct.unpack_from("<IIII", data, 4)
    out = {}
    for i in range(count):
        k_off, fmt, ln, mx, d_off = struct.unpack_from("<HHIII", data, 20 + i * 16)
        kend = data.index(b"\x00", key_tab + k_off)
        key = data[key_tab + k_off:kend].decode()
        raw = data[data_tab + d_off:data_tab + d_off + ln]
        if fmt == FMT_INT32:
            out[key] = (fmt, struct.unpack("<I", raw)[0], mx)
        elif fmt == FMT_UTF8:
            out[key] = (fmt, raw.rstrip(b"\x00").decode("utf-8", "replace"), mx)
        else:
            out[key] = (fmt, bytes(raw), mx)
    return out


def write_sfo(entries: dict, path: str | None = None) -> bytes:
    """entries: key -> (fmt, value, max_len) or plain str/int (auto)."""
    norm = {}
    for k, v in entries.items():
        if isinstance(v, tuple):
            norm[k] = v
        elif isinstance(v, int):
            norm[k] = (FMT_INT32, v, 4)
        else:
            norm[k] = (FMT_UTF8, str(v), MAX_LEN.get(k, max(4, (len(str(v).encode()) + 4) & ~3)))
    keys = sorted(norm)
    key_tab = bytearray()
    data_tab = bytearray()
    index = bytearray()
    for k in keys:
        fmt, val, mx = norm[k]
        if fmt == FMT_INT32:
            raw, ln, mx = struct.pack("<I", val), 4, 4
        elif fmt == FMT_UTF8:
            raw = val.encode("utf-8") + b"\x00"
            mx = max(mx, (len(raw) + 3) & ~3)
            ln = len(raw)
        else:
            raw = bytes(val)
            mx = max(mx, len(raw))
            ln = len(raw)
        index += struct.pack("<HHIII", len(key_tab), fmt, ln, mx, len(data_tab))
        key_tab += k.encode() + b"\x00"
        data_tab += raw.ljust(mx, b"\x00")
    while len(key_tab) % 4:
        key_tab += b"\x00"
    key_start = 20 + len(index)
    data_start = key_start + len(key_tab)
    blob = b"\x00PSF" + struct.pack("<IIII", 0x0101, key_start, data_start, len(keys)) + index + key_tab + data_tab
    if path:
        with open(path, "wb") as fh:
            fh.write(blob)
    return bytes(blob)


def make_content_id(title_id: str, publisher: str = "UP9000") -> str:
    label = (title_id + "0" * 16)[:16]
    return f"{publisher}-{title_id}_00-{label}"


def default_ps4_sfo(title: str, title_id: str, content_id: str) -> dict:
    return {
        "APP_TYPE": 1,
        "APP_VER": "01.00",
        "ATTRIBUTE": 0,
        "CATEGORY": "gd",
        "CONTENT_ID": content_id,
        "DOWNLOAD_DATA_SIZE": 0,
        "FORMAT": "obs",
        "PARENTAL_LEVEL": 1,
        "SYSTEM_VER": 0,
        "TITLE": title,
        "TITLE_ID": title_id,
        "VERSION": "01.00",
    }


def patch_sfo(src: dict, title: str, title_id: str, content_id: str) -> dict:
    """Keep donor keys, replace identity fields (incl. localized TITLE_xx)."""
    out = dict(src)
    out["TITLE"] = (FMT_UTF8, title, 128)
    for k in list(out):
        if k.startswith("TITLE_") and k != "TITLE_ID":
            out[k] = (FMT_UTF8, title, 128)
    out["TITLE_ID"] = (FMT_UTF8, title_id, 12)
    out["CONTENT_ID"] = (FMT_UTF8, content_id, 48)
    return out
