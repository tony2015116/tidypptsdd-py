"""Browser download of the station CSVs, ported from tidypptsdd::download_csv_auto() (R).

It drives the Chrome or Edge already installed on the computer (see browser.py),
logs in to the pig performance test station website, opens the "下载CSV数据" report
and downloads one CSV per station and day. Files are named and sorted the same way as
the R package: <folder>/NonEmptyCSVs|EmptyCSVs/<station>/location<station>_<date>data_<download date>download.csv
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import browser

APP_NAME = "tidypptsdd"
APP_TITLE = "测定站 CSV 下载工具"

# Page locators, kept in step with R/download_csv_auto.R.
LOGIN_USER = 'xpath=//*[@id="frmLogin"]/div[2]/input'
LOGIN_PASSWORD = 'xpath=//*[@id="frmLogin"]/div[3]/input'
LOGIN_BUTTON = 'xpath=//*[@id="login_button"]'
REPORTS_MENU = "xpath=/html/body/div[1]/div[1]/ul/li[4]/a"
REPORT_LINKS = "xpath=//*[@id=\"reports_page\"]//ol/li/a"
# The CSV report is "下载CSV数据" on most sites; others have "下载动物CSV数据" and
# "下载区域CSV数据", and there the 区域 one is wanted. Texts first, then link targets
# (for a site shown in another language).
_LINK = 'xpath=//*[@id="reports_page"]//ol/li/a'
CSV_REPORTS = (
    ("下载CSV数据", _LINK + '[normalize-space(.) = "下载CSV数据"]'),
    ("下载区域CSV数据", _LINK + '[normalize-space(.) = "下载区域CSV数据"]'),
    ("下载CSV数据", _LINK + '[contains(@href, "/DownloadCsvDataReport.")]'),
    ("下载区域CSV数据", _LINK + '[contains(@href, "/DownloadLocationCsvDataReport.")]'),
)
LOCATION_START = 'xpath=//*[@id="criteria"]/report-selection-range/div/div/div/div[1]/input'
LOCATION_END = 'xpath=//*[@id="criteria"]/report-selection-range/div/div/div/div[2]/input'
DATE_START = 'xpath=//*[@id="datetimepicker0"]/input'
DATE_END = 'xpath=//*[@id="datetimepicker1"]/input'
DOWNLOAD_BUTTON = 'xpath=//*[@id="reports_download_csv_data"]/div[4]/button'
DOWNLOAD_BUTTON_ANY = 'xpath=//*[starts-with(@id, "reports_download")]//button'  # e.g. the 区域 report

BROWSERS = tuple(browser.LABELS)


# --------------------------------------------------------------------------- settings


def config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / APP_NAME / "config.json"


@dataclass
class Settings:
    """One download job. The saved settings (profiles, groups) are in config.py."""

    url: str = ""
    username: str = ""
    locations: str = ""
    date_start: str = ""
    date_end: str = ""
    download_path: str = ""
    browser: str = "edge"
    headless: bool = False
    groups: dict = field(default_factory=dict)
    password: str = field(default="", repr=False)
    again: bool = False  # download again what is already complete
    catch_up: int = 0  # also fetch what is missing in this many days before date_start


# --------------------------------------------------------------------------- saved password
# Only on Windows, encrypted with DPAPI for the current Windows user: other users,
# and other computers, cannot read it. Needed for the daily scheduled download.


def password_store_available() -> bool:
    return os.name == "nt"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = function(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out))
    if not ok:
        raise OSError("Windows 无法加密或解密保存的密码。")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def encrypt_password(password: str) -> str:
    """DPAPI-encrypted password as base64 text, for the config file."""
    return base64.b64encode(_dpapi(password.encode("utf-8"), protect=True)).decode("ascii")


def decrypt_password(blob: str) -> str:
    if not blob or not password_store_available():
        return ""
    try:
        return _dpapi(base64.b64decode(blob), protect=False).decode("utf-8")
    except (OSError, ValueError):
        return ""


# --------------------------------------------------------------------------- input parsing


def parse_locations(text: str, groups: dict | None = None, _seen: tuple = ()) -> list[str]:
    """'606, 607 610-612 batch1' -> stations. Ranges may go down ('210-205');
    names are groups defined in `groups` (a group may use other groups)."""
    groups = groups or {}
    lookup = {name.casefold(): name for name in groups}
    stations: list[str] = []
    text = re.sub(r"\s*([-~～])\s*", r"\1", text)  # "606 - 608" -> "606-608"
    for token in re.split(r"[\s,，;；、]+", text.strip()):
        if not token:
            continue
        span = re.fullmatch(r"(\d+)[-~～](\d+)", token)
        if span:
            low, high = sorted((int(span[1]), int(span[2])))
            if high - low > 500:
                raise ValueError(f"测定站编号范围太大：{token}")
            width = len(span[1]) if span[1].startswith("0") else 0
            stations += [str(n).zfill(width) for n in range(low, high + 1)]
        elif token.isdigit():
            stations.append(token)
        elif token.casefold() in lookup:
            name = lookup[token.casefold()]
            if name in _seen:
                raise ValueError(f"分组 {name} 引用了自己。")
            stations += parse_locations(groups[name], groups, (*_seen, name))
        else:
            raise ValueError(f"不认识的测定站或分组：{token}")
    if not stations and not _seen:
        raise ValueError("请填写至少一台测定站或分组。")
    return list(dict.fromkeys(stations))


def parse_date(text: str, name: str) -> dt.date:
    try:
        return dt.datetime.strptime(text.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"{name}格式应为 YYYY-MM-DD，例如 2024-02-18。") from None


def date_range(start: str, end: str) -> list[str]:
    first = parse_date(start, "开始日期")
    last = parse_date(end or start, "结束日期")
    if last < first:
        raise ValueError("结束日期不能早于开始日期。")
    if (last - first).days > 366:
        raise ValueError("日期范围不能超过一年。")
    return [(first + dt.timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def site_urls(url: str) -> dict[str, str]:
    root = url.strip().rstrip("/")
    if not re.match(r"^https?://", root, re.I):
        raise ValueError("网址应以 http:// 或 https:// 开头。")
    return {
        "login": root + "/login/LoginPage.web",
        "report": root + "/pigperformancetesting/reports/DownloadCsvDataReport.web",
        "location_report": root + "/pigperformancetesting/reports/DownloadLocationCsvDataReport.web",
    }


# --------------------------------------------------------------------------- saving reports


def read_report(path: Path) -> tuple[int, bool]:
    """(data rows, cut off). Raises if it is not a CSV (same rule as the R package).

    Cut off: the last row has fewer columns than every row before it, which is what a
    download that stopped half way looks like. The header is not compared, because some
    exports end it with an extra delimiter."""
    raw = path.read_bytes()
    if not raw:
        raise ValueError("下载的文件是空的。")
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines or lines[0].lstrip()[:1] in ("<", "{", "["):
        raise ValueError("下载的文件不是有效的 CSV。")
    header = lines[0]
    delimiter = max((",", ";", "\t"), key=header.count)
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in row)]
    if len(rows[0]) < 2:
        raise ValueError("下载的文件不是有效的 CSV。")
    data = rows[1:]
    cut_off = len(data) > 1 and len(data[-1]) < min(len(row) for row in data[:-1])
    return len(data), cut_off


def report_is_empty(path: Path) -> bool:
    """True when the CSV has only a header row."""
    return read_report(path)[0] == 0


REPORT_FOLDERS = ("NonEmptyCSVs", "EmptyCSVs")
SAVED_NAME = re.compile(r"location(.+)_(\d{4}-\d{2}-\d{2})data_(\d{4}-\d{2}-\d{2})download\.csv", re.I)


def saved_reports(folder: Path, station: str) -> dict[str, list[tuple[str, Path]]]:
    """The files of a station already in the folder: {day: [(download date, path), ...]}."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for kind in REPORT_FOLDERS:
        try:
            paths = sorted((folder / kind / station).iterdir())
        except OSError:
            continue
        for path in paths:
            name = SAVED_NAME.fullmatch(path.name)
            if name and name.group(1) == station:
                found.setdefault(name.group(2), []).append((name.group(3), path))
    return found


