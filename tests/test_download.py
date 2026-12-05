"""Unit tests, and an end-to-end run against tests/mock_site.py with a real browser.

The end-to-end test uses the browser named by TIDYPPTSDD_TEST_BROWSER (chrome or edge,
default chrome) and is skipped when that browser is not installed."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tidypptsdd.downloader import (
    DownloadError,
    Settings,
    date_range,
    parse_locations,
    report_is_empty,
    run_download,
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


def _run(settings):
    try:
        return run_download(settings, print)
    except DownloadError as error:
        if "无法启动" in str(error):
            pytest.skip(f"{settings.browser} is not installed")
        raise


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
    assert not (tmp_path / ".nedap-staging").exists()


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
    try:
        result = run_download(settings, messages.append)
    except DownloadError as error:
        if "无法启动" in str(error):
            pytest.skip(f"{settings.browser} is not installed")
        raise
    assert result == (1, 1, []), messages
    assert "报表菜单：下载区域CSV数据" in messages
    saved = tmp_path / "NonEmptyCSVs/606/location606_2024-02-18data_2026-12-05download.csv"
    assert "visit,location" in saved.read_text(encoding="utf-8-sig")
