from __future__ import annotations

import pytest

from app.spiderfoot_osint import (
    is_spiderfoot_configured,
    is_spiderfoot_request,
    normalize_spiderfoot_target,
)


def test_normalize_public_domain():
    assert normalize_spiderfoot_target("https://example.com") == "example.com"


def test_normalize_public_ip():
    assert normalize_spiderfoot_target("8.8.8.8") == "8.8.8.8"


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
        normalize_spiderfoot_target(target)


def test_osint_intent_requires_public_target():
    assert is_spiderfoot_request("Investigue o domínio example.com")
    assert is_spiderfoot_request("Faça uma análise OSINT de 8.8.8.8")
    assert is_spiderfoot_request("Pesquise os subdomínios de example.com")
    assert not is_spiderfoot_request("Investigue a história da internet")
    assert not is_spiderfoot_request("Pesquise notícias sobre example.com")


def test_spiderfoot_is_opt_in():
    assert not is_spiderfoot_configured()
