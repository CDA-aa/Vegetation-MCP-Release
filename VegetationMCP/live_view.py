"""Local SpeedTree 10 camera bridge. Window-only capture and targeted navigation."""

import ctypes
import hashlib
import io
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from PIL import Image, ImageGrab


@contextmanager
def _dpi():
    if os.name != "nt":
        raise RuntimeError("Live viewport requires Windows")
    api = ctypes.windll.user32.SetThreadDpiAwarenessContext
    api.argtypes = [ctypes.c_void_p]
    api.restype = ctypes.c_void_p
    old = api(-4)
    if not old:
        raise RuntimeError("Unable to establish per-monitor DPI coordinates")
    try:
        yield
    finally:
        api(old)


def _modeler(pid):
    import win32api

    exe = Path(os.environ["DCC_MCP_SPEEDTREE_EXECUTABLE"]).resolve(strict=True)
    if exe.name.lower() != "speedtree_modeler.exe":
        return False
    handle = win32api.OpenProcess(0x1000, False, pid)
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(buf))
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
            ctypes.c_void_p(int(handle)), 0, buf, ctypes.byref(size)
        )
        return bool(ok) and exe.samefile(buf.value)
    finally:
        handle.Close()


def _guard(pid, hwnd):
    import win32gui as w
    import win32process as wp

    if not hwnd or not pid or not w.IsWindow(hwnd) or wp.GetWindowThreadProcessId(hwnd)[1] != pid:
        raise ValueError("Expired Modeler window")
    if not (
        w.GetWindowText(hwnd).lstrip().startswith("SpeedTree")
        and w.GetClassName(hwnd).startswith("Qt")
        and _modeler(pid)
    ):
        raise ValueError("Target must be the configured SpeedTree Modeler")
    if not w.IsWindowVisible(hwnd) or w.IsIconic(hwnd) or not w.IsWindowEnabled(hwnd):
        raise ValueError("Modeler is hidden, minimized or disabled")
    windows = []

    def collect(h, _):
        if h != hwnd and w.IsWindowVisible(h) and wp.GetWindowThreadProcessId(h)[1] == pid:
            windows.append(h)

    w.EnumWindows(collect, None)
    if windows:
        raise ValueError("Another Modeler window or dialog is visible")
    return w.GetClientRect(hwnd)[2:]


