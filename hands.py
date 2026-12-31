"""Mouse, keyboard and screen for Jarvis, as a local MCP server (stdio)."""
import ctypes, io, json, os, pathlib, re, subprocess, sys, threading, time
from ctypes import wintypes as w
from PIL import Image as Pic, ImageDraw, ImageGrab
import extras
from mcp.server import MCPServer
from mcp.server.mcpserver import Image

HERE = pathlib.Path(__file__).parent
SAID = HERE / ".said"            # what the user said last, written by jarvis.py
STOP = HERE / ".stop"            # jarvis.py creates this file to halt every action
TITLE = "Jarvis Voice Helper"
VIEW_W = int(os.environ.get("JARVIS_VIEW", 1920))                    # Claude sees, and clicks in, a picture this wide
u, k32 = ctypes.windll.user32, ctypes.windll.kernel32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [w.POINT], w.HWND
u.GetAncestor.argtypes, u.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
u.GetForegroundWindow.restype = w.HWND
k32.OpenProcess.restype = w.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
k32.CloseHandle.argtypes = [w.HANDLE]

# Never clicked or typed into: command lines, system tools, password stores, and Claude's own approval prompts.
# One exception, dictate(): the user's own words into Claude's message box, never sent.
BLOCKED = set("""cmd powershell pwsh powershell_ise windowsterminal conhost openconsole mintty wsl bash regedit mmc
code cursor claude 1password bitwarden keepass keepassxc lastpass dashlane valorant valorant-win64-shipping""".split())
BLOCKED_KEYS = {"win+r", "win+x"}
RUNNABLE = set(".exe .bat .cmd .com .ps1 .vbs .js .wsf .msi .msix .reg .scr .hta .lnk .jar .py .pyw .url".split())
VK = dict(ctrl=0x11, shift=0x10, alt=0x12, win=0x5B, enter=0x0D, tab=9, esc=0x1B, escape=0x1B, space=0x20,
          backspace=8, delete=0x2E, insert=0x2D, home=0x24, end=0x23, pageup=0x21, pagedown=0x22, left=0x25,
          up=0x26, right=0x27, down=0x28, plus=0xBB, minus=0xBD,
          volumeup=0xAF, volumedown=0xAE, volumemute=0xAD, playpause=0xB3, nexttrack=0xB0, prevtrack=0xB1, **{f"f{i}": 0x6F + i for i in range(1, 13)})


MEDIA = {"volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack"}


class Refused(Exception):
    pass


def check_stop():
    if STOP.exists():
        raise Refused("The user pressed stop. Do nothing more.")


def pause(seconds):
    end = time.time() + min(seconds, 10)
    while time.time() < end:
        check_stop()
        time.sleep(0.05)


def title(h):
    b = ctypes.create_unicode_buffer(200)
    u.GetWindowTextW(h, b, 200)
    return b.value


def app_of(h):
    pid = w.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    p = k32.OpenProcess(0x1000, False, pid.value)
    if not p:
        return "?"
    b, n = ctypes.create_unicode_buffer(600), w.DWORD(600)
    k32.QueryFullProcessImageNameW(p, 0, b, ctypes.byref(n))
    k32.CloseHandle(p)
    return pathlib.Path(b.value).stem.lower()


def allow(h):
    if title(h) == TITLE:
        raise Refused("The voice ring covers that spot. Scroll, move the window, or use the keyboard instead.")
    if title(h).strip().lower() == "valorant":             # its anti-cheat may hide the program name
        raise Refused("Valorant is off limits: the user blocked it, and its anti-cheat could ban them. Do not try another way.")
    if app_of(h) in BLOCKED:
        raise Refused(f"'{app_of(h)}' is off limits for safety. Ask the user to do that part.")


def scale():
    return u.GetSystemMetrics(0) / VIEW_W    # shortcut: main monitor only, extend if a second screen is added


