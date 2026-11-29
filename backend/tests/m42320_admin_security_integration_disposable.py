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
from m42300_admin_enrollment_disposable import limited,count,unenrolled,enrollment_call,enrollment_state
from m42310_admin_replacement_disposable import connect as prior_connect,request,sign,submit,state
from m42240_master_approval_disposable import public,sample,submit as master_approve,state as approval_state,ApprovalDenied
from m42260_authenticator_lifecycle_disposable import enrolled,challenge as master_challenge,execute as master_replace,snapshot as master_replace_state,LifecycleProofDenied
from m42270_password_recovery_disposable import proposed as master_reset_request,reset as master_reset,snapshot as master_reset_state
from m42280_recovery_issuance_disposable import enrollment as master_enrollment,enroll as master_enroll,enrollment_state as master_enrollment_state,issuance as master_issuance,issue as master_issue,issued as master_issued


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


# M42330: ownership across the existing Admin credential lifecycle.
@pytest.mark.parametrize("flow", ["reset","rotate","recover"])
@pytest.mark.parametrize("alias", ["new_primary","new_recovery","new_history","reviewer","current"])
def test_m42330_foreign_key_ownership(admin,flow,alias):
    req=command(admin) if flow=="reset" else request(admin,"ROTATE" if flow=="rotate" else "RECOVER")
    c=req[0]; other=admin[2]
    key=c.new_recovery if flow=="reset" else c.new_key
    with connect() as conn:
        if alias=="new_recovery":
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(other,key))
        elif alias=="new_history":
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(other,sha256(key).hexdigest()))
        else:
            value={"new_primary":key,"reviewer":public(admin[-1][3]),"current":public(admin[-1][0])}[alias]
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(value,other))
    before=state(admin)
    with pytest.raises(RecoveryDenied,match="M42330_KEY_OWNERSHIP"):
        (reset_call if flow=="reset" else replace_call)(admin,req,"ISSUE")
    assert state(admin)==before and challenges(c.actor)==([],[])
    assert count(c)==1


@pytest.mark.parametrize("alias", ["primary","recovery","history","reviewer"])
def test_m42330_enrollment_alias(admin,unenrolled,alias):
    c,keys,_,_=unenrolled
    with connect() as conn:
        if alias=="history":
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(admin[2],sha256(c.recovery).hexdigest()))
        elif alias=="recovery":
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(admin[2],c.recovery))
        else:
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",
                         (c.recovery if alias=="primary" else public(keys[2]),admin[2]))
    with pytest.raises(RecoveryDenied,match="M42330_KEY_OWNERSHIP"):
        enrollment_call(unenrolled)
    assert enrollment_state(c)==(None,False,0)


@pytest.mark.parametrize("flow", ["reset","rotate","recover"])
def test_m42330_recheck_after_issue(admin,flow):
    req=command(admin) if flow=="reset" else request(admin,"ROTATE" if flow=="rotate" else "RECOVER")
    call=reset_call if flow=="reset" else replace_call
    call(admin,req,"ISSUE")
    c=req[0]; key=c.new_recovery if flow=="reset" else c.new_key
    with connect() as conn:
        conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(admin[2],sha256(key).hexdigest()))
    before=state(admin)
    with pytest.raises(RecoveryDenied,match="M42330_KEY_OWNERSHIP"):
        call(admin,req,"EXECUTE")
    assert state(admin)==before and completed(c.actor)==(0,0)


@pytest.mark.parametrize("operation", ["ROTATE","RECOVER"])
def test_m42330_concurrent_cross_identity_claim(admin,unenrolled,operation):
    c,keys,_,_=unenrolled
    req=request(admin,operation,new=keys[1])
    replace_call(admin,req,"ISSUE")
    barrier=Barrier(2,timeout=10)
    def attempt(which):
        barrier.wait()
        try:
            if which=="enroll":
                enrollment_call(unenrolled)
            else:
                replace_call(admin,req,"EXECUTE")
            return which
        except RecoveryDenied as exc:
            assert str(exc)=="M42330_KEY_OWNERSHIP"
            return "DENIED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,("enroll","replace")))
    assert results.count("DENIED")==1
    winner=c.actor if "enroll" in results else admin[0]
    with connect() as conn:
        assert conn.execute("SELECT actor FROM m42240.authenticator_history WHERE key_digest=%s",
                            (sha256(c.recovery).hexdigest(),)).fetchall()==[(winner,)]
    assert completed(admin[0])==(0,1 if winner==admin[0] else 0)
    assert enrollment_state(c)[2]==int(winner==c.actor)


def test_m42330_rollback_releases_claim(admin,unenrolled):
    c,keys,_,_=unenrolled
    req=request(admin,new=keys[1])
    replace_call(admin,req,"ISSUE")
    before=state(admin)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback_claim"):
            with conn.transaction():
                replace_call(admin,req,"EXECUTE",conn)
                raise RuntimeError("rollback_claim")
    assert state(admin)==before and count(req[0])==2
    assert enrollment_call(unenrolled)=="ADMIN_RECOVERY_ENROLLED_SYNTHETIC_ONLY"
    with pytest.raises(RecoveryDenied,match="M42330_KEY_OWNERSHIP"):
        replace_call(admin,req,"EXECUTE")
    assert completed(admin[0])==(0,0)


