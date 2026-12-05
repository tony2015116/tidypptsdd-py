"""Browser download of the station CSVs, ported from tidypptsdd::download_csv_auto() (R).

It drives the Chrome or Edge already installed on the computer (through Playwright),
logs in to the pig performance test station website, opens the "下载CSV数据" report
and downloads one CSV per station and day. Files are named and sorted the same way as
the R package: <folder>/NonEmptyCSVs|EmptyCSVs/<station>/location<station>_<date>data_<download date>download.csv
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "tidypptsdd"
APP_TITLE = "测定站 CSV 下载工具"

# Page locators, kept in step with R/download_csv_auto.R.
LOGIN_USER = 'xpath=//*[@id="frmLogin"]/div[2]/input'
LOGIN_PASSWORD = 'xpath=//*[@id="frmLogin"]/div[3]/input'
LOGIN_BUTTON = 'xpath=//*[@id="login_button"]'
REPORTS_MENU = "xpath=/html/body/div[1]/div[1]/ul/li[4]/a"
CSV_REPORT_LINK = (
    'xpath=//*[@id="reports_page"]//ol/li/a['
    'contains(normalize-space(.), "下载CSV数据") or contains(@href, "DownloadCsvDataReport")]'
)
LOCATION_START = 'xpath=//*[@id="criteria"]/report-selection-range/div/div/div/div[1]/input'
LOCATION_END = 'xpath=//*[@id="criteria"]/report-selection-range/div/div/div/div[2]/input'
DATE_START = 'xpath=//*[@id="datetimepicker0"]/input'
DATE_END = 'xpath=//*[@id="datetimepicker1"]/input'
DOWNLOAD_BUTTON = 'xpath=//*[@id="reports_download_csv_data"]/div[4]/button'

BROWSER_CHANNELS = {"chrome": "chrome", "edge": "msedge"}


# --------------------------------------------------------------------------- settings


def config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / APP_NAME / "config.json"


@dataclass
class Settings:
    url: str = ""
    username: str = ""
    locations: str = ""
    date_start: str = ""
    date_end: str = ""
    download_path: str = ""
    browser: str = "edge"
    headless: bool = False
    remember_password: bool = False
    schedule_time: str = "07:30"
    # The password is never written to disk.
    password: str = field(default="", repr=False)

    def save(self) -> None:
        data = asdict(self)
        data.pop("password")
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        try:
            data = json.loads((path or config_path()).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "password"}
        return cls(**known)


# --------------------------------------------------------------------------- saved password
# Only on Windows, encrypted with DPAPI for the current Windows user: other users,
# and other computers, cannot read it. Needed for the daily scheduled download.


def password_store_available() -> bool:
    return os.name == "nt"


def _password_file() -> Path:
    return config_path().with_name("password.bin")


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


def save_password(password: str) -> None:
    path = _password_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_dpapi(password.encode("utf-8"), protect=True))


def load_password() -> str:
    if not password_store_available():
        return ""
    try:
        return _dpapi(_password_file().read_bytes(), protect=False).decode("utf-8")
    except OSError:
        return ""


def forget_password() -> None:
    try:
        _password_file().unlink()
    except OSError:
        pass


# --------------------------------------------------------------------------- input parsing


def parse_locations(text: str) -> list[str]:
    """'606, 607 610-612' -> ['606', '607', '610', '611', '612']"""
    stations: list[str] = []
    for token in re.split(r"[\s,，;；、]+", text.strip()):
        if not token:
            continue
        span = re.fullmatch(r"(\d+)\s*[-~～]\s*(\d+)", token)
        if span:
            low, high = int(span[1]), int(span[2])
            if low > high or high - low > 500:
                raise ValueError(f"栋号范围不正确：{token}")
            stations += [str(n) for n in range(low, high + 1)]
        elif token.isdigit():
            stations.append(token)
        else:
            raise ValueError(f"栋号只能是数字或 606-610 这样的范围：{token}")
    if not stations:
        raise ValueError("请填写至少一个栋号。")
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
    }


# --------------------------------------------------------------------------- saving reports


def report_is_empty(path: Path) -> bool:
    """True when the CSV has only a header row. Raises if it is not a CSV (same rule as the R package)."""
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
    return len(rows) == 1


def save_report(source: Path, folder: Path, station: str, day: str, download_date: str) -> tuple[Path, bool]:
    empty = report_is_empty(source)
    target_dir = folder / ("EmptyCSVs" if empty else "NonEmptyCSVs") / station
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"location{station}_{day}data_{download_date}download.csv"
    os.replace(source, target)
    return target, empty


# --------------------------------------------------------------------------- browser automation


class DownloadError(Exception):
    pass


def run_download(settings: Settings, log, stop_event: threading.Event | None = None) -> tuple[int, int, list[str]]:
    """Download every station/day. Returns (with data, empty, failures)."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    urls = site_urls(settings.url)
    if not settings.username.strip() or not settings.password:
        raise ValueError("请填写用户名和密码。")
    stations = parse_locations(settings.locations)
    days = date_range(settings.date_start, settings.date_end)
    if not settings.download_path.strip():
        raise ValueError("请选择保存文件夹。")
    folder = Path(settings.download_path).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / ".nedap-staging"
    staging.mkdir(exist_ok=True)

    channel = BROWSER_CHANNELS[settings.browser]
    browser_label = "Edge" if settings.browser == "edge" else "Chrome"
    log(f"共 {len(stations)} 个栋号 × {len(days)} 天 = {len(stations) * len(days)} 个文件。")

    with_data = empty = 0
    failures: list[str] = []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=channel, headless=settings.headless)
        except PlaywrightError as error:
            raise DownloadError(
                f"无法启动 {browser_label}。请确认这台电脑已安装 {browser_label}，或换另一个浏览器。\n{error}"
            ) from None
        context = browser.new_context(accept_downloads=True)
        context.set_default_timeout(20_000)
        page = context.new_page()
        try:
            log(f"正在用 {browser_label} 登录 {urls['login']} ...")
            page.goto(urls["login"])
            page.locator(LOGIN_USER).fill(settings.username)
            page.locator(LOGIN_PASSWORD).fill(settings.password)
            page.locator(LOGIN_BUTTON).click()
            try:
                page.locator(REPORTS_MENU).wait_for(state="visible", timeout=30_000)
            except PlaywrightTimeout:
                if page.locator(LOGIN_PASSWORD).count():
                    raise DownloadError("登录失败，请检查网址、用户名和密码。") from None
                raise
            log("登录成功。")

            for day in days:
                for station in stations:
                    if stop_event is not None and stop_event.is_set():
                        log("已停止。")
                        return with_data, empty, failures
                    try:
                        target, is_empty = download_one(page, urls, staging, folder, station, day, log)
                    except Exception as error:  # keep going with the next station
                        message = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
                        failures.append(f"栋号 {station}，{day}：{message}")
                        log(f"✗ 栋号 {station}，{day} 失败：{message}")
                        continue
                    if is_empty:
                        empty += 1
                        log(f"○ 栋号 {station}，{day}：无数据，已存到 {target}")
                    else:
                        with_data += 1
                        log(f"✓ 栋号 {station}，{day}：已存到 {target}")
        finally:
            context.close()
            browser.close()
            try:
                for leftover in staging.iterdir():
                    leftover.unlink()
                staging.rmdir()
            except OSError:
                pass
    return with_data, empty, failures


