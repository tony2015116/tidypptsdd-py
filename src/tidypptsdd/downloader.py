"""Browser download of the station CSVs, ported from tidypptsdd::download_csv_auto() (R).

It drives the Chrome or Edge already installed on the computer (through Playwright),
logs in to the pig performance test station website, opens the "下载CSV数据" report
and downloads one CSV per station and day. Files are named and sorted the same way as
the R package: <folder>/NonEmptyCSVs|EmptyCSVs/<station>/location<station>_<date>data_<download date>download.csv
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import io
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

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

BROWSER_CHANNELS = {"chrome": "chrome", "edge": "msedge"}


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
                raise ValueError(f"栋号范围太大：{token}")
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
            raise ValueError(f"不认识的栋号或分组：{token}")
    if not stations and not _seen:
        raise ValueError("请填写至少一个栋号或分组。")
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
    stations = parse_locations(settings.locations, settings.groups)
    days = date_range(settings.date_start, settings.date_end)
    if not settings.download_path.strip():
        raise ValueError("请选择保存文件夹。")
    folder = Path(settings.download_path).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    staging = folder / ".nedap-staging"
    staging.mkdir(exist_ok=True)

    channel = BROWSER_CHANNELS[settings.browser]
    browser_label = "Edge" if settings.browser == "edge" else "Chrome"
    log(f"保存到 {folder}")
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

            report_state: dict = {}
            saved_page = False
            for day in days:
                for station in stations:
                    if stop_event is not None and stop_event.is_set():
                        log("已停止。")
                        return with_data, empty, failures
                    try:
                        target, is_empty = download_one(page, urls, staging, folder, station, day, log,
                                                        report_state)
                    except Exception as error:  # keep going with the next station
                        message = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
                        if not saved_page:  # the page as it was, to see what is different on this site
                            saved_page = True
                            try:
                                debug = folder / "tidypptsdd-出错页面.html"
                                debug.write_text(page.content(), encoding="utf-8")
                                log(f"出错时的网页已保存到 {debug}，可以发给开发者排查。")
                            except Exception:  # noqa: BLE001
                                pass
                        failures.append(f"栋号 {station}，{day}：{message}")
                        log(f"✗ 栋号 {station}，{day} 失败：{message}")
                        continue
                    if is_empty:
                        empty += 1
                        log(f"○ 栋号 {station}，{day}：无数据 → {target.relative_to(folder)}")
                    else:
                        with_data += 1
                        log(f"✓ 栋号 {station}，{day}：有数据 → {target.relative_to(folder)}")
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
        raise DownloadError(f"网站返回的文件 {name} 不是栋号 {station} 的数据。")
    staged = staging / f"{station}_{day}.csv"
    download.save_as(staged)

    stamp = re.search(r"(?<=_)\d{4}-\d{2}-\d{2}(?=_)", name)
    download_date = stamp.group(0) if stamp else dt.date.today().isoformat()
    return save_report(staged, folder, station, day, download_date)
