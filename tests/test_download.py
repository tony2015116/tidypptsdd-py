"""Unit tests, and an end-to-end run against tests/mock_site.py with a real browser.

The end-to-end test uses the browser named by TIDYPPTSDD_TEST_BROWSER (chrome or edge,
default chrome) and is skipped when that browser is not installed."""

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tidypptsdd import downloader
from tidypptsdd.browser import find_browser
from tidypptsdd.downloader import (
    DownloadError,
    Settings,
    date_range,
    parse_locations,
    plan_download,
    read_report,
    report_is_empty,
    run_download,
    save_report,
    site_queue,
    site_urls,
)

HERE = Path(__file__).parent


def test_parse_locations():
    assert parse_locations("606, 607 610-612，606") == ["606", "607", "610", "611", "612"]
    assert parse_locations("210-205") == ["205", "206", "207", "208", "209", "210"]
    assert parse_locations("606 - 608") == ["606", "607", "608"]
    groups = {"batch1": "101,102,103 210-205", "all": "Batch1 606"}
    assert parse_locations("batch1", groups) == ["101", "102", "103", "205", "206", "207", "208", "209", "210"]
    assert parse_locations("ALL 607", groups)[-2:] == ["606", "607"]
    with pytest.raises(ValueError, match="引用了自己"):
        parse_locations("a", {"a": "b", "b": "a 101"})
    with pytest.raises(ValueError, match="不认识"):
        parse_locations("batch9", groups)
    with pytest.raises(ValueError):
        parse_locations("abc")
    with pytest.raises(ValueError):
        parse_locations("")


def test_date_range():
    assert date_range("2024-02-28", "2024-03-01") == ["2024-02-28", "2024-02-29", "2024-03-01"]
    assert date_range("2024-02-18", "") == ["2024-02-18"]
    with pytest.raises(ValueError):
        date_range("2024-03-01", "2024-02-28")
    with pytest.raises(ValueError):
        date_range("2024/03/01", "")


def test_site_urls():
    urls = site_urls("http://10.0.0.1/ ")
    assert urls["login"] == "http://10.0.0.1/login/LoginPage.web"
    assert urls["report"].endswith("/pigperformancetesting/reports/DownloadCsvDataReport.web")
    with pytest.raises(ValueError):
        site_urls("10.0.0.1")


def test_report_is_empty(tmp_path):
    header = tmp_path / "h.csv"
    header.write_text("﻿a,b,c\n\n", encoding="utf-8")
    assert report_is_empty(header)
    data = tmp_path / "d.csv"
    data.write_text("a;b\n1;2\n", encoding="utf-8")
    assert not report_is_empty(data)
    html = tmp_path / "x.csv"
    html.write_text("<html>login</html>", encoding="utf-8")
    with pytest.raises(ValueError):
        report_is_empty(html)


@pytest.fixture(autouse=True)
def appdata(tmp_path_factory, monkeypatch):
    """The queue of a site is kept next to config.json."""
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("appdata")))


@pytest.fixture(scope="module")
def site():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, str(HERE / "mock_site.py"), str(port)])
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/"
    server.terminate()


