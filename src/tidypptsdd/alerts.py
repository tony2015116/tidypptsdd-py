"""系统关注 (system alerts): read them, delete them, and keep a local history with statistics.

An alert on the 维护 > 系统关注 page stops a feeding station from dispensing feed, so
they are deleted often, for example every 10 minutes by a Windows scheduled task
(`tidypptsdd alerts`). Before an alert is deleted it is written to the history file
(系统关注历史.csv, next to config.json), which the 系统关注 window summarises:
alert types, how often each type and each station had an alert, and when the last one was.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import re
import threading
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import browser
from .downloader import LOGIN_PASSWORD, DownloadError, Settings, config_path, log_in, start_message

# The page (Velos 2020): /system/AlarmPage.web, reached through 维护 (/system/OverviewPage.web).
ALERT_PATH = "/system/AlarmPage.web"
MAINTENANCE_PATH = "/system/OverviewPage.web"
ALERTS_TEXT = "系统关注"
ACTIVE_TAB = "#active-tab"          # 有效; the tabs 历史 and 警告 are not touched
ACTIVE_PANE = "#active"
# 删除系统警报 of the 有效 tab moves every alert to 历史, without a confirm box. The footer has a
# second, hidden 删除系统警报 for the 历史 tab (removeHistory), which must never be clicked.
DELETE_BUTTON = "a[data-bind*='removeAlarms'], button[data-bind*='removeAlarms']"
DELETE_TEXT = "删除系统警报"
# 多项操作 > 确认 (confirmAlarms) of the 有效 tab.
CONFIRM_ITEM = "a[data-bind*='confirmAlarms'], button[data-bind*='confirmAlarms']"
CONFIRM_TEXTS = ("确定", "确认", "是", "删除", "OK", "Ok", "Yes", "Delete")

HISTORY_FIELDS = ("记录时间", "站点", "VPU", "日期", "名字", "系统提示", "部件", "类型", "已确认", "已删除")

# Reads the shown page of the 有效 table: header texts, and per row the cell texts and
# whether the row is 已确认 (a visible check mark).
READ_TABLE_JS = r"""
() => {
  const visible = e => !!(e && e.getClientRects().length);
  const pane = document.querySelector('#active');
  let tables = [...(pane || document).querySelectorAll('table')];
  if (!pane) tables = tables.filter(visible);
  // Velos 2020 writes 系统提示 in the header; 2024 translates it at run time, so the
  // table of the 有效 pane is taken as it is, and columns are known by their ids.
  const table = (pane && tables[0]) || tables.find(t => /系统提示/.test((t.tHead || t).textContent || '')) || null;
  if (!table) return null;
  const text = c => (c.innerText || c.textContent || '').replace(/\s+/g, ' ').trim();
  const headRow = table.tHead ? table.tHead.rows[0] : table.rows[0];
  const columnId = c => { const m = /id:\s*'(\w+)'/.exec(c.getAttribute('data-bind') || ''); return m ? m[1] : ''; };
  const header = headRow ? [...headRow.cells].map(c => (columnId(c) + ' ' + text(c)).trim()) : [];
  const body = table.tBodies.length ? [...table.tBodies].flatMap(b => [...b.rows]) : [...table.rows].slice(1);
  const rows = body.filter(r => !pane || visible(r) || !visible(pane)).map(r => ({
    cells: [...r.cells].map(text),
    confirmed: [...r.querySelectorAll('.fa-check')].some(visible),
  }));
  return {header, rows};
}
"""

# Page numbers of the table's pagination (only the ones shown, so read again after each click).
PAGE_LINKS_JS = r"""
() => {
  const pane = document.querySelector('#active') || document;
  return [...pane.querySelectorAll('.pagination a, .pagination button, pagination a, pagination button')]
    .filter(e => e.getClientRects().length && /^\d+$/.test((e.textContent || '').trim()))
    .map(e => (e.textContent || '').trim());
}
"""

DATE_RE = re.compile(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?")
DAY_FIRST_RE = re.compile(r"(\d{1,2})([.\-/])(\d{1,2})[.\-/](\d{4})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?")


@dataclass(frozen=True)
class Alert:
    vpu: str
    date: str        # ISO, e.g. 2026-12-16 20:16
    name: str        # station, e.g. 6栋测定站02, or Vpu
    message: str     # 系统提示, e.g. 输出[1]: 低电流
    confirmed: str = ""

    @property
    def part(self) -> str:
        return split_message(self.message)[0]

    @property
    def kind(self) -> str:
        return split_message(self.message)[1]

    @property
    def ident(self) -> tuple:
        return (self.vpu, self.date, self.name, self.message)

    def key(self, site: str) -> tuple:
        return (site, self.vpu, self.date, self.name, self.message)


def split_message(message: str) -> tuple[str, str]:
    """'输出[1]: 低电流' -> ('输出[1]', '低电流'); the type is the text after the colon."""
    match = re.match(r"^(.*?)\s*[:：]\s*(.+)$", message.strip())
    if not match:
        return "", message.strip()
    return match.group(1), match.group(2)


def iso_date(text: str) -> str:
    """'2026.12.16 20:16' -> '2026-12-16 20:16'; also 16.12.2026 (day first) and 12/16/2026
    (month first), the other date formats a Velos user can choose."""
    match = DATE_RE.search(text or "")
    if match:
        y, m, d, hh, mm, ss = match.groups()
    else:
        other = DAY_FIRST_RE.search(text or "")
        if not other:
            return (text or "").strip()
        a, sep, b, y, hh, mm, ss = other.groups()
        d, m = (b, a) if sep == "/" else (a, b)
    value = f"{int(y):04d}-{int(m):02d}-{int(d):02d} {int(hh):02d}:{mm}"
    return value + (f":{ss}" if ss else "")


def parse_rows(header: list[str], rows: list[dict]) -> list[Alert]:
    """Cell texts of the table -> alerts. By the header when it lines up with the cells,
    else by position around the date (the icon column has no header on some sites)."""
    alerts = []
    columns = {}
    for i, title in enumerate(header):
        first = title.split(" ")[0]  # the column id (vpu, time, bc, alarm, confirmed), if any
        for key, ids, words in (("vpu", ("vpu",), ("VPU",)), ("date", ("time",), ("日期",)),
                                ("name", ("bc",), ("名字",)), ("message", ("alarm",), ("系统提示",)),
                                ("confirmed", ("confirmed",), ("已确认",))):
            if key not in columns and (first in ids or any(w.casefold() in title.casefold() for w in words)):
                columns[key] = i
    by_header = {"vpu", "date", "name", "message"} <= columns.keys()
    for row in rows:
        cells = row.get("cells", []) if isinstance(row, dict) else list(row)
        date_at = next((i for i, c in enumerate(cells) if DATE_RE.search(c) or DAY_FIRST_RE.search(c)), None)
        if by_header and len(cells) == len(header):
            if not any(cells[columns[k]].strip() for k in ("vpu", "date", "message")):
                continue
        elif date_at is None:  # "没有数据" and other non-alert rows
            continue
        if by_header and len(cells) == len(header):
            get = lambda k: cells[columns[k]].strip() if k in columns else ""  # noqa: E731
            alert = Alert(get("vpu"), iso_date(get("date")), get("name"), get("message"), get("confirmed"))
        else:
            before = [c.strip() for c in cells[:date_at] if c.strip()]
            after = [c.strip() for c in cells[date_at + 1:] if c.strip()]
            alert = Alert(before[-1] if before else "", iso_date(cells[date_at]),
                          after[0] if after else "", after[1] if len(after) > 1 else "",
                          " ".join(after[2:]))
        if isinstance(row, dict) and "confirmed" in row:  # a check mark, not text
            alert = Alert(alert.vpu, alert.date, alert.name, alert.message, "是" if row["confirmed"] else "")
        alerts.append(alert)
    return alerts


# --------------------------------------------------------------------------- history


def history_path() -> Path:
    return config_path().with_name("系统关注历史.csv")


def waiting_path(path: Path) -> Path:
    """Where new rows go while the file itself is open in Excel, which lets nobody else write to it."""
    return path.with_name(f"{path.stem}-待并入.csv")


def _write_rows(path: Path, fields: tuple, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    first = not path.exists() or path.stat().st_size == 0
    with open(path, "a", encoding="utf-8-sig" if first else "utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if first:
            writer.writerow(fields)
        writer.writerows(rows)


def _read_rows(path: Path) -> list[dict]:
    """The rows of a file, and those that still wait to be put in it."""
    rows = []
    for file in (path, waiting_path(path)):
        try:
            with open(file, encoding="utf-8-sig", newline="") as handle:
                rows += csv.DictReader(handle)
        except OSError:
            pass
    return rows


def merge_waiting(path: Path, fields: tuple) -> None:
    """Put the waiting rows in the file. OSError when it is still open in Excel; they go on waiting."""
    waiting = waiting_path(path)
    if not waiting.exists():
        return
    _write_rows(path, fields, [])       # may it be written now?
    mine = waiting.with_name(f"{waiting.stem}-{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        os.replace(waiting, mine)       # only one of several runs gets them
    except FileNotFoundError:
        return
    with open(mine, encoding="utf-8-sig", newline="") as handle:
        rows = [[row.get(name) or "" for name in fields] for row in csv.DictReader(handle)]
    try:
        _write_rows(path, fields, rows)
    except OSError:
        _write_rows(waiting, fields, rows)
        raise
    finally:
        mine.unlink(missing_ok=True)


def _append_rows(path: Path, fields: tuple, rows: list) -> None:
    try:
        merge_waiting(path, fields)
        _write_rows(path, fields, rows)
    except OSError:
        _write_rows(waiting_path(path), fields, rows)


# One row per check: when, which site, how it was started, what it found and deleted.
RUN_FIELDS = ("开始时间", "站点", "方式", "有效", "新记录", "删除", "未删除", "结果", "用时(秒)")


def runs_path() -> Path:
    return config_path().with_name("系统关注运行记录.csv")


def record_run(site: str, mode: str, started: dt.datetime, result: dict | None = None, error: str = "",
               path: Path | None = None) -> None:
    path = path or runs_path()
    seconds = round((dt.datetime.now() - started).total_seconds())
    r = result or {}
    if error:
        outcome = "出错：" + error.strip().splitlines()[0][:120]
    elif mode == "只检查":
        outcome = "只检查，没有删除"
    elif r.get("left") and r.get("deleted"):
        outcome = "删除了能删的，其余删不掉"
    elif r.get("deleted"):
        outcome = "全部删除"
    elif r.get("seen"):
        outcome = "只剩删不掉的"
    else:
        outcome = "没有警报"
    _append_rows(path, RUN_FIELDS, [(f"{started:%Y-%m-%d %H:%M:%S}", site, mode, r.get("seen", ""), r.get("new", ""),
                                     r.get("deleted", ""), r.get("left", ""), outcome, seconds)])


def read_runs(path: Path | None = None, site: str | None = None) -> list[dict]:
    """Runs, newest first."""
    rows = _read_rows(path or runs_path())
    if site:
        rows = [r for r in rows if r.get("站点") == site]
    return rows[::-1]


def read_history(path: Path | None = None) -> list[dict]:
    return _read_rows(path or history_path())


def record(alerts: list[Alert], site: str, deleted: bool, path: Path | None = None) -> list[Alert]:
    """Append the alerts not yet in the history. Returns the new ones."""
    path = path or history_path()
    known = {(r.get("站点", ""), r.get("VPU", ""), r.get("日期", ""), r.get("名字", ""), r.get("系统提示", ""))
             for r in read_history(path)}
    new = []
    for alert in alerts:
        if alert.key(site) not in known:
            known.add(alert.key(site))
            new.append(alert)
    if not new:
        try:
            merge_waiting(path, HISTORY_FIELDS)
        except OSError:
            pass
        return new
    now = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"
    _append_rows(path, HISTORY_FIELDS, [(now, site, a.vpu, a.date, a.name, a.message, a.part, a.kind, a.confirmed,
                                         "是" if deleted else "否") for a in new])
    return new


def _when(text: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(iso_date(text or "")[:16])
    except ValueError:
        return None


def repeated_alerts(rows: list[dict], site: str | None = None, now: dt.datetime | None = None,
                    minutes: int = 60, count: int = 3, hours: int = 24) -> list[dict]:
    """Stations with `count` or more alerts within `minutes`, in the last `hours`: usually a real
    fault at the station, which deleting the alerts does not fix. Most alerts first."""
    now = now or dt.datetime.now()
    since = now - dt.timedelta(hours=hours)
    times: dict = defaultdict(list)
    kinds: dict = defaultdict(Counter)
    for r in rows:
        if site and r.get("站点") != site:
            continue
        when = _when(r.get("日期", ""))
        if when is None or when < since or when > now + dt.timedelta(minutes=5):
            continue
        station = r.get("名字") or "（未知）"
        times[station].append(when)
        kinds[station][r.get("类型") or r.get("系统提示") or ""] += 1
    found = []
    for station, stamps in times.items():
        stamps.sort()
        best, start = 0, 0
        for end in range(len(stamps)):
            while stamps[end] - stamps[start] > dt.timedelta(minutes=minutes):
                start += 1
            best = max(best, end - start + 1)
        if best >= count:
            found.append({"名字": station, "次数": best, "最近一次": f"{stamps[-1]:%Y-%m-%d %H:%M}",
                          "类型": kinds[station].most_common(1)[0][0]})
    return sorted(found, key=lambda f: (-f["次数"], f["名字"]))


def daily_summary(runs: list[dict], rows: list[dict], site: str | None = None, days: int = 60) -> list[dict]:
    """One line a day, newest first: checks, errors, alerts deleted, alerts seen, the most common
    type and station of the day."""
    per_day: dict = defaultdict(lambda: {"检查次数": 0, "出错": 0, "删除": 0, "警报": 0,
                                         "kinds": Counter(), "stations": Counter()})
    for r in runs:
        if site and r.get("站点") != site:
            continue
        day = (r.get("开始时间") or "")[:10]
        if not day:
            continue
        d = per_day[day]
        d["检查次数"] += 1
        d["出错"] += (r.get("结果") or "").startswith("出错")
        d["删除"] += int(r.get("删除") or 0)
    for r in rows:
        if site and r.get("站点") != site:
            continue
        when = _when(r.get("日期", ""))
        if when is None:
            continue
        d = per_day[when.date().isoformat()]
        d["警报"] += 1
        d["kinds"][r.get("类型") or r.get("系统提示") or "（未知）"] += 1
        d["stations"][r.get("名字") or "（未知）"] += 1
    out = []
    for day in sorted(per_day, reverse=True)[:days]:
        d = per_day[day]
        kind = d["kinds"].most_common(1)
        station = d["stations"].most_common(1)
        out.append({"日期": day, "检查次数": d["检查次数"], "删除": d["删除"], "警报": d["警报"],
                    "最多的类型": f"{kind[0][0]}（{kind[0][1]} 次）" if kind else "",
                    "最常报警的测定站": f"{station[0][0]}（{station[0][1]} 次）" if station else "",
                    "出错": d["出错"]})
    return out


def statistics(rows: list[dict], site: str | None = None) -> dict:
    """Counts per type, per station and per station+type, with the most recent time of each."""
    if site:
        rows = [r for r in rows if r.get("站点") == site]
    by_kind: Counter = Counter()
    by_station: Counter = Counter()
    last_kind: dict = {}
    last_station: dict = {}
    stations_of_kind: dict = defaultdict(set)
    kinds_of_station: dict = defaultdict(Counter)
    last = ""
    for r in rows:
        kind = r.get("类型") or r.get("系统提示") or "（未知）"
        station = r.get("名字") or "（未知）"
        when = r.get("日期") or r.get("记录时间") or ""
        by_kind[kind] += 1
        by_station[station] += 1
        stations_of_kind[kind].add(station)
        kinds_of_station[station][kind] += 1
        last_kind[kind] = max(last_kind.get(kind, ""), when)
        last_station[station] = max(last_station.get(station, ""), when)
        last = max(last, when)
    kinds = [{"类型": k, "次数": n, "测定站数": len(stations_of_kind[k]), "最近一次": last_kind[k]}
             for k, n in by_kind.most_common()]
    stations = [{"名字": s, "次数": n, "最常见类型": kinds_of_station[s].most_common(1)[0][0],
                 "最近一次": last_station[s]} for s, n in by_station.most_common()]
    return {"total": len(rows), "kinds": kinds, "stations": stations, "last": last}


# --------------------------------------------------------------------------- browser


@contextmanager
def _open_page(settings: Settings):
    try:
        with browser.open_page(settings.browser, settings.headless) as page:
            yield page
    except browser.BrowserStartError as error:
        raise DownloadError(start_message(browser.LABELS[settings.browser], error)) from None


def _login(page, settings: Settings, log) -> str:
    root = settings.url.strip().rstrip("/")
    if not re.match(r"^https?://", root, re.I):
        raise ValueError("网址应以 http:// 或 https:// 开头。")
    login = root + "/login/LoginPage.web"
    log(f"正在登录 {login} ...")
    log_in(page, settings, login)
    try:
        page.wait_for_url(lambda url: "/login/" not in url, timeout=30_000)
    except browser.BrowserTimeout:
        if page.locator(LOGIN_PASSWORD).count():
            raise DownloadError("登录失败，请检查网址、用户名和密码。") from None
        raise
    log("登录成功。")
    return root


def _table_ready(page, timeout: int) -> bool:
    try:
        page.wait_for_function("() => document.querySelector('#active table') || [...document.querySelectorAll('table')]"
                               ".some(t => /系统提示/.test((t.tHead || t).textContent || ''))", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def _absolute(root: str, target: str) -> str:
    return target if re.match(r"^https?://", target, re.I) else root + "/" + target.lstrip("/")


def open_alerts_page(page, root: str, alerts_url: str = "", log=None) -> None:
    """系统关注 > 有效: the saved address, else /system/AlarmPage.web, else 维护 > 系统关注."""
    targets = [alerts_url.strip()] if alerts_url.strip() else []
    targets.append(ALERT_PATH)
    for target in targets:
        try:
            page.goto(_absolute(root, target))
            if "/login/" not in page.url and _table_ready(page, 10_000):
                _active_tab(page)
                return
        except Exception:  # noqa: BLE001
            continue
    try:  # through the menu, like a person would
        page.goto(root + MAINTENANCE_PATH)
        link = page.locator(f"xpath=//a[normalize-space(.) = '{ALERTS_TEXT}']")
        link.first.wait_for(state="visible", timeout=10_000)
        link.first.click()
        if _table_ready(page, 15_000):
            _active_tab(page)
            return
    except Exception:  # noqa: BLE001
        pass
    raise DownloadError("没有找到“维护 > 系统关注”页面。请在系统关注窗口里填入这个页面的网址。")


def _active_tab(page) -> None:
    tab = page.locator(ACTIVE_TAB)
    try:
        if tab.count() and "active" not in (tab.first.get_attribute("class") or ""):
            tab.first.click(timeout=3_000)
    except Exception:  # noqa: BLE001
        pass


def _read_page(page) -> list[Alert]:
    data = page.evaluate(READ_TABLE_JS)
    return parse_rows(data["header"], data["rows"]) if data else []


def _settled(page, timeout_ms: int = 8_000, empty_ms: int = 4_000) -> list[Alert]:
    """The table fills in after the page loads: wait until the rows stop changing,
    or until it has stayed empty for empty_ms."""
    waited, last, same = 0, None, 0
    while waited < timeout_ms:
        rows = _read_page(page)
        same = same + 1 if rows == last else 0
        last = rows
        if (rows and same >= 2) or (not rows and waited >= empty_ms):
            break
        page.wait_for_timeout(400)
        waited += 400
    return last or []


def read_alerts(page, log=None) -> list[Alert]:
    """Every alert of the 有效 tab, all pages of it."""
    alerts = list(dict.fromkeys(_settled(page)))
    visited = {"1"}
    for _ in range(100):
        pages = [n for n in page.evaluate(PAGE_LINKS_JS) if n not in visited]
        if not pages:
            break
        number = min(pages, key=int)
        visited.add(number)
        link = page.locator(f"xpath=//*[@id='active']//*[self::a or self::button][normalize-space(.)='{number}']")
        if not link.count():
            break
        link.first.click()
        page.wait_for_timeout(500)
        alerts += [a for a in _settled(page, 4_000, 500) if a not in alerts]
    if len(visited) > 1:
        first = page.locator("xpath=//*[@id='active']//*[self::a or self::button][normalize-space(.)='1']")
        try:
            if first.count():
                first.first.click()
        except Exception:  # noqa: BLE001
            pass
    return alerts


def _delete_button(page):
    buttons = page.locator(DELETE_BUTTON)
    visible = [buttons.nth(i) for i in range(buttons.count()) if buttons.nth(i).is_visible()]
    if not visible:  # an older or newer page: the visible 删除系统警报 while 有效 is shown
        named = page.locator(f"xpath=//*[self::a or self::button][normalize-space(.)='{DELETE_TEXT}']")
        visible = [named.nth(i) for i in range(named.count()) if named.nth(i).is_visible()]
        if len(visible) != 1:
            raise DownloadError(f"页面上没有找到“{DELETE_TEXT}”按钮。")
    return visible[0]


# Whether 删除系统警报 can be used. Asked from the page's own view model (canRemoveAlarms) when
# knockout is there; else from the attribute. Never from a.disabled: knockout's enable binding
# sets that property on an <a> while the alerts load and, when enabling it again, only removes
# the attribute, so a.disabled stays true although the button works (this was the 0.2.4/0.2.5 bug).
ENABLED_JS = """
b => {
  try {
    const vm = window.ko && window.ko.dataFor(b);
    if (vm && typeof vm.canRemoveAlarms === 'function') return !!vm.canRemoveAlarms();
  } catch (e) {}
  return !(b.hasAttribute('disabled') || b.getAttribute('aria-disabled') === 'true' || b.classList.contains('disabled'));
}
"""


def _enabled(button) -> bool:
    return bool(button.evaluate(ENABLED_JS))


def _answer_confirm_box(page, log) -> None:
    """A page's own confirm box, if one opens (the browser's confirm() is accepted by the dialog handler)."""
    for _ in range(6):
        page.wait_for_timeout(300)
        for text in CONFIRM_TEXTS:
            box = page.locator(
                "xpath=//*[contains(@class,'modal') or contains(@class,'dialog') or @role='dialog']"
                f"//*[self::button or self::a][normalize-space(.)='{text}']")
            shown = [box.nth(i) for i in range(box.count()) if box.nth(i).is_visible()]
            if shown:
                log(f"确认框：点“{text}”")
                shown[0].click()
                page.wait_for_timeout(800)
                return


def click_delete(page, log=print) -> bool:
    """Click 删除系统警报 of the 有效 tab. False when the button is disabled."""
    button = _delete_button(page)
    if not _enabled(button):
        return False
    button.click()
    _answer_confirm_box(page, log)
    return True


def confirm_all(page, log=print) -> bool:
    """Tick every alert (the header box) and choose 多项操作 > 确认. Some sites only let
    alerts be deleted once they are confirmed."""
    pane = page.locator(ACTIVE_PANE)
    header_box = pane.locator("thead input[type=checkbox], thead data-table-header-selector input").first
    try:
        if not header_box.count():
            return False
        if not header_box.is_checked():
            try:
                header_box.check(timeout=3_000)
            except Exception:  # noqa: BLE001 - a styled checkbox
                header_box.click(force=True, timeout=3_000)
        pane.locator(".dropdown-toggle").first.click(timeout=3_000)
        item = pane.locator(CONFIRM_ITEM)
        item.first.wait_for(state="visible", timeout=3_000)
        item.first.click()
    except Exception:  # noqa: BLE001
        return False
    _answer_confirm_box(page, log)
    page.wait_for_timeout(1_500)
    return True


def _reload(page) -> None:
    page.reload()
    _table_ready(page, 15_000)
    _active_tab(page)


def _still_there(now: list[Alert], before: list[Alert]) -> list[Alert]:
    idents = {a.ident for a in now}
    return [a for a in before if a.ident in idents]


def _save_page(page, log, why: str) -> None:
    try:
        debug = config_path().with_name("系统关注-出错页面.html")
        debug.parent.mkdir(parents=True, exist_ok=True)
        debug.write_text(page.content(), encoding="utf-8")
        log(f"{why}当时的网页已保存到 {debug}，可以发给开发者排查。")
    except Exception:  # noqa: BLE001
        pass


def run_alerts(settings: Settings, log, site: str = "", delete: bool = True, alerts_url: str = "",
               history: Path | None = None, stop_event: threading.Event | None = None,
               mode: str = "", runs: Path | None = None) -> dict:
    """_run_alerts, and a row in 系统关注运行记录.csv however it ends. mode: 定时, 手动, 命令行…"""
    started = dt.datetime.now()
    site_name = site or settings.url
    mode = mode or ("手动" if delete else "只检查")
    try:
        result = _run_alerts(settings, log, site, delete, alerts_url, history, stop_event)
    except Exception as error:
        try:
            record_run(site_name, mode, started, error=str(error) or type(error).__name__, path=runs)
        except OSError:
            pass
        raise
    try:
        record_run(site_name, mode, started, result, path=runs)
    except OSError:
        pass
    return result


def _run_alerts(settings: Settings, log, site: str = "", delete: bool = True, alerts_url: str = "",
                history: Path | None = None, stop_event: threading.Event | None = None) -> dict:
    """Log in, read every 有效 alert, delete them (删除系统警报), and record them in the history
    with whether they were deleted. Some alerts cannot be deleted; they stay and are left alone.
    Returns {seen, new, deleted, left, alerts}."""
    if not settings.username.strip() or not settings.password:
        raise ValueError("请填写用户名和密码。")
    site = site or settings.url
    result = {"seen": 0, "new": 0, "deleted": 0, "left": 0, "alerts": []}
    with _open_page(settings) as page:
        page.accept_dialogs()
        alerts: list[Alert] = []
        try:
            root = _login(page, settings, log)
            open_alerts_page(page, root, alerts_url, log)
            alerts = read_alerts(page, log)
            result["seen"], result["alerts"] = len(alerts), alerts
            log(f"有效的系统关注：{len(alerts)} 条。" if alerts else "没有系统关注。")
            left = alerts
            if alerts and delete and not (stop_event is not None and stop_event.is_set()):
                clicked = click_delete(page, log)
                if not clicked and any(not a.confirmed for a in alerts):
                    # The button is disabled until the alerts are confirmed (Velos 2024):
                    # confirm them all, then delete. Never done while the button can be used,
                    # so a site where deleting works (Velos 2020) is not changed otherwise.
                    log("“删除系统警报”不可用，先全选“确认”，再删除。")
                    clicked = confirm_all(page, log) and click_delete(page, log)
                if clicked:
                    page.wait_for_timeout(1_500)
                    _reload(page)
                    left = _still_there(read_alerts(page, log), alerts)
                else:
                    _save_page(page, log, "“删除系统警报”按钮不可用，没有删除。")
            gone = [a for a in alerts if a.ident not in {b.ident for b in left}]
            new = record(gone, site, deleted=True, path=history) + record(left, site, deleted=False, path=history)
            result["new"], result["deleted"], result["left"] = len(new), len(gone), len(left)
            if new and waiting_path(history or history_path()).exists():
                log("历史文件正被占用（可能用 Excel 打开着），新记录先存在旁边，关闭后下次检查时自动并入。")
            for a in alerts:
                if a in new:
                    log(f"! {a.date}  {a.vpu}  {a.name}  {a.message}" + ("" if a in gone else "（未删除）"))
            if gone:
                log(f"✓ 已删除 {len(gone)} 条。")
            if left and delete:
                log(f"还有 {len(left)} 条删不掉：网站不允许删除（通常是故障还没排除，排除后才能删），不用处理。")
        except Exception:
            if alerts and not result["new"]:  # keep what was seen
                try:
                    record(alerts, site, deleted=False, path=history)
                except OSError:
                    pass
            try:
                debug = config_path().with_name("系统关注-出错页面.html")
                debug.parent.mkdir(parents=True, exist_ok=True)
                debug.write_text(page.content(), encoding="utf-8")
                log(f"出错时的网页已保存到 {debug}，可以发给开发者排查。")
            except Exception:  # noqa: BLE001
                pass
            raise
    return result
