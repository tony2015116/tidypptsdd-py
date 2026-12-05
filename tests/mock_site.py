"""A tiny stand-in for the station website, with the same page structure the
downloader relies on. Run: python mock_site.py PORT

User test / secret: a site with "下载CSV数据".
User test2 / secret: a site with "下载动物CSV数据" and "下载区域CSV数据" (the 区域 one is wanted);
its files are named without a station number."""

import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MENU = """<div><div><ul><li><a>a</a></li><li><a>b</a></li><li><a>c</a></li>
<li><a id="reports" href="/reports.web">报表</a></li></ul></div></div>"""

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


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def session(self):
        cookie = self.headers.get("Cookie") or ""
        return "loc" if "session=loc" in cookie else "ok" if "session=ok" in cookie else None

    def send(self, body, ctype="text/html; charset=utf-8", extra=None, code=200):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        user = (form.get("select_username") or [""])[0]
        if user in ("test", "test2") and form.get("input_password") == ["secret"]:
            kind = "loc" if user == "test2" else "ok"
            self.send("", extra={"Set-Cookie": f"session={kind}; Path=/", "Location": "/home.web"}, code=303)
        else:
            self.send(LOGIN)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/login/LoginPage.web":
            return self.send(LOGIN)
        kind = self.session()
        if kind is None:
            return self.send("", extra={"Location": "/login/LoginPage.web"}, code=303)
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
            name = (f"location{station}_2026-12-05_report.csv" if url.path == "/csv"
                    else "LocationCsvData_2026-12-05_report.csv")
            return self.send(body, "text/csv; charset=utf-8",
                             {"Content-Disposition": f'attachment; filename="{name}"'})
        self.send("not found", code=404)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
