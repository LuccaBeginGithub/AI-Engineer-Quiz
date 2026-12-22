"""Search and discovery.

Three complementary modes over one catalog:

  * keyword  - FTS5 full-text across title, description, tags, metadata
  * filter   - faceted structured filters (media type, tag, status, dates)
  * semantic - embedding cosine ranking ("natural language" / more-like-this)

Catalog-wide facet counts are returned alongside results.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from typing import Optional

from . import ai
from .db import get_conn
from .ingest import normalize_tag

SORTS = {
    "newest": "a.created_at DESC, a.id DESC",
    "oldest": "a.created_at ASC, a.id ASC",
    "name": "a.title ASC, a.id ASC",
    "largest": "a.size DESC, a.id DESC",
}


def _fts_query(q: str) -> str:
    """Turn user text into a safe FTS5 prefix query."""
    terms = "".join(c if c.isalnum() or c.isspace() else " " for c in q).split()
    return " ".join(f'"{t}"*' for t in terms)


def _normalize_tags(names: Iterable[str]) -> set[str]:
    return set(filter(None, map(normalize_tag, names)))


def _matching_assets(
    *,
    q: str = "",
    media_type: Optional[str] = None,
    tag: Optional[str] = None,
    collection_id: Optional[int] = None,
    status: str = "active",
    include_tag: Iterable[str] = (),
    exclude_tag: Iterable[str] = (),
) -> tuple[str, list]:
    required = _normalize_tags(include_tag)
    required.update(_normalize_tags((tag,) if tag else ()))
    excluded = _normalize_tags(exclude_tag)
    terms = _fts_query(q)
    if required & excluded or (q.strip() and not terms):
        return "0", []

    where = ["a.status = ?"]
    params: list = [status]
    if terms:
        where.append("a.id IN (SELECT rowid FROM asset_fts WHERE asset_fts MATCH ?)")
        params.append(terms)
    if media_type:
        where.append("a.media_type = ?")
        params.append(media_type)
    if collection_id is not None:
        where.append("""EXISTS (
            SELECT 1 FROM collection_assets ca WHERE ca.collection_id = ? AND ca.asset_id = a.id
        )""")
        params.append(collection_id)
    if required:
        where.append("""NOT EXISTS (
            SELECT 1 FROM json_each(?) wanted WHERE NOT EXISTS (
                SELECT 1 FROM asset_tags at JOIN tags t ON t.id = at.tag_id
                WHERE at.asset_id = a.id AND t.name = wanted.value
            )
        )""")
        params.append(json.dumps(sorted(required)))
    if excluded:
        where.append("""NOT EXISTS (
            SELECT 1 FROM asset_tags at JOIN tags t ON t.id = at.tag_id
            WHERE at.asset_id = a.id AND t.name IN (SELECT value FROM json_each(?))
        )""")
        params.append(json.dumps(sorted(excluded)))
    return " AND ".join(where), params


def search(
    *,
    q: str = "",
    media_type: Optional[str] = None,
    tag: Optional[str] = None,
    collection_id: Optional[int] = None,
    status: str = "active",
    sort: str = "newest",
    mode: str = "keyword",
    limit: int = 60,
    offset: int = 0,
    include_tag: Iterable[str] = (),
    exclude_tag: Iterable[str] = (),
) -> dict:
    semantic = mode == "semantic" and bool(q.strip())
    where, params = _matching_assets(
        q="" if semantic else q, media_type=media_type, tag=tag,
        collection_id=collection_id, status=status, include_tag=include_tag, exclude_tag=exclude_tag,
    )
    if semantic:
        return _semantic_search(q, where, params, status, limit, offset)

    conn = get_conn()
    order = SORTS.get(sort, SORTS["newest"])
    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM assets a WHERE {where}", params
    ).fetchone()["c"]

    rows = conn.execute(
        f"""SELECT a.* FROM assets a WHERE {where}
            ORDER BY {order} LIMIT ? OFFSET ?""",
        [*params, limit, offset],
    ).fetchall()

    return {
        "total": total,
        "items": [_card(dict(r)) for r in rows],
        "facets": _facets(status),
        "mode": mode,
    }


def export_rows(*, sort: str = "newest", **filters) -> sqlite3.Cursor:
    """Select metadata and all tags in the same keyword order as the library."""
    where, params = _matching_assets(**filters)
    order = SORTS.get(sort, SORTS["newest"])
    return get_conn().execute(
        f"""SELECT a.uuid, a.title, a.description, a.filename, a.media_type,
                   (SELECT json_group_array(name) FROM (
                        SELECT t.name FROM asset_tags at JOIN tags t ON t.id = at.tag_id
                        WHERE at.asset_id = a.id ORDER BY t.name
                   )) AS tags,
                   a.created_at
            FROM assets a WHERE {where} ORDER BY {order}""",
        params,
    )


def _semantic_search(q, where, params, status, limit, offset) -> dict:
    conn = get_conn()
    qvec = ai.embed(q)
    rows = conn.execute(
        f"SELECT a.* FROM assets a WHERE {where} AND a.embedding IS NOT NULL", params
    ).fetchall()
    scored = []
    for r in rows:
        score = ai.cosine(qvec, ai.unpack_embedding(r["embedding"]))
        scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    page = scored[offset:offset + limit]
    items = []
    for score, r in page:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        items.append(card)
    return {"total": len(scored), "items": items, "facets": _facets(status), "mode": "semantic"}


def more_like(asset_id: int, limit: int = 12) -> list[dict]:
    conn = get_conn()
    base = conn.execute("SELECT embedding FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not base or not base["embedding"]:
        return []
    bvec = ai.unpack_embedding(base["embedding"])
    rows = conn.execute(
        "SELECT * FROM assets WHERE id != ? AND status = 'active' AND embedding IS NOT NULL",
        (asset_id,),
    ).fetchall()
    scored = [(ai.cosine(bvec, ai.unpack_embedding(r["embedding"])), r) for r in rows]
    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, r in scored[:limit]:
        card = _card(dict(r))
        card["score"] = round(score, 4)
        out.append(card)
    return out


def _facets(status: str) -> dict:
    conn = get_conn()
    media = conn.execute(
        "SELECT media_type, COUNT(*) c FROM assets WHERE status = ? GROUP BY media_type ORDER BY c DESC",
        (status,),
    ).fetchall()
    tags = conn.execute(
        """SELECT t.name, COUNT(*) c FROM tags t
           JOIN asset_tags at ON at.tag_id = t.id
           JOIN assets a ON a.id = at.asset_id AND a.status = ?
           GROUP BY t.name ORDER BY c DESC LIMIT 25""",
        (status,),
    ).fetchall()
    return {
        "media_types": [{"value": r["media_type"], "count": r["c"]} for r in media],
        "tags": [{"value": r["name"], "count": r["c"]} for r in tags],
    }


def _card(a: dict) -> dict:
    """Compact asset representation for grid/list views."""
    return {
        "id": a["id"],
        "uuid": a["uuid"],
        "title": a["title"],
        "filename": a["filename"],
        "media_type": a["media_type"],
        "mime_type": a["mime_type"],
        "ext": a["ext"],
        "size": a["size"],
        "width": a["width"],
        "height": a["height"],
        "alt_text": a["alt_text"],
        "status": a["status"],
        "created_at": a["created_at"],
    }