def _settings(site, folder, password="secret"):
    return Settings(url=site, username="test", password=password, locations="606 999",
                    date_start="2024-02-18", date_end="2024-02-19", download_path=str(folder),
                    browser=os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome"), headless=True)


def need_browser(name=None):
    """Only a browser that is not installed skips a test; one that does not start fails it."""
    name = name or os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome")
    if not find_browser(name):
        pytest.skip(f"{name} is not installed")


def _run(settings):
    need_browser(settings.browser)
    return run_download(settings, print)


def test_end_to_end(site, tmp_path):
    with_data, empty, failures = _run(_settings(site, tmp_path))
    assert (with_data, empty, failures) == (2, 2, [])
    saved = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.csv"))
    assert saved == [
        "EmptyCSVs/999/location999_2024-02-18data_2026-12-05download.csv",
        "EmptyCSVs/999/location999_2024-02-19data_2026-12-05download.csv",
        "NonEmptyCSVs/606/location606_2024-02-18data_2026-12-05download.csv",
        "NonEmptyCSVs/606/location606_2024-02-19data_2026-12-05download.csv",
    ]
    assert not list(tmp_path.glob(".nedap-staging*"))


def test_wrong_password(site, tmp_path):
    with pytest.raises(DownloadError, match="登录失败"):
        _run(_settings(site, tmp_path, password="wrong"))


def test_config_profiles_groups_and_migration(tmp_path):
    from tidypptsdd.config import Config, Profile

    old = tmp_path / "config.json"
    old.write_text('{"url": "http://a", "username": "u", "locations": "606"}', encoding="utf-8")
    config = Config.load(old)
    assert [p.name for p in config.profiles] == ["默认"] and config.profile().url == "http://a"

    config.upsert_profile(Profile(name="二场", url="http://b", username="v"))
    config.set_group("batch1", "101,102,103 210-205")
    with pytest.raises(ValueError):
        config.set_group("bad", "101 nope")
    with pytest.raises(ValueError):
        config.set_group("123", "101")
    config.save(old)
    again = Config.load(old)
    assert again.active_profile == "二场" and again.groups == {"batch1": "101,102,103 210-205"}
    job = again.job("2024-02-18", "2024-02-18", password="x")
    assert (job.url, job.username, job.groups) == ("http://b", "v", again.groups)
    again.remove_profile("二场")
    assert again.active_profile == "默认"


def test_end_to_end_with_group(site, tmp_path):
    settings = _settings(site, tmp_path)
    settings.locations, settings.groups = "g", {"g": "607-606"}
    settings.date_end = settings.date_start
    assert _run(settings) == (2, 0, [])


def test_config_schedules(tmp_path):
    from tidypptsdd.config import Config
    from tidypptsdd.schedule import check_schedule_name, task_xml

    config = Config()
    config.set_schedule({"name": "b", "time": "08:00", "profile": "二场", "locations": "501-520"})
    config.set_schedule({"name": "a", "time": "07:30", "profile": "一场", "locations": "batch1"})
    config.set_schedule({"name": "a2", "time": "07:30", "profile": "一场", "locations": "batch2"}, old_name="a")
    assert [s["name"] for s in config.schedules] == ["a2", "b"]
    config.save(tmp_path / "c.json")
    assert Config.load(tmp_path / "c.json").schedule("b")["profile"] == "二场"
    config.remove_schedule("b")
    assert [s["name"] for s in config.schedules] == ["a2"]
    with pytest.raises(ValueError):
        check_schedule_name("a/b")
    assert "<Arguments>run --log batch1</Arguments>" in task_xml("07:30", ["C:/x/tidypptsdd.exe", "run", "--log", "batch1"])


def test_end_to_end_location_report(site, tmp_path):
    """A site with 下载动物CSV数据 and 下载区域CSV数据: the 区域 one is used."""
    settings = _settings(site, tmp_path)
    settings.username, settings.date_end = "test2", settings.date_start
    messages = []
    need_browser(settings.browser)
    result = run_download(settings, messages.append)
    assert result == (1, 1, []), messages
    assert "报表菜单：下载区域CSV数据" in messages
    saved = tmp_path / "NonEmptyCSVs/606/location606_2024-02-18data_2026-12-05download.csv"
    assert "visit,location" in saved.read_text(encoding="utf-8-sig")


def _report(folder, station, day, downloaded, rows=3, tail=""):
    kind = "NonEmptyCSVs" if rows else "EmptyCSVs"
    path = folder / kind / station / f"location{station}_{day}data_{downloaded}download.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("visit,location,feed\n" + "".join(f"{i},{station},1.5\n" for i in range(rows)) + tail,
                    encoding="utf-8")
    return path


def test_read_report_cut_off(tmp_path):
    path = tmp_path / "a.csv"
    for text, expected in (("a,b,c\n1,2,3\n4,5,6\n", (2, False)), ("a,b,c\n1,2,3\n4,5", (2, True)),
                           ("a,b,c,\n1,2,3\n4,5,6\n", (2, False)), ("a,b,c\n", (0, False))):
        path.write_text(text, encoding="utf-8")
        assert read_report(path) == expected, text


def test_plan_skips_complete_files(tmp_path):
    day = "2024-02-18"
    _report(tmp_path, "601", day, "2024-02-19")                   # complete
    _report(tmp_path, "602", day, day)                            # downloaded before the day was over
    _report(tmp_path, "603", day, "2024-02-19", tail="9,603")     # cut off
    _report(tmp_path, "604", day, "2024-02-19", rows=0)           # empty the day after: looked at once more
    _report(tmp_path, "605", day, "2024-02-20", rows=0)           # still empty two days later
    stations = ["601", "602", "603", "604", "605", "606"]
    todo, skipped, caught_up = plan_download(tmp_path, stations, [day])
    assert ([s for _, s in todo], skipped, caught_up) == (["602", "603", "604", "606"], 2, 0)
    todo, skipped, _ = plan_download(tmp_path, stations, [day], again=True)
    assert (len(todo), skipped) == (6, 0)


def test_plan_catches_up_after_the_first_file(tmp_path):
    for day, downloaded in (("2024-02-12", "2024-02-13"), ("2024-02-14", "2024-02-15"), ("2024-02-15", "2024-02-15")):
        _report(tmp_path, "601", day, downloaded)
    todo, skipped, caught_up = plan_download(tmp_path, ["601", "602"], ["2024-02-17"], catch_up=7)
    assert todo == [("2024-02-17", "601"), ("2024-02-17", "602"),  # 602 is new: no older days
                    ("2024-02-16", "601"), ("2024-02-15", "601"), ("2024-02-13", "601")]
    assert (skipped, caught_up) == (0, 3)