def is_complete(day: str, download_date: str, path: Path) -> bool:
    """Whether a saved file has the whole day, so that it need not be downloaded again.

    A file downloaded on the day itself lacks the rest of that day. An empty one is
    trusted from the second day on: the station may have been offline and sent its data later."""
    if download_date <= day:
        return False
    try:
        rows, cut_off = read_report(path)
    except (OSError, ValueError):
        return False
    if rows == 0:
        return dt.date.fromisoformat(download_date) - dt.date.fromisoformat(day) >= dt.timedelta(days=2)
    return not cut_off


def plan_download(folder: Path, stations: list[str], days: list[str], again: bool = False,
                  catch_up: int = 0) -> tuple[list[tuple[str, str]], int, int]:
    """What to download: ([(day, station), ...], how many are skipped, how many are caught up).

    Catching up looks at the `catch_up` days before the first day, and only at days after
    the station's first file: a station that is new here does not get older data."""
    first = dt.date.fromisoformat(days[0])
    before = [(first - dt.timedelta(days=n)).isoformat() for n in range(1, catch_up + 1)]
    saved = {station: saved_reports(folder, station) for station in stations}

    def complete(station: str, day: str) -> bool:
        return any(is_complete(day, date, path) for date, path in saved[station].get(day, []))

    wanted = [(day, station) for day in days for station in stations]
    todo = [(day, station) for day, station in wanted if again or not complete(station, day)]
    missing = [(day, station) for day in before for station in stations
               if saved[station] and day > min(saved[station]) and not complete(station, day)]
    return todo + missing, len(wanted) - len(todo), len(missing)


