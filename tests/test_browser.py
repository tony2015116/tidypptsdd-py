"""browser.py: the parts of a page that the mock site does not show, and going back to Playwright."""

import os
import subprocess
import sys
import textwrap
import time
import urllib.parse

import pytest

from tidypptsdd import browser, downloader
from tidypptsdd.browser import BrowserStartError, BrowserTimeout, SiteError, open_page

from test_download import _settings, need_browser, site  # noqa: F401 - fixtures

BROWSER = os.environ.get("TIDYPPTSDD_TEST_BROWSER", "chrome")
HTML = """<!doctype html><meta charset="utf-8"><body style="height:4000px">
<input id="a" value="旧的"><input id="off" disabled>
<div class="x"><button>一</button></div><div class="x"><button>二</button></div>
<button id="far" style="position:absolute;top:3000px" onclick="log('far')">远</button>
<button id="ask" onclick="log(confirm('删除？'))">问</button>
<div style="position:relative;width:90px;height:30px"><button id="under" onclick="log('under')">下面</button>
<div id="cover" style="position:absolute;inset:0;background:red"></div></div>
<button id="late" style="display:none" onclick="log('late')">晚</button><p id="log"></p>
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
    assert not page.locator("#late").is_visible() or page.locator("#log").is_visible()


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


def test_goes_back_to_playwright(site, tmp_path, monkeypatch):  # noqa: F811
    need_browser()
    pytest.importorskip("playwright")
    monkeypatch.delenv(browser.ENGINE_VARIABLE, raising=False)

    def broken(*args):
        raise BrowserStartError("坏了")

    monkeypatch.setattr(browser, "_open_builtin", browser.contextmanager(lambda *a: (broken(), (yield))))
    messages = []
    assert downloader.run_download(_settings(site, tmp_path / "a"), messages.append) == (2, 2, [])
    assert "没能启动" in " ".join(messages) and "换用旧的" in " ".join(messages)


def test_goes_back_when_nothing_is_downloaded(site, tmp_path, monkeypatch):  # noqa: F811
    need_browser()
    pytest.importorskip("playwright")
    monkeypatch.delenv(browser.ENGINE_VARIABLE, raising=False)
    once = downloader.download_one

    def only_with_playwright(page, *args):
        if isinstance(page, browser.Page):
            raise RuntimeError("这种方式不行")
        return once(page, *args)

    monkeypatch.setattr(downloader, "download_one", only_with_playwright)
    messages = []
    assert downloader.run_download(_settings(site, tmp_path / "a"), messages.append) == (2, 2, [])
    assert not [m for m in messages if m.startswith("✗")]


def test_playwright_is_not_needed(site, tmp_path):  # noqa: F811
    need_browser()
    code = ("import sys; sys.modules['playwright'] = None\n"
            "from tidypptsdd.downloader import Settings, run_download\n"
            f"s = Settings(url={site!r}, username='test', password='secret', locations='606', date_start='2024-02-18',"
            f" date_end='2024-02-18', download_path=sys.argv[1], browser={BROWSER!r}, headless=True)\n"
            "assert run_download(s, print) == (1, 0, [])")
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True, env={**os.environ, "PYTHONUTF8": "1"})
