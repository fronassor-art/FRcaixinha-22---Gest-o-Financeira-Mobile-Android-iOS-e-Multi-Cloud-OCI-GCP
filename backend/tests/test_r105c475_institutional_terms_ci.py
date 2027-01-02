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

from backend.scripts import frfinance_r105c490_oracle_institutional_binding as binding

def good_binding():
    return dict(owner_boxes=1,pinned_boxes=1,eligible_bindings=1,eligible_plans=1,
                commercial_overlaps=0,commercial_review_required=0,published_documents=0,
                registered_cycles=0,operator_full_visibility=True)

def test_r105c490_binding_never_concedes_and_documents_are_separate():
    result=binding.binding_report(good_binding())
    assert result["binding_prerequisites_match"] is True
    assert result["published_documents"]==result["registered_cycles"]==0
    assert result["concession_authorized"] is result["production_authorized"] is False

@pytest.mark.parametrize("key,value", [
    ("owner_boxes",2),("pinned_boxes",0),("eligible_bindings",0),("eligible_bindings",2),
    ("eligible_plans",0),("commercial_overlaps",1),("commercial_review_required",1),
    ("operator_full_visibility",False)])
def test_r105c490_binding_denies_missing_or_ambiguous(key,value):
    result=binding.binding_report({**good_binding(),key:value})
    assert not result["binding_prerequisites_match"] and key in result["blocking"]

@pytest.mark.parametrize("bad", ["x","a"*63,"A"*64,"'"+"a"*63,None,True])
def test_r105c490_rejects_invalid_hash_pins(bad):
    with pytest.raises(ValueError,match="BINDING_PINS_REQUIRED"):
        binding.oracle_guard(bad,"b"*64)

def test_r105c490_preview_role_split_and_rollback():
    for undo in (False,True):
        sql=binding.render_empty_storage_review("a"*64,"b"*64,undo=undo)
        assert sql.endswith("ROLLBACK;\n") and "COMMIT;" not in sql
        assert "session_user<>'frc_ai_owner'" in sql and "inet_server_addr() IS NOT NULL" in sql
        assert "NOT rolsuper AND NOT rolbypassrls AND NOT rolcanlogin" in sql
        assert "m.role='TENANT_ADMIN' AND m.status='ATIVA'" in sql
        assert "CREATE FUNCTION" not in sql and "INSERT INTO" not in sql and "GRANT " not in sql
        assert "FR_FINANCE_R105C490_EMPTY_STORAGE_REVIEW" in sql
