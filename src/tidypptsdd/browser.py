"""Drives the Chrome or Edge installed on the computer, with the standard library only.

The browser is started with a DevTools pipe (--remote-debugging-pipe) and is sent Chrome
DevTools Protocol messages: no driver, no Node, no open port, and the browser closes by
itself when this program ends. Page and Locator have the same names and rules as the part
of Playwright's Python API that downloader.py and alerts.py use, so the same page code runs
on both; Playwright stays one more version as the way back (see open_page and ENGINES).
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

LABELS = {"chrome": "Chrome", "edge": "Edge"}
ENGINE_VARIABLE = "TIDYPPTSDD_ENGINE"  # set to one engine's name to use only that one
ENGINES = ("builtin", "playwright")


class BrowserError(Exception):
    pass


class BrowserStartError(BrowserError):
    pass


class SiteError(BrowserError):
    """The address cannot be opened: another engine would not help."""


class BrowserTimeout(BrowserError):
    pass


def engines(preferred: str = "builtin") -> list[str]:
    """The engines to try, in this order."""
    only = os.environ.get(ENGINE_VARIABLE, "").strip().lower()
    if only in ENGINES:
        return [only]
    return [preferred, *(name for name in ENGINES if name != preferred)]


# --------------------------------------------------------------------------- finding and starting

_WINDOWS = {"chrome": r"Google\Chrome\Application\chrome.exe", "edge": r"Microsoft\Edge\Application\msedge.exe"}
_MAC = {"chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "edge": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"}
_LINUX = {"chrome": ("/opt/google/chrome/chrome", "google-chrome", "google-chrome-stable"),
          "edge": ("/opt/microsoft/msedge/msedge", "microsoft-edge", "microsoft-edge-stable")}

# The switches Playwright starts a browser with, as far as they matter here: nothing opens or
# updates by itself, and a covered or minimised window keeps working.
SWITCHES = (
    "--no-first-run", "--no-default-browser-check", "--no-service-autorun", "--no-startup-window",
    "--disable-background-networking", "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
    "--disable-back-forward-cache", "--disable-breakpad", "--disable-component-update",
    "--disable-default-apps", "--disable-dev-shm-usage", "--disable-extensions",
    "--disable-field-trial-config", "--disable-hang-monitor", "--disable-popup-blocking",
    "--disable-prompt-on-repost", "--disable-search-engine-choice-screen", "--disable-sync",
    "--disable-features=HttpsUpgrades,Translate,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion",
    "--password-store=basic", "--use-mock-keychain", "--metrics-recording-only",
    # Edge and Chrome may start themselves again on Windows, which would lose the pipe.
    "--edge-skip-compat-layer-relaunch", "--do-not-de-elevate",
)


def find_browser(name: str) -> str | None:
    """Path of the installed Chrome or Edge."""
    if os.name == "nt":
        for base in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "ProgramW6432"):
            path = Path(os.environ.get(base) or "?") / _WINDOWS[name]
            if path.is_file():
                return str(path)
        return _registered(Path(_WINDOWS[name]).name)
    if sys.platform == "darwin":
        return _MAC[name] if Path(_MAC[name]).is_file() else None
    return next((path for path in map(shutil.which, _LINUX[name]) if path), None)


def _registered(exe: str) -> str | None:
    """Windows' own list of programs, for a browser installed in another folder."""
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}").strip('"')
        except OSError:
            continue
        if Path(path).is_file():
            return path
    return None


