import asyncio
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from backend.app import v23_transaction as transaction


def _dsn():
    return "postgresql://frc_ai_app:unit-test-only@127.0.0.1:5433/frcaixinha_aistudio_dev"


def _env(dsn):
    return {
        "DATABASE_URL": dsn,
        "ENVIRONMENT": "homologation",
        "PIX_REAL": "OFF",
        "PAGAMENTOS_REAIS": "OFF",
        "ATIVACAO_REAL": "OFF",
    }


def test_r105c98_read_binding_accepts_only_existing_app_target():
    dsn = _dsn()
    assert transaction._read_executor_binding(dsn, _env(dsn)) == dsn
    for changed in (
        {"DATABASE_URL": dsn.replace("frc_ai_app", "frc_ai_owner")},
        {"DATABASE_URL": dsn.replace("5433", "5432")},
        {"ENVIRONMENT": "production"},
        {"PIX_REAL": "ON"},
        {"PAGAMENTOS_REAIS": "ON"},
        {"ATIVACAO_REAL": "ON"},
        {"GITHUB_ACTIONS": "true"},
        {"FRCAIXINHA_CI_ISOLATED": "1"},
    ):
        env = _env(dsn)
        env.update(changed)
        with pytest.raises(HTTPException) as error:
            transaction._read_executor_binding(dsn, env)
        assert error.value.status_code == 503
        assert "unit-test-only" not in str(error.value.detail)


def test_read_transaction_is_serializable_readonly_and_catalog_attested(monkeypatch):
    dsn = _dsn()
    monkeypatch.setattr(transaction.settings, "DATABASE_URL", dsn)
    monkeypatch.setattr(transaction.os, "environ", _env(dsn))

    class Tx:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Connection:
        def __init__(self):
            self.transaction_kwargs = None
            self.fetchval_calls = []
            self.fetchrow_calls = []

        def transaction(self, **kwargs):
            self.transaction_kwargs = kwargs
            return Tx(**kwargs)

        async def fetchval(self, statement, *args):
            self.fetchval_calls.append((statement, args))
            return True

        async def fetchrow(self, statement, *args):
            self.fetchrow_calls.append((statement, args))
            return {"ok": True}

    class Acquire:
        def __init__(self, conn):
            self.conn = conn

        async def __aenter__(self):
            return self.conn

        async def __aexit__(self, *args):
            return False

    class Pool:
        def __init__(self, conn):
            self.conn = conn

        def acquire(self):
            return Acquire(self.conn)

    conn = Connection()
    catalog_calls = []

    async def get_pool():
        return Pool(conn)

    async def verify_catalog(connection, **kwargs):
        catalog_calls.append((connection, kwargs))

    monkeypatch.setattr(transaction, "get_db_pool", get_pool)
    monkeypatch.setattr(transaction, "verify_v23_read_catalog", verify_catalog)
    statement = next(s for s in transaction.V23_READ_STATEMENTS if "fr_v23_workspace" in s)
    args = ("a" * 64, uuid4(), uuid4(), 0)
    result = asyncio.run(transaction.V23ReadTransaction().fetchrow(statement, *args))

    assert result == {"ok": True}
    assert conn.transaction_kwargs == {
        "isolation": "serializable", "readonly": True, "deferrable": True,
    }
    assert conn.fetchval_calls == [(
        transaction._READ_EXECUTOR_IDENTITY,
        ("frc_ai_app", "frcaixinha_aistudio_dev", 5433),
    )]
    assert catalog_calls == [(conn, {"owner_name": "frc_ai_v23_owner", "relation_owner": "frc_ai_owner", "disposable_ci": False, "require_obligations": False})]
    assert conn.fetchrow_calls == [(statement, args)]


