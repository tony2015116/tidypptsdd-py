"""Daily scheduled download through the Windows Task Scheduler (like download_csv_schedule() in R)."""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_NAME = "tidypptsdd_download"


def exe_command(extra: list[str]) -> list[str]:
    """The command a scheduled task runs: the exe itself, or pythonw -m tidypptsdd."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return [str(windowless if windowless.exists() else python), "-m", "tidypptsdd", *extra]


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def task_xml(time: str, command: list[str]) -> str:
    """Daily, also on battery, catch up a missed run, at most 2 hours, for the current user."""
    start = dt.date.today().isoformat() + f"T{time}:00"
    user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    arguments = subprocess.list2cmdline(command[1:])
    workdir = str(Path(command[0]).parent)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>tidypptsdd: daily download of the station CSVs</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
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
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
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


def schedule_daily(time: str, run_args: list[str] | None = None, days_ago: int = 1,
                   taskname: str = TASK_NAME) -> list[str]:
    """Register a daily task that downloads the data of `days_ago` days before. Returns the command."""
    if os.name != "nt":
        raise RuntimeError("定时下载只支持 Windows。")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError("定时时间格式应为 HH:MM，例如 07:30。")
    command = exe_command(["run", "--days-ago", str(days_ago), *(run_args or [])])
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "task.xml"
        xml.write_text(task_xml(time, command), encoding="utf-16")
        result = _schtasks(["/Create", "/F", "/TN", taskname, "/XML", str(xml)])
    if result.returncode != 0:
        raise RuntimeError(f"无法创建定时任务：{(result.stderr or result.stdout).strip()}")
    return command


def unschedule(taskname: str = TASK_NAME) -> bool:
    """Remove the task. Returns False when there was none."""
    if os.name != "nt":
        return False
    return _schtasks(["/Delete", "/F", "/TN", taskname]).returncode == 0
