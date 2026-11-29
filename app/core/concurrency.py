"""跨 Gunicorn worker 并发控制工具（4C4G 双 worker 预算护栏）。

Linux 生产环境叠加线程锁 + fcntl.flock 文件锁：
- 进程内用 threading.Lock 互斥；
- 跨 worker 进程用内核级 flock 文件锁互斥（worker 崩溃或 SIGKILL 时内核自动释放，无僵死锁、零外部服务依赖）；
- Windows 开发环境无 fcntl，自动降级为进程内 threading.Lock。
"""
import os
import threading
from contextlib import asynccontextmanager, contextmanager
from typing import Optional

from fastapi.concurrency import run_in_threadpool

try:
    import fcntl
except ImportError:  # Windows 等非 POSIX 平台
    fcntl = None  # type: ignore[assignment]


class CrossProcessLock:
    """线程 + 跨进程文件互斥锁，支持同步 with 与异步 async with。"""

    def __init__(self, name: str, lock_dir: Optional[str] = None):
        safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in name)
        base_dir = lock_dir or os.path.abspath(
            "/app/temp/.locks" if os.path.exists("/app/temp") else "./temp/.locks"
        )
        self.lock_path = os.path.join(base_dir, f"{safe_name}.lock")
        self._thread_lock = threading.Lock()

    def _acquire(self):
        self._thread_lock.acquire()
        fd = None
        try:
            if fcntl is not None:
                os.makedirs(os.path.dirname(self.lock_path), exist_ok=True)
                fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
            return fd
        except Exception:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._thread_lock.release()
            raise

    def _release(self, fd) -> None:
        try:
            if fd is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
        finally:
            self._thread_lock.release()

    def __enter__(self):
        self._active_fd = self._acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        fd = getattr(self, "_active_fd", None)
        self._active_fd = None
        self._release(fd)
        return False

    @contextmanager
    def acquire(self):
        fd = self._acquire()
        try:
            yield self
        finally:
            self._release(fd)

    @asynccontextmanager
    async def async_acquire(self):
        fd = await run_in_threadpool(self._acquire)
        try:
            yield self
        finally:
            await run_in_threadpool(self._release, fd)