class Helper:
    """A small program of our own that answers one line for each line sent. Started when first needed, and again if it died."""

    def __init__(self, *command):
        self.command, self.p, self.lock = command, None, threading.Lock()

    def ask(self, line, answer=True):
        with self.lock:
            if not self.p or self.p.poll() is not None:
                self.p = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                          cwd=HERE, creationflags=0x08000000)
                if self is PRESSER:
                    self.p.stdout.readline()               # "ready"
            self.p.stdin.write(line + "\n")
            self.p.stdin.flush()
            return self.p.stdout.readline().strip() if answer else ""


POINTER = Helper(sys.executable, "-u", str(HERE / "pointer.py"))
PRESSER = Helper("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "press.ps1"))
AT = [None]                                                # where Jarvis's own pointer is; the user's mouse is not touched


def glide(x, y, how="go"):
    if POINTER.ask(f"{how} {x} {y}") == "stopped":
        check_stop()
    AT[0] = (x, y)


def spot(x, y):
    s = scale()
    x, y = round(x * s), round(y * s)
    if not (0 <= x < u.GetSystemMetrics(0) and 0 <= y < u.GetSystemMetrics(1)):
        raise Refused("That point is outside the picture.")
    return x, y


def target(x, y, how="go"):
    """Move his pointer there. Returns the point and the window under it, which must be allowed."""
    x, y = spot(x, y)
    allow(u.GetAncestor(u.WindowFromPoint(w.POINT(x, y)), 2))      # before he moves, and again once he is there
    glide(x, y, how)
    h = u.WindowFromPoint(w.POINT(x, y))
    allow(u.GetAncestor(h, 2))
    return x, y, h


def post(h, x, y, *steps):
    """Mouse messages straight to a window: the real mouse stays where it is. Sent in one burst, or the real mouse resting on that window mixes its own place in."""
    p = w.POINT(x, y)
    u.ScreenToClient(w.HWND(h), ctypes.byref(p))
    for message, keys in steps:
        u.PostMessageW(w.HWND(h), message, keys, w.LPARAM((p.y & 0xFFFF) << 16 | p.x & 0xFFFF))


def class_of(h):
    b = ctypes.create_unicode_buffer(100)
    u.GetClassNameW(w.HWND(h), b, 100)
    return b.value


def click(x, y, kind="click"):
    """Without the user's mouse, unless they allowed it: web pages and Electron apps get messages, other apps are asked to press the thing themselves."""
    x, y, h = target(x, y)
    root = u.GetAncestor(h, 2)
    if u.GetForegroundWindow() != root:
        bring(root)
        time.sleep(0.15)
    POINTER.ask("click", answer=False)
    if extras.settings()["borrow_mouse"]:
        return borrowed(x, y, lambda: mouse(*((8, 16) if kind == "right_click" else (2, 4)), n=2 if kind == "double_click" else 1))
    if kind != "right_click" and not class_of(h).startswith("Chrome_"):
        pid = w.DWORD()
        u.GetWindowThreadProcessId(w.HWND(h), ctypes.byref(pid))
        if PRESSER.ask(f"{'double' if kind == 'double_click' else 'click'} {x} {y} {pid.value}").startswith("did"):
            return
    down, up = ((0x204, 2), (0x205, 0)) if kind == "right_click" else ((0x201, 1), (0x202, 0))
    post(h, x, y, (0x200, 0), down, up, *(((0x203, 1), up) if kind == "double_click" else ()))


def borrowed(x, y, work):
    """The user's own mouse for a moment, then back where it was. Only after they said yes."""
    p = w.POINT()
    u.GetCursorPos(ctypes.byref(p))
    try:
        u.SetCursorPos(x, y)
        time.sleep(0.03)
        work()
        time.sleep(0.06)
    finally:
        u.SetCursorPos(p.x, p.y)


def drag(a):
    x, y, h = target(a["x"], a["y"])
    ex, ey = spot(a["to_x"], a["to_y"])
    if extras.settings()["borrow_mouse"]:
        def work():
            u.mouse_event(2, 0, 0, 0, 0)
            try:
                time.sleep(0.1)
                target(a["to_x"], a["to_y"], "drag")
                time.sleep(0.1)
            finally:
                u.mouse_event(4, 0, 0, 0, 0)
        return borrowed(x, y, work)
    glide(ex, ey)
    post(h, x, y, (0x200, 0), (0x201, 1))                  # all in one burst: a move of the real mouse in between would end the drag
    for i in range(1, 21):
        post(h, round(x + (ex - x) * i / 20), round(y + (ey - y) * i / 20), (0x200, 1))
    post(h, ex, ey, (0x202, 0))


def scroll(a):
    x, y, h = target(a["x"], a["y"])
    turns = int(a.get("down", 3))
    if extras.settings()["borrow_mouse"]:
        return borrowed(x, y, lambda: u.mouse_event(0x800, 0, 0, ctypes.c_ulong(-120 * turns), 0))
    for _ in range(min(60, abs(turns))):                   # one notch at a time scrolls smoothly
        check_stop()
        u.PostMessageW(w.HWND(h), 0x20A, w.WPARAM((-120 if turns > 0 else 120) << 16 & 0xFFFFFFFF), w.LPARAM((y & 0xFFFF) << 16 | x & 0xFFFF))
        time.sleep(0.03)


class KEYBD(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class U(ctypes.Union):
        _fields_ = [("ki", KEYBD), ("pad", ctypes.c_byte * 32)]
    _fields_ = [("type", w.DWORD), ("u", U)]


def send(vk=0, scan=0, flags=0):
    i = INPUT(1)
    i.u.ki = KEYBD(vk, scan, flags, 0, 0)
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(i))


def press(combo):
    names = combo.lower().replace(" ", "").split("+")
    if "+".join(names) in BLOCKED_KEYS:
        raise Refused(f"{combo} is off limits for safety.")
    if "win" not in names and combo.lower() not in MEDIA:       # volume and playback keys go to Windows, not to an app
        allow(u.GetForegroundWindow())
    codes = []
    for n in names:
        v = VK.get(n) or (u.VkKeyScanW(ord(n)) & 0xFF if len(n) == 1 else 0)
        if not v or v == 0xFF:
            raise Refused(f"Unknown key '{n}'. Use names like ctrl+s, enter, alt+f4, pagedown.")
        codes.append((v, 1 if 0x21 <= v <= 0x2E or v == 0x5B or n in MEDIA else 0))
    for v, ext in codes:
        send(v, flags=ext)
    for v, ext in reversed(codes):
        send(v, flags=ext | 2)


def type_text(text):
    for ch in text.replace("\r\n", "\n"):
        check_stop()
        allow(u.GetForegroundWindow())       # checked per letter: focus can jump mid-sentence
        if ch in "\n\t":
            press("enter" if ch == "\n" else "tab")
        else:
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                c = int.from_bytes(raw[i:i + 2], "little")
                send(scan=c, flags=4)
                send(scan=c, flags=6)
        time.sleep(0.006)


def dictate(text, lead=""):
    """The user's own words into the Claude app's message box. No click and no Enter there: approving and sending stay with the user."""
    plain = lambda t: " " + " ".join(re.findall(r"\w+", t.lower().replace("'", "").replace("\u2019", ""))) + " "
    text = " ".join(text.split())                              # one line, so nothing in it can act as Enter or Tab
    said = SAID.read_text(encoding="utf-8").splitlines() if SAID.exists() else []
    if not plain(text).strip() or not any(plain(text) in plain(line) for line in said):
        raise Refused("Only the user's own words may be typed into Claude, exactly as they said them. Ask them to say the text.")
    switch_to = [h for h, _ in windows() if app_of(h) == "claude"]
    if not switch_to:
        raise Refused("The Claude window is not open.")
    bring(switch_to[0])
    time.sleep(0.3)
    found = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "claude_box.ps1")],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, creationflags=0x08000000, timeout=15).stdout.strip()
    check_stop()
    if not found or u.GetForegroundWindow() != int(found):
        raise Refused("Claude's message box is not ready, perhaps because it is asking the user something. Ask the user to look.")
    raw = (lead + text).encode("utf-16-le")
    keys = [(int.from_bytes(raw[i:i + 2], "little"), up) for i in range(0, len(raw), 2) for up in (4, 6)]
    burst = (INPUT * len(keys))()
    for item, (scan, flags) in zip(burst, keys):
        item.type, item.u.ki = 1, KEYBD(0, scan, flags, 0, 0)
    u.SendInput(len(keys), burst, ctypes.sizeof(INPUT))        # all at once: focus cannot move halfway through


