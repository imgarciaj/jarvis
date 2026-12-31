"""Jarvis's own mouse pointer: a glowing arrow that glides over the screen while the user's mouse stays theirs.
Runs as its own program so that nothing else can make it stutter. hands.py talks to it, one line at a time:
  go X Y      glide there, answers "there" (or "stopped" when the user pressed stop)
  drag X Y    the same, with the real mouse carried along
  click       a press and a ripple
It fades away by itself when unused and ends when hands.py ends."""
import ctypes, pathlib, queue, sys, threading, time
from ctypes import wintypes as w
import cv2
import numpy as np
from PIL import Image, ImageDraw
import look

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

STOP = pathlib.Path(__file__).parent / ".stop"
SCALE = min(1.5, max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96)) * 1.15      # a little bigger than the user's own pointer
BOX, MID = 160, 80                                         # window size; the arrow's tip sits in the middle
STAY = 7.0                                                 # seconds before it fades


def arrow():
    """The pointer in light glass, and its glow apart so that it can breathe. Premultiplied BGRA 0..1, twice the final size, tip in the middle."""
    k, n = 8 * SCALE, BOX * 8                              # drawn at eight times the size, then averaged down to two: clean edges
    r, mid = 2.6 * k, n / 2
    pts = [(mid + x * k, mid + y * k) for x, y in ((2.3, 2.5), (22.4, 10.2), (12.9, 13.4), (9.3, 22.6))]
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)

    def shape(grow):                                       # the four corners rounded by a brush of this size
        img = Image.new("L", (n, n))
        d, b = ImageDraw.Draw(img), r + grow * k
        d.polygon(pts, fill=255)
        d.line(pts + pts[:1], fill=255, width=round(2 * b))
        for x, y in pts:
            d.ellipse((x - b, y - b, x + b, y + b), fill=255)
        return np.asarray(img, np.float32) / 255
    blur = lambda a, px: cv2.resize(cv2.GaussianBlur(cv2.resize(a, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA), (0, 0), px * k / 4), (n, n))
    outer, body = shape(0), shape(-1.25)
    along = np.clip(((xx - mid) * 0.62 + (yy - mid) * 0.78) / (22 * k), 0, 1)[..., None]
    stops = np.array([(196, 250, 255), (64, 205, 255), (20, 112, 232)], np.float32) / 255      # ice, cyan, deep blue
    rgb = np.where(along < 0.45, stops[0] + (stops[1] - stops[0]) * along / 0.45, stops[1] + (stops[2] - stops[1]) * (along - 0.45) / 0.55)
    inner = np.clip(1 - blur(body, 1.5), 0, 1)[..., None] * body[..., None]
    rgb = rgb + (1 - rgb) * np.clip(inner * 1.1 * (1 - along * 1.2), 0, 0.75)                  # light caught inside the upper edge
    shade = np.roll(blur(outer, 2.6), round(2.4 * k), 0) * 0.42                                # soft shadow just below
    out = np.zeros((n, n, 4), np.float32)
    out[..., :3] = (rgb * body[..., None] + (1 - body[..., None]) * 0.99)[..., ::-1] * outer[..., None]
    out[..., 3] = outer + shade * (1 - outer)
    glow = np.zeros_like(out)
    g = blur(outer, 6.5) * 0.62
    for i, c in enumerate((1.0, 0.72, 0.16)):
        glow[..., i] = g * c
    glow[..., 3] = g
    half = lambda a: cv2.resize(a, (BOX * 2, BOX * 2), interpolation=cv2.INTER_AREA)
    return half(out), half(glow)


ARROW, GLOW = arrow()


def frame(dx, dy, tilt, size, shown, ripple, breath=1.0):
    """One picture. dx, dy: the part of a pixel; tilt in degrees around the tip; ripple 0..1 while a click spreads, else None."""
    m = cv2.getRotationMatrix2D((MID * 2, MID * 2), -tilt, size / 2)
    m[:, 2] += (MID + dx - MID * 2, MID + dy - MID * 2)
    img = cv2.warpAffine(GLOW, m, (BOX, BOX), flags=cv2.INTER_LINEAR) * breath
    if ripple is not None:                                 # a soft disc of light with a fine edge
        far = np.hypot(XX - MID - dx, YY - MID - dy)
        r = (7 + 27 * (1 - (1 - ripple) ** 4)) * SCALE
        a = (np.exp(-((far - r) / (1.1 * SCALE)) ** 2) * 0.85 + np.clip(r - far, 0, 1) * (0.10 + 0.22 * (far / r) ** 3)) * (1 - ripple) ** 1.6
        img = np.maximum(img, a[..., None] * RING)
    top = cv2.warpAffine(ARROW, m, (BOX, BOX), flags=cv2.INTER_LINEAR)
    img = top + img * (1 - top[..., 3:])
    return (np.clip(img * shown, 0, 1) * 255 + 0.5).astype(np.uint8)