def test_read_transaction_rejects_mutation_identity_failure_and_reuse(monkeypatch):
    tx = transaction.V23ReadTransaction()
    with pytest.raises(HTTPException) as error:
        asyncio.run(tx.fetchrow("DELETE FROM public.contributions", "x", uuid4()))
    assert error.value.status_code == 503

    dsn = _dsn()
    monkeypatch.setattr(transaction.settings, "DATABASE_URL", dsn)
    monkeypatch.setattr(transaction.os, "environ", _env(dsn))

    class Tx:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Conn:
        fetched = False
        def transaction(self, **kwargs):
            assert kwargs == {"isolation": "serializable", "readonly": True, "deferrable": True}
            return Tx()
        async def fetchval(self, statement, *args): return False
        async def fetchrow(self, *args):
            self.fetched = True
            raise AssertionError("data query ran after identity rejection")

    class Acquire:
        async def __aenter__(self): return conn
        async def __aexit__(self, *args): return False

    class Pool:
        def acquire(self): return Acquire()

    conn = Conn()
    async def get_pool(): return Pool()
    monkeypatch.setattr(transaction, "get_db_pool", get_pool)
    fresh = transaction.V23ReadTransaction()
    statement = next(s for s in transaction.V23_READ_STATEMENTS if "fr_v23_workspace" in s)
    args = ("a" * 64, uuid4(), uuid4(), 0)
    with pytest.raises(HTTPException) as error:
        asyncio.run(fresh.fetchrow(statement, *args))
    assert error.value.status_code == 503
    assert conn.fetched is False
    with pytest.raises(HTTPException):
        asyncio.run(fresh.fetchrow(statement, *args))


@pytest.mark.parametrize("args", [
    (), ("a" * 64,), (object(), uuid4(), uuid4(), 0),
    ("a" * 64, uuid4(), uuid4(), True),
    ("a" * 64, UUID(int=0), uuid4(), 0),
    ("a" * 64, uuid4(), uuid4(), 0, "extra"),
])
def test_read_transaction_rejects_malformed_argument_shapes_before_connection(args):
    statement = next(s for s in transaction.V23_READ_STATEMENTS if "fr_v23_workspace" in s)
    with pytest.raises(HTTPException) as error:
        asyncio.run(transaction.V23ReadTransaction().fetchrow(statement, *args))
    assert error.value.status_code == 503
    assert error.value.detail == "Authenticated read not registered."


def test_read_argument_signature_rejects_datetime_for_date_and_accepts_date():
    statement = next(s for s in transaction.V23_READ_STATEMENTS if "fr_v23_contribution_position" in s)
    base = ("a" * 64, uuid4(), uuid4(), uuid4())
    assert not transaction._valid_call_shape(statement, (*base, __import__("datetime").datetime(2026, 12, 1)), read_only=True)
    assert transaction._valid_call_shape(statement, (*base, __import__("datetime").date(2026, 12, 1)), read_only=True)


@pytest.mark.parametrize("statement,args", [
    ("SELECT public.fr_v23_cycle($1)", ()),
    ("SELECT public.fr_v23_cycle($1,$2)", ("a" * 64, uuid4())),
    ("SELECT public.fr_v23_record($1,$2)", ("a" * 64, uuid4())),
])
def test_legacy_transaction_rejects_malformed_calls_without_index_error(statement, args):
    with pytest.raises(HTTPException) as error:
        asyncio.run(transaction.V23Transaction().fetchrow(statement, *args))
    assert error.value.status_code == 503
    assert error.value.detail == "Operação transacional não registrada."


def test_read_binding_allows_only_exact_disposable_pg18_ci_target():
    dsn = "postgresql://frcaixinha_pg18_app:ci-test-only@127.0.0.1:5432/frcaixinha_ci"
    env = {
        "DATABASE_URL": dsn, "ENVIRONMENT": "development",
        "GITHUB_ACTIONS": "true", "FRCAIXINHA_CI_ISOLATED": "1",
        "PIX_REAL": "OFF", "PAGAMENTOS_REAIS": "OFF", "ATIVACAO_REAL": "OFF",
    }
    assert transaction._read_executor_binding(dsn, env) == dsn
    for changed in (
        {"DATABASE_URL": dsn.replace("5432", "5433")},
        {"GITHUB_ACTIONS": "false"},
        {"FRCAIXINHA_CI_ISOLATED": "0"},
        {"FRCAIXINHA_TERMUX_LOCAL_API": "1"},
        {"PIX_REAL": "ON"},
    ):
        altered = dict(env, **changed)
        with pytest.raises(HTTPException):
            transaction._read_executor_binding(dsn, altered)

