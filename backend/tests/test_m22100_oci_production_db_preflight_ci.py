"""M22100 OCI DB preflight: no network, only mock Pg catalogs."""
import pytest
from app.oci_production_db_preflight import (
    inspect_role,audit_production_db,DbPreflightBlocked,ROLES,TABLES)
from test_m22000_production_auth_gate_ci import safe_env

class Result:
    def __init__(self,value):self.value=value
    def fetchone(self):return self.value
    def fetchall(self):return self.value

class Fake:
    def __init__(self,role):
        self.role=role
        self.identity=("frfinance_prod",role,role,180006,"on")
        self.tls=(True,)
        self.flags=(True,False,False,False,False,False)
        self.rls=[(name,True,True) for name in TABLES]
        user_cols = ["id","email","full_name","status","is_master"]
        self.grants = [
            ("users", [], ["id","full_name"] if role=="frc_ai_app" else user_cols, [], [], []),
            ("credentials", [], ["user_id","password_hash"] if role=="frc_ai_verifier" else [], [], [], []),
            ("sessions", [], ["id","user_id","token_hash","active_role","active_tenant_id",
                             "expires_at","revoked_at","created_at"] if role=="frc_ai_auth" else [], [], [], []),
            ("auth_login_proofs", [], [], ["proof_hash","user_id","expires_at","credential_fingerprint"]
             if role=="frc_ai_verifier" else [], [], []),
        ]
        self.auth_functions = [(name,) for name in (
            "auth_active_membership_contexts(text)", "auth_active_memberships(text)",
            "auth_issue_pending_session(uuid, text, text)", "auth_login_rate_check(text)",
            "auth_login_rate_failure(text)", "auth_login_rate_success(text)",
            "auth_promote_pending_session(text, character varying, uuid)",
            "auth_refresh_session(text)", "auth_revoke_all_sessions(text)",
            "auth_revoke_owned_session(text, uuid)", "auth_revoke_session(text)",
            "auth_switch_session_context(text, character varying, uuid)",
        )] if role=="frc_ai_auth" else []
        self.calls=[]
    def execute(self,q):
        self.calls.append(q)
        if "current_database()" in q:return Result(self.identity)
        if "pg_stat_ssl" in q:return Result(self.tls)
        if "FROM pg_roles" in q:return Result(self.flags)
        if "has_column_privilege" in q:return Result(self.grants)
        if "has_function_privilege" in q:return Result(self.auth_functions)
        if "JOIN pg_namespace" in q:return Result(self.rls)
        raise AssertionError("unknown SQL")

def test_three_roles_probed_readonly():
    env=safe_env()
    env["FR_FINANCE_DB_PREFLIGHT_CONFIRM"]="READ_ONLY_OCI"
    checked=[]
    class Context:
        def __init__(self,db):self.db=db
        def __enter__(self):return self.db
        def __exit__(self,*_):return False
    def connect(dsn,**kwargs):
        assert kwargs["connect_timeout"]==5
        assert "default_transaction_read_only=on" in kwargs["options"]
        role=next(role for role in ROLES if "://"+role+":" in dsn)
        db=Fake(role)
        checked.append(db)
        return Context(db)
    assert audit_production_db(env,connect)==ROLES
    assert len(checked)==3
    assert all(len(c.calls)==6 for c in checked)
    assert all(all(q.startswith("SELECT ") for q in c.calls) for c in checked)

def test_default_closed():
    with pytest.raises(DbPreflightBlocked):
        audit_production_db(safe_env(),lambda *args,**kwargs:None)

@pytest.mark.parametrize("role",ROLES)
@pytest.mark.parametrize("change,value",[
    ("identity",("frfinance_prod","frc_ai_app","frc_ai_app",170000,"on")),
    ("tls",(False,)),
    ("flags",(True,False,True,False,False,False)),
    ("rls",[(n,True,False) for n in TABLES]),
    ("rls",[(n,True,True) for n in TABLES if n!="users"]),
    ("grants",(True,True,True,True,True,True)),
])
def test_unsafe_catalog_fails(role,change,value):
    db=Fake(role)
    setattr(db,change,value)
    with pytest.raises(DbPreflightBlocked):
        inspect_role(db,role,"frfinance_prod")

@pytest.mark.parametrize("role",ROLES)
def test_wrong_db_and_role_fail(role):
    db=Fake(role)
    with pytest.raises(DbPreflightBlocked):
        inspect_role(db,role,"another_prod")


@pytest.mark.parametrize("role",ROLES)
def test_exact_column_grants_pass(role):
    inspect_role(Fake(role),role,"frfinance_prod")

@pytest.mark.parametrize("role",ROLES)
@pytest.mark.parametrize("index,column",[(1,"SELECT"),(2,"unexpected"),(3,"id"),
                                          (4,"id"),(5,"id")])
def test_extra_effective_grant_rejected(role,index,column):
    db=Fake(role)
    row=list(db.grants[2])
    row[index]=row[index]+[column]
    db.grants[2]=tuple(row)
    with pytest.raises(DbPreflightBlocked,match="ROLE_GRANTS_MISMATCH"):
        inspect_role(db,role,"frfinance_prod")

@pytest.mark.parametrize("role,table,index",[
    ("frc_ai_app","users",2),("frc_ai_auth","sessions",2),
    ("frc_ai_verifier","credentials",2),("frc_ai_verifier","auth_login_proofs",3),
])
def test_missing_required_column_rejected(role,table,index):
    db=Fake(role)
    i=next(i for i,r in enumerate(db.grants) if r[0]==table)
    row=list(db.grants[i])
    row[index]=row[index][1:]
    db.grants[i]=tuple(row)
    with pytest.raises(DbPreflightBlocked,match="ROLE_GRANTS_MISMATCH"):
        inspect_role(db,role,"frfinance_prod")

@pytest.mark.parametrize("role",ROLES)
def test_credentials_rls_still_mandatory(role):
    db=Fake(role)
    db.rls=[(n,n!="credentials",n!="credentials") for n in TABLES]
    with pytest.raises(DbPreflightBlocked,match="FORCE_RLS_MISSING"):
        inspect_role(db,role,"frfinance_prod")

@pytest.mark.parametrize("role",ROLES)
def test_unexpected_auth_function_rejected(role):
    db=Fake(role)
    db.auth_functions.append(("auth_unexpected(text)",))
    with pytest.raises(DbPreflightBlocked,match="ROLE_GRANTS_MISMATCH"):
        inspect_role(db,role,"frfinance_prod")

def test_missing_auth_function_rejected():
    db=Fake("frc_ai_auth")
    db.auth_functions.pop()
    with pytest.raises(DbPreflightBlocked,match="ROLE_GRANTS_MISMATCH"):
        inspect_role(db,"frc_ai_auth","frfinance_prod")

def test_session_identity_mismatch_rejected():
    db=Fake("frc_ai_auth")
    db.identity=("frfinance_prod","frc_ai_auth","frc_ai_owner",180006,"on")
    with pytest.raises(DbPreflightBlocked,match="PG_IDENTITY_TLS_OR_PRIVILEGE_UNSAFE"):
        inspect_role(db,"frc_ai_auth","frfinance_prod")
