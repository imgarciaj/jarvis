"""The text the user has highlighted, in whatever app is in front."""
import ctypes, pathlib, subprocess, time
from ctypes import wintypes as w

HERE = pathlib.Path(__file__).parent
u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
u.GetClipboardData.restype = u.SetClipboardData.restype = k.GlobalAlloc.restype = k.GlobalLock.restype = ctypes.c_void_p
u.SetClipboardData.argtypes = [w.UINT, ctypes.c_void_p]
k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [ctypes.c_void_p]
k.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]


def clipboard(new=None):
    """Read the clipboard text, or replace it."""
    for _ in range(20):
        if u.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        if new is None:
            h = u.GetClipboardData(13)
            if not h:
                return ""
            text = ctypes.wstring_at(k.GlobalLock(h))
            k.GlobalUnlock(h)
            return text
        u.EmptyClipboard()
        if new:
            raw = (new + "\0").encode("utf-16-le")
            h = k.GlobalAlloc(2, len(raw))
            ctypes.memmove(k.GlobalLock(h), raw, len(raw))
            k.GlobalUnlock(h)
            u.SetClipboardData(13, h)
    finally:
        u.CloseClipboard()


def selected():
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "selection.ps1")],
                         capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000, timeout=15).stdout.decode("utf-8", "replace").strip()
    if out:
        return out
    import hands                                           # the app does not say: copy it, then put the clipboard back
    if u.CountClipboardFormats() and not u.IsClipboardFormatAvailable(13):
        return ""                                          # a copied file or picture could not be put back
    before, count = clipboard(), u.GetClipboardSequenceNumber()
    try:
        hands.press("ctrl+c")                              # refused in command windows, where it would stop a program
    except hands.Refused:
        return ""
    for _ in range(25):
        time.sleep(0.02)
        if u.GetClipboardSequenceNumber() != count:
            time.sleep(0.05)
            text = clipboard()
            clipboard(before)
            return text.strip()
    return ""
