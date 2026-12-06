import json
import os
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

import app.api.corpus as corpus_api
import app.api.health as health_api
from app.config import Settings
from app.main import app
from app.models.index import RefreshResponse


ROOT = Path(__file__).resolve().parents[1]


def test_scheme_manifest_has_exactly_the_five_supported_schemes():
    manifest = json.loads((ROOT / "data/schemes.json").read_text())
    schemes = manifest["schemes"]

    assert len(schemes) == 5
    assert len({scheme["scheme_id"] for scheme in schemes}) == 5
    assert all(scheme["groww_discovery_url"].startswith("https://groww.in/") for scheme in schemes)
    assert all(
        scheme["hdfc_official_source_urls"]
        and scheme["factsheet_url"].startswith("https://")
        for scheme in schemes
    )
    assert all(
        scheme["sid_url"].startswith("https://")
        and scheme["kim_url"].startswith("https://")
        and scheme["amfi_source_urls"]
        and scheme["sebi_source_urls"]
        for scheme in schemes
    )


def test_source_allowlist_restricts_official_domains():
    allowlist = json.loads((ROOT / "data/source_allowlist.json").read_text())
    schemes = json.loads((ROOT / "data/schemes.json").read_text())["schemes"]

    assert allowlist["require_https"] is True
    assert "*.hdfcfund.com" in allowlist["allowed_hosts"]
    assert "*.amfiindia.com" in allowlist["allowed_hosts"]
    assert "*.sebi.gov.in" in allowlist["allowed_hosts"]
    assert "*.groww.in" in allowlist["allowed_hosts"]
    assert set(allowlist["groww_scheme_urls"]) == {
        scheme["groww_discovery_url"] for scheme in schemes
    }


def test_health_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(
        health_api,
        "get_settings",
        lambda: Settings(active_index_path=str(tmp_path / "index")),
    )
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}

        corpus = client.get("/health/corpus")
        assert corpus.status_code == 200
        assert corpus.json()["status"] == "unavailable"


def test_chat_contract_accepts_uuid_and_enforces_question_limit():
    with TestClient(app) as client:
        response = client.post(
            "/api/chat",
            json={"thread_id": str(uuid4()), "question": "What is the expense ratio?"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["mode"] == "clarification"
        assert body["source_url"].startswith("https://")
        assert "thread_id" in body
        assert "Last updated from sources:" in body["answer"]

        invalid = client.post(
            "/api/chat",
            json={"thread_id": str(uuid4()), "question": ""},
        )
        assert invalid.status_code == 422


def test_refresh_requires_constant_time_bearer(monkeypatch):
    monkeypatch.setenv("CORPUS_REFRESH_SECRET", "test-refresh-secret")
    monkeypatch.setattr(
        corpus_api,
        "refresh_corpus_index",
        lambda index_root: RefreshResponse(status="ok", index_version="test-version"),
    )

    with TestClient(app) as client:
        unauthorized = client.post("/internal/corpus/refresh")
        assert unauthorized.status_code == 401

        accepted_secret = client.post(
            "/internal/corpus/refresh",
            headers={"Authorization": "Bearer test-refresh-secret"},
        )
        assert accepted_secret.status_code == 200
        assert accepted_secret.json()["status"] == "ok"
