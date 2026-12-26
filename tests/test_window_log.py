"""What is started in the window leaves a log file, like the scheduled tasks."""

import queue
import threading

import pytest

pytest.importorskip("tkinter")

from tidypptsdd import gui  # noqa: E402
from tidypptsdd.downloader import DownloadError  # noqa: E402


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return tmp_path / "tidypptsdd" / "logs"


def _worker(monkeypatch, download):
    app = gui.App.__new__(gui.App)
    app.messages, app.stop_event = queue.Queue(), threading.Event()
    monkeypatch.setattr(gui, "run_download", download)
    app.worker(None)
    return [app.messages.get_nowait() for _ in range(app.messages.qsize())]


def test_download_in_the_window_is_logged(folder, monkeypatch):
    shown = _worker(monkeypatch, lambda job, log, stop: log("登录成功。") or (1, 0, []))
    assert ("log", "登录成功。") in shown

    def fails(job, log, stop):
        raise DownloadError("登录失败")

    _worker(monkeypatch, fails)
    text = (folder / "窗口下载.log").read_text(encoding="utf-8")
    assert text.count("开始（tidypptsdd") == 2  # the run before stays
    assert "登录成功。" in text and "完成。有数据 1 个" in text and "错误：登录失败" in text


def test_log_does_not_grow_forever_and_never_stops_a_run(folder, monkeypatch):
    folder.mkdir(parents=True)
    (folder / "窗口下载.log").write_text("x" * 1_000_001, encoding="utf-8")
    gui.window_log("窗口下载", print)("新的")
    assert (folder / "窗口下载.log").stat().st_size < 1000 and (folder / "窗口下载.log.1").exists()
    monkeypatch.setenv("APPDATA", str(folder / "窗口下载.log"))  # a file: nothing can be written there
    shown = []
    gui.window_log("窗口下载", shown.append)("照常显示")
    assert shown == ["照常显示"]
