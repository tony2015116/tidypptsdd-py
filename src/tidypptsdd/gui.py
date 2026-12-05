"""Desktop window: pick a saved site, stations or station groups and dates, then download.

Sites (url, username, optionally the password) and station groups are saved in
config.json, see config.py. The look is the Sun Valley ttk theme (Windows 11 style).
"""

from __future__ import annotations

import datetime as dt
import os
import queue
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from ._version import __version__
from .config import Config, Profile
from .downloader import (
    APP_TITLE,
    BROWSER_CHANNELS,
    DownloadError,
    date_range,
    parse_locations,
    password_store_available,
    run_download,
    site_urls,
)

PAD = 14


def open_path(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def station_summary(stations: list[str], limit: int = 14) -> str:
    shown = " ".join(stations[:limit])
    return f"共 {len(stations)} 个栋号：{shown}" + (" …" if len(stations) > limit else "")


class App:
    base_font: tuple = ("TkDefaultFont", 10)
    mono_font: tuple = ("TkFixedFont", 9)

    def __init__(self, root, config: Config):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.root = root
        self.config = config
        self.messages: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.can_remember = password_store_available()
        self.total = 0
        self.counts = {"ok": 0, "empty": 0, "fail": 0}

        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.v = {
            "profile": tk.StringVar(value=config.active_profile),
            "url": tk.StringVar(), "username": tk.StringVar(), "password": tk.StringVar(),
            "locations": tk.StringVar(value=config.locations),
            "date_start": tk.StringVar(value=yesterday), "date_end": tk.StringVar(value=yesterday),
            "download_path": tk.StringVar(value=config.download_path),
            "browser": tk.StringVar(value=config.browser if config.browser in BROWSER_CHANNELS else "edge"),
            "schedule_time": tk.StringVar(value=config.schedule_time or "07:30"),
            "stations": tk.StringVar(), "status": tk.StringVar(value="准备就绪"),
        }
        self.remember = tk.BooleanVar(value=False)
        self.headless = tk.BooleanVar(value=config.headless)

        self._build()
        self.load_profile(config.active_profile)
        self.v["locations"].trace_add("write", lambda *_: self.update_stations())
        self.update_stations()
        self.root.after(150, self.pump)

    # ================================================================== layout
    def card(self, parent, title: str):
        ttk = self.ttk
        outer = ttk.Frame(parent, style="Card.TFrame", padding=(PAD, 10, PAD, PAD))
        ttk.Label(outer, text=title, style="CardTitle.TLabel").grid(row=0, column=0, columnspan=4, sticky="w",
                                                                     pady=(0, 8))
        outer.columnconfigure(1, weight=1)
        return outer

    def field(self, parent, row: int, label: str, widget, **grid):
        self.ttk.Label(parent, text=label, style="Field.TLabel").grid(row=row, column=0, sticky="w",
                                                                        padx=(0, 10), pady=4)
        widget.grid(row=row, column=1, sticky="ew", pady=4, **grid)
        return widget

    def _build(self):
        tk, ttk, v = self.tk, self.ttk, self.v
        root = self.root

        header = ttk.Frame(root, padding=(PAD + 4, PAD, PAD + 4, 4))
        header.pack(fill="x")
        ttk.Label(header, text="测定站 CSV 下载", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=f"  v{__version__} · 用本机的 Chrome / Edge 登录测定站网站并下载 CSV",
                  style="Muted.TLabel").pack(side="left", pady=(8, 0))

        body = ttk.Frame(root, padding=(PAD, 6, PAD, PAD))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="col")
        body.columnconfigure(1, weight=1, uniform="col")
        body.rowconfigure(1, weight=1)

        # ---------------------------------------------------------- 1. site
        site = self.card(body, "① 站点账号")
        site.grid(row=0, column=0, sticky="nsew", padx=(0, 7), pady=(0, 7))
        pick = ttk.Frame(site)
        pick.columnconfigure(0, weight=1)
        self.profile_box = ttk.Combobox(pick, textvariable=v["profile"], values=self.profile_names())
        self.profile_box.grid(row=0, column=0, sticky="ew")
        self.profile_box.bind("<<ComboboxSelected>>", lambda e: self.load_profile(v["profile"].get()))
        ttk.Button(pick, text="新建", command=self.new_profile, width=5).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(pick, text="删除", command=self.delete_profile, width=5).grid(row=0, column=2, padx=(6, 0))
        self.field(site, 1, "站点", pick)
        self.field(site, 2, "网址", ttk.Entry(site, textvariable=v["url"]))
        self.field(site, 3, "用户名", ttk.Entry(site, textvariable=v["username"]))
        self.field(site, 4, "密码", ttk.Entry(site, textvariable=v["password"], show="•"))
        save_row = ttk.Frame(site)
        ttk.Checkbutton(save_row, text="记住密码（加密保存在本机）", variable=self.remember, style="Switch.TCheckbutton",
                        state="normal" if self.can_remember else "disabled").pack(side="left")
        ttk.Button(save_row, text="保存站点", command=self.save_profile).pack(side="right")
        save_row.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        # ---------------------------------------------------------- 2. what
        what = self.card(body, "② 下载内容")
        what.grid(row=1, column=0, sticky="nsew", padx=(0, 7), pady=(7, 0))
        self.field(what, 1, "栋号", ttk.Entry(what, textvariable=v["locations"]))
        self.group_bar = ttk.Frame(what)
        self.group_bar.grid(row=2, column=1, sticky="ew")
        ttk.Label(what, textvariable=v["stations"], style="Hint.TLabel", wraplength=400,
                  justify="left").grid(row=3, column=1, sticky="w", pady=(2, 6))

        dates = ttk.Frame(what)
        ttk.Entry(dates, textvariable=v["date_start"], width=11).pack(side="left")
        ttk.Label(dates, text=" 至 ").pack(side="left")
        ttk.Entry(dates, textvariable=v["date_end"], width=11).pack(side="left")
        for text, back, span in (("昨天", 1, 1), ("前天", 2, 1), ("近7天", 1, 7)):
            ttk.Button(dates, text=text, style="Chip.TButton",
                       command=lambda b=back, s=span: self.quick_dates(b, s)).pack(side="left", padx=(6, 0))
        self.field(what, 4, "日期", dates)

        folder = ttk.Frame(what)
        folder.columnconfigure(0, weight=1)
        ttk.Entry(folder, textvariable=v["download_path"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(folder, text="选择…", command=self.browse).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(folder, text="打开", command=self.open_folder).grid(row=0, column=2, padx=(6, 0))
        self.field(what, 5, "保存到", folder)

        browser = ttk.Frame(what)
        ttk.Radiobutton(browser, text="Edge", value="edge", variable=v["browser"]).pack(side="left")
        ttk.Radiobutton(browser, text="Chrome", value="chrome", variable=v["browser"]).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(browser, text="后台运行", variable=self.headless,
                        style="Switch.TCheckbutton").pack(side="right")
        self.field(what, 6, "浏览器", browser)

        # ---------------------------------------------------------- 3. run
        run = self.card(body, "③ 运行")
        run.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(7, 0))
        run.rowconfigure(3, weight=1)
        run.columnconfigure(0, weight=1)
        buttons = ttk.Frame(run)
        buttons.grid(row=1, column=0, columnspan=4, sticky="ew")
        self.start_button = ttk.Button(buttons, text="开始下载", style="Accent.TButton", command=self.start, width=14)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(buttons, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=(8, 0))
        ttk.Label(buttons, textvariable=v["status"], style="Muted.TLabel").pack(side="right")
        self.progress = ttk.Progressbar(run, mode="determinate")
        self.progress.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(12, 10))

        log_frame = ttk.Frame(run)
        log_frame.grid(row=3, column=0, columnspan=4, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_box = tk.Text(log_frame, height=16, wrap="word", state="disabled", relief="flat",
                               borderwidth=0, padx=10, pady=8, font=self.mono_font,
                               background="#fafafa", foreground="#1c1c1c", highlightthickness=1,
                               highlightbackground="#e5e5e5", highlightcolor="#e5e5e5")
        scroll = ttk.Scrollbar(log_frame, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=scroll.set)
        self.log_box.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        for tag, color in (("time", "#8a8a8a"), ("ok", "#0f7b0f"), ("empty", "#9a6700"),
                           ("fail", "#c42b1c"), ("info", "#1c1c1c")):
            self.log_box.tag_configure(tag, foreground=color)

        sched = ttk.Frame(run)
        sched.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(12, 0))
        ttk.Label(sched, text="每天定时", style="Field.TLabel").pack(side="left")
        ttk.Entry(sched, textvariable=v["schedule_time"], width=6).pack(side="left", padx=(8, 4))
        ttk.Label(sched, text="下载昨天的数据", style="Muted.TLabel").pack(side="left")
        self.log_button = ttk.Button(sched, text="定时日志", command=self.show_log)
        self.log_button.pack(side="right")
        self.unschedule_button = ttk.Button(sched, text="取消", command=self.remove_schedule)
        self.unschedule_button.pack(side="right", padx=6)
        self.schedule_button = ttk.Button(sched, text="设为定时", command=self.make_schedule)
        self.schedule_button.pack(side="right")
        if os.name != "nt":
            self.schedule_button.configure(state="disabled")
            self.unschedule_button.configure(state="disabled")

        self.refresh_groups()

    # ================================================================== profiles
    def profile_names(self) -> list[str]:
        return [p.name for p in self.config.profiles]

    def load_profile(self, name: str):
        profile = self.config.profile(name)
        if profile is None:
            return
        self.config.active_profile = name
        self.v["profile"].set(profile.name)
        self.v["url"].set(profile.url)
        self.v["username"].set(profile.username)
        self.v["password"].set(profile.password())
        self.remember.set(profile.remembers_password)

    def new_profile(self):
        for key in ("profile", "url", "username", "password"):
            self.v[key].set("")
        self.remember.set(False)
        self.profile_box.focus_set()
        self.set_status("填写站点名称、网址和账号后点“保存站点”")

    def current_profile(self) -> Profile:
        profile = Profile(name=self.v["profile"].get().strip(), url=self.v["url"].get().strip(),
                          username=self.v["username"].get().strip())
        profile.set_password(self.v["password"].get() if self.remember.get() else None)
        return profile

    def save_profile(self, quiet: bool = False) -> bool:
        from tkinter import messagebox

        try:
            profile = self.current_profile()
            if profile.url:
                site_urls(profile.url)
            self.config.upsert_profile(profile)
            self.config.save()
        except (ValueError, OSError) as error:
            messagebox.showwarning("没有保存", str(error), parent=self.root)
            return False
        self.profile_box.configure(values=self.profile_names())
        if not quiet:
            self.set_status(f"已保存站点“{profile.name}”")
        return True

    def delete_profile(self):
        from tkinter import messagebox

        name = self.v["profile"].get().strip()
        if not self.config.profile(name):
            return
        if not messagebox.askyesno("删除站点", f"删除站点“{name}”及其保存的密码？", parent=self.root):
            return
        self.config.remove_profile(name)
        self.config.save()
        self.profile_box.configure(values=self.profile_names())
        if self.config.active_profile:
            self.load_profile(self.config.active_profile)
        else:
            self.new_profile()

    # ================================================================== stations and groups
    def refresh_groups(self):
        ttk = self.ttk
        for child in self.group_bar.winfo_children():
            child.destroy()
        for name in list(self.config.groups)[:8]:
            ttk.Button(self.group_bar, text=f"+ {name}", style="Chip.TButton",
                       command=lambda n=name: self.add_to_locations(n)).pack(side="left", padx=(0, 6))
        ttk.Button(self.group_bar, text="管理分组…", style="Chip.TButton",
                   command=self.manage_groups).pack(side="left")
        self.update_stations()

    def add_to_locations(self, token: str):
        current = self.v["locations"].get().strip()
        parts = current.replace("，", ",").replace(",", " ").split()
        if token not in parts:
            self.v["locations"].set(f"{current} {token}".strip())

    def update_stations(self):
        text = self.v["locations"].get()
        if not text.strip():
            self.v["stations"].set("填写栋号（如 606, 607 或 601-610），或点上面的分组")
            return
        try:
            self.v["stations"].set(station_summary(parse_locations(text, self.config.groups)))
        except ValueError as error:
            self.v["stations"].set(f"⚠ {error}")

    def manage_groups(self):
        return GroupDialog(self)

    # ================================================================== dates, folder
    def quick_dates(self, back: int, span: int):
        end = dt.date.today() - dt.timedelta(days=back)
        self.v["date_end"].set(end.isoformat())
        self.v["date_start"].set((end - dt.timedelta(days=span - 1)).isoformat())

    def browse(self):
        from tkinter import filedialog

        chosen = filedialog.askdirectory(initialdir=self.v["download_path"].get() or str(Path.home()))
        if chosen:
            self.v["download_path"].set(chosen)

    def open_folder(self):
        from tkinter import messagebox

        folder = Path(self.v["download_path"].get().strip() or ".")
        if folder.is_dir():
            open_path(folder)
        else:
            messagebox.showinfo("文件夹不存在", "还没有下载过，或文件夹路径不对。", parent=self.root)

    # ================================================================== run
    def remember_choices(self):
        c = self.config
        c.locations = self.v["locations"].get().strip()
        c.download_path = self.v["download_path"].get().strip()
        c.browser = self.v["browser"].get()
        c.headless = self.headless.get()
        c.schedule_time = self.v["schedule_time"].get().strip()

    def checked_job(self, need_dates: bool = True):
        self.remember_choices()
        job = self.config.job(self.v["date_start"].get().strip(), self.v["date_end"].get().strip(),
                              password=self.v["password"].get())
        job.url, job.username = self.v["url"].get().strip(), self.v["username"].get().strip()
        site_urls(job.url)
        if not job.username or not job.password:
            raise ValueError("请填写用户名和密码。")
        stations = parse_locations(job.locations, job.groups)
        days = date_range(job.date_start, job.date_end) if need_dates else []
        if not job.download_path:
            raise ValueError("请选择保存文件夹。")
        return job, len(stations) * len(days)

    def start(self):
        from tkinter import messagebox

        try:
            job, total = self.checked_job()
        except ValueError as error:
            messagebox.showwarning("请检查输入", str(error), parent=self.root)
            return
        if self.v["profile"].get().strip():
            self.save_profile(quiet=True)
        else:
            self.config.save()
        self.total, self.counts = total, {"ok": 0, "empty": 0, "fail": 0}
        self.progress.configure(maximum=max(total, 1), value=0)
        self.set_status(f"0 / {total}")
        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        threading.Thread(target=self.worker, args=(job,), daemon=True).start()

    def worker(self, job):
        log = lambda text: self.messages.put(("log", text))  # noqa: E731
        try:
            with_data, n_empty, failures = run_download(job, log, self.stop_event)
        except (ValueError, DownloadError) as error:
            self.messages.put(("log", f"错误：{error}"))
            self.messages.put(("done", ("下载未完成", str(error), False)))
            return
        except Exception as error:  # noqa: BLE001
            self.messages.put(("log", "意外错误：\n" + traceback.format_exc()))
            self.messages.put(("done", ("下载未完成", f"{type(error).__name__}: {error}", False)))
            return
        summary = f"有数据 {with_data} 个，无数据 {n_empty} 个，失败 {len(failures)} 个。"
        log("完成。" + summary)
        body = summary + ("\n\n" + "\n".join(failures[:15]) if failures else "")
        self.messages.put(("done", ("下载完成" if not failures else "部分下载失败", body, not failures)))

    def stop(self):
        self.stop_event.set()
        self.append("当前文件下载完后停止…")

    def append(self, text: str):
        kind = {"✓": "ok", "○": "empty", "✗": "fail"}.get(text[:1], "info")
        if text.startswith(("错误", "意外错误")):
            kind = "error"
        if kind in self.counts:
            self.counts[kind] += 1
            done = sum(self.counts.values())
            self.progress.configure(value=done)
            self.set_status(f"{done} / {self.total}　有数据 {self.counts['ok']} · 无数据 {self.counts['empty']}"
                            f" · 失败 {self.counts['fail']}")
        box = self.log_box
        box.configure(state="normal")
        box.insert("end", f"{dt.datetime.now():%H:%M:%S}  ", "time")
        box.insert("end", text + "\n", "fail" if kind == "error" else kind)
        box.see("end")
        box.configure(state="disabled")

    def set_status(self, text: str):
        self.v["status"].set(text)

    def pump(self):
        from tkinter import messagebox

        while True:
            try:
                kind, payload = self.messages.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.append(payload)
            elif kind == "done":
                self.start_button.configure(state="normal")
                self.stop_button.configure(state="disabled")
                title, body, ok = payload
                (messagebox.showinfo if ok else messagebox.showwarning)(title, body, parent=self.root)
        self.root.after(150, self.pump)

    # ================================================================== schedule
    def make_schedule(self):
        from tkinter import messagebox

        from . import schedule

        try:
            job, _ = self.checked_job(need_dates=False)
            name = self.v["profile"].get().strip()
            if not name or not self.remember.get():
                raise ValueError("定时下载需要先保存站点，并打开“记住密码”。")
            if not self.save_profile(quiet=True):
                return
            schedule.schedule_daily(self.config.schedule_time, ["--profile", name, "--locations", job.locations,
                                                                "--out", job.download_path])
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有设置定时", str(error), parent=self.root)
            return
        self.append(f"已设置：每天 {self.config.schedule_time} 用站点“{name}”下载昨天的数据（{job.locations}）。")
        messagebox.showinfo("已设置定时", f"每天 {self.config.schedule_time} 自动下载昨天的数据。\n电脑需要开机并登录。",
                            parent=self.root)

    def remove_schedule(self):
        from . import schedule

        self.append("已取消定时下载。" if schedule.unschedule() else "没有找到定时任务。")

    def show_log(self):
        from tkinter import messagebox

        from .cli import log_path

        path = log_path()
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "定时任务还没有运行过。", parent=self.root)