def bring(h):
    if u.IsIconic(h):
        u.ShowWindow(h, 9)
    if u.GetForegroundWindow() == h:
        return
    nudge = INPUT(0)                         # Windows only lets the last-input process change the front window: a mouse
    u.SendInput(1, ctypes.byref(nudge), ctypes.sizeof(INPUT))    # event that does nothing counts, an Alt tap would open app menus
    u.SetForegroundWindow(h)


def windows():
    out = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(h, _):
        cloaked = w.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(w.HWND(h), 14, ctypes.byref(cloaked), 4)
        if u.IsWindowVisible(h) and not cloaked.value and title(h) not in ("", TITLE, "Program Manager"):
            out.append((h, title(h)))
        return True
    u.EnumWindows(each, 0)
    return out


def switch(name):
    hit = [h for h, t in windows() if name.lower() in t.lower()]
    if not hit:
        raise Refused(f"No open window matches '{name}'. Open: " + "; ".join(t for _, t in windows()))
    bring(hit[0])


APPS = {}


def load_apps():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"],
                         capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000).stdout
    APPS.update({a["Name"]: a["AppID"] for a in json.loads(out)})


loader = threading.Thread(target=load_apps, daemon=True)


def openable(what):
    """Raises if open_it would refuse this."""
    path = pathlib.Path(os.path.expandvars(os.path.expanduser(what)))
    if what.lower().startswith(("https://", "http://")):
        return
    if path.is_absolute():
        if not path.exists():
            raise Refused(f"{path} does not exist.")
        if path.is_file() and path.suffix.lower() in RUNNABLE:
            raise Refused("Programs and scripts can't be started from a file. Use an app name from the Start menu.")
        return
    loader.join(15)
    if not any(what.lower() in n.lower() for n in APPS):
        raise Refused(f"No Start menu app matches '{what}'.")


