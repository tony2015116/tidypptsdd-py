"""Command line. Without arguments the desktop window opens.

    tidypptsdd.exe                       打开窗口
    tidypptsdd.exe run                   按窗口保存的设置下载昨天的数据（定时任务用的就是这个）
    tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19
                                         已下载完整的会跳过，加 --again 则重新下载
    tidypptsdd.exe alerts --profile 一场  删除“维护 > 系统关注”里的警报并记入历史（每 N 分钟的定时任务用这个）
    tidypptsdd.exe selftest --out DIR    检查 exe 能否正常启动（打包后自测用）
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

from ._version import __version__
from .config import Config
from .downloader import APP_TITLE, DownloadError, config_path, run_download

CATCH_UP_DAYS = 7  # a daily download also fetches what is missing in the week before


def log_path(name: str | None = None) -> Path:
    """Log of the last command line run; scheduled tasks have one log each."""
    if name:
        return config_path().with_name("logs") / f"{name}.log"
    return config_path().with_name("last-run.log")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tidypptsdd", description=APP_TITLE)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="不打开窗口，按保存的设置下载")
    run.add_argument("--days-ago", type=int, default=1, help="下载几天前的数据，默认 1（昨天）")
    run.add_argument("--start", help="开始日期 YYYY-MM-DD（不填则用 --days-ago）")
    run.add_argument("--end", help="结束日期 YYYY-MM-DD")
    run.add_argument("--catch-up", type=int, metavar="N",
                     help=f"同时补下之前 N 天里缺少或不完整的文件（默认 {CATCH_UP_DAYS}；指定 --start 时默认 0）")
    run.add_argument("--again", action="store_true", help="已下载完整的也重新下载")
    run.add_argument("--config", help="设置文件（默认是窗口保存的设置）")
    run.add_argument("--profile", help="站点名（默认是窗口里最后选的站点）")
    run.add_argument("--locations", help="测定站或分组，如 \"batch1 606\"（默认用保存的）")
    run.add_argument("--out", help="保存文件夹（默认用保存的）")
    run.add_argument("--log", help="日志名（定时任务用，日志写到 logs\\名字.log）")
    run.add_argument("--browser", choices=["edge", "chrome"], help="浏览器（默认用保存的）")
    run.add_argument("--show-browser", action="store_true", help="显示浏览器窗口")

    alerts = sub.add_parser("alerts", help="删除系统关注（维护 > 系统关注 > 有效），并记入历史")
    alerts.add_argument("--config", help="设置文件（默认是窗口保存的设置）")
    alerts.add_argument("--profile", help="站点名（默认是窗口里最后选的站点）")
    alerts.add_argument("--browser", choices=["edge", "chrome"], help="浏览器（默认用保存的）")
    alerts.add_argument("--keep", action="store_true", help="只记录，不删除")
    alerts.add_argument("--log", help="日志名（定时任务用，日志写到 logs\\名字.log）")
    alerts.add_argument("--show-browser", action="store_true", help="显示浏览器窗口")

    selftest = sub.add_parser("selftest", help="检查窗口和浏览器组件能否启动")
    selftest.add_argument("--out", default=".", help="自测报告写到这个文件夹")
    return parser


def _open_log(name: str | None, append: bool = False):
    path = log_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a" if append else "w", encoding="utf-8")

    def log(text: str) -> None:
        line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}"
        handle.write(line + "\n")
        handle.flush()
        if sys.stdout is not None:
            try:
                print(line, flush=True)
            except (OSError, UnicodeEncodeError):
                pass

    return handle, log


def alerts_command(args) -> int:
    from .alerts import run_alerts

    config = Config.load(Path(args.config) if args.config else None)
    if args.profile:
        config.active_profile = args.profile
    if args.browser:
        config.browser = args.browser
    config.headless = not args.show_browser
    profile = config.profile()
    settings = config.job("", "", password=os.environ.get("NEDAP_PASSWORD") or None)
    handle, log = _open_log(args.log)
    with handle:
        if profile is None:
            names = "、".join(p.name for p in config.profiles) or "无"
            log(f"错误：没有名为 {args.profile or ''} 的站点（已保存：{names}）。")
            return 2
        if not settings.password:
            log("错误：没有密码。请在窗口里为这个站点勾选“记住密码”并保存，或设置环境变量 NEDAP_PASSWORD。")
            return 2
        try:
            result = run_alerts(settings, log, site=profile.name, delete=not args.keep,
                                mode="只检查" if args.keep else "定时" if args.log else "命令行",
                                alerts_url=config.alert_urls.get(profile.name, ""))
        except (ValueError, DownloadError) as error:
            log(f"错误：{error}")
            return 2
        except Exception as error:  # noqa: BLE001
            log(f"意外错误：{type(error).__name__}: {error}")
            return 2
        log(f"完成。系统关注 {result['seen']} 条，新记录 {result['new']} 条，"
            f"已删除 {result['deleted']} 条，未删除 {result['left']} 条。")
    return 0


def run_command(args) -> int:
    config = Config.load(Path(args.config) if args.config else None)
    problem = ""
    if args.profile:
        if config.profile(args.profile) is None:
            names = "、".join(p.name for p in config.profiles) or "无"
            problem = f"没有名为 {args.profile} 的站点（已保存：{names}）。"
        config.active_profile = args.profile
    if args.locations:
        config.locations = args.locations
    if args.out:
        config.download_path = args.out
    if args.browser:
        config.browser = args.browser
    config.headless = not args.show_browser
    day = (dt.date.today() - dt.timedelta(days=args.days_ago)).isoformat()
    start = args.start or day
    settings = config.job(start, args.end or start, password=os.environ.get("NEDAP_PASSWORD") or None)
    settings.again = args.again
    settings.catch_up = max(0, args.catch_up) if args.catch_up is not None else 0 if args.start else CATCH_UP_DAYS

    # A windowed exe has no console, so the messages also go to a log file.
    path = log_path(args.log)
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

        if problem:
            log(f"错误：{problem}")
            return 2
        if not settings.password:
            log("错误：没有密码。请在窗口里为这个站点勾选“记住密码”并保存，或设置环境变量 NEDAP_PASSWORD。")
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
    if args.command == "alerts":
        return alerts_command(args)
    if args.command == "selftest":
        return selftest(args.out)
    _parser().print_help()
    return 0