def save_report(source: Path, folder: Path, station: str, day: str, download_date: str,
                log=None) -> tuple[Path, bool]:
    """Move a downloaded file to its place, as the only file of this station and day.

    A file already there with more rows is kept instead of the new one."""
    rows, cut_off = read_report(source)
    if cut_off:
        raise ValueError("下载的文件不完整（最后一行被截断）。")
    older = [path for _, path in saved_reports(folder, station).get(day, [])]
    for path in older:
        try:
            old_rows = read_report(path)[0]
        except (OSError, ValueError):
            continue
        if old_rows > rows:
            if log:
                log(f"测定站 {station}，{day}：新下载的只有 {rows} 行，原来的有 {old_rows} 行，保留原来的文件。")
            source.unlink()
            return path, False
    target_dir = folder / REPORT_FOLDERS[rows == 0] / station
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"location{station}_{day}data_{download_date}download.csv"
    os.replace(source, target)
    for path in older:
        if path != target:
            try:
                path.unlink()
            except OSError:  # open in Excel, for example; the monitor reads the newest file only
                pass
    return target, rows == 0


# --------------------------------------------------------------------------- one download per site

QUEUE_MINUTES = 60   # longest wait for the other downloads of the site
QUEUE_POLL_S = 1.0


class DownloadError(Exception):
    pass


def _try_lock(handle) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def site_queue(url: str, log, stop_event: threading.Event | None = None):
    """Wait until no other download of this site is running, in this program or in another process
    (a scheduled task). Yields False when it was stopped while waiting.

    The lock belongs to an open file, so the system frees it when a run is killed."""
    site = url.strip().rstrip("/").casefold()
    path = config_path().with_name("locks") / f"{hashlib.sha256(site.encode()).hexdigest()[:16]}.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "ab")
    except OSError:      # the queue must not stop a download
        yield True
        return
    with handle:         # closing the file frees the lock
        end, waited = time.monotonic() + QUEUE_MINUTES * 60, False
        while not _try_lock(handle):
            if stop_event is not None and stop_event.is_set():
                yield False
                return
            if time.monotonic() >= end:
                raise DownloadError(f"等了 {QUEUE_MINUTES} 分钟，这个站点的另一个下载还没有完成。")
            if not waited:
                waited = True
                log("这个站点正在进行另一个下载，排队等它完成…")
            time.sleep(QUEUE_POLL_S)
        if waited:
            log("前一个下载已完成，现在开始。")
        yield True


