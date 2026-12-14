"""External host and server bridges for astrbot_plugin_map_companion."""

if "." in __package__:
    from ..core import diagnostics
else:
    from core import diagnostics

# Install the pooled aiohttp/httpx transport into the pure-stdlib ``core.proxy_config``
# FIRST so every bridge/runtime HTTP fetch keeps the exact pre-split pooling behaviour.
from .http_transport import AiohttpHttpTransport, install_default_http_transport

install_default_http_transport()

from .companion_bridge import CompanionBridge  # noqa: E402
from .memory_bridge import MemoryBridge  # noqa: E402
from .tunnel import QuickTunnelManager  # noqa: E402
from .web_server import MapWebServer  # noqa: E402

__all__ = [
    "diagnostics",
    "AiohttpHttpTransport",
    "CompanionBridge",
    "MemoryBridge",
    "QuickTunnelManager",
    "MapWebServer",
    "install_default_http_transport",
]
