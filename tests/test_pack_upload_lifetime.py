"""Pack uploads own one temporary file until the import worker finishes."""
from __future__ import annotations

import asyncio
import io
import os
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bridges.web_server import _read_multipart
from transport.handlers_core import packs_import
from transport.http_core import STANDALONE, NeutralRequest, RouterContext, Upload


class Part:
    def __init__(self, name, *parts):
        self.name = name
        self.filename = "bundle.zip" if name in ("file", "pack") else None
        self.chunks = iter(parts)

    async def read_chunk(self, size):
        part = next(self.chunks, b"")
        if isinstance(part, BaseException):
            raise part
        return part

    async def text(self):
        return (await self.read_chunk(65536)).decode()


async def receive(target, *parts, limit=4):
    async def reader():
        for part in parts:
            if isinstance(part, BaseException):
                raise part
            yield part

    request = SimpleNamespace(multipart=AsyncMock(return_value=reader()))
    return await _read_multipart(request, ("file", "pack"), limit, spool_dir=target)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [asyncio.CancelledError(), ConnectionResetError()])
async def test_disconnect_during_and_after_file_leaves_no_temp(tmp_path, failure):
    for parts in [(Part("file", b"x", failure),), (Part("file", b"zip"), failure)]:
        with pytest.raises(type(failure)):
            await receive(tmp_path, *parts)
        assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_pack_upload_rejects_duplicate_or_large_form_and_accepts_exact_limit(tmp_path):
    for parts in [
        (Part("file", b"x"), Part("pack", b"y")),
        (Part("file", b"x"), Part("pack_id", b"a"), Part("pack_id", b"b")),
        (Part("file", b"x"), Part("pack_id", b"a" * 65537)),
    ]:
        with pytest.raises(ValueError):
            await receive(tmp_path, *parts)
        assert not list(tmp_path.iterdir())
    large = await receive(tmp_path, Part("file", b"abcd", b"e"))
    assert large.too_large and not list(tmp_path.iterdir())
    ok = await receive(tmp_path, Part("file", b"ab", b"cd"), Part("pack_id", b"p"))
    assert ok.spool_path.read_bytes() == b"abcd"
    assert ok.fields == {"pack_id": "p"}
    ok.spool_path.unlink()


@pytest.mark.asyncio
async def test_parse_failure_never_retries_without_spooling(tmp_path):
    attempts = []

    async def parse(fields, limit, spool_dir=None):
        attempts.append(spool_dir)
        raise ValueError("malformed")

    req = NeutralRequest(transport=STANDALONE, is_multipart=True, multipart_loader=parse)
    with pytest.raises(ValueError):
        await req.multipart(("file",), 8, spool_dir=tmp_path)
    assert attempts == [tmp_path]


@pytest.mark.asyncio
async def test_cancelled_import_waits_for_worker_before_cleanup(tmp_path):
    path = tmp_path / "test.upload"
    path.write_bytes(b"zip")
    started = threading.Event()
    release = threading.Event()
    consumed = []

    async def load(fields, limit, spool_dir=None):
        return Upload(found=True, spool_path=path)

    def install(*, zip_path, **kwargs):
        started.set()
        release.wait(2)
        consumed.append(zip_path.read_bytes())
        return {"ok": True}

    req = NeutralRequest(transport=STANDALONE, is_multipart=True, multipart_loader=load)
    svc = SimpleNamespace(expansion_hub=SimpleNamespace(downloads_dir=tmp_path),
                          import_expansion_pack_file=install)
    task = asyncio.create_task(packs_import(RouterContext(SimpleNamespace(service=svc)), req))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0.01)
        assert path.is_file()
        task.cancel()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert consumed == [b"zip"]
    assert not path.exists()


@pytest.mark.asyncio
async def test_dashboard_spools_in_chunks_and_detects_second_file(tmp_path):
    from main import _dashboard_read_multipart

    class File(io.BytesIO):
        filename = "file.zip"

        def read(self, size=-1):
            assert 0 < size <= 65536
            return super().read(size)

    content = b"x" * 150_000
    req = SimpleNamespace(form={"pack_id": "sample"}, files={"file": File(content)})
    fields = ("pack", "file")
    ok = await _dashboard_read_multipart(req, fields, len(content), spool_dir=tmp_path)
    assert ok.spool_path.read_bytes() == content
    ok.spool_path.unlink()
    req.files = {"pack": File(b"x"), "file": File(b"y")}
    with pytest.raises(ValueError):
        await _dashboard_read_multipart(req, fields, len(content), spool_dir=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_slow_upload_does_not_block_event_loop(tmp_path, monkeypatch):
    from transport import pack_upload

    event_loop_thread = threading.get_ident()
    created = pack_upload.tempfile.NamedTemporaryFile
    release = threading.Event()
    started = threading.Event()

    def slow_open(**kwargs):
        assert threading.get_ident() != event_loop_thread
        stream = created(**kwargs)
        write = stream.write

        def slow_write(data):
            assert threading.get_ident() != event_loop_thread
            started.set()
            release.wait(2)
            return write(data)

        stream.write = slow_write
        return stream

    monkeypatch.setattr(pack_upload.tempfile, "NamedTemporaryFile", slow_open)
    task = asyncio.create_task(receive(tmp_path, Part("file", b"x")))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0.01)
        assert not task.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fail_rollback", [False, True])
def test_install_failure_keeps_old_or_recoverable_pack(tmp_path, monkeypatch, fail_rollback):
    from core.expansion_hub import ExpansionPackHub

    hub = ExpansionPackHub(data_dir=tmp_path)
    key = "pack_offline_geocoder_routing_v1"

    def install(contents):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("geocoder/index.bin", contents)
        hub.import_pack_zip(key, archive.getvalue())

    install(b"original")
    replace = os.replace

    def fail_publication(src, dest):
        if Path(dest).name == key and ("__staging_" in str(src) or fail_rollback):
            raise PermissionError("busy")
        return replace(src, dest)

    monkeypatch.setattr(os, "replace", fail_publication)
    with pytest.raises(OSError):
        install(b"replacement")
    assert not list(hub.packs_dir.glob("*.__staging_*"))
    retained = list(hub.packs_dir.rglob("geocoder/index.bin"))
    assert len(retained) == 1 and retained[0].read_bytes() == b"original"
    if not fail_rollback:
        assert retained[0].is_relative_to(hub.packs_dir / key)
