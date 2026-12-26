"""Daily scheduled download through the Windows Task Scheduler (like download_csv_schedule() in R)."""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_FOLDER = "tidypptsdd"            # tasks live in this Task Scheduler folder
LEGACY_TASK = "tidypptsdd_download"   # the single task of version 0.1 / 0.2


def task_name(name: str) -> str:
    return f"\\{TASK_FOLDER}\\{name}"


def check_schedule_name(name: str) -> str:
    name = name.strip()
    if not name or re.search(r'[\\/:*?"<>|]', name):
        raise ValueError('定时任务名不能为空，也不能含 \\ / : * ? " < > |。')
    return name


def exe_command(extra: list[str]) -> list[str]:
    """The command a scheduled task runs: the exe itself, or pythonw -m tidypptsdd."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return [str(windowless if windowless.exists() else python), "-m", "tidypptsdd", *extra]


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def task_xml(time: str, command: list[str], every_minutes: int | None = None, enabled: bool = True) -> str:
    """Daily (or every N minutes), also on battery, catch up a missed run, for the current user.
    A daily run may take 2 hours; a run every N minutes is stopped after N minutes.
    enabled=False: a paused task, which does not start until set_enabled()."""
    start = dt.date.today().isoformat() + f"T{time}:00"
    if every_minutes:
        trigger = f"""<TimeTrigger>
      <Repetition><Interval>PT{every_minutes}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>"""
        description = f"tidypptsdd: delete the system alerts every {every_minutes} minutes"
        limit = f"PT{max(every_minutes, 5)}M"
    else:
        trigger = f"""<CalendarTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>"""
        description = "tidypptsdd: daily download of the station CSVs"
        limit = "PT2H"
    user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    arguments = subprocess.list2cmdline(command[1:])
    workdir = str(Path(command[0]).parent)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{description}</Description></RegistrationInfo>
  <Triggers>
    {trigger}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{_xml(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>{str(enabled).lower()}</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_xml(command[0])}</Command>
      <Arguments>{_xml(arguments)}</Arguments>
      <WorkingDirectory>{_xml(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def schedule_daily(name: str, time: str, run_args: list[str] | None = None, days_ago: int = 1,
                   enabled: bool = True) -> list[str]:
    """Register a daily task that downloads the data of `days_ago` days before. Returns the command."""
    if os.name != "nt":
        raise RuntimeError("定时下载只支持 Windows。")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError("定时时间格式应为 HH:MM，例如 07:30。")
    name = check_schedule_name(name)
    command = exe_command(["run", "--days-ago", str(days_ago), "--log", name, *(run_args or [])])
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "task.xml"
        xml.write_text(task_xml(time, command, enabled=enabled), encoding="utf-16")
        result = _schtasks(["/Create", "/F", "/TN", task_name(name), "/XML", str(xml)])
    if result.returncode != 0:
        raise RuntimeError(f"无法创建定时任务：{(result.stderr or result.stdout).strip()}")
    return command


def schedule_every(name: str, minutes: int, run_args: list[str], enabled: bool = True) -> list[str]:
    """Register a task that runs `tidypptsdd alerts ...` every `minutes` minutes, starting now."""
    if os.name != "nt":
        raise RuntimeError("定时任务只支持 Windows。")
    if not 1 <= int(minutes) <= 1440:
        raise ValueError("间隔应为 1 到 1440 分钟。")
    name = check_schedule_name(name)
    command = exe_command(["alerts", "--log", name, *run_args])
    start = (dt.datetime.now() + dt.timedelta(minutes=1)).strftime("%H:%M")
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "task.xml"
        xml.write_text(task_xml(start, command, every_minutes=int(minutes), enabled=enabled), encoding="utf-16")
        result = _schtasks(["/Create", "/F", "/TN", task_name(name), "/XML", str(xml)])
    if result.returncode != 0:
        raise RuntimeError(f"无法创建定时任务：{(result.stderr or result.stdout).strip()}")
    return command


def unschedule(name: str) -> bool:
    """Remove a task (a name, or the legacy task). Returns False when there was none."""
    if os.name != "nt":
        return False
    target = LEGACY_TASK if name == LEGACY_TASK else task_name(name)
    return _schtasks(["/Delete", "/F", "/TN", target]).returncode == 0


def set_enabled(name: str, enabled: bool) -> None:
    """Pause a task (it stays, but does not start) or resume it. A run going on is not stopped."""
    if os.name != "nt":
        raise RuntimeError("定时任务只支持 Windows。")
    result = _schtasks(["/Change", "/TN", task_name(name), "/ENABLE" if enabled else "/DISABLE"])
    if result.returncode != 0:
        raise RuntimeError(f"无法{'恢复' if enabled else '暂停'}定时任务：{(result.stderr or result.stdout).strip()}")


def run_now(name: str) -> None:
    if os.name != "nt":
        raise RuntimeError("定时下载只支持 Windows。")
    result = _schtasks(["/Run", "/TN", task_name(name)])
    if result.returncode != 0:
        raise RuntimeError(f"无法运行定时任务：{(result.stderr or result.stdout).strip()}")


RESULTS = {0: "成功", 1: "部分失败", 2: "失败", 267011: "还没运行过", 267009: "正在运行"}


def task_status() -> dict[str, dict]:
    """Windows' view of our tasks: {name: {state, next, last, result}}. Empty off Windows."""
    if os.name != "nt":
        return {}
    script = (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
        "$t = @(Get-ScheduledTask -TaskPath '\\" + TASK_FOLDER + "\\' -ErrorAction SilentlyContinue) + "
        "@(Get-ScheduledTask -TaskName '" + LEGACY_TASK + "' -ErrorAction SilentlyContinue); "
        "$t | Where-Object { $_ } | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
        "[pscustomobject]@{ name = $_.TaskName; legacy = ($_.TaskPath -eq '\\'); state = [string]$_.State; "
        "next = $(if ($i.NextRunTime) { $i.NextRunTime.ToString('yyyy-MM-dd HH:mm') } else { '' }); "
        "last = $(if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime.ToString('yyyy-MM-dd HH:mm') } else { '' }); "
        "result = [int64]$i.LastTaskResult } } | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return {}
    import json

    text = out.stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        rows = json.loads(text)
    except ValueError:
        return {}
    rows = rows if isinstance(rows, list) else [rows]
    status = {}
    for row in rows:
        row["result_text"] = RESULTS.get(row.get("result"), f"错误代码 {row.get('result')}")
        status[row["name"]] = row
    return status