def _start(command: list[str]) -> tuple[subprocess.Popen, int, int]:
    """Start the browser with a pipe in each direction: (process, fd to write, fd to read)."""
    from_us, to_browser = os.pipe()
    from_browser, to_us = os.pipe()
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        if os.name == "nt":
            import msvcrt

            handles = [msvcrt.get_osfhandle(from_us), msvcrt.get_osfhandle(to_us)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            info = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
            process = subprocess.Popen([*command, f"--remote-debugging-io-pipes={handles[0]},{handles[1]}"],
                                       startupinfo=info, **quiet)
        else:
            def as_3_and_4() -> None:  # where the browser reads and writes; both copied before one is replaced
                read, write = os.dup(from_us), os.dup(to_us)
                os.dup2(read, 3)
                os.dup2(write, 4)

            process = subprocess.Popen(command, preexec_fn=as_3_and_4, close_fds=False, **quiet)
    except BaseException:
        os.close(to_browser)
        os.close(from_browser)
        raise
    finally:
        os.close(from_us)
        os.close(to_us)
    return process, to_browser, from_browser


class Connection:
    """DevTools messages over the pipe: JSON texts, each ended by a zero byte."""

    def __init__(self, write_fd: int, read_fd: int):
        self._write_fd, self._read_fd = write_fd, read_fd
        self._inbox: queue.Queue = queue.Queue()
        self._next = 0
        self.on_event = lambda message: None
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        rest = b""
        try:
            while chunk := os.read(self._read_fd, 1 << 16):
                *messages, rest = (rest + chunk).split(b"\0")
                for message in messages:
                    self._inbox.put(json.loads(message))
        except (OSError, ValueError):
            pass
        os.close(self._read_fd)
        self._inbox.put(None)

    def post(self, method: str, params: dict, session: str | None = None) -> int:
        """Send without waiting for the answer."""
        self._next += 1
        message = {"id": self._next, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        data = memoryview(json.dumps(message).encode("utf-8") + b"\0")
        try:
            while data:
                data = data[os.write(self._write_fd, data):]
        except OSError:
            raise BrowserError("浏览器已关闭。") from None
        return self._next

    def receive(self, timeout: float) -> dict | None:
        """The next message, after its event was handled; None when none came in time."""
        try:
            message = self._inbox.get(timeout=max(timeout, 0)) if timeout > 0 else self._inbox.get_nowait()
        except queue.Empty:
            return None
        if message is None:
            self._inbox.put(None)
            raise BrowserError("浏览器已关闭。")
        if "method" in message:
            self.on_event(message)
        return message

    def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 30) -> dict:
        number = self.post(method, params or {}, session)
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            message = self.receive(left)
            if message and message.get("id") == number:
                if "error" in message:
                    raise BrowserError(f"{method}: {message['error'].get('message', '')}")
                return message.get("result", {})
        raise BrowserTimeout(f"浏览器 {timeout:.0f} 秒没有回应（{method}）。")

    def close(self) -> None:
        if self._write_fd >= 0:
            os.close(self._write_fd)
            self._write_fd = -1


# --------------------------------------------------------------------------- page

# Looks up the elements of a locator. A step is {css}, {xpath}, {nth} or {or: steps}.
_FIND = r"""
const find = steps => steps.reduce((found, step) => {
  if (step.nth !== undefined) return found.slice(step.nth, step.nth + 1);
  let next = [];
  if (step.or) next = found.concat(find(step.or));
  else for (const scope of found) {
    if (step.css) next.push(...scope.querySelectorAll(step.css));
    else {
      const r = document.evaluate(step.xpath, scope, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      for (let i = 0; i < r.snapshotLength; i++) next.push(r.snapshotItem(i));
    }
  }
  return [...new Set(next)].sort((a, b) => a.compareDocumentPosition(b) & 4 ? -1 : 1);
}, [document]);
const visible = e => {
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility === 'visible';
};
const enabled = e => !(e.matches('button,input,select,textarea') && e.matches(':disabled'));
"""

# Where to click: the middle of the element, once it is visible, enabled and not covered.
_CLICK_POINT = r"""
e => {
  if (!e.isConnected || !visible(e)) return {why: '不可见'};
  if (!enabled(e)) return {why: '不可用'};
  let r = e.getBoundingClientRect();
  if (r.top < 0 || r.left < 0 || r.bottom > innerHeight || r.right > innerWidth)
    e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  r = [...e.getClientRects()].find(r => r.width > 0 && r.height > 0) || e.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  const top = document.elementFromPoint(x, y);
  const label = e.closest('label');
  const hit = top && (e.contains(top) || (label && label.contains(top)));
  return {x, y, why: hit ? '' : '被别的内容挡住'};
}
"""

_SELECT_ALL = r"""
e => {
  if (!visible(e)) return '不可见';
  if (!enabled(e) || e.readOnly) return '不可用';
  e.focus();
  if (e.select) e.select();
  return '';
}
"""

_KEYS = {"Enter": ("Enter", 13, "\r"), "Delete": ("Delete", 46, ""), ".": ("Period", 190, "."),
         "-": ("Minus", 189, "-"), **{str(n): (f"Digit{n}", 48 + n, str(n)) for n in range(10)}}


class Download:
    def __init__(self, folder: Path, guid: str, suggested_filename: str):
        self._path, self.guid, self.suggested_filename = folder / guid, guid, suggested_filename
        self.state = "inProgress"

    def failure(self) -> str | None:
        return None if self.state == "completed" else self.state

    def save_as(self, target) -> None:
        shutil.move(self._path, target)


class _Expected:
    value: Download


class Page:
    def __init__(self, connection: Connection, downloads: Path, timeout: float = 20):
        self._connection, self._folder, self.timeout = connection, downloads, timeout
        self._loaded: set[str] = set()   # loader ids of the documents that finished loading
        self._loader = ""                # of the document shown now
        self._downloads: list[Download] = []
        self._accept_dialogs = False
        connection.on_event = self._event
        call = connection.call
        context = call("Target.createBrowserContext", {"disposeOnDetach": True})["browserContextId"]
        call("Browser.setDownloadBehavior", {"behavior": "allowAndName", "browserContextId": context,
                                             "downloadPath": str(downloads), "eventsEnabled": True})
        target = call("Target.createTarget", {"url": "about:blank", "browserContextId": context})["targetId"]
        self._session = call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        for method in ("Page.enable", "Runtime.enable"):
            self._call(method)
        self._frame = self._call("Page.getFrameTree")["frameTree"]["frame"]["id"]
        self._call("Page.setLifecycleEventsEnabled", {"enabled": True})
        # A window behind others must still take keys and clicks.
        self._call("Emulation.setFocusEmulationEnabled", {"enabled": True})

    def _call(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        return self._connection.call(method, params, self._session, timeout)

    def _event(self, message: dict) -> None:
        method, params = message["method"], message.get("params", {})
        if method == "Page.lifecycleEvent" and params["frameId"] == self._frame:
            if params["name"] == "init":
                self._loader = params["loaderId"]
            elif params["name"] == "load":
                self._loaded.add(params["loaderId"])
        elif method == "Page.javascriptDialogOpening":
            # Answered here, because the call that opened the box waits until it is closed.
            accept = self._accept_dialogs or params.get("type") == "beforeunload"
            self._connection.post("Page.handleJavaScriptDialog", {"accept": accept}, message.get("sessionId"))
        elif method == "Browser.downloadWillBegin":
            self._downloads.append(Download(self._folder, params["guid"], params["suggestedFilename"]))
        elif method == "Browser.downloadProgress":
            for download in self._downloads:
                if download.guid == params["guid"]:
                    download.state = params["state"]

    def accept_dialogs(self) -> None:
        """Answer the browser's own alert and confirm boxes with OK."""
        self._accept_dialogs = True

    def _wait(self, check, timeout: float | None, message: str):
        """Call check until it returns something true. A page that is just changing counts as no."""
        seconds = self.timeout if timeout is None else timeout / 1000
        end = time.monotonic() + seconds
        pause = 0.01
        while True:
            try:
                if found := check():
                    return found
            except BrowserTimeout:
                raise
            except BrowserError as error:
                if "浏览器已关闭" in str(error):
                    raise
            left = end - time.monotonic()
            if left <= 0:
                raise BrowserTimeout(f"等了 {seconds:.0f} 秒：{message}")
            self._idle(min(pause, left))
            pause = min(pause * 1.5, 0.1)

    def _idle(self, seconds: float) -> None:
        """Wait, while events are still handled."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self._connection.receive(left)

    # ---- the same names as in Playwright, times in milliseconds

    def evaluate(self, function: str, *args):
        """Run a JavaScript function in the page and return its (JSON) result."""
        call = f"(() => {{ {_FIND} return ({function.strip()})({', '.join(args)}); }})()"
        answer = self._call("Runtime.evaluate", {"expression": call, "returnByValue": True, "awaitPromise": True,
                                                 "userGesture": True})
        if "exceptionDetails" in answer:
            details = answer["exceptionDetails"]
            raise BrowserError(details.get("exception", {}).get("description") or details.get("text", ""))
        return answer["result"].get("value")

    @property
    def url(self) -> str:
        return self._call("Page.getFrameTree")["frameTree"]["frame"]["url"]

    def content(self) -> str:
        return self.evaluate("() => (document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '')"
                             " + document.documentElement.outerHTML")

    def goto(self, url: str) -> None:
        answer = self._call("Page.navigate", {"url": url})
        if answer.get("errorText"):
            raise SiteError(f"打不开 {url}：{answer['errorText']}")
        if loader := answer.get("loaderId"):  # a redirect by the page itself starts another one
            self._wait(lambda: loader in self._loaded or self._loader != loader and self._loader in self._loaded,
                       None, f"网页 {url} 没有打开")

    def reload(self) -> None:
        before = self._loader
        self._call("Page.reload")
        self._wait(lambda: self._loader != before and self._loader in self._loaded, None, "网页没有重新打开")

    def wait_for_timeout(self, timeout: float) -> None:
        self._idle(timeout / 1000)

    def wait_for_function(self, function: str, timeout: float | None = None) -> None:
        self._wait(lambda: self.evaluate(f"() => !!({function.strip()})()"), timeout, "网页没有准备好")

    def wait_for_url(self, matches, timeout: float | None = None) -> None:
        self._wait(lambda: matches(self.url) and self._loader in self._loaded, timeout, "没有转到下一个网页")

    def locator(self, selector: str) -> Locator:
        return Locator(self, [_step(selector)], selector)

    @contextmanager
    def expect_download(self, timeout: float):
        """The one download that starts inside the with block, once it has finished."""
        self._downloads.clear()
        expected = _Expected()
        yield expected
        self._wait(lambda: self._downloads and self._downloads[0].state != "inProgress", timeout, "没有收到下载的文件")
        expected.value = self._downloads[0]

    def _key(self, key: str) -> None:
        if key not in _KEYS:
            self._call("Input.insertText", {"text": key})
            return
        code, number, text = _KEYS[key]
        event = {"key": key, "code": code, "windowsVirtualKeyCode": number}
        down = {"type": "keyDown", "text": text, "unmodifiedText": text} if text else {"type": "rawKeyDown"}
        self._call("Input.dispatchKeyEvent", {**event, **down})
        self._call("Input.dispatchKeyEvent", {**event, "type": "keyUp"})


def _step(selector: str) -> dict:
    return {"xpath": selector[6:]} if selector.startswith("xpath=") else {"css": selector}


class Locator:
    """How to find an element; it is looked up again every time it is used."""

    def __init__(self, page: Page, steps: list[dict], name: str):
        self._page, self._steps, self._name = page, steps, name

    def _then(self, step: dict) -> Locator:
        return Locator(self._page, [*self._steps, step], self._name)

    def locator(self, selector: str) -> Locator:
        return self._then(_step(selector))

    def or_(self, other: Locator) -> Locator:
        return self._then({"or": other._steps})

    def nth(self, index: int) -> Locator:
        return self._then({"nth": index})

    @property
    def first(self) -> Locator:
        return self.nth(0)

    def _all(self, function: str):
        return self._page.evaluate(function, f"find({json.dumps(self._steps)})")

    def count(self) -> int:
        return self._all("found => found.length")

    def is_visible(self) -> bool:
        return self._all("found => found.length > 0 && visible(found[0])")

    def evaluate(self, function: str, timeout: float | None = None):
        """Run a function with the element. More than one is an error: which one is meant?"""
        def one():
            count = self.count()
            if count > 1:
                raise LookupError(f"网页上有 {count} 个 {self._name}")
            return count
        self._page._wait(one, timeout, f"网页上没有 {self._name}")
        return self._all(f"found => ({function.strip()})(found[0])")

    def get_attribute(self, name: str) -> str | None:
        return self.evaluate(f"e => e.getAttribute({json.dumps(name)})")

    def is_checked(self) -> bool:
        return self.evaluate("e => e.checked")

    def wait_for(self, state: str = "visible", timeout: float | None = None) -> None:
        assert state == "visible"
        self._page._wait(self.is_visible, timeout, f"网页上没有出现 {self._name}")

    def click(self, timeout: float | None = None, force: bool = False) -> None:
        """A real mouse click, once the element stands still. force: even if something covers it."""
        last: dict = {}

        def point():
            nonlocal last
            before, last = last, self.evaluate(_CLICK_POINT, 0) if self.count() else {"why": "不存在"}
            same = "x" in last and (before.get("x"), before.get("y")) == (last["x"], last["y"])
            return last if same and (force or not last["why"]) else None

        try:
            at = self._page._wait(point, timeout, "")
        except BrowserTimeout as error:
            raise BrowserTimeout(f"{error}点不了 {self._name}（{last.get('why') or '一直在移动'}）") from None
        for kind, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
            button = {} if kind == "mouseMoved" else {"button": "left", "clickCount": 1}
            self._page._call("Input.dispatchMouseEvent",
                             {"type": kind, "x": at["x"], "y": at["y"], "buttons": buttons, **button})

    def check(self, timeout: float | None = None) -> None:
        if not self.is_checked():
            self.click(timeout)
            if not self.is_checked():
                raise BrowserError(f"没有勾上 {self._name}")

    def _select_all(self) -> None:
        why = "不存在"

        def ready():
            nonlocal why
            why = self.evaluate(_SELECT_ALL, 0) if self.count() else "不存在"
            return not why

        try:
            self._page._wait(ready, None, "")
        except BrowserTimeout as error:
            raise BrowserTimeout(f"{error}填不了 {self._name}（{why}）") from None

    def fill(self, text: str) -> None:
        self._select_all()
        if text:
            self._page._call("Input.insertText", {"text": text})
        else:
            self._page._key("Delete")

    def press_sequentially(self, text: str) -> None:
        self.evaluate("e => e.focus()")
        for character in text:
            self._page._key(character)

    def press(self, key: str) -> None:
        self.evaluate("e => e.focus()")
        self._page._key(key)


# --------------------------------------------------------------------------- opening


@contextmanager
def open_page(browser: str, headless: bool = False, engine: str = "builtin"):
    """A page in a new, private session of the installed browser; closed at the end.

    Raises BrowserStartError when the browser cannot be started."""
    with (_open_playwright if engine == "playwright" else _open_builtin)(browser, headless) as page:
        yield page


@contextmanager
def _open_builtin(browser: str, headless: bool):
    exe = find_browser(browser)
    if not exe:
        raise BrowserStartError(f"没有找到 {LABELS[browser]}。")
    folder = Path(tempfile.mkdtemp(prefix="tidypptsdd-"))
    downloads = folder / "downloads"
    downloads.mkdir()
    process = connection = None
    try:
        try:
            command = [exe, *SWITCHES, "--window-size=1400,1000", f"--user-data-dir={folder / 'profile'}",
                       "--remote-debugging-pipe"]
            if headless:
                command += ["--headless", "--hide-scrollbars", "--mute-audio"]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                command.append("--no-sandbox")  # the browser refuses root otherwise
            process, write_fd, read_fd = _start(command)
            connection = Connection(write_fd, read_fd)
            page = Page(connection, downloads)
        except (BrowserError, OSError) as error:
            raise BrowserStartError(str(error)) from None
        yield page
    finally:
        if connection:
            try:
                connection.call("Browser.close", timeout=5)
            except BrowserError:
                pass
            connection.close()
        if process:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for _ in range(20):  # the browser's helper processes let go of their files a moment later
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.1)


@contextmanager
def _open_playwright(browser: str, headless: bool):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as error:
        raise BrowserStartError(str(error)) from None
    with sync_playwright() as p:
        try:
            started = p.chromium.launch(channel={"chrome": "chrome", "edge": "msedge"}[browser], headless=headless)
        except Error as error:
            raise BrowserStartError(str(error)) from None
        context = started.new_context(accept_downloads=True, viewport={"width": 1400, "height": 900})
        context.set_default_timeout(20_000)
        page = context.new_page()
        page.accept_dialogs = lambda: page.on("dialog", lambda dialog: dialog.accept())
        try:
            yield page
        finally:
            context.close()
            started.close()
