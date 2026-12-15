"""Pack lifecycle isolation with synthetic archives and no external network."""

import asyncio
import hashlib
import io
import threading
import zipfile

import pytest

from core.expansion_hub import ExpansionPackHub, GEOCODER_PACK_ID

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
    partial = hub._part_path(PACK)
    content = archive()
    partial.write_bytes(content[:14])

    class Response(io.BytesIO):
        status = 206
        headers = {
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
