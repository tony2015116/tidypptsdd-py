"""Command line. Without arguments the desktop window opens.

    tidypptsdd.exe                       打开窗口
    tidypptsdd.exe run                   按窗口保存的设置下载昨天的数据（定时任务用的就是这个）
    tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19
    tidypptsdd.exe selftest --out DIR    检查 exe 能否正常启动（打包后自测用）
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

from ._version import __version__
from .downloader import APP_TITLE, DownloadError, Settings, config_path, load_password, run_download


def log_path() -> Path:
    return config_path().with_name("last-run.log")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tidypptsdd", description=APP_TITLE)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="不打开窗口，按保存的设置下载")
    run.add_argument("--days-ago", type=int, default=1, help="下载几天前的数据，默认 1（昨天）")
    run.add_argument("--start", help="开始日期 YYYY-MM-DD（不填则用 --days-ago）")
    run.add_argument("--end", help="结束日期 YYYY-MM-DD")
    run.add_argument("--config", help="设置文件（默认是窗口保存的设置）")
    run.add_argument("--show-browser", action="store_true", help="显示浏览器窗口")

    selftest = sub.add_parser("selftest", help="检查窗口和浏览器组件能否启动")
    selftest.add_argument("--out", default=".", help="自测报告写到这个文件夹")
    return parser


def run_command(args) -> int:
    settings = Settings.load(Path(args.config) if args.config else None)
    settings.password = os.environ.get("NEDAP_PASSWORD") or load_password()
    day = (dt.date.today() - dt.timedelta(days=args.days_ago)).isoformat()
    settings.date_start = args.start or day
    settings.date_end = args.end or settings.date_start
    settings.headless = not args.show_browser

    # A windowed exe has no console, so the messages also go to a log file.
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:

        def log(text: str) -> None:
            line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}"
            handle.write(line + "\n")
            handle.flush()
            if sys.stdout is not None:
                try:
                    print(line, flush=True)
                except (OSError, UnicodeEncodeError):
                    pass

        if not settings.password:
            log("错误：没有密码。请在窗口里勾选“记住密码”并下载一次，或设置环境变量 NEDAP_PASSWORD。")
            return 2
        try:
            with_data, empty, failures = run_download(settings, log)
        except (ValueError, DownloadError) as error:
            log(f"错误：{error}")
            return 2
        except Exception as error:  # noqa: BLE001 - the log is all a scheduled run leaves
            log(f"意外错误：{type(error).__name__}: {error}")
            return 2
        log(f"完成。有数据 {with_data} 个，无数据 {empty} 个，失败 {len(failures)} 个。")
        for failure in failures:
            log(failure)
    return 1 if failures else 0


def selftest(out: str) -> int:
    lines, ok = [f"tidypptsdd {__version__}", f"python {sys.version}", f"frozen {getattr(sys, 'frozen', False)}"], True
    try:
        import tkinter as tk

        root = tk.Tk()
        root.update()
        lines.append(f"Tk window started, Tk {root.tk.call('info', 'patchlevel')}")
        root.destroy()
        from .gui import run_gui

        run_gui(autoclose_ms=800)
        lines.append("app window opened and closed")
    except Exception as error:  # noqa: BLE001
        ok = False
        lines.append(f"ERROR Tk: {type(error).__name__}: {error}")
    try:
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        driver = driver[0] if isinstance(driver, tuple) else driver
        found = Path(driver).exists()
        lines.append(f"playwright driver {'found' if found else 'MISSING'}: {driver}")
        ok = ok and found
    except Exception as error:  # noqa: BLE001
        ok = False
        lines.append(f"ERROR playwright: {type(error).__name__}: {error}")
    Path(out).mkdir(parents=True, exist_ok=True)
    Path(out, "tidypptsdd-selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        from .gui import run_gui

        run_gui()
        return 0
    if sys.stdout is None:  # windowed exe: argparse needs somewhere to print
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    args = _parser().parse_args(argv)
    if args.command == "run":
        return run_command(args)
    if args.command == "selftest":
        return selftest(args.out)
    _parser().print_help()
    return 0