def open_csv_report(page, urls) -> None:
    """Open the "下载CSV数据" report through the menu, like a person would; fall back to its URL."""
    try:
        page.locator(REPORTS_MENU).click()
        page.locator(CSV_REPORT_LINK).first.click(timeout=10_000)
        page.locator(LOCATION_START).wait_for(state="visible", timeout=15_000)
    except Exception:
        page.goto(urls["report"])
        page.locator(LOCATION_START).wait_for(state="visible")


def type_and_enter(locator, text: str) -> None:
    locator.fill("")
    locator.press_sequentially(text)
    locator.press("Enter")


def download_one(page, urls, staging: Path, folder: Path, station: str, day: str, log) -> tuple[Path, bool]:
    open_csv_report(page, urls)

    location_end = page.locator(LOCATION_END)
    location_end.fill("")
    type_and_enter(page.locator(LOCATION_START), station)
    location_end.click()

    picker_day = day.replace("-", ".")
    type_and_enter(page.locator(DATE_START), picker_day)
    type_and_enter(page.locator(DATE_END), picker_day)

    with page.expect_download(timeout=120_000) as info:
        page.locator(DOWNLOAD_BUTTON).click()
    download = info.value
    failure = download.failure()
    if failure:
        raise DownloadError(f"浏览器下载失败：{failure}")
    name = download.suggested_filename
    if not re.search(rf"location{re.escape(station)}([^0-9]|$)", name, re.I):
        raise DownloadError(f"网站返回的文件 {name} 不是栋号 {station} 的数据。")
    staged = staging / f"{station}_{day}.csv"
    download.save_as(staged)

    stamp = re.search(r"(?<=_)\d{4}-\d{2}-\d{2}(?=_)", name)
    download_date = stamp.group(0) if stamp else dt.date.today().isoformat()
    return save_report(staged, folder, station, day, download_date)
