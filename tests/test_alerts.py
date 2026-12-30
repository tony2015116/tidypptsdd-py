"""系统关注: parsing the table, the history and its statistics, and an end-to-end run
against tests/mock_site.py (6 alerts, 4 a page; test2's site asks with its own confirm box)."""

import datetime as dt
import os
import urllib.request
from pathlib import Path

import pytest

from tidypptsdd.alerts import Alert, parse_rows, read_history, record, run_alerts, split_message, statistics
from tidypptsdd.downloader import Settings

from test_download import need_browser, site  # noqa: F401 - fixtures

HEADER = ["", "VPU(Velos系统处理器)", "日期", "", "名字", "系统提示", "已确认"]


def test_split_message():
    assert split_message("输出[1]: 低电流") == ("输出[1]", "低电流")
    assert split_message("数据总线[1]：第1条主线输出电压过低") == ("数据总线[1]", "第1条主线输出电压过低")
    assert split_message("未知") == ("", "未知")


def test_parse_rows():
    rows = [{"cells": ["", "vpu2-7", "2026.12.16 20:16", "", "6栋测定站02", "输出[1]: 低电流", ""]},
            {"cells": ["没有数据"]}]
    assert parse_rows(HEADER, rows) == [Alert("vpu2-7", "2026-12-16 20:16", "6栋测定站02", "输出[1]: 低电流")]
    # header that does not line up with the cells (no th for the icon column)
    assert parse_rows(HEADER[:3] + HEADER[4:], rows)[0].message == "输出[1]: 低电流"


def test_iso_date():
    from tidypptsdd.alerts import iso_date

    assert iso_date("2026.12.16 20:16") == "2026-12-16 20:16"
    assert iso_date("16.12.2026 20:16") == "2026-12-16 20:16"
    assert iso_date("12/16/2026 08:05:09") == "2026-12-16 08:05:09"


def test_parse_rows_by_column_ids():
    """Velos 2024: header texts are translations, the columns are known by their ids."""
    header = ["checkbox", "vpu VPU", "time 时间", "exclamation", "bc 位置", "alarm 警报", "confirmed 确认"]
    rows = [{"cells": ["", "vpu2-1", "16.12.2026 20:11", "", "3栋测定站07", "输出[1]: 低电流", ""], "confirmed": True}]
    assert parse_rows(header, rows) == [Alert("vpu2-1", "2026-12-16 20:11", "3栋测定站07", "输出[1]: 低电流", "是")]


def test_history_and_statistics(tmp_path):
    path = tmp_path / "h.csv"
    a = Alert("vpu2-7", "2026-12-16 20:11", "6栋测定站06", "输出[1]: 低电流")
    b = Alert("vpu2-3", "2026-12-16 20:11", "4栋测定站07", "输出[1]: 低电流")
    c = Alert("vpu2-7", "2026-12-16 20:16", "6栋测定站06", "性能测定站[1]: 初始化期间没有稳定的重量")
    assert record([a, b], "一场", True, path) == [a, b]
    assert record([a, c], "一场", True, path) == [c]      # a is already there
    assert record([a], "二场", True, path) == [a]         # another site
    rows = read_history(path)
    assert len(rows) == 4 and rows[0]["类型"] == "低电流" and rows[0]["部件"] == "输出[1]"
    stats = statistics(rows, "一场")
    assert stats["total"] == 3 and stats["last"] == "2026-12-16 20:16"
    assert stats["kinds"][0] == {"类型": "低电流", "次数": 2, "测定站数": 2, "最近一次": "2026-12-16 20:11"}
    assert stats["stations"][0]["名字"] == "6栋测定站06" and stats["stations"][0]["次数"] == 2


