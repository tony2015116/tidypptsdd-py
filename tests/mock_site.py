"""A tiny stand-in for the station website, with the same page structure the
downloader relies on. Run: python mock_site.py PORT

User test / secret: a site with "下载CSV数据".
User test2 / secret: a site with "下载动物CSV数据" and "下载区域CSV数据" (the 区域 one is wanted);
its files are named without a station number.
User test3 / secret: like test, but its 系统关注 page is Velos 2024's: headers translated at run
time (known by their column ids), 删除系统警报 disabled until every alert is 确认ed, and a confirm box."""

import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MENU = """<div><div><ul><li><a>a</a></li><li><a>b</a></li><li><a>c</a></li>
<li><a id="reports" href="/reports.web">报表</a></li><li><a href="#">设置</a></li>
<li><a href="/system/OverviewPage.web">维护</a></li></ul></div></div>"""

LOGIN = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<form id="frmLogin" method="post" action="/login/LoginPage.web">
<div>登录</div><div><input name="select_username"></div><div><input type="password" name="input_password"></div>
<button id="login_button" type="submit">登录</button></form></body></html>"""

HOME = f"""<!doctype html><html><head><meta charset="utf-8"></head><body>{MENU}<p>首页</p></body></html>"""

REPORTS = f"""<!doctype html><html><head><meta charset="utf-8"></head><body>{MENU}
<div id="reports_page"><div>报表</div><div><div><div>x</div><div>y</div><div><ol class="list-unstyled">
<li><a href="/pigperformancetesting/reports/Other.web">其他报表</a></li>
<li><a href="/pigperformancetesting/reports/Another.web">另一个</a></li>
<li><a href="/pigperformancetesting/reports/DownloadCsvDataReport.web">下载CSV数据</a></li>
</ol></div></div></div></div></body></html>"""

REPORTS_LOCATION = f"""<!doctype html><html><head><meta charset="utf-8"></head><body>{MENU}
<div id="reports_page"><div>报表</div><div><div><div>x</div><div>y</div><div>
<div class="hyperlink_item"><span class="header">种猪性能测定</span><ol class="list-unstyled">
<li><a href="/pigperformancetesting/reports/DownloadCsvDataReport.web">下载动物CSV数据</a></li>
<li><a href="/pigperformancetesting/reports/DownloadLocationCsvDataReport.web">下载区域CSV数据</a></li>
<li><a href="/pigperformancetesting/reports/Animals.web">动物数据</a></li>
</ol></div></div></div></div></div></body></html>"""

REPORT = f"""<!doctype html><html><head><meta charset="utf-8"></head><body>{MENU}
<div id="criteria"><report-selection-range><div><div><div>
<div><input id="loc_start"></div><div><input id="loc_end"></div>
</div></div></div></report-selection-range></div>
<div id="datetimepicker0"><input id="d0"></div><div id="datetimepicker1"><input id="d1"></div>
<div id="{{button_id}}"><div></div><div></div><div></div><div><button id="go">下载</button></div></div>
<script>
document.getElementById('loc_start').addEventListener('keydown', e => {{
  if (e.key === 'Enter') document.getElementById('loc_end').value = e.target.value; }});
document.getElementById('go').onclick = () => {{
  const q = new URLSearchParams({{s: loc_start.value, e: loc_end.value, d0: d0.value, d1: d1.value}});
  location.href = '{{target}}?' + q; }};
