"""M42320 cross-flow tests against existing PG18 disposable candidate executors."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
import os
from uuid import uuid4
from hashlib import sha256
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.m42290_admin_recovery_candidate import AdminReset
from app.m42310_admin_replacement_candidate import AdminReplacement
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42290_admin_recovery_disposable import admin,command,signatures,snapshot
from m42300_admin_enrollment_disposable import limited,count
from m42310_admin_replacement_disposable import connect as prior_connect,request,sign,submit,state
from m42240_master_approval_disposable import public


def gate():
    if os.environ.get("CI_M42320_DISPOSABLE")!="1":
        raise RuntimeError("M42320_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def dispatch(c,phase,proofs,password,*,encoded=None,conn=None):
    """Typed CI boundary; delegates only to budgeted public fixture wrappers."""
    gate()
    if type(c) is AdminReset and type(encoded) is str:
        return limited(c,phase,proofs,encoded,password,conn)
    if type(c) is AdminReplacement and encoded is None:
        return submit(c,phase,proofs,password,conn)
    raise RecoveryDenied("M42320_COMMAND")


def reset_call(admin,req,phase,conn=None):
    c,e,p=req
    return dispatch(c,phase,signatures(admin,c,phase),p,encoded=e,conn=conn)


def replace_call(admin,req,phase,conn=None):
    c,k=req
    return dispatch(c,phase,sign(admin,c,k,phase),"synthetic-existing-admin-password",conn=conn)


def challenges(actor):
    with connect() as conn:
        return tuple(conn.execute("SELECT consumed FROM m42240."+table+" WHERE actor=%s ORDER BY id",(actor,)).fetchall()
                     for table in ("admin_reset_challenge","admin_replace_challenge"))


def completed(actor):
    with connect() as conn:
        return tuple(conn.execute("SELECT count(*) FROM m42240."+events+" e JOIN m42240."+table+" q ON q.id=e.challenge WHERE q.actor=%s AND e.phase='EXECUTE'",(actor,)).fetchone()[0]
          for events,table in (("admin_reset_audit","admin_reset_challenge"),("admin_replace_event","admin_replace_challenge")))


def issue_pair(admin,operation="ROTATE",cross=False):
    a=command(admin);b=request(admin,operation)
    if cross:
        with connect() as conn:
            conn.execute("UPDATE m42240.admin_role_grant SET role='TENANT_ADMIN' WHERE id=%s",(admin[6],))
        b=(replace(b[0],tenant=admin[4],grant=admin[6]),b[1])
    assert reset_call(admin,a,"ISSUE")=="ISSUE_ADMIN_RESET_SYNTHETIC_ONLY"
    assert replace_call(admin,b,"ISSUE")=="ISSUE_ADMIN_REPLACEMENT_SYNTHETIC_ONLY"
    assert challenges(admin[0])==([(False,)],[(False,)])
    return a,b


def assert_result(admin,a,b,winner,before):
    after=state(admin)
    assert after[0][1][0]==1
    assert after[0][2]==before[0][2]
    assert all(revoked==(actor==admin[0]) for actor,_,revoked in after[0][3])
    assert challenges(admin[0])==([(True,)],[(True,)])
    assert completed(admin[0])==((1,0) if winner=="reset" else (0,1))
    if winner=="reset":
        assert after[0][0][0]==a[1] and after[0][1][1]==a[0].new_recovery
        assert after[1]==before[1]
    else:
        assert after[0][0]==before[0][0] and after[0][1][1]==before[0][1][1]
        assert after[1]==b[0].new_key


@pytest.mark.parametrize("winner",["reset","replace"])
@pytest.mark.parametrize("operation",["ROTATE","RECOVER"])
@pytest.mark.parametrize("cross",[False,True])
def test_bidirectional_invalidation(admin,winner,operation,cross):
    a,b=issue_pair(admin,operation,cross);before=state(admin)
    if winner=="reset":
        reset_call(admin,a,"EXECUTE")
        with pytest.raises(RecoveryDenied):
            replace_call(admin,b,"EXECUTE")
    else:
        replace_call(admin,b,"EXECUTE")
        with pytest.raises(RecoveryDenied):
            reset_call(admin,a,"EXECUTE")
    assert_result(admin,a,b,winner,before)


@pytest.mark.parametrize("operation",["ROTATE","RECOVER"])
@pytest.mark.parametrize("cross",[False,True])
def test_cross_flow_race(admin,operation,cross):
    a,b=issue_pair(admin,operation,cross);before=state(admin)
    barrier=Barrier(2,timeout=10)
    def attempt(which):
        barrier.wait()
        try:
            if which=="reset":
                reset_call(admin,a,"EXECUTE")
            else:
                replace_call(admin,b,"EXECUTE")
            return which
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(attempt,("reset","replace")))
    assert result.count("DENIED")==1
    winner=next(x for x in result if x!="DENIED")
    assert_result(admin,a,b,winner,before)
    assert 3<=count(a[0])<=4


@pytest.mark.parametrize("which",["reset","replace"])
def test_atomic_cross_invalidation_rollback(admin,which):
    a,b=issue_pair(admin);before=state(admin)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                if which=="reset":
                    reset_call(admin,a,"EXECUTE",conn)
                else:
                    replace_call(admin,b,"EXECUTE",conn)
                raise RuntimeError("synthetic_rollback")
    assert state(admin)==before
    assert challenges(admin[0])==([(False,)],[(False,)])
    assert completed(admin[0])==(0,0) and count(a[0])==3
    if which=="reset":
        replace_call(admin,b,"EXECUTE")
    else:
        reset_call(admin,a,"EXECUTE")
    assert_result(admin,a,b,"replace" if which=="reset" else "reset",before)


@pytest.mark.parametrize("kind",["wrong_type","replacement_with_hash","reset_without_hash"])
def test_typed_boundary(admin,kind):
    a=command(admin);b=request(admin);before=state(admin)
    c,encoded={"wrong_type":(object(),None),"replacement_with_hash":(b[0],a[1]),"reset_without_hash":(a[0],None)}[kind]
    with pytest.raises(RecoveryDenied,match="M42320_COMMAND"):
        dispatch(c,"ISSUE",(),"synthetic-password",encoded=encoded)
    assert state(admin)==before and count(a[0])==0


@pytest.mark.parametrize("table",["admin_reset_challenge","admin_replace_challenge","admin_reset_audit","admin_replace_event","admin_recovery_budget"])
@pytest.mark.parametrize("role",["m40680_auth","m40650_app"])
def test_unprivileged_sql_roles_cannot_mutate(table,role):
    with connect() as conn:
        for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
            assert conn.execute("SELECT has_table_privilege(%s,%s,%s)",(role,"m42240."+table,privilege)).fetchone()==(False,)


def test_other_identity_challenge_unchanged(admin):
    a,b=issue_pair(admin)
    other=admin[2];tenant=admin[4];grant=admin[7];reviewer=admin[1]
    with connect() as conn:
        with conn.transaction():
            # Synthetic pending challenge for a distinct identity; no real role change.
            key=Ed25519PrivateKey.generate()
            conn.execute("INSERT INTO m42240.admin_replace_challenge VALUES(%s,%s,%s,%s,%s,0,0,%s,'ROTATE',%s,%s,false)",
                        (uuid4(),other,tenant,grant,reviewer,b[0].expires,public(key),b[0].new_key))
    reset_call(admin,a,"EXECUTE")
    assert challenges(other)==([],[(False,)])


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42320_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42320_DISPOSABLE_ONLY"):
        connect()
