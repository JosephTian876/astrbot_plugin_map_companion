"""Domain repository mixin for indoor spaces, indoor revisions, receipts, and cobuild proposals."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..world_models import IndoorSpace, utc_now_iso
from .common import _loads, normalize_revision_thumbnail_b64


class IndoorStorageMixin:
    """Indoor space layouts, timeline revisions, idempotency receipts, and proposals persistence."""

    # ----------------------------------------------------------- Indoor Spaces
    def upsert_indoor_space(
        self,
        space: IndoorSpace,
        *,
        origin_kind: str | None = None,
        archetype: str | None = None,
        designed_by: str | None = None,
        vision_review_json: str | dict[str, Any] | None = None,
    ) -> IndoorSpace:
        space_dict = space.to_dict()
        eff_origin = str(origin_kind if origin_kind is not None else getattr(space, "origin_kind", "") or "").strip()[:32]
        eff_arch = str(archetype if archetype is not None else getattr(space, "archetype", "") or "").strip()[:48]
        eff_designer = str(designed_by if designed_by is not None else getattr(space, "designed_by", "") or "").strip()[:32]
        raw_vr = vision_review_json if vision_review_json is not None else getattr(space, "vision_review_json", "")
        if isinstance(raw_vr, dict):
            eff_vr = json.dumps(raw_vr, ensure_ascii=False)
        else:
            eff_vr = str(raw_vr or "").strip()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO indoor_spaces (
                    space_id, place_id, world_id, name, subtitle,
                    theme, viewbox, exterior_label,
                    backdrop_mode, backdrop_image_url, backdrop_cache_key,
                    ai_backdrop_url, ai_backdrop_key,
                    custom_backdrop_url, custom_backdrop_key,
                    rooms_json, floors_json, is_mobile_base, mobile_base_kind, mobile_base_label,
                    origin_kind, archetype, designed_by, vision_review_json,
                    render_mode, layout_rev, house_style, palette_json, lighting_json, voxels_json,
                    wall_materials_json, floor_materials_json, wall_display_mode, floor_stack_mode, roof_style,
                    pets_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(space_id) DO UPDATE SET
                    place_id=excluded.place_id,
                    world_id=excluded.world_id,
                    name=excluded.name,
                    subtitle=excluded.subtitle,
                    theme=excluded.theme,
                    viewbox=excluded.viewbox,
                    exterior_label=excluded.exterior_label,
                    backdrop_mode=excluded.backdrop_mode,
                    backdrop_image_url=excluded.backdrop_image_url,
                    backdrop_cache_key=excluded.backdrop_cache_key,
                    ai_backdrop_url=excluded.ai_backdrop_url,
                    ai_backdrop_key=excluded.ai_backdrop_key,
                    custom_backdrop_url=excluded.custom_backdrop_url,
                    custom_backdrop_key=excluded.custom_backdrop_key,
                    rooms_json=excluded.rooms_json,
                    floors_json=excluded.floors_json,
                    is_mobile_base=excluded.is_mobile_base,
                    mobile_base_kind=excluded.mobile_base_kind,
                    mobile_base_label=excluded.mobile_base_label,
                    origin_kind=CASE WHEN excluded.origin_kind != '' THEN excluded.origin_kind ELSE indoor_spaces.origin_kind END,
                    archetype=CASE WHEN excluded.archetype != '' THEN excluded.archetype ELSE indoor_spaces.archetype END,
                    designed_by=CASE WHEN excluded.designed_by != '' THEN excluded.designed_by ELSE indoor_spaces.designed_by END,
                    vision_review_json=CASE WHEN excluded.vision_review_json != '' THEN excluded.vision_review_json ELSE indoor_spaces.vision_review_json END,
                    render_mode=excluded.render_mode,
                    layout_rev=excluded.layout_rev,
                    house_style=excluded.house_style,
                    palette_json=excluded.palette_json,
                    lighting_json=excluded.lighting_json,
                    voxels_json=excluded.voxels_json,
                    wall_materials_json=excluded.wall_materials_json,
                    floor_materials_json=excluded.floor_materials_json,
                    wall_display_mode=excluded.wall_display_mode,
                    floor_stack_mode=excluded.floor_stack_mode,
                    roof_style=excluded.roof_style,
                    pets_json=excluded.pets_json
                WHERE indoor_spaces.world_id=excluded.world_id AND indoor_spaces.place_id=excluded.place_id
                """,
                (
                    space.space_id,
                    space.place_id,
                    space.world_id,
                    space.name,
                    space.subtitle,
                    space.theme,
                    space.viewbox,
                    space.exterior_label,
                    space.backdrop_mode,
                    space.backdrop_image_url,
                    space.backdrop_cache_key,
                    space.ai_backdrop_url,
                    space.ai_backdrop_key,
                    space.custom_backdrop_url,
                    space.custom_backdrop_key,
                    json.dumps(space_dict["rooms"], ensure_ascii=False),
                    json.dumps(space_dict["floors"], ensure_ascii=False),
                    1 if space.is_mobile_base else 0,
                    space.mobile_base_kind,
                    space.mobile_base_label,
                    eff_origin,
                    eff_arch,
                    eff_designer,
                    eff_vr,
                    space_dict["render_mode"],
                    int(space_dict["layout_rev"]),
                    space_dict["house_style"],
                    json.dumps(space_dict["palette"], ensure_ascii=False),
                    json.dumps(space_dict["lighting"], ensure_ascii=False),
                    json.dumps(space_dict["voxels"], ensure_ascii=False),
                    json.dumps(space_dict.get("wall_materials") or {}, ensure_ascii=False),
                    json.dumps(space_dict.get("floor_materials") or {}, ensure_ascii=False),
                    str(space_dict.get("wall_display_mode") or "cutaway"),
                    str(space_dict.get("floor_stack_mode") or "single"),
                    str(space_dict.get("roof_style") or "none"),
                    json.dumps(space_dict.get("pets") or [], ensure_ascii=False),
                ),
            )
        if eff_origin:
            setattr(space, "origin_kind", eff_origin)
        if eff_arch:
            setattr(space, "archetype", eff_arch)
        if eff_designer:
            setattr(space, "designed_by", eff_designer)
        if eff_vr:
            setattr(space, "vision_review_json", eff_vr)
        if not cursor.rowcount:
            raise ValueError("室内空间已属于其他世界或地标。")
        return space

    def update_indoor_space_meta(
        self,
        space_id: str,
        *,
        origin_kind: str | None = None,
        archetype: str | None = None,
        designed_by: str | None = None,
        vision_review_json: str | dict[str, Any] | None = None,
    ) -> bool:
        sid = str(space_id or "").strip()
        if not sid:
            return False
        sets: list[str] = []
        vals: list[Any] = []
        if origin_kind is not None:
            sets.append("origin_kind=?")
            vals.append(str(origin_kind).strip()[:32])
        if archetype is not None:
            sets.append("archetype=?")
            vals.append(str(archetype).strip()[:48])
        if designed_by is not None:
            sets.append("designed_by=?")
            vals.append(str(designed_by).strip()[:32])
        if vision_review_json is not None:
            vr_str = (
                json.dumps(vision_review_json, ensure_ascii=False)
                if isinstance(vision_review_json, dict)
                else str(vision_review_json)
            )
            sets.append("vision_review_json=?")
            vals.append(vr_str)
        if not sets:
            return False
        vals.append(sid)
        with self._lock:
            cur = self._conn.execute(f"UPDATE indoor_spaces SET {', '.join(sets)} WHERE space_id=?", vals)
            return bool(cur.rowcount)

    @staticmethod
    def _row_to_indoor_space(r: sqlite3.Row) -> IndoorSpace:
        keys = set(r.keys())
        space = IndoorSpace.from_dict(
            {
                "space_id": r["space_id"],
                "place_id": r["place_id"],
                "world_id": r["world_id"],
                "name": r["name"],
                "subtitle": r["subtitle"],
                "theme": r["theme"],
                "viewbox": r["viewbox"],
                "exterior_label": r["exterior_label"],
                "backdrop_mode": r["backdrop_mode"] if "backdrop_mode" in keys else "vector",
                "backdrop_image_url": r["backdrop_image_url"] if "backdrop_image_url" in keys else "",
                "backdrop_cache_key": r["backdrop_cache_key"] if "backdrop_cache_key" in keys else "",
                "ai_backdrop_url": r["ai_backdrop_url"] if "ai_backdrop_url" in keys else "",
                "ai_backdrop_key": r["ai_backdrop_key"] if "ai_backdrop_key" in keys else "",
                "custom_backdrop_url": r["custom_backdrop_url"] if "custom_backdrop_url" in keys else "",
                "custom_backdrop_key": r["custom_backdrop_key"] if "custom_backdrop_key" in keys else "",
                "rooms": _loads(r["rooms_json"], []),
                "floors": _loads(r["floors_json"], []) if "floors_json" in keys else [],
                "is_mobile_base": bool(r["is_mobile_base"]) if "is_mobile_base" in keys else False,
                "mobile_base_kind": r["mobile_base_kind"] if "mobile_base_kind" in keys else "",
                "mobile_base_label": r["mobile_base_label"] if "mobile_base_label" in keys else "",
                "render_mode": r["render_mode"] if "render_mode" in keys else "3d",
                "layout_rev": int(r["layout_rev"]) if "layout_rev" in keys and r["layout_rev"] is not None else 1,
                "house_style": r["house_style"] if "house_style" in keys else "",
                "palette": _loads(r["palette_json"], {}) if "palette_json" in keys else {},
                "lighting": _loads(r["lighting_json"], {}) if "lighting_json" in keys else {},
                "voxels": _loads(r["voxels_json"], {}) if "voxels_json" in keys else {},
                "wall_materials": _loads(r["wall_materials_json"], {}) if "wall_materials_json" in keys else {},
                "floor_materials": _loads(r["floor_materials_json"], {}) if "floor_materials_json" in keys else {},
                "wall_display_mode": r["wall_display_mode"] if "wall_display_mode" in keys else "cutaway",
                "floor_stack_mode": r["floor_stack_mode"] if "floor_stack_mode" in keys else "single",
                "roof_style": r["roof_style"] if "roof_style" in keys else "none",
                "pets": _loads(r["pets_json"], []) if "pets_json" in keys else [],
            }
        )
        setattr(space, "origin_kind", str(r["origin_kind"] or "") if "origin_kind" in keys else "")
        space.assign_legacy_item_ids()
        setattr(space, "archetype", str(r["archetype"] or "") if "archetype" in keys else "")
        setattr(space, "designed_by", str(r["designed_by"] or "") if "designed_by" in keys else "")
        setattr(space, "vision_review_json", str(r["vision_review_json"] or "") if "vision_review_json" in keys else "")
        return space

    def list_indoor_spaces(self, world_id: str) -> list[IndoorSpace]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM indoor_spaces WHERE world_id=?",
                (world_id,),
            ).fetchall()
        return [self._row_to_indoor_space(r) for r in rows]

    def rebind_indoor_space(self, space: IndoorSpace, place_id: str) -> None:
        """Move a known space only when the destination already points back to it."""
        with self._lock:
            changed = self._conn.execute(
                """UPDATE indoor_spaces SET place_id=?,layout_rev=layout_rev+1
                WHERE world_id=? AND place_id=? AND space_id=? AND layout_rev=?
                AND EXISTS (SELECT 1 FROM places p WHERE p.world_id=indoor_spaces.world_id
                    AND p.place_id=? AND p.indoor_space_id=indoor_spaces.space_id)""",
                (place_id, space.world_id, space.place_id, space.space_id, space.layout_rev, place_id),
            )
            if not changed.rowcount:
                raise ValueError("房屋归属已变化，请重新确认。")

    def require_indoor_space(self, space_id: str, world_id: str, place_id: str | None = None) -> IndoorSpace:
        space = self.get_indoor_space(space_id)
        if not space or space.world_id != world_id or (place_id and place_id != space.place_id):
            raise ValueError("室内空间与当前世界或地标不匹配，请重新选择。")
        return space

    def get_indoor_space(self, space_id: str | None) -> IndoorSpace | None:
        if not space_id:
            return None
        with self._lock:
            r = self._conn.execute("SELECT * FROM indoor_spaces WHERE space_id=?", (space_id,)).fetchone()
        if not r:
            return None
        return self._row_to_indoor_space(r)

    # ------------------------------------------ Indoor Timeline & Proposals (v2.8 / v3.0)
    def indoor_request(
        self,
        role_id: str,
        request_id: str,
        intent: str,
        *,
        committed: IndoorSpace | None = None,
    ) -> dict[str, Any] | None:
        """Reserve no space until commit. Reuse a completed response only for the same intent."""
        if not request_id:
            return None
        if len(request_id) > 128:
            raise ValueError("请求编号无效。")
        owner = self._require_owner(role_id)
        with self._lock:
            if committed is not None:
                self._conn.execute(
                    """INSERT INTO indoor_request_receipts
                    (owner_key,role_id,request_id,intent,world_id,space_id,layout_rev)
                    VALUES(?,?,?,?,?,?,?)""",
                    (owner, role_id, request_id, intent, committed.world_id, committed.space_id, committed.layout_rev),
                )
                return None
            row = self._conn.execute(
                """SELECT * FROM indoor_request_receipts WHERE owner_key=? AND role_id=? AND request_id=?""",
                (owner, role_id, request_id),
            ).fetchone()
        if not row:
            return None
        if row["intent"] != intent:
            raise ValueError("同一请求编号已经用于其他操作，请重新确认。")
        return {"world_id": row["world_id"], "space_id": row["space_id"], "layout_rev": row["layout_rev"]}

    def save_indoor_revision(
        self,
        *,
        space_id: str,
        layout_rev: int,
        snapshot: dict[str, Any],
        actor: str = "user",
        summary: str = "",
        narration: str = "",
        thumbnail_b64: str = "",
        max_keep: int = 20,
    ) -> dict[str, Any]:
        """Persist a bounded room timeline snapshot ('装修进化史', auto-pruned to last 20)."""
        sid = str(space_id or "").strip()
        now = utc_now_iso()
        snap_json = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        clean_thumb = normalize_revision_thumbnail_b64(thumbnail_b64)
        with self._lock:
            existing = self.get_indoor_revision(sid, layout_rev)
            if existing:
                if existing["snapshot"] != snapshot:
                    raise ValueError("同一布局版本已保存不同内容，请重新读取。")
                if clean_thumb and not existing.get("thumbnail_b64"):
                    self._conn.execute(
                        "UPDATE indoor_revisions SET thumbnail_b64=? WHERE rev_id=?",
                        (clean_thumb, existing["rev_id"]),
                    )
                    existing["thumbnail_b64"] = clean_thumb
                return {k: v for k, v in existing.items() if k != "snapshot"}
            cur = self._conn.execute(
                """
                INSERT INTO indoor_revisions (
                    space_id, layout_rev, actor, summary, narration, snapshot_json, thumbnail_b64, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    int(layout_rev),
                    str(actor or "user")[:16],
                    str(summary or "")[:180],
                    str(narration or "")[:240],
                    snap_json,
                    clean_thumb,
                    now,
                ),
            )
            rev_id = int(cur.lastrowid or 0)
            keep = max(2, min(50, int(max_keep)))
            self._conn.execute(
                """
                DELETE FROM indoor_revisions
                WHERE space_id=? AND rev_id NOT IN (
                    SELECT rev_id FROM indoor_revisions
                    WHERE space_id=?
                    ORDER BY layout_rev DESC, rev_id DESC
                    LIMIT ?
                )
                """,
                (sid, sid, keep),
            )
        return {
            "rev_id": rev_id,
            "space_id": sid,
            "layout_rev": int(layout_rev),
            "actor": str(actor or "user")[:16],
            "summary": str(summary or "")[:180],
            "narration": str(narration or "")[:240],
            "thumbnail_b64": clean_thumb,
            "created_at": now,
        }

    def list_indoor_revisions(
        self,
        space_id: str,
        *,
        limit: int = 20,
        include_snapshot: bool = False,
    ) -> list[dict[str, Any]]:
        sid = str(space_id or "").strip()
        lim = max(1, min(50, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM indoor_revisions
                WHERE space_id=?
                ORDER BY layout_rev DESC, rev_id DESC
                LIMIT ?
                """,
                (sid, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            thumb_val = str(r["thumbnail_b64"] or "") if "thumbnail_b64" in r.keys() else ""
            item: dict[str, Any] = {
                "rev_id": int(r["rev_id"]),
                "revision_id": int(r["rev_id"]),
                "space_id": r["space_id"],
                "layout_rev": int(r["layout_rev"]),
                "actor": r["actor"],
                "summary": r["summary"],
                "narration": r["narration"],
                "thumbnail_b64": thumb_val,
                "created_at": r["created_at"],
            }
            if include_snapshot:
                item["snapshot"] = _loads(r["snapshot_json"], {})
            out.append(item)
        return out

    def get_indoor_revision(
        self,
        space_id: str,
        layout_rev: int,
        *,
        revision_id: int | None = None,
        unique: bool = False,
    ) -> dict[str, Any] | None:
        sid = str(space_id or "").strip()
        sql = "SELECT * FROM indoor_revisions WHERE space_id=? AND layout_rev=?"
        params: list[Any] = [sid, int(layout_rev)]
        if revision_id is not None:
            sql += " AND rev_id=?"
            params.append(revision_id)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY rev_id DESC LIMIT 2", params).fetchall()
        if len(rows) > 1 and unique:
            raise ValueError("该版本存在多份历史记录，请按记录编号重新选择。")
        row = rows[0] if rows else None
        if row is None:
            return None
        thumb_val = str(row["thumbnail_b64"] or "") if "thumbnail_b64" in row.keys() else ""
        return {
            "rev_id": int(row["rev_id"]),
            "space_id": row["space_id"],
            "layout_rev": int(row["layout_rev"]),
            "actor": row["actor"],
            "summary": row["summary"],
            "narration": row["narration"],
            "thumbnail_b64": thumb_val,
            "snapshot": _loads(row["snapshot_json"], {}),
            "created_at": row["created_at"],
        }

    def create_indoor_proposal(self, proposal: dict[str, Any]) -> dict[str, Any]:
        now = str(proposal.get("created_at") or utc_now_iso())
        pid = str(proposal.get("proposal_id") or "").strip()
        world = self.get_world(proposal.get("world_id"))
        if not world:
            raise ValueError("当前世界已经变化。")
        owner = self._require_owner(world.role_id)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO indoor_proposals (
                    owner_key, proposal_id, space_id, place_id, world_id, room_id, base_rev,
                    actor, narration, summary, diff_summary_json, ops_json,
                    preview_json, status, created_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner,
                    pid,
                    str(proposal.get("space_id") or ""),
                    str(proposal.get("place_id") or ""),
                    str(proposal.get("world_id") or ""),
                    str(proposal.get("room_id") or ""),
                    int(proposal.get("base_rev", 1)),
                    str(proposal.get("actor") or "bot")[:16],
                    str(proposal.get("narration") or "")[:300],
                    str(proposal.get("summary") or "")[:240],
                    json.dumps(proposal.get("diff_summary") or [], ensure_ascii=False),
                    json.dumps(proposal.get("ops") or [], ensure_ascii=False),
                    json.dumps(proposal.get("preview_space") or {}, ensure_ascii=False),
                    str(proposal.get("status") or "pending")[:16],
                    now,
                    str(proposal.get("decided_at") or ""),
                ),
            )
        return self.get_indoor_proposal(pid) or dict(proposal)

    @staticmethod
    def _row_to_indoor_proposal(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "proposal_id": row["proposal_id"],
            "space_id": row["space_id"],
            "place_id": row["place_id"],
            "world_id": row["world_id"],
            "room_id": row["room_id"],
            "base_rev": int(row["base_rev"]),
            "actor": row["actor"],
            "narration": row["narration"],
            "summary": row["summary"],
            "diff_summary": _loads(row["diff_summary_json"], []),
            "ops": _loads(row["ops_json"], []),
            "preview_space": _loads(row["preview_json"], {}),
            "status": row["status"],
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    def get_indoor_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM indoor_proposals WHERE proposal_id=?",
                (pid,),
            ).fetchone()
        world = self.get_world(row["world_id"]) if row else None
        if not world or not row["owner_key"] or self.private_owner(world.role_id) != row["owner_key"]:
            return None
        return self._row_to_indoor_proposal(row)

    def list_indoor_proposals(
        self,
        *,
        space_id: str | None = None,
        status: str | None = "pending",
        limit: int = 20,
        role_id: str | None = None,
        proposal_id: str = "",
    ) -> list[dict[str, Any]]:
        lim = max(1, min(50, int(limit)))
        where: list[str] = ["owner_key=?"]
        args: list[Any] = [self.private_owner(role_id)]
        if proposal_id:
            where.append("proposal_id=?")
            args.append(proposal_id)
            status = None
        if space_id:
            where.append("space_id=?")
            args.append(str(space_id).strip())
        if status and status != "all":
            where.append("status=?")
            args.append(str(status).strip().lower())
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        args.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM indoor_proposals {clause} ORDER BY created_at DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._row_to_indoor_proposal(r) for r in rows]

    def update_indoor_proposal_status(self, proposal_id: str, status: str) -> dict[str, Any] | None:
        pid = str(proposal_id or "").strip()
        st = str(status or "").strip().lower()
        if not pid or st not in ("pending", "approved", "rejected"):
            return None
        now = utc_now_iso()
        with self.transaction():
            existing = self.get_indoor_proposal(pid)
            if not existing or existing["status"] != "pending":
                return existing
            self._conn.execute(
                "UPDATE indoor_proposals SET status=?, decided_at=? WHERE proposal_id=? AND status='pending'",
                (st, now, pid),
            )
        return self.get_indoor_proposal(pid)
