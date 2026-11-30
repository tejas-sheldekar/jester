"""Small Xlib queries through ctypes: user idle time (XScreenSaver extension) and the active window.

Opens its own display connection (separate from GTK's) and must be used from one thread only.
Every function degrades to None when the library, extension or display is missing.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
from typing import Optional


class _XSSInfo(ctypes.Structure):
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("eventMask", ctypes.c_ulong)]


def _load(name: str, fallback: str):
    path = ctypes.util.find_library(name) or fallback
    try:
        return ctypes.CDLL(path)
    except OSError:
        return None


class X11:
    def __init__(self, display: Optional[str] = None):
        self.dpy = None
        self.xss = None
        self.info = None
        self.root = 0
        self.atom_active = 0
        self.x = _load("X11", "libX11.so.6")
        if self.x is None:
            return
        x = self.x
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long,
                                         ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
        x.XGetWindowProperty.restype = ctypes.c_int
        x.XFree.argtypes = [ctypes.c_void_p]
        x.XFree.restype = ctypes.c_int
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x.XCloseDisplay.restype = ctypes.c_int
        disp = display if display is not None else os.environ.get("DISPLAY")
        if not disp:
            return
        dpy = x.XOpenDisplay(disp.encode())
        if not dpy:
            return
        self.dpy = dpy
        self.root = x.XDefaultRootWindow(dpy)
        self.atom_active = x.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", 0)
        xss = _load("Xss", "libXss.so.1")
        if xss is not None:
            try:
                xss.XScreenSaverQueryExtension.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                                           ctypes.POINTER(ctypes.c_int)]
                xss.XScreenSaverQueryExtension.restype = ctypes.c_int
                xss.XScreenSaverAllocInfo.argtypes = []
                xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XSSInfo)
                xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XSSInfo)]
                xss.XScreenSaverQueryInfo.restype = ctypes.c_int
                ev, er = ctypes.c_int(), ctypes.c_int()
                if xss.XScreenSaverQueryExtension(dpy, ctypes.byref(ev), ctypes.byref(er)):
                    info = xss.XScreenSaverAllocInfo()
                    if info:
                        self.xss, self.info = xss, info
            except AttributeError:
                pass

    def idle_seconds(self) -> Optional[float]:
        """Seconds since the last keyboard / mouse input, or None if unknown."""
        if not self.dpy or self.xss is None:
            return None
        if not self.xss.XScreenSaverQueryInfo(self.dpy, self.root, self.info):
            return None
        return self.info.contents.idle / 1000.0

    def active_window(self) -> Optional[int]:
        """_NET_ACTIVE_WINDOW of the root window (i3 keeps it current), 0 if none, None if unknown."""
        if not self.dpy or not self.atom_active:
            return None
        atype, afmt = ctypes.c_ulong(), ctypes.c_int()
        nitems, after = ctypes.c_ulong(), ctypes.c_ulong()
        prop = ctypes.c_void_p()
        XA_WINDOW = 33
        st = self.x.XGetWindowProperty(self.dpy, self.root, self.atom_active, 0, 1, 0, XA_WINDOW,
                                       ctypes.byref(atype), ctypes.byref(afmt), ctypes.byref(nitems),
                                       ctypes.byref(after), ctypes.byref(prop))
        if st != 0:
            return None
        try:
            if not prop.value or nitems.value < 1 or afmt.value != 32:
                return 0
            return int(ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong))[0])
        finally:
            if prop.value:
                self.x.XFree(prop)

    def close(self):
        if self.dpy:
            self.x.XCloseDisplay(self.dpy)
            self.dpy = None
