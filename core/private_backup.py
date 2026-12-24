"""Local-only backup and restore for a stopped Map Companion data directory."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath
from typing import BinaryIO

_DB = "world.sqlite3"
_FORMAT = "map-companion.private-backup.v1"
_SKIP = {
    "cache",
    ".standalone_auth_token",
    _DB + "-shm",
    _DB + "-wal",
    _DB + "-journal",
}


def _files(root: Path) -> dict[str, tuple[int, int]]:
    records = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] in _SKIP or rel.parts[0].startswith(".world-import-"):
            continue
        info = path.lstat()
        if (
            path.is_symlink()
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("数据目录包含外部链接，请先单独备份这些资料。")
        if stat.S_ISREG(info.st_mode):
            records[rel.as_posix()] = (info.st_size, info.st_mtime_ns)
    if _DB not in records:
        raise ValueError("没有找到 world.sqlite3，请选择地图插件的数据目录。")
    return records


def _copy(source: BinaryIO, target: BinaryIO | None = None) -> dict[str, int | str]:
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
        if target:
            target.write(chunk)
    return {"bytes": size, "sha256": digest.hexdigest()}


def _validate_db(path: Path) -> None:
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("地图数据库完整性检查失败。")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("地图数据库存在失效引用。")
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worlds'"
        ).fetchone():
            raise ValueError("缺少地图世界表。")


def _snapshot(root: Path, dest: Path) -> None:
    with closing(
        sqlite3.connect((root / _DB).as_uri() + "?mode=ro", uri=True)
    ) as source:
        with closing(sqlite3.connect(dest)) as target:
            source.backup(target)
    _validate_db(dest)


def _safe_member(name: str) -> bool:
    parts = name.split("/")
    return (
        bool(name)
        and "\\" not in name
        and ":" not in name
        and not PureWindowsPath(name).is_absolute()
        and all(
            p not in ("", ".", "..")
            and p == p.rstrip(" .")
            and not PureWindowsPath(p).is_reserved()
            for p in parts
        )
        and parts[0] not in _SKIP
    )


def _unpack(archive: Path, folder: Path | None) -> int:
    with zipfile.ZipFile(archive) as zf:
        members = zf.infolist()
        names = {entry.filename.casefold() for entry in members}
        if len(names) != len(members) or "manifest.json" not in names:
            raise ValueError("备份目录重复或缺少清单。")
        if zf.getinfo("manifest.json").file_size > 64 * 1024 * 1024:
            raise ValueError("备份清单过大。")
        manifest = json.loads(zf.read("manifest.json"))
        records = manifest.get("files")
        if (
            manifest.get("format") != _FORMAT
            or not isinstance(records, dict)
            or _DB not in records
        ):
            raise ValueError("不是受支持的地图私人备份。")
        if {entry.filename for entry in members} != {
            "manifest.json",
            *("data/" + key for key in records),
        }:
            raise ValueError("备份的实际内容与清单不符。")
        if (
            folder is not None
            and sum(entry.file_size for entry in members)
            > shutil.disk_usage(folder).free
        ):
            raise ValueError("还原目录所在磁盘空间不足。")
        for name, expected in records.items():
            item = zf.getinfo("data/" + name)
            if (
                not _safe_member(name)
                or stat.S_ISLNK(item.external_attr >> 16)
                or item.file_size != expected["bytes"]
            ):
                raise ValueError("备份包含无效文件或长度不符。")
            with zf.open(item) as source:
                if folder is None:
                    actual = _copy(source)
                else:
                    dest = folder / name
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    with dest.open("xb") as output:
                        actual = _copy(source, output)
            if expected != actual:
                raise ValueError("备份文件校验失败。")
        if folder is not None:
            _validate_db(folder / _DB)
        return len(records)


def create_backup(data_dir: Path, output: Path) -> int:
    """Snapshot durable data and managed files. Publish only after successful verification."""
    root = data_dir.resolve(strict=True)
    if output.exists() or output.resolve().is_relative_to(root):
        raise ValueError("请选择数据目录外的新文件，已有备份不会被覆盖。")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        temp = Path(scratch).resolve()
        archive = temp / "backup.zip"
        before = _files(root)
        wal = root / (_DB + "-wal")

        def wal_revision() -> tuple[int, int] | None:
            # A read-only SQLite connection may create an empty WAL sidecar.
            meta = wal.stat() if wal.exists() else None
            return (meta.st_size, meta.st_mtime_ns) if meta and meta.st_size else None

        before_wal = wal_revision()
        _snapshot(root, temp / _DB)
        records = {}
        with zipfile.ZipFile(
            archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3
        ) as zf:
            for name in sorted(before):
                src = temp / _DB if name == _DB else root / name
                with (
                    src.open("rb") as source,
                    zf.open("data/" + name, "w", force_zip64=True) as target,
                ):
                    records[name] = _copy(source, target)
            zf.writestr(
                "manifest.json",
                json.dumps({"format": _FORMAT, "files": records}, ensure_ascii=False),
            )
        after_wal = wal_revision()
        if before != _files(root) or before_wal != after_wal:
            raise ValueError("备份期间资料发生变化，请停用地图插件后重试。")
        count = _unpack(archive, None)
        if os.name == "nt":
            # Windows rename refuses existing destinations, including on exFAT.
            archive.rename(output)
        else:
            os.link(archive, output)
        return count


def restore_backup(archive: Path, destination: Path) -> int:
    """Restore into a new sibling directory. Never replace a live or existing directory."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("还原目录已存在，请指定一个尚不存在的新目录。")
    destination.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        folder = Path(temp).resolve() / "data"
        folder.mkdir()
        count = _unpack(archive, folder)
        if destination.exists():
            raise FileExistsError(destination)
        folder.rename(destination)
        return count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="地图私人备份，仅在停用插件后操作。请勿分享备份文件。"
    )
    sub = parser.add_subparsers(dest="operation", required=True)
    for operation in ("create", "verify", "restore"):
        cmd = sub.add_parser(operation)
        cmd.add_argument("source", type=Path)
        if operation != "verify":
            cmd.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "create":
            count = create_backup(args.source, args.destination)
        elif args.operation == "verify":
            count = _unpack(args.source, None)
        else:
            count = restore_backup(args.source, args.destination)
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        sqlite3.Error,
        zipfile.BadZipFile,
    ) as exc:
        parser.error(str(exc))
    sys.stdout.write(
        f"私人备份校验通过，共 {count} 个文件。请将含私密资料的备份保存在受保护位置。\n"
    )


if __name__ == "__main__":
    main()
