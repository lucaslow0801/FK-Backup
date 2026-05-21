import os
import sys
import time
import threading
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image, ImageDraw
import pystray

# ── Path fix for PyInstaller .exe ─────────────────────────────────────────────
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).parent

sys.path.insert(0, str(BASE_DIR))
import backup as core

# ── Theme ─────────────────────────────────────────────────────────────────────
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

ACCENT   = "#3B82F6"
SUCCESS  = "#22C55E"
WARNING  = "#F59E0B"
DANGER   = "#EF4444"
BG_CARD  = "#1E2130"
BG_MAIN  = "#151724"
TEXT_DIM = "#6B7280"


# ── Tray icon image (uses app.ico if found, else draws a simple icon) ─────────
def make_tray_image():
    ico = BASE_DIR / "app.ico"
    if ico.exists():
        return Image.open(ico).resize((64, 64))
    # draw a simple blue circle with "B"
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, 62, 62], fill="#3B82F6")
    d.text((20, 16), "B", fill="white")
    return img


# ═══════════════════════════════════════════════════════════════════════════════
class StatusBar(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, height=32, fg_color="#0D0F1A", **kw)
        self.label = ctk.CTkLabel(self, text="Ready", text_color=TEXT_DIM, font=("Consolas", 11))
        self.label.pack(side="left", padx=12)
        self.dot = ctk.CTkLabel(self, text="●", text_color=SUCCESS, font=("Arial", 10))
        self.dot.pack(side="right", padx=12)

    def set(self, msg, color=SUCCESS):
        self.label.configure(text=f"  {msg}")
        self.dot.configure(text_color=color)


class SectionCard(ctk.CTkFrame):
    def __init__(self, master, title, **kw):
        super().__init__(master, fg_color=BG_CARD, corner_radius=12, **kw)
        ctk.CTkLabel(self, text=title, font=("Segoe UI Semibold", 12),
                     text_color=TEXT_DIM).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkFrame(self, height=1, fg_color="#2A2D3E").pack(fill="x", padx=16, pady=(0, 10))


class LogBox(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, fg_color=BG_CARD, corner_radius=12, **kw)
        ctk.CTkLabel(self, text="LOG", font=("Segoe UI Semibold", 12),
                     text_color=TEXT_DIM).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkFrame(self, height=1, fg_color="#2A2D3E").pack(fill="x", padx=16)
        self.box = ctk.CTkTextbox(self, font=("Consolas", 11), fg_color="transparent",
                                   text_color="#A0AEC0", wrap="word", state="disabled")
        self.box.pack(fill="both", expand=True, padx=8, pady=(4, 8))

    def append(self, text):
        ts = datetime.now().strftime("%H:%M:%S")
        self.box.configure(state="normal")
        self.box.insert("end", f"[{ts}]  {text}\n")
        self.box.configure(state="disabled")
        self.box.see("end")


