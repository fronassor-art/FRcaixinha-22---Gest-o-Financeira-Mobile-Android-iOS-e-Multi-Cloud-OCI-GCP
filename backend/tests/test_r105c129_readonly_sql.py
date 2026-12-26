import pytest
from pathlib import Path

from backend.app import v23_read_boundary as boundary


HISTORICAL = Path("backend/tests/sql/r105c102_v23_attested_ci_only.sql")
CI_FIXTURE = Path("backend/tests/sql/r105c129_v23_readonly_ci_only.sql")
LEGACY_CANDIDATE = Path("backend/migrations/candidates/r105c129_v23_readonly_auth.sql")
OPERATIONAL_APPLY = Path("backend/migrations/candidates/r105c157_v23_readonly_auth_operational.sql")
OPERATIONAL_ROLLBACK = Path("backend/migrations/candidates/r105c157_v23_readonly_auth_rollback.sql")


def _actor_block(sql):
    marker = "CREATE OR REPLACE FUNCTION public.fr_v23_actor("
    if marker not in sql:
        marker = "CREATE FUNCTION public.fr_v23_actor("
    start = sql.index(marker)
    markers = [x for x in ("END $$;", "$function$;") if x in sql[start:]]
    marker_end = min(sql.index(x, start) for x in markers)
    end = marker_end + len(next(x for x in ("END $$;", "$function$;") if sql.startswith(x, marker_end)))
    return sql[start:end]


def test_r105c129_disposable_schema_starts_from_exact_predecessor_actor():
    old = _actor_block(HISTORICAL.read_text())
    ci = _actor_block(CI_FIXTURE.read_text())
    assert "FOR SHARE OF s,u,t,m;" in old
    assert "current_setting('transaction_read_only')" not in old
    assert ci == old


def test_r105c129_legacy_candidate_preserves_locks_for_write():
    sql = LEGACY_CANDIDATE.read_text()
    block = _actor_block(sql)
    assert all(x in sql for x in ("CANDIDATE_ONLY", "DO_NOT_APPLY", "OPERATIONAL_AUTHORIZATION_REQUIRED"))
    assert "current_setting('transaction_read_only')='on'" in block
    assert "FOR SHARE OF s,u,t,m;" in block


def test_r105c157_operational_apply_and_rollback_are_digest_and_identity_gated():
    apply = OPERATIONAL_APPLY.read_text()
    rollback = OPERATIONAL_ROLLBACK.read_text()
    for sql in (apply, rollback):
        assert all(x in sql for x in (
            "CANDIDATE_ONLY", "DO_NOT_APPLY", "OPERATIONAL_AUTHORIZATION_REQUIRED",
            "frcaixinha_aistudio_dev", "frc_ai_owner", "frc_ai_v23_owner",
            "server_version_num", "current_setting('port')='5433'",
            "proacl", "proconfig", "prosecdef", "IS DISTINCT FROM",
            "search_path=pg_catalog, pg_temp", "inet_server_addr()=inet '172.18.0.2'",
        ))
    assert "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c" in apply
    assert "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61" in apply
    assert "a2e1b0e63ede8d93c15df7be99d6af9de397e665cb41325891b94a24bc383d61" in rollback
    assert "f714bbf0a96e356162c49d11c35da847ed62015c402263548b0724160d60fc8c" in rollback
    assert "FOR SHARE OF s,u,t,m;" in apply
    assert "FOR SHARE OF s,u,t,m;" in rollback
    assert "END $function$;" in rollback
    expected_owner = "expected_actor_owner := CASE WHEN approved_ci THEN 'frcaixinha_pg18_v23_owner_ci' ELSE 'frc_ai_v23_owner' END"
    assert expected_owner in apply
    assert expected_owner in rollback
    assert "R105C157_POSTCONDITION_BODY_DRIFT:%" in apply
    assert "R105C157_ROLLBACK_POSTCONDITION_BODY_DRIFT:%" in rollback
    assert "R105C157_POSTCONDITION_ACL_DRIFT" in apply
    assert "R105C157_ROLLBACK_POSTCONDITION_ACL_DRIFT" in rollback


def test_r105c157_candidates_do_not_change_acl_or_create_parallel_financial_objects():
    for path in (OPERATIONAL_APPLY, OPERATIONAL_ROLLBACK):
        sql = path.read_text().upper()
        assert "GRANT " not in sql and "REVOKE " not in sql
        assert "ALTER OWNER" not in sql
        assert "CREATE TABLE" not in sql
        assert "DROP " not in sql


def test_r105c157_inventory_pins_both_candidates_as_non_applicable():
    from backend.scripts import frfinance_m42540_release_schema_plan as plan
    rows = plan.readonly_auth_operational_inventory()
    assert {row["path"] for row in rows} == set(plan.READONLY_AUTH_OPERATIONAL_CANDIDATES)
    assert all(row["classification"] == "CANDIDATE_ONLY" for row in rows)
    assert all(row["application"] == "DO_NOT_APPLY" for row in rows)
    assert all(row["prerequisite"] == "OPERATIONAL_AUTHORIZATION_REQUIRED" for row in rows)
    assert all(row["apply_authorized"] is False for row in rows)
    assert plan.readonly_auth_operational_inventory(tracked={}) == []
    with pytest.raises(plan.PlanDenied, match="M42540_R105C157_CANDIDATE_SET"):
        plan.readonly_auth_operational_inventory(tracked={next(iter(plan.READONLY_AUTH_OPERATIONAL_CANDIDATES)): "partial"})


def test_r105c157_workflow_limits_schema_create_to_candidate_apply_and_revokes_before_http_suite():
    workflow = Path(".github/workflows/validacao-atualizacao.yml").read_text()
    marker = "# R105C157: the candidate owner needs schema CREATE only while"
    assert marker in workflow
    segment = workflow[workflow.index(marker):]
    grant = "GRANT CREATE ON SCHEMA public TO frcaixinha_pg18_v23_owner_ci"
    revoke = "REVOKE CREATE ON SCHEMA public FROM frcaixinha_pg18_v23_owner_ci"
    assert "R105C157_TEMP_CREATE_REVOKED=PASS" in segment
    apply = r"\i backend/migrations/candidates/r105c157_v23_readonly_auth_operational.sql"
    rollback = r"\i backend/migrations/candidates/r105c157_v23_readonly_auth_rollback.sql"
    assert segment.index(grant) < segment.index("SET ROLE frcaixinha_pg18_v23_owner_ci")
    assert segment.index(apply) < segment.index(rollback) < segment.rindex(apply)
    assert segment.rindex(apply) < segment.rindex(revoke) < segment.index("PYTHONPATH=backend python -B backend/tests/m41320_product_pg18_ci.py")
