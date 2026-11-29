"""Existing M40700 disposable PG18 only. Synthetic grant and identity records.
No production schema, route, login creation, role changes or money operation.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from uuid import uuid4
from argon2.exceptions import InvalidHashError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app.m42290_admin_recovery_candidate import AdminReset,PURPOSES,message,verify
from app.m42270_password_recovery_candidate import RecoveryDenied,hash_digest
from m42280_recovery_issuance_disposable import connect as prior_connect
from m42260_authenticator_lifecycle_disposable import attest as prior_attest
from m42270_password_recovery_disposable import matches
from m42240_master_approval_disposable import HASHER,public
from m42230_invitation_transaction_disposable import db_now

DDL="""
CREATE TABLE m42240.admin_role_grant(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 tenant uuid NOT NULL REFERENCES m42240.tenant, role text NOT NULL,
 revision bigint NOT NULL CHECK(revision>=0),
 active_from bigint NOT NULL, active_until bigint NOT NULL,
 revoked boolean NOT NULL DEFAULT false, CHECK(active_from<active_until),
 UNIQUE(actor,tenant,role)
);
CREATE TABLE m42240.admin_reset_challenge(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 tenant uuid NOT NULL REFERENCES m42240.tenant,
 grant_id uuid NOT NULL REFERENCES m42240.admin_role_grant,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 grant_version bigint NOT NULL, generation bigint NOT NULL,
 expires bigint NOT NULL, new_hash text NOT NULL,
 new_recovery bytea NOT NULL CHECK(octet_length(new_recovery)=32),
 consumed boolean NOT NULL DEFAULT false
);
CREATE TABLE m42240.admin_reset_audit(
 challenge uuid NOT NULL REFERENCES m42240.admin_reset_challenge,
 phase text NOT NULL CHECK(phase IN ('ISSUE','EXECUTE')),
 digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(challenge,phase)
);
REVOKE ALL ON m42240.admin_role_grant,m42240.admin_reset_challenge,m42240.admin_reset_audit
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42290_rows BEFORE UPDATE OR DELETE ON m42240.admin_reset_audit
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42290_truncate BEFORE TRUNCATE ON m42240.admin_reset_audit
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42290_DISPOSABLE")!="1":
        raise RuntimeError("M42290_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def context(conn,c):
    gate()
    prior_attest(conn)
    message(c,"ISSUE","POSSESSION")
    rows=conn.execute("""SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s) ORDER BY id FOR UPDATE""",
      (c.actor,c.reviewer)).fetchall()
    by_id={r[0]:r for r in rows}
    a,v=by_id.get(c.actor),by_id.get(c.reviewer)
    # A globally scoped password cannot be reset through a lower-assurance
    # Admin flow when the identity also has Master access.
    if not a or not v or not (a[1] and not a[2] and a[4] and v[1] and v[3] and v[4]):
        raise RecoveryDenied("M42290_IDENTITY")
    grant=conn.execute("""SELECT actor,tenant,role,revision,active_from,active_until,revoked
      FROM m42240.admin_role_grant WHERE id=%s FOR UPDATE""",(c.grant,)).fetchone()
    tenant=conn.execute("SELECT active FROM m42240.tenant WHERE id=%s FOR UPDATE",(c.tenant,)).fetchone()
    state=conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s FOR UPDATE",
                       (c.actor,)).fetchone()
    now=db_now(conn)
    if (not grant or grant[:4]!=(c.actor,c.tenant,"TENANT_ADMIN",c.grant_version)
            or grant[6] or not grant[4]<=now<grant[5] or c.expires>grant[5]
            or tenant!=(True,) or not state or state[0]!=c.generation):
        raise RecoveryDenied("M42290_SCOPE")
    return a,v,state,now


def check_password(a,encoded,password,c):
    if (type(password) is not str or not 16<=len(password)<=256
            or type(encoded) is not str or len(encoded)>256
            or hash_digest(encoded)!=c.password_digest
            or type(a[5]) is not str or not a[5].startswith("$argon2id$")):
        raise RecoveryDenied("M42290_PASSWORD")
    # Exact laboratory parameters prevent untrusted encoded KDF cost expansion.
    try:
        if HASHER.check_needs_rehash(encoded) or HASHER.check_needs_rehash(a[5]):
            raise RecoveryDenied("M42290_HASH_POLICY")
    except (InvalidHashError,ValueError):
        raise RecoveryDenied("M42290_HASH_POLICY") from None
    if not matches(encoded,password) or matches(a[5],password):
        raise RecoveryDenied("M42290_PASSWORD")


def audit(conn,c,phase):
    conn.execute("INSERT INTO m42240.admin_reset_audit(challenge,phase,digest) VALUES(%s,%s,%s)",
                 (c.challenge,phase,sha256(message(c,phase,"POSSESSION")).hexdigest()))


