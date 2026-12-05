"""Desktop window: fill in the site, account, stations, dates and folder, then download.
Settings (not the password, unless "记住密码" is ticked) are kept for the next time."""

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
from .downloader import (
    APP_TITLE,
    BROWSER_CHANNELS,
    DownloadError,
    Settings,
    date_range,
    forget_password,
    load_password,
    parse_locations,
    password_store_available,
    run_download,
    save_password,
    site_urls,
)


def open_path(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def run_gui(autoclose_ms: int | None = None) -> None:
    """Open the window. autoclose_ms closes it again (self-test of the exe)."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    from . import schedule
    from .cli import log_path

    settings = Settings.load()
    can_remember = password_store_available()
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()

    root = tk.Tk()
    root.title(f"{APP_TITLE} {__version__}")
    root.minsize(660, 560)

    form = ttk.Frame(root, padding=12)
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)

    v = {
        "url": tk.StringVar(value=settings.url),
        "username": tk.StringVar(value=settings.username),
        "password": tk.StringVar(value=load_password() if settings.remember_password else ""),
        "locations": tk.StringVar(value=settings.locations),
        "date_start": tk.StringVar(value=yesterday),
        "date_end": tk.StringVar(value=yesterday),
        "download_path": tk.StringVar(value=settings.download_path),
        "browser": tk.StringVar(value=settings.browser if settings.browser in BROWSER_CHANNELS else "edge"),
        "schedule_time": tk.StringVar(value=settings.schedule_time or "07:30"),
    }
    headless = tk.BooleanVar(value=settings.headless)
    remember = tk.BooleanVar(value=settings.remember_password and can_remember)

    def row(r, label, widget, hint=""):
        ttk.Label(form, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
        widget.grid(row=r, column=1, sticky="ew", pady=3)
        if hint:
            ttk.Label(form, text=hint, foreground="#666").grid(row=r, column=2, sticky="w", padx=(8, 0))

    row(0, "网址", ttk.Entry(form, textvariable=v["url"]), "例如 http://192.168.1.10")
    row(1, "用户名", ttk.Entry(form, textvariable=v["username"]))
    password_row = ttk.Frame(form)
    password_row.columnconfigure(0, weight=1)
    ttk.Entry(password_row, textvariable=v["password"], show="*").grid(row=0, column=0, sticky="ew")
    ttk.Checkbutton(password_row, text="记住密码", variable=remember,
                    state="normal" if can_remember else "disabled").grid(row=0, column=1, padx=(8, 0))
    row(2, "密码", password_row, "加密保存在本机" if can_remember else "")
    row(3, "栋号", ttk.Entry(form, textvariable=v["locations"]), "如 606, 607 或 601-610")

    dates = ttk.Frame(form)
    ttk.Entry(dates, textvariable=v["date_start"], width=12).pack(side="left")
    ttk.Label(dates, text=" 至 ").pack(side="left")
    ttk.Entry(dates, textvariable=v["date_end"], width=12).pack(side="left")
    row(4, "日期", dates, "YYYY-MM-DD，逐天下载")

    folder_row = ttk.Frame(form)
    folder_row.columnconfigure(0, weight=1)
    ttk.Entry(folder_row, textvariable=v["download_path"]).grid(row=0, column=0, sticky="ew")

    def browse():
        chosen = filedialog.askdirectory(initialdir=v["download_path"].get() or str(Path.home()))
        if chosen:
            v["download_path"].set(chosen)

    ttk.Button(folder_row, text="选择…", command=browse).grid(row=0, column=1, padx=(6, 0))
    row(5, "保存到", folder_row)

    browser_row = ttk.Frame(form)
    ttk.Radiobutton(browser_row, text="Edge", value="edge", variable=v["browser"]).pack(side="left")
    ttk.Radiobutton(browser_row, text="Chrome", value="chrome", variable=v["browser"]).pack(side="left", padx=12)
    ttk.Checkbutton(browser_row, text="后台运行（不显示浏览器窗口）", variable=headless).pack(side="left", padx=12)
    row(6, "浏览器", browser_row)

    buttons = ttk.Frame(root, padding=(12, 0))
    buttons.pack(fill="x")
    start_button = ttk.Button(buttons, text="开始下载")
    stop_button = ttk.Button(buttons, text="停止", state="disabled")
    open_button = ttk.Button(buttons, text="打开保存文件夹")
    start_button.pack(side="left")
    stop_button.pack(side="left", padx=8)
    open_button.pack(side="left")

    schedule_box = ttk.LabelFrame(root, text="每天定时下载昨天的数据（Windows 计划任务）", padding=8)
    schedule_box.pack(fill="x", padx=12, pady=(10, 0))
    ttk.Label(schedule_box, text="时间").pack(side="left")
    ttk.Entry(schedule_box, textvariable=v["schedule_time"], width=7).pack(side="left", padx=(6, 12))
    schedule_button = ttk.Button(schedule_box, text="设为每天定时")
    unschedule_button = ttk.Button(schedule_box, text="取消定时")
    log_button = ttk.Button(schedule_box, text="查看上次定时日志")
    schedule_button.pack(side="left")
    unschedule_button.pack(side="left", padx=8)
    log_button.pack(side="left")

    log_box = ScrolledText(root, height=14, state="disabled", wrap="word")
    log_box.pack(fill="both", expand=True, padx=12, pady=12)

    messages: queue.Queue = queue.Queue()
    stop_event = threading.Event()

    def append(text):
        log_box.configure(state="normal")
        log_box.insert("end", f"[{dt.datetime.now():%H:%M:%S}] {text}\n")
        log_box.see("end")
        log_box.configure(state="disabled")

    def pump():
        while True:
            try:
                kind, payload = messages.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                append(payload)
            elif kind == "done":
                start_button.configure(state="normal")
                stop_button.configure(state="disabled")
                title, body, ok = payload
                (messagebox.showinfo if ok else messagebox.showwarning)(title, body)
        root.after(150, pump)

    def current_settings() -> Settings:
        values = {k: (var.get() if k == "password" else var.get().strip()) for k, var in v.items()}
        return Settings(headless=headless.get(), remember_password=remember.get(), **values)

    def check(job: Settings, need_dates: bool = True) -> None:
        site_urls(job.url)
        if not job.username or not job.password:
            raise ValueError("请填写用户名和密码。")
        parse_locations(job.locations)
        if need_dates:
            date_range(job.date_start, job.date_end)
        if not job.download_path:
            raise ValueError("请选择保存文件夹。")

    def keep(job: Settings) -> None:
        try:
            job.save()
            if job.remember_password:
                save_password(job.password)
            else:
                forget_password()
        except OSError as error:
            append(f"设置没能保存：{error}")

    def worker(job: Settings):
        log = lambda text: messages.put(("log", text))  # noqa: E731
        try:
            with_data, n_empty, failures = run_download(job, log, stop_event)
        except (ValueError, DownloadError) as error:
            log(f"错误：{error}")
            messages.put(("done", ("下载未完成", str(error), False)))
            return
        except Exception as error:  # noqa: BLE001
            log("意外错误：\n" + traceback.format_exc())
            messages.put(("done", ("下载未完成", f"{type(error).__name__}: {error}", False)))
            return
        summary = f"有数据 {with_data} 个，无数据 {n_empty} 个，失败 {len(failures)} 个。"
        log("完成。" + summary)
        body = summary + ("\n\n" + "\n".join(failures[:15]) if failures else "")
        messages.put(("done", ("下载完成" if not failures else "部分下载失败", body, not failures)))

    def start():
        job = current_settings()
        try:
            check(job)
        except ValueError as error:
            messagebox.showwarning("请检查输入", str(error))
            return
        keep(job)
        stop_event.clear()
        start_button.configure(state="disabled")
        stop_button.configure(state="normal")
        threading.Thread(target=worker, args=(job,), daemon=True).start()

    def stop():
        stop_event.set()
        append("当前文件下载完后停止…")

    def open_folder():
        folder = Path(v["download_path"].get().strip() or ".")
        if folder.is_dir():
            open_path(folder)
        else:
            messagebox.showinfo("文件夹不存在", "还没有下载过，或文件夹路径不对。")

    def make_schedule():
        job = current_settings()
        try:
            check(job, need_dates=False)
            if not job.remember_password:
                raise ValueError("定时下载需要勾选“记住密码”。")
            keep(job)
            schedule.schedule_daily(job.schedule_time)
        except (ValueError, RuntimeError, OSError) as error:
            messagebox.showwarning("没有设置定时", str(error))
            return
        append(f"已设置：每天 {job.schedule_time} 下载昨天的数据（任务名 {schedule.TASK_NAME}）。")
        messagebox.showinfo("已设置定时", f"每天 {job.schedule_time} 会自动下载昨天的数据。\n电脑需要开机并登录。")

    def remove_schedule():
        if schedule.unschedule():
            append("已取消定时下载。")
        else:
            append("没有找到定时任务。")

    def show_log():
        path = log_path()
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("没有日志", "定时任务还没有运行过。")

    if os.name != "nt":
        for button in (schedule_button, unschedule_button):
            button.configure(state="disabled")

    start_button.configure(command=start)
    stop_button.configure(command=stop)
    open_button.configure(command=open_folder)
    schedule_button.configure(command=make_schedule)
    unschedule_button.configure(command=remove_schedule)
    log_button.configure(command=show_log)
    root.after(150, pump)
    if autoclose_ms:
        root.after(autoclose_ms, root.destroy)
    root.mainloop()