def open_it(what):
    openable(what)
    path = pathlib.Path(os.path.expandvars(os.path.expanduser(what)))
    if what.lower().startswith(("https://", "http://")):
        return os.startfile(what)
    if path.is_absolute():
        return os.startfile(path)
    q = what.lower()
    hits = sorted((n for n in APPS if q in n.lower()), key=lambda n: (n.lower() != q, not n.lower().startswith(q), len(n)))
    os.startfile("shell:AppsFolder\\" + APPS[hits[0]])


def save_note(heading, text):
    """A new text file in Documents\\Jarvis Notes. Never replaces an older one."""
    docs = ctypes.create_unicode_buffer(300)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, docs)
    folder = pathlib.Path(docs.value) / "Jarvis Notes"
    folder.mkdir(exist_ok=True)
    name = re.sub(r"[^\w \-]", "", heading).strip()[:60] or "Note"
    path, n = folder / f"{name}.txt", 2
    while path.exists():
        path, n = folder / f"{name} {n}.txt", n + 1
    path.write_text(text, encoding="utf-8")
    return path


def mouse(down, up, n=1):
    for _ in range(n):
        u.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.03)
        u.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.05)


def act(a):
    kind = a.get("do")
    if kind in ("click", "double_click", "right_click"):
        click(a["x"], a["y"], kind)
    elif kind == "move":
        x, y, h = target(a["x"], a["y"])
        post(h, x, y, (0x200, 0))
    elif kind == "drag":
        drag(a)
    elif kind == "scroll":
        scroll(a)
    elif kind == "type":
        type_text(a["text"])
    elif kind == "dictate":
        dictate(a["text"])
    elif kind == "key":
        press(a["keys"])
    elif kind == "open":
        open_it(a["what"])
        pause(1.5)
    elif kind == "switch":
        switch(a["what"])
    elif kind == "note":
        save_note(a["title"], a["text"])
    elif kind == "wait":
        pause(float(a.get("seconds", 1)))
    else:
        raise Refused(f"Unknown action '{kind}'.")


