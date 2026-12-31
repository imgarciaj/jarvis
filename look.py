"""What Jarvis looks like: one small instrument ring of light, floating on the desktop (no window frame)."""
import ctypes
from ctypes import wintypes as w
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SIZE, C = 112, 56                                                    # the ring as it floats on the desktop
DRAW, MID, R = 156, 78, 38                                             # picture size, its centre, radius of the main ring
TINT = dict(idle=(70, 185, 225), listening=(70, 255, 140), thinking=(130, 165, 255), working=(80, 190, 245), talking=(90, 215, 250), muted=(255, 84, 92))
FAR = np.hypot(np.arange(DRAW)[None] - MID, np.arange(DRAW)[:, None] - MID)
GLASS = (np.clip(R + 33 - FAR, 0, 1) * 0.74).astype(np.float32)      # dark glass behind it: readable on white, and clickable
HEART = np.exp(-(FAR / 6) ** 2).astype(np.float32), np.exp(-(FAR / 17) ** 2).astype(np.float32)


def microphone(off):
    img = Image.new("L", (DRAW * 4, DRAW * 4))
    d, box = ImageDraw.Draw(img), lambda *v: [(MID + x) * 4 for x in v]
    d.rounded_rectangle(box(-4.5, -13, 4.5, 3), 18, outline=255, width=8)
    d.arc(box(-9, -9, 9, 8), 0, 180, fill=255, width=8)
    d.line(box(0, 8, 0, 13), fill=255, width=8)
    d.line(box(-5, 13, 5, 13), fill=255, width=8)
    if off:
        d.line(box(-12, -13, 12, 13), fill=0, width=26)
        d.line(box(-12, -13, 12, 13), fill=255, width=8)
    return np.asarray(img.resize((DRAW, DRAW), Image.LANCZOS), np.float32) / 255


MIC, MIC_OFF = microphone(False), microphone(True)


def spokes(img, angles, inner, outer, bright):
    c, s = np.cos(angles), np.sin(angles)
    ends = np.stack([np.c_[MID + c * inner, MID + s * inner], np.c_[MID + c * outer, MID + s * outer]], 1)
    cv2.polylines(img, list(np.rint(ends * 16).astype(np.int32)), False, bright, 1, cv2.LINE_AA, 4)


def arc(img, radius, start, sweep, bright, thick=1):
    a = np.linspace(start, start + sweep, max(8, int(sweep * radius / 3)))
    pts = np.rint(np.c_[MID + np.cos(a) * radius, MID + np.sin(a) * radius] * 16).astype(np.int32)
    cv2.polylines(img, [pts], False, bright, thick, cv2.LINE_AA, 4)


def power_button():
    """The off button at the lower right of the ring: a red disc with the power sign."""
    k = 8
    img = Image.new("RGBA", (SIZE * k, SIZE * k))
    d, (x, y), r = ImageDraw.Draw(img), (OFF[0] * k, OFF[1] * k), (OFF[2] - 1) * k
    d.ellipse((x - r, y - r, x + r, y + r), fill=(200, 38, 48, 255), outline=(255, 170, 170, 255), width=k)
    s = 5 * k
    d.arc((x - s, y - s, x + s, y + s), -50, 230, fill="white", width=int(1.7 * k))
    d.line((x, y - 6.5 * k, x, y - 0.5 * k), fill="white", width=int(1.7 * k))
    a = np.asarray(img.resize((SIZE, SIZE), Image.LANCZOS), np.float32)
    return np.dstack([a[..., 2::-1] * a[..., 3:] / 255, a[..., 3]])


OFF = (97, 97, 12)                                         # centre and radius, in the window
POWER = power_button()


def with_power(picture, shown):
    """The off button laid over a finished picture. shown runs 0..1."""
    if shown < 0.01:
        return picture
    top = POWER * shown
    return (top + picture * (1 - top[..., 3:] / 255)).astype(np.uint8)


def frame(t, turn, level, show, tint, icon=0.0, off=0.0, lamp=0.0):
    """Premultiplied BGRA picture. turn: rotation so far, level: loudness, show: resting .. awake, icon: how far the microphone
    has faded in, off: how far it is crossed out, lamp: the listening light. All but t and turn run 0..1, so every change can flow."""
    img = np.zeros((DRAW, DRAW), np.uint8)
    arc(img, R, 0, 2 * np.pi, 150)
    spokes(img, np.arange(60) * np.pi / 30 + turn * 0.12, R - 5, R - 3, 80)
    spokes(img, np.arange(12) * np.pi / 6 + turn * 0.12, R - 8, R - 3, 170)
    for k in range(3):
        arc(img, R - 13, -turn * 1.3 + k * 2.094, 1.25, 140)
    for k in (0, np.pi):
        arc(img, R + 27, turn + k, 1.0, 150)
        arc(img, R + 27, turn + k + 1.25, 0.12, 235, 2)
    a = np.arange(72) * np.pi / 36
    bars = np.abs(np.sin(a * 3 + t * 5) * 0.5 + np.sin(a * 5 - t * 7.3) * 0.3 + np.sin(a * 8 + t * 4.1) * 0.2)
    spokes(img, a, R + 4, R + 5.5 + bars * 22 * level, 200)
    lines = img.astype(np.float32) / 255
    if lamp > 0.01:                                                  # a solid band: he can hear you
        band = np.zeros((DRAW, DRAW), np.uint8)
        arc(band, R, 0, 2 * np.pi, 255, 4)
        lines = np.maximum(lines, band.astype(np.float32) / 255 * lamp)
    heart = (HEART[0] * (0.55 + 0.6 * level) + HEART[1] * (0.15 + 0.5 * level)) * (1 - icon) + (MIC * (1 - off) + MIC_OFF * off) * 1.3 * icon
    light = lines + cv2.GaussianBlur(lines, (0, 0), 4) * 0.6 + heart
    awake = max(0.42 + 0.58 * show, 0.42 + 0.4 * icon)
    light = np.clip(light * awake, 0, 2)[..., None]
    rgb = np.clip(light * (np.asarray(tint, np.float32) / 255) + np.clip(light - 0.75, 0, 1) * 0.5, 0, 1)
    alpha = np.maximum(rgb.max(2), GLASS * (0.55 + 0.45 * awake))
    return cv2.resize((np.dstack([rgb[..., ::-1], alpha]) * 255).astype(np.uint8), (SIZE, SIZE), interpolation=cv2.INTER_AREA)


