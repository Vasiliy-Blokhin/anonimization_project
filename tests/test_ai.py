"""Тесты клиента AI Manager и смыслового расширения."""
from __future__ import annotations

import json

import pytest

from app.ai import AiError, AiManagerClient


class TestParseTerms:
    def test_basic(self):
        terms = AiManagerClient._parse_terms(
            '["абонент", "договор", "Customer", "договор", 5]', ["customer"], 40)
        assert terms == ["абонент", "договор", "5"]

    def test_dedupes_existing(self):
        terms = AiManagerClient._parse_terms(
            '["customer", "invoice"]', ["customer", "invoice"], 40)
        assert terms == []

    def test_limit(self):
        terms = AiManagerClient._parse_terms(
            json.dumps([f"t{i}" for i in range(100)]), [], 10)
        assert len(terms) == 10

    def test_no_json(self):
        with pytest.raises(AiError):
            AiManagerClient._parse_terms("пояснение без массива", [], 40)

    def test_bad_json(self):
        with pytest.raises(AiError):
            AiManagerClient._parse_terms('["a",', [], 40)


class TestExpandTerms:
    def test_expand_via_stub_chat(self, monkeypatch):
        client = AiManagerClient("http://x/", "pw", "model")
        monkeypatch.setattr(
            client, "chat",
            lambda prompt, timeout=None, **kw: {
                "model": "model",
                "choices": [{"message": {"content":
                    '["абонент", "договор", "customer"]'}}],
            })
        terms = client.expand_terms("биллинг оператора связи", ["customer"])
        assert "абонент" in terms and "договор" in terms
        assert "customer" not in terms  # уже есть в списке

    def test_configured(self):
        assert not AiManagerClient("", "").configured
        assert AiManagerClient("http://x", "").configured


class TestHttpAgainstStub:
    """Эндпоинт /ai/expand через API с подменённым клиентом."""

    def test_expand_endpoint(self, client, manager, sample_repo, monkeypatch):
        project = manager.create_project("ИИ", str(sample_repo))
        slug = project["slug"]

        stub = AiManagerClient("http://stub", "", "")
        stub.expand_terms = lambda semantic, existing, **kw: ["абонент", "договор"]
        monkeypatch.setattr("app.api.routes.get_ai_client", lambda: stub)

        res = client.post(f"/api/projects/{slug}/ai/expand",
                          json={"semantic": "биллинг", "existing": "customer"})
        assert res.status_code == 200, res.text
        assert res.json()["terms"] == ["абонент", "договор"]

    def test_expand_ai_error(self, client, manager, sample_repo, monkeypatch):
        project = manager.create_project("ИИ-ошибка", str(sample_repo))
        slug = project["slug"]

        def boom(semantic, existing, **kw):
            raise AiError("AI Manager недоступен: no route")

        stub = AiManagerClient("http://stub", "", "")
        stub.expand_terms = boom
        monkeypatch.setattr("app.api.routes.get_ai_client", lambda: stub)

        res = client.post(f"/api/projects/{slug}/ai/expand",
                          json={"semantic": "биллинг", "existing": ""})
        assert res.status_code == 400
        assert "недоступен" in res.json()["detail"]

    def test_expand_requires_semantic(self, client, manager, sample_repo):
        project = manager.create_project("ИИ-пусто", str(sample_repo))
        res = client.post(f"/api/projects/{project['slug']}/ai/expand",
                          json={"semantic": "  "})
        assert res.status_code == 400