def test_save_report_keeps_one_file(tmp_path):
    def new(rows):
        path = tmp_path / "new.csv"
        path.write_text("visit,location,feed\n" + "1,601,1.5\n" * rows, encoding="utf-8")
        return path

    def files():
        return sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("location*.csv"))

    day, log = "2024-02-18", []
    _report(tmp_path, "601", day, day, rows=0)
    target, empty = save_report(new(5), tmp_path, "601", day, "2024-02-19", log.append)
    assert not empty and files() == ["NonEmptyCSVs/601/location601_2024-02-18data_2024-02-19download.csv"]
    for fewer in (3, 0):  # never lose data to a smaller download
        assert save_report(new(fewer), tmp_path, "601", day, "2024-02-20", log.append) == (target, False)
        assert read_report(target)[0] == 5 and len(files()) == 1
    assert len(log) == 2 and "保留原来的文件" in log[0]
    save_report(new(5), tmp_path, "601", day, "2024-02-20")
    assert files() == ["NonEmptyCSVs/601/location601_2024-02-18data_2024-02-20download.csv"]


def test_second_run_downloads_nothing(site, tmp_path, monkeypatch):
    assert _run(_settings(site, tmp_path)) == (2, 2, [])
    messages = []
    settings = _settings(site, tmp_path)
    settings.browser = "no browser is started"
    assert run_download(settings, messages.append) == (0, 0, [])
    assert "已下载完整，跳过 4 个。" in messages and "本次下载 = 0 个文件。" in messages


def test_failed_files_are_tried_once_more(site, tmp_path):
    settings = _settings(site, tmp_path)
    settings.locations, settings.date_end = "778 606 779", settings.date_start
    messages = []
    need_browser(settings.browser)
    with_data, empty, failures = run_download(settings, messages.append)
    assert (with_data, empty, len(failures)) == (2, 0, 1), messages
    assert "779" in failures[0] and any("778" in m and "截断" in m for m in messages)
    assert [m[0] for m in messages if m[0] in "✓○✗"] == ["✓", "✓", "✗"]  # each file counted once
    assert read_report(tmp_path / "NonEmptyCSVs/778/location778_2024-02-18data_2026-12-05download.csv") == (2, False)


def test_scheduled_run_catches_up(tmp_path, monkeypatch):
    from tidypptsdd import cli
    from tidypptsdd.config import Config, Profile

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("NEDAP_PASSWORD", "x")
    config = tmp_path / "c.json"
    Config(profiles=[Profile(name="一场")], active_profile="一场", locations="606").save(config)
    jobs = []
    monkeypatch.setattr(cli, "run_download", lambda settings, log: jobs.append(settings) or (0, 0, []))
    for args in ([], ["--start", "2024-02-18"], ["--start", "2024-02-18", "--catch-up", "3", "--again"]):
        assert cli.main(["run", "--config", str(config), *args]) == 0
    assert [(j.catch_up, j.again) for j in jobs] == [(7, False), (0, False), (3, True)]


HOLD = """
import sys, time
from tidypptsdd.downloader import site_queue
with site_queue(sys.argv[1], print):
    print("locked", flush=True)
    time.sleep(60)
"""


@pytest.fixture
def other_process():
    """Another process that is downloading from http://a/."""
    process = subprocess.Popen([sys.executable, "-c", HOLD, "http://a/"], stdout=subprocess.PIPE, text=True)
    assert process.stdout.readline().strip() == "locked"
    yield process
    process.kill()
    process.wait()
    process.stdout.close()


def test_queue_waits_for_another_process(other_process, monkeypatch):
    monkeypatch.setattr(downloader, "QUEUE_POLL_S", 0.05)
    messages = []
    with site_queue("http://b", messages.append) as turn:      # another site does not wait
        assert turn and not messages
    threading.Timer(0.5, other_process.kill).start()           # a run that is killed frees the site
    with site_queue("HTTP://A", messages.append) as turn:
        assert turn and other_process.wait(5) is not None
    assert ["排队" in m for m in messages] == [True, False]


def test_queue_can_be_stopped_and_has_an_end(other_process, monkeypatch, tmp_path):
    monkeypatch.setattr(downloader, "QUEUE_POLL_S", 0.05)
    settings, messages, stop = _settings("http://a", tmp_path), [], threading.Event()
    threading.Timer(0.3, stop.set).start()
    assert run_download(settings, messages.append, stop) == (0, 0, [])
    assert messages[-1] == "已停止。"
    monkeypatch.setattr(downloader, "QUEUE_MINUTES", 0)
    with pytest.raises(DownloadError, match="另一个下载还没有完成"):
        run_download(settings, messages.append)


def test_two_downloads_of_a_site_run_one_after_the_other(site, tmp_path):
    need_browser()
    messages, results = [], {}

    def run(locations):
        settings = _settings(site, tmp_path)
        settings.locations, settings.date_end = locations, settings.date_start
        results[locations] = run_download(settings, lambda text: messages.append((locations, text)))

    threads = [threading.Thread(target=run, args=(locations,)) for locations in ("101 102", "201-206")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {"101 102": (2, 0, []), "201-206": (6, 0, [])}, messages
    who = [name for name, text in messages if text.startswith(("登录成功", "✓"))]
    assert who in (["101 102"] * 3 + ["201-206"] * 7, ["201-206"] * 7 + ["101 102"] * 3)
    assert sum("排队" in text for _, text in messages) == 1
