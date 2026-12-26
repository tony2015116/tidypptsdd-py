"""暂停 / 恢复 of scheduled tasks (the real Task Scheduler is tried in build-exe.yml)."""

import datetime as dt
import os
import time

import pytest

from tidypptsdd import schedule
from tidypptsdd.config import Config, Profile


def test_paused_task_is_registered_disabled():
    settings = lambda xml: xml.split("<Settings>")[1]  # noqa: E731 - the trigger has its own <Enabled>
    assert "<Enabled>true</Enabled>" in settings(schedule.task_xml("07:30", ["x"]))
    for minutes in (None, 10):
        assert "<Enabled>false</Enabled>" in settings(schedule.task_xml("07:30", ["x"], minutes, enabled=False))


@pytest.fixture
def window(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from tidypptsdd import gui

    monkeypatch.setenv("APPDATA", str(tmp_path))
    calls = []
    monkeypatch.setattr(schedule, "set_enabled", lambda name, enabled: calls.append((name, enabled)))
    monkeypatch.setattr(schedule, "schedule_daily", lambda name, *a, enabled=True, **k: calls.append(("save", enabled)))
    monkeypatch.setattr(schedule, "schedule_every", lambda name, *a, enabled=True, **k: calls.append(("save", enabled)))
    monkeypatch.setattr(schedule, "task_status", lambda: {})
    monkeypatch.setattr(Profile, "remembers_password", property(lambda self: True))
    for tries_left in (2, 1, 0):  # Tcl now and then does not find its files on the Windows test machines
        try:
            root = tk.Tk()
            break
        except tk.TclError:
            if os.name != "nt":
                pytest.skip("no display")
            if not tries_left:
                raise
            time.sleep(1)
    gui.App.base_font, gui.App.mono_font = gui.apply_style(root)
    config = Config(profiles=[Profile(name="一场", url="http://a", username="a")], active_profile="一场",
                    schedules=[{"name": "早", "time": "07:30", "profile": "一场", "locations": "101",
                                "download_path": str(tmp_path), "browser": "edge"}],
                    alert_schedules=[{"name": "系统关注-一场", "minutes": 10, "profile": "一场", "browser": "edge"}])
    yield gui.App(root, config), calls
    root.destroy()


def test_pause_edit_and_resume_a_download(window):
    app, calls = window
    d = app.manage_schedules()
    d.show()
    d.pause()
    d.show()
    assert Config.load().schedule("早")["paused"] == dt.date.today().isoformat()
    assert d.tree.set("早", "next") == "已暂停" and d.pause_button.cget("text") == "恢复"
    assert str(d.run_button.cget("state")) == "disabled"
    assert "补最近 7 天" in d.paused.get()
    assert app.v["schedule_count"].get() == "已设置 1 个（1 个暂停）"
    d.v["time"].set("08:00")
    d.save()
    saved = Config.load().schedule("早")
    assert saved["time"] == "08:00" and saved["paused"]
    d.show()
    d.pause()
    d.show()
    assert "paused" not in Config.load().schedule("早")
    assert d.pause_button.cget("text") == "暂停" and str(d.run_button.cget("state")) == "normal"
    assert calls == [("早", False), ("save", False), ("早", True)]


def test_long_pause_says_what_is_not_caught_up(window):
    app, _ = window
    d = app.manage_schedules()
    paused = lambda days: {"paused": (dt.date.today() - dt.timedelta(days=days)).isoformat()}  # noqa: E731
    assert "手动下载" not in d.paused_text(paused(6))
    assert "已暂停 7 天" in d.paused_text(paused(7)) and "手动下载" in d.paused_text(paused(7))


def test_a_refused_pause_changes_nothing(window, monkeypatch):
    from tkinter import messagebox

    app, _ = window

    def refuse(name, enabled):
        raise RuntimeError("无法暂停")

    shown = []
    monkeypatch.setattr(schedule, "set_enabled", refuse)
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **k: shown.append(a[1]))
    d = app.manage_schedules()
    d.show()
    d.pause()
    assert shown == ["无法暂停"] and "paused" not in app.config.schedule("早")


def test_pause_the_alerts_task(window):
    app, calls = window
    d = app.alerts.manage_tasks()
    d.show()
    d.pause()
    d.show()
    assert d.tree.set("系统关注-一场", "下次运行") == "已暂停" and d.pause_button.cget("text") == "恢复"
    assert "已暂停" in app.alerts.task_text.get()
    d.save()
    assert Config.load().alert_schedules[0]["paused"]
    app.alerts.schedule_on()                       # 开启定时 also resumes it
    assert "paused" not in Config.load().alert_schedules[0]
    assert calls == [("系统关注-一场", False), ("save", False), ("save", True)]
