"""ps1-to-ps4 desktop app (tkinter)."""
from __future__ import annotations

import glob
import json
import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import builder, disc as discmod, duckstation, ftp, retroarch

APP = "ps1-to-ps4"
SETTINGS = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP, "settings.json")


def load_settings() -> dict:
    try:
        with open(SETTINGS, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_settings(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        with open(SETTINGS, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=2)
    except OSError:
        pass


# Bright theme (shared with the Find cheat window)
BG, PANEL, FG, HINT, ACCENT, BORDER = "#f3f5f9", "#ffffff", "#1c2333", "#5e6b80", "#0070cc", "#c9d1de"


def apply_bright_theme(root) -> None:
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=BG)
    st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=BORDER,
                 lightcolor=BG, darkcolor=BORDER, font=("Segoe UI", 11))
    st.configure("TFrame", background=BG)
    st.configure("TLabel", background=BG, foreground=FG)
    st.configure("TLabelframe", background=BG, bordercolor=BORDER)
    st.configure("TLabelframe", padding=(10, 6))
    st.configure("TLabelframe.Label", background=BG, foreground=ACCENT, font=("Segoe UI Semibold", 12))
    st.configure("TEntry", fieldbackground=PANEL, foreground=FG, insertcolor=FG, bordercolor=BORDER)
    st.map("TEntry", bordercolor=[("focus", ACCENT)])
    st.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG)
    st.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])
    st.configure("TButton", background="#e7ebf2", foreground=FG, bordercolor=BORDER, padding=(10, 4))
    st.map("TButton", background=[("active", "#d9e3f2"), ("disabled", "#eef1f5")],
           foreground=[("disabled", "#9aa3b2")])
    st.configure("Accent.TButton", background=ACCENT, foreground="white",
                 font=("Segoe UI Semibold", 11), padding=(18, 6))
    st.map("Accent.TButton", background=[("active", "#1a85e0"), ("disabled", "#9fbfe0")],
           foreground=[("disabled", "#eef4fb")])
    st.configure("TCheckbutton", background=BG, foreground=FG)
    st.map("TCheckbutton", background=[("active", BG)])
    st.configure("TNotebook", background=BG, bordercolor=BORDER)
    st.configure("TNotebook.Tab", background="#e1e6ee", foreground=HINT, padding=(14, 5),
                 font=("Segoe UI Semibold", 10))
    st.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", ACCENT)])
    st.configure("Treeview", background=PANEL, foreground=FG, fieldbackground=PANEL, rowheight=28,
                 bordercolor=BORDER)
    st.map("Treeview", background=[("selected", "#cfe3fa")], foreground=[("selected", FG)])
    st.configure("Treeview.Heading", background="#e7ebf2", foreground=FG, font=("Segoe UI Semibold", 10))
    st.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#e1e6ee", bordercolor=BORDER)