def test_document_form_options_uses_bound_argument_signature():
    statement = "SELECT public.fr_v23_form_options($1,$2,NULL::uuid,'DOCUMENT',$3)::text AS payload"
    args = ("a" * 64, uuid4(), 0)
    assert transaction._valid_call_shape(statement, args, read_only=True)
    assert not transaction._valid_call_shape(statement, ("a" * 64, uuid4(), True), read_only=True)

def test_cycle_form_options_keeps_full_function_signature():
    statement = "SELECT public.fr_v23_form_options($1,$2,$3,$4,$5)::text AS payload"
    args = ("a" * 64, uuid4(), uuid4(), "ADMIT", 0)
    assert transaction._valid_call_shape(statement, args, read_only=True)



def test_r105c138_successor_read_is_not_in_historical_or_write_contract():
    from app.member_read_contracts import CONTRACT_SQL
    from app.v23_sql_contract import PRODUCT_SQL
    assert len(PRODUCT_SQL) == 29
    assert CONTRACT_SQL not in PRODUCT_SQL
    assert CONTRACT_SQL in transaction.V23_READ_STATEMENTS_SUCCESSOR
    assert CONTRACT_SQL not in transaction.V23_READ_STATEMENTS
    args = ("a" * 64, uuid4(), None)
    assert transaction._valid_call_shape(CONTRACT_SQL, args, read_only=True)
    assert not transaction._valid_call_shape(CONTRACT_SQL, args, read_only=False)
    with pytest.raises(HTTPException) as error:
        asyncio.run(transaction.V23Transaction().fetchrow(CONTRACT_SQL, *args))
    assert error.value.status_code == 503


def test_r105c231_preview_projection_shapes_are_readonly_and_tenant_bound():
    from app.v23_previews_read import MEMBER_STATEMENT, INTEGRITY_STATEMENT
    tenant=uuid4()
    token="a"*64
    assert transaction._valid_call_shape(MEMBER_STATEMENT,(token,tenant,2026,None),read_only=True)
    assert transaction._valid_call_shape(MEMBER_STATEMENT,(token,tenant,2026,uuid4()),read_only=True)
    assert transaction._valid_call_shape(INTEGRITY_STATEMENT,(token,tenant,2026),read_only=True)
    assert not transaction._valid_call_shape(MEMBER_STATEMENT,(token,tenant,2101,None),read_only=True)
    assert not transaction._valid_call_shape(MEMBER_STATEMENT,(token,tenant,2026,None),read_only=False)
    assert not transaction._valid_call_shape(INTEGRITY_STATEMENT,(token,UUID(int=0),2026),read_only=True)


def _staging_env():
    dsn = _dsn() + "?sslmode=verify-full"
    return dsn, dict(_env(dsn), ENVIRONMENT="staging",
                     FRFINANCE_MEMBER_READONLY_PILOT="1",
                     FRFINANCE_MEMBER_READ_CONTRACTS="1",
                     PRODUCTION="BLOCKED", FR_FINANCE_REAL_PAYMENTS="OFF",
                     FR_FINANCE_PIX_REAL="0", FR_FINANCE_REAL_USER_ACTIVATION="0")


