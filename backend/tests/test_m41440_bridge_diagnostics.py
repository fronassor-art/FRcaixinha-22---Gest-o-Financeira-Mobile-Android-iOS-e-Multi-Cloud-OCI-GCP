import os
from datetime import datetime, timedelta, timezone

import pytest

from m41440_onboarding_form_bridge_ci import preliminary_view


def _env(monkeypatch):
    for name, value in {
        "GITHUB_ACTIONS": "true",
        "FRCAIXINHA_CI_ISOLATED": "1",
        "PGDATABASE": "frcaixinha_ci",
        "PGPORT": "5432",
        "PIX_REAL": "OFF",
        "PAGAMENTOS_REAIS": "OFF",
        "ATIVACAO_REAL": "OFF",
    }.items():
        monkeypatch.setenv(name, value)


def _login_payload(token="A" * 43):
    return {
        "preliminary_token": "frp_" + token,
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        "journey": {
            "user_id": "00000000-0000-4000-8000-000000000001",
            "tenant_id": "00000000-0000-4000-8000-000000000002",
            "role": "TENANT_ADMIN",
            "state": "SELECT_OFFER",
            "intent_id": None,
            "cents": None,
            "period": None,
            "ci_only": True,
            "operational_access": False,
        },
    }


def test_m41440_preliminary_login_json_roundtrip(monkeypatch):
    _env(monkeypatch)
    payload = _login_payload()
    assert preliminary_view("PRELIMINARY_LOGIN_VIEW", raw=payload) == payload["journey"]


def test_m41440_reports_validation_stage_without_payload(monkeypatch):
    _env(monkeypatch)
    payload = _login_payload(token="x" * 42)
    with pytest.raises(AssertionError, match="M41440_REJECTED:preliminary-login-validation") as error:
        preliminary_view("PRELIMINARY_LOGIN_VIEW", raw=payload)
    assert "frp_" not in str(error.value)
    assert payload["preliminary_token"] not in str(error.value)
