"""Optional Cloudflare Quick Tunnel manager for zero-config mobile access."""

from __future__ import annotations

import asyncio
import re
import shutil
from typing import Any

from . import diagnostics

_TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


class QuickTunnelManager:
    """Manages an optional ``cloudflared tunnel --url`` child process."""

    def __init__(self, *, enabled: bool = False) -> None:
        self.enabled = bool(enabled)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[Any] | None = None
        self._start_task: asyncio.Task[None] | None = None
        self._stop_task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._stop_grace = 3.0
        self._public_url: str = ""
        self._last_error: str = ""
        self._local_url: str = ""

    @staticmethod
    def find_binary() -> str | None:
        return shutil.which("cloudflared") or shutil.which("cloudflared.exe")

    @property
    def stopping(self) -> bool:
        return bool(self._stop_task and not self._stop_task.done())

    def status(self) -> dict[str, Any]:
        running = self._proc is not None and self._proc.returncode is None
        return {
            "enabled": self.enabled,
            "binary_available": self.find_binary() is not None,
            "running": running,
            "starting": bool(self._start_task and not self._start_task.done() and not self.stopping),
            "stopping": self.stopping,
            "local_url": self._local_url if running else "",
            "public_url": self._public_url if running and not self.stopping else "",
            "last_error": self._last_error,
        }

    async def start(self, local_url: str, *, wait_seconds: float = 10.0) -> dict[str, Any]:
        if not self.enabled:
            self._last_error = "公网临时隧道未启用（enable_quick_tunnel=false），请先在插件配置中显式开启。"
            return self.status()

        if self.stopping:
            return self.status()
        if self._start_task is None or self._start_task.done():
            if self._proc is not None and self._proc.returncode is None:
                return self.status()
            self._ready = asyncio.Event()
            self._start_task = asyncio.create_task(
                self._launch(local_url, max(0.0, float(wait_seconds))), name="map_companion_tunnel_start"
            )
        await asyncio.shield(self._start_task)
        return self.status()

    async def _launch(self, local_url: str, wait_seconds: float) -> None:
        if self.stopping:
            return
        if self._reader_task:
            self._reader_task.cancel()
            await asyncio.gather(self._reader_task, return_exceptions=True)
            self._reader_task = None
        if self.stopping:
            return
        binary = self.find_binary()
        if not binary:
            self._last_error = "未检测到 cloudflared 可执行文件，请先安装 cloudflared 或使用局域网地址。"
            return

        self._local_url = local_url
        self._public_url = ""
        self._last_error = ""
        ready = self._ready

        try:
            proc = await asyncio.create_subprocess_exec(
                binary,
                "tunnel",
                "--no-autoupdate",
                "--url",
                local_url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            self._last_error = f"启动失败（{type(exc).__name__}）"
            self._proc = None
            return

        self._proc = proc
        if self.stopping:
            return
        self._reader_task = asyncio.create_task(
            self._read_logs(proc, ready), name="map_companion_tunnel_reader"
        )
        try:
            await asyncio.wait_for(ready.wait(), timeout=wait_seconds)
        except TimeoutError:
            if not self._public_url and proc.returncode is None and not self.stopping:
                self._last_error = "等待公网地址超时，仍在后台尝试连接。"

    async def _read_logs(self, proc: asyncio.subprocess.Process, ready: asyncio.Event) -> None:
        try:
            while proc.stdout is not None:
                raw = await proc.stdout.readline()
                if not raw or proc is not self._proc or self.stopping:
                    break
                match = _TRYCLOUDFLARE_RE.search(raw.decode("utf-8", errors="ignore"))
                if match and not self._public_url:
                    self._public_url = match.group(0)
                    self._last_error = ""
                    ready.set()
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.logger.debug("Log reader ended: %s", type(exc).__name__)
        finally:
            if proc is self._proc and not self.stopping and not self._public_url:
                self._last_error = "未取得公网地址。"
            ready.set()

    async def stop(self) -> dict[str, Any]:
        if not self.stopping:
            self._public_url = ""
            self._ready.set()
            self._stop_task = asyncio.create_task(self._shutdown(), name="map_companion_tunnel_stop")
        try:
            await asyncio.wait_for(asyncio.shield(self._stop_task), timeout=2 * self._stop_grace)
        except TimeoutError:
            if self.stopping:
                self._last_error = "尚未确认进程退出，正在清理。"
        return self.status()

    async def _shutdown(self) -> None:
        if self._start_task is not None:
            await self._start_task
            self._start_task = None
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=self._stop_grace)
            except (TimeoutError, OSError):
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except OSError as exc:
                        diagnostics.logger.debug("Exit signal failed: %s", type(exc).__name__)
                    await proc.wait()
        if self._reader_task:
            self._reader_task.cancel()
            await asyncio.gather(self._reader_task, return_exceptions=True)
            self._reader_task = None
        self._proc = None
        self._public_url = ""
        self._local_url = ""
        self._last_error = ""
