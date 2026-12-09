"""'Find cheat' window: make a working cheat for YOUR version of a game.

1. In the game, save a state (touchpad + R1) and type the number on screen.
2. Change that number in the game, save a state again, type the new number.
   (Repeat step 2 if there are still several matches.)
3. Pick the address, name the cheat, choose the value to keep, and send it.
"""
from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import batch, builder, cheatfind

APP = "ps1-to-ps4"
WORK = os.path.join(builder.PKG_ROOT, "cheatfind")


class CheatFinder(tk.Toplevel):
    def __init__(self, master, host: str, out_dir: str):
        super().__init__(master)
        self.title("Find cheat")
        self.geometry("720x640")
        self.minsize(640, 560)
        from .gui import BG
        self.configure(bg=BG)
        self.host, self.out_dir = host, out_dir
        self.samples: list[tuple[str, int]] = []   # (state file, value)
        self.stamps: list[str] = []
        self.hits: list[tuple[int, int]] = []
        self.ids: list[str] = []
        os.makedirs(WORK, exist_ok=True)
        self._build()
        self._load_games()

    # ------------------------------------------------------------------ ui
    def _build(self):
        pad = {"padx": 10, "pady": 5}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Game").pack(side="left")
        self.v_game = tk.StringVar(value="Loading games from the PS4…")
        self.cb = ttk.Combobox(top, textvariable=self.v_game, state="readonly", width=60)
        self.cb.pack(side="left", padx=8, fill="x", expand=True)
        self.cb.bind("<<ComboboxSelected>>", lambda e: self.reset())

        s1 = ttk.LabelFrame(self, text="1 · In the game: save a state (touchpad + R1)")
        s1.pack(fill="x", **pad)
        ttk.Label(s1, text="Number on screen now:").pack(side="left", padx=6, pady=6)
        self.v_first = tk.StringVar()
        ttk.Entry(s1, textvariable=self.v_first, width=10).pack(side="left")
        self.b_first = ttk.Button(s1, text="Read save state", command=self.read_first)
        self.b_first.pack(side="left", padx=8)

        s2 = ttk.LabelFrame(self, text="2 · Change that number in the game, then save a state again")
        s2.pack(fill="x", **pad)
        ttk.Label(s2, text="New number:").pack(side="left", padx=6, pady=6)
        self.v_next = tk.StringVar()
        ttk.Entry(s2, textvariable=self.v_next, width=10).pack(side="left")
        self.b_next = ttk.Button(s2, text="Read & search", command=self.read_next, state="disabled")
        self.b_next.pack(side="left", padx=8)
        ttk.Label(s2, text="(repeat if several matches)", foreground="#5e6b80").pack(side="left")

        s3 = ttk.LabelFrame(self, text="3 · Pick the address and send the cheat")
        s3.pack(fill="both", expand=True, **pad)
        self.v_status = tk.StringVar(value="Start with step 1.")
        self.status_lbl = ttk.Label(s3, textvariable=self.v_status, wraplength=640, justify="left")
        self.status_lbl.pack(anchor="w", fill="x", padx=6, pady=(6, 2))
        s3.bind("<Configure>", lambda e: self.status_lbl.configure(wraplength=max(300, e.width - 30)))
        self.lst = tk.Listbox(s3, height=8, bg="#ffffff", fg="#1c2333", selectbackground="#0070cc",
                              highlightthickness=1, highlightbackground="#c9d1de",
                              relief="flat", font=("Consolas", 10))
        self.lst.pack(fill="both", expand=True, padx=6, pady=4)
        row = ttk.Frame(s3)
        row.pack(fill="x", padx=6, pady=4)
        ttk.Label(row, text="Cheat name").pack(side="left")
        self.v_name = tk.StringVar(value="Infinite Money (my version)")
        ttk.Entry(row, textvariable=self.v_name, width=34).pack(side="left", padx=6)
        ttk.Label(row, text="Keep value").pack(side="left", padx=(10, 0))
        self.v_keep = tk.StringVar(value="9999")
        ttk.Entry(row, textvariable=self.v_keep, width=10).pack(side="left", padx=6)
        bot = ttk.Frame(s3)
        bot.pack(fill="x", padx=6, pady=(4, 8))
        self.b_send = ttk.Button(bot, text="Add cheat & send to PS4", style="Accent.TButton",
                                 command=self.send, state="disabled")
        self.b_send.pack(side="left")
        ttk.Button(bot, text="Start over", command=self.reset).pack(side="left", padx=8)

    def status(self, msg):
        self.after(0, lambda: self.v_status.set(msg))

    def _tid(self) -> str | None:
        i = self.cb.current()
        return self.ids[i] if 0 <= i < len(self.ids) else None

    def _load_games(self):
        def run():
            try:
                on_ps4 = cheatfind.list_ps4_games(self.host)
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda e=e: (self.v_game.set("Can't reach the PS4"),
                                           messagebox.showerror(APP, f"PS4 not reachable at {self.host}:\n{e}",
                                                                parent=self)))
                return
            index = batch.load_index(self.out_dir)
            self.ids = on_ps4
            labels = [f"{t}   {index.get(t, {}).get('title', '(not in games.json)')}" for t in on_ps4]

            def show():
                self.cb["values"] = labels
                self.v_game.set("Pick a game (only games started at least once are listed)" if labels
                                else "No games yet: start a game on the PS4 once, then reopen this")
            self.after(0, show)
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ steps
    def reset(self):
        self.samples, self.stamps, self.hits = [], [], []
        self.lst.delete(0, "end")
        self.b_next.configure(state="disabled")
        self.b_send.configure(state="disabled")
        self.v_status.set("Start with step 1.")

    def _number(self, var) -> int | None:
        try:
            v = int(var.get().strip())
            if v < 0:
                raise ValueError
            return v
        except ValueError:
            messagebox.showerror(APP, "Type the whole number you see on screen (e.g. 16).", parent=self)
            return None

    def _busy(self, on: bool):
        """Disable the step buttons while the PS4 is being read, so two clicks can't
        mix up the save states."""
        self.busy = on
        self.b_first.configure(state="disabled" if on else "normal")
        self.b_next.configure(state="disabled" if on or not self.samples else "normal")

    def _fetch(self, value: int, then):
        tid = self._tid()
        if not tid:
            return messagebox.showerror(APP, "Pick the game first.", parent=self)
        if getattr(self, "busy", False):
            return
        dest = os.path.join(WORK, f"{tid}_{len(self.samples) + 1}.bin")
        last = self.stamps[-1] if self.stamps else None
        self._busy(True)

        def run():
            try:
                stamp = cheatfind.fetch_state(self.host, tid, dest)
            except Exception as e:  # noqa: BLE001
                self.status(f"Couldn't read the save state: {e}. Save one in the game first (touchpad + R1).")
                self.after(0, lambda: self._busy(False))
                return
            if last and stamp == last:
                self.status("That's the same save state as before: save a new one in the game "
                            "(touchpad + R1), then try again.")
                self.after(0, lambda: self._busy(False))
                return

            def got():                       # back on the UI thread
                self.samples.append((dest, value))
                self.stamps.append(stamp)
                then()
            self.after(0, got)
        threading.Thread(target=run, daemon=True).start()

    def read_first(self):
        v = self._number(self.v_first)
        if v is None:
            return
        self.reset()

        def done():
            self._busy(False)
            self.v_status.set(f"Got it: {v}. Now change the number in the game, save a state, "
                              "and do step 2.")
        self.status("Reading the save state…")
        self._fetch(v, done)

    def read_next(self):
        v = self._number(self.v_next)
        if v is None:
            return
        self.status("Reading the save state and searching…")
        self._fetch(v, self._search)

    def _search(self):
        """Search in a worker thread: small numbers (0, 1) match a huge part of RAM and
        took seconds, freezing the window."""
        samples = list(self.samples)

        def run():
            try:
                hits = cheatfind.search(samples)
            except Exception as e:  # noqa: BLE001
                self.status(f"Search failed: {e}")
                self.after(0, lambda: self._busy(False))
                return
            self.after(0, lambda: self._show_hits(hits))
        threading.Thread(target=run, daemon=True).start()

    def _show_hits(self, hits):
        self._busy(False)
        self.hits = hits
        self.lst.delete(0, "end")
        n = len(self.hits)
        vals = " → ".join(str(v) for _, v in self.samples)
        if n == 0:
            self.v_status.set(f"No address went {vals}. Check the numbers, or the game may store it "
                              "differently. Start over and try again.")
            self.b_send.configure(state="disabled")
            return
        # likely first: 2-byte, then 4-byte, then 1-byte (games usually keep counters in 2 bytes)
        order = sorted(self.hits, key=lambda h: {2: 0, 4: 1, 1: 2}[h[1]])
        self.hits = order
        for a, s in order[:200]:
            self.lst.insert("end", f"0x{a:06X}   {s}-byte")
        self.lst.selection_set(0)
        if n == 1:
            self.v_status.set(f"Found it ({vals}). Name the cheat and send it.")
        elif n <= 4:
            self.v_status.set(f"{n} matches ({vals}). The top one is the most likely; or change the "
                              "number once more and do step 2 again to be sure.")
        else:
            self.v_status.set(f"{n} matches ({vals}). Change the number again in the game, save a "
                              "state and do step 2 again to narrow it down.")
        self.b_send.configure(state="normal")

    def send(self):
        sel = self.lst.curselection()
        tid = self._tid()
        if not sel or not tid:
            return
        a, size = self.hits[sel[0]]
        keep = self._number(self.v_keep)
        if keep is None:
            return
        if keep >= 1 << (8 * size):
            return messagebox.showerror(APP, f"A {size}-byte value can be at most {(1 << 8 * size) - 1}.",
                                        parent=self)
        name = cheatfind.clean_name(self.v_name.get())
        code = cheatfind.make_code(a, size, keep)
        cht = cheatfind.cht_for_game(self.out_dir, tid)
        os.makedirs(os.path.dirname(cht), exist_ok=True)

        def run():
            try:
                cheatfind.add_to_cht(cht, name, code)
                n = cheatfind.send_game_cheats(self.host, tid, cht, switch_on=name)
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda e=e: messagebox.showerror(APP, f"Sending failed:\n{e}", parent=self))
                return
            msg = (f"Added \"{name}\" ({code}) and switched it on.\n\n{n} cheats are on the PS4 for "
                   f"{tid}.\n\nClose the game completely and start it again to use it.")
            self.after(0, lambda: messagebox.showinfo(APP, msg, parent=self))
            self.status(f"Sent \"{name}\" = {code}. Restart the game to use it.")
        threading.Thread(target=run, daemon=True).start()


def open_cheat_finder(master, host: str, out_dir: str):
    if not host:
        messagebox.showerror(APP, "Enter the PS4 IP in the main window first.", parent=master)
        return None
    return CheatFinder(master, host, out_dir)