def locate(image):
    """Find the central sky band and panel edges of the standard dark UI."""
    w, h = image.size
    if w < 640 or h < 400:
        raise ValueError("Window too small")
    a = np.asarray(image)
    strip = a[: h // 2].astype(np.int16)
    r, g, b = strip.transpose(2, 0, 1)
    sky = (b - r > 42) & (b > 155) & (g - r > 18)
    good = np.where(sky.sum(axis=1) > w * 0.40)[0]
    if len(good) < 20:
        raise ValueError("Cannot identify a standard sky viewport")
    top = int(good[0])
    cols = np.flatnonzero(sky[top : top + 24].sum(0) >= 16)
    runs = np.split(cols, np.flatnonzero(np.diff(cols) > max(5, w // 40)) + 1)
    longest = max(runs, key=len)
    if len(longest) < w * 0.38:
        raise ValueError("Sky band interrupted")
    left, right = int(longest[0]), int(longest[-1]) + 1
    if not (h * 0.025 < top < h * 0.38 and left < w / 2 < right):
        raise ValueError("Ambiguous viewport location")
    body = a[:, left + 10 : right - 10]
    lines = np.where((body.max(2) < 88).mean(1) > 0.87)[0]
    ends = lines[lines > top + 100]
    bottom = int(ends[0]) if len(ends) else h
    if bottom - top < h * 0.45 or not np.any((lines < top) & (lines >= top - 5)):
        raise ValueError("Cannot confirm viewport borders")
    return (left, top, right, bottom)


def _grab(pid, hwnd):
    wh = _guard(pid, hwnd)
    image = ImageGrab.grab(window=hwnd)
    if image.size != wh or wh != _guard(pid, hwnd):
        raise ValueError("Modeler moved or resized, recapture")
    return image


def _packed(x, y):
    if not (-32768 <= x < 32768 and -32768 <= y < 32768):
        raise ValueError("Coordinate out of range")
    val = (x & 65535) | ((y & 65535) << 16)
    return ctypes.c_int32(val).value


def _safe_drag(img, rect, dx, dy):
    left, t, r, b = rect
    width, height = r - left, b - t
    if abs(dx) > width * 0.24 or abs(dy) > height * 0.22:
        raise ValueError("Drag too large")
    for fy in (0.19, 0.27, 0.37, 0.47, 0.58):
        for fx in (0.35, 0.65, 0.25, 0.75, 0.5):
            x, y = left + round(width * fx), t + round(height * fy)
            if not (
                left + 0.13 * width < min(x, x + dx)
                and max(x, x + dx) < r - 0.13 * width
                and t + 0.11 * height < min(y, y + dy)
                and max(y, y + dy) < b - 0.12 * height
            ):
                continue
            a = np.array(img.crop((x - 14, y - 14, x + 15, y + 15)), dtype=np.int16)
            if (
                (a[:, :, 2] - a[:, :, 0]).min() > 40
                and a[:, :, 2].min() > 150
                and np.ptp(a, axis=(0, 1)).max() < 12
            ):
                return x, y
    raise ValueError("No blank sky at a safe drag origin. Frame the entire tree first.")


def _idle():
    import win32api

    if any(win32api.GetAsyncKeyState(i) & 0x8000 for i in (1, 2, 4, 16, 17, 18)):
        raise ValueError("Release mouse buttons and modifiers before navigation")


def _input(pid, hwnd, img, rect, mode, dx=0, dy=0, ticks=0):
    import win32con as c
    import win32gui as w

    _idle()
    if w.GetForegroundWindow() != hwnd or _guard(pid, hwnd) != img.size:
        raise ValueError("Window changed")
    if mode == "zoom":
        if not 1 <= abs(ticks) <= 3 or dx or dy:
            raise ValueError("Use 1 to 3 signed wheel steps")
        left, t, r, b = rect
        pt = ((left + r) // 2, (t + b) // 2)
        lp = _packed(*w.ClientToScreen(hwnd, pt))
        for _ in range(abs(ticks)):
            if w.GetForegroundWindow() != hwnd:
                raise ValueError("Focus changed during zoom")
            w.PostMessage(
                hwnd, c.WM_MOUSEWHEEL, ctypes.c_int32((120 if ticks > 0 else -120) << 16).value, lp
            )
            time.sleep(0.06)
        return
    if mode not in ("orbit", "pan") or ticks or not 8 <= max(abs(dx), abs(dy)) <= 300:
        raise ValueError("Use an 8..300 pixel drag for orbit or pan")
    x, y = _safe_drag(img, rect, dx, dy)
    if mode == "orbit":
        down, up, key = c.WM_LBUTTONDOWN, c.WM_LBUTTONUP, c.MK_LBUTTON
    else:
        down, up, key = c.WM_MBUTTONDOWN, c.WM_MBUTTONUP, c.MK_MBUTTON
    count = max(5, max(abs(dx), abs(dy)) // 8)
    point = _packed(x, y)
    w.PostMessage(hwnd, c.WM_MOUSEMOVE, 0, point)
    time.sleep(0.04)
    w.PostMessage(hwnd, down, key, point)
    try:
        for i in range(1, count + 1):
            time.sleep(0.014)
            if w.GetForegroundWindow() != hwnd:
                raise ValueError("Focus changed during drag")
            point = _packed(x + round(dx * i / count), y + round(dy * i / count))
            w.PostMessage(hwnd, c.WM_MOUSEMOVE, key, point)
    finally:
        w.PostMessage(hwnd, up, 0, point)


def _activate(pid, hwnd):
    import win32gui as w

    _guard(pid, hwnd)
    if w.GetForegroundWindow() == hwnd:
        return True
    _idle()
    try:
        w.SetForegroundWindow(hwnd)
    except w.error:
        pass
    for _ in range(10):
        time.sleep(0.08)
        if w.GetForegroundWindow() == hwnd:
            time.sleep(0.15)
            return w.GetForegroundWindow() == hwnd
    return False


def _frame(pid, hwnd, img, rect):
    import win32con as c
    import win32gui as w

    x, y = _safe_drag(img, rect, 0, 0)
    if _guard(pid, hwnd) != img.size or w.GetForegroundWindow() != hwnd:
        raise ValueError("Target lost focus")
    point = _packed(x, y)
    w.PostMessage(hwnd, c.WM_MOUSEMOVE, 0, point)
    time.sleep(0.04)
    for msg in (c.WM_LBUTTONDOWN, c.WM_LBUTTONDBLCLK):
        w.PostMessage(hwnd, msg, c.MK_LBUTTON, point)
        w.PostMessage(hwnd, c.WM_LBUTTONUP, 0, point)
        time.sleep(0.065)


def discover():
    import win32gui as w
    import win32process as wp

    windows = []

    def visit(h, _):
        try:
            if (
                w.IsWindowVisible(h)
                and w.GetWindowText(h).startswith("SpeedTree")
                and w.GetClassName(h).startswith("Qt")
            ):
                p = wp.GetWindowThreadProcessId(h)[1]
                if _modeler(p):
                    windows.append(
                        dict(
                            pid=p,
                            window_handle=h,
                            title=w.GetWindowText(h),
                            minimized=bool(w.IsIconic(h)),
                            foreground=w.GetForegroundWindow() == h,
                        )
                    )
        except (OSError, w.error):
            return

    with _dpi():
        w.EnumWindows(visit, None)
    return {
        "windows": windows,
        "message": "Capture first and check the document tab in the window preview.",
    }


def _token(pid, hwnd, img, rect):
    # Skip the animated statistics at the edges. Include the tab and toolbar.
    left, t, r, b = rect
    edge = (b - t) // 9
    h = hashlib.sha256(repr((pid, hwnd, img.size, rect)).encode())
    h.update(img.crop((left, 0, r, t)).tobytes())
    h.update(img.crop((left, t + edge, r, b - edge)).tobytes())
    return h.hexdigest()


def _delta(before, after):
    def sample(im):
        return np.array(im.convert("L").resize((320, 220)), dtype="i2")[25:-25, 12:-12]

    return round(float((np.abs(sample(before) - sample(after)) > 10).mean()), 6)


def _encode(img, width):
    small = img.copy()
    small.thumbnail((width, width), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def _save(img, path):
    dst = Path(path)
    if not dst.is_absolute() or dst.suffix.lower() != ".png" or ":" in dst.name or dst.is_symlink():
        raise ValueError("Use an unused absolute PNG path")
    with dst.open("xb") as f:
        img.save(f, format="PNG", compress_level=3)


def _report(pid, hwnd, img, rect, include_window, width):
    if not 480 <= width <= 1600:
        raise ValueError("Width must be 480..1600")
    crop = img.crop(rect)
    meta = dict(
        pid=pid,
        window_handle=hwnd,
        client_size=list(img.size),
        viewport_rect=list(rect),
        viewport_size=list(crop.size),
        frame_token=_token(pid, hwnd, img, rect),
        preview="window" if include_window else "viewport",
    )
    return meta, _encode(img if include_window else crop, width)


_lock = threading.Lock()


def capture(pid, hwnd, include_window=False, width=1100, save_path=None):
    with _lock, _dpi():
        img = _grab(pid, hwnd)
        try:
            rect = locate(img)
        except ValueError as exc:
            if not include_window or not 480 <= width <= 1600:
                raise
            if save_path is not None:
                _save(img, save_path)
            return dict(
                pid=pid, window_handle=hwnd, preview="window", frame_token=None, warning=str(exc)
            ), _encode(img, width)
        meta, png = _report(pid, hwnd, img, rect, include_window, width)
        if save_path is not None:
            _save(img if include_window else img.crop(rect), save_path)
            meta["file"] = str(save_path)
        return meta, png


def _settled(pid, hwnd, rect, delay):
    time.sleep(delay)
    before = _grab(pid, hwnd)
    for _ in range(4):
        time.sleep(0.09)
        after = _grab(pid, hwnd)
        if before.size != after.size:
            raise ValueError("Layout changed after input. Inspect the Modeler window.")
        if _delta(before.crop(rect), after.crop(rect)) < 0.001:
            return after, True
        before = after
    return before, False


def navigate(pid, hwnd, expected, mode, dx=0, dy=0, steps=0, width=1100):
    import win32gui as w

    if not 480 <= width <= 1600:
        raise ValueError("Width must be 480..1600")
    if mode not in ("orbit", "pan", "zoom", "frame"):
        raise ValueError("Unknown camera mode")
    if mode == "frame" and any((dx, dy, steps)):
        raise ValueError("Frame takes no motion values")
    if mode == "zoom" and (not 1 <= abs(steps) <= 3 or dx or dy):
        raise ValueError("Zoom: 1..3 steps in, -1..-3 out")
    if mode in ("orbit", "pan") and (steps or not 8 <= max(abs(dx), abs(dy)) <= 300):
        raise ValueError("Drag: 8..300 pixels")
    with _lock, _dpi():
        img = _grab(pid, hwnd)
        rect = locate(img)
        if _token(pid, hwnd, img, rect) != expected:
            raise ValueError("Stale frame or wrong document. Capture and inspect again.")
        if not _activate(pid, hwnd):
            paused = _grab(pid, hwnd)
            meta, png = _report(pid, hwnd, paused, locate(paused), False, width)
            meta.update(
                command_sent=False,
                observed_change=False,
                settled=False,
                frame_token=None,
                note="Paused before input. Bring the intended Modeler window to the foreground, capture and confirm the view again.",
            )
            return meta, png
        img = _grab(pid, hwnd)
        if locate(img) != rect or _token(pid, hwnd, img, rect) != expected:
            raise ValueError("Viewport changed on activation. Capture again.")
        if w.GetForegroundWindow() != hwnd:
            raise ValueError("Focus changed")
        if mode == "frame":
            _idle()
            _frame(pid, hwnd, img, rect)
        else:
            _input(pid, hwnd, img, rect, mode, dx, dy, -steps)
        after, stable = _settled(pid, hwnd, rect, 0.74 if mode == "frame" else 0.32)
        fraction = _delta(img.crop(rect), after.crop(rect))
        try:
            valid = locate(after) == rect
        except ValueError:
            valid = False
        meta, png = _report(pid, hwnd, after, rect, False, width)
        meta.update(
            mode=mode,
            changed_fraction=fraction,
            observed_change=fraction >= 0.002,
            settled=stable,
            viewport_confirmed=valid,
            command_sent=True,
        )
        if not valid or not stable:
            meta["frame_token"] = None
        if not meta["observed_change"]:
            meta["note"] = "No clear visual change. Check framing and navigation preferences."
        return meta, png
