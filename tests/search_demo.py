"""Generate the Harbor acceptance catalog with python -m tests.search_demo."""
import io

from PIL import Image

from keepstack import ingest
from keepstack.db import get_conn, init_db, transaction

COLLECTION = "Harbor Campaign"
BASE_TAGS = ("approved", "campaign")
EXTRA_TAG = '海报, "宣传"'
TITLE = 'Harbor 01, "海港"'
DESCRIPTION = '第一行, "海面"\n第二行'
FILENAME = 'catalog-01, "海港".png'
TIED_DATE = "2026-07-10T00:00:00Z"
LATER_DATE = "2026-07-11T00:00:00Z"
MATCHES_OLDEST = [f"match-{i:02d}" for i in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 7)]


def seed_search_demo():
    init_db()
    conn = get_conn()
    if conn.execute("SELECT EXISTS (SELECT 1 FROM assets)").fetchone()[0]:
        raise RuntimeError("Use a fresh KEEPSTACK_DATA_DIR for the Harbor demo")

    with transaction() as conn:
        collection_id, other_id = [
            conn.execute(
                "INSERT INTO collections (uuid, name, created_at) VALUES (?, ?, ?)",
                (uuid, name, TIED_DATE),
            ).lastrowid
            for uuid, name in (("harbor-campaign", COLLECTION), ("outside-harbor", "Outside Harbor"))
        ]

    cases = {f"match-{i:02d}": (BASE_TAGS, collection_id, "image", "active") for i in range(1, 14)}
    common_tags = tuple(f"common-{i:02d}" for i in range(26))
    for key in cases:
        tags = BASE_TAGS + (common_tags if key != "match-13" else ())
        cases[key] = (tags, collection_id, "image", "active")
    cases.update({
        "internal": (BASE_TAGS + ("internal",), collection_id, "image", "active"),
        "restricted": (BASE_TAGS + ("restricted",), collection_id, "image", "active"),
        "missing": (("approved",), collection_id, "image", "active"),
        "partial": (("approved", "campaign-draft"), collection_id, "image", "active"),
        "outside": (BASE_TAGS, other_id, "image", "active"),
        "document": (BASE_TAGS, collection_id, "document", "active"),
        "deleted": (BASE_TAGS, collection_id, "image", "deleted"),
        "untagged": ((), collection_id, "image", "active"),
        "different-keyword": (BASE_TAGS, collection_id, "image", "active"),
    })

    uuids = {}
    for i, (key, (tags, cid, media_type, status)) in enumerate(cases.items(), start=1):
        title = "Mountain Catalog" if key == "different-keyword" else f"Harbor {key}"
        description = None
        if key == "match-01":
            title, description = TITLE, DESCRIPTION
            tags += (EXTRA_TAG,)
        data = io.BytesIO()
        if media_type == "image":
            Image.new("RGB", (80, 64), (i * 9, 75, 130)).save(data, format="PNG")
            filename = FILENAME if key == "match-01" else f"catalog-{key}.png"
        else:
            data.write(f"Demo catalog entry {key}".encode())
            filename = f"catalog-{key}.txt"
        data.seek(0)
        asset = ingest.ingest_stream(data, filename, title=title, run_ai=False)
        uuids[key] = asset["uuid"]
        with transaction() as conn:
            conn.execute(
                "UPDATE assets SET description = ?, created_at = ?, status = ? WHERE id = ?",
                (description, LATER_DATE if key == "match-07" else TIED_DATE, status, asset["id"]),
            )
            conn.execute("INSERT INTO collection_assets (collection_id, asset_id) VALUES (?, ?)",
                         (cid, asset["id"]))
            for tag in tags:
                conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
                conn.execute(
                    "INSERT INTO asset_tags (asset_id, tag_id) SELECT ?, id FROM tags WHERE name = ?",
                    (asset["id"], tag),
                )
        ingest.reindex_fts(asset["id"])
    return collection_id, uuids


if __name__ == "__main__":
    _, uuids = seed_search_demo()
    print(f"Created {len(uuids)} assets. Open {COLLECTION} and search for harbor.")
