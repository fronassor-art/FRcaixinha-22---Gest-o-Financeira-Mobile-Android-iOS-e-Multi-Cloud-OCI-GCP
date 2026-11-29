"""Initial credential enrollment in the existing M40700 disposable PG18.
M42360: authenticated synthetic challenge issuance, not an email delivery proof.
No real identity, session issuance, financial grant, license or activation.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import hmac
import os
import re
import secrets
from threading import Barrier
from uuid import uuid4

from argon2.exceptions import InvalidHashError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app.m42350_initial_credential_candidate import InitialCredential,PURPOSES,message,verify
from app.m42360_initial_token_candidate import TokenCommand,PURPOSES as TOKEN_PURPOSES,message as token_message,verify as verify_token
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42240_master_approval_disposable import HASHER,public,sample,submit
from m42270_password_recovery_disposable import matches
from m42320_admin_security_integration_disposable import connect as previous_connect,replace_call,completed
from m42290_admin_recovery_disposable import admin
from m42310_admin_replacement_disposable import request
from m42340_identity_key_ownership_disposable import check_key_ownership,lock_identities
from m42260_authenticator_lifecycle_disposable import attest
from m42230_invitation_transaction_disposable import db_now

DDL="""
CREATE TABLE m42240.initial_credential_challenge(
 id uuid PRIMARY KEY, request_id uuid NOT NULL REFERENCES m42240.request,
 token_digest text NOT NULL UNIQUE, expiry bigint NOT NULL, consumed boolean NOT NULL DEFAULT false,
 issuer_session uuid NOT NULL REFERENCES m42240.session,
 approval_hash text NOT NULL, recipient_digest text NOT NULL, document_digest text NOT NULL
);
CREATE UNIQUE INDEX m42360_one_open_token ON m42240.initial_credential_challenge(request_id) WHERE NOT consumed;
CREATE TABLE m42240.initial_token_event(
 challenge uuid NOT NULL REFERENCES m42240.initial_credential_challenge,
 operation text NOT NULL CHECK(operation IN ('ISSUE','REVOKE','EXPIRE')),
 actor uuid NOT NULL REFERENCES m42240.identity,
 digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(challenge,operation)
);
CREATE TABLE m42240.initial_token_budget(
 actor uuid NOT NULL REFERENCES m42240.identity,
 phase text NOT NULL CHECK(phase IN ('ISSUE','REDEEM')),
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),last_seen bigint NOT NULL,
 PRIMARY KEY(actor,phase)
);
REVOKE ALL ON m42240.initial_token_event,m42240.initial_token_budget
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42360_event_rows BEFORE UPDATE OR DELETE ON m42240.initial_token_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42360_event_truncate BEFORE TRUNCATE ON m42240.initial_token_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TABLE m42240.initial_credential_event(
 challenge uuid PRIMARY KEY REFERENCES m42240.initial_credential_challenge,
 request_id uuid NOT NULL UNIQUE REFERENCES m42240.request,
 actor uuid NOT NULL UNIQUE REFERENCES m42240.identity,
 master uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 digest text NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(actor<>master AND actor<>reviewer AND master<>reviewer)
);
REVOKE ALL ON m42240.initial_credential_challenge,m42240.initial_credential_event
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42350_event_rows BEFORE UPDATE OR DELETE ON m42240.initial_credential_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42350_event_truncate BEFORE TRUNCATE ON m42240.initial_credential_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42350_DISPOSABLE")!="1":
        raise RuntimeError("M42350_DISPOSABLE_ONLY")


def connect():
    gate()
    return previous_connect()


def digest(value):
    return sha256(value.encode("ascii")).hexdigest()



# Laboratory-only parameters, not a production rate-limit policy.
TOKEN_LIMIT, TOKEN_WINDOW = 4, 60


