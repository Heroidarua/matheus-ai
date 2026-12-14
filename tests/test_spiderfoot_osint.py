from __future__ import annotations

import pytest

import app.spiderfoot_osint as spiderfoot


def test_normalize_public_domain():
    assert spiderfoot.normalize_spiderfoot_target("https://example.com") == "example.com"


def test_normalize_public_ip():
    assert spiderfoot.normalize_spiderfoot_target("8.8.8.8") == "8.8.8.8"


@pytest.mark.parametrize("target", [
    "127.0.0.1",
    "10.0.0.5",
    "192.168.1.10",
    "example.com/admin",
    "example.com:8080",
    "example.com/path",
    "example",
    "192.0.2.10",
])
def test_reject_non_public_or_non_host_targets(target):
    with pytest.raises(ValueError):
        spiderfoot.normalize_spiderfoot_target(target)


def test_osint_intent_requires_public_target():
    assert spiderfoot.is_spiderfoot_request("Investigue o domínio example.com")
    assert spiderfoot.is_spiderfoot_request("Faça uma análise OSINT de 8.8.8.8")
    assert spiderfoot.is_spiderfoot_request("Pesquise os subdomínios de example.com")
    assert not spiderfoot.is_spiderfoot_request("Investigue a história da internet")
    assert not spiderfoot.is_spiderfoot_request("Pesquise notícias sobre example.com")


def test_spiderfoot_is_opt_in_and_requires_digest_credentials(monkeypatch):
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_ENABLED", True)
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_URL", "http://127.0.0.1:5001")
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_USERNAME", "")
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_PASSWORD", "")
    assert not spiderfoot.is_spiderfoot_configured()

    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_USERNAME", "ada-m")
    assert not spiderfoot.is_spiderfoot_configured()

    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_PASSWORD", "test-secret")
    assert spiderfoot.is_spiderfoot_configured()


def test_spiderfoot_rejects_non_loopback_api_even_with_credentials(monkeypatch):
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_ENABLED", True)
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_URL", "http://example.com:5001")
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_USERNAME", "ada-m")
    monkeypatch.setattr(spiderfoot, "SPIDERFOOT_PASSWORD", "test-secret")
    assert not spiderfoot.is_spiderfoot_configured()



def test_spiderfoot_requires_explicit_ownership_or_consent():
    assert spiderfoot.is_spiderfoot_request("Investigue o domínio example.com")
    assert not spiderfoot.is_authorized_spiderfoot_request(
        "Investigue o domínio example.com"
    )
    assert spiderfoot.is_authorized_spiderfoot_request(
        "Investigue example.com, tenho autorização expressa do proprietário"
    )
    assert spiderfoot.is_authorized_spiderfoot_request(
        "Faça OSINT no meu domínio example.com"
    )


def test_spiderfoot_requires_one_unambiguous_target():
    assert spiderfoot.extract_spiderfoot_target(
        "Investigue o domínio example.com"
    ) == "example.com"
    assert spiderfoot.extract_spiderfoot_target(
        "Investigue example.com e example.org"
    ) is None
    assert not spiderfoot.is_authorized_spiderfoot_request(
        "Investigue example.com e example.org, tenho autorização"
    )