def transition(conn,c,phase,signatures,encoded,password):
    gate()
    if phase not in ("ISSUE","EXECUTE"):
        raise RecoveryDenied("M42290_PHASE")
    with conn.transaction():
        a,v,state,now=context(conn,c)
        verify(c,phase,(a[6],state[1],c.new_recovery,v[6]),signatures,now)
        check_password(a,encoded,password,c)
        digest=sha256(c.new_recovery).hexdigest()
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s AND key_digest=%s",
                        (c.actor,digest)).fetchone():
            raise RecoveryDenied("M42290_RETIRED_KEY")
        if phase=="ISSUE":
            if conn.execute("SELECT 1 FROM m42240.admin_reset_challenge WHERE id=%s OR (actor=%s AND NOT consumed AND expires>%s)",
                            (c.challenge,c.actor,now)).fetchone():
                raise RecoveryDenied("M42290_OUTSTANDING_OR_REPLAY")
            conn.execute("UPDATE m42240.admin_reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed AND expires<=%s",
                         (c.actor,now))
            conn.execute("INSERT INTO m42240.admin_reset_challenge VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false)",
                         (c.challenge,c.actor,c.tenant,c.grant,c.reviewer,c.grant_version,c.generation,c.expires,encoded,c.new_recovery))
        else:
            q=conn.execute("""SELECT actor,tenant,grant_id,reviewer,grant_version,generation,expires,new_hash,new_recovery
                FROM m42240.admin_reset_challenge WHERE id=%s AND NOT consumed FOR UPDATE""",(c.challenge,)).fetchone()
            if q!=(c.actor,c.tenant,c.grant,c.reviewer,c.grant_version,c.generation,c.expires,encoded,c.new_recovery):
                raise RecoveryDenied("M42290_CHALLENGE")
            conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",(encoded,c.actor))
            conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1,recovery_key=%s WHERE actor=%s",(c.new_recovery,c.actor))
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,digest))
            # Global identity: revoke all its sessions, not only the requesting tenant.
            conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(c.actor,))
            conn.execute("UPDATE m42240.admin_reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
            conn.execute("UPDATE m42240.reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
            conn.execute("UPDATE m42240.authenticator_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
        audit(conn,c,phase)
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42290_EXPIRED")
    return phase+"_ADMIN_RESET_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


@pytest.fixture
def admin():
    actor,reviewer,other,t1,t2,g1,g2,g3=(uuid4() for _ in range(8))
    keys=tuple(Ed25519PrivateKey.generate() for _ in range(4))
    old="synthetic-existing-admin-password"
    with connect() as conn:
        now=db_now(conn)
        with conn.transaction():
            for who,key,eligible in ((actor,keys[0],False),(reviewer,keys[3],True),(other,Ed25519PrivateKey.generate(),False)):
                conn.execute("INSERT INTO m42240.identity VALUES(%s,true,false,%s,true,%s,%s)",
                             (who,eligible,HASHER.hash(old),public(key)))
            for tenant in (t1,t2):
                conn.execute("INSERT INTO m42240.tenant VALUES(%s,true)",(tenant,))
            for gid,who,tenant,role in ((g1,actor,t1,"TENANT_ADMIN"),(g2,actor,t2,"TENANT_MEMBER"),(g3,other,t2,"TENANT_ADMIN")):
                conn.execute("INSERT INTO m42240.admin_role_grant VALUES(%s,%s,%s,%s,0,%s,%s,false)",
                             (gid,who,tenant,role,now-1,now+300))
            for who,role in ((actor,"TENANT_ADMIN"),(actor,"TENANT_MEMBER"),(other,"TENANT_ADMIN")):
                conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,%s,%s,false)",
                             (uuid4(),who,"a"*64,role,now+300))
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(actor,public(keys[1])))
            for key in keys[:2]:
                conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(actor,sha256(public(key)).hexdigest()))
    return actor,reviewer,other,t1,t2,g1,g2,g3,keys


def command(admin):
    actor,reviewer,_,tenant,_,grant,_,_,keys=admin
    password="synthetic-new-admin-password"
    encoded=HASHER.hash(password)
    with connect() as conn:
        c=AdminReset(actor,tenant,grant,reviewer,uuid4(),0,0,db_now(conn)+90,hash_digest(encoded),public(keys[2]))
    return c,encoded,password


def signatures(admin,c,phase):
    return tuple(k.sign(message(c,phase,p)) for k,p in zip(admin[-1],PURPOSES))


def run(admin,req,phase,sigs=None,conn=None):
    c,encoded,password=req
    sigs=signatures(admin,c,phase) if sigs is None else sigs
    if conn is not None:
        return transition(conn,c,phase,sigs,encoded,password)
    with connect() as fresh:
        return transition(fresh,c,phase,sigs,encoded,password)


def snapshot(admin):
    a,_,other,*_=admin
    with connect() as conn:
        return (
            conn.execute("SELECT password_hash,master FROM m42240.identity WHERE id=%s",(a,)).fetchone(),
            conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s",(a,)).fetchone(),
            conn.execute("SELECT id,actor,tenant,role,revision,revoked FROM m42240.admin_role_grant WHERE actor IN (%s,%s) ORDER BY id",(a,other)).fetchall(),
            conn.execute("SELECT actor,role,revoked FROM m42240.session WHERE actor IN (%s,%s) ORDER BY id",(a,other)).fetchall(),
            conn.execute("SELECT count(*) FROM m42240.admin_reset_challenge WHERE actor=%s",(a,)).fetchone()[0],
            conn.execute("SELECT count(*) FROM m42240.admin_reset_audit x JOIN m42240.admin_reset_challenge q ON q.id=x.challenge WHERE q.actor=%s",(a,)).fetchone()[0])


