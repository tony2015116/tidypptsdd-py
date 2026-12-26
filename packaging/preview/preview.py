"""Screenshots of the window with sample data, for previews (run on Windows: python preview.py main|sched|groups)."""
import json, os, subprocess, sys
from pathlib import Path
os.environ["APPDATA"] = os.path.abspath("preview-appdata")
cfg = Path("preview-appdata/tidypptsdd/config.json"); cfg.parent.mkdir(parents=True, exist_ok=True)
cfg.write_text(json.dumps({
  "profiles": [{"name": "一场", "url": "http://192.168.1.10", "username": "admin"},
               {"name": "二场", "url": "http://192.168.2.20", "username": "test2"}],
  "active_profile": "一场",
  "groups": {"batch1": "101,102,103 210-205", "batch2": "301-306", "育肥舍": "batch1 batch2"},
  "locations": "batch1 606", "download_path": "D:/测定站数据", "browser": "edge",
  "schedules": [
    {"name": "batch1", "time": "07:30", "profile": "一场", "locations": "batch1", "download_path": "D:/测定站数据/一场", "browser": "edge"},
    {"name": "batch2", "time": "07:45", "profile": "一场", "locations": "batch2 606", "download_path": "D:/测定站数据/一场", "browser": "edge"},
    {"name": "二场-全部", "time": "08:00", "profile": "二场", "locations": "501-520", "download_path": "D:/测定站数据/二场", "browser": "chrome"}]},
  ensure_ascii=False), encoding="utf-8")
from tidypptsdd import gui
mode = sys.argv[1]
STATUS = {"batch1": {"next": "2026-12-06 07:30", "last": "2026-12-05 07:30", "result_text": "成功"},
          "batch2": {"next": "2026-12-06 07:45", "last": "2026-12-05 07:45", "result_text": "部分失败"},
          "二场-全部": {"next": "2026-12-06 08:00", "last": "", "result_text": "还没运行过"}}
def ready(app):
    app.v["password"].set("password1"); app.remember.set(True)
    lines = ["保存到 D:\\测定站数据", "共 10 台测定站 × 1 天 = 10 个文件。", "正在用 Edge 登录 http://192.168.1.10/login/LoginPage.web ...", "登录成功。",
             "✓ 测定站 101，2026-12-04：有数据 → NonEmptyCSVs\\101\\location101_2026-12-04data_2026-12-05download.csv",
             "✓ 测定站 102，2026-12-04：有数据 → NonEmptyCSVs\\102\\location102_2026-12-04data_2026-12-05download.csv",
             "○ 测定站 103，2026-12-04：无数据 → EmptyCSVs\\103\\location103_2026-12-04data_2026-12-05download.csv",
             "✓ 测定站 205，2026-12-04：有数据 → NonEmptyCSVs\\205\\location205_2026-12-04data_2026-12-05download.csv",
             "✗ 测定站 206，2026-12-04 失败：Timeout 20000ms exceeded.",
             "✓ 测定站 207，2026-12-04：有数据 → NonEmptyCSVs\\207\\location207_2026-12-04data_2026-12-05download.csv"]
    app.total = 10; app.progress.configure(maximum=10)
    for l in lines: app.append(l)
    app.start_button.configure(state="disabled"); app.stop_button.configure(state="normal")
    app.schedule_button.configure(state="normal")
    target = app.root
    if mode == "groups":
        d = app.manage_groups(); d.select("batch1"); target = d.win
    if mode == "sched":
        d = app.manage_schedules(); d.reload(STATUS); d.tree.selection_set("batch2"); d.show(); target = d.win
    def shot():
        app.root.update()
        target.lift(); target.attributes("-topmost", True); target.update()
        x, y = target.winfo_rootx(), target.winfo_rooty()
        w, h = target.winfo_width(), target.winfo_height()
        ps = ("Add-Type -AssemblyName System.Drawing; Add-Type -AssemblyName System.Windows.Forms; "
              f"$b = New-Object System.Drawing.Bitmap {w}, {h}; $g = [System.Drawing.Graphics]::FromImage($b); "
              f"$g.CopyFromScreen({x}, {y}, 0, 0, $b.Size); $b.Save('preview-{mode}.png')")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps])
        app.root.destroy()
    app.root.after(1500, shot)
gui.run_gui(on_ready=ready)
