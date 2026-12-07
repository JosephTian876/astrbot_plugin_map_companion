"""Framework-neutral HTTP transport layer for astrbot_plugin_map_companion.

``transport.http_router`` owns the ONE declarative route table that both the standalone
``aiohttp`` server (``bridges/web_server.py``) and the AstrBot Dashboard bridge
(``main.py`` -> ``register_web_api``) register from. Nothing in this package imports
``aiohttp``, ``quart`` or ``starlette``.
"""