def picture(region=None):
    img = ImageGrab.grab()
    d = ImageDraw.Draw(img)
    for r, c in ((11, "black"), (10, "#ff2d95"), (9, "#ff2d95"), (8, "black")) if AT[0] else ():      # screenshots leave his pointer out: mark it
        d.ellipse((AT[0][0] - r, AT[0][1] - r, AT[0][0] + r, AT[0][1] + r), outline=c)
    if region:
        s = scale()
        img = img.crop([round(v * s) for v in region])
    if img.width > VIEW_W or (not region and img.width != VIEW_W):
        img = img.resize((VIEW_W, round(img.height * VIEW_W / img.width)), Pic.LANCZOS)
    b = io.BytesIO()
    img.convert("RGB").save(b, "JPEG", quality=80)
    return Image(data=b.getvalue(), format="jpeg")


server = MCPServer("hands")


@server.tool()
def look(region: list[int] | None = None) -> list:
    """See the screen now, plus the open windows. A pink ring marks your own pointer. Optional region [left, top, right, bottom], in full-picture
    coordinates, returns that part at full sharpness for reading small text. Click coordinates always refer to the
    full picture, never to a region."""
    check_stop()
    return [f"Front window: {title(u.GetForegroundWindow())}\nOpen: " + "; ".join(t for _, t in windows()), picture(region)]


@server.tool()
def do(actions: list[dict]) -> list:
    """Run actions in order, then return the screen. Batch every step you can predict. Use the mouse for anything visible. Each action is one of:
    {"do":"open","what":"Start menu app name, https:// address, or full path of a folder or document"}
    {"do":"switch","what":"part of an open window's title"}
    {"do":"click"|"double_click"|"right_click","x":..,"y":..}   {"do":"move","x":..,"y":..}  (hover)   {"do":"drag","x":..,"y":..,"to_x":..,"to_y":..}
    {"do":"scroll","x":..,"y":..,"down":3}  (negative scrolls up)
    {"do":"type","text":".."}  (a line break presses Enter)   {"do":"key","keys":"enter"}  (only when nothing on screen does it; also volumeup, volumedown, volumemute, playpause, nexttrack, prevtrack; one volume press is 2%)   {"do":"wait","seconds":1}
    {"do":"dictate","text":".."}  (the user's exact words into the Claude app's message box; finds the box itself, does not send)
    {"do":"note","title":"..","text":".."}  (saves a text file in Documents, Jarvis Notes; only when the user asked to save or write down)"""
    note = "All done."
    for i, a in enumerate(actions, 1):
        try:
            check_stop()
            act(a)
            time.sleep(0.12)
        except Refused as e:
            note = f"Stopped at action {i} of {len(actions)}: {e}"
            break
        except (KeyError, TypeError, ValueError, OSError) as e:
            note = f"Action {i} of {len(actions)} failed: {type(e).__name__} {e}"
            break
    if STOP.exists():
        return [note]
    time.sleep(0.4)
    return [f"{note} Front window: {title(u.GetForegroundWindow())}", picture()]


def asked(pattern):
    """What he keeps must come from the user's own words, not from a page on the screen."""
    if not re.search(pattern, SAID.read_text(encoding="utf-8") if SAID.exists() else "", re.I):
        raise Refused("The user did not ask to keep that. Nothing was saved.")


def plain(work):
    try:
        check_stop()
        return work()
    except Refused as e:
        return str(e)
    except (TypeError, ValueError, OSError) as e:
        return f"Failed: {type(e).__name__} {e}"


