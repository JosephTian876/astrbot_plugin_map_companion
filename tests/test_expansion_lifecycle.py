"""Pack lifecycle isolation with synthetic archives and no external network."""

import asyncio
import hashlib
import io
import threading
import urllib.error
import zipfile

import pytest

from core.expansion_hub import GEOCODER_PACK_ID, ExpansionPackHub

PACK = GEOCODER_PACK_ID


def archive():
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as z:
        z.writestr("geocoder/places.json", b"{}")
    return content.getvalue()


@pytest.mark.asyncio
async def test_worker_failure_is_terminal_and_consumed(tmp_path, monkeypatch):
    hub = ExpansionPackHub(data_dir=tmp_path)

    def fail(*args, **kwargs):
        raise ValueError("invalid private source details")

    monkeypatch.setattr(hub, "download_pack_sync", fail)
    await hub.start_download(PACK)
    task = hub._job_controls[PACK]["task"]
    await asyncio.gather(task, return_exceptions=True)
    assert hub._jobs[PACK]["state"] == "error"
    assert PACK not in hub._job_controls
    assert "private" not in str(hub._jobs[PACK])
    assert not task.exception()


@pytest.mark.asyncio
async def test_cancel_does_not_delete_active_work_and_uninstall_waits(
    tmp_path, monkeypatch
):
    hub = ExpansionPackHub(data_dir=tmp_path)
    started, release = threading.Event(), threading.Event()
    part = hub._part_path(PACK)

    def wait(*args, **kwargs):
        part.write_bytes(b"partial")
        started.set()
        assert release.wait(3)
        assert kwargs["cancel_event"].is_set()
        return {"state": "cancelled", "ok": False}

    monkeypatch.setattr(hub, "download_pack_sync", wait)
    await hub.start_download(PACK)
    task = hub._job_controls[PACK]["task"]
    try:
        assert await asyncio.to_thread(started.wait, 3)
        result = hub.cancel_download(PACK)
        assert result["pending"] and not result["cancelled"]
        assert part.read_bytes() == b"partial"
        with pytest.raises(ValueError):
            hub.uninstall_pack(PACK)
        with pytest.raises(ValueError):
            hub.import_pack_zip(PACK, archive())
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert hub._jobs[PACK]["state"] == "cancelled"
    assert not hub._job_controls


@pytest.mark.asyncio
async def test_shutdown_waits_for_worker_pause(tmp_path, monkeypatch):
    hub = ExpansionPackHub(data_dir=tmp_path)
    stopped = threading.Event()

    def wait(*args, **kwargs):
        assert kwargs["pause_event"].wait(1)
        stopped.set()
        return {"state": "paused", "ok": True}

    monkeypatch.setattr(hub, "download_pack_sync", wait)
    await hub.start_download(PACK)
    task = hub._job_controls[PACK]["task"]
    try:
        await hub.close()
        assert stopped.is_set()
        assert hub._jobs[PACK]["state"] == "paused"
        assert not hub._job_controls
    finally:
        hub.pause_download(PACK)
        await asyncio.gather(task, return_exceptions=True)


def test_malformed_range_never_contaminates_partial(tmp_path, monkeypatch):
    hub = ExpansionPackHub(data_dir=tmp_path)
    content = archive()
    partial = hub._part_path(PACK, hashlib.sha256(content).hexdigest())
    partial.write_bytes(content[:14])

    class Response(io.BytesIO):
        status = 206

        def __init__(self, body):
            super().__init__(body)
            self.headers = {
                "Content-Length": str(len(content) - 14),
                "Content-Range": f"bytes 0-{len(content) - 1}/{len(content)}",
            }

    class Source:
        def open(self, *args, **kwargs):
            return Response(content[14:])

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Source())
    with pytest.raises((ValueError, RuntimeError)):
        hub.download_pack_sync(
            PACK,
            source_url="http://127.0.0.1/file",
            expected_sha256=hashlib.sha256(content).hexdigest(),
            allow_private_urls=True,
        )
    assert partial.read_bytes() == content[:14]
    assert not hub._pack_dir(PACK).exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["queued", "paused", "error"])
async def test_cancel_only_removes_the_registered_digest(tmp_path, monkeypatch, end):
    hub = ExpansionPackHub(data_dir=tmp_path)
    old = hub._part_path(PACK, "a" * 64)
    selected = hub._part_path(PACK, "b" * 64)
    legacy = hub.downloads_dir / f"{PACK}.zip.part"
    for part in (old, selected, legacy):
        part.write_bytes(part.name.encode())

    def finish(*args, **kwargs):
        if end == "error":
            raise ValueError("offline")
        return {"state": "paused"}

    monkeypatch.setattr(hub, "download_pack_sync", finish)
    await hub.start_download(PACK, expected_sha256="a" * 64)
    await hub._job_controls[PACK]["task"]
    result = await hub.start_download(PACK, expected_sha256="B" * 64)
    assert result["job"]["downloaded_bytes"] == selected.stat().st_size
    task = hub._job_controls[PACK]["task"]
    if end == "queued":
        assert hub.cancel_download(PACK)["pending"]
        await task
    else:
        await task
        assert hub._jobs[PACK]["state"] == end
        assert hub.cancel_download(PACK)["cancelled"]
    assert hub._jobs[PACK]["state"] == "cancelled"
    assert not selected.exists()
    for part in (old, legacy):
        assert part.read_bytes() == part.name.encode()


