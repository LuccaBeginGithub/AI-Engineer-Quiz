import threading

import pytest
from fastapi.testclient import TestClient

from keepstack import db
from keepstack.app import app
from keepstack.config import config
from tests.search_demo import EXTRA_TAG, MATCHES_OLDEST, seed_search_demo

ASSETS = "/api/assets"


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