@server.tool()
def find_files(words: str, kind: str | None = None) -> str:
    """Find the user's files by description, without the screen. words: only the telling words, such as "kitchen tour reel". kind: video, image, audio,
    document, project or folder. Newest good match first; finished video edits are preferred. Open one with do/open."""
    return plain(lambda: extras.find_files(words, kind))


@server.tool()
def remind(text: str, minutes: float | None = None, at: str | None = None, repeat: str | None = None) -> str:
    """Say something later. text is spoken word for word, such as "Time to check the render, sir." Give minutes from now, or at as "2026-12-31 15:30".
    repeat: "daily", "weekdays", "weekends" or days such as "mon,thu"; at is then the first time."""
    return plain(lambda: extras.remind(text, minutes, at, repeat))


@server.tool()
def tell_when_video_finishes(text: str, folder: str | None = None) -> str:
    """Speak up when the next render or export is done. text is spoken word for word, such as "Your render is finished, sir."
    folder: where it is being saved, if known; otherwise the usual places are watched."""
    return plain(lambda: extras.watch(text, folder))


@server.tool()
def check_video(path: str) -> str:
    """Technical check of a finished video before posting: length, shape, size, loudness, silent gaps. Full path, from find_files."""
    return plain(lambda: extras.check_video(path))


@server.tool()
def mode(name: str, value: str) -> str:
    """Change how you behave. name and value: quiet on/off (text and a soft sound instead of speech), render on/off (frees the graphics card, hearing gets
    a little worse), borrow_mouse on/off (use the user's real mouse for a moment per click; only after they said yes), claude_alerts on/off (say when Claude finishes or needs the user), language (what the user speaks; "mixed" if they switch between several)."""
    return plain(lambda: extras.set_mode(name, value))


@server.tool()
def reminders(cancel: str = "") -> str:
    """List what is waiting, or cancel the one that contains these words."""
    return plain(lambda: extras.cancel(cancel))


@server.tool()
def remember(fact: str) -> str:
    """Keep one short fact or preference for good. Only when the user asks you to remember something or tells you what they mean by a word."""
    return plain(lambda: asked(r"\b(?:remember|mean|means|call|called|prefer|always|never|from now on|know)\b") or extras.remember(fact))


@server.tool()
def forget(words: str) -> str:
    """Drop one remembered fact or routine that contains these words. Only when the user asks."""
    return plain(lambda: asked(r"\b(?:forget|remove|delete|drop|erase)\b") or extras.forget(words))


@server.tool()
def save_routine(name: str, opens: list[str]) -> str:
    """Save a named set of things to open: Start menu app names, https:// addresses, or full paths of folders and documents. Only when the user asks.
    Saving under an existing name replaces it, so give the full list."""
    def work():
        asked(r"\b(?:routine|mode|set ?up|save|make|create|add|change|when i say)\b")
        for x in opens:
            openable(x)
        return extras.save_routine(name, opens)
    return plain(work)


@server.tool()
def run_routine(name: str) -> str:
    """Open everything in a saved routine."""
    def work():
        steps = extras.load()["routines"].get(" ".join(name.lower().split()))
        if not steps:
            return f"No routine called {name}. Saved: {', '.join(extras.load()['routines']) or 'none'}."
        bad = []
        for x in steps:
            try:
                open_it(x)
                pause(1)
            except Refused as e:
                check_stop()
                bad.append(str(e))
        return f"Opened {len(steps) - len(bad)} of {len(steps)}. " + " ".join(bad)
    return plain(work)


@server.tool()
def learn_name(name: str) -> str:
    """Add the correct spelling of a name, brand, app or site that keeps being misheard. Only when the user asks. Spell it back to them."""
    return plain(lambda: asked(r"\b(?:learn|name|spell|spelled|remember|call|called)\b") or extras.learn_name(name))


if __name__ == "__main__":
    threading.Thread(target=extras.refresh, daemon=True).start()
    threading.Thread(target=lambda: (POINTER.ask("ready", answer=False), PRESSER.ask("click -9 -9 0")), daemon=True).start()      # warm up
    threading.Thread(target=extras.keep_watch, daemon=True).start()
    loader.start()
    server.run()