def test_global_identity_no_new_role(admin):
    req=command(admin);c,_,password=req
    before=snapshot(admin)
    assert run(admin,req,"ISSUE")=="ISSUE_ADMIN_RESET_SYNTHETIC_ONLY"
    assert run(admin,req,"EXECUTE")=="EXECUTE_ADMIN_RESET_SYNTHETIC_ONLY"
    after=snapshot(admin)
    assert matches(after[0][0],password) and not after[0][1]
    assert after[1]==(1,c.new_recovery) and after[2]==before[2]
    assert all(revoked==(actor==c.actor) for actor,_,revoked in after[3])
    assert after[4:]==(1,2)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE")


@pytest.mark.parametrize("kind",["other_tenant","member_grant","foreign_grant","unknown_grant","revision","master_identity"])
def test_scope_even_with_valid_signatures(admin,kind):
    c,e,p=command(admin)
    changes={"other_tenant":dict(tenant=admin[4]),"member_grant":dict(tenant=admin[4],grant=admin[6]),
             "foreign_grant":dict(tenant=admin[4],grant=admin[7]),"unknown_grant":dict(grant=uuid4()),"revision":dict(grant_version=1)}
    if kind=="master_identity":
        with connect() as conn:
            conn.execute("UPDATE m42240.identity SET master=true WHERE id=%s",(c.actor,))
    else:
        c=replace(c,**changes[kind])
    before=snapshot(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,(c,e,p),"ISSUE")
    assert snapshot(admin)==before


@pytest.mark.parametrize("phase",["ISSUE","EXECUTE"])
@pytest.mark.parametrize("index",range(4))
def test_each_proof(admin,phase,index):
    req=command(admin)
    if phase=="EXECUTE":
        run(admin,req,"ISSUE")
    before=snapshot(admin)
    sigs=list(signatures(admin,req[0],phase));sigs[index]=b"\0"*64
    with pytest.raises(RecoveryDenied):
        run(admin,req,phase,tuple(sigs))
    assert snapshot(admin)==before


@pytest.mark.parametrize("kind",["grant_revoked","grant_revision","tenant_inactive","identity_inactive","reviewer_revoked","grant_expired"])
def test_recheck_after_issue(admin,kind):
    req=command(admin);c=req[0]
    run(admin,req,"ISSUE")
    actions={
        "grant_revoked":("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",c.grant),
        "grant_revision":("UPDATE m42240.admin_role_grant SET revision=1 WHERE id=%s",c.grant),
        "tenant_inactive":("UPDATE m42240.tenant SET active=false WHERE id=%s",c.tenant),
        "identity_inactive":("UPDATE m42240.identity SET active=false WHERE id=%s",c.actor),
        "reviewer_revoked":("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",c.reviewer),
        "grant_expired":("UPDATE m42240.admin_role_grant SET active_from=0,active_until=1 WHERE id=%s",c.grant)}
    with connect() as conn:
        sql,arg=actions[kind];conn.execute(sql,(arg,))
    before=snapshot(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE")
    assert snapshot(admin)==before


def test_no_issue_or_cross_phase(admin):
    req=command(admin)
    before=snapshot(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,req,"EXECUTE")
    with pytest.raises(RecoveryDenied):
        run(admin,req,"ISSUE",signatures(admin,req[0],"EXECUTE"))
    assert snapshot(admin)==before


def test_concurrent_execute(admin):
    req=command(admin)
    run(admin,req,"ISSUE")
    def attempt(_):
        try:
            return run(admin,req,"EXECUTE")
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=5) as pool:
        results=list(pool.map(attempt,range(5)))
    assert results.count("EXECUTE_ADMIN_RESET_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==4
    assert snapshot(admin)[4:]==(1,2)


def test_concurrent_issue(admin):
    requests=[command(admin) for _ in range(4)]
    def attempt(req):
        try:
            return run(admin,req,"ISSUE")
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,requests))
    assert results.count("ISSUE_ADMIN_RESET_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==3


def test_rollback(admin):
    req=command(admin);run(admin,req,"ISSUE")
    before=snapshot(admin)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback_test"):
            with conn.transaction():
                run(admin,req,"EXECUTE",conn=conn)
                raise RuntimeError("rollback_test")
    assert snapshot(admin)==before
    assert run(admin,req,"EXECUTE")=="EXECUTE_ADMIN_RESET_SYNTHETIC_ONLY"


def test_wrong_password(admin):
    c,e,p=command(admin)
    with pytest.raises(RecoveryDenied):
        run(admin,(c,e,"wrong-synthetic-password"),"ISSUE")
    assert snapshot(admin)[4:]==(0,0)


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42290_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42290_DISPOSABLE_ONLY"):
        connect()
