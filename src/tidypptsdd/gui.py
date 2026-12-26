"""Desktop window: pick a saved site, stations or station groups and dates, then download.

Sites (url, username, optionally the password), station groups and daily tasks are
saved in config.json, see config.py. Plain ttk look (as in 0.1); the run output has a
progress bar and a coloured log.
"""

from __future__ import annotations

import datetime as dt
import os
import queue
import re
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from ._version import __version__
from .config import Config, Profile
from .downloader import (
    APP_TITLE,
    BROWSERS,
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


DOWNLOAD_LOG, ALERTS_LOG = "窗口下载", "窗口系统关注"  # what was started in the window; tasks have their own


def window_log(name: str, show):
    """A log function that shows a line and also keeps it in logs\\<name>.log, with the runs before it."""
    from .cli import log_path

    path = log_path(name)

    def log(text: str) -> None:
        show(text)
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
        except OSError:  # the run matters more than its log
            pass

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 1_000_000:
            os.replace(path, path.with_name(path.name + ".1"))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"\n━━ {dt.datetime.now():%Y-%m-%d %H:%M} 开始（tidypptsdd {__version__}） ━━\n")
    except OSError:
        pass
    return log


def station_summary(stations: list[str], limit: int = 14) -> str:
    shown = " ".join(stations[:limit])
    return f"共 {len(stations)} 台测定站：{shown}" + (" …" if len(stations) > limit else "")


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
        self.following: str | None = None

        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.v = {
            "profile": tk.StringVar(value=config.active_profile),
            "url": tk.StringVar(), "username": tk.StringVar(), "password": tk.StringVar(),
            "locations": tk.StringVar(value=config.locations),
            "date_start": tk.StringVar(value=yesterday), "date_end": tk.StringVar(value=yesterday),
            "download_path": tk.StringVar(value=config.download_path),
            "browser": tk.StringVar(value=config.browser if config.browser in BROWSERS else "edge"),
            "schedule_time": tk.StringVar(value=config.schedule_time or "07:30"),
            "schedule_name": tk.StringVar(), "schedule_count": tk.StringVar(),
            "stations": tk.StringVar(), "status": tk.StringVar(value="准备就绪"),
        }
        self.remember = tk.BooleanVar(value=False)
        self.headless = tk.BooleanVar(value=config.headless)
        self.again = tk.BooleanVar(value=False)  # for this time only, so it is not saved

        self._build()
        self.load_profile(config.active_profile)
        self.v["locations"].trace_add("write", lambda *_: self.update_stations())
        self.update_stations()
        self.alerts = AlertPanel(self, self.alerts_tab)
        self.root.after(150, self.pump)

    # ================================================================== layout
    def _build(self):
        tk, ttk, v = self.tk, self.ttk, self.v
        # Two tabs: 数据下载 (the 0.2 window as it was) and 系统关注.
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        root = self.download_tab = ttk.Frame(self.tabs)
        self.alerts_tab = ttk.Frame(self.tabs)
        self.tabs.add(root, text="  数据下载  ")
        self.tabs.add(self.alerts_tab, text="  系统关注  ")
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: self.on_tab())

        form = ttk.Frame(root, padding=12)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        def row(r, label, widget, hint=""):
            ttk.Label(form, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            widget.grid(row=r, column=1, sticky="ew", pady=3)
            if hint:
                ttk.Label(form, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=(8, 0))

        pick = ttk.Frame(form)
        pick.columnconfigure(0, weight=1)
        self.profile_box = ttk.Combobox(pick, textvariable=v["profile"], values=self.profile_names())
        self.profile_box.grid(row=0, column=0, sticky="ew")
        self.profile_box.bind("<<ComboboxSelected>>", lambda e: self.load_profile(v["profile"].get()))
        ttk.Button(pick, text="保存站点", command=self.save_profile).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(pick, text="新建", command=self.new_profile).grid(row=0, column=2, padx=(6, 0))
        ttk.Button(pick, text="删除", command=self.delete_profile).grid(row=0, column=3, padx=(6, 0))
        row(0, "站点", pick, "如 一场、二场")
        row(1, "网址", ttk.Entry(form, textvariable=v["url"]), "例如 http://192.168.1.10")
        row(2, "用户名", ttk.Entry(form, textvariable=v["username"]))
        password_row = ttk.Frame(form)
        password_row.columnconfigure(0, weight=1)
        ttk.Entry(password_row, textvariable=v["password"], show="*").grid(row=0, column=0, sticky="ew")
        ttk.Checkbutton(password_row, text="记住密码", variable=self.remember,
                        state="normal" if self.can_remember else "disabled").grid(row=0, column=1, padx=(8, 0))
        row(3, "密码", password_row, "加密保存在本机" if self.can_remember else "")

        row(4, "测定站", ttk.Entry(form, textvariable=v["locations"]), "如 606, 607、601-610 或分组名")
        self.group_bar = ttk.Frame(form)
        self.group_bar.grid(row=5, column=1, sticky="ew")
        ttk.Label(form, textvariable=v["stations"], style="Hint.TLabel").grid(row=6, column=1, columnspan=2,
                                                                            sticky="w", pady=(2, 3))

        dates = ttk.Frame(form)
        ttk.Entry(dates, textvariable=v["date_start"], width=12).pack(side="left")
        ttk.Label(dates, text=" 至 ").pack(side="left")
        ttk.Entry(dates, textvariable=v["date_end"], width=12).pack(side="left")
        for text, back, span in (("昨天", 1, 1), ("前天", 2, 1), ("近7天", 1, 7)):
            ttk.Button(dates, text=text, width=6,
                       command=lambda b=back, s=span: self.quick_dates(b, s)).pack(side="left", padx=(6, 0))
        row(7, "日期", dates, "YYYY-MM-DD，逐天下载")

        folder = ttk.Frame(form)
        folder.columnconfigure(0, weight=1)
        ttk.Entry(folder, textvariable=v["download_path"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(folder, text="选择…", command=self.browse).grid(row=0, column=1, padx=(6, 0))
        row(8, "保存到", folder)

        browser = ttk.Frame(form)
        ttk.Radiobutton(browser, text="Edge", value="edge", variable=v["browser"]).pack(side="left")
        ttk.Radiobutton(browser, text="Chrome", value="chrome", variable=v["browser"]).pack(side="left", padx=12)
        ttk.Checkbutton(browser, text="后台运行（不显示浏览器窗口）", variable=self.headless).pack(side="left", padx=12)
        row(9, "浏览器", browser)
        ttk.Checkbutton(form, text="已下载完整的也重新下载（不勾选则跳过）", variable=self.again).grid(
            row=10, column=1, columnspan=2, sticky="w", pady=(2, 0))

        buttons = ttk.Frame(root, padding=(12, 0))
        buttons.pack(fill="x")
        self.start_button = ttk.Button(buttons, text="开始下载", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(buttons, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="打开保存文件夹", command=self.open_folder).pack(side="left")

        sched = ttk.LabelFrame(root, text="每天定时下载昨天的数据（Windows 计划任务）", padding=8)
        sched.pack(fill="x", padx=12, pady=(10, 0))
        ttk.Label(sched, text="名称").pack(side="left")
        ttk.Entry(sched, textvariable=v["schedule_name"], width=12).pack(side="left", padx=(6, 12))
        ttk.Label(sched, text="时间").pack(side="left")
        ttk.Entry(sched, textvariable=v["schedule_time"], width=7).pack(side="left", padx=(6, 12))
        self.schedule_button = ttk.Button(sched, text="添加定时", command=self.make_schedule)
        self.schedule_button.pack(side="left")
        ttk.Button(sched, text="所有定时任务…", command=self.manage_schedules).pack(side="left", padx=8)
        ttk.Label(sched, textvariable=v["schedule_count"], style="Muted.TLabel").pack(side="left", padx=(4, 0))
        if os.name != "nt":
            self.schedule_button.configure(state="disabled")

        # ---------------------------------------------------------- run output (0.2 style)
        output = ttk.Frame(root, padding=(12, 10, 12, 12))
        output.pack(fill="both", expand=True)
        output.columnconfigure(0, weight=1)
        output.rowconfigure(2, weight=1)
        status = ttk.Frame(output)
        status.grid(row=0, column=0, sticky="ew")
        ttk.Label(status, text="运行信息", style="Section.TLabel").pack(side="left")
        ttk.Button(status, text="查看日志", command=self.show_download_log).pack(side="left", padx=(10, 0))
        ttk.Label(status, textvariable=v["status"], style="Muted.TLabel").pack(side="right")
        self.progress = ttk.Progressbar(output, mode="determinate")
        self.progress.grid(row=1, column=0, sticky="ew", pady=(6, 8))
        log_frame = ttk.Frame(output)
        log_frame.grid(row=2, column=0, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_box = tk.Text(log_frame, height=12, wrap="word", state="disabled", relief="flat",
                               borderwidth=0, padx=10, pady=8, font=self.mono_font,
                               background="#fafafa", foreground="#1c1c1c", highlightthickness=1,
                               highlightbackground="#d9d9d9", highlightcolor="#d9d9d9")
        scroll = ttk.Scrollbar(log_frame, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=scroll.set)
        self.log_box.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        for tag, color in (("time", "#8a8a8a"), ("ok", "#0f7b0f"), ("empty", "#9a6700"),
                           ("fail", "#c42b1c"), ("info", "#1c1c1c")):
            self.log_box.tag_configure(tag, foreground=color)

        self.refresh_groups()
        self.refresh_schedule_count()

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
            ttk.Button(self.group_bar, text=f"+ {name}", style="Small.TButton",
                       command=lambda n=name: self.add_to_locations(n)).pack(side="left", padx=(0, 6))
        ttk.Button(self.group_bar, text="管理分组…", style="Small.TButton",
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
            self.v["stations"].set("填写测定站编号（如 606, 607 或 601-610），或点上面的分组")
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
        job.again = self.again.get()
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
        log = window_log(DOWNLOAD_LOG, lambda text: self.messages.put(("log", text)))
        try:
            with_data, n_empty, failures = run_download(job, log, self.stop_event)
        except (ValueError, DownloadError) as error:
            log(f"错误：{error}")
            self.messages.put(("done", ("下载未完成", str(error), False)))
            return
        except Exception as error:  # noqa: BLE001
            log("意外错误：\n" + traceback.format_exc())
            self.messages.put(("done", ("下载未完成", f"{type(error).__name__}: {error}", False)))
            return
        if not (with_data or n_empty or failures or self.stop_event.is_set()):
            text = "这些日期都已下载完整，没有需要下载的。要重新下载，请勾选“已下载完整的也重新下载”。"
            log(text)
            self.messages.put(("done", ("下载完成", text, True)))
            return
        summary = f"有数据 {with_data} 个，无数据 {n_empty} 个，失败 {len(failures)} 个。"
        log("完成。" + summary)
        body = summary + ("\n\n" + "\n".join(failures[:15]) if failures else "")
        self.messages.put(("done", ("下载完成" if not failures else "部分下载失败", body, not failures)))

    def show_download_log(self):
        from tkinter import messagebox

        from .cli import log_path

        path = log_path(DOWNLOAD_LOG)
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "还没有在窗口里下载过。定时任务的日志在“所有定时任务…”里查看。", parent=self.root)

    def stop(self):
        self.stop_event.set()
        self.append("当前文件下载完后停止…")

    def append(self, text: str):
        kind = {"✓": "ok", "○": "empty", "✗": "fail"}.get(text[:1], "info")
        if text.startswith(("错误", "意外错误")):
            kind = "error"
        total = re.search(r"= (\d+) 个文件", text)
        if total:  # known only once the complete files are left out
            self.total = int(total.group(1))
            self.progress.configure(maximum=max(self.total, 1))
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
    def refresh_schedule_count(self):
        n = len(self.config.schedules)
        paused = sum(1 for entry in self.config.schedules if entry.get("paused"))
        self.v["schedule_count"].set(f"已设置 {n} 个" + (f"（{paused} 个暂停）" if paused else "") if n else "还没有定时任务")
        if not self.v["schedule_name"].get().strip():
            self.v["schedule_name"].set(self.v["locations"].get().strip().split(" ")[0] if self.v["locations"].get().strip() else "")

    def make_schedule(self):
        from tkinter import messagebox

        from . import schedule

        try:
            job, _ = self.checked_job(need_dates=False)
            profile = self.v["profile"].get().strip()
            if not profile or not self.remember.get():
                raise ValueError("定时下载需要先保存站点，并勾选“记住密码”。")
            name = schedule.check_schedule_name(self.v["schedule_name"].get() or job.locations)
            time = self.v["schedule_time"].get().strip()
            if not self.save_profile(quiet=True):
                return
            entry = {"name": name, "time": time, "profile": profile, "locations": job.locations,
                     "download_path": job.download_path, "browser": job.browser}
            register_schedule(entry)
            replaced = self.config.schedule(name) is not None
            self.config.set_schedule(entry)
            self.config.save()
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有设置定时", str(error), parent=self.root)
            return
        self.refresh_schedule_count()
        self.append(f"已{'更新' if replaced else '添加'}定时任务“{name}”：每天 {time} 用站点“{profile}”下载昨天的 {job.locations}。")

    def manage_schedules(self):
        return ScheduleDialog(self)

    def on_tab(self):
        """Opening 系统关注 shows the site chosen on 数据下载, with fresh statistics."""
        if self.tabs.index("current") == 1 and getattr(self, "alerts", None):
            self.alerts.show_site(self.v["profile"].get().strip())

    def follow_task(self, name: str, log: Path, on_done=None, timeout_s: int = 90):
        """Show the log of a running scheduled task live in 运行信息, with the progress bar."""
        self.following = name
        self.start_button.configure(state="disabled")
        self.total, self.counts = 0, {"ok": 0, "empty": 0, "fail": 0}
        self.progress.configure(value=0, maximum=1)
        self.set_status(f"定时任务“{name}”启动中…")
        self.append(f"—— 立即运行定时任务“{name}”（由 Windows 任务计划程序在后台运行）——")
        state = {"pos": 0, "waited": 0.0}

        def finish(message: str, ok: bool):
            from tkinter import messagebox

            self.following = None
            self.start_button.configure(state="normal")
            if on_done:
                on_done()
            (messagebox.showinfo if ok else messagebox.showwarning)(f"定时任务“{name}”", message, parent=self.root)

        def poll():
            try:
                with open(log, "rb") as handle:
                    handle.seek(state["pos"])
                    data = handle.read()
                end = data.rfind(b"\n") + 1  # only whole lines; the rest comes next time
                state["pos"] += end
                chunk = data[:end].decode("utf-8", errors="replace")
            except OSError:
                chunk = None
            if chunk is None:
                state["waited"] += 0.5
                if state["waited"] >= timeout_s:
                    self.append("✗ 定时任务没有启动。请在 Windows“任务计划程序”的 tidypptsdd 文件夹里查看这个任务。")
                    self.set_status("定时任务没有启动")
                    finish("定时任务没有启动。", False)
                    return
                self.root.after(500, poll)
                return
            done = None
            for line in chunk.splitlines():
                text = re.sub(r"^\[[\d\- :]+\]\s*", "", line)
                if not text:
                    continue
                self.append(text)
                if text.startswith(("完成。", "错误：", "意外错误：")):
                    done = text
            if done:
                ok = done.startswith("完成。") and "失败 0 个" in done
                finish(done, ok)
                return
            self.root.after(500, poll)

        self.root.after(500, poll)


def register_schedule(entry: dict) -> None:
    from . import schedule

    schedule.schedule_daily(entry["name"], entry["time"], [
        "--profile", entry["profile"], "--locations", entry["locations"],
        "--out", entry["download_path"], "--browser", entry.get("browser", "edge")],
        enabled=not entry.get("paused"))


def toggle_paused(entry: dict) -> None:
    """Pause or resume a task in Windows and in its entry, where "paused" is the day it was paused."""
    from . import schedule

    schedule.set_enabled(entry["name"], bool(entry.get("paused")))
    if not entry.pop("paused", None):
        entry["paused"] = dt.date.today().isoformat()


class ScheduleDialog:
    """All daily tasks: when they run next, how the last run went; edit, run now, delete."""

    COLUMNS = (("name", "名称", 90), ("time", "时间", 55), ("profile", "站点", 70), ("locations", "测定站", 150),
               ("browser", "浏览器", 60), ("next", "下次运行", 125), ("last", "上次运行", 125),
               ("result", "上次结果", 80))

    def __init__(self, app: App):
        tk, ttk = app.tk, app.ttk
        self.app, self.config = app, app.config
        self.win = win = tk.Toplevel(app.root)
        win.title("所有定时任务")
        win.transient(app.root)
        win.geometry("860x490")
        win.minsize(760, 430)

        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=[c[0] for c in self.COLUMNS], show="headings", height=8,
                                 selectmode="browse")
        for key, title, width in self.COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key in ("locations",), anchor="w")
        self.tree.tag_configure("bad", foreground="#c42b1c")
        self.tree.tag_configure("good", foreground="#0f7b0f")
        self.tree.tag_configure("paused", foreground="#8a8a8a")
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        bar = ttk.Scrollbar(frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.grid(row=0, column=1, sticky="ns")

        edit = ttk.LabelFrame(frame, text="选中的定时任务", padding=8)
        edit.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        edit.columnconfigure(3, weight=1)
        self.v = {k: tk.StringVar() for k in ("name", "time", "profile", "locations", "download_path", "browser")}
        ttk.Label(edit, text="名称").grid(row=0, column=0, sticky="w")
        ttk.Entry(edit, textvariable=self.v["name"], width=14).grid(row=0, column=1, sticky="w", padx=(6, 12))
        ttk.Label(edit, text="测定站").grid(row=0, column=2, sticky="w")
        # Pick a saved group from the list, or type stations, ranges and group names.
        self.locations_box = ttk.Combobox(edit, textvariable=self.v["locations"], values=list(self.config.groups))
        self.locations_box.grid(row=0, column=3, sticky="ew", padx=(6, 0))
        self.stations = tk.StringVar()
        ttk.Label(edit, textvariable=self.stations, style="Hint.TLabel").grid(row=3, column=1, columnspan=3,
                                                                            sticky="w", pady=(6, 0))
        self.v["locations"].trace_add("write", lambda *_: self.preview())
        ttk.Label(edit, text="时间").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(edit, textvariable=self.v["time"], width=14).grid(row=1, column=1, sticky="w", padx=(6, 12),
                                                                   pady=(6, 0))
        ttk.Label(edit, text="站点").grid(row=1, column=2, sticky="w", pady=(6, 0))
        ttk.Combobox(edit, textvariable=self.v["profile"], values=app.profile_names(), state="readonly",
                     width=16).grid(row=1, column=3, sticky="w", padx=(6, 0), pady=(6, 0))
        ttk.Label(edit, text="保存到").grid(row=2, column=0, sticky="w", pady=(6, 0))
        folder = ttk.Frame(edit)
        folder.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(6, 0), pady=(6, 0))
        folder.columnconfigure(0, weight=1)
        ttk.Entry(folder, textvariable=self.v["download_path"]).grid(row=0, column=0, sticky="ew")
        ttk.Button(folder, text="同首页", command=self.use_main_folder).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(folder, text="选择…", command=self.browse).grid(row=0, column=2, padx=(6, 0))

        self.paused = tk.StringVar()
        self.paused_label = ttk.Label(frame, textvariable=self.paused, style="Muted.TLabel", wraplength=820,
                                      justify="left")
        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        made = {}
        for text, command in (("保存修改", self.save), ("立即运行", self.run_now), ("暂停", self.pause),
                              ("查看日志", self.show_log), ("删除", self.delete), ("刷新", self.reload)):
            made[text] = ttk.Button(buttons, text=text, command=command)
            made[text].pack(side="left", padx=(0, 8))
        self.run_button, self.pause_button = made["立即运行"], made["暂停"]
        ttk.Button(buttons, text="关闭", command=win.destroy).pack(side="right")
        self.status_request = 0
        self.reload()

    def selected(self) -> str | None:
        chosen = self.tree.selection()
        return chosen[0] if chosen else None

    def reload(self, status: dict | None = None):
        """Fill the list at once from the settings; Windows' run times come in the background
        (asking the Task Scheduler takes a few seconds)."""
        if status is None:
            self.fill(None)
            self.status_request += 1
            request = self.status_request

            def ask():
                from . import schedule

                result = schedule.task_status()
                self.win.after(0, lambda: self.fill(result) if request == self.status_request and
                               self.win.winfo_exists() else None)

            threading.Thread(target=ask, daemon=True).start()
        else:
            self.fill(status)

    def fill(self, status: dict | None):
        self.locations_box.configure(values=list(self.config.groups))
        keep = self.selected()
        self.tree.delete(*self.tree.get_children())
        for entry in self.config.schedules:
            info = (status or {}).get(entry["name"], {})
            if status is None:
                result, tag = "读取中…", ""
            elif os.name == "nt" and not info:
                result, tag = "Windows 中没有这个任务", "bad"
            else:
                result = info.get("result_text", "")
                tag = "good" if result == "成功" else "bad" if result and result not in ("还没运行过", "正在运行") else ""
            if entry.get("paused") and tag != "bad":
                tag = "paused"
            self.tree.insert("", "end", iid=entry["name"], tags=(tag,), values=(
                entry["name"], entry["time"], entry["profile"], entry["locations"],
                "Chrome" if entry.get("browser") == "chrome" else "Edge",
                "已暂停" if entry.get("paused") else info.get("next", ""), info.get("last", ""), result))
        for name, info in (status or {}).items():
            if info.get("legacy") and not self.tree.exists(name):
                self.tree.insert("", "end", iid=name, tags=("bad",), values=(
                    name, "", "", "旧版的定时任务，建议删除后重新添加", "", info.get("next", ""),
                    info.get("last", ""), info.get("result_text", "")))
        target = keep if keep and self.tree.exists(keep) else next(iter(self.tree.get_children()), None)
        if target:
            self.tree.selection_set(target)
        self.app.refresh_schedule_count()

    def show(self):
        entry = self.config.schedule(self.selected() or "")
        for key, var in self.v.items():
            var.set((entry or {}).get(key, ""))
        if entry and not self.v["download_path"].get().strip():
            self.use_main_folder()  # default: the folder of the main window
        paused = bool((entry or {}).get("paused"))
        self.pause_button.configure(text="恢复" if paused else "暂停", state="normal" if entry else "disabled")
        self.run_button.configure(state="disabled" if paused else "normal")
        if paused:
            self.paused.set(self.paused_text(entry))
            self.paused_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        else:
            self.paused_label.grid_remove()

    def paused_text(self, entry: dict) -> str:
        """What a paused task does, and which data it fetches when it is resumed."""
        from .cli import CATCH_UP_DAYS

        since = dt.date.fromisoformat(entry["paused"])
        days = (dt.date.today() - since).days
        text = f"{since:%m-%d} 起暂停：到点不运行，设置都保留。"
        if days < CATCH_UP_DAYS:
            return text + f"恢复后，下次运行会补最近 {CATCH_UP_DAYS} 天缺的数据。"
        return text + f"已暂停 {days} 天，恢复后只补最近 {CATCH_UP_DAYS} 天，更早的请在“数据下载”里选日期手动下载。"

    def pause(self):
        """暂停 or 恢复 the chosen task."""
        from tkinter import messagebox

        entry = self.config.schedule(self.selected() or "")
        if not entry:
            return
        try:
            toggle_paused(entry)
            self.config.save()
        except (RuntimeError, OSError) as error:
            messagebox.showwarning("没有改变", str(error), parent=self.win)
            return
        self.reload()

    def main_folder(self) -> str:
        return self.app.v["download_path"].get().strip()

    def use_main_folder(self):
        self.v["download_path"].set(self.main_folder())

    def browse(self):
        from tkinter import filedialog

        chosen = filedialog.askdirectory(parent=self.win,
                                         initialdir=self.v["download_path"].get() or self.main_folder() or str(Path.home()))
        if chosen:
            self.v["download_path"].set(chosen)

    def preview(self):
        text = self.v["locations"].get().strip()
        if not text:
            self.stations.set("从下拉列表选分组，或填测定站编号，如 606, 607、601-610")
            return
        try:
            self.stations.set(station_summary(parse_locations(text, self.config.groups)))
        except ValueError as error:
            self.stations.set(f"⚠ {error}")

    def save(self):
        from tkinter import messagebox

        from . import schedule

        old = self.selected()
        if not old or not self.config.schedule(old):
            return
        entry = {k: var.get().strip() for k, var in self.v.items()}
        entry["browser"] = self.config.schedule(old).get("browser", "edge")
        if self.config.schedule(old).get("paused"):  # stays paused
            entry["paused"] = self.config.schedule(old)["paused"]
        try:
            entry["name"] = schedule.check_schedule_name(entry["name"])
            parse_locations(entry["locations"], self.config.groups)
            profile = self.config.profile(entry["profile"])
            if profile is None or not profile.remembers_password:
                raise ValueError("这个站点没有保存密码，定时任务无法登录。请先在主窗口为它勾选“记住密码”并保存站点。")
            register_schedule(entry)
            if entry["name"] != old:
                schedule.unschedule(old)
            self.config.set_schedule(entry, old_name=old)
            self.config.save()
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有保存", str(error), parent=self.win)
            return
        self.reload()
        self.tree.selection_set(entry["name"])

    def run_now(self):
        """Start the real scheduled task now and follow its log in the main window."""
        from tkinter import messagebox

        from . import schedule
        from .cli import log_path

        name = self.selected()
        if not name or not self.config.schedule(name):
            return
        if self.app.following:
            messagebox.showinfo("请稍等", f"“{self.app.following}”还在运行。", parent=self.win)
            return
        log = log_path(name)
        try:
            log.unlink(missing_ok=True)  # so that only this run's lines are shown
            schedule.run_now(name)
        except (RuntimeError, OSError) as error:
            messagebox.showwarning("没有运行", str(error), parent=self.win)
            return
        self.app.follow_task(name, log, on_done=lambda: self.win.winfo_exists() and self.reload())
        self.win.lower(self.app.root)
        self.app.root.lift()

    def show_log(self):
        from tkinter import messagebox

        from .cli import log_path

        name = self.selected()
        path = log_path(name) if name else None
        if path and path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "这个定时任务还没有运行过。", parent=self.win)

    def delete(self):
        from tkinter import messagebox

        from . import schedule

        name = self.selected()
        if not name or not messagebox.askyesno("删除定时任务", f"删除定时任务“{name}”？", parent=self.win):
            return
        schedule.unschedule(name)
        self.config.remove_schedule(name)
        self.config.save()
        self.reload()


ALERT_TASK_PREFIX = "系统关注-"


class AlertPanel:
    """The 系统关注 tab: delete the alerts now or every N minutes; history and statistics."""

    KIND_COLUMNS = (("类型", 260), ("次数", 60), ("测定站数", 70), ("最近一次", 130))
    STATION_COLUMNS = (("名字", 160), ("次数", 60), ("最常见类型", 240), ("最近一次", 130))
    RECENT_COLUMNS = (("日期", 125), ("VPU", 70), ("名字", 110), ("系统提示", 300), ("已删除", 50))
    DAY_COLUMNS = (("日期", 90), ("检查次数", 65), ("删除", 50), ("警报", 50), ("最多的类型", 190),
                   ("最常报警的测定站", 150), ("出错", 45))

    def __init__(self, app: App, parent):
        tk, ttk = app.tk, app.ttk
        self.app, self.config = app, app.config
        self.messages: queue.Queue = queue.Queue()
        self.busy = False
        self.win = parent

        frame = ttk.Frame(parent, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        self.profile = tk.StringVar(value=app.v["profile"].get().strip() or self.config.active_profile)
        self.url = tk.StringVar()
        self.minutes = tk.StringVar(value="10")
        self.task_text = tk.StringVar()
        self.summary = tk.StringVar()

        top = ttk.Frame(frame)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(3, weight=1)
        ttk.Label(top, text="站点").grid(row=0, column=0, sticky="w")
        box = ttk.Combobox(top, textvariable=self.profile, values=app.profile_names(), state="readonly", width=14)
        box.grid(row=0, column=1, sticky="w", padx=(6, 12))
        box.bind("<<ComboboxSelected>>", lambda e: self.load())
        ttk.Label(top, text="页面网址").grid(row=0, column=2, sticky="w")
        ttk.Entry(top, textvariable=self.url).grid(row=0, column=3, sticky="ew", padx=(6, 0))
        ttk.Label(top, text="可不填：默认打开 网址/system/AlarmPage.web，再不行从“维护”菜单进入",
                  style="Muted.TLabel").grid(row=1, column=2, columnspan=2, sticky="w", pady=(2, 0))

        now = ttk.Frame(frame)
        now.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.run_button = ttk.Button(now, text="立即检查并删除", command=lambda: self.run(True))
        self.run_button.pack(side="left")
        self.look_button = ttk.Button(now, text="只检查不删除", command=lambda: self.run(False))
        self.look_button.pack(side="left", padx=8)
        ttk.Button(now, text="打开历史文件", command=self.open_history).pack(side="right")

        timer = ttk.LabelFrame(frame, text="定时删除（Windows 计划任务，后台运行）", padding=8)
        timer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        row = ttk.Frame(timer)
        row.pack(fill="x")
        ttk.Label(row, text="每").pack(side="left")
        ttk.Entry(row, textvariable=self.minutes, width=5).pack(side="left", padx=4)
        ttk.Label(row, text="分钟").pack(side="left")
        self.on_button = ttk.Button(row, text="开启定时", command=self.schedule_on)
        self.on_button.pack(side="left", padx=(12, 0))
        self.off_button = ttk.Button(row, text="关闭定时", command=self.schedule_off)
        self.off_button.pack(side="left", padx=8)
        ttk.Button(row, text="所有定时任务…", command=self.manage_tasks).pack(side="left")
        ttk.Label(timer, textvariable=self.task_text, style="Muted.TLabel").pack(side="bottom", anchor="w",
                                                                                 pady=(8, 0), before=row)
        if os.name != "nt":
            self.on_button.configure(state="disabled")

        stats = ttk.Frame(frame)
        stats.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        stats.columnconfigure(0, weight=1)
        stats.rowconfigure(2, weight=1)
        head = ttk.Frame(stats)
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="历史统计", style="Section.TLabel").pack(side="left")
        ttk.Label(head, textvariable=self.summary, style="Muted.TLabel").pack(side="left", padx=(10, 0))
        ttk.Button(head, text="刷新", command=self.refresh).pack(side="right")
        tabs = ttk.Notebook(stats)
        tabs.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        self.warning = tk.StringVar()
        self.warning_label = ttk.Label(stats, textvariable=self.warning, style="Alert.TLabel", wraplength=730,
                                       justify="left")
        self.day_tree = self._tree(tabs, "每日汇总", self.DAY_COLUMNS)
        self.kind_tree = self._tree(tabs, "按警报类型", self.KIND_COLUMNS)
        self.station_tree = self._tree(tabs, "按测定站", self.STATION_COLUMNS)
        self.recent_tree = self._tree(tabs, "全部记录", self.RECENT_COLUMNS)

        self.log_box = tk.Text(frame, height=7, wrap="word", state="disabled", relief="flat", borderwidth=0,
                               padx=8, pady=6, font=app.mono_font, background="#fafafa",
                               highlightthickness=1, highlightbackground="#d9d9d9")
        self.log_box.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        for tag, color in (("time", "#8a8a8a"), ("ok", "#0f7b0f"), ("alert", "#9a6700"),
                           ("fail", "#c42b1c"), ("info", "#1c1c1c")):
            self.log_box.tag_configure(tag, foreground=color)

        self.box = box
        self.load()
        self.win.after(150, self.pump)
        self.win.after(60_000, self.auto_refresh)

    def show_site(self, name: str):
        self.box.configure(values=self.app.profile_names())
        if name and name != self.profile.get():
            self.profile.set(name)
            self.load()
        else:
            self.refresh()

    def _tree(self, tabs, title, columns):
        ttk = self.app.ttk
        holder = ttk.Frame(tabs)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        tree = ttk.Treeview(holder, columns=[c[0] for c in columns], show="headings", height=8)
        for key, width in columns:
            tree.heading(key, text=key)
            tree.column(key, width=width, anchor="w", stretch=key in ("类型", "最常见类型", "系统提示", "最多的类型"))
        tree.tag_configure("bad", foreground="#c42b1c")
        tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(holder, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.grid(row=0, column=1, sticky="ns")
        tabs.add(holder, text=title)
        return tree

    # ------------------------------------------------------------------ state
    def task_name(self) -> str:
        return ALERT_TASK_PREFIX + self.profile.get().strip()

    def load(self):
        name = self.profile.get().strip()
        self.url.set(self.config.alert_urls.get(name, ""))
        entry = next((s for s in self.config.alert_schedules if s.get("name") == self.task_name()), None)
        if entry:
            self.minutes.set(str(entry.get("minutes", 10)))
        self.refresh()

    def last_run(self) -> str:
        """When the scheduled task last ran and its result, from its log."""
        from .cli import log_path

        path = log_path(self.task_name())
        try:
            lines = path.read_text(encoding="utf-8").strip().splitlines()
        except OSError:
            return ""
        last = re.sub(r"^\[\d{4}-(\d\d-\d\d \d\d:\d\d):\d\d\]\s*", r"\1 ", lines[-1]) if lines else ""
        last = re.sub(r"系统关注 \d+ 条，新记录 \d+ 条，", "", last.replace("完成。", ""))
        return f"上次运行 {last}" if last else ""

    def auto_refresh(self):
        """While 系统关注 is shown, read the history again every minute (the scheduled task adds to it)."""
        try:
            if self.app.tabs.index("current") == 1 and not self.busy:
                self.refresh()
        except Exception:  # noqa: BLE001 - the window is closing
            return
        self.win.after(60_000, self.auto_refresh)

    def save_url(self):
        name, url = self.profile.get().strip(), self.url.get().strip()
        if url:
            self.config.alert_urls[name] = url
        else:
            self.config.alert_urls.pop(name, None)
        self.config.save()

    def refresh(self):
        from .alerts import read_history, statistics

        entry = next((s for s in self.config.alert_schedules if s.get("name") == self.task_name()), None)
        from .alerts import read_runs

        today = [r for r in read_runs(site=self.profile.get().strip())
                 if r.get("开始时间", "").startswith(dt.date.today().isoformat())]
        deleted = sum(int(r.get("删除") or 0) for r in today)
        status = "状态：未开启。" if not entry else "状态：已暂停，在“所有定时任务…”里恢复。" if entry.get("paused") \
            else f"状态：已开启，每 {entry.get('minutes')} 分钟一次。"
        self.task_text.set(status + (f"今天检查 {len(today)} 次，删除 {deleted} 条。" if today else "") + self.last_run())

        from .alerts import daily_summary, repeated_alerts

        rows = read_history()
        site = self.profile.get().strip()
        stats = statistics(rows, site)
        repeated = repeated_alerts(rows, site)
        bad = {r["名字"] for r in repeated}
        if repeated:
            shown = "；".join(f"{r['名字']} {r['次数']} 次（{r['类型']}，最近 {r['最近一次'][5:]}）" for r in repeated[:4])
            more = f" 等 {len(repeated)} 个测定站" if len(repeated) > 4 else ""
            self.warning.set(f"⚠ 反复报警（24 小时内，同一测定站 1 小时内 3 次以上）：{shown}{more}。"
                             "这通常是设备真有问题，删除警报解决不了，请到现场检查。")
            self.warning_label.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        else:
            self.warning.set("")
            self.warning_label.grid_remove()
        self.day_tree.delete(*self.day_tree.get_children())
        for d in daily_summary(read_runs(), rows, site):
            self.day_tree.insert("", "end", values=[d[k] for k, _ in self.DAY_COLUMNS])
        if stats["total"]:
            self.summary.set(f"累计 {stats['total']} 次，{len(stats['kinds'])} 种类型，"
                             f"{len(stats['stations'])} 个测定站；最近一次 {stats['last']}")
        else:
            self.summary.set("还没有记录")
        for tree, items, keys in ((self.kind_tree, stats["kinds"], self.KIND_COLUMNS),
                                  (self.station_tree, stats["stations"], self.STATION_COLUMNS)):
            tree.delete(*tree.get_children())
            for item in items:
                tree.insert("", "end", values=[item[k] for k, _ in keys],
                            tags=("bad",) if tree is self.station_tree and item["名字"] in bad else ())
        self.recent_tree.delete(*self.recent_tree.get_children())
        mine = [r for r in rows if r.get("站点") == self.profile.get().strip()]
        for r in sorted(mine, key=lambda r: r.get("日期", ""), reverse=True):
            self.recent_tree.insert("", "end", values=[r.get(k, "") for k, _ in self.RECENT_COLUMNS])

    # ------------------------------------------------------------------ run now
    def job(self):
        profile = self.config.profile(self.profile.get().strip())
        if profile is None:
            raise ValueError("请先在主窗口保存站点。")
        app = self.app
        password = app.v["password"].get() if profile.name == app.v["profile"].get().strip() else ""
        settings = self.config.job("", "", password=password or profile.password())
        settings.url, settings.username = profile.url, profile.username
        settings.browser = app.v["browser"].get()
        settings.headless = app.headless.get()
        if not settings.password:
            raise ValueError("这个站点没有密码。请在主窗口填写密码（或勾选“记住密码”）并保存站点。")
        return profile.name, settings

    def run(self, delete: bool):
        from tkinter import messagebox

        if self.busy:
            return
        try:
            site, settings = self.job()
        except ValueError as error:
            messagebox.showwarning("请检查", str(error), parent=self.win)
            return
        self.save_url()
        self.busy = True
        for b in (self.run_button, self.look_button):
            b.configure(state="disabled")
        threading.Thread(target=self.worker, args=(site, settings, delete, self.url.get().strip()),
                         daemon=True).start()

    def worker(self, site, settings, delete, url):
        from .alerts import run_alerts

        log = window_log(ALERTS_LOG, lambda text: self.messages.put(("log", text)))
        try:
            r = run_alerts(settings, log, site=site, delete=delete, alerts_url=url)
            log(f"完成。系统关注 {r['seen']} 条，新记录 {r['new']} 条，已删除 {r['deleted']} 条，未删除 {r['left']} 条。")
        except (ValueError, DownloadError) as error:
            log(f"错误：{error}")
        except Exception as error:  # noqa: BLE001
            log(f"意外错误：{type(error).__name__}: {error}")
        self.messages.put(("done", None))

    def pump(self):
        if not self.win.winfo_exists():
            return
        while True:
            try:
                kind, payload = self.messages.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.append(payload)
            else:
                self.busy = False
                for b in (self.run_button, self.look_button):
                    b.configure(state="normal")
                self.refresh()
        self.win.after(150, self.pump)

    def append(self, text: str):
        tag = "ok" if text.startswith(("✓", "完成")) else "alert" if text.startswith("!") else \
            "fail" if text.startswith(("✗", "错误", "意外错误")) else "info"
        box = self.log_box
        box.configure(state="normal")
        box.insert("end", f"{dt.datetime.now():%H:%M:%S}  ", "time")
        box.insert("end", text + "\n", tag)
        box.see("end")
        box.configure(state="disabled")

    # ------------------------------------------------------------------ schedule
    def schedule_on(self):
        from tkinter import messagebox

        from . import schedule

        profile = self.config.profile(self.profile.get().strip())
        try:
            if profile is None or not profile.remembers_password:
                raise ValueError("定时删除需要先保存站点，并勾选“记住密码”。")
            minutes = int(self.minutes.get().strip())
            name = self.task_name()
            browser = self.app.v["browser"].get()
            self.save_url()
            schedule.schedule_every(name, minutes, ["--profile", profile.name, "--browser", browser])
            self.config.set_alert_schedule({"name": name, "minutes": minutes, "profile": profile.name,
                                            "browser": browser})
            self.config.save()
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有开启定时", str(error), parent=self.win)
            return
        self.refresh()
        self.append(f"已开启定时：每 {minutes} 分钟检查站点“{profile.name}”的系统关注并删除（后台运行）。")

    def schedule_off(self):
        from . import schedule

        name = self.task_name()
        schedule.unschedule(name)
        self.config.remove_alert_schedule(name)
        self.config.save()
        self.refresh()
        self.append("已关闭定时删除。")

    def manage_tasks(self):
        return AlertTaskDialog(self)

    def show_log(self):
        from tkinter import messagebox

        from .cli import log_path

        path = log_path(self.task_name())
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "定时删除还没有运行过。", parent=self.win)

    def open_history(self):
        from tkinter import messagebox

        from .alerts import history_path

        path = history_path()
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有历史", "还没有记录过系统关注。", parent=self.win)


class AlertTaskDialog:
    """All 系统关注 tasks (one per site): interval, next and last run, the last result; below,
    every run of the chosen site: when, how it was started, how many alerts it found and deleted."""

    COLUMNS = (("站点", 90), ("间隔", 80), ("浏览器", 60), ("下次运行", 125), ("上次运行", 125), ("上次结果", 150))
    RUN_COLUMNS = (("开始时间", 140), ("方式", 55), ("有效", 45), ("删除", 45), ("未删除", 55), ("结果", 150),
                   ("用时(秒)", 60))

    def __init__(self, panel: "AlertPanel"):
        tk, ttk = panel.app.tk, panel.app.ttk
        self.panel, self.app, self.config = panel, panel.app, panel.config
        self.win = win = tk.Toplevel(self.app.root)
        win.title("系统关注：所有定时任务")
        win.transient(self.app.root)
        win.geometry("880x600")
        win.minsize(820, 520)
        frame = ttk.Frame(win, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)

        self.tree = ttk.Treeview(frame, columns=[c[0] for c in self.COLUMNS], show="headings", height=4,
                                 selectmode="browse")
        for key, width in self.COLUMNS:
            self.tree.heading(key, text=key)
            self.tree.column(key, width=width, anchor="w", stretch=key == "上次结果")
        self.tree.tag_configure("bad", foreground="#c42b1c")
        self.tree.tag_configure("good", foreground="#0f7b0f")
        self.tree.tag_configure("paused", foreground="#8a8a8a")
        self.tree.grid(row=0, column=0, sticky="ew")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())

        edit = ttk.Frame(frame)
        edit.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.minutes = tk.StringVar()
        self.browser = tk.StringVar()
        ttk.Label(edit, text="间隔 每").pack(side="left")
        ttk.Entry(edit, textvariable=self.minutes, width=5).pack(side="left", padx=4)
        ttk.Label(edit, text="分钟").pack(side="left")
        ttk.Label(edit, text="浏览器").pack(side="left", padx=(16, 4))
        ttk.Combobox(edit, textvariable=self.browser, values=["Edge", "Chrome"], state="readonly",
                     width=8).pack(side="left")
        made = {}
        for text, command in (("保存修改", self.save), ("立即运行", self.run_now), ("暂停", self.pause),
                              ("查看日志", self.show_log), ("删除", self.delete)):
            made[text] = ttk.Button(edit, text=text, command=command)
            made[text].pack(side="left", padx=(8, 0))
        self.run_button, self.pause_button = made["立即运行"], made["暂停"]

        head = ttk.Frame(frame)
        head.grid(row=2, column=0, sticky="ew", pady=(14, 4))
        self.runs_title = tk.StringVar(value="运行记录")
        self.runs_summary = tk.StringVar()
        ttk.Label(head, textvariable=self.runs_title, style="Section.TLabel").pack(side="left")
        ttk.Label(head, textvariable=self.runs_summary, style="Muted.TLabel").pack(side="left", padx=(10, 0))
        runs = ttk.Frame(frame)
        runs.grid(row=3, column=0, sticky="nsew")
        runs.columnconfigure(0, weight=1)
        runs.rowconfigure(0, weight=1)
        self.runs = ttk.Treeview(runs, columns=[c[0] for c in self.RUN_COLUMNS], show="headings")
        for key, width in self.RUN_COLUMNS:
            self.runs.heading(key, text=key)
            self.runs.column(key, width=width, anchor="w", stretch=key == "结果")
        self.runs.tag_configure("bad", foreground="#c42b1c")
        self.runs.tag_configure("good", foreground="#0f7b0f")
        self.runs.tag_configure("muted", foreground="#8a8a8a")
        self.runs.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(runs, command=self.runs.yview)
        self.runs.configure(yscrollcommand=bar.set)
        bar.grid(row=0, column=1, sticky="ns")

        bottom = ttk.Frame(frame)
        bottom.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(bottom, text="打开运行记录文件", command=self.open_runs).pack(side="left")
        ttk.Button(bottom, text="刷新", command=self.reload).pack(side="left", padx=8)
        ttk.Button(bottom, text="关闭", command=win.destroy).pack(side="right")
        self.status_request = 0
        self.reload()

    def selected(self):
        chosen = self.tree.selection()
        return next((s for s in self.config.alert_schedules if s.get("name") == (chosen[0] if chosen else None)),
                    None)

    def reload(self, status: dict | None = None):
        if status is None:
            self.fill(None)
            self.status_request += 1
            request = self.status_request

            def ask():
                from . import schedule

                result = schedule.task_status()
                self.win.after(0, lambda: self.fill(result) if request == self.status_request and
                               self.win.winfo_exists() else None)

            threading.Thread(target=ask, daemon=True).start()
        else:
            self.fill(status)

    def fill(self, status: dict | None):
        from .alerts import read_runs

        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for entry in self.config.alert_schedules:
            info = (status or {}).get(entry["name"], {})
            last = next(iter(read_runs(site=entry.get("profile"))), {})
            result = last.get("结果", "还没运行过")
            if last.get("删除"):
                result += f"（删除 {last['删除']} 条）" if last["删除"] != "0" else ""
            tag = "bad" if result.startswith("出错") or (status is not None and os.name == "nt" and not info) \
                else "good" if last else ""
            if status is not None and os.name == "nt" and not info:
                result = "Windows 中没有这个任务"
            if entry.get("paused") and tag != "bad":
                tag = "paused"
            self.tree.insert("", "end", iid=entry["name"], tags=(tag,), values=(
                entry.get("profile", ""), f"每 {entry.get('minutes')} 分钟",
                "Chrome" if entry.get("browser") == "chrome" else "Edge",
                "已暂停" if entry.get("paused") else info.get("next", "读取中…" if status is None else ""),
                info.get("last") or last.get("开始时间", "")[:16], result))
        target = keep[0] if keep and self.tree.exists(keep[0]) else next(iter(self.tree.get_children()), None)
        if target:
            self.tree.selection_set(target)
        else:
            self.show()

    def show(self):
        from .alerts import read_runs

        entry = self.selected()
        self.minutes.set(str((entry or {}).get("minutes", "")))
        self.browser.set("Chrome" if (entry or {}).get("browser") == "chrome" else "Edge" if entry else "")
        paused = bool((entry or {}).get("paused"))
        self.pause_button.configure(text="恢复" if paused else "暂停", state="normal" if entry else "disabled")
        self.run_button.configure(state="disabled" if paused else "normal")
        site = (entry or {}).get("profile", "")
        self.runs.delete(*self.runs.get_children())
        rows = read_runs(site=site) if entry else []
        self.runs_title.set(f"运行记录：{site}" if entry else "运行记录（还没有定时任务）")
        today = [r for r in rows if r.get("开始时间", "").startswith(dt.date.today().isoformat())]
        self.runs_summary.set(f"共 {len(rows)} 次；今天 {len(today)} 次，删除 "
                              f"{sum(int(r.get('删除') or 0) for r in today)} 条" if rows else "")
        for r in rows[:500]:
            outcome = r.get("结果", "")
            tag = "bad" if outcome.startswith("出错") else "good" if r.get("删除") not in ("", "0") else "muted"
            self.runs.insert("", "end", tags=(tag,), values=[r.get(k, "") for k, _ in self.RUN_COLUMNS])

    def save(self):
        from tkinter import messagebox

        from . import schedule

        entry = self.selected()
        if not entry:
            return
        try:
            minutes = int(self.minutes.get().strip())
            browser = "chrome" if self.browser.get() == "Chrome" else "edge"
            schedule.schedule_every(entry["name"], minutes, ["--profile", entry["profile"], "--browser", browser],
                                    enabled=not entry.get("paused"))
            self.config.set_alert_schedule({**entry, "minutes": minutes, "browser": browser})
            self.config.save()
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有保存", str(error), parent=self.win)
            return
        self.reload()
        self.panel.refresh()

    def pause(self):
        """暂停 or 恢复 the chosen task."""
        from tkinter import messagebox

        entry = self.selected()
        if not entry:
            return
        try:
            toggle_paused(entry)
            self.config.save()
        except (RuntimeError, OSError) as error:
            messagebox.showwarning("没有改变", str(error), parent=self.win)
            return
        self.reload()
        self.panel.refresh()

    def run_now(self):
        """Start the real task now; the list is read again when its log says it is done."""
        from tkinter import messagebox

        from . import schedule
        from .cli import log_path

        entry = self.selected()
        if not entry:
            return
        log = log_path(entry["name"])
        try:
            log.unlink(missing_ok=True)
            schedule.run_now(entry["name"])
        except (RuntimeError, OSError) as error:
            messagebox.showwarning("没有运行", str(error), parent=self.win)
            return
        self.runs_summary.set("正在运行…")
        waited = {"s": 0}

        def poll():
            try:
                text = log.read_text(encoding="utf-8")
            except OSError:
                text = ""
            if any(w in text for w in ("完成。", "错误：")) or waited["s"] > 180:
                self.reload()
                self.panel.refresh()
                return
            waited["s"] += 1
            self.win.after(1000, poll)

        self.win.after(1000, poll)

    def show_log(self):
        from tkinter import messagebox

        from .cli import log_path

        entry = self.selected()
        path = log_path(entry["name"]) if entry else None
        if path and path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "这个定时任务还没有运行过。", parent=self.win)

    def delete(self):
        from tkinter import messagebox

        from . import schedule

        entry = self.selected()
        if not entry or not messagebox.askyesno("删除定时任务", f"删除定时任务“{entry['name']}”？", parent=self.win):
            return
        schedule.unschedule(entry["name"])
        self.config.remove_alert_schedule(entry["name"])
        self.config.save()
        self.reload()
        self.panel.refresh()

    def open_runs(self):
        from tkinter import messagebox

        from .alerts import runs_path

        if runs_path().exists():
            open_path(runs_path())
        else:
            messagebox.showinfo("没有记录", "还没有运行过。", parent=self.win)


