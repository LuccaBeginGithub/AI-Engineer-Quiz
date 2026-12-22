import csv
import io
import json
import threading
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from keepstack import db
from keepstack.app import app
from keepstack.config import config
from tests.search_demo import DESCRIPTION, EXTRA_TAG, FILENAME, MATCHES_OLDEST, TIED_DATE, TITLE, seed_search_demo

ASSETS = "/api/assets"
EXPORT = f"{ASSETS}/export.csv"
CSV_FIELDS = ["uuid", "title", "description", "filename", "media_type", "tags", "created_at"]


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_local", threading.local())
    for key, name in (("data_dir", ""), ("db_path", "keepstack.db"), ("blob_dir", "blobs"),
                      ("thumb_dir", "thumbnails"), ("cache_dir", "cache")):
        monkeypatch.setattr(config, key, tmp_path / name)
    monkeypatch.setattr(config, "ocr_enabled", False)
    monkeypatch.setattr(config, "ai_enabled", False)
    collection, uuids = seed_search_demo()
    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={
            "username": config.admin_user, "password": config.admin_password,
        })
        assert login.status_code == 200
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield client, collection, uuids
    db.get_conn().close()


def harbor_filters(collection, **overrides):
    return {
        "q": "harbor", "collection_id": collection, "media_type": "image",
        "include_tag": ["approved", "campaign"], "exclude_tag": ["internal", "restricted"],
        **overrides,
    }


def get_page(client, params):
    response = client.get(ASSETS, params=params)
    assert response.status_code == 200
    data = response.json()
    return data["total"], [item["uuid"] for item in data["items"]]


def test_combined_harbor_filters(catalog):
    client, collection, uuids = catalog
    params = harbor_filters(collection, include_tag=[" Approved ", "CAMPAIGN", "approved"],
                            exclude_tag=["INTERNAL", " restricted ", "internal", "unknown"])
    expected = {uuids[key] for key in MATCHES_OLDEST}
    total, items = get_page(client, params)
    assert total == len(expected) and set(items) == expected

    for q in ("harb", '"Harbor!"', "harbor%"):
        assert set(get_page(client, {**params, "q": q})[1]) == expected
    for q in ("", " \t\n"):
        assert set(get_page(client, {**params, "q": q})[1]) == expected | {uuids["different-keyword"]}
    assert get_page(client, {**params, "q": "$%"}) == (0, [])
    assert get_page(client, {**params, "include_tag": ["unknown"]}) == (0, [])
    assert get_page(client, {**params, "exclude_tag": [" APPROVED "]}) == (0, [])
    assert get_page(client, {**params, "include_tag": ["approved", EXTRA_TAG]}) == (1, [uuids["match-01"]])
    assert get_page(client, {**params, "include_tag": ["campaign"], "tag": " APPROVED "})[0] == len(expected)
    assert get_page(client, {**params, "status": "deleted"})[0] == len(expected)
    assert get_page(client, {**params, "media_type": "document"}) == (1, [uuids["document"]])


def test_collection_and_legacy_tag_without_keyword(catalog):
    client, collection, uuids = catalog
    total, items = get_page(client, {"collection_id": collection})
    assert set(items) == {uuid for key, uuid in uuids.items() if key not in {"outside", "deleted"}}
    assert total == len(items)
    total, items = get_page(client, {"collection_id": collection, "tag": "campaign"})
    assert set(items) == {
        uuid for key, uuid in uuids.items() if key not in {"outside", "deleted", "missing", "untagged", "partial"}
    }
    assert total == len(items)


@pytest.mark.parametrize("sort", ["oldest", "newest"])
def test_stable_pages(catalog, sort):
    client, collection, uuids = catalog
    expected = [uuids[key] for key in MATCHES_OLDEST]
    if sort == "newest":
        expected.reverse()
    params = harbor_filters(collection, sort=sort, limit=4)
    paged = []
    for offset in range(0, len(expected), 4):
        total, items = get_page(client, {**params, "offset": offset})
        assert total == len(expected)
        assert items == expected[offset:offset + 4]
        paged.extend(items)
    assert paged == expected
    for offset in (len(expected), 2**63 - 1):
        assert get_page(client, {**params, "offset": offset}) == (len(expected), [])


