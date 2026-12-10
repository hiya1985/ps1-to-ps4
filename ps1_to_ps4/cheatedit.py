"""Cheat editor: make or change a game's own cheat list by hand.

Saves the game's own .cht next to the disc (same base name), which every build and
"send cheats" uses before anything from the cheat database. Codes are GameShark-style:
8-digit address + 4-digit value, several pairs joined with '+' (e.g. 80097BB0+03E7).
"""
from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import cheats

APP = "ps1-to-ps4"


class CheatEditor(tk.Toplevel):
    def __init__(self, master, disc_path: str, title: str = "", title_id: str = "",
                 ip: str = "", out_dir: str = ""):
        super().__init__(master)
        self.disc, self.game_title, self.tid = disc_path, title, title_id
        self.ip, self.out_dir = ip, out_dir
        self.path = cheats.own_cht(disc_path)
        self.entries: list[dict] = []
        self.dirty = False
        self.title(f"Cheats · {title or os.path.basename(disc_path)}")
        self.geometry("960x600")
        self.minsize(700, 480)
        self.transient(master)
        self._build()
        if os.path.isfile(self.path):
            self.entries = cheats.parse_cht(self.path)
        self._refresh()
        self.protocol("WM_DELETE_WINDOW", self.close)

    # ---------------------------------------------------------------- ui ---
    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(10, 4))
        ttk.Label(top, text=f"Saved as: {self.path}", foreground="#5e6b80",
                  font=("Segoe UI", 9)).pack(side="left")

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, padx=12, pady=4)
        self.tree = ttk.Treeview(mid, columns=("desc", "code"), show="headings", selectmode="extended")
        self.tree.heading("desc", text="Name")
        self.tree.heading("code", text="Code")
        self.tree.column("desc", width=360)
        self.tree.column("code", width=420)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        form = ttk.LabelFrame(self, text="Cheat")
        form.pack(fill="x", padx=12, pady=4)
        form.columnconfigure(1, weight=1)
        self.v_desc = tk.StringVar()
        ttk.Label(form, text="Name").grid(row=0, column=0, sticky="w", padx=6, pady=3)
        ttk.Entry(form, textvariable=self.v_desc).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Label(form, text="Code").grid(row=1, column=0, sticky="nw", padx=6, pady=3)
        self.t_code = tk.Text(form, height=3, font=("Consolas", 11), relief="flat",
                              highlightthickness=1, highlightbackground="#c9d1de")
        self.t_code.grid(row=1, column=1, sticky="ew", padx=6, pady=3)
        ttk.Label(form, text="One or more lines of  AAAAAAAA VVVV  (spaces, + or new lines all work)",
                  foreground="#5e6b80", font=("Segoe UI", 8)).grid(row=2, column=1, sticky="w", padx=6)
        btns = ttk.Frame(form)
        btns.grid(row=0, column=2, rowspan=3, padx=6)
        ttk.Button(btns, text="Add new", command=self.add).pack(fill="x", pady=1)
        ttk.Button(btns, text="Update", command=self.update_sel).pack(fill="x", pady=1)
        ttk.Button(btns, text="Delete", command=self.delete).pack(fill="x", pady=1)

        bot = ttk.Frame(self)
        bot.pack(fill="x", padx=12, pady=(4, 10))
        ttk.Button(bot, text="Import .cht…", command=self.import_cht).pack(side="left")
        ttk.Button(bot, text="Get from database", command=self.from_db).pack(side="left", padx=6)
        ttk.Button(bot, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left", padx=(12, 0))
        ttk.Button(bot, text="▼", width=3, command=lambda: self.move(1)).pack(side="left", padx=4)
        ttk.Button(bot, text="Close", command=self.close).pack(side="right")
        self.btn_send = ttk.Button(bot, text="Save + send to PS4", command=self.save_send)
        self.btn_send.pack(side="right", padx=6)
        ttk.Button(bot, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        self.status = ttk.Label(self, text="", foreground="#5e6b80")
        self.status.pack(fill="x", padx=12, pady=(0, 8))

    def _refresh(self, select: int | None = None):
        self.tree.delete(*self.tree.get_children())
        for e in self.entries:
            mark = "" if cheats.code_ok(e["code"]) else "  ⚠"
            self.tree.insert("", "end", values=(e["desc"] + mark, e["code"]))
        if select is not None and 0 <= select < len(self.entries):
            iid = self.tree.get_children()[select]
            self.tree.selection_set(iid)
            self.tree.see(iid)
        bad = sum(not cheats.code_ok(e["code"]) for e in self.entries)
        self.status.configure(text=f"{len(self.entries)} cheats"
                              + (f" · {bad} marked ⚠ have codes the emulator can't use and will be "
                                 "left out" if bad else "")
                              + (" · not saved" if self.dirty else ""))

    def _sel(self) -> list[int]:
        kids = self.tree.get_children()
        return sorted(kids.index(i) for i in self.tree.selection())

    def _on_select(self, _=None):
        s = self._sel()
        if len(s) == 1:
            e = self.entries[s[0]]
            self.v_desc.set(e["desc"])
            self.t_code.delete("1.0", "end")
            self.t_code.insert("1.0", _pretty(e["code"]))

    def _form(self) -> dict | None:
        desc = self.v_desc.get().strip()
        code = cheats.normalize_code(self.t_code.get("1.0", "end"))
        if not desc:
            messagebox.showerror(APP, "Give the cheat a name.", parent=self)
            return None
        if not cheats.code_ok(code):
            messagebox.showerror(APP, "That code isn't valid.\n\nEach line needs an 8-digit address and "
                                 "a 4-digit value, e.g.\n80097BB0 03E7", parent=self)
            return None
        return {"desc": desc[:cheats_desc_max()], "code": code}

    # ----------------------------------------------------------- actions ---
    def add(self):
        e = self._form()
        if e:
            self.entries.append(e)
            self.dirty = True
            self._refresh(len(self.entries) - 1)

    def update_sel(self):
        s = self._sel()
        if len(s) != 1:
            return messagebox.showinfo(APP, "Select one cheat to update.", parent=self)
        e = self._form()
        if e:
            self.entries[s[0]] = e
            self.dirty = True
            self._refresh(s[0])

    def delete(self):
        s = self._sel()
        if not s:
            return
        for i in reversed(s):
            self.entries.pop(i)
        self.dirty = True
        self._refresh()

    def move(self, d: int):
        s = self._sel()
        if len(s) != 1:
            return
        i, j = s[0], s[0] + d
        if 0 <= j < len(self.entries):
            self.entries[i], self.entries[j] = self.entries[j], self.entries[i]
            self.dirty = True
            self._refresh(j)

    def _merge(self, new: list[dict], source: str):
        have = {(e["desc"], e["code"]) for e in self.entries}
        added = [e for e in new if (e["desc"], e["code"]) not in have]
        self.entries.extend(added)
        self.dirty = self.dirty or bool(added)
        self._refresh()
        self.status.configure(text=self.status.cget("text") + f" · added {len(added)} from {source}")

    def import_cht(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("RetroArch cheats", "*.cht"),
                                                                ("All files", "*.*")])
        if p:
            try:
                self._merge(cheats.parse_cht(p), os.path.basename(p))
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, str(e), parent=self)

    def from_db(self):
        """Download this game's list from the libretro cheat database and add it."""
        from . import batch
        g = batch.Game(key=batch.game_key(os.path.basename(self.disc)), title=self.game_title,
                       title_id=self.tid, discs=[(1, self.disc)])
        tmp_dir = os.path.join(self.out_dir or os.path.dirname(self.disc), "cheats")
        self.status.configure(text="Downloading from the cheat database…")

        def run():
            msgs = []
            try:
                # look up the database even when an own .cht exists: pretend the disc has none
                g2 = batch.Game(key=g.key, title=g.title, title_id=g.title_id,
                                discs=[(1, os.path.join(tmp_dir, "_none_" + os.path.basename(self.disc)))])
                path = cheats.get_cheats([g2], tmp_dir, msgs.append).get(g.key)
                new = cheats.parse_cht(path) if path else []
                self.after(0, lambda: self._merge(new, "the database") if new else
                           messagebox.showinfo(APP, "The cheat database has no list for this game "
                                               "version.\n\n" + "\n".join(msgs), parent=self))
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda e=e: messagebox.showerror(APP, f"Download failed: {e}", parent=self))
        threading.Thread(target=run, daemon=True).start()

    def save(self) -> bool:
        try:
            cheats.save_cht(self.entries, self.path)
        except OSError as e:
            messagebox.showerror(APP, f"Couldn't save:\n{e}", parent=self)
            return False
        self.dirty = False
        self._refresh()
        self.status.configure(text=self.status.cget("text") + " · saved")
        return True

    def save_send(self):
        if not self.ip:
            return messagebox.showerror(APP, "Enter the PS4 IP in the main window first.", parent=self)
        if not self.tid:
            return messagebox.showerror(APP, "This game has no title ID yet.", parent=self)
        if not self.save():
            return
        from . import batch
        self.btn_send.configure(state="disabled")

        def run():
            try:
                n = batch.send_cheat_file(self.ip, self.tid, self.path, log=lambda m: None)
                self.after(0, lambda: messagebox.showinfo(
                    APP, f"Sent {n} cheats to the PS4.\n\nRestart the game there to load them.", parent=self))
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda e=e: messagebox.showerror(APP, f"Couldn't reach the PS4: {e}", parent=self))
            finally:
                self.after(0, lambda: self.btn_send.configure(state="normal"))
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        if self.dirty:
            a = messagebox.askyesnocancel(APP, "Save your cheat changes?", parent=self)
            if a is None or (a and not self.save()):
                return
        self.destroy()


def cheats_desc_max() -> int:
    try:
        from .cheatfind import DESC_MAX
        return DESC_MAX
    except ImportError:
        return 79


def _pretty(code: str) -> str:
    """'80097BB0+03E7+80097BB2+0001' -> one 'address value' pair per line."""
    t = [x for x in code.replace("+", " ").split() if x]
    if len(t) % 2:
        return code
    return "\n".join(f"{a} {v}" for a, v in zip(t[0::2], t[1::2]))