class GroupDialog:
    """Add, edit and delete station groups such as batch1 = 101,102,103 210-205."""

    def __init__(self, app: App):
        tk, ttk = app.tk, app.ttk
        self.app = app
        self.config = app.config
        self.win = win = tk.Toplevel(app.root)
        win.title("管理测定站分组")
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

        right = ttk.LabelFrame(frame, text="分组", padding=PAD)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)
        self.name = tk.StringVar()
        ttk.Label(right, text="分组名").grid(row=0, column=0, sticky="w")
        ttk.Entry(right, textvariable=self.name).grid(row=1, column=0, sticky="ew", pady=(4, 10))
        ttk.Label(right, text="测定站编号：逗号或空格分隔，范围写 101-110 或 210-205，也可以写别的分组名",
                  wraplength=380).grid(row=2, column=0, sticky="w")
        self.spec = tk.Text(right, height=4, wrap="word", relief="flat", padx=8, pady=6, font=app.base_font,
                            highlightthickness=1, highlightbackground="#d0d0d0", highlightcolor="#005fb8")
        self.spec.grid(row=3, column=0, sticky="nsew", pady=(4, 6))
        self.spec.bind("<KeyRelease>", lambda e: self.preview())
        self.summary = tk.StringVar()
        ttk.Label(right, textvariable=self.summary, style="Hint.TLabel", wraplength=380,
                  justify="left").grid(row=4, column=0, sticky="w")
        buttons = ttk.Frame(right)
        buttons.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="保存", command=self.save).pack(side="left")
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
    """Plain ttk (the system look, as in 0.1) plus a few label styles. Returns (base font, mono font)."""
    from tkinter import font as tkfont
    from tkinter import ttk

    families = set(tkfont.families(root))
    base = tkfont.nametofont("TkDefaultFont").actual()
    ui = base.get("family", "TkDefaultFont")
    if not sys.platform.startswith("win"):  # Windows' default font already shows Chinese
        ui = next((f for f in ("PingFang SC", "Noto Sans CJK SC", "WenQuanYi Zen Hei") if f in families), ui)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(family=ui)
    mono = next((f for f in ("Consolas", "Cascadia Mono", "WenQuanYi Zen Hei Mono") if f in families), "TkFixedFont")
    size = abs(int(base.get("size", 9))) or 9
    style = ttk.Style(root)
    if not sys.platform.startswith("win") and "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure("Muted.TLabel", foreground="#666666")
    style.configure("Hint.TLabel", foreground="#005fb8")
    style.configure("Section.TLabel", font=(ui, size, "bold"))
    style.configure("Small.TButton", padding=(4, 0))
    style.configure("Alert.TLabel", foreground="#c42b1c")
    return (ui, size), (mono, size)


def run_gui(autoclose_ms: int | None = None, on_ready=None) -> None:
    """Open the window. autoclose_ms closes it again (self-test of the exe)."""
    import tkinter as tk

    root = tk.Tk()
    root.title(f"{APP_TITLE} {__version__}")
    App.base_font, App.mono_font = apply_style(root)
    root.geometry("780x800")
    root.minsize(720, 740)
    app = App(root, Config.load())
    if on_ready:
        on_ready(app)
    if autoclose_ms:
        root.after(autoclose_ms, root.destroy)
    root.mainloop()