YY, XX = np.mgrid[0:BOX, 0:BOX].astype(np.float32)
RING = np.array([1, 0.86, 0.45, 1], np.float32)


class Glide:
    """From here to there on a slight curve: slow start, slow end, no corners (minimum jerk)."""

    def __init__(self, a, b):
        self.a, self.b = np.array(a, float), np.array(b, float)
        way = self.b - self.a
        far = float(np.hypot(*way))
        self.took = 0.0 if far < 1 else 0.11 + 0.21 * min(1, far / 1600) ** 0.6      # quick: a third of a second at most
        side = np.array([way[1], -way[0]]) / max(far, 1) * min(70, far * 0.11)
        self.c = (self.a + self.b) / 2 + side * (1 if way[0] >= 0 else -1)      # always bows upwards, like a hand

    def at(self, t):
        s = 1.0 if t >= self.took else max(0, t / self.took)
        s = s ** 0.8                                       # off quickly, longer to settle
        s = s * s * s * (s * (s * 6 - 15) + 10)
        return (1 - s) ** 2 * self.a + 2 * s * (1 - s) * self.c + s * s * self.b


def window():
    u = ctypes.WinDLL("user32")
    u.CreateWindowExW.restype = w.HWND
    u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p]
    h = u.CreateWindowExW(0x080800A8, "STATIC", "Jarvis pointer", 0x80000000, 0, 0, BOX, BOX, None, None, None, None)      # layered, click-through, never focused
    over = look.Overlay(h, 0, 0, (BOX, BOX))
    over.through(True)
    return u, h, over


def main():
    u, h, over = window()
    orders, msg, p = queue.Queue(), w.MSG(), w.POINT()

    def read():
        for line in sys.stdin:
            orders.put(line.split())
        orders.put(["end"])
    threading.Thread(target=read, daemon=True).start()
    say = lambda x: print(x, flush=True)
    here, glide, began, carry, shown, tilt, press, clicked, used, last = np.zeros(2), None, 0, False, 0.0, 0.0, 0.0, -9, -99, time.perf_counter()
    visible, times = False, []
    while True:
        resting = glide is None and shown < 0.01 and time.perf_counter() - used > STAY
        if resting and visible:
            u.ShowWindow(h, 0)
            visible = False
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.DispatchMessageW(ctypes.byref(msg))
        try:
            order = orders.get(timeout=0.25) if resting else orders.get_nowait() if glide is None else None
        except queue.Empty:
            order = None
        now = time.perf_counter()
        if order:
            used = now
            if order[0] == "end":
                return
            if order[0] == "times":                        # for the smoothness test
                say(" ".join(f"{x * 1000:.2f}" for x in times))
                times = []
            if order[0] == "click":
                clicked = now
            if order[0] in ("go", "drag"):
                if not visible:                            # it comes out of the user's own pointer
                    u.GetCursorPos(ctypes.byref(p))
                    here, last = np.array([p.x, p.y], float), now
                    u.SetWindowPos(w.HWND(h), w.HWND(-1), 0, 0, 0, 0, 0x53)
                    visible = True
                glide, began, carry = Glide(here, (float(order[1]), float(order[2]))), now, order[0] == "drag"
        if not visible:
            continue
        ctypes.windll.dwmapi.DwmFlush()                    # the next screen refresh
        now = time.perf_counter()
        dt, last = min(0.05, now - last), now
        before = here
        if glide is not None:
            times.append(dt)
            here = glide.at(now - began)
            if carry:
                u.SetCursorPos(round(here[0]), round(here[1]))
            if STOP.exists():
                glide = None
                used = now - STAY
                say("stopped")
            elif now - began >= glide.took:
                here, glide, used = glide.b, None, now
                say("there")
        speed = (here - before) / max(dt, 1e-3)
        lean = float(np.clip(speed[0] * 0.006, -14, 14))   # leans into the movement and swings back
        tilt += (lean - tilt) * (1 - np.exp(-dt / 0.07))
        press += ((1.0 if now - clicked < 0.09 else 0.0) - press) * (1 - np.exp(-dt / 0.035))
        shown += ((1.0 if glide is not None or now - used < STAY else 0.0) - shown) * (1 - np.exp(-dt / 0.12))
        spot = np.floor(here)
        over.at.x, over.at.y = int(spot[0]) - MID, int(spot[1]) - MID
        since = (now - clicked) / 0.45
        over.paint(frame(*(here - spot), tilt, 1 - 0.14 * press, shown, since if since < 1 else None, 0.85 + 0.15 * np.sin(now * 2.6)))


if __name__ == "__main__":
    main()