# --------------------------------------------------------------------------- browser automation


def run_download(settings: Settings, log, stop_event: threading.Event | None = None) -> tuple[int, int, list[str]]:
    """Download one file per station and day, except those already complete in the folder
    (see plan_download). Returns (with data, empty, failures) of the files downloaded now.

    Downloads of the same site run one after the other."""
    urls = site_urls(settings.url)
    if not settings.username.strip() or not settings.password:
        raise ValueError("请填写用户名和密码。")
    stations = parse_locations(settings.locations, settings.groups)
    days = date_range(settings.date_start, settings.date_end)
    if not settings.download_path.strip():
        raise ValueError("请选择保存文件夹。")
    folder = Path(settings.download_path).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    with site_queue(settings.url, log, stop_event) as our_turn:
        if not our_turn:
            log("已停止。")
            return 0, 0, []
        return _download(settings, urls, stations, days, folder, log, stop_event)


def _download(settings: Settings, urls: dict, stations: list[str], days: list[str], folder: Path, log,
              stop_event: threading.Event | None) -> tuple[int, int, list[str]]:
    log(f"保存到 {folder}")
    log(f"共 {len(stations)} 台测定站 × {len(days)} 天。")
    todo, skipped, caught_up = plan_download(folder, stations, days, settings.again, settings.catch_up)
    if skipped:
        log(f"已下载完整，跳过 {skipped} 个。")
    if caught_up:
        log(f"补下之前 {settings.catch_up} 天里缺少或不完整的 {caught_up} 个。")
    log(f"本次下载 = {len(todo)} 个文件。")  # the window reads the total from this line
    if not todo:
        return 0, 0, []

    # of this run only: another program may be downloading into the same folder
    staging = Path(tempfile.mkdtemp(prefix=".nedap-staging-", dir=folder))
    browser_label = browser.LABELS[settings.browser]
    with_data = empty = 0
    failures: list[str] = []
    try:
        with browser.open_page(settings.browser, settings.headless) as page:
            log(f"正在用 {browser_label} 登录 {urls['login']} ...")
            log_in(page, settings, urls["login"])
            try:
                page.locator(REPORTS_MENU).wait_for(state="visible", timeout=30_000)
            except browser.BrowserTimeout:
                if page.locator(LOGIN_PASSWORD).count():
                    raise DownloadError("登录失败，请检查网址、用户名和密码。") from None
                raise
            log("登录成功。")

            report_state: dict = {}
            saved_page = False
            retry: list[tuple[str, str, str]] = []  # (day, station, message) that failed once

            def stopped() -> bool:
                return stop_event is not None and stop_event.is_set()

            def failed(day: str, station: str, message: str) -> None:
                failures.append(f"测定站 {station}，{day}：{message}")
                log(f"✗ 测定站 {station}，{day} 失败：{message}")

            def attempt(day: str, station: str) -> str:
                """Download one file; returns the error message, or "" when it worked."""
                nonlocal with_data, empty, saved_page
                try:
                    target, is_empty = download_one(page, urls, staging, folder, station, day, log, report_state)
                except Exception as error:  # keep going with the next station
                    if not saved_page:  # the page as it was, to see what is different on this site
                        saved_page = True
                        try:
                            debug = folder / "tidypptsdd-出错页面.html"
                            debug.write_text(page.content(), encoding="utf-8")
                            log(f"出错时的网页已保存到 {debug}，可以发给开发者排查。")
                        except Exception:  # noqa: BLE001
                            pass
                    return str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
                if is_empty:
                    empty += 1
                    log(f"○ 测定站 {station}，{day}：无数据 → {target.relative_to(folder)}")
                else:
                    with_data += 1
                    log(f"✓ 测定站 {station}，{day}：有数据 → {target.relative_to(folder)}")
                return ""

            for day, station in todo:
                if stopped():
                    break
                message = attempt(day, station)
                if message:
                    retry.append((day, station, message))
                    log(f"测定站 {station}，{day} 没有下载成功：{message}")
            # Once more at the end, for a slow moment of the site. Not when nothing worked at
            # all, and no longer after 3 failures in a row: then the site itself has a problem.
            in_a_row = 0 if with_data + empty else 3
            if retry and not in_a_row and not stopped():
                log(f"再试一次没有成功的 {len(retry)} 个。")
            for day, station, message in retry:
                if in_a_row < 3 and not stopped():
                    message = attempt(day, station)
                    in_a_row = in_a_row + 1 if message else 0
                if message:
                    failed(day, station, message)
            if stopped():
                log("已停止。")
    except browser.BrowserStartError as error:
        raise DownloadError(start_message(browser_label, error)) from None
    except browser.SiteError as error:
        raise DownloadError(str(error)) from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return with_data, empty, failures


