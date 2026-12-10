"""Entry point: no args -> GUI; otherwise CLI.

  python -m ps1_to_ps4                       # open the app
  python -m ps1_to_ps4 info game.cue         # show disc info
  python -m ps1_to_ps4 build game.cue --title "My Game" --out OUT [--ppf p.ppf]
                     [--donor DIR] [--pkg-tool PkgTool.Core.exe] [--title-id SLUS00001]
                     [--cover img.png] [--ps4 192.168.1.50]
"""
import argparse
import os
import sys

from . import builder, disc, ftp, retroarch


def cli(argv):
    ap = argparse.ArgumentParser(prog="ps1-to-ps4")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("info")
    i.add_argument("cue")
    b = sub.add_parser("build")
    b.add_argument("cue", nargs="+", help="one .cue per disc, in order")
    b.add_argument("--title", required=True)
    b.add_argument("--title-id")
    b.add_argument("--out", required=True)
    b.add_argument("--ppf", action="append", default=[], help="PPF for disc N (repeat in disc order)")
    b.add_argument("--cover")
    b.add_argument("--donor")
    b.add_argument("--disc-template")
    b.add_argument("--pkg-tool")
    b.add_argument("--ps4", help="PS4 IP: upload via GoldHEN FTP")
    b.add_argument("--keep-staging", action="store_true")
    r = sub.add_parser("retroarch", help="prepare game for RetroArch on PS4 (no donor needed)")
    r.add_argument("cue", nargs="+")
    r.add_argument("--title", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--ppf", action="append", default=[])
    r.add_argument("--bios", action="append", default=[])
    r.add_argument("--cover")
    r.add_argument("--core", default=list(retroarch.CORES)[0], choices=list(retroarch.CORES))
    r.add_argument("--remote", default=retroarch.DEFAULT_REMOTE)
    r.add_argument("--ps4", help="PS4 IP: upload via GoldHEN FTP")
    bt = sub.add_parser("batch", help="build one standalone PKG per game for a whole folder (.chd/.cue)")
    bt.add_argument("folder")
    bt.add_argument("--out", required=True)
    bt.add_argument("--bios", action="append", default=[])
    bt.add_argument("--only", action="append", default=[], help="only games whose name contains this")
    bt.add_argument("--rebuild", action="store_true", help="rebuild games that already have a PKG")
    bt.add_argument("--list", action="store_true", help="just list the games found")
    bt.add_argument("--no-covers", action="store_true", help="don't download box art or cheats")
    bt.add_argument("--with-cheats", action="store_true", help="only build games that have cheats")
    bt.add_argument("--cheats", choices=["auto", "manual", "off"], default="auto",
                    help="auto: own .cht next to the game, else download; manual: own .cht only")
    sc = sub.add_parser("send-cheats", help="upload cheat files to the PS4 (no PKG rebuild needed)")
    sc.add_argument("folder", help="the games folder (same as for batch)")
    sc.add_argument("--out", required=True, help="the PKG output folder (holds the cheats cache)")
    sc.add_argument("--ps4", required=True)
    sc.add_argument("--cheats", choices=["auto", "manual"], default="auto")
    sd = sub.add_parser("send", help="upload every .pkg in a folder to the PS4 (GoldHEN FTP)")
    sd.add_argument("folder")
    sd.add_argument("--ps4", required=True)
    sd.add_argument("--remote", default="/data/pkg")
    a = ap.parse_args(argv)

    if a.cmd == "send-cheats":
        from . import batch
        batch.send_cheats(a.folder, a.out, a.ps4, mode=a.cheats)
        return 0

    if a.cmd == "send":
        import ftplib
        import time
        pkgs = sorted(f for f in os.listdir(a.folder) if f.lower().endswith(".pkg"))
        f = ftplib.FTP()
        f.connect(a.ps4, 2121, timeout=15)
        f.login()
        have = {}
        try:
            lines = []
            f.retrlines("LIST " + a.remote, lines.append)
            for ln in lines:
                p = ln.split(None, 8)
                if len(p) == 9:
                    have[p[8]] = int(p[4])
        except ftplib.error_perm:
            pass
        f.quit()
        total = len(pkgs)
        t0 = time.time()
        sent = 0
        for n, name in enumerate(pkgs, 1):
            path = os.path.join(a.folder, name)
            size = os.path.getsize(path)
            if have.get(name) == size:
                print(f"[{n}/{total}] {name}: already on the PS4, skipping", flush=True)
                continue
            t = time.time()
            for attempt in range(3):
                try:
                    ftp.upload(path, a.ps4, remote_dir=a.remote, log=lambda m: None)
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"    retry {attempt + 1}: {e}", flush=True)
                    time.sleep(5)
            else:
                print(f"[{n}/{total}] {name}: FAILED", flush=True)
                continue
            sent += 1
            print(f"[{n}/{total}] {name}: {size / 2**20:.0f} MB in {time.time() - t:.0f}s", flush=True)
        print(f"Done: {sent} sent in {(time.time() - t0) / 60:.1f} min", flush=True)
        return 0

    if a.cmd == "batch":
        from . import batch
        if a.list:
            for g in batch.scan(a.folder):
                print(f"{g.title_id}  {len(g.discs)} disc(s)  {g.title}")
            return 0
        res = batch.build_all(a.folder, a.out, bios=a.bios, skip_existing=not a.rebuild, only=a.only,
                              box_art=not a.no_covers, with_cheats_only=a.with_cheats,
                              cheat_mode=a.cheats)
        return 1 if res["failed"] else 0

    if a.cmd == "retroarch":
        res = retroarch.prepare(a.cue, a.title, a.out, ppfs=dict(enumerate(a.ppf)), bios=a.bios,
                                cover=a.cover, core=a.core, remote_base=a.remote)
        if a.ps4:
            ftp.upload_tree(res["root"], a.ps4, a.remote)
        print(res)
        return 0

    if a.cmd == "info":
        d = disc.parse_cue(a.cue)
        print(f"Tracks: {len(d.tracks)}  Files: {len(d.files)}")
        for t in d.tracks:
            print(f"  {t.number:02d} {t.mode:<11} {os.path.basename(t.file)}")
        print("Game ID:", disc.detect_game_id(d.data_bin) or "unknown")
        return 0

    tid = a.title_id or disc.detect_game_id(disc.parse_cue(a.cue[0]).data_bin)
    if not tid:
        sys.exit("Could not detect a game ID; pass --title-id XXXX00000")
    job = builder.Job(cues=a.cue, title=a.title, title_id=tid.upper(), out_dir=a.out,
                      donor_dir=a.donor, disc_template=a.disc_template,
                      ppfs={n: p for n, p in enumerate(a.ppf)}, cover=a.cover,
                      pkg_tool=a.pkg_tool, keep_staging=a.keep_staging)
    os.makedirs(a.out, exist_ok=True)
    last = [-1]

    def prog(p):
        pct = int(p * 100)
        if pct // 10 != last[0]:
            last[0] = pct // 10
            print(f"  {pct}%")

    res = builder.build(job, print, prog)
    if a.ps4 and res.get("pkg"):
        ftp.upload(res["pkg"], a.ps4)
    print(res)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli(sys.argv[1:]))
    from .gui import main
    main()