def charge_token_locked(conn,actor,phase,now):
    row=conn.execute("""SELECT window_start,attempts,last_seen FROM m42240.initial_token_budget
      WHERE actor=%s AND phase=%s FOR UPDATE""",(actor,phase)).fetchone()
    if row is None:
        conn.execute("INSERT INTO m42240.initial_token_budget VALUES(%s,%s,%s,1,%s)",(actor,phase,now,now))
    elif now<row[2] or (now<row[0]+TOKEN_WINDOW and row[1]>=TOKEN_LIMIT):
        raise RecoveryDenied("M42360_RATE_LIMIT")
    elif now>=row[0]+TOKEN_WINDOW:
        conn.execute("""UPDATE m42240.initial_token_budget SET window_start=%s,attempts=1,last_seen=%s
           WHERE actor=%s AND phase=%s""",(now,now,actor,phase))
    else:
        conn.execute("""UPDATE m42240.initial_token_budget SET attempts=attempts+1,last_seen=%s
           WHERE actor=%s AND phase=%s""",(now,actor,phase))


def token_context(conn,c,bearer):
    gate()
    attest(conn)
    token_message(c,TOKEN_PURPOSES[0])
    if type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer):
        raise RecoveryDenied("M42360_BEARER")
    lock_identities(conn,c.candidate,c.master,c.reviewer)
    rows=conn.execute("""SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s,%s)""",(c.candidate,c.master,c.reviewer)).fetchall()
    by_id={row[0]:row for row in rows}
    a,m,v=(by_id.get(x) for x in (c.candidate,c.master,c.reviewer))
    if (not a or not m or not v or a[1:7]!=(True,False,False,True,None,None)
            or not (m[1] and m[2] and m[4] and v[1] and v[3] and v[4])):
        raise RecoveryDenied("M42360_IDENTITY")
    row=conn.execute("""SELECT r.candidate,r.tenant,r.document,r.revision,r.expires,
       r.recipient_digest,r.previous_hash,d.digest,e.actor,e.reviewer,e.event_hash,s.bearer_digest,s.expiry
      FROM m42240.request r JOIN m42240.tenant t ON t.id=r.tenant AND t.active
      JOIN m42240.document d ON d.id=r.document AND d.published
      JOIN m42240.audit e ON e.request_id=r.id AND e.revision=r.revision
      JOIN m42240.session s ON s.id=%s AND s.actor=%s AND s.role='MASTER' AND NOT s.revoked
      WHERE r.id=%s AND r.state='APPROVED' FOR UPDATE OF r,t,d,e,s""",
      (c.session,c.master,c.request)).fetchone()
    now=db_now(conn)
    if (not row or row[:4]!=(c.candidate,c.tenant,c.document,c.revision)
            or row[5:11]!=(c.recipient_digest,c.approval_hash,c.document_digest,c.master,c.reviewer,c.approval_hash)
            or not now<c.expires<=min(now+120,row[4],row[12])
            or not hmac.compare_digest(row[11],digest(bearer))):
        raise RecoveryDenied("M42360_CONTEXT")
    return m[6],v[6],now