def start_message(label: str, error: Exception) -> str:
    return f"无法启动 {label}。请确认这台电脑已安装 {label}，或换另一个浏览器。\n{error}"


def log_in(page, settings: Settings, url: str) -> None:
    page.goto(url)
    page.locator(LOGIN_USER).fill(settings.username)
    page.locator(LOGIN_PASSWORD).fill(settings.password)
    page.locator(LOGIN_BUTTON).click()


def open_csv_report(page, urls, log=None, state: dict | None = None) -> None:
    """Open the CSV report through the menu, like a person would: "下载CSV数据", or else
    "下载区域CSV数据". Falls back to the reports' URLs."""
    state = {} if state is None else state
    try:
        page.locator(REPORTS_MENU).click()
        page.locator(REPORT_LINKS).first.wait_for(state="visible", timeout=10_000)
        for name, xpath in CSV_REPORTS:
            link = page.locator(xpath)
            if link.count():
                if log and state.get("report") != name:
                    log(f"报表菜单：{name}")
                state["report"] = name
                link.first.click()
                page.locator(LOCATION_START).wait_for(state="visible", timeout=15_000)
                return
        raise LookupError("no CSV report in the menu")
    except Exception:
        pass
    for key in ("report", "location_report"):
        try:
            page.goto(urls[key])
            page.locator(LOCATION_START).wait_for(state="visible", timeout=10_000)
            return
        except Exception:  # noqa: BLE001
            continue
    raise DownloadError("报表菜单里没有找到“下载CSV数据”或“下载区域CSV数据”。")


def type_and_enter(locator, text: str) -> None:
    locator.fill("")
    locator.press_sequentially(text)
    locator.press("Enter")


def download_one(page, urls, staging: Path, folder: Path, station: str, day: str, log,
                 state: dict | None = None) -> tuple[Path, bool]:
    open_csv_report(page, urls, log, state)

    location_end = page.locator(LOCATION_END)
    location_end.fill("")
    type_and_enter(page.locator(LOCATION_START), station)
    location_end.click()

    picker_day = day.replace("-", ".")
    type_and_enter(page.locator(DATE_START), picker_day)
    type_and_enter(page.locator(DATE_END), picker_day)

    with page.expect_download(timeout=120_000) as info:
        page.locator(DOWNLOAD_BUTTON).or_(page.locator(DOWNLOAD_BUTTON_ANY)).first.click()
    download = info.value
    failure = download.failure()
    if failure:
        raise DownloadError(f"浏览器下载失败：{failure}")
    name = download.suggested_filename
    # The file name says which station it is (location606_...); some reports do not say.
    named = re.findall(r"location(\d+)", name, re.I)
    if named and station not in named:
        raise DownloadError(f"网站返回的文件 {name} 不是测定站 {station} 的数据。")
    staged = staging / f"{station}_{day}.csv"
    download.save_as(staged)

    stamp = re.search(r"(?<=_)\d{4}-\d{2}-\d{2}(?=_)", name)
    download_date = stamp.group(0) if stamp else dt.date.today().isoformat()
    return save_report(staged, folder, station, day, download_date, log)