@pytest.mark.parametrize("profile", ["R105C342_TRANSITION", "R105C342_SUCCESSOR"])
def test_r105c345_read_profile_is_explicit_staging_pilot_only(profile):
    dsn, env = _staging_env()
    assert transaction._staging_read_profile(dsn, env) == "LEGACY"
    key = transaction._READ_PROFILE_KEY
    env[key] = profile
    assert transaction._staging_read_profile(dsn, env) == profile
    for changed in (
        {key: ""}, {key: "1"}, {"ENVIRONMENT": "production"},
        {"ENVIRONMENT": "homologation"}, {"GITHUB_ACTIONS": "true"},
        {"FRCAIXINHA_CI_ISOLATED": "1"}, {"FRCAIXINHA_TERMUX_LOCAL_API": "1"},
        {"FRCAIXINHA_TEST_AUTH": "1"}, {"FRFINANCE_MEMBER_READONLY_PILOT": "0"},
        {"FRFINANCE_MEMBER_READ_CONTRACTS": "0"}, {"PRODUCTION": "GO"},
        {"PIX_REAL": "ON"}, {"PAGAMENTOS_REAIS": "ON"}, {"ATIVACAO_REAL": "ON"},
        {"FR_FINANCE_REAL_PAYMENTS": "ON"}, {"FR_FINANCE_PIX_REAL": "1"},
        {"FR_FINANCE_REAL_USER_ACTIVATION": "1"}, {"DATABASE_URL": _dsn()},
    ):
        with pytest.raises(HTTPException) as error:
            transaction._staging_read_profile(dsn, dict(env, **changed))
        assert error.value.status_code == 503
    from backend.app.member_readonly_pilot import pilot_request_allowed
    path = "/api/v1/tenants/" + str(uuid4()) + "/v23/manual-receipts"
    assert not pilot_request_allowed("POST", path, env)
    assert not pilot_request_allowed("POST", path + "/" + str(uuid4()) + "/confirm", env)


@pytest.mark.parametrize("profile,kwargs", [
    ("R105C342_TRANSITION", {"manual_transition": True}),
    ("R105C342_SUCCESSOR", {"manual_successor": True}),
])
@pytest.mark.parametrize("failure", [None, "catalog", "config", "identity"])
def test_r105c345_profile_is_bound_to_read_transaction(monkeypatch, profile, kwargs, failure):
    from backend.app.v23_read_boundary import V23ReadAttestationError
    dsn, env = _staging_env()
    env[transaction._READ_PROFILE_KEY] = profile
    monkeypatch.setattr(transaction.settings, "DATABASE_URL", dsn)
    monkeypatch.setattr(transaction.os, "environ", env)
    from backend.app.database import _pool_binding
    assert _pool_binding(dsn, env) != _pool_binding(dsn, dict(env, **{
        transaction._READ_PROFILE_KEY: "R105C342_OTHER"
    }))
    calls = []
    class Context:
        async def __aenter__(self): return conn
        async def __aexit__(self, *args): return False
    class Connection:
        def transaction(self, **options):
            assert options == dict(isolation="serializable", readonly=True, deferrable=True)
            calls.append("transaction")
            return Context()
        async def fetchval(self, statement, *args):
            assert statement == transaction._READ_EXECUTOR_IDENTITY
            assert args == ("frc_ai_app", "frcaixinha_aistudio_dev", 5433)
            calls.append("identity")
            return failure != "identity"
        async def fetchrow(self, statement, *args):
            calls.append("read")
            return {"ok": True}
    conn = Connection()
    class Pool:
        def acquire(self): return Context()
    async def pool():
        calls.append("pool")
        return Pool()
    async def catalog(connection, **options):
        assert connection is conn
        assert options == dict(owner_name="frc_ai_v23_owner", relation_owner="frc_ai_owner",
                               disposable_ci=False, require_obligations=True, **kwargs)
        calls.append("catalog")
        if failure == "catalog":
            raise V23ReadAttestationError("V23_READ_CATALOG_INVALID")
        if failure == "config":
            env[transaction._READ_PROFILE_KEY] = "R105C342_OTHER"
    monkeypatch.setattr(transaction, "get_db_pool", pool)
    monkeypatch.setattr(transaction, "verify_v23_read_catalog", catalog)
    statement = next(s for s in transaction.V23_READ_STATEMENTS if "fr_v23_workspace" in s)
    call = transaction.V23ReadTransaction().fetchrow(statement, "a"*64, uuid4(), uuid4(), 0)
    if failure is None:
        assert asyncio.run(call) == {"ok": True}
        assert calls == ["pool", "transaction", "identity", "catalog", "read"]
    else:
        with pytest.raises(HTTPException) as error:
            asyncio.run(call)
        assert error.value.status_code == 503
        assert calls == (["pool", "transaction", "identity"] if failure == "identity"
                         else ["pool", "transaction", "identity", "catalog"])
