"""Desktop release checks, JVM measurements and memory budgeting."""
import hashlib
import os
import re
import tempfile
import threading
import time
from pathlib import Path

import psutil
import requests

REPO = "wuhuangom/mc-quick-server"
RELEASES = f"https://github.com/{REPO}/releases"
GIB = 1024 ** 3


def version_tuple(tag):
    if not re.fullmatch(r"v?\d{1,6}\.\d{1,6}(?:\.\d{1,6})?", tag):
        raise ValueError("无法识别正式版版本号")
    parts = tuple(map(int, tag.lstrip("v").split(".")))
    return parts + (0,) * (3 - len(parts))


def check_release(current):
    response = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest",
                            headers={"Accept": "application/vnd.github+json",
                                     "User-Agent": "MC-Quick-Server/" + current}, timeout=(4, 8))
    if response.status_code in (403, 429):
        raise ValueError("GitHub 请求受限，请稍后重试")
    response.raise_for_status()
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError("GitHub 响应格式异常")
    if data.get("draft") or data.get("prerelease"):
        raise ValueError("暂未找到正式版")
    tag = data["tag_name"]
    newer = version_tuple(tag) > version_tuple(current)
    name = f"MC-Quick-Server-{tag}.exe"
    asset = next((a for a in data.get("assets", []) if a.get("name") == name), {})
    digest = asset.get("digest") or ""
    if not digest:
        m = re.search(r"SHA-256[：:]\s*`?([a-fA-F0-9]{64})`?", data.get("body") or "")
        if m:
            digest = "sha256:" + m.group(1)
    size = asset.get("size", 0)
    ready = newer and 0 < size <= 512 * 1024**2 and bool(re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest))
    return dict(ok=True, latest=tag, newer=newer, notes=(data.get("body") or "")[:4000],
                ready=ready, digest=digest[7:].lower() if ready else "", size=size, name=name)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_release(info, destination, progress=None, cancel_event=None):
    tag = info["latest"]
    version_tuple(tag)
    name = f"MC-Quick-Server-{tag}.exe"
    if not info["ready"] or info["name"] != name:
        raise ValueError("未找到可校验的正式版附件")
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / name
    if target.exists():
        if _sha256_file(target) == info["digest"]:
            if progress is not None and info["size"] > 0:
                progress(100.0, info["size"], info["size"])
            return target
        raise ValueError("目标目录中已有同名文件，请先移走该文件")
    sha = hashlib.sha256()
    total = 0
    url = f"{RELEASES}/download/{tag}/{name}"
    with tempfile.NamedTemporaryFile(dir=destination, suffix=".part", delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        with requests.get(url, stream=True, timeout=(6, 25)) as response, partial.open("wb") as out:
            response.raise_for_status()
            for chunk in response.iter_content(256 * 1024):
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("已取消更新下载")
                total += len(chunk)
                if total > info["size"]:
                    raise ValueError("下载大小异常")
                sha.update(chunk)
                out.write(chunk)
                if progress is not None and info["size"] > 0:
                    progress(round(total * 100.0 / info["size"], 1), total, info["size"])
        if total != info["size"] or sha.hexdigest() != info["digest"]:
            raise ValueError("文件不完整或 SHA-256 校验失败")
        for attempt in range(8):
            try:
                partial.rename(target)
                return target
            except PermissionError:
                if target.exists() or attempt == 7:
                    raise
                time.sleep(0.25)
    finally:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass


def memory_plan(version, reserved=0, server_active=False, client_active=False):
    mem = psutil.virtual_memory()
    total, available = mem.total / GIB, mem.available / GIB
    modern = not re.match(r"^(?:[abc]|rd-|inf-|1\.(?:[0-9]|1[0-6])(?:[.-]|$)|(?:1[1-9]|20)w\d{2})", version or "")
    budget = max(0, int(available - reserved - max(1.5, total * .12)))
    min_srv = 2 if modern and budget >= 2 else 1
    server = min(6 if modern else 3, max(min_srv, budget if client_active else budget // 2))
    client = min(8 if modern else 4, max(1, budget if server_active else budget - server))
    return dict(total=round(total, 1), available=round(available, 1), server=server, client=client,
                budget=budget, low=budget < (2 if server_active or client_active else 4))


class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._folder = None
        self.process = None
        self.size = None
        self.next_scan = 0

    def invalidate(self):
        with self.lock:
            self.next_scan = 0

    def _scan(self, folder):
        try:
            with self._scan_lock:
                size = 0
                if folder.exists():
                    for root, dirs, files in os.walk(folder):
                        for name in files:
                            try:
                                size += (Path(root) / name).stat().st_size
                            except OSError:
                                continue
                    self.size = size
                else:
                    self.size = None
        finally:
            self.next_scan = time.monotonic() + 60

    def sample(self, pid, folder):
        with self.lock:
            if self._folder != folder:
                self._folder = folder
                self.size = None
                self.next_scan = 0
            if time.monotonic() >= self.next_scan:
                self.next_scan = float("inf")
                threading.Thread(target=self._scan, args=(folder,), daemon=True).start()
            result = dict(world=self.size, cpu=None, rss=None, uptime=None)
            if not pid:
                self.process = None
                return result
            try:
                new = not self.process or self.process.pid != pid or not self.process.is_running()
                if new:
                    self.process = psutil.Process(pid)
                p = self.process
                cpu = p.cpu_percent(None) / (psutil.cpu_count() or 1)
                result.update(cpu=None if new else round(min(100, cpu), 1),
                              rss=p.memory_info().rss, uptime=max(0, int(time.time() - p.create_time())))
            except (psutil.Error, OSError):
                self.process = None
            return result


class InstanceGuard:
    """A per-profile mutex and wake event, released by Windows even after a crash."""
    def __init__(self, profile):
        import ctypes
        from ctypes import wintypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel = self.kernel
        kernel.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        name = "Local\\MCQuickServer-" + hashlib.sha256(str(profile.resolve()).casefold().encode()).hexdigest()[:24]
        self.event = kernel.CreateEventW(None, False, False, name + "-wake")
        if not self.event:
            raise ctypes.WinError(ctypes.get_last_error())
        self.mutex = kernel.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if not self.mutex:
            raise ctypes.WinError(err)
        self.primary = err != 183
        if not self.primary:
            kernel.SetEvent(self.event)

    def watch(self, wake):
        while self.kernel.WaitForSingleObject(self.event, 0xffffffff) == 0:
            try:
                wake()
            except Exception:
                pass


def window_bounds(saved, default):
    if not isinstance(saved, list) or len(saved) != 4 or not all(type(i) is int for i in saved):
        return default
    x, y, width, height = saved
    if not 980 <= width <= 10000 or not 650 <= height <= 10000:
        return default
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        # Check the title bar directly (WinForms uses physical pixels under Per-Monitor V2 DPI).
        point = wintypes.POINT(x + max(40, min(width - 40, width // 2)), y + 20)
        if not user32.MonitorFromPoint(point, 0):
            return default
    return x, y, width, height