</script></body></html>"""


MAINTENANCE = f"""<!doctype html><html><head><meta charset="utf-8"></head><body>{MENU}
<div><ol><li><a href="/system/EventsPage.web">事件</a></li><li><a href="/system/AlarmPage.web">系统关注</a></li></ol></div>
</body></html>"""

# Like Velos 2020's /system/AlarmPage.web: the table fills in after the page loads, 4 rows a
# page with page numbers; 删除系统警报 (no confirm box) moves all alerts to 历史, except the
# ones that cannot be deleted; a second, hidden 删除系统警报 belongs to the 历史 tab.
ALERT_PAGE = """<!doctype html><html><head><meta charset="utf-8"></head><body>{menu}
<div id="system-alarm-page"><ul class="nav nav-tabs">
<li><a class="nav-link active" id="active-tab" href="#active">有效</a></li>
<li><a class="nav-link" id="history-tab" href="#history">历史</a></li></ul>
<div id="active"><table><thead><tr><th class="checkbox-column"><input type="checkbox"></th>
<th>VPU(Velos系统处理器)</th><th>日期</th><th></th><th>名字</th><th>系统提示</th><th>已确认</th></tr></thead>
<tbody id="rows"></tbody></table><ul class="pagination" id="pages"></ul></div>
<div id="history" style="display:none"><table><thead><tr><th>VPU</th><th>日期</th><th>名字</th><th>系统提示</th></tr></thead></table></div>
<div class="content-footer">
<a class="btn" data-bind="enable: canRemoveAlarms(), click: removeAlarms, visible: selectedTab() == 0" href="#" id="del">删除系统警报</a>
<a class="btn" data-bind="enable: hasEditPermissions(), click: removeHistory, visible: selectedTab() == 1" href="#" id="delhist" style="display:none">删除系统警报</a>
</div></div>
<script>
const alarms = {alarms};
const show = n => {{
  rows.innerHTML = alarms.slice((n - 1) * 4, n * 4).map(a => `<tr><td><input type="checkbox"></td><td>${{a[1]}}</td>
    <td>${{a[2]}}</td><td><i class="fa fa-exclamation-circle"></i></td><td>${{a[3]}}</td><td><span>${{a[4]}}</span></td>
    <td><span class="fa fa-check" style="${{a[5] ? '' : 'display:none'}}">✓</span></td></tr>`).join('');
  const total = Math.ceil(alarms.length / 4);
  pages.innerHTML = total > 1 ? [...Array(total).keys()].map(i => `<li><a href="#" onclick="show(${{i + 1}});return false">${{i + 1}}</a></li>`).join('') : '';
}};
// Knockout's enable binding on an <a>: while the alerts load the button is disabled with
// element.disabled = true; enabling it only removes the attribute, so a.disabled stays true.
del.disabled = true;
setTimeout(() => {{ show(1); del.removeAttribute('disabled'); }}, 700);
del.onclick = () => {{ fetch('/system/delete').then(() => 0); return false; }};
delhist.onclick = () => {{ fetch('/system/delete-history'); return false; }};
</script></body></html>"""

# Velos 2024: same page, but the header texts come from translations, 删除系统警报 is disabled
# until every alert is confirmed (多项操作 > 确认 of the ticked ones), and it asks first.
ALERT_PAGE_2024 = """<!doctype html><html><head><meta charset="utf-8"></head><body>{menu}
<div id="system-alarm-page"><ul class="nav nav-tabs">
<li><a class="nav-link active" id="active-tab" href="#active">有效</a></li>
<li><a class="nav-link" id="history-tab" href="#history">历史</a></li></ul>
<div id="active"><div class="dropdown"><button class="btn dropdown-toggle" id="actions">操作</button>
<div class="dropdown-menu" id="menu" style="display:none"><a class="dropdown-item" href="#">全选</a>
<a class="dropdown-item" href="#" data-bind="enable: $root.hasEditPermissions(), click: $root.confirmAlarms" id="conf">确认</a></div></div>
<table><thead><tr><th data-bind="column: {{id: 'checkbox'}}"><input type="checkbox" id="all"></th>
<th data-bind="column: {{id: 'vpu', sortAttribute: 'vpu'}}">VPU</th><th data-bind="column: {{id: 'time'}}">时间</th>
<th data-bind="column: {{id: 'exclamation'}}"></th><th data-bind="column: {{id: 'bc'}}">位置</th>
<th data-bind="column: {{id: 'alarm'}}">警报</th><th data-bind="column: {{id: 'confirmed'}}">确认</th></tr></thead>
<tbody id="rows"></tbody></table></div>
<div class="modal" id="ask" style="display:none"><p>删除全部系统警报？</p><button id="yes">确定</button><button>取消</button></div>
<div class="content-footer">
<a class="btn" data-bind="enable: canRemoveAlarms(), click: removeAlarms, visible: selectedTab() == 0" href="#" id="del">删除系统警报</a>
<a class="btn" data-bind="click: removeHistory, visible: selectedTab() == 1" href="#" id="delhist" style="display:none">删除系统警报</a>
</div></div>
<script>
const alarms = {alarms};
setTimeout(() => {{
  rows.innerHTML = alarms.map(a => `<tr><td><input type="checkbox" value="${{a[0]}}" ${{a[5] ? 'disabled' : ''}}></td>
    <td data-bind="columnId: 'vpu'">${{a[1]}}</td><td>${{a[2]}}</td><td></td><td>${{a[3]}}</td><td>${{a[4]}}</td>
    <td><span class="fa fa-check" style="${{a[5] ? '' : 'display:none'}}"></span></td></tr>`).join('');
  if (alarms.some(a => !a[5])) del.setAttribute('disabled', 'disabled');
}}, 700);
// A stand-in for knockout: the page's view model says whether 删除系统警报 can be used.
window.ko = {{ dataFor: () => ({{ canRemoveAlarms: () => alarms.length > 0 && alarms.every(a => a[5]) }}) }};
del.disabled = true;
all.onchange = () => document.querySelectorAll('tbody input:not([disabled])').forEach(b => b.checked = all.checked);
actions.onclick = () => {{ menu.style.display = 'block'; }};
conf.onclick = () => {{
  const ids = [...document.querySelectorAll('tbody input:checked')].map(b => b.value).join(',');
  fetch('/system/confirm?ids=' + ids).then(() => location.reload()); return false; }};