class GroupDialog:
    """Add, edit and delete station groups such as batch1 = 101,102,103 210-205."""

    def __init__(self, app: App):
        tk, ttk = app.tk, app.ttk
        self.app = app
        self.config = app.config
        self.win = win = tk.Toplevel(app.root)
        win.title("管理栋号分组")
        win.transient(app.root)
        win.geometry("620x380")
        win.minsize(540, 340)
        self.editing: str | None = None

        frame = ttk.Frame(win, padding=PAD)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(0, weight=1)

        left = ttk.Frame(frame)
        left.grid(row=0, column=0, sticky="ns", padx=(0, PAD))
        left.rowconfigure(0, weight=1)
        self.listbox = tk.Listbox(left, width=16, activestyle="none", relief="flat", highlightthickness=1,
                                  highlightbackground="#e5e5e5", selectbackground="#005fb8",
                                  font=app.base_font, exportselection=False)
        self.listbox.grid(row=0, column=0, sticky="ns")
        self.listbox.bind("<<ListboxSelect>>", self.on_select)
        ttk.Button(left, text="新建分组", command=self.new).grid(row=1, column=0, sticky="ew", pady=(8, 0))

        right = ttk.Frame(frame, style="Card.TFrame", padding=PAD)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        self.name = tk.StringVar()
        ttk.Label(right, text="分组名", style="Field.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(right, textvariable=self.name).grid(row=1, column=0, sticky="ew", pady=(4, 10))
        ttk.Label(right, text="栋号：逗号或空格分隔，范围写 101-110 或 210-205，也可以写别的分组名",
                  style="Field.TLabel", wraplength=380).grid(row=2, column=0, sticky="w")
        self.spec = tk.Text(right, height=4, wrap="word", relief="flat", padx=8, pady=6, font=app.base_font,
                            highlightthickness=1, highlightbackground="#d0d0d0", highlightcolor="#005fb8")
        self.spec.grid(row=3, column=0, sticky="nsew", pady=(4, 6))
        self.spec.bind("<KeyRelease>", lambda e: self.preview())
        self.summary = tk.StringVar()
        ttk.Label(right, textvariable=self.summary, style="Hint.TLabel", wraplength=380,
                  justify="left").grid(row=4, column=0, sticky="w")
        buttons = ttk.Frame(right)
        buttons.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="保存", style="Accent.TButton", command=self.save).pack(side="left")
        ttk.Button(buttons, text="删除", command=self.delete).pack(side="left", padx=8)
        ttk.Button(buttons, text="关闭", command=win.destroy).pack(side="right")

        self.reload()
        if self.config.groups:
            self.select(next(iter(self.config.groups)))
        else:
            self.new()

    def reload(self):
        self.listbox.delete(0, "end")
        for name in self.config.groups:
            self.listbox.insert("end", name)

    def select(self, name: str):
        names = list(self.config.groups)
        if name in names:
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(names.index(name))
            self.show(name)

    def show(self, name: str):
        self.editing = name
        self.name.set(name)
        self.spec.delete("1.0", "end")
        self.spec.insert("1.0", self.config.groups.get(name, ""))
        self.preview()

    def on_select(self, _event=None):
        chosen = self.listbox.curselection()
        if chosen:
            self.show(self.listbox.get(chosen[0]))

    def new(self):
        self.editing = None
        self.listbox.selection_clear(0, "end")
        self.name.set("")
        self.spec.delete("1.0", "end")
        self.preview()

    def preview(self):
        text = self.spec.get("1.0", "end").strip()
        if not text:
            self.summary.set("例如：101,102,103 210-205")
            return
        try:
            self.summary.set(station_summary(parse_locations(text, self.config.groups)))
        except ValueError as error:
            self.summary.set(f"⚠ {error}")

    def save(self):
        from tkinter import messagebox

        try:
            name = self.name.get().strip()
            self.config.set_group(name, self.spec.get("1.0", "end"), old_name=self.editing)
            self.config.save()
        except (ValueError, OSError) as error:
            messagebox.showwarning("没有保存", str(error), parent=self.win)
            return
        self.reload()
        self.select(name)
        self.app.refresh_groups()

    def delete(self):
        from tkinter import messagebox

        if self.editing and messagebox.askyesno("删除分组", f"删除分组“{self.editing}”？", parent=self.win):
            self.config.remove_group(self.editing)
            self.config.save()
            self.reload()
            self.new()
            self.app.refresh_groups()