def token_transition(conn,c,*,bearer,signatures):
    """Internal CI executor. Public wrapper owns commit before returning token."""
    gate()
    attest(conn)
    with conn.transaction():
        m,v,now=token_context(conn,c,bearer)
        verify_token(c,(m,v),signatures,now)
        check_key_ownership(conn,((m,c.master),(v,c.reviewer)),(),RecoveryDenied)
        event_digest=sha256(token_message(c,TOKEN_PURPOSES[0])).hexdigest()
        if c.operation=="ISSUE":
            for table in ("authenticator_state","authenticator_history","session","admin_role_grant","initial_credential_event"):
                if conn.execute("SELECT 1 FROM m42240."+table+" WHERE actor=%s",(c.candidate,)).fetchone():
                    raise RecoveryDenied("M42360_EXISTING")
            if conn.execute("SELECT 1 FROM m42240.initial_credential_challenge WHERE id=%s",(c.challenge,)).fetchone():
                raise RecoveryDenied("M42360_REPLAY")
            opened=conn.execute("""SELECT id,expiry FROM m42240.initial_credential_challenge
              WHERE request_id=%s AND NOT consumed FOR UPDATE""",(c.request,)).fetchone()
            if opened:
                if opened[1]>now:
                    raise RecoveryDenied("M42360_OUTSTANDING")
                conn.execute("UPDATE m42240.initial_credential_challenge SET consumed=true WHERE id=%s",(opened[0],))
                conn.execute("INSERT INTO m42240.initial_token_event(challenge,operation,actor,digest) VALUES(%s,'EXPIRE',%s,%s)",
                             (opened[0],c.master,event_digest))
            charge_token_locked(conn,c.candidate,"ISSUE",now)
            token=secrets.token_hex(32)
            conn.execute("""INSERT INTO m42240.initial_credential_challenge
              (id,request_id,token_digest,expiry,issuer_session,approval_hash,recipient_digest,document_digest)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
              (c.challenge,c.request,digest(token),c.expires,c.session,c.approval_hash,c.recipient_digest,c.document_digest))
        else:
            token=None
            if conn.execute("""UPDATE m42240.initial_credential_challenge SET consumed=true
              WHERE id=%s AND request_id=%s AND issuer_session=%s AND approval_hash=%s
              AND recipient_digest=%s AND document_digest=%s AND expiry=%s AND NOT consumed
              RETURNING id""",(c.challenge,c.request,c.session,c.approval_hash,c.recipient_digest,
                              c.document_digest,c.expires)).fetchone()!=(c.challenge,):
                raise RecoveryDenied("M42360_REVOKE")
        conn.execute("INSERT INTO m42240.initial_token_event(challenge,operation,actor,digest) VALUES(%s,%s,%s,%s)",
                     (c.challenge,c.operation,c.master,event_digest))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42360_EXPIRED")
    return token


def issue_or_revoke(c,*,bearer,signatures):
    # No caller-owned transaction; no plaintext token persistence or delivery.
    with connect() as conn:
        result=token_transition(conn,c,bearer=bearer,signatures=signatures)
    return result


def reserve_redemption(c,bearer,token):
    # Authenticate token and issuer session before charging. Invalid/unknown
    # secrets cannot exhaust another identity's budget. Edge throttling remains open.
    message(c,PURPOSES[0])
    if (any(type(x) is not str or not re.fullmatch(r"[0-9a-f]{64}",x) for x in (bearer,token))
            or not hmac.compare_digest(digest(token),c.token_digest)):
        raise RecoveryDenied("M42360_REDEEM")
    command=TokenCommand(c.request,c.candidate,c.tenant,c.master,c.reviewer,c.session,c.document,
       c.challenge,c.revision,c.expires,c.document_digest,c.recipient_digest,c.approval_hash,"ISSUE")
    with connect() as conn:
        with conn.transaction():
            _,_,now=token_context(conn,command,bearer)
            q=conn.execute("""SELECT token_digest FROM m42240.initial_credential_challenge
               WHERE id=%s AND request_id=%s AND issuer_session=%s AND approval_hash=%s
               AND recipient_digest=%s AND document_digest=%s AND expiry=%s AND NOT consumed FOR UPDATE""",
               (c.challenge,c.request,c.session,c.approval_hash,c.recipient_digest,c.document_digest,c.expires)).fetchone()
            if q!=(c.token_digest,):
                raise RecoveryDenied("M42360_REDEEM")
            charge_token_locked(conn,c.candidate,"REDEEM",now)


def enroll(conn,c,*,bearer,token,encoded,password,signatures):
    gate()
    attest(conn)
    reserve_redemption(c,bearer,token)
    return _enroll(conn,c,bearer=bearer,token=token,encoded=encoded,password=password,signatures=signatures)


def _enroll(conn,c,*,bearer,token,encoded,password,signatures):
    gate()
    attest(conn)
    payload=message(c,PURPOSES[0])
    if (any(type(v) is not str or not re.fullmatch(r"[0-9a-f]{64}",v) for v in (bearer,token))
            or type(encoded) is not str or len(encoded)>256 or not encoded.isascii()
            or type(password) is not str or not 16<=len(password)<=256):
        raise RecoveryDenied("M42350_CREDENTIAL")
    if digest(token)!=c.token_digest or digest(encoded)!=c.password_digest:
        raise RecoveryDenied("M42350_CREDENTIAL")
    with conn.transaction():
        lock_identities(conn,c.candidate,c.master,c.reviewer)
        rows=conn.execute("""SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
          FROM m42240.identity WHERE id IN (%s,%s,%s)""",(c.candidate,c.master,c.reviewer)).fetchall()
        by_id={row[0]:row for row in rows}
        a,m,v=(by_id.get(x) for x in (c.candidate,c.master,c.reviewer))
        if (not a or not m or not v or a[1:7]!=(True,False,False,True,None,None)
                or not (m[1] and m[2] and m[4] and v[1] and v[3] and v[4])):
            raise RecoveryDenied("M42350_IDENTITY")
        row=conn.execute("""SELECT r.candidate,r.tenant,r.document,r.revision,r.expires,
           r.recipient_digest,r.previous_hash,d.digest,e.actor,e.reviewer,e.event_hash,
           q.token_digest,q.expiry,s.bearer_digest,s.expiry
          FROM m42240.request r JOIN m42240.tenant t ON t.id=r.tenant AND t.active
          JOIN m42240.document d ON d.id=r.document AND d.published
          JOIN m42240.audit e ON e.request_id=r.id AND e.revision=r.revision
          JOIN m42240.initial_credential_challenge q ON q.request_id=r.id AND q.id=%s AND NOT q.consumed
             AND q.approval_hash=r.previous_hash AND q.recipient_digest=r.recipient_digest AND q.document_digest=d.digest
          JOIN m42240.initial_token_event ie ON ie.challenge=q.id AND ie.operation='ISSUE'
          JOIN m42240.session s ON s.id=%s AND s.id=q.issuer_session AND s.actor=%s AND s.role='MASTER' AND NOT s.revoked
          WHERE r.id=%s AND r.state='APPROVED'
          FOR UPDATE OF r,t,d,e,q,s""",(c.challenge,c.session,c.master,c.request)).fetchone()
        now=db_now(conn)
        if (not row or row[:4]!=(c.candidate,c.tenant,c.document,c.revision)
                or row[5:13]!=(c.recipient_digest,c.approval_hash,c.document_digest,c.master,c.reviewer,
                                c.approval_hash,c.token_digest,c.expires)
                or not now<c.expires<=min(now+120,row[4],row[14])
                or not hmac.compare_digest(row[13],digest(bearer))):
            raise RecoveryDenied("M42350_APPROVAL")
        # Bind to the locked approval and challenge, then authenticate all factors
        # before performing the bounded Argon2 verification.
        expected=replace(c,candidate=row[0],tenant=row[1],document=row[2],revision=row[3],
                         recipient_digest=row[5],approval_hash=row[6],document_digest=row[7],
                         master=row[8],reviewer=row[9],token_digest=row[11],expires=row[12])
        verify(c,expected,m[6],v[6],signatures,now)
        try:
            if HASHER.check_needs_rehash(encoded) or not matches(encoded,password):
                raise RecoveryDenied("M42350_PASSWORD")
        except (InvalidHashError,ValueError):
            raise RecoveryDenied("M42350_PASSWORD") from None
        check_key_ownership(conn,((m[6],c.master),(v[6],c.reviewer)),(c.primary,c.recovery),RecoveryDenied)
        # No existing credentials, sessions, role grants or prior issuance may
        # be overwritten. Identity remains preliminary and cannot log in here.
        for table in ("authenticator_state","authenticator_history","session","admin_role_grant","initial_credential_event"):
            if conn.execute("SELECT 1 FROM m42240."+table+" WHERE actor=%s",(c.candidate,)).fetchone():
                raise RecoveryDenied("M42350_EXISTING")
        if conn.execute("""UPDATE m42240.identity SET password_hash=%s,public_key=%s
             WHERE id=%s AND password_hash IS NULL AND public_key IS NULL RETURNING id""",
             (encoded,c.primary,c.candidate)).fetchone()!=(c.candidate,):
            raise RecoveryDenied("M42350_IDENTITY")
        conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(c.candidate,c.recovery))
        for key in (c.primary,c.recovery):
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.candidate,sha256(key).hexdigest()))
        if conn.execute("""UPDATE m42240.initial_credential_challenge SET consumed=true
           WHERE id=%s AND NOT consumed RETURNING id""",(c.challenge,)).fetchone()!=(c.challenge,):
            raise RecoveryDenied("M42350_REPLAY")
        conn.execute("""INSERT INTO m42240.initial_credential_event(challenge,request_id,actor,master,reviewer,digest)
          VALUES(%s,%s,%s,%s,%s,%s)""",(c.challenge,c.request,c.candidate,c.master,c.reviewer,sha256(payload).hexdigest()))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42350_EXPIRED")
    return "INITIAL_CREDENTIAL_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def prepare(sample,primary=None,recovery=None):
    old,m,v,bearer,_=sample
    assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"
    primary=primary or Ed25519PrivateKey.generate()
    recovery=recovery or Ed25519PrivateKey.generate()
    password="synthetic-initial-password-M42350"
    encoded=HASHER.hash(password)
    with connect() as conn:
        revision,approval=conn.execute("SELECT revision,previous_hash FROM m42240.request WHERE id=%s",(old.request,)).fetchone()
        q=TokenCommand(old.request,old.candidate,old.tenant,old.master,old.reviewer,old.session,
            old.document,uuid4(),revision,old.expires,old.document_hash,old.recipient_digest,approval,"ISSUE")
    token=issue_or_revoke(q,bearer=bearer,signatures=tuple(k.sign(token_message(q,p)) for k,p in zip((m,v),TOKEN_PURPOSES)))
    c=InitialCredential(q.request,q.candidate,q.tenant,q.master,q.reviewer,q.session,q.document,q.challenge,
            q.revision,q.expires,q.document_digest,q.recipient_digest,q.approval_hash,digest(token),digest(encoded),
            public(primary),public(recovery))
    args=dict(bearer=bearer,token=token,encoded=encoded,password=password,
              signatures=tuple(k.sign(message(c,p)) for k,p in zip((m,v,primary,recovery),PURPOSES)))
    return c,args


@pytest.fixture
def ready(sample):
    return prepare(sample)


def call(c,args,conn=None):
    if conn is not None:
        return enroll(conn,c,**args)
    with connect() as fresh:
        return enroll(fresh,c,**args)


def state(c):
    with connect() as conn:
        return (
            conn.execute("SELECT password_hash,public_key,master,reviewer_eligible FROM m42240.identity WHERE id=%s",(c.candidate,)).fetchone(),
            conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s",(c.candidate,)).fetchone(),
            conn.execute("SELECT count(*) FROM m42240.authenticator_history WHERE actor=%s",(c.candidate,)).fetchone()[0],
            conn.execute("SELECT consumed FROM m42240.initial_credential_challenge WHERE id=%s",(c.challenge,)).fetchone(),
            *(conn.execute("SELECT count(*) FROM m42240."+table+" WHERE actor=%s",(c.candidate,)).fetchone()[0]
              for table in ("initial_credential_event","session","admin_role_grant")),
            conn.execute("SELECT state,revision,previous_hash FROM m42240.request WHERE id=%s",(c.request,)).fetchone())


def test_success_and_replay(ready):
    c,args=ready
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"
    after=state(c)
    assert after==((args["encoded"],c.primary,False,False),(0,c.recovery),2,(True,),1,0,0,
                   ("APPROVED",c.revision,c.approval_hash))
    with pytest.raises(RecoveryDenied):
        call(c,args)
    assert state(c)==after


@pytest.mark.parametrize("factor",["bearer","token","password","encoded",0,1,2,3])
def test_factors(ready,factor):
    c,args=ready; before=state(c); args=dict(args)
    if type(factor) is int:
        sigs=list(args["signatures"]);sigs[factor]=b"\0"*64;args["signatures"]=tuple(sigs)
    else:
        args[factor]="0"*64
    with pytest.raises(RecoveryDenied): call(c,args)
    assert state(c)==before


@pytest.mark.parametrize("field",["candidate","tenant","document","master","reviewer","session","revision","expires","approval_hash","recipient_digest","primary","recovery"])
def test_signed_scope(ready,field):
    c,args=ready; before=state(c)
    new=uuid4() if field in ("candidate","tenant","document","master","reviewer","session") else (
        0 if field in ("revision","expires") else ("f"*64 if field.endswith("digest") or field.endswith("hash") else public(Ed25519PrivateKey.generate())))
    with pytest.raises(RecoveryDenied): call(replace(c,**{field:new}),args)
    assert state(c)==before


@pytest.mark.parametrize("change",["request","tenant","document","session","candidate","reviewer","master"])
def test_live_context_revocation(ready,change):
    c,args=ready
    sql,ident={
      "request":("UPDATE m42240.request SET state='MASTER_REVIEW' WHERE id=%s",c.request),
      "tenant":("UPDATE m42240.tenant SET active=false WHERE id=%s",c.tenant),
      "document":("UPDATE m42240.document SET published=false WHERE id=%s",c.document),
      "session":("UPDATE m42240.session SET revoked=true WHERE id=%s",c.session),
      "candidate":("UPDATE m42240.identity SET email_verified=false WHERE id=%s",c.candidate),
      "reviewer":("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",c.reviewer),
      "master":("UPDATE m42240.identity SET master=false WHERE id=%s",c.master),
    }[change]
    with connect() as conn: conn.execute(sql,(ident,))
    before=state(c)
    with pytest.raises(RecoveryDenied): call(c,args)
    assert state(c)==before


@pytest.mark.parametrize("source",["primary","recovery","history"])
@pytest.mark.parametrize("keyfield",["primary","recovery"])
def test_foreign_key(ready,admin,source,keyfield):
    c,args=ready; key=getattr(c,keyfield)
    with connect() as conn:
        if source=="primary":
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(key,admin[2]))
        elif source=="recovery":
            conn.execute("INSERT INTO m42240.authenticator_state VALUES(%s,0,%s)",(admin[2],key))
        else:
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(admin[2],sha256(key).hexdigest()))
    before=state(c)
    with pytest.raises(RecoveryDenied,match="KEY_OWNERSHIP"): call(c,args)
    assert state(c)==before


def test_concurrent_same_challenge(ready):
    c,args=ready; barrier=Barrier(4,timeout=10)
    def attempt(_):
        barrier.wait()
        try: return call(c,args)
        except RecoveryDenied: return "DENIED"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,range(4)))
    assert results.count("INITIAL_CREDENTIAL_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==3
    assert state(c)[2:7]==(2,(True,),1,0,0)


@pytest.mark.parametrize("keyfield",["primary","recovery"])
def test_concurrent_admin_claim(sample,admin,keyfield):
    key=Ed25519PrivateKey.generate()
    c,args=prepare(sample,**{keyfield:key})
    req=request(admin,"ROTATE",new=key)
    replace_call(admin,req,"ISSUE")
    barrier=Barrier(2,timeout=10)
    def attempt(which):
        barrier.wait()
        try:
            if which=="initial": call(c,args)
            else: replace_call(admin,req,"EXECUTE")
            return which
        except RecoveryDenied as exc:
            assert str(exc)=="M42330_KEY_OWNERSHIP"
            return "DENIED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,("initial","admin")))
    assert results.count("DENIED")==1
    owner=c.candidate if "initial" in results else admin[0]
    with connect() as conn:
        assert conn.execute("SELECT actor FROM m42240.authenticator_history WHERE key_digest=%s",
            (sha256(public(key)).hexdigest(),)).fetchall()==[(owner,)]
    assert state(c)[4:7]==(int(owner==c.candidate),0,0)
    assert completed(admin[0])==(0,int(owner==admin[0]))


def test_rollback(ready):
    c,args=ready; before=state(c)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert call(c,args,conn)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    assert state(c)==before
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"


@pytest.mark.parametrize("table",["session","admin_role_grant","authenticator_history"])
def test_no_overwrite(ready,table):
    c,args=ready
    with connect() as conn:
        if table=="session":
            conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'TENANT_MEMBER',%s,true)",
                (uuid4(),c.candidate,"a"*64,c.expires))
        elif table=="admin_role_grant":
            conn.execute("INSERT INTO m42240.admin_role_grant VALUES(%s,%s,%s,'TENANT_MEMBER',0,%s,%s,true)",
                (uuid4(),c.candidate,c.tenant,c.expires-90,c.expires))
        else:
            conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.candidate,"a"*64))
    before=state(c)
    with pytest.raises(RecoveryDenied,match="EXISTING"): call(c,args)
    assert state(c)==before


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42350_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42350_DISPOSABLE_ONLY"): connect()


# M42360 issuance, revocation and rate-limit regressions.
def token_command(sample,approved=False):
    old,m,v,bearer,_=sample
    if not approved:
        assert submit(sample)=="APPROVED_SYNTHETIC_ONLY"
    with connect() as conn:
        revision,approval=conn.execute("SELECT revision,previous_hash FROM m42240.request WHERE id=%s",(old.request,)).fetchone()
    q=TokenCommand(old.request,old.candidate,old.tenant,old.master,old.reviewer,old.session,old.document,
       uuid4(),revision,old.expires,old.document_hash,old.recipient_digest,approval,"ISSUE")
    return q


def token_args(sample,q):
    return dict(bearer=sample[3],signatures=tuple(k.sign(token_message(q,p)) for k,p in zip(sample[1:3],TOKEN_PURPOSES)))


def token_state(q):
    with connect() as conn:
        return (conn.execute("SELECT id,token_digest,consumed FROM m42240.initial_credential_challenge WHERE request_id=%s ORDER BY id",(q.request,)).fetchall(),
                conn.execute("""SELECT e.operation FROM m42240.initial_token_event e JOIN m42240.initial_credential_challenge q
                ON q.id=e.challenge WHERE q.request_id=%s ORDER BY e.operation""",(q.request,)).fetchall())


def budget(actor,phase):
    with connect() as conn:
        row=conn.execute("SELECT attempts FROM m42240.initial_token_budget WHERE actor=%s AND phase=%s",(actor,phase)).fetchone()
        return row[0] if row else 0


def test_m42360_issue_revoke_reissue(sample):
    q=token_command(sample)
    token=issue_or_revoke(q,**token_args(sample,q))
    assert len(token)==64 and token_state(q)==([(q.challenge,digest(token),False)],[("ISSUE",)])
    assert budget(q.candidate,"ISSUE")==1
    with pytest.raises(RecoveryDenied,match="REPLAY"):
        issue_or_revoke(q,**token_args(sample,q))
    revoke=replace(q,operation="REVOKE")
    assert issue_or_revoke(revoke,**token_args(sample,revoke)) is None
    assert token_state(q)==([(q.challenge,digest(token),True)],[("ISSUE",),("REVOKE",)])
    with pytest.raises(RecoveryDenied): issue_or_revoke(revoke,**token_args(sample,revoke))
    new=replace(q,challenge=uuid4())
    assert issue_or_revoke(new,**token_args(sample,new))!=token
    assert budget(q.candidate,"ISSUE")==2


@pytest.mark.parametrize("field",["bearer",0,1,"cross_domain"])
def test_m42360_issue_authentication(sample,field):
    q=token_command(sample); args=token_args(sample,q)
    if field=="bearer":
        args["bearer"]="0"*64
    elif field=="cross_domain":
        args["signatures"]=token_args(sample,replace(q,operation="REVOKE"))["signatures"]
    else:
        sig=list(args["signatures"]);sig[field]=bytes(64);args["signatures"]=tuple(sig)
    with pytest.raises(RecoveryDenied): issue_or_revoke(q,**args)
    assert token_state(q)==([],[]) and budget(q.candidate,"ISSUE")==0


@pytest.mark.parametrize("field",["candidate","tenant","document","session","reviewer","revision","recipient_digest","approval_hash","expires"])
def test_m42360_issue_scope(sample,field):
    q=token_command(sample); args=token_args(sample,q)
    value=uuid4() if field in ("candidate","tenant","document","session","reviewer") else (
          0 if field in ("revision","expires") else "f"*64)
    with pytest.raises(RecoveryDenied): issue_or_revoke(replace(q,**{field:value}),**args)
    assert token_state(q)==([],[])


@pytest.mark.parametrize("field",["request","session","reviewer","document","tenant"])
def test_m42360_issuer_revoked(sample,field):
    q=token_command(sample)
    sql,ident={
      "request":("UPDATE m42240.request SET state='MASTER_REVIEW' WHERE id=%s",q.request),
      "session":("UPDATE m42240.session SET revoked=true WHERE id=%s",q.session),
      "reviewer":("UPDATE m42240.identity SET email_verified=false WHERE id=%s",q.reviewer),
      "document":("UPDATE m42240.document SET published=false WHERE id=%s",q.document),
      "tenant":("UPDATE m42240.tenant SET active=false WHERE id=%s",q.tenant),
    }[field]
    with connect() as conn: conn.execute(sql,(ident,))
    with pytest.raises(RecoveryDenied): issue_or_revoke(q,**token_args(sample,q))
    assert token_state(q)==([],[])


def test_m42360_parallel_issue(sample):
    q=token_command(sample); cmds=[replace(q,challenge=uuid4()) for _ in range(4)]
    barrier=Barrier(4,timeout=10)
    def attempt(c):
        barrier.wait()
        try: return issue_or_revoke(c,**token_args(sample,c))
        except RecoveryDenied as exc:
            assert str(exc)=="M42360_OUTSTANDING"
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,cmds))
    assert results.count(None)==3
    assert len(token_state(q)[0])==1 and budget(q.candidate,"ISSUE")==1


def test_m42360_expired_token_replaced(sample):
    q=token_command(sample)
    issue_or_revoke(q,**token_args(sample,q))
    with connect() as conn:
        conn.execute("UPDATE m42240.initial_credential_challenge SET expiry=0 WHERE id=%s",(q.challenge,))
    new=replace(q,challenge=uuid4())
    issue_or_revoke(new,**token_args(sample,new))
    assert sorted(row[2] for row in token_state(q)[0])==[False,True]
    assert token_state(q)[1]==[("EXPIRE",),("ISSUE",),("ISSUE",)]


def test_m42360_issue_rollback(sample):
    q=token_command(sample)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback_issue"):
            with conn.transaction():
                token_transition(conn,q,**token_args(sample,q))
                raise RuntimeError("rollback_issue")
    assert token_state(q)==([],[]) and budget(q.candidate,"ISSUE")==0
    assert len(issue_or_revoke(q,**token_args(sample,q)))==64


def test_m42360_revoked_token_denied(sample):
    c,args=prepare(sample)
    q=TokenCommand(c.request,c.candidate,c.tenant,c.master,c.reviewer,c.session,c.document,
       c.challenge,c.revision,c.expires,c.document_digest,c.recipient_digest,c.approval_hash,"REVOKE")
    issue_or_revoke(q,**token_args(sample,q))
    before=state(c)
    with pytest.raises(RecoveryDenied): call(c,args)
    assert state(c)==before and budget(c.candidate,"REDEEM")==0


def test_m42360_redemption_budget(ready):
    c,args=ready; before=state(c)
    for _ in range(TOKEN_LIMIT):
        with pytest.raises(RecoveryDenied): call(c,dict(args,password="incorrect-password"))
    assert budget(c.candidate,"REDEEM")==TOKEN_LIMIT
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"): call(c,args)
    assert state(c)==before
    with connect() as conn:
        conn.execute("UPDATE m42240.initial_token_budget SET window_start=0,last_seen=0 WHERE actor=%s AND phase='REDEEM'",(c.candidate,))
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"


def test_m42360_issuance_budget(sample):
    q=token_command(sample)
    for _ in range(TOKEN_LIMIT):
        issue_or_revoke(q,**token_args(sample,q))
        revoke=replace(q,operation="REVOKE")
        issue_or_revoke(revoke,**token_args(sample,revoke))
        q=replace(q,challenge=uuid4())
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"): issue_or_revoke(q,**token_args(sample,q))
    assert len(token_state(q)[0])==TOKEN_LIMIT
    assert budget(q.candidate,"ISSUE")==TOKEN_LIMIT


@pytest.mark.parametrize("secret",["token","bearer"])
def test_m42360_unknown_secret_no_budget(ready,secret):
    c,args=ready
    for _ in range(TOKEN_LIMIT+1):
        with pytest.raises(RecoveryDenied): call(c,dict(args,**{secret:"0"*64}))
    assert budget(c.candidate,"REDEEM")==0
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"


def test_m42360_budget_survives_rollback(ready):
    c,args=ready
    with connect() as conn:
        with pytest.raises(RuntimeError,match="rollback_redeem"):
            with conn.transaction():
                call(c,args,conn)
                raise RuntimeError("rollback_redeem")
    assert budget(c.candidate,"REDEEM")==1
    assert state(c)[3]==(False,)
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"


def test_m42360_revoke_redeem_race(sample):
    c,args=prepare(sample)
    q=TokenCommand(c.request,c.candidate,c.tenant,c.master,c.reviewer,c.session,c.document,
       c.challenge,c.revision,c.expires,c.document_digest,c.recipient_digest,c.approval_hash,"REVOKE")
    barrier=Barrier(2,timeout=10)
    def attempt(which):
        barrier.wait()
        try:
            if which=="revoke": issue_or_revoke(q,**token_args(sample,q))
            else: call(c,args)
            return which
        except RecoveryDenied: return "DENIED"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,("revoke","redeem")))
    assert results.count("DENIED")==1
    assert state(c)[3]==(True,) and state(c)[4]==int("redeem" in results)
    assert ("REVOKE",) in token_state(q)[1] if "revoke" in results else ("REVOKE",) not in token_state(q)[1]