del.onclick = () => {{
  if (del.hasAttribute('disabled')) return false;
  ask.style.display = 'block';
  yes.onclick = () => fetch('/system/delete').then(() => {{ ask.style.display = 'none'; }});
  return false; }};
delhist.onclick = () => {{ fetch('/system/delete-history'); return false; }};
</script></body></html>"""

ALERTS = []
CUT_OFF = set()  # days of station 778 already sent once, cut off


def reset_alerts():
    ALERTS[:] = [
        (1, "vpu2-7", "2026.12.16 20:16", "6栋测定站02", "性能测定站[1]: 初始化期间没有稳定的重量"),
        (2, "vpu2-7", "2026.12.16 20:11", "6栋测定站06", "输出[1]: 低电流"),
        (3, "vpu2-3", "2026.12.16 20:11", "4栋测定站07", "输出[1]: 低电流"),
        (4, "vpu2-1", "2026.12.16 20:11", "3栋测定站07", "输出[1]: 低电流"),
        (5, "vpu2-1", "2026.12.16 18:41", "3栋测定站05", "天线输入端口[0]: 天线断开或调整错误"),
        (6, "vpu2-1", "2026.12.12 16:05", "Vpu", "数据总线[1]: 第1条主线输出电压过低", False, True),
    ]
    ALERTS[:5] = [a + (i == 0, False) for i, a in enumerate(ALERTS[:5])]  # (…, confirmed, cannot be deleted)


reset_alerts()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def session(self):
        cookie = self.headers.get("Cookie") or ""
        for kind in ("loc", "v24", "ok"):
            if f"session={kind}" in cookie:
                return kind
        return None

    def send(self, body, ctype="text/html; charset=utf-8", extra=None, code=200):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def alarm_page(self):
        import json

        return ALERT_PAGE.format(menu=MENU, alarms=json.dumps(ALERTS, ensure_ascii=False))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        user = (form.get("select_username") or [""])[0]
        if user in ("test", "test2", "test3") and form.get("input_password") == ["secret"]:
            kind = {"test2": "loc", "test3": "v24"}.get(user, "ok")
            self.send("", extra={"Set-Cookie": f"session={kind}; Path=/", "Location": "/home.web"}, code=303)
        else:
            self.send(LOGIN)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/login/LoginPage.web":
            return self.send(LOGIN)
        if url.path == "/maintenance/reset":  # for the tests
            reset_alerts()
            return self.send("ok")
        kind = self.session()
        if kind is None:
            return self.send("", extra={"Location": "/login/LoginPage.web"}, code=303)
        if url.path == "/system/OverviewPage.web":
            return self.send(MAINTENANCE if kind == "ok" else MAINTENANCE.replace("AlarmPage", "AlarmPage2"))
        if url.path == "/system/AlarmPage.web" and kind == "ok":  # test2's site: only through the menu
            return self.send(self.alarm_page())
        if url.path == "/system/AlarmPage.web" and kind == "v24":
            return self.send(ALERT_PAGE_2024.format(menu=MENU, alarms=__import__("json").dumps(ALERTS, ensure_ascii=False)))
        if url.path == "/system/confirm":
            ids = set(urllib.parse.parse_qs(url.query).get("ids", [""])[0].split(","))
            ALERTS[:] = [a[:5] + (True,) + a[6:] if str(a[0]) in ids else a for a in ALERTS]
            return self.send("ok")
        if url.path == "/system/AlarmPage2.web":
            return self.send(self.alarm_page())
        if url.path == "/system/delete":
            ALERTS[:] = [a for a in ALERTS if a[6]]
            return self.send("ok")
        if url.path == "/system/delete-history":
            ALERTS.clear()  # must never be called
            ALERTS.append((0, "x", "2000.01.01 00:00", "历史被删除", "错误：点了历史的删除按钮", False, True))
            return self.send("ok")
        if url.path == "/home.web":
            return self.send(HOME)
        if url.path == "/reports.web":
            return self.send(REPORTS_LOCATION if kind == "loc" else REPORTS)
        if url.path == "/pigperformancetesting/reports/DownloadCsvDataReport.web":
            target = "/animal-csv" if kind == "loc" else "/csv"
            return self.send(REPORT.replace("{button_id}", "reports_download_csv_data").replace("{target}", target))
        if url.path == "/pigperformancetesting/reports/DownloadLocationCsvDataReport.web" and kind == "loc":
            return self.send(REPORT.replace("{button_id}", "reports_download_location_csv_data")
                             .replace("{target}", "/location-csv"))
        if url.path == "/animal-csv":
            return self.send("animal,report\n1,2\n", "text/csv; charset=utf-8",
                             {"Content-Disposition": 'attachment; filename="animal_report.csv"'})
        if url.path in ("/csv", "/location-csv"):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query, keep_blank_values=True).items()}
            station, day = q.get("s", ""), q.get("d0", "").replace(".", "-")
            if q.get("e") != station or q.get("d1") != q.get("d0"):
                return self.send("bad request", code=400)
            body = "﻿visit,location,date,feed\n"
            if station != "999":  # station 999 has no data
                body += f"1,{station},{day},1.5\n2,{station},{day},0.8\n"
            if station == "778" and day not in CUT_OFF:  # the first download of a day is cut off
                CUT_OFF.add(day)
                body = body.rsplit(",", 2)[0]
            if station == "779":  # always an error page
                body = "<html>error</html>"
            name = (f"location{station}_2026-12-05_report.csv" if url.path == "/csv"
                    else "LocationCsvData_2026-12-05_report.csv")
            return self.send(body, "text/csv; charset=utf-8",
                             {"Content-Disposition": f'attachment; filename="{name}"'})
        self.send("not found", code=404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