# M42340: the same ownership protocol covers Master and Admin.
@pytest.mark.parametrize("source",["primary","recovery","history"])
@pytest.mark.parametrize("who",["master","reviewer"])
def test_m42340_approval_alias(sample,admin,source,who):
    c=sample[0]; key=public(sample[1 if who=="master" else 2])
    with connect() as conn:
        if source=="primary":
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(key,admin[2]))
        elif source=="recovery":
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(admin[2],key))
        else:
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(admin[2],sha256(key).hexdigest()))
    before=approval_state(c)
    with pytest.raises(ApprovalDenied,match="KEY_OWNERSHIP"):
        master_approve(sample)
    assert approval_state(c)==before


@pytest.mark.parametrize("flow",["enroll","rotate","reset","issue"])
@pytest.mark.parametrize("source",["primary","history"])
def test_m42340_master_new_key_alias(sample,admin,flow,source,request):
    if flow!="enroll": enrolled=request.getfixturevalue("enrolled")
    if flow=="enroll":
        c,args,_=master_enrollment(sample)
        key=c.recovery
        before=master_enrollment_state(c)
    elif flow=="rotate":
        c,k=master_challenge(enrolled)
        key=c.new_key
        before=master_replace_state(c)
    elif flow=="reset":
        c,sigs,p=master_reset_request(enrolled)
        key=c.new_recovery
        before=master_reset_state(c)
    else:
        c,args,_=master_issuance(enrolled)
        key=c.new_recovery
        before=master_issued(c)
    with connect() as conn:
        if source=="primary":
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(key,admin[2]))
        else:
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(admin[2],sha256(key).hexdigest()))
    with pytest.raises((RecoveryDenied,LifecycleProofDenied),match="KEY_OWNERSHIP"):
        if flow=="enroll":
            with connect() as conn: master_enroll(conn,c,**args)
        elif flow=="rotate":
            master_replace(enrolled,c,k)
        elif flow=="reset":
            master_reset(c,sigs,p)
        else:
            with connect() as conn: master_issue(conn,c,**args)
    assert {"enroll":master_enrollment_state,"rotate":master_replace_state,
            "reset":master_reset_state,"issue":master_issued}[flow](c)==before


@pytest.mark.parametrize("operation",["ROTATE","RECOVER"])
def test_m42340_master_admin_concurrent_claim(sample,admin,operation):
    c,args,key=master_enrollment(sample)
    req=request(admin,operation,new=key)
    replace_call(admin,req,"ISSUE")
    barrier=Barrier(2,timeout=10)
    def attempt(which):
        barrier.wait()
        try:
            if which=="master":
                with connect() as conn: master_enroll(conn,c,**args)
            else:
                replace_call(admin,req,"EXECUTE")
            return which
        except RecoveryDenied as exc:
            assert str(exc)=="M42330_KEY_OWNERSHIP"
            return "DENIED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,("master","admin")))
    assert results.count("DENIED")==1
    owner=c.actor if "master" in results else admin[0]
    with connect() as conn:
        assert conn.execute("SELECT actor FROM m42240.authenticator_history WHERE key_digest=%s",
                            (sha256(c.recovery).hexdigest(),)).fetchall()==[(owner,)]
    assert master_enrollment_state(c)[2]==int(owner==c.actor)
    assert completed(admin[0])==(0,int(owner==admin[0]))


def test_m42340_master_rotation_invalidates_reset(enrolled):
    reset_cmd,sigs,password=master_reset_request(enrolled)
    c,key=master_challenge(enrolled)
    assert master_replace(enrolled,c,key)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"
    assert master_reset_state(reset_cmd)[2] is True
    with pytest.raises(RecoveryDenied):
        master_reset(reset_cmd,sigs,password)


def test_m42340_master_rotation_rollback_preserves_reset(enrolled):
    reset_cmd,_,_=master_reset_request(enrolled)
    c,key=master_challenge(enrolled)
    before=master_reset_state(reset_cmd)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback_m42340"):
            with conn.transaction():
                master_replace(enrolled,c,key,conn=conn)
                raise RuntimeError("rollback_m42340")
    assert master_reset_state(reset_cmd)==before
    assert master_replace(enrolled,c,key)=="AUTHENTICATOR_REPLACED_SYNTHETIC_ONLY"
    assert master_reset_state(reset_cmd)[2] is True


@pytest.mark.parametrize("flow",["approval","rotation","reset"])
def test_m42340_unverified_reviewer(sample,enrolled,flow):
    if flow=="approval":
        reviewer=sample[0].reviewer
    elif flow=="rotation":
        c,key=master_challenge(enrolled);reviewer=c.reviewer
    else:
        c,sigs,p=master_reset_request(enrolled);reviewer=c.reviewer
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET email_verified=false WHERE id=%s",(reviewer,))
    with pytest.raises((ApprovalDenied,LifecycleProofDenied,RecoveryDenied)):
        if flow=="approval": master_approve(sample)
        elif flow=="rotation": master_replace(enrolled,c,key)
        else: master_reset(c,sigs,p)