@pytest.mark.asyncio
async def test_bad_digest_cannot_publish_a_download_job(tmp_path, monkeypatch):
    hub = ExpansionPackHub(data_dir=tmp_path)
    monkeypatch.setattr(hub, "_validate_download_url", lambda url, **kwargs: url)
    monkeypatch.setattr(hub, "download_pack_sync", lambda *a, **k: {"state": "error"})
    try:
        for opts in ({"expected_sha256": "bad"}, {"source_url": "http://127.0.0.1/file"}):
            with pytest.raises(ValueError, match="sha256_required"):
                await hub.start_download(PACK, **opts)
            assert not hub._jobs
            assert not hub._job_controls
    finally:
        await hub.close()


def test_manual_import_keeps_caches_and_the_source_file(tmp_path):
    hub = ExpansionPackHub(data_dir=tmp_path)
    payload = archive()
    other = hub._part_path(PACK)
    legacy = hub.downloads_dir / f"{PACK}.zip.part"
    same = hub._part_path(PACK, hashlib.sha256(payload).hexdigest())
    other.write_bytes(b"older")
    legacy.write_bytes(b"unknown")
    same.write_bytes(payload)
    assert hub.import_pack_zip(PACK, payload)["ok"]
    assert hub.import_pack_file(PACK, same)["ok"]
    assert other.read_bytes() == b"older"
    assert legacy.read_bytes() == b"unknown"
    assert same.read_bytes() == payload


class FullResponse(io.BytesIO):
    status = 200

    def __init__(self, body, expected_size=None):
        super().__init__(body)
        self.headers = {"Content-Length": str(expected_size or len(body))}


def local_download(hub, payload, **kwargs):
    return hub.download_pack_sync(
        PACK, source_url="http://127.0.0.1/file",
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        allow_private_urls=True, **kwargs
    )


@pytest.mark.parametrize("invalid", [False, True])
def test_ignored_range_keeps_prior_partial_on_failure(tmp_path, monkeypatch, invalid):
    hub = ExpansionPackHub(data_dir=tmp_path)
    data = archive()
    path = hub._part_path(PACK, hashlib.sha256(data).hexdigest())
    path.write_bytes(data[:32])

    class Source:
        def open(self, request, **kwargs):
            assert request.get_header("Range") == "bytes=32-"
            return FullResponse(b"x" * len(data) if invalid else data[:1], len(data))

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Source())
    with pytest.raises(ValueError):
        local_download(hub, data)
    assert path.read_bytes() == data[:32]
    assert list(hub.downloads_dir.iterdir()) == [path]
    assert not hub._pack_dir(PACK).exists()


@pytest.mark.parametrize("valid", [False, True])
def test_unsatisfied_range_validates_or_restarts_once(tmp_path, monkeypatch, valid):
    hub = ExpansionPackHub(data_dir=tmp_path)
    data = archive()
    src = data if valid else b"x" * len(data)
    path = hub._part_path(PACK, hashlib.sha256(data).hexdigest())
    path.write_bytes(src)
    offsets = []

    class Source:
        def open(self, request, **kwargs):
            offsets.append(request.get_header("Range"))
            if len(offsets) == 1:
                raise urllib.error.HTTPError("local", 416, "unsatisfied", {}, None)
            return FullResponse(data)

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Source())
    result = local_download(hub, data)
    assert result["state"] == "installed"
    assert offsets == [f"bytes={len(data)}-"] + ([] if valid else [None])
    assert not list(hub.downloads_dir.iterdir())
    assert hub._jobs[PACK]["percent"] == 100


@pytest.mark.parametrize("stop", ["pause", "cancel"])
def test_stop_received_on_final_read_prevents_publish(tmp_path, monkeypatch, stop):
    hub = ExpansionPackHub(data_dir=tmp_path)
    data = archive()
    stopped = threading.Event()

    class Response(FullResponse):
        def read(self, *args):
            chunk = super().read(*args)
            if not chunk:
                stopped.set()
            return chunk

    class Source:
        def open(self, *args, **kwargs):
            return Response(data)

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: Source())
    result = local_download(hub, data, **{f"{stop}_event": stopped})
    assert result["state"] == ("paused" if stop == "pause" else "cancelled")
    assert not hub._pack_dir(PACK).exists()
    assert bool(list(hub.downloads_dir.iterdir())) is (stop == "pause")


@pytest.mark.asyncio
async def test_close_drains_manual_import_and_requires_explicit_resume(tmp_path, monkeypatch):
    hub = ExpansionPackHub(data_dir=tmp_path)
    started, release = threading.Event(), threading.Event()
    original = hub._extract_zip_atomic

    def wait(*args, **kwargs):
        started.set()
        assert release.wait(3)
        return original(*args, **kwargs)

    monkeypatch.setattr(hub, "_extract_zip_atomic", wait)
    upload = asyncio.create_task(asyncio.to_thread(hub.import_pack_zip, PACK, archive()))
    assert await asyncio.to_thread(started.wait, 3)
    closing = asyncio.create_task(hub.close())
    try:
        await asyncio.sleep(0.03)
        assert not closing.done()
    finally:
        release.set()
        await asyncio.gather(closing, upload)
    assert upload.result()["ok"]
    with pytest.raises(ValueError):
        await hub.start_download(PACK)
    with pytest.raises(ValueError):
        hub.uninstall_pack(PACK)
    hub.resume()
    assert hub.uninstall_pack(PACK)["uninstalled"]