def apply_style(root) -> tuple:
    """Sun Valley theme, a Chinese UI font, and a few extra styles. Returns (base font, mono font)."""
    from tkinter import font as tkfont
    from tkinter import ttk

    try:
        import sv_ttk

        sv_ttk.set_theme("light")
    except Exception:  # noqa: BLE001 - fall back to the plain theme
        pass
    families = set(tkfont.families(root))
    ui = next((f for f in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC",
                           "WenQuanYi Zen Hei") if f in families), "TkDefaultFont")
    mono = next((f for f in ("Cascadia Mono", "Consolas", "Microsoft YaHei UI", "WenQuanYi Zen Hei Mono")
                 if f in families), "TkFixedFont")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "SunValleyBodyFont",
                 "SunValleyCaptionFont"):
        try:
            tkfont.nametofont(name).configure(family=ui, size=10)
        except Exception:  # noqa: BLE001
            pass
    style = ttk.Style(root)
    style.configure("Title.TLabel", font=(ui, 17, "bold"))
    style.configure("CardTitle.TLabel", font=(ui, 11, "bold"))
    style.configure("Field.TLabel", font=(ui, 10))
    style.configure("Muted.TLabel", font=(ui, 9), foreground="#616161")
    style.configure("Hint.TLabel", font=(ui, 9), foreground="#005fb8")
    style.configure("Chip.TButton", font=(ui, 9), padding=(8, 2))
    style.configure("Accent.TButton", font=(ui, 10, "bold"))
    return (ui, 10), (mono, 9)


def run_gui(autoclose_ms: int | None = None, on_ready=None) -> None:
    """Open the window. autoclose_ms closes it again (self-test of the exe)."""
    import tkinter as tk

    root = tk.Tk()
    root.title(f"{APP_TITLE} {__version__}")
    App.base_font, App.mono_font = apply_style(root)
    root.geometry("1100x700")
    root.minsize(1000, 640)
    app = App(root, Config.load())
    if on_ready:
        on_ready(app)
    if autoclose_ms:
        root.after(autoclose_ms, root.destroy)
    root.mainloop()
