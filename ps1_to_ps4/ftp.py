"""Send a PKG to the PS4 over GoldHEN's FTP server."""
from __future__ import annotations

import ftplib
import os


def upload(pkg_path: str, host: str, port: int = 2121, remote_dir: str = "/data/pkg",
           log=print, progress=lambda p: None) -> str:
    size = os.path.getsize(pkg_path)
    sent = 0
    with ftplib.FTP() as ftp:
        ftp.connect(host, port, timeout=15)
        ftp.login()  # GoldHEN FTP is anonymous
        for part in [p for p in remote_dir.split("/") if p]:
            try:
                ftp.cwd(part)
            except ftplib.error_perm:
                ftp.mkd(part)
                ftp.cwd(part)
        name = os.path.basename(pkg_path)
        log(f"Uploading {name} to {host}:{port}{remote_dir} ...")

        def cb(block):
            nonlocal sent
            sent += len(block)
            progress(sent / size)

        with open(pkg_path, "rb") as fh:
            ftp.storbinary(f"STOR {name}", fh, blocksize=1 << 20, callback=cb)
    log("Upload done. Install it from GoldHEN's Package Installer (or Debug Settings).")
    return f"{remote_dir.rstrip('/')}/{name}"


def _cd_make(ftp, path: str):
    ftp.cwd("/")
    for part in [p for p in path.split("/") if p]:
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            ftp.mkd(part)
            ftp.cwd(part)


def upload_tree(local_root: str, host: str, remote_root: str, port: int = 2121,
                log=print, progress=lambda p: None, skip_existing_playlist: bool = False) -> int:
    """Mirror local_root into remote_root. The playlist is merged, not overwritten."""
    files = []
    for root, _, fs in os.walk(local_root):
        for f in fs:
            full = os.path.join(root, f)
            files.append((full, os.path.relpath(full, local_root).replace("\\", "/")))
    total = sum(os.path.getsize(f) for f, _ in files) or 1
    sent = 0
    with ftplib.FTP() as ftp:
        ftp.connect(host, port, timeout=15)
        ftp.login()
        log(f"Connected to {host}:{port}")
        for full, rel in files:
            rdir, name = os.path.split(f"{remote_root.rstrip('/')}/{rel}")
            _cd_make(ftp, rdir)
            if name.endswith(".lpl"):
                full = _merge_remote_playlist(ftp, name, full)
            log(f"  -> {rdir}/{name}")

            def cb(block):
                nonlocal sent
                sent += len(block)
                progress(min(1.0, sent / total))

            with open(full, "rb") as fh:
                ftp.storbinary(f"STOR {name}", fh, blocksize=1 << 20, callback=cb)
    log(f"Uploaded {len(files)} file(s).")
    return len(files)


def _merge_remote_playlist(ftp, name: str, local_path: str) -> str:
    """Download the PS4's playlist (if any) and add our entries to it."""
    import io
    import json
    buf = io.BytesIO()
    try:
        ftp.retrbinary(f"RETR {name}", buf.write)
        remote = json.loads(buf.getvalue().decode("utf-8"))
    except Exception:  # noqa: BLE001  (no playlist yet / unreadable)
        return local_path
    local = json.load(open(local_path, encoding="utf-8"))
    labels = {it.get("label") for it in local["items"]}
    remote["items"] = [it for it in remote.get("items", []) if it.get("label") not in labels] + local["items"]
    merged = local_path + ".merged"
    with open(merged, "w", encoding="utf-8") as fh:
        json.dump(remote, fh, indent=2)
    return merged
