"""PPF 1.0 / 2.0 / 3.0 patch applier (patches a file in place)."""
from __future__ import annotations

DIZ_BEGIN = b"@BEGIN_FILE_ID.DIZ"


class PPFError(Exception):
    pass


def ppf_info(ppf_path: str) -> dict:
    with open(ppf_path, "rb") as fh:
        head = fh.read(60)
    if head[:3] != b"PPF":
        raise PPFError("Not a PPF file")
    return {
        "version": head[3:5].decode("ascii", "replace"),
        "description": head[6:56].decode("latin-1").strip(" \x00"),
    }


def apply_ppf(target_path: str, ppf_path: str, progress=None) -> int:
    """Apply PPF to target_path in place. Returns number of records written."""
    with open(ppf_path, "rb") as fh:
        data = fh.read()
    if data[:3] != b"PPF":
        raise PPFError("Not a PPF file")
    ver = data[5]  # encoding method byte: 0=PPF1, 1=PPF2, 2=PPF3

    end = len(data)
    diz = data.rfind(DIZ_BEGIN)
    if diz != -1 and ver >= 1:
        end = diz

    undo = False
    if ver == 0:
        pos, off_size = 56, 4
    elif ver == 1:
        pos, off_size = 56 + 4 + 1024, 4
    elif ver == 2:
        blockcheck, undo = data[57], bool(data[58])
        pos, off_size = 60 + (1024 if blockcheck else 0), 8
    else:
        raise PPFError(f"Unsupported PPF encoding {ver}")

    if ver == 2 and data[57]:
        _check_block(target_path, data[60:60 + 1024], image_type=data[56])
    elif ver == 1:
        _check_block(target_path, data[60:60 + 1024], image_type=0)

    count = 0
    span = max(1, end - pos)
    start = pos
    with open(target_path, "r+b") as out:
        while pos < end:
            if pos + off_size + 1 > end:
                break
            off = int.from_bytes(data[pos:pos + off_size], "little")
            pos += off_size
            ln = data[pos]
            pos += 1
            chunk = data[pos:pos + ln]
            if len(chunk) != ln:
                raise PPFError("Truncated PPF record")
            pos += ln
            if undo:
                pos += ln
            out.seek(off)
            out.write(chunk)
            count += 1
            if progress and count % 4096 == 0:
                progress((pos - start) / span)
    if progress:
        progress(1.0)
    return count


def _check_block(target_path: str, block: bytes, image_type: int) -> None:
    """PPF2/3 store 1024 bytes of the original image (offset 0x9320 for BIN)."""
    off = 0x80A0 if image_type == 1 else 0x9320
    with open(target_path, "rb") as fh:
        fh.seek(off)
        cur = fh.read(1024)
    if len(block) == 1024 and cur != block:
        raise PPFError("Validation block mismatch: this patch is for a different image "
                       "(or the image is already patched).")