def flow(picture, dx, dy, vx, vy):
    """Shift by part of a pixel and stretch a little along the direction of travel, like a drop of liquid."""
    speed = float(np.hypot(vx, vy))
    pull = 0.13 * (1 - np.exp(-speed / 900))
    if speed < 1 and abs(dx) + abs(dy) < 0.01:
        return picture
    ux, uy = (vx / speed, vy / speed) if speed > 1 else (1, 0)
    along, across = 1 + pull * 0.35, 1 - pull                         # it slims more than it lengthens, so it stays inside the picture
    m = np.array([[across + (along - across) * ux * ux, (along - across) * ux * uy], [(along - across) * ux * uy, across + (along - across) * uy * uy]])
    move = np.array([C + dx, C + dy]) - m @ (C, C)
    return cv2.warpAffine(picture, np.c_[m, move], (SIZE, SIZE), flags=cv2.INTER_LINEAR)


CAP_W, CAP_H = 400, 62
FONT = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 15)


def caption(text, right, tint):
    """A small dark label with up to two lines. right: it sits against the ring on its right."""
    img = Image.new("RGBA", (CAP_W, CAP_H))
    d, lines = ImageDraw.Draw(img), [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if d.textlength(longer, FONT) <= CAP_W - 34:
            lines[-1] = longer
        elif len(lines) == 2:
            lines[-1] = lines[-1].rstrip(" .,") + "..."
            break
        else:
            lines.append(word)
    wide, tall = max(d.textlength(line, FONT) for line in lines) + 28, 20 * len(lines) + 14
    x, y = CAP_W - wide - 2 if right else 2, (CAP_H - tall) / 2
    d.rounded_rectangle((x, y, x + wide, y + tall), 12, fill=(8, 14, 20, 226), outline=(*tint, 150))
    for n, line in enumerate(lines):
        d.text((x + 14, y + 5 + 20 * n), line, (236, 244, 248, 255), FONT)
    a = np.asarray(img, np.float32)
    return np.dstack([a[..., 2::-1] * a[..., 3:] / 255, a[..., 3]]).astype(np.uint8)


class BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]


class Overlay:
    """Paints frames onto a see-through layer that never takes the keyboard."""

    def __init__(self, hwnd, x, y, size=(SIZE, SIZE)):
        self.u, self.g = u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        g.CreateCompatibleDC.restype = g.CreateDIBSection.restype = g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p] * 2
        g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.DWORD]
        u.UpdateLayeredWindow.argtypes = [w.HWND] + [ctypes.c_void_p] * 5 + [w.DWORD, ctypes.c_void_p, w.DWORD]
        self.hwnd, self.at, self.size = hwnd, w.POINT(x, y), size
        self.through(False)
        head = (ctypes.c_uint32 * 10)(40, size[0], ctypes.c_uint32(-size[1]).value, 1 | 32 << 16)
        self.bits = ctypes.c_void_p()
        self.dc = g.CreateCompatibleDC(None)
        g.SelectObject(self.dc, g.CreateDIBSection(self.dc, head, 0, ctypes.byref(self.bits), None, 0))
        self.hidden = u.SetWindowDisplayAffinity(hwnd, 0x11)                    # keep it out of Claude's screenshots

    def through(self, yes):
        """Layered, no taskbar entry, never focused; when yes, clicks land on whatever is underneath."""
        self.u.SetWindowLongW(self.hwnd, -20, self.u.GetWindowLongW(self.hwnd, -20) & ~0x20 | 0x08080088 | (0x20 if yes else 0))

    def paint(self, bgra, opacity=1.0):
        ctypes.memmove(self.bits, bgra.tobytes(), len(bgra.tobytes()))
        ref = ctypes.byref
        return self.u.UpdateLayeredWindow(self.hwnd, None, ref(self.at), ref(w.SIZE(*self.size)), self.dc, ref(w.POINT(0, 0)), 0, ref(BLEND(0, 0, int(255 * opacity), 1)), 2)