@pytest.mark.parametrize("user", ["test", "test2", "test3"])
def test_end_to_end_alerts(site, tmp_path, user):  # noqa: F811
    urllib.request.urlopen(site + "maintenance/reset").read()
    settings = Settings(url=site, username=user, password="secret",
                        browser=os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome"), headless=True)
    history = tmp_path / "h.csv"
    messages = []
    need_browser()
    result = run_alerts(settings, messages.append, site="一场", history=history, runs=tmp_path / "runs.csv")
    # 4 a page, 2 pages; the last one cannot be deleted
    assert (result["seen"], result["new"], result["deleted"], result["left"]) == (6, 6, 5, 1), messages
    rows = read_history(history)
    assert [r["已删除"] for r in rows] == ["是"] * 5 + ["否"]
    assert rows[0]["已确认"] == "是" and rows[0]["日期"] == "2026-12-16 20:16"
    assert rows[1]["系统提示"] == "输出[1]: 低电流" and rows[1]["名字"] == "6栋测定站06"
    if user == "test3":
        assert "“删除系统警报”不可用，先全选“确认”，再删除。" in messages and "确认框：点“确定”" in messages
    else:  # the button works: nothing is confirmed, the alert that cannot be deleted stays unconfirmed
        assert not any("先全选“确认”" in m for m in messages) and rows[-1]["已确认"] == ""
    again = run_alerts(settings, messages.append, site="一场", history=history, runs=tmp_path / "runs.csv")
    from tidypptsdd.alerts import read_runs

    assert [r["删除"] for r in read_runs(tmp_path / "runs.csv")] == ["0", "5"]
    assert (again["seen"], again["new"], again["deleted"]) == (1, 0, 0), messages
    assert "历史被删除" not in history.read_text(encoding="utf-8-sig")


def test_task_xml_every_minutes():
    from tidypptsdd.schedule import task_xml

    xml = task_xml("08:00", ["C:/x/tidypptsdd.exe", "alerts", "--log", "系统关注-一场"], every_minutes=10)
    assert "<Interval>PT10M</Interval>" in xml and "<ExecutionTimeLimit>PT10M</ExecutionTimeLimit>" in xml
    assert "CalendarTrigger" not in xml
    assert "<CalendarTrigger>" in task_xml("08:00", ["C:/x/tidypptsdd.exe", "run"])


def test_cli_alerts(site, tmp_path, monkeypatch):  # noqa: F811
    from tidypptsdd import cli

    need_browser()
    urllib.request.urlopen(site + "maintenance/reset").read()
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("NEDAP_PASSWORD", "secret")
    config = tmp_path / "c.json"
    config.write_text('{"profiles": [{"name": "一场", "url": "%s", "username": "test"}], "browser": "%s"}'
                      % (site, os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome")), encoding="utf-8")
    code = cli.main(["alerts", "--config", str(config), "--profile", "一场", "--keep"])
    log = (tmp_path / "tidypptsdd" / "last-run.log").read_text(encoding="utf-8")
    assert code == 0 and "系统关注 6 条，新记录 6 条，已删除 0 条，未删除 6 条" in log, log
    assert len(read_history(tmp_path / "tidypptsdd" / "系统关注历史.csv")) == 6


def test_run_records(tmp_path):
    import datetime as dt

    from tidypptsdd.alerts import read_runs, record_run

    path = tmp_path / "runs.csv"
    start = dt.datetime(2026, 12, 18, 8, 0)
    record_run("一场", "定时", start, {"seen": 4, "new": 2, "deleted": 2, "left": 2}, path=path)
    record_run("一场", "定时", start, {"seen": 0, "new": 0, "deleted": 0, "left": 0}, path=path)
    record_run("二场", "手动", start, error="登录失败，请检查网址、用户名和密码。", path=path)
    rows = read_runs(path)
    assert [r["结果"] for r in rows] == ["出错：登录失败，请检查网址、用户名和密码。", "没有警报", "删除了能删的，其余删不掉"]
    assert [r["删除"] for r in read_runs(path, site="一场")] == ["0", "2"]


def test_repeated_alerts_and_daily_summary():
    import datetime as dt

    from tidypptsdd.alerts import daily_summary, repeated_alerts

    def row(when, name, kind="低电流"):
        return {"站点": "一场", "日期": when, "名字": name, "类型": kind}

    rows = [row("2026-12-18 08:00", "4栋测定站18"), row("2026-12-18 08:20", "4栋测定站18"),
            row("2026-12-18 08:55", "4栋测定站18"), row("2026-12-18 07:00", "6栋测定站02"),
            row("2026-12-18 08:30", "6栋测定站02"), row("2026-12-18 09:45", "6栋测定站02"),
            row("2026-12-17 09:00", "3栋测定站05", "天线断开")]
    now = dt.datetime(2026, 12, 18, 9, 0)
    found = repeated_alerts(rows, "一场", now=now)
    assert [(f["名字"], f["次数"]) for f in found] == [("4栋测定站18", 3)]  # 6栋 is spread out, 09:45 is future
    runs = [{"站点": "一场", "开始时间": "2026-12-18 08:00:00", "删除": "2", "结果": "全部删除"},
            {"站点": "一场", "开始时间": "2026-12-18 08:10:00", "删除": "", "结果": "出错：登录失败"},
            {"站点": "一场", "开始时间": "2026-12-17 08:10:00", "删除": "1", "结果": "全部删除"}]
    days = daily_summary(runs, rows, "一场")
    assert days[0] == {"日期": "2026-12-18", "检查次数": 2, "删除": 2, "警报": 6, "最多的类型": "低电流（6 次）",
                       "最常报警的测定站": "4栋测定站18（3 次）", "出错": 1}
    assert days[1]["最多的类型"] == "天线断开（1 次）"


def test_history_open_in_excel_loses_nothing(tmp_path, monkeypatch):
    """Excel lets others read the file but not write to it."""
    from tidypptsdd import alerts

    history, runs, locked = tmp_path / "h.csv", tmp_path / "r.csv", True

    def excel(path, mode="r", **options):
        if locked and Path(path) in (history, runs) and "a" in mode:
            raise PermissionError(13, "Permission denied", str(path))
        return open(path, mode, **options)

    monkeypatch.setattr(alerts, "open", excel, raising=False)
    one, two, three = (alerts.Alert("v", f"2026-12-16 20:1{i}", "站", "输出[1]: 低电流") for i in range(3))
    for expected in ([one], []):                      # recorded once, also while it waits
        assert alerts.record([one], "一场", True, history) == expected
    alerts.record([two], "二场", False, history)
    alerts.record_run("一场", "定时", dt.datetime.now(), {"seen": 1, "deleted": 1}, path=runs)
    assert not history.exists() and not runs.exists()
    assert [r["已删除"] for r in alerts.read_history(history)] == ["是", "否"] and len(alerts.read_runs(runs)) == 1

    locked = False
    assert alerts.record([], "一场", True, history) == [] and not alerts.waiting_path(history).exists()
    alerts.record([three], "一场", True, history)
    alerts.record_run("一场", "定时", dt.datetime.now(), path=runs)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["h.csv", "r.csv"]
    assert [r["日期"][-1] for r in alerts.read_history(history)] == ["0", "1", "2"]
    assert len(alerts.read_runs(runs)) == 2
    assert history.read_text(encoding="utf-8-sig").count("记录时间") == 1