def clean_title(name: str) -> str:
    name = re.sub(r"\s*[\(\[][^)\]]*(Disc|Track|USA|Europe|Japan|En,|Rev)[^)\]]*[\)\]]", "", name, flags=re.I)
    return name.strip()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        from . import __version__
        self.title(f"ps1-to-ps4 {__version__}  ·  PS1 → PS4 fPKG")
        # fit the screen (leave room for the taskbar), placed at the top-left
        h = min(840, self.winfo_screenheight() - 90)
        self.geometry(f"960x{h}+20+10")
        self.minsize(820, min(700, h))
        self.s = load_settings()
        self.discs: list[dict] = []   # {"cue":..., "ppf":...}
        self.last_pkg = None
        self._style()
        self._build()

    # ---------------------------------------------------------------- ui ---
    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        apply_bright_theme(self)

    def _path_row(self, parent, row, label, var, browse, tip=""):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=6, pady=3)
        ttk.Button(parent, text="Browse…", command=browse).grid(row=row, column=2, padx=6, pady=3)
        if tip:
            ttk.Label(parent, text=tip, foreground=HINT, font=("Segoe UI", 8)).grid(
                row=row + 1, column=1, columnspan=2, sticky="w", padx=6)

    def _build(self):
        pad = {"padx": 14, "pady": 7}

        # discs
        f1 = ttk.LabelFrame(self, text="1 · Game discs (.cue or .chd)")
        f1.pack(fill="x", **pad)
        self.tree = ttk.Treeview(f1, columns=("cue", "ppf"), show="headings", height=4)
        self.tree.heading("cue", text="Disc (.cue / .chd)")
        self.tree.heading("ppf", text="Patch (.ppf, optional)")
        self.tree.column("cue", width=460)
        self.tree.column("ppf", width=260)
        self.tree.grid(row=0, column=0, rowspan=4, sticky="ew", padx=6, pady=6)
        f1.columnconfigure(0, weight=1)
        for i, (t, c) in enumerate([("Add disc…", self.add_disc), ("Set patch…", self.set_ppf),
                                    ("Remove", self.remove_disc), ("Move up", self.move_up)]):
            ttk.Button(f1, text=t, command=c, width=12).grid(row=i, column=1, padx=6, pady=2)

        # game info
        f2 = ttk.LabelFrame(self, text="2 · Game info")
        f2.pack(fill="x", **pad)
        f2.columnconfigure(1, weight=1)
        self.v_title = tk.StringVar()
        self.v_tid = tk.StringVar()
        self.v_cover = tk.StringVar()
        ttk.Label(f2, text="Title").grid(row=0, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(f2, textvariable=self.v_title).grid(row=0, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Label(f2, text="Title ID").grid(row=1, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(f2, textvariable=self.v_tid, width=14).grid(row=1, column=1, sticky="w", padx=6)
        self._path_row(f2, 2, "Cover image", self.v_cover,
                       lambda: self._pick_file(self.v_cover, [("Images", "*.png *.jpg *.jpeg *.bmp *.webp")]),
                       "Optional. Used for the PS4 icon and background; a title card is drawn if empty.")

        # mode tabs
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="x", **pad)
        fr = ttk.Frame(self.nb)
        f3 = ttk.Frame(self.nb)
        self.nb.add(f3, text="  Standalone PKG (like PSX-FPKG)  ")
        self.nb.add(fr, text="  RetroArch on PS4  ")
        self.nb.select(1 if self.s.get("mode", "pkg") == "retroarch" else 0)

        fr.columnconfigure(1, weight=1)
        self.v_bios = tk.StringVar(value=self.s.get("bios", ""))
        self.v_core = tk.StringVar(value=self.s.get("core", list(retroarch.CORES)[0]))
        self.v_rbase = tk.StringVar(value=self.s.get("rbase", retroarch.DEFAULT_REMOTE))
        self._path_row(fr, 0, "PS1 BIOS", self.v_bios,
                       lambda: self._pick_file(self.v_bios, [("BIOS", "*.bin")]),
                       "e.g. scph1001.bin (US) / scph5500.bin (JP). Optional for PCSX ReARMed.")
        ttk.Label(fr, text="Core").grid(row=2, column=0, sticky="w", padx=6, pady=3)
        ttk.Combobox(fr, textvariable=self.v_core, values=list(retroarch.CORES), state="readonly").grid(
            row=2, column=1, sticky="ew", padx=6)
        ttk.Label(fr, text="RetroArch folder on PS4").grid(row=3, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(fr, textvariable=self.v_rbase).grid(row=3, column=1, sticky="ew", padx=6)
        ttk.Label(fr, text="Needs the RetroArch homebrew PKG installed on the PS4.",
                  foreground=HINT, font=("Segoe UI", 8)).grid(row=4, column=1, sticky="w", padx=6)

        f3.columnconfigure(1, weight=1)
        self.v_donor = tk.StringVar(value=self.s.get("donor") or builder.default_player_dir() or "")
        self.v_tmpl = tk.StringVar(value=self.s.get("template", ""))
        self.v_tool = tk.StringVar(value=self.s.get("tool") or builder.default_pkg_tool() or "")
        self.v_out = tk.StringVar(value=self.s.get("out", os.path.join(os.path.expanduser("~"), "Desktop", "PS4 PKGs")))
        self._path_row(f3, 0, "Emulator", self.v_donor, lambda: self._pick_dir(self.v_donor),
                       "Default: the built-in player (player\\out, PCSX ReARMed). Or a dumped official PS1 Classic you own.")
        ttk.Label(f3, text="Disc path").grid(row=2, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(f3, textvariable=self.v_tmpl).grid(row=2, column=1, sticky="ew", padx=6)
        ttk.Label(f3, text="blank = auto-detect", foreground=HINT).grid(row=2, column=2, sticky="w")
        self._path_row(f3, 3, "PKG tool", self.v_tool,
                       lambda: self._pick_file(self.v_tool, [("Programs", "*.exe")]),
                       "PkgTool.Core.exe (LibOrbisPkg) or orbis-pub-cmd.exe. Blank = build project folder only.")

        # output + ps4
        f4 = ttk.LabelFrame(self, text="3 · Output + send to PS4 (GoldHEN FTP, optional)")
        f4.pack(fill="x", **pad)
        f4.columnconfigure(1, weight=1)
        self._path_row(f4, 0, "Output folder", self.v_out, lambda: self._pick_dir(self.v_out))
        self.v_ip = tk.StringVar(value=self.s.get("ip", ""))
        self.v_send = tk.BooleanVar(value=self.s.get("send", False))
        row = ttk.Frame(f4)
        row.grid(row=1, column=0, columnspan=3, sticky="w")
        ttk.Label(row, text="PS4 IP").pack(side="left", padx=6, pady=4)
        ttk.Entry(row, textvariable=self.v_ip, width=16).pack(side="left", padx=6)
        ttk.Checkbutton(row, text="Upload to the PS4 after building", variable=self.v_send).pack(side="left", padx=10)
        crow = ttk.Frame(f4)
        crow.grid(row=2, column=0, columnspan=3, sticky="w")
        self.v_cheat = tk.StringVar(value=self.s.get("cheat_mode", "auto"))
        ttk.Label(crow, text="Cheats").pack(side="left", padx=6, pady=4)
        for val, txt in (("auto", "Auto (my list, else database)"), ("manual", "Manual (my list only)"),
                         ("off", "Off")):
            ttk.Radiobutton(crow, text=txt, value=val, variable=self.v_cheat).pack(side="left", padx=(6, 4))
        ttk.Button(crow, text="Edit cheats…", command=self.edit_cheats).pack(side="left", padx=(12, 0))

        # run
        f5 = ttk.Frame(self)
        f5.pack(fill="both", expand=True, **pad)
        top = ttk.Frame(f5)
        top.pack(fill="x")
        self.btn = ttk.Button(top, text="Build", style="Accent.TButton", command=self.start)
        self.btn.pack(side="left")
        ttk.Button(top, text="Test on PC (DuckStation)", command=self.test_pc).pack(side="left", padx=(8, 0))
        self.btn_batch = ttk.Button(top, text="Build whole folder…", command=self.start_batch)
        self.btn_batch.pack(side="left", padx=(8, 0))
        ttk.Button(top, text="Find cheat (memory search)…", command=self.find_cheat).pack(side="left", padx=(8, 0))
        self.prog = ttk.Progressbar(top, mode="determinate", maximum=1.0)
        self.prog.pack(side="left", fill="x", expand=True, padx=10)
        self.logbox = tk.Text(f5, height=10, bg=PANEL, fg=FG, insertbackground=FG, highlightthickness=1,
                              highlightbackground=BORDER, highlightcolor=BORDER,
                              relief="flat", font=("Consolas", 10))
        self.logbox.pack(fill="both", expand=True, pady=(8, 0))

    # ---------------------------------------------------------- actions ---
    def _pick_file(self, var, types):
        p = filedialog.askopenfilename(filetypes=types + [("All files", "*.*")])
        if p:
            var.set(p)

    def _pick_dir(self, var):
        p = filedialog.askdirectory()
        if p:
            var.set(p)

    def _refresh(self):
        self.tree.delete(*self.tree.get_children())
        for d in self.discs:
            self.tree.insert("", "end", values=(os.path.basename(d["cue"]),
                                                os.path.basename(d["ppf"]) if d["ppf"] else "—"))

    def add_disc(self):
        paths = filedialog.askopenfilenames(filetypes=[("PS1 discs", "*.cue *.chd"), ("CUE sheets", "*.cue"),
                                                       ("CHD images", "*.chd")])
        for p in paths:
            folder = os.path.dirname(p)
            stem = os.path.splitext(os.path.basename(p))[0]
            if p.lower().endswith(".chd"):
                from . import batch
                self.discs.append({"cue": p, "ppf": None})
                key = batch.game_key(os.path.basename(p))
                if not self.v_tid.get():
                    self.v_tid.set(batch.hashed_id(key, set()))
                if not self.v_title.get():
                    self.v_title.set(batch.short_title(key))
                continue
            try:
                d = discmod.parse_cue(p)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, f"{os.path.basename(p)}:\n{e}")
                continue
            ppf = os.path.join(folder, stem + ".ppf")
            self.discs.append({"cue": p, "ppf": ppf if os.path.isfile(ppf) else None})
            gid = discmod.detect_game_id(d.data_bin) if not self.v_tid.get() else None
            if gid:
                self.v_tid.set(gid)
                self.log(f"Detected game ID {gid}")
            if not self.v_title.get():
                known = discmod.lookup_title(gid)
                self.v_title.set(known or clean_title(stem))
            if not self.v_bios.get():
                hits = [b for b in glob.glob(os.path.join(folder, "**", "*.bin"), recursive=True)
                        if re.match(r"scph\d+\.bin$", os.path.basename(b), re.I)]
                if hits:
                    self.v_bios.set(hits[0])
            if not self.v_cover.get():
                for f in os.listdir(folder):
                    if f.lower().endswith((".png", ".jpg", ".jpeg")) and re.search(r"cover|title|front|box", f, re.I):
                        self.v_cover.set(os.path.join(folder, f))
                        break
        self._refresh()

    def _sel(self):
        s = self.tree.selection()
        return self.tree.index(s[0]) if s else None

    def set_ppf(self):
        i = self._sel()
        if i is None:
            return messagebox.showinfo(APP, "Select a disc first.")
        p = filedialog.askopenfilename(filetypes=[("PPF patch", "*.ppf")])
        self.discs[i]["ppf"] = p or None
        self._refresh()

    def remove_disc(self):
        i = self._sel()
        if i is not None:
            self.discs.pop(i)
            self._refresh()

    def move_up(self):
        i = self._sel()
        if i:
            self.discs[i - 1], self.discs[i] = self.discs[i], self.discs[i - 1]
            self._refresh()

    def log(self, msg):
        self.after(0, lambda: (self.logbox.insert("end", msg + "\n"), self.logbox.see("end")))

    def set_prog(self, p):
        self.after(0, lambda: self.prog.configure(value=p))

    def _mode(self) -> str:
        return "retroarch" if self.nb.index(self.nb.select()) == 1 else "pkg"

    def _save(self):
        save_settings({"donor": self.v_donor.get(), "template": self.v_tmpl.get(), "tool": self.v_tool.get(),
                       "out": self.v_out.get(), "ip": self.v_ip.get(), "send": self.v_send.get(),
                       "bios": self.v_bios.get(), "core": self.v_core.get(), "rbase": self.v_rbase.get(),
                       "mode": self._mode(), "cheat_mode": self.v_cheat.get()})

    def test_pc(self):
        """Prepare the patched game (RetroArch layout) and open it in DuckStation."""
        if not self.discs:
            return messagebox.showinfo(APP, "Add a disc first.")
        if not duckstation.find_exe():
            return messagebox.showerror(APP, "DuckStation was not found on this PC.")
        self.btn.configure(state="disabled")
        threading.Thread(target=self._run_test, daemon=True).start()

    def _run_test(self):
        try:
            title = self.v_title.get().strip() or "Game"
            out = os.path.join(self.v_out.get(), "_pc_test")
            res = retroarch.prepare([d["cue"] for d in self.discs], title, out,
                                    ppfs={i: d["ppf"] for i, d in enumerate(self.discs) if d["ppf"]},
                                    log=self.log, progress=self.set_prog)
            game = os.path.join(res["game_dir"], res["launch"])
            self.log(f"Opening in DuckStation: {game}")
            duckstation.launch(game)
        except Exception as e:  # noqa: BLE001
            self.log(f"✖ {e}")
            self.after(0, lambda e=e: messagebox.showerror(APP, str(e)))
        finally:
            self.after(0, lambda: self.btn.configure(state="normal"))

    def start(self):
        if self._mode() == "retroarch":
            return self.start_retroarch()
        job = builder.Job(
            cues=[d["cue"] for d in self.discs],
            ppfs={i: d["ppf"] for i, d in enumerate(self.discs) if d["ppf"]},
            title=self.v_title.get().strip(),
            title_id=self.v_tid.get().strip().upper(),
            cover=self.v_cover.get() or None,
            donor_dir=self.v_donor.get() or None,
            disc_template=self.v_tmpl.get().strip() or None,
            pkg_tool=self.v_tool.get() or None,
            out_dir=self.v_out.get(),
            bios=[self.v_bios.get()] if self.v_bios.get() else [],
        )
        errs = builder.validate(job)
        if errs:
            return messagebox.showerror(APP, "\n".join(errs))
        self._save()
        os.makedirs(job.out_dir, exist_ok=True)
        self.btn.configure(state="disabled")
        self.prog.configure(value=0)
        threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def _single_game(self):
        """The game in the disc list as a batch.Game (for cheat lookups), or None."""
        from . import batch
        if not self.discs:
            return None
        first = self.discs[0]["cue"]
        return batch.Game(key=batch.game_key(os.path.basename(first)),
                          title=self.v_title.get().strip() or clean_title(os.path.basename(first)),
                          title_id=self.v_tid.get().strip().upper(),
                          discs=[(i + 1, d["cue"]) for i, d in enumerate(self.discs)])

    def edit_cheats(self):
        """Open the cheat editor for the game in the disc list, or pick a game file."""
        from . import cheatedit
        g = self._single_game()
        if g is None:
            p = filedialog.askopenfilename(title="Pick the game to edit cheats for",
                                           filetypes=[("PS1 discs", "*.cue *.chd")])
            if not p:
                return
            from . import batch
            tid = ""
            if p.lower().endswith(".cue"):
                try:
                    tid = discmod.detect_game_id(discmod.parse_cue(p).data_bin) or ""
                except Exception:  # noqa: BLE001
                    tid = ""
            key = batch.game_key(os.path.basename(p))
            g = batch.Game(key=key, title=batch.short_title(key),
                           title_id=tid or batch.hashed_id(key, set()), discs=[(1, p)])
        self._save()
        cheatedit.CheatEditor(self, g.discs[0][1], g.title, g.title_id, self.v_ip.get().strip(),
                              self.v_out.get())

    def _cheats_for(self, g, log) -> str | None:
        from . import cheats
        try:
            return cheats.get_cheats([g], os.path.join(self.v_out.get(), "cheats"), log,
                                     self.v_cheat.get()).get(g.key)
        except Exception as e:  # noqa: BLE001  (offline: build without)
            log(f"  cheats unavailable ({e})")
            return None

    def find_cheat(self):
        from . import cheatwin
        self._save()
        cheatwin.open_cheat_finder(self, self.v_ip.get().strip(), self.v_out.get())

    def start_batch(self):
        """One standalone PKG per game for every .chd/.cue in a folder."""
        from . import batch
        folder = filedialog.askdirectory(title="Folder with PS1 games (.chd / .cue)")
        if not folder:
            return
        try:
            games = batch.scan(folder)
        except Exception as e:  # noqa: BLE001
            return messagebox.showerror(APP, str(e))
        if not games:
            return messagebox.showinfo(APP, "No .chd or .cue files in that folder.")
        out = self.v_out.get()
        if not messagebox.askyesno(APP, f"Found {len(games)} game(s) "
                                        f"({sum(len(g.discs) for g in games)} disc files).\n\n"
                                        f"Build a PKG for each into:\n{out}\n\n"
                                        "Games that already have a PKG there are skipped."):
            return
        self._save()
        self.btn.configure(state="disabled")
        self.btn_batch.configure(state="disabled")
        self.prog.configure(value=0)
        bios = [self.v_bios.get()] if self.v_bios.get() else []
        upload = self.v_send.get() and self.v_ip.get().strip()
        mode = self.v_cheat.get()

        def run():
            try:
                res = batch.build_all(folder, out, bios=bios, log=self.log, progress=self.set_prog,
                                      cheat_mode=mode)
                not_sent = []
                if upload:
                    for g in res["built"]:
                        try:       # one failed upload shouldn't stop the rest
                            ftp.upload(batch.pkg_path(out, g), upload, log=self.log)
                        except Exception as e:  # noqa: BLE001
                            self.log(f"✖ upload {g.title}: {e}")
                            not_sent.append(g.title)
                msg = (f"Built {len(res['built'])}, skipped {len(res['skipped'])}, "
                       f"failed {len(res['failed'])}.\n\n{out}")
                if upload and mode != "off":
                    try:   # cheat lists live in /data on the PS4, so they also update games already there
                        batch.send_cheats(folder, out, upload, log=self.log, mode=mode,
                                          only={g.title_id for g in res["games"]})
                    except Exception as e:  # noqa: BLE001
                        self.log(f"✖ cheats: {e}")
                if not_sent:
                    msg += f"\n\nNot sent to the PS4 ({len(not_sent)}): " + ", ".join(not_sent)
                self.after(0, lambda: messagebox.showinfo(APP, msg))
            except Exception as e:  # noqa: BLE001
                self.log(f"✖ {e}")
                self.after(0, lambda e=e: messagebox.showerror(APP, str(e)))
            finally:
                self.after(0, lambda: (self.btn.configure(state="normal"),
                                       self.btn_batch.configure(state="normal")))
        threading.Thread(target=run, daemon=True).start()

    def start_retroarch(self):
        title = self.v_title.get().strip()
        if not self.discs:
            return messagebox.showerror(APP, "Add at least one disc (.cue).")
        if not title:
            return messagebox.showerror(APP, "Title is empty.")
        if self.v_send.get() and not self.v_ip.get().strip():
            return messagebox.showerror(APP, "Enter the PS4 IP or untick upload.")
        self._save()
        self.btn.configure(state="disabled")
        self.prog.configure(value=0)
        threading.Thread(target=self._run_retroarch, args=(title,), daemon=True).start()

    def _run_retroarch(self, title):
        try:
            os.makedirs(self.v_out.get(), exist_ok=True)
            res = retroarch.prepare(
                [d["cue"] for d in self.discs], title, self.v_out.get(),
                ppfs={i: d["ppf"] for i, d in enumerate(self.discs) if d["ppf"]},
                bios=[self.v_bios.get()] if self.v_bios.get() else [],
                cover=self.v_cover.get() or None, core=self.v_core.get(),
                remote_base=self.v_rbase.get().strip() or retroarch.DEFAULT_REMOTE,
                log=self.log, progress=self.set_prog)
            if self.v_send.get():
                ftp.upload_tree(res["root"], self.v_ip.get().strip(),
                                self.v_rbase.get().strip() or retroarch.DEFAULT_REMOTE,
                                log=self.log, progress=self.set_prog)
                msg = "Sent to PS4. Open RetroArch > Playlists > Sony - PlayStation."
            else:
                msg = f"Ready in:\n{res['root']}\n\nCopy its contents into RetroArch's folder on the PS4."
            self.log("✔ Done.")
            self.after(0, lambda: messagebox.showinfo(APP, msg))
        except Exception as e:  # noqa: BLE001
            self.log(f"✖ {e}")
            self.after(0, lambda e=e: messagebox.showerror(APP, str(e)))
        finally:
            self.after(0, lambda: self.btn.configure(state="normal"))

    def _run(self, job):
        try:
            g = self._single_game()
            if g is not None and builder.is_player(job.donor_dir) and self.v_cheat.get() != "off":
                g.title_id = job.title_id
                job.cheats = self._cheats_for(g, self.log)
                self.log(f"Cheats: {os.path.basename(job.cheats)}" if job.cheats else "Cheats: none")
            res = builder.build(job, self.log, self.set_prog)
            pkg = res.get("pkg")
            if pkg and self.v_send.get() and self.v_ip.get():
                ftp.upload(pkg, self.v_ip.get().strip(), log=self.log, progress=self.set_prog)
                if job.cheats:
                    from . import batch
                    batch.send_cheat_file(self.v_ip.get().strip(), job.title_id, job.cheats, log=self.log)
            self.log("✔ Done.")
            where = pkg or res.get("work_dir")
            self.after(0, lambda: messagebox.showinfo(APP, f"Finished.\n\n{where}"))
        except Exception as e:  # noqa: BLE001
            self.log(f"✖ {e}")
            self.after(0, lambda e=e: messagebox.showerror(APP, str(e)))
        finally:
            self.after(0, lambda: self.btn.configure(state="normal"))


def main():
    App().mainloop()