@pytest.mark.parametrize("params", [
    {"limit": -1}, {"limit": 0}, {"limit": 201}, {"limit": "x"}, {"limit": "1.5"},
    {"offset": -1}, {"offset": "1.5"}, {"offset": 2**63},
])
def test_invalid_pagination(catalog, params):
    client, _, _ = catalog
    assert client.get(ASSETS, params=params).status_code == 422


def get_csv(client, params):
    response = client.get(EXPORT, params=params)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="keepstack-assets.csv"'
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8"), newline=""))
    assert reader.fieldnames == CSV_FIELDS
    return list(reader)


@pytest.mark.parametrize("sort", ["oldest", "newest"])
def test_csv_matches_every_page(catalog, sort):
    client, collection, uuids = catalog
    params = harbor_filters(collection, sort=sort, limit=4, offset=4)
    total, second_page = get_page(client, params)
    assert len(second_page) == 4
    paged = []
    for offset in range(0, total, 4):
        paged.extend(get_page(client, {**params, "offset": offset})[1])

    rows = get_csv(client, params)
    assert [row["uuid"] for row in rows] == paged
    special = next(row for row in rows if row["uuid"] == uuids["match-01"])
    assert special == {
        "uuid": uuids["match-01"], "title": TITLE, "description": DESCRIPTION,
        "filename": FILENAME, "media_type": "image", "created_at": TIED_DATE,
        "tags": special["tags"],
    }
    assert json.loads(special["tags"]) == ["approved", "campaign", *[f"common-{i:02d}" for i in range(26)], EXTRA_TAG]
    assert [row["uuid"] for row in get_csv(client, {**params, "media_type": "document"})] == [uuids["document"]]


def test_empty_csv_untagged_assets_and_auth(catalog):
    client, collection, uuids = catalog
    assert get_csv(client, harbor_filters(collection, q="$%")) == []
    rows = get_csv(client, {"q": "untagged", "collection_id": collection})
    assert [(row["uuid"], json.loads(row["tags"])) for row in rows] == [(uuids["untagged"], [])]
    with TestClient(app) as anonymous:
        assert anonymous.get(EXPORT).status_code == 401


def test_http_edits_update_search_and_csv(catalog):
    client, collection, uuids = catalog
    uuid = uuids["match-01"]
    detail_path = f"{ASSETS}/{uuid}"
    params = harbor_filters(collection, include_tag=["approved", EXTRA_TAG])

    def assert_result(filters, expected):
        assert get_page(client, filters) == (len(expected), expected)
        rows = get_csv(client, filters)
        assert [row["uuid"] for row in rows] == expected
        return rows

    assert_result(params, [uuid])
    assert_result({**params, "q": "海面"}, [uuid])
    assert_result({**params, "q": "lighthouse"}, [])
    title, description = 'Lighthouse, "灯塔"', "潮汐档案\r\n已修订"
    edited = client.patch(detail_path, json={"title": title, "description": description})
    assert edited.status_code == 200
    assert_result(params, [])
    assert_result({**params, "q": "海面"}, [])
    for q in ("lighth", "潮汐"):
        row, = assert_result({**params, "q": q}, [uuid])
        assert (row["title"], row["description"]) == (title, description)

    assert client.post(f"{detail_path}/tags", json={"name": "  Proofed, VERIFIED  "}).status_code == 200
    new_tag = "proofed, verified"
    required = {**params, "q": "proofed", "include_tag": ["approved", new_tag]}
    row, = assert_result(required, [uuid])
    assert new_tag in json.loads(row["tags"])
    assert_result({**params, "q": "lighthouse", "exclude_tag": [new_tag]}, [])

    assert client.delete(f"{detail_path}/tags/{quote(new_tag)}").status_code == 200
    assert_result({**required, "q": "lighthouse"}, [])  # Tag filter
    assert_result({**params, "q": "proofed"}, [])  # FTS tags
    row, = assert_result({**params, "q": "lighthouse", "exclude_tag": [new_tag]}, [uuid])
    assert new_tag not in json.loads(row["tags"])
