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
        self._public_url: str = ""
        self._last_error: str = ""
        self._local_url: str = ""

    @staticmethod
    def find_binary() -> str | None:
        return shutil.which("cloudflared") or shutil.which("cloudflared.exe")

    def status(self) -> dict[str, Any]:
        running = self._proc is not None and self._proc.returncode is None
        return {
            "enabled": self.enabled,
            "binary_available": self.find_binary() is not None,
            "running": running,
            "local_url": self._local_url,
            "public_url": self._public_url if running else "",
            "last_error": self._last_error,
        }

    async def start(self, local_url: str, *, wait_seconds: float = 10.0) -> dict[str, Any]:
        if not self.enabled:
            self._last_error = "公网临时隧道未启用（enable_quick_tunnel=false），请先在插件配置中显式开启。"
            return self.status()

        if self._proc is not None and self._proc.returncode is None:
            return self.status()

        binary = self.find_binary()
        if not binary:
            self._last_error = "未检测到 cloudflared 可执行文件，请先安装 cloudflared 或使用局域网地址。"
            return self.status()

        self._local_url = local_url
        self._public_url = ""
        self._last_error = ""
        url_ready = asyncio.Event()

        try:
            self._proc = await asyncio.create_subprocess_exec(
                binary,
                "tunnel",
                "--no-autoupdate",
                "--url",
                local_url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except Exception as exc:
            self._last_error = f"启动 cloudflared 失败: {exc}"
            self._proc = None
            return self.status()

        async def _read_logs() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            try:
                while True:
                    raw = await self._proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="ignore")
                    match = _TRYCLOUDFLARE_RE.search(line)
                    if match and not self._public_url:
                        self._public_url = match.group(0)
                        url_ready.set()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                diagnostics.logger.debug("cloudflared log reader ended: %s", type(exc).__name__)

        self._reader_task = asyncio.create_task(_read_logs(), name="map_companion_tunnel_reader")
        try:
            await asyncio.wait_for(url_ready.wait(), timeout=max(1.0, float(wait_seconds)))
        except asyncio.TimeoutError:
            if not self._public_url:
                self._last_error = "等待 trycloudflare 公网地址超时，隧道仍在后台尝试连接。"

        return self.status()

    async def stop(self) -> dict[str, Any]:
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            self._reader_task = None

        if self._proc is not None:
            try:
                if self._proc.returncode is None:
                    self._proc.terminate()
                    try:
                        await asyncio.wait_for(self._proc.wait(), timeout=3.0)
                    except asyncio.TimeoutError:
                        self._proc.kill()
            except Exception as exc:
                diagnostics.logger.debug("Stopping cloudflared warning: %s", type(exc).__name__)
            self._proc = None

        self._public_url = ""
        return self.status()