# ═══════════════════════════════════════════════════════════════════════════════
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("FTKBackup")
        self.geometry("760x680")
        self.minsize(680, 580)
        self.configure(fg_color=BG_MAIN)

        self.cfg = core.load_config()
        self._tray_icon = None
        self._scheduler_thread = None
        self._stop_scheduler = threading.Event()

        self._build_ui()
        self._load_cfg_into_ui()
        self._refresh_list()

        # Hide to tray on X button instead of closing
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)

        # Start tray icon
        self._start_tray()

        # Start background scheduler
        self._start_scheduler()

        # Update next-run label every minute
        self._tick()

    # ── Tray ──────────────────────────────────────────────────────────────────
    def _start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("Open FTKBackup",  self._show_window, default=True),
            pystray.MenuItem("Run Backup Now",    self._tray_run_now),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit",              self._quit_app),
        )
        self._tray_icon = pystray.Icon(
            "FTKBackup",
            make_tray_image(),
            "FTKBackup",
            menu,
        )
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _hide_to_tray(self):
        self.withdraw()          # hide window
        if self._tray_icon:
            self._tray_icon.notify("FTKBackup", "Running in background. Right-click tray icon to open.")

    def _show_window(self, icon=None, item=None):
        self.after(0, self._do_show)

    def _do_show(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def _tray_run_now(self, icon=None, item=None):
        self.after(0, self._run_now)

    def _quit_app(self, icon=None, item=None):
        self._stop_scheduler.set()
        if self._tray_icon:
            self._tray_icon.stop()
        self.after(0, self.destroy)

    # ── Background scheduler ──────────────────────────────────────────────────
    def _start_scheduler(self):
        self._stop_scheduler.clear()
        self._scheduler_thread = threading.Thread(
            target=self._scheduler_loop, daemon=True
        )
        self._scheduler_thread.start()

    def _scheduler_loop(self):
        while not self._stop_scheduler.is_set():
            try:
                cfg  = core.load_config()
                secs = core.seconds_until_next_run(
                    cfg["schedule"], cfg["time"], cfg["weekday"]
                )
                # sleep in small chunks so we can respond to stop signal
                slept = 0
                while slept < secs and not self._stop_scheduler.is_set():
                    time.sleep(min(30, secs - slept))
                    slept += 30

                if self._stop_scheduler.is_set():
                    break

                # Time to back up!
                cfg = core.load_config()
                if cfg["source"] and cfg["destination"]:
                    self.after(0, lambda: self.log.append("⏰ Scheduled backup starting…"))
                    zp = core.create_backup(cfg["source"], cfg["destination"])
                    core.prune_old_backups(cfg["destination"], cfg["source"], cfg["keep"])
                    msg = f"✅ Scheduled backup done: {zp.name}"
                    self.after(0, lambda m=msg: self.log.append(m))
                    self.after(0, self._refresh_list)
                    if self._tray_icon:
                        self._tray_icon.notify("FTKBackup", f"Backup complete!\n{zp.name}")
            except Exception as e:
                err = f"Scheduler error: {e}"
                self.after(0, lambda m=err: self.log.append(m))
                time.sleep(60)

    def _tick(self):
        self._update_next_run()
        self.after(60_000, self._tick)   # update every minute

    # ── UI ────────────────────────────────────────────────────────────────────
    def _build_ui(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(18, 0))
        ctk.CTkLabel(header, text="⚡ FTKBackup",
                     font=("Segoe UI Black", 22), text_color="white").pack(side="left")

        # Tray status badge
        self.tray_badge = ctk.CTkLabel(header, text="● Tray Active",
                                        font=("Segoe UI", 11), text_color=SUCCESS)
        self.tray_badge.pack(side="right", padx=(0, 12))
        self.next_run_lbl = ctk.CTkLabel(header, text="", font=("Consolas", 11), text_color=TEXT_DIM)
        self.next_run_lbl.pack(side="right", padx=(0, 16))

        self.tabs = ctk.CTkTabview(self, fg_color=BG_MAIN,
                                    segmented_button_fg_color=BG_CARD,
                                    segmented_button_selected_color=ACCENT,
                                    segmented_button_selected_hover_color="#2563EB")
        self.tabs.pack(fill="both", expand=True, padx=20, pady=12)
        self.tabs.add("  Backup  ")
        self.tabs.add("  Restore  ")
        self.tabs.add("  History  ")
        self._build_tab_backup()
        self._build_tab_restore()
        self._build_tab_history()
        self.status = StatusBar(self)
        self.status.pack(fill="x", side="bottom")

    def _build_tab_backup(self):
        tab = self.tabs.tab("  Backup  ")

        card_src = SectionCard(tab, "SOURCE FOLDER")
        card_src.pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(card_src, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 12))
        self.src_var = tk.StringVar()
        ctk.CTkEntry(row, textvariable=self.src_var, placeholder_text="C:\\Users\\You\\Documents",
                     height=36, font=("Consolas", 12)).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(row, text="Browse", width=90, height=36, fg_color=BG_MAIN,
                      hover_color="#2A2D3E", command=self._browse_src).pack(side="right")

        card_dst = SectionCard(tab, "DESTINATION FOLDER")
        card_dst.pack(fill="x", pady=(0, 10))
        row2 = ctk.CTkFrame(card_dst, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=(0, 12))
        self.dst_var = tk.StringVar()
        ctk.CTkEntry(row2, textvariable=self.dst_var, placeholder_text="D:\\Backups",
                     height=36, font=("Consolas", 12)).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(row2, text="Browse", width=90, height=36, fg_color=BG_MAIN,
                      hover_color="#2A2D3E", command=self._browse_dst).pack(side="right")

        card_sch = SectionCard(tab, "SCHEDULE")
        card_sch.pack(fill="x", pady=(0, 10))
        sch_row = ctk.CTkFrame(card_sch, fg_color="transparent")
        sch_row.pack(fill="x", padx=16, pady=(0, 12))
        self.schedule_var = tk.StringVar(value="daily")
        ctk.CTkSegmentedButton(sch_row, values=["daily", "weekly"],
                                variable=self.schedule_var,
                                command=self._on_schedule_change,
                                font=("Segoe UI", 12)).pack(side="left", padx=(0, 16))
        ctk.CTkLabel(sch_row, text="Time:", text_color=TEXT_DIM, font=("Segoe UI", 12)).pack(side="left", padx=(0, 6))
        self.time_var = tk.StringVar(value="02:00")
        ctk.CTkEntry(sch_row, textvariable=self.time_var, width=70, height=32,
                     font=("Consolas", 12), justify="center").pack(side="left", padx=(0, 16))
        self.weekday_label = ctk.CTkLabel(sch_row, text="Day:", text_color=TEXT_DIM, font=("Segoe UI", 12))
        self.weekday_var = tk.StringVar(value="monday")
        self.weekday_menu = ctk.CTkOptionMenu(sch_row, variable=self.weekday_var, width=110,
                                               values=["monday","tuesday","wednesday","thursday",
                                                       "friday","saturday","sunday"])
        ctk.CTkLabel(sch_row, text="Keep:", text_color=TEXT_DIM, font=("Segoe UI", 12)).pack(side="left", padx=(0, 6))
        self.keep_var = tk.StringVar(value="7")
        ctk.CTkEntry(sch_row, textvariable=self.keep_var, width=50, height=32,
                     font=("Consolas", 12), justify="center").pack(side="left")
        self._on_schedule_change("daily")

        btn_row = ctk.CTkFrame(tab, fg_color="transparent")
        btn_row.pack(fill="x", pady=(4, 0))
        ctk.CTkButton(btn_row, text="💾  Save Config", height=40, width=160,
                      fg_color=ACCENT, hover_color="#2563EB", font=("Segoe UI Semibold", 13),
                      command=self._save_config).pack(side="left", padx=(0, 10))
        ctk.CTkButton(btn_row, text="▶  Run Backup Now", height=40, width=180,
                      fg_color=SUCCESS, hover_color="#16A34A", text_color="black",
                      font=("Segoe UI Semibold", 13), command=self._run_now).pack(side="left", padx=(0, 10))
        ctk.CTkButton(btn_row, text="🔽  Hide to Tray", height=40, width=150,
                      fg_color="#7C3AED", hover_color="#6D28D9", font=("Segoe UI Semibold", 13),
                      command=self._hide_to_tray).pack(side="left")

        self.log = LogBox(tab)
        self.log.pack(fill="both", expand=True, pady=(12, 0))

    def _build_tab_restore(self):
        tab = self.tabs.tab("  Restore  ")
        card = SectionCard(tab, "RESTORE A BACKUP ZIP")
        card.pack(fill="x", pady=(0, 10))

        row1 = ctk.CTkFrame(card, fg_color="transparent")
        row1.pack(fill="x", padx=16, pady=(0, 8))
        ctk.CTkLabel(row1, text="Backup zip:", text_color=TEXT_DIM, font=("Segoe UI", 12),
                     width=100, anchor="w").pack(side="left")
        self.restore_zip_var = tk.StringVar()
        ctk.CTkEntry(row1, textvariable=self.restore_zip_var, placeholder_text="Select a .zip file...",
                     height=36, font=("Consolas", 11)).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(row1, text="Browse", width=90, height=36, fg_color=BG_MAIN,
                      hover_color="#2A2D3E", command=self._browse_zip).pack(side="right")

        row2 = ctk.CTkFrame(card, fg_color="transparent")
        row2.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(row2, text="Restore to:", text_color=TEXT_DIM, font=("Segoe UI", 12),
                     width=100, anchor="w").pack(side="left")
        self.restore_to_var = tk.StringVar()
        ctk.CTkEntry(row2, textvariable=self.restore_to_var, placeholder_text="Select destination folder...",
                     height=36, font=("Consolas", 11)).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(row2, text="Browse", width=90, height=36, fg_color=BG_MAIN,
                      hover_color="#2A2D3E", command=self._browse_restore_to).pack(side="right")

        ctk.CTkButton(card, text="🔄  Restore Files", height=40, fg_color=WARNING,
                      hover_color="#D97706", text_color="black", font=("Segoe UI Semibold", 13),
                      command=self._do_restore).pack(padx=16, pady=(0, 12), anchor="w")

        info = ctk.CTkFrame(tab, fg_color=BG_CARD, corner_radius=10)
        info.pack(fill="x")
        ctk.CTkLabel(info, text=(
            "💡  To restore on another PC:\n"
            "  1. Copy the .zip file to the other PC\n"
            "  2. Copy FTKBackup.exe to that PC\n"
            "  3. Open FTKBackup.exe → Restore tab → select the zip"
        ), font=("Consolas", 11), text_color=TEXT_DIM, justify="left").pack(padx=16, pady=12)

    def _build_tab_history(self):
        tab = self.tabs.tab("  History  ")
        top = ctk.CTkFrame(tab, fg_color="transparent")
        top.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(top, text="Saved Backups", font=("Segoe UI Semibold", 14),
                     text_color="white").pack(side="left")
        ctk.CTkButton(top, text="↻ Refresh", width=90, height=30, fg_color=BG_CARD,
                      hover_color="#2A2D3E", font=("Segoe UI", 11),
                      command=self._refresh_list).pack(side="right")
        self.list_frame = ctk.CTkScrollableFrame(tab, fg_color=BG_CARD, corner_radius=12)
        self.list_frame.pack(fill="both", expand=True)

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _on_schedule_change(self, val):
        if val == "weekly":
            self.weekday_label.pack(side="left", padx=(0, 6))
            self.weekday_menu.pack(side="left", padx=(0, 16))
        else:
            self.weekday_label.pack_forget()
            self.weekday_menu.pack_forget()

    def _load_cfg_into_ui(self):
        self.src_var.set(self.cfg.get("source", ""))
        self.dst_var.set(self.cfg.get("destination", ""))
        self.schedule_var.set(self.cfg.get("schedule", "daily"))
        self.time_var.set(self.cfg.get("time", "02:00"))
        self.weekday_var.set(self.cfg.get("weekday", "monday"))
        self.keep_var.set(str(self.cfg.get("keep", 7)))
        self._on_schedule_change(self.cfg.get("schedule", "daily"))
        self._update_next_run()

    def _update_next_run(self):
        try:
            secs = core.seconds_until_next_run(
                self.cfg["schedule"], self.cfg["time"], self.cfg["weekday"]
            )
            h, r = divmod(int(secs), 3600)
            m, _ = divmod(r, 60)
            self.next_run_lbl.configure(text=f"Next run in  {h}h {m}m")
        except Exception:
            pass

    def _browse_src(self):
        d = filedialog.askdirectory(title="Select source folder")
        if d: self.src_var.set(d)

    def _browse_dst(self):
        d = filedialog.askdirectory(title="Select destination folder")
        if d: self.dst_var.set(d)

    def _browse_zip(self):
        f = filedialog.askopenfilename(title="Select backup zip", filetypes=[("Zip files", "*.zip")])
        if f: self.restore_zip_var.set(f)

    def _browse_restore_to(self):
        d = filedialog.askdirectory(title="Select restore destination")
        if d: self.restore_to_var.set(d)

    def _save_config(self):
        self.cfg.update({
            "source":      self.src_var.get(),
            "destination": self.dst_var.get(),
            "schedule":    self.schedule_var.get(),
            "time":        self.time_var.get(),
            "weekday":     self.weekday_var.get(),
            "keep":        int(self.keep_var.get() or 7),
        })
        core.save_config(self.cfg)
        self.log.append("Config saved ✓")
        self.status.set("Config saved", SUCCESS)
        self._update_next_run()

    def _run_now(self):
        self._save_config()
        self.status.set("Backup running…", WARNING)
        self.log.append("Starting backup…")
        def worker():
            try:
                zp  = core.create_backup(self.cfg["source"], self.cfg["destination"])
                core.prune_old_backups(self.cfg["destination"], self.cfg["source"], self.cfg["keep"])
                sha = core.checksum(zp)
                self.log.append(f"Done → {zp.name}")
                self.log.append(f"SHA-256: {sha[:16]}…")
                self.status.set(f"Backup complete: {zp.name}", SUCCESS)
                self._refresh_list()
                if self._tray_icon:
                    self._tray_icon.notify("FTKBackup", f"Backup complete!\n{zp.name}")
            except Exception as e:
                self.log.append(f"ERROR: {e}")
                self.status.set(f"Backup failed: {e}", DANGER)
        threading.Thread(target=worker, daemon=True).start()

    def _do_restore(self):
        z, to = self.restore_zip_var.get(), self.restore_to_var.get()
        if not z or not to:
            messagebox.showwarning("Missing info", "Please select both a zip and a destination.")
            return
        try:
            core.restore_backup(z, to)
            messagebox.showinfo("Restore complete", f"Files restored to:\n{to}")
            self.status.set("Restore complete ✓", SUCCESS)
        except Exception as e:
            messagebox.showerror("Restore failed", str(e))

    def _refresh_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        src, dest = self.cfg.get("source", ""), self.cfg.get("destination", "")
        if not dest:
            ctk.CTkLabel(self.list_frame, text="No destination configured.",
                         text_color=TEXT_DIM).pack(pady=20)
            return
        folder_name = Path(src).name or "backup"
        zips = sorted(Path(dest).glob(f"{folder_name}_*.zip"), reverse=True)
        if not zips:
            ctk.CTkLabel(self.list_frame, text="No backups found yet.",
                         text_color=TEXT_DIM).pack(pady=20)
            return
        for z in zips:
            size_mb = z.stat().st_size / (1024 * 1024)
            row = ctk.CTkFrame(self.list_frame, fg_color="#252839", corner_radius=8)
            row.pack(fill="x", padx=8, pady=3)
            ctk.CTkLabel(row, text=z.name, font=("Consolas", 11),
                         text_color="white", anchor="w").pack(side="left", padx=12, pady=8)
            ctk.CTkLabel(row, text=f"{size_mb:.1f} MB", font=("Consolas", 11),
                         text_color=TEXT_DIM).pack(side="right", padx=(0, 8))
            def make_restore(path=z):
                d = filedialog.askdirectory(title="Restore to…")
                if d:
                    try:
                        core.restore_backup(str(path), d)
                        messagebox.showinfo("Done", f"Restored to {d}")
                    except Exception as e:
                        messagebox.showerror("Error", str(e))
            ctk.CTkButton(row, text="Restore", width=80, height=26, fg_color=WARNING,
                          hover_color="#D97706", text_color="black", font=("Segoe UI", 11),
                          command=make_restore).pack(side="right", padx=(0, 4), pady=6)


# ── Entry ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = App()
    app.mainloop()
