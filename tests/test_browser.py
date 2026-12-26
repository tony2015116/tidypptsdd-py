"""browser.py: the parts of a page that the mock site does not show."""

import os
import subprocess
import sys
import textwrap
import time
import urllib.parse

import pytest

from tidypptsdd import browser, downloader
from tidypptsdd.browser import BrowserTimeout, SiteError, open_page

from test_download import _settings, need_browser, site  # noqa: F401 - fixtures

BROWSER = os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome")
HTML = """<!doctype html><meta charset="utf-8"><body style="height:4000px">
<input id="a" value="旧的"><input id="off" disabled>
<div class="x"><button>一</button></div><div class="x"><button>二</button></div>
<button id="far" style="position:absolute;top:3000px" onclick="log('far')">远</button>
<button id="ask" onclick="log(confirm('删除？'))">问</button>
<div style="position:relative;width:90px;height:30px"><button id="under" onclick="log('under')">下面</button>
<div id="cover" style="position:absolute;inset:0;background:red"></div></div>
<button id="late" style="display:none" onclick="log('late')">晚</button>
<button id="hidden" style="display:none">藏</button><p id="log"></p>
<script>const log = t => { document.getElementById('log').textContent += t + ' '; };
const keys = []; a.onkeydown = e => keys.push(e.key + e.keyCode);
setTimeout(() => { late.style.display = 'block'; }, 300);</script>"""


@pytest.fixture
def page():
    need_browser()
    with open_page(BROWSER, headless=True) as opened:
        opened.goto("data:text/html;charset=utf-8," + urllib.parse.quote(HTML))
        yield opened


def test_fill_and_keys(page):
    field = page.locator("#a")
    field.fill("新的")
    assert field.evaluate("e => e.value") == "新的"
    field.fill("")
    field.press_sequentially("2024.02-18栋")
    field.press("Enter")
    assert field.evaluate("e => e.value") == "2024.02-18栋"
    keys = page.evaluate("() => keys")
    assert keys[0] == "Delete46" and keys[-1] == "Enter13" and {"250", ".190", "-189"} <= set(keys)


def test_locators(page):
    buttons = page.locator(".x").locator("button")
    assert buttons.count() == 2 and buttons.nth(1).evaluate("e => e.textContent") == "二"
    either = page.locator("#nothing").or_(page.locator("xpath=//div[@class='x']/button"))
    assert either.count() == 2 and either.first.evaluate("e => e.textContent") == "一"
    with pytest.raises(LookupError):  # never guess which one is meant
        buttons.click()
    assert page.locator("#a").is_visible() and not page.locator("#hidden").is_visible()


def test_clicks(page):
    page.locator("#far").click()
    page.locator("#late").click()
    with pytest.raises(BrowserTimeout, match="挡住"):
        page.locator("#under").click(timeout=300)
    page.evaluate("() => { document.getElementById('cover').remove(); }")
    page.locator("#under").click()
    assert page.evaluate("() => document.getElementById('log').textContent") == "far late under "


def test_confirm_box(page):
    page.locator("#ask").click()  # nobody answers yes unless asked to
    page.accept_dialogs()
    page.locator("#ask").click()
    assert page.evaluate("() => document.getElementById('log').textContent") == "false true "


def test_errors_are_said(page):
    with pytest.raises(BrowserTimeout, match="没有出现"):
        page.locator("#nothing").wait_for(state="visible", timeout=100)
    with pytest.raises(browser.BrowserError, match="oops"):
        page.evaluate("() => { throw new Error('oops'); }")
    with pytest.raises(SiteError):
        page.goto("http://127.0.0.1:9/")


def test_nothing_is_left_behind(tmp_path, monkeypatch):
    need_browser()
    monkeypatch.setattr(browser.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(ZeroDivisionError):
        with open_page(BROWSER, headless=True):
            assert list(tmp_path.iterdir())
            1 / 0
    assert not list(tmp_path.iterdir())


def test_browser_closes_when_the_program_is_killed():
    need_browser()
    code = textwrap.dedent(f"""
        import time
        from tidypptsdd import browser
        start = browser._start
        def started(command):
            result = start(command)
            print(result[0].pid, flush=True)
            return result
        browser._start = started
        with browser.open_page({BROWSER!r}, headless=True):
            print("open", flush=True)
            time.sleep(60)
    """)
    program = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    pid = int(program.stdout.readline())
    assert program.stdout.readline().strip() == "open"
    assert _runs(pid)
    program.kill()
    program.wait()
    for _ in range(100):
        if not _runs(pid):
            return
        time.sleep(0.1)
    raise AssertionError("the browser is still running")


def _runs(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in out
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


def test_a_browser_that_does_not_start_is_said(site, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(browser, "find_browser", lambda name: sys.executable)  # not a browser
    with pytest.raises(downloader.DownloadError, match="无法启动"):
        downloader.run_download(_settings(site, tmp_path), print)


def test_nothing_else_is_needed():
    """Only the standard library: no driver, no Node."""
    code = ("import sys\n"
            "import tidypptsdd.downloader, tidypptsdd.alerts, tidypptsdd.schedule, tidypptsdd.cli\n"
            "other = {n.split('.')[0] for n in sys.modules} - set(sys.stdlib_module_names) - {'tidypptsdd', '__main__'}\n"
            "assert 'playwright' not in other, other\n")
    subprocess.run([sys.executable, "-c", code], check=True)
