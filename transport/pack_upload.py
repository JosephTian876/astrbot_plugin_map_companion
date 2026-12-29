"""Shared, single-file pack ingestion for streaming and dashboard adapters."""
from __future__ import annotations

import asyncio
import inspect
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

from .http_core import Upload

try:
    from ..core.expansion_hub import MAX_IMPORT_ZIP_BYTES
except ImportError:
    from core.expansion_hub import MAX_IMPORT_ZIP_BYTES

CHUNK_BYTES = 65536
MAX_FORM_BYTES = 64 * 1024
MAX_IMPORT_BODY_BYTES = MAX_IMPORT_ZIP_BYTES + MAX_FORM_BYTES + 64 * 1024
Part = tuple[str, str | None, Callable[[int], Awaitable[bytes]]]


async def upload_io(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """A cancelled caller must not unlink a file while its worker still uses it."""
    job = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not job.cancelled():
            job.exception()
        raise


async def spool_pack(parts: AsyncIterator[Part], fields: tuple[str, ...], limit: int | None, directory: Path) -> Upload:
    """Hand off the closed file only after every part has passed validation."""
    upload = Upload()
    stream = None
    remaining = MAX_FORM_BYTES
    file_limit = min(MAX_IMPORT_ZIP_BYTES, limit) if limit is not None else MAX_IMPORT_ZIP_BYTES

    def open_spool() -> None:
        nonlocal stream
        directory.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(
            dir=directory, prefix=".upload_", suffix=".zip.upload", delete=False
        )

    def discard_spool() -> None:
        try:
            stream.close()
        finally:
            Path(stream.name).unlink(missing_ok=True)

    try:
        async for name, filename, read in parts:
            if not name or len(name) > 128:
                raise ValueError("拓展包表单字段缺失、重复或过长")
            if name in upload.fields:
                if name in ("scope", "scope_kind") and filename is None:
                    buf = bytearray()
                    while chunk := await read(CHUNK_BYTES):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise ValueError("拓展包表单文字超过 64 KiB 上限")
                        buf.extend(chunk)
                    prev_val = str(upload.fields.get(name) or "").strip().lower()
                    new_val = buf.decode().strip().lower()
                    if (prev_val and prev_val != "private") or (new_val and new_val != "private"):
                        upload.fields[name] = "group"
                        raise PermissionError("群聊模式下禁止导入拓展包。")
                raise ValueError("拓展包表单字段缺失、重复或过长")
            if name not in fields:
                if filename is not None or len(upload.fields) >= 16:
                    raise ValueError("拓展包表单只接受一个文件和有限的文字字段")
                buf = bytearray()
                remaining -= len(name.encode())
                while chunk := await read(CHUNK_BYTES):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("拓展包表单文字超过 64 KiB 上限")
                    buf.extend(chunk)
                upload.fields[name] = buf.decode().strip()
                continue
            if stream is not None:
                raise ValueError("每次只能上传一个拓展包")
            if filename and len(filename.encode()) > 1024:
                raise ValueError("拓展包文件名过长")
            await upload_io(open_spool)
            upload.filename = filename
            size = 0
            while chunk := await read(CHUNK_BYTES):
                size += len(chunk)
                if size > file_limit:
                    upload.too_large = True
                    return upload
                await upload_io(stream.write, chunk)
            if not size:
                raise ValueError("上传的拓展包压缩文件为空")
            await upload_io(stream.close)
        if stream is not None:
            upload.spool_path = Path(stream.name)
            upload.found = True
            stream = None
        return upload
    finally:
        if stream is not None:
            await upload_io(discard_spool)


def _items(mapping: Any):
    if mapping is None:
        return
    if callable(getattr(mapping, "lists", None)):
        for key, values in mapping.lists():
            for value in values:
                yield key, value
    elif callable(getattr(mapping, "multi_items", None)):
        yield from mapping.multi_items()
    else:
        items_fn = getattr(mapping, "items", None)
        yielded_multi: set[str] = set()
        if callable(items_fn):
            for key, value in items_fn():
                k_str = str(key)
                multi_vals = None
                for m_attr in ("getall", "getlist"):
                    m_fn = getattr(mapping, m_attr, None)
                    if callable(m_fn):
                        try:
                            multi_vals = m_fn(key)
                            break
                        except KeyError:
                            multi_vals = []
                            break
                        except Exception:
                            pass
                if isinstance(multi_vals, (list, tuple)):
                    if k_str not in yielded_multi:
                        yielded_multi.add(k_str)
                        for mv in multi_vals:
                            yield key, mv
                else:
                    yield key, value
        else:
            for sk in ("scope", "scope_kind"):
                for m_attr in ("getall", "getlist"):
                    m_fn = getattr(mapping, m_attr, None)
                    if callable(m_fn):
                        try:
                            vals = m_fn(sk)
                            if isinstance(vals, (list, tuple)):
                                for mv in vals:
                                    yield sk, mv
                                break
                        except Exception:
                            pass


def is_upload_file(value: Any) -> bool:
    """Detect Starlette/Quart uploaded file objects inside ``request.form()`` without stringifying them."""
    return (
        not isinstance(value, (str, bytes, bytearray))
        and callable(getattr(value, "read", None))
        and hasattr(value, "filename")
    )


async def dashboard_parts(request: Any) -> AsyncIterator[Part]:
    """Retain duplicate fields and stream uploaded files from Starlette ``form()`` or Quart ``files``."""
    for attr in ("form", "files"):
        source = getattr(request, attr, None)
        if callable(source):
            source = source()
        if inspect.isawaitable(source):
            source = await source
        for key, value in _items(source):
            if attr == "form" and not is_upload_file(value):
                if len(str(value)) > MAX_FORM_BYTES:
                    raise ValueError("拓展包表单文字超过 64 KiB 上限")
                raw = iter((str(value).encode(),))

                async def text_chunk(size: int, chunks=raw) -> bytes:
                    return next(chunks, b"")

                yield key, None, text_chunk
            else:
                async def read_chunk(size: int, read=value.read) -> bytes:
                    if inspect.iscoroutinefunction(read):
                        return await read(size)
                    result = await upload_io(read, size)
                    return await result if inspect.isawaitable(result) else result

                yield key, getattr(value, "filename", "") or "", read_chunk
