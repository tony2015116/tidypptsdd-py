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
