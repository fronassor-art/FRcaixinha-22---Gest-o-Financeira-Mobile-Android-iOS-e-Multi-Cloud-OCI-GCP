"""Pure tests of approved terms; never grant an entitlement."""
from datetime import datetime, timedelta, timezone
import pytest
from backend.scripts import frfinance_r105c475_institutional_terms as m


def prepare(at, **changes):
    args = dict(recorded_at=at, plan="INTERMEDIARIO",
                members_limit=50, quotas_limit=50, status="ACTIVE")
    return m.prepare_terms(**{**args, **changes})


@pytest.mark.parametrize("at", [m.WINDOW_START, m.WINDOW_START + timedelta(days=87),
                                m.WINDOW_END - timedelta(microseconds=1)])
def test_effective_start_is_recorded_instant_and_end_never_extends(at):
    result = prepare(at)
    assert datetime.fromisoformat(result["valid_from"]) == at
    assert datetime.fromisoformat(result["valid_until"]) == m.WINDOW_END
    assert result["automatic_renewal"] is False
    assert result["commercial_payment_required"] is False
    assert result["concession_authorized"] is False
    assert result["production_authorized"] is False
    assert result["decision_sha256"] == m.decision_digest()


@pytest.mark.parametrize("at", [m.WINDOW_START - timedelta(microseconds=1), m.WINDOW_END,
                                m.WINDOW_END + timedelta(days=1)])
def test_no_backdating_or_extension(at):
    with pytest.raises(ValueError, match="OUTSIDE_APPROVED_WINDOW"):
        prepare(at)


@pytest.mark.parametrize("changes", [
    {"plan": "ESSENCIAL"}, {"plan": "AMPLIADO"}, {"plan": "intermediario"},
    {"members_limit": 49}, {"quotas_limit": 51}, {"members_limit": 50.0},
    {"quotas_limit": True}, {"status": "BLOCKED_PENDING_CEILING"},
])
def test_catalog_drift_denied(changes):
    with pytest.raises(ValueError, match="PLAN_CATALOG_MISMATCH"):
        prepare(m.WINDOW_START, **changes)


def test_naive_timestamp_denied():
    with pytest.raises(ValueError, match="TIMESTAMP_REQUIRED"):
        prepare(datetime(2027, 1, 1))


def test_timezone_equivalence():
    assert prepare(m.WINDOW_START) == prepare(m.WINDOW_START.astimezone(timezone.utc))
