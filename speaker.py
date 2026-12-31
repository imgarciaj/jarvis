"""How loud this PC is playing right now (any app), read from Windows' own output meter."""
import ctypes
from ctypes import wintypes as w


def guid(text):
    g = (ctypes.c_ubyte * 16)()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), g)
    return g


def call(obj, index, *args):
    """Call method number `index` of a Windows COM object."""
    table = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    kinds = [ctypes.c_int if isinstance(a, int) and 0 <= a < 1000 else ctypes.c_void_p for a in args]
    failed = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[index])(obj, *args)
    if failed < 0:
        raise OSError(f"sound meter: {failed & 0xFFFFFFFF:#x}")


class Meter:
    """Make and use it in one thread. Follows the default output for as long as it exists."""

    def __init__(self):
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        finder, device, self.meter = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        ctypes.windll.ole32.CoCreateInstance(guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), None, 23,
                                             guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}"), ctypes.byref(finder))
        call(finder, 4, 0, 0, ctypes.addressof(device))
        kind = guid("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        call(device, 3, ctypes.addressof(kind), 23, None, ctypes.addressof(self.meter))

    def peak(self):
        value = ctypes.c_float()
        call(self.meter, 3, ctypes.addressof(value))
        return value.value
