"""M42370: scoped session candidate integrated with M42350/60 in disposable PG18.
No financial authorization; existing synthetic grants are not licenses/memberships.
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
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
import pytest

from app.m42370_session_context_candidate import SessionIntent,canonical,challenge_request_message
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42350_initial_credential_disposable import connect as prior_connect,prepare,call,digest
from m42240_master_approval_disposable import HASHER,sample,public,read_context_epochs
from m42290_admin_recovery_disposable import admin,command
from m42320_admin_security_integration_disposable import reset_call,replace_call
from m42310_admin_replacement_disposable import request
from m42260_authenticator_lifecycle_disposable import enrolled,attest
from m42230_invitation_transaction_disposable import db_now
from m42270_password_recovery_disposable import matches
from m42340_identity_key_ownership_disposable import lock_identities,check_key_ownership

LIMIT,WINDOW=4,60
DDL="""
CREATE TABLE m42240.scoped_session_binding(
 session_id uuid PRIMARY KEY REFERENCES m42240.session,
 nonce uuid NOT NULL UNIQUE, actor uuid NOT NULL REFERENCES m42240.identity,
 role text NOT NULL, tenant uuid REFERENCES m42240.tenant,
 grant_id uuid REFERENCES m42240.admin_role_grant,
 request_id uuid REFERENCES m42240.request,
 revision bigint NOT NULL,generation bigint NOT NULL,expiry bigint NOT NULL,
 intent_digest text NOT NULL, context_hash text NOT NULL
);
CREATE TABLE m42240.scoped_session_budget(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),last_seen bigint NOT NULL
);
REVOKE ALL ON m42240.scoped_session_binding,m42240.scoped_session_budget
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42370_binding_rows BEFORE UPDATE OR DELETE ON m42240.scoped_session_binding
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42370_binding_truncate BEFORE TRUNCATE ON m42240.scoped_session_binding
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""

# M42410: transactionally monotonic context history; disposable fixture ONLY.
for _table,_key in (
    ("admin_role_grant","id"),("initial_credential_challenge","id"),
):
    DDL += f"""
CREATE TRIGGER m42410_context_epoch AFTER INSERT OR UPDATE OR DELETE
 ON m42240.{_table} FOR EACH ROW EXECUTE FUNCTION m42240.bump_context_epoch('{_key}');
"""

# M42420: history and monotonic heads; no production migration.
DDL += """
CREATE TABLE m42240.session_revocation_event(
 session_id uuid PRIMARY KEY REFERENCES m42240.session,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON m42240.session_revocation_event
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE FUNCTION m42240.record_session_revocation() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42420$
BEGIN
 IF NEW.revoked THEN
   IF TG_OP='INSERT' THEN
     INSERT INTO m42240.session_revocation_event(session_id) VALUES(NEW.id);
   ELSIF NOT OLD.revoked THEN
     INSERT INTO m42240.session_revocation_event(session_id) VALUES(NEW.id);
   END IF;
 END IF;
 RETURN NEW;
END $m42420$;
REVOKE ALL ON FUNCTION m42240.record_session_revocation() FROM PUBLIC,m40680_auth,m40650_app,
 m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42420_revocation AFTER INSERT OR UPDATE ON m42240.session
 FOR EACH ROW EXECUTE FUNCTION m42240.record_session_revocation();
"""
for _table in ("session_revocation_event",):
    DDL += f"""
CREATE TRIGGER m42420_event_rows BEFORE UPDATE OR DELETE ON m42240.{_table}
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
"""
for _table in ("session_revocation_event","admin_role_grant","initial_credential_challenge"):
    DDL += f"""
CREATE TRIGGER m42420_no_truncate BEFORE TRUNCATE ON m42240.{_table}
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def context_epochs(conn,keys):
    return ":".join(map(str,read_context_epochs(conn,keys,RecoveryDenied)))


def gate():
    if os.environ.get("CI_M42370_DISPOSABLE")!="1":
        raise RuntimeError("M42370_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def context(conn,c,*,include_keys=False):
    gate()
    attest(conn)
    canonical(c)
    lock_identities(conn,c.actor)
    a=conn.execute("""SELECT active,master,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id=%s""",(c.actor,)).fetchone()
    g=conn.execute("""SELECT generation,recovery_key FROM m42240.authenticator_state
      WHERE actor=%s FOR UPDATE""",(c.actor,)).fetchone()
    now=db_now(conn)
    if (not a or not a[0] or not a[2] or not g or g[0]!=c.generation
            or not now<c.expires<=now+120 or type(a[3]) is not str
            or type(a[4]) is not bytes or len(a[4])!=32):
        raise RecoveryDenied("M42370_IDENTITY")
    keys=[("identity",c.actor),("authenticator_state",c.actor)]
    if c.role=="MASTER":
        if not a[1]:
            raise RecoveryDenied("M42370_SCOPE")
        fingerprint="MASTER_CONTEXT"
    elif c.role=="PRELIMINARY":
        # This is own onboarding status only, not a commercial or financial grant.
        row=conn.execute("""SELECT r.candidate,r.tenant,r.revision,r.state,r.previous_hash,d.digest,r.document,q.id
          FROM m42240.request r JOIN m42240.initial_credential_event e ON e.request_id=r.id AND e.actor=r.candidate
          JOIN m42240.initial_credential_challenge q ON q.id=e.challenge AND q.request_id=r.id AND q.consumed
          JOIN m42240.document d ON d.id=r.document AND d.published AND d.digest=q.document_digest
          JOIN m42240.tenant t ON t.id=r.tenant AND t.active
          WHERE r.id=%s AND r.previous_hash=q.approval_hash AND r.recipient_digest=q.recipient_digest
          FOR UPDATE OF r,q,d,t""",(c.request,)).fetchone()
        if a[1] or not row or row[:4]!=(c.actor,c.tenant,c.revision,"APPROVED"):
            raise RecoveryDenied("M42370_SCOPE")
        fingerprint=row[4]+":"+row[5]
        keys.extend((("tenant",c.tenant),("request",c.request),("document",row[6]),
                     ("initial_credential_challenge",row[7])))
    else:
        row=conn.execute("""SELECT actor,tenant,role,revision,active_from,active_until,revoked
          FROM m42240.admin_role_grant WHERE id=%s FOR UPDATE""",(c.grant,)).fetchone()
        tenant=conn.execute("SELECT active FROM m42240.tenant WHERE id=%s FOR UPDATE",(c.tenant,)).fetchone()
        if (not row or row[:4]!=(c.actor,c.tenant,c.role,c.revision) or row[6]
                or not row[4]<=now<c.expires<=row[5] or tenant!=(True,)):
            raise RecoveryDenied("M42370_SCOPE")
        fingerprint=str(row[4])+":"+str(row[5])
        keys.extend((("tenant",c.tenant),("admin_role_grant",c.grant)))
    check_key_ownership(conn,((a[4],c.actor),(g[1],c.actor)),(),RecoveryDenied)
    # Bind credential material as well as generation to detect stale/corrupt rows.
    fingerprint=sha256(fingerprint.encode("ascii")+b"|"+a[4]+g[1]+sha256(a[3].encode("utf-8")).digest()
                       +b"|M42410|"+context_epochs(conn,keys).encode("ascii")).hexdigest()
    return (a,fingerprint,now,tuple(keys)) if include_keys else (a,fingerprint,now)


def possession(c,a,signature):
    if type(signature) is not bytes or len(signature)!=64:
        raise RecoveryDenied("M42370_PROOF")
    try:
        Ed25519PublicKey.from_public_bytes(a[4]).verify(signature,canonical(c))
    except (InvalidSignature,ValueError):
        raise RecoveryDenied("M42370_PROOF") from None


def reserve(c,signature):
    # Valid current-key possession required before charging victim budget.
    with connect() as conn:
        with conn.transaction():
            a,_,now=context(conn,c)
            possession(c,a,signature)
            charge_locked(conn,c.actor,now)


def charge_locked(conn,actor,now):
    row=conn.execute("SELECT window_start,attempts,last_seen FROM m42240.scoped_session_budget WHERE actor=%s FOR UPDATE",
                     (actor,)).fetchone()
    if row is None:
        conn.execute("INSERT INTO m42240.scoped_session_budget VALUES(%s,%s,1,%s)",(actor,now,now))
    elif now<row[2] or (now<row[0]+WINDOW and row[1]>=LIMIT):
        raise RecoveryDenied("M42370_RATE_LIMIT")
    elif now>=row[0]+WINDOW:
        conn.execute("UPDATE m42240.scoped_session_budget SET window_start=%s,attempts=1,last_seen=%s WHERE actor=%s",(now,now,actor))
    else:
        conn.execute("UPDATE m42240.scoped_session_budget SET attempts=attempts+1,last_seen=%s WHERE actor=%s",(now,actor))


def issue_locked(conn,c,password,signature,*,reserved_sid=None):
    gate()
    attest(conn)
    if type(password) is not str or not 16<=len(password)<=256:
        raise RecoveryDenied("M42370_PASSWORD")
    with conn.transaction():
        a,scope,_=context(conn,c)
        possession(c,a,signature)
        try:
            if HASHER.check_needs_rehash(a[3]) or not matches(a[3],password):
                raise RecoveryDenied("M42370_PASSWORD")
        except (InvalidHashError,ValueError):
            raise RecoveryDenied("M42370_PASSWORD") from None
        if conn.execute("SELECT 1 FROM m42240.scoped_session_binding WHERE nonce=%s",(c.nonce,)).fetchone():
            raise RecoveryDenied("M42370_REPLAY")
        sid,bearer=(uuid4() if reserved_sid is None else reserved_sid),secrets.token_hex(32)
        conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,%s,%s,false)",
                     (sid,c.actor,digest(bearer),c.role,c.expires))
        # A global unique nonce protects against cross-identity concurrent reuse.
        if conn.execute("""INSERT INTO m42240.scoped_session_binding VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
             ON CONFLICT(nonce) DO NOTHING RETURNING session_id""",
             (sid,c.nonce,c.actor,c.role,c.tenant,c.grant,c.request,c.revision,c.generation,c.expires,
              sha256(canonical(c)).hexdigest(),scope)).fetchone()!=(sid,):
            raise RecoveryDenied("M42370_REPLAY")
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42370_EXPIRED")
    return sid,bearer


def issue(c,password,signature):
    gate()
    reserve(c,signature)
    with connect() as conn:
        result=issue_locked(conn,c,password,signature)
    return result


def verify_session(conn,c,sid,bearer):
    gate()
    attest(conn)
    if type(bearer) is not str or not re.fullmatch(r"[0-9a-f]{64}",bearer):
        raise RecoveryDenied("M42370_SESSION")
    _,scope,now=context(conn,c)
    if conn.execute("SELECT 1 FROM m42240.session_revocation_event WHERE session_id=%s",(sid,)).fetchone():
        raise RecoveryDenied("M42420_REVOKED")
    row=conn.execute("""SELECT s.actor,s.role,s.expiry,s.revoked,s.bearer_digest,
        b.actor,b.nonce,b.role,b.tenant,b.grant_id,b.request_id,b.revision,b.generation,b.expiry,
        b.intent_digest,b.context_hash FROM m42240.session s
        JOIN m42240.scoped_session_binding b ON b.session_id=s.id WHERE s.id=%s FOR UPDATE OF s""",
        (sid,)).fetchone()
    if (not row or row[:4]!=(c.actor,c.role,c.expires,False) or now>=row[2]
            or not hmac.compare_digest(row[4],digest(bearer))
            or row[5:]!=(c.actor,c.nonce,c.role,c.tenant,c.grant,c.request,c.revision,c.generation,c.expires,
                          sha256(canonical(c)).hexdigest(),scope)):
        raise RecoveryDenied("M42370_SESSION")


def use(c,sid,bearer,action="CONTEXT_READ"):
    # No financial action implemented or permitted by this candidate boundary.
    if action!="CONTEXT_READ":
        raise RecoveryDenied("M42370_ACTION")
    with connect() as conn:
        with conn.transaction():
            verify_session(conn,c,sid,bearer)
            if db_now(conn)>=c.expires:
                raise RecoveryDenied("M42370_EXPIRED")
            return "PRELIMINARY_STATUS_ONLY" if c.role=="PRELIMINARY" else "ROLE_CONTEXT_SYNTHETIC_ONLY"


def logout(c,sid,bearer):
    with connect() as conn:
        with conn.transaction():
            verify_session(conn,c,sid,bearer)
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(sid,))
    return "SESSION_REVOKED"




# M42380: server challenge, same synthetic executor and ownership lock.
# No route, operational migration, role or production authorization.
CHALLENGE_TTL, CHALLENGE_LIMIT = 30, 8
DDL += """
CREATE TABLE m42240.login_challenge(
 nonce uuid PRIMARY KEY, request_nonce uuid NOT NULL UNIQUE,
 actor uuid NOT NULL REFERENCES m42240.identity,
 intent_digest text NOT NULL, context_hash text NOT NULL,
 created bigint NOT NULL, deadline bigint NOT NULL CHECK(deadline>created)
);
CREATE TABLE m42240.login_challenge_claim(
 nonce uuid PRIMARY KEY REFERENCES m42240.login_challenge,
 claimed_at bigint NOT NULL
);
REVOKE ALL ON m42240.login_challenge,m42240.login_challenge_claim
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42380_challenge_rows BEFORE UPDATE OR DELETE ON m42240.login_challenge
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42380_challenge_truncate BEFORE TRUNCATE ON m42240.login_challenge
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42380_claim_rows BEFORE UPDATE OR DELETE ON m42240.login_challenge_claim
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42380_claim_truncate BEFORE TRUNCATE ON m42240.login_challenge_claim
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def request_challenge(c,signature):
    # Only a current credential holder can consume issuance quota.
    with connect() as conn:
        with conn.transaction():
            a,scope,now=context(conn,c)
            if type(signature) is not bytes or len(signature)!=64:
                raise RecoveryDenied("M42380_REQUEST_PROOF")
            try:
                Ed25519PublicKey.from_public_bytes(a[4]).verify(signature,challenge_request_message(c))
            except (InvalidSignature,ValueError):
                raise RecoveryDenied("M42380_REQUEST_PROOF") from None
            if conn.execute("SELECT 1 FROM m42240.login_challenge WHERE request_nonce=%s",(c.nonce,)).fetchone():
                raise RecoveryDenied("M42380_REQUEST_REPLAY")
            n,last=conn.execute("""SELECT count(*) FILTER (WHERE created>%s),max(created)
              FROM m42240.login_challenge WHERE actor=%s""",(now-WINDOW,c.actor)).fetchone()
            if (last is not None and last>now) or n>=CHALLENGE_LIMIT:
                raise RecoveryDenied("M42380_ISSUANCE_LIMIT")
            # Client expiry is an upper bound, never the authority for server validity.
            issued=replace(c,nonce=uuid4(),expires=min(c.expires,now+90))
            deadline=min(issued.expires,now+CHALLENGE_TTL)
            if conn.execute("""INSERT INTO m42240.login_challenge VALUES(%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING nonce""",(issued.nonce,c.nonce,c.actor,
                    sha256(canonical(issued)).hexdigest(),scope,now,deadline)).fetchone()!=(issued.nonce,):
                raise RecoveryDenied("M42380_REQUEST_REPLAY")
    return issued


def redeem_challenge(c,password,signature):
    # Claim and password budget survive expected authentication denial.
    # Unexpected transaction failure rolls back all writes; no bearer escapes.
    denied=None
    result=None
    with connect() as conn:
        with conn.transaction():
            a,scope,now=context(conn,c)
            possession(c,a,signature)
            row=conn.execute("""SELECT actor,intent_digest,context_hash,created,deadline
                FROM m42240.login_challenge WHERE nonce=%s FOR UPDATE""",(c.nonce,)).fetchone()
            if (not row or row[:3]!=(c.actor,sha256(canonical(c)).hexdigest(),scope)
                    or not row[3]<=now<row[4]):
                raise RecoveryDenied("M42380_CHALLENGE")
            if conn.execute("SELECT 1 FROM m42240.login_challenge_claim WHERE nonce=%s",(c.nonce,)).fetchone():
                raise RecoveryDenied("M42380_REPLAY")
            charge_locked(conn,c.actor,now)
            conn.execute("INSERT INTO m42240.login_challenge_claim VALUES(%s,%s)",(c.nonce,now))
            try:
                with conn.transaction():
                    result=issue_locked(conn,c,password,signature)
                    conn.execute("INSERT INTO m42240.login_challenge_session VALUES(%s,%s)",(c.nonce,result[0]))
                    if not row[3]<=db_now(conn)<row[4]:
                        raise RecoveryDenied("M42380_EXPIRED")
            except RecoveryDenied as exc:
                denied=exc
                result=None
    if denied is not None:
        raise denied
    return result




# M42390: request proof and HTTP boundary use the same disposable fixture.
DDL += """
CREATE TABLE m42240.login_challenge_session(
 nonce uuid PRIMARY KEY REFERENCES m42240.login_challenge_claim,
 session_id uuid NOT NULL UNIQUE REFERENCES m42240.session
);
REVOKE ALL ON m42240.login_challenge_session
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42390_origin_rows BEFORE UPDATE OR DELETE ON m42240.login_challenge_session
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42390_origin_truncate BEFORE TRUNCATE ON m42240.login_challenge_session
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TABLE m42240.session_request_claim(
 session_id uuid NOT NULL REFERENCES m42240.session,
 nonce uuid NOT NULL, action text NOT NULL CHECK(action IN ('CONTEXT_READ','LOGOUT')),
 claimed_at bigint NOT NULL, PRIMARY KEY(session_id,nonce)
);
REVOKE ALL ON m42240.session_request_claim
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42390_request_rows BEFORE UPDATE OR DELETE ON m42240.session_request_claim
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42390_request_truncate BEFORE TRUNCATE ON m42240.session_request_claim
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def http_session_action_locked(conn,c,sid,bearer,nonce,action,signature):
    from app.m42390_http_session_candidate import gate as http_gate,session_proof
    http_gate()
    proof=session_proof(c,sid,bearer,nonce,action)
    verify_session(conn,c,sid,bearer)
    a,scope,now=context(conn,c)
    # Reject historical direct issuance even if its bearer is valid.
    origin=conn.execute("""SELECT 1 FROM m42240.login_challenge q
        JOIN m42240.login_challenge_session h ON h.nonce=q.nonce
        WHERE q.nonce=%s AND q.actor=%s AND q.intent_digest=%s AND q.context_hash=%s AND h.session_id=%s""",
        (c.nonce,c.actor,sha256(canonical(c)).hexdigest(),scope,sid)).fetchone()
    if not origin or type(signature) is not bytes or len(signature)!=64:
        raise RecoveryDenied("M42390_PROOF")
    try:
        Ed25519PublicKey.from_public_bytes(a[4]).verify(signature,proof)
    except (InvalidSignature,ValueError):
        raise RecoveryDenied("M42390_PROOF") from None
    if conn.execute("""INSERT INTO m42240.session_request_claim VALUES(%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING nonce""",(sid,nonce,action,now)).fetchone()!=(nonce,):
        raise RecoveryDenied("M42390_REPLAY")
    if action=="LOGOUT":
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(sid,))
        result="SESSION_REVOKED"
    else:
        result="PRELIMINARY_STATUS_ONLY" if c.role=="PRELIMINARY" else "ROLE_CONTEXT_SYNTHETIC_ONLY"
    if db_now(conn)>=c.expires:
        raise RecoveryDenied("M42390_EXPIRED")
    return result


def http_session_action(c,sid,bearer,nonce,action,signature):
    with connect() as conn:
        with conn.transaction():
            return http_session_action_locked(conn,c,sid,bearer,nonce,action,signature)


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def admin_intent(admin,role="TENANT_ADMIN"):
    a,_,_,t1,t2,g1,g2,_,keys=admin
    with connect() as conn:
        now=db_now(conn)
    return SessionIntent(a,uuid4(),role,t1 if role=="TENANT_ADMIN" else t2,
        g1 if role=="TENANT_ADMIN" else g2,None,0,0,now+90),keys[0],"synthetic-existing-admin-password"


@pytest.fixture
def preliminary(sample):
    primary=Ed25519PrivateKey.generate()
    c,args=prepare(sample,primary=primary)
    assert call(c,args)=="INITIAL_CREDENTIAL_SYNTHETIC_ONLY"
    with connect() as conn:
        now=db_now(conn)
    return SessionIntent(c.candidate,uuid4(),"PRELIMINARY",c.tenant,None,c.request,c.revision,0,now+90),primary,args["password"]


def submit_login(data):
    c,key,password=data
    return issue(c,password,key.sign(canonical(c)))


def count(actor):
    with connect() as conn:
        return conn.execute("SELECT count(*) FROM m42240.scoped_session_binding WHERE actor=%s",(actor,)).fetchone()[0]


def budget(actor):
    with connect() as conn:
        row=conn.execute("SELECT attempts FROM m42240.scoped_session_budget WHERE actor=%s",(actor,)).fetchone()
        return row[0] if row else 0


def test_preliminary_login(preliminary):
    c,key,password=preliminary
    sid,bearer=submit_login(preliminary)
    assert use(c,sid,bearer)=="PRELIMINARY_STATUS_ONLY"
    assert count(c.actor)==1
    with connect() as conn:
        assert conn.execute("SELECT bearer_digest FROM m42240.session WHERE id=%s",(sid,)).fetchone()==(digest(bearer),)
        assert conn.execute("SELECT count(*) FROM m42240.admin_role_grant WHERE actor=%s",(c.actor,)).fetchone()==(0,)
    with pytest.raises(RecoveryDenied,match="REPLAY"): submit_login(preliminary)
    assert count(c.actor)==1


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_explicit_role_context(admin,role):
    data=admin_intent(admin,role)
    c,key,password=data
    sid,bearer=submit_login(data)
    assert use(c,sid,bearer)=="ROLE_CONTEXT_SYNTHETIC_ONLY"
    with pytest.raises(RecoveryDenied,match="ACTION"): use(c,sid,bearer,"FINANCIAL_READ")


def test_master_context(enrolled):
    sample,_=enrolled
    old,key,_,_,password=sample
    with connect() as conn:
        now=db_now(conn)
    c=SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90)
    sid,bearer=submit_login((c,key,password))
    assert use(c,sid,bearer)=="ROLE_CONTEXT_SYNTHETIC_ONLY"
    with pytest.raises(RecoveryDenied,match="ACTION"): use(c,sid,bearer,"FINANCIAL_WRITE")


@pytest.mark.parametrize("role",["MASTER","TENANT_ADMIN","TENANT_MEMBER"])
def test_preliminary_cannot_escalate(preliminary,admin,role):
    c,key,password=preliminary
    elevated=replace(c,role=role,request=None,tenant=None if role=="MASTER" else admin[3],
                     grant=None if role=="MASTER" else admin[5],revision=0)
    with pytest.raises(RecoveryDenied): submit_login((elevated,key,password))
    assert count(c.actor)==0


@pytest.mark.parametrize("field",["tenant","grant","role","revision","generation","actor","nonce","expires"])
def test_signed_scope(admin,field):
    c,key,password=admin_intent(admin)
    sig=key.sign(canonical(c))
    value={"tenant":admin[4],"grant":admin[6],"role":"TENANT_MEMBER","revision":1,
           "generation":1,"actor":admin[2],"nonce":uuid4(),"expires":0}[field]
    with pytest.raises(RecoveryDenied): issue(replace(c,**{field:value}),password,sig)
    assert count(c.actor)==0


@pytest.mark.parametrize("field",["tenant","grant","role","revision","generation","actor","nonce","expires","bearer","session"])
def test_session_scope(admin,field):
    c,key,password=admin_intent(admin)
    sid,bearer=submit_login((c,key,password))
    if field=="bearer": bearer="0"*64
    elif field=="session": sid=uuid4()
    else:
        value={"tenant":admin[4],"grant":admin[6],"role":"TENANT_MEMBER","revision":1,
               "generation":1,"actor":admin[2],"nonce":uuid4(),"expires":0}[field]
        c=replace(c,**{field:value})
    with pytest.raises(RecoveryDenied): use(c,sid,bearer)


@pytest.mark.parametrize("field",["grant","version","tenant","identity","email","generation","session","expiry"])
def test_live_context_revocation(admin,field):
    c,key,password=admin_intent(admin)
    sid,bearer=submit_login((c,key,password))
    sql,ident={
       "grant":("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",c.grant),
       "version":("UPDATE m42240.admin_role_grant SET revision=revision+1 WHERE id=%s",c.grant),
       "tenant":("UPDATE m42240.tenant SET active=false WHERE id=%s",c.tenant),
       "identity":("UPDATE m42240.identity SET active=false WHERE id=%s",c.actor),
       "email":("UPDATE m42240.identity SET email_verified=false WHERE id=%s",c.actor),
       "generation":("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s",c.actor),
       "session":("UPDATE m42240.session SET revoked=true WHERE id=%s",sid),
       "expiry":("UPDATE m42240.session SET expiry=0 WHERE id=%s",sid),
    }[field]
    with connect() as conn: conn.execute(sql,(ident,))
    with pytest.raises(RecoveryDenied): use(c,sid,bearer)


@pytest.mark.parametrize("field",["document","request","approval"])
def test_preliminary_context_revocation(preliminary,field):
    c,key,password=preliminary
    sid,bearer=submit_login(preliminary)
    with connect() as conn:
        if field=="document":
            conn.execute("UPDATE m42240.document SET published=false WHERE id=(SELECT document FROM m42240.request WHERE id=%s)",(c.request,))
        elif field=="request":
            conn.execute("UPDATE m42240.request SET state='MASTER_REVIEW' WHERE id=%s",(c.request,))
        else:
            conn.execute("UPDATE m42240.request SET previous_hash=%s WHERE id=%s",("f"*64,c.request))
    with pytest.raises(RecoveryDenied): use(c,sid,bearer)


def test_logout_isolated(admin):
    a=admin_intent(admin); b=admin_intent(admin,"TENANT_MEMBER")
    s1,t1=submit_login(a); s2,t2=submit_login(b)
    assert logout(a[0],s1,t1)=="SESSION_REVOKED"
    with pytest.raises(RecoveryDenied): use(a[0],s1,t1)
    assert use(b[0],s2,t2)=="ROLE_CONTEXT_SYNTHETIC_ONLY"


@pytest.mark.parametrize("flow",["reset","rotate"])
def test_recovery_revokes_all_scopes(admin,flow):
    a=admin_intent(admin); b=admin_intent(admin,"TENANT_MEMBER")
    s1,t1=submit_login(a); s2,t2=submit_login(b)
    req=command(admin) if flow=="reset" else request(admin,"ROTATE")
    run=reset_call if flow=="reset" else replace_call
    run(admin,req,"ISSUE");run(admin,req,"EXECUTE")
    for data,sid,bearer in ((a,s1,t1),(b,s2,t2)):
        with pytest.raises(RecoveryDenied): use(data[0],sid,bearer)
    with connect() as conn:
        assert conn.execute("SELECT revoked FROM m42240.session WHERE id IN (%s,%s)",(s1,s2)).fetchall()==[(True,),(True,)]


def test_parallel_same_nonce(admin):
    data=admin_intent(admin)
    barrier=Barrier(4,timeout=10)
    def attempt(_):
        barrier.wait()
        try: return submit_login(data)
        except RecoveryDenied: return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,range(4)))
    assert results.count(None)==3 and count(data[0].actor)==1


def test_cross_identity_nonce_collision(admin,preliminary):
    a=admin_intent(admin)
    b=(replace(preliminary[0],nonce=a[0].nonce),*preliminary[1:])
    barrier=Barrier(2,timeout=10)
    def attempt(data):
        barrier.wait()
        try: return submit_login(data)
        except RecoveryDenied: return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,(a,b)))
    assert results.count(None)==1 and count(a[0].actor)+count(b[0].actor)==1


def test_budget_and_invalid_proof(admin):
    c,key,password=admin_intent(admin)
    for _ in range(LIMIT+1):
        with pytest.raises(RecoveryDenied): issue(c,password,bytes(64))
    assert budget(c.actor)==0
    for _ in range(LIMIT):
        with pytest.raises(RecoveryDenied): issue(c,"incorrect-synthetic-password",key.sign(canonical(c)))
    assert budget(c.actor)==LIMIT
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"): submit_login((c,key,password))
    assert count(c.actor)==0


def test_budget_identity_wide(admin):
    a=admin_intent(admin); b=admin_intent(admin,"TENANT_MEMBER")
    for data in (a,b,a,b):
        c,key,_=data
        with pytest.raises(RecoveryDenied): issue(c,"incorrect-synthetic-password",key.sign(canonical(c)))
    assert budget(a[0].actor)==LIMIT
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"): submit_login(b)


def test_rollback(admin):
    c,key,password=admin_intent(admin)
    sig=key.sign(canonical(c));reserve(c,sig)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                issue_locked(conn,c,password,sig)
                raise RuntimeError("synthetic_rollback")
    assert count(c.actor)==0 and budget(c.actor)==1
    assert use(c,*submit_login((c,key,password)))=="ROLE_CONTEXT_SYNTHETIC_ONLY"


def test_foreign_key_alias(admin):
    c,key,password=admin_intent(admin)
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(public(key),admin[2]))
    with pytest.raises(RecoveryDenied,match="KEY_OWNERSHIP"): submit_login((c,key,password))
    assert count(c.actor)==0


def test_legacy_session_not_accepted(admin):
    c,key,password=admin_intent(admin)
    with connect() as conn:
        sid=conn.execute("SELECT id FROM m42240.session WHERE actor=%s AND role=%s",(c.actor,c.role)).fetchone()[0]
    with pytest.raises(RecoveryDenied): use(c,sid,"a"*64)


def test_gate(monkeypatch):
    monkeypatch.setenv("CI_M42370_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42370_DISPOSABLE_ONLY"): connect()


@pytest.mark.parametrize("field",["password","primary"])
def test_credential_change_without_generation(admin,field):
    c,key,password=admin_intent(admin)
    sid,bearer=submit_login((c,key,password))
    with connect() as conn:
        if field=="password":
            conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",
                         (HASHER.hash("different-synthetic-password"),c.actor))
        else:
            new=public(Ed25519PrivateKey.generate())
            conn.execute("UPDATE m42240.identity SET public_key=%s WHERE id=%s",(new,c.actor))
    with pytest.raises(RecoveryDenied): use(c,sid,bearer)


# M42380 regression: previous M42370 path stays historical/test-only.
def server_challenge(data):
    c,key,password=data
    return request_challenge(c,key.sign(challenge_request_message(c))),key,password


def server_login(data):
    c,key,password=data
    return redeem_challenge(c,password,key.sign(canonical(c)))


def claims(c):
    with connect() as conn:
        return conn.execute("SELECT count(*) FROM m42240.login_challenge_claim WHERE nonce=%s",(c.nonce,)).fetchone()[0]


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_m42380_server_origin(admin,role):
    data=admin_intent(admin,role)
    issued=server_challenge(data)
    c=issued[0]
    assert c.nonce!=data[0].nonce and c.expires<=data[0].expires
    assert use(c,*server_login(issued))=="ROLE_CONTEXT_SYNTHETIC_ONLY"
    assert claims(c)==1 and budget(c.actor)==1
    with pytest.raises(RecoveryDenied,match="M42380_REPLAY"): server_login(issued)
    assert budget(c.actor)==1 and count(c.actor)==1


def test_m42380_preliminary(preliminary):
    data=server_challenge(preliminary)
    assert use(data[0],*server_login(data))=="PRELIMINARY_STATUS_ONLY"


def test_m42380_master(enrolled):
    old,key,_,_,password=enrolled[0]
    with connect() as conn: now=db_now(conn)
    data=server_challenge((SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90),key,password))
    assert use(data[0],*server_login(data))=="ROLE_CONTEXT_SYNTHETIC_ONLY"


def test_m42380_no_client_nonce(admin):
    data=admin_intent(admin)
    with pytest.raises(RecoveryDenied,match="M42380_CHALLENGE"): server_login(data)
    assert budget(data[0].actor)==0 and count(data[0].actor)==0


@pytest.mark.parametrize("kind",["wrong_domain","invalid_signature","wrong_type"])
def test_m42380_bad_request_proof(admin,kind):
    c,key,_=admin_intent(admin)
    sig={"wrong_domain":key.sign(canonical(c)),"invalid_signature":bytes(64),"wrong_type":"x"*64}[kind]
    with pytest.raises(RecoveryDenied,match="M42380_REQUEST_PROOF"): request_challenge(c,sig)
    assert budget(c.actor)==0


def test_m42380_request_replay(admin):
    data=admin_intent(admin)
    server_challenge(data)
    with pytest.raises(RecoveryDenied,match="M42380_REQUEST_REPLAY"): server_challenge(data)


@pytest.mark.parametrize("field",["nonce","expires","tenant","grant","generation","revision","actor","role"])
def test_m42380_rebound_signed_challenge(admin,field):
    c,key,password=server_challenge(admin_intent(admin))
    value={"nonce":uuid4(),"expires":c.expires-1,"tenant":admin[4],"grant":admin[6],
           "generation":1,"revision":1,"actor":admin[2],"role":"TENANT_MEMBER"}[field]
    with pytest.raises(RecoveryDenied): server_login((replace(c,**{field:value}),key,password))
    assert claims(c)==0 and budget(c.actor)==0


def test_m42380_wrong_password_burns(admin):
    c,key,password=server_challenge(admin_intent(admin))
    with pytest.raises(RecoveryDenied,match="PASSWORD"): server_login((c,key,"incorrect-synthetic-password"))
    assert claims(c)==1 and budget(c.actor)==1 and count(c.actor)==0
    with pytest.raises(RecoveryDenied,match="M42380_REPLAY"): server_login((c,key,password))
    assert budget(c.actor)==1


def test_m42380_invalid_possession_no_charge(admin):
    c,key,password=server_challenge(admin_intent(admin))
    with pytest.raises(RecoveryDenied,match="PROOF"): redeem_challenge(c,password,bytes(64))
    assert claims(c)==0 and budget(c.actor)==0
    assert server_login((c,key,password))


def test_m42380_expiry(admin,monkeypatch):
    data=server_challenge(admin_intent(admin))
    c=data[0]
    with connect() as conn:
        deadline=conn.execute("SELECT deadline FROM m42240.login_challenge WHERE nonce=%s",(c.nonce,)).fetchone()[0]
    monkeypatch.setitem(globals(),"db_now",lambda conn:deadline)
    with pytest.raises(RecoveryDenied,match="M42380_CHALLENGE"): server_login(data)
    assert claims(c)==0 and budget(c.actor)==0


@pytest.mark.parametrize("field",["password","generation","grant","tenant"])
def test_m42380_stale_context(admin,field):
    data=server_challenge(admin_intent(admin))
    c=data[0]
    with connect() as conn:
        if field=="password":
            conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",(HASHER.hash("different-synthetic-password"),c.actor))
        elif field=="generation":
            conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1 WHERE actor=%s",(c.actor,))
        elif field=="grant":
            conn.execute("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",(c.grant,))
        else:
            conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(c.tenant,))
    with pytest.raises(RecoveryDenied): server_login(data)
    assert claims(c)==0 and budget(c.actor)==0


def test_m42380_concurrent_redemption(admin):
    data=server_challenge(admin_intent(admin))
    barrier=Barrier(4,timeout=10)
    def attempt(_):
        barrier.wait()
        try: return server_login(data)
        except RecoveryDenied: return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(attempt,range(4)))
    c=data[0]
    assert results.count(None)==3 and claims(c)==1 and count(c.actor)==1 and budget(c.actor)==1


def test_m42380_concurrent_request(admin):
    data=admin_intent(admin)
    barrier=Barrier(2,timeout=10)
    def attempt(_):
        barrier.wait()
        try: return server_challenge(data)
        except RecoveryDenied: return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,range(2)))
    assert results.count(None)==1


def test_m42380_issuance_limit_across_roles(admin):
    for i in range(CHALLENGE_LIMIT):
        server_challenge(admin_intent(admin,"TENANT_ADMIN" if i%2 else "TENANT_MEMBER"))
    with pytest.raises(RecoveryDenied,match="ISSUANCE_LIMIT"): server_challenge(admin_intent(admin))
    assert budget(admin[0])==0


def test_m42380_rollback(admin,monkeypatch):
    data=server_challenge(admin_intent(admin))
    c=data[0]
    original=issue_locked
    def fail(*args):
        original(*args)
        raise RuntimeError("synthetic_rollback")
    with monkeypatch.context() as patch:
        patch.setitem(globals(),"issue_locked",fail)
        with pytest.raises(RuntimeError,match="synthetic_rollback"): server_login(data)
    assert claims(c)==0 and budget(c.actor)==0 and count(c.actor)==0
    assert server_login(data)


def test_m42380_gate(admin,monkeypatch):
    data=admin_intent(admin)
    monkeypatch.setenv("CI_M42370_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="DISPOSABLE_ONLY"): server_challenge(data)


@pytest.fixture
def http_client():
    from fastapi.testclient import TestClient
    from app.m42390_http_session_candidate import create_ci_app
    with TestClient(create_ci_app(issue=request_challenge,redeem=redeem_challenge,
                    session_action=http_session_action),base_url="https://testserver") as client:
        yield client


def http_challenge(client,data):
    from app.m42390_http_session_candidate import intent_wire,intent_from_wire,PREFIX
    c,key,password=data
    r=client.post(PREFIX+"/challenge",json={"intent":intent_wire(c),
        "signature":key.sign(challenge_request_message(c)).hex()})
    assert r.status_code==201 and r.headers["cache-control"]=="no-store"
    assert set(r.json())=={"intent","mode"}
    return intent_from_wire(r.json()["intent"]),key,password


def http_login_body(data):
    from app.m42390_http_session_candidate import intent_wire
    c,key,password=data
    return {"intent":intent_wire(c),"password":password,"signature":key.sign(canonical(c)).hex()}


def http_login(client,data):
    r=client.post("/ci/m42390/login",json=http_login_body(data))
    assert r.status_code==201 and r.headers["cache-control"]=="no-store"
    assert set(r.json())=={"session","bearer","mode"}
    from uuid import UUID
    return UUID(r.json()["session"]),r.json()["bearer"]


def http_action_body(data,session,action="CONTEXT_READ",nonce=None):
    from app.m42390_http_session_candidate import intent_wire,session_proof
    c,key,_=data
    sid,bearer=session
    nonce=nonce or uuid4()
    return {"intent":intent_wire(c),"session":str(sid),"request_nonce":str(nonce),
            "signature":key.sign(session_proof(c,sid,bearer,nonce,action)).hex()}


def auth(session):
    return {"Authorization":"Bearer "+session[1]}


def denied(r,status=401):
    assert r.status_code==status
    assert r.json()=={"error":{400:"invalid_request",401:"denied",503:"unavailable"}[status]}
    assert r.headers["cache-control"]=="no-store"


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_m42390_http_lifecycle(http_client,admin,role):
    data=http_challenge(http_client,admin_intent(admin,role))
    session=http_login(http_client,data)
    body=http_action_body(data,session)
    r=http_client.post("/ci/m42390/context",json=body,headers=auth(session))
    assert r.json()=={"status":"ROLE_CONTEXT_SYNTHETIC_ONLY","mode":"SYNTHETIC_ONLY"}
    denied(http_client.post("/ci/m42390/context",json=body,headers=auth(session)))
    logout_body=http_action_body(data,session,"LOGOUT")
    assert http_client.post("/ci/m42390/logout",json=logout_body,headers=auth(session)).json()["status"]=="SESSION_REVOKED"
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


def test_m42390_preliminary(http_client,preliminary):
    data=http_challenge(http_client,preliminary)
    session=http_login(http_client,data)
    r=http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session))
    assert r.json()=={"status":"PRELIMINARY_STATUS_ONLY","mode":"SYNTHETIC_ONLY"}


def test_m42390_master(http_client,enrolled):
    old,key,_,_,password=enrolled[0]
    with connect() as conn: now=db_now(conn)
    data=http_challenge(http_client,(SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90),key,password))
    session=http_login(http_client,data)
    assert http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)).json()["status"]=="ROLE_CONTEXT_SYNTHETIC_ONLY"


def test_m42390_no_client_nonce(http_client,admin):
    denied(http_client.post("/ci/m42390/login",json=http_login_body(admin_intent(admin))))
    assert budget(admin[0])==0


def test_m42390_old_session(http_client,admin):
    data=admin_intent(admin)
    session=submit_login(data)
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


@pytest.mark.parametrize("field",["missing","duplicate","bad_signature","wrong_role","bool_revision","bad_uuid",
    "extra","oversize","bad_json","nan","bad_utf8","array","deep_json"])
def test_m42390_wire_rejection(http_client,admin,field):
    import json
    body=http_login_body(admin_intent(admin))
    if field=="missing": del body["password"]
    elif field=="bad_signature": body["signature"]="g"*128
    elif field=="wrong_role": body["intent"]["role"]="ROOT"
    elif field=="bool_revision": body["intent"]["revision"]=False
    elif field=="bad_uuid": body["intent"]["actor"]="not-a-uuid"
    elif field=="extra": body["tenant"]="injected"
    raw=json.dumps(body).encode()
    if field=="duplicate": raw=raw[:-1]+b',"password":"duplicate"}'
    elif field=="oversize": raw=b" "*4097
    elif field=="bad_json": raw=b"{"
    elif field=="nan": raw=b'{"intent":NaN}'
    elif field=="bad_utf8": raw=b'{"intent":"\xff"}'
    elif field=="array": raw=b"[]"
    elif field=="deep_json": raw=b"["*1500+b"]"*1500
    denied(http_client.post("/ci/m42390/login",content=raw,headers={"Content-Type":"application/json"}),400)
    assert budget(admin[0])==0


@pytest.mark.parametrize("kind",["query","cookie","origin","encoding","wrong_type","wrong_host","http","duplicate_type"])
def test_m42390_transport_shape(http_client,admin,kind):
    import json
    body=http_login_body(admin_intent(admin))
    url="/ci/m42390/login"
    headers=[("Content-Type","application/json")]
    if kind=="query": url+="?bearer=synthetic"
    elif kind=="cookie": headers.append(("Cookie","auth=synthetic"))
    elif kind=="origin": headers.append(("Origin","https://other.invalid"))
    elif kind=="encoding": headers.append(("Content-Encoding","gzip"))
    elif kind=="wrong_type": headers=[("Content-Type","text/plain")]
    elif kind=="wrong_host": headers.append(("Host","other.invalid"))
    elif kind=="http": url="http://testserver"+url
    elif kind=="duplicate_type": headers.append(("Content-Type","application/json"))
    denied(http_client.post(url,content=json.dumps(body),headers=headers),400)
    assert budget(admin[0])==0


@pytest.mark.parametrize("kind",["missing","bad_bearer","duplicate","wrong_signature","wrong_action",
    "wrong_nonce","wrong_session","wrong_tenant","wrong_role","wrong_actor"])
def test_m42390_request_binding(http_client,admin,kind):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    body=http_action_body(data,session)
    headers=auth(session)
    if kind=="missing": headers={}
    elif kind=="bad_bearer": headers={"Authorization":"Bearer "+"0"*64}
    elif kind=="duplicate": headers=list(headers.items())*2
    elif kind=="wrong_signature": body["signature"]="00"*64
    elif kind=="wrong_action": body=http_action_body(data,session,"LOGOUT")
    elif kind=="wrong_nonce": body["request_nonce"]=str(uuid4())
    elif kind=="wrong_session": body["session"]=str(uuid4())
    elif kind=="wrong_tenant": body["intent"]["tenant"]=str(admin[4])
    elif kind=="wrong_role": body["intent"]["role"]="TENANT_MEMBER"
    elif kind=="wrong_actor": body["intent"]["actor"]=str(admin[2])
    denied(http_client.post("/ci/m42390/context",json=body,headers=headers))
    assert http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)).status_code==200


def test_m42390_login_denial_no_leak(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    body=http_login_body(data)
    body["password"]="incorrect-synthetic-password"
    denied(http_client.post("/ci/m42390/login",json=body))
    denied(http_client.post("/ci/m42390/login",json=http_login_body(data)))
    assert claims(data[0])==1 and budget(admin[0])==1 and count(admin[0])==0


def test_m42390_parallel_request(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    nonce=uuid4()
    body=http_action_body(data,session,nonce=nonce)
    barrier=Barrier(4,timeout=10)
    def attempt(_):
        barrier.wait()
        return http_client.post("/ci/m42390/context",json=body,headers=auth(session)).status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(attempt,range(4)))==[200,401,401,401]


def test_m42390_revoked_context(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    with connect() as conn:
        conn.execute("UPDATE m42240.admin_role_grant SET revoked=true WHERE id=%s",(data[0].grant,))
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


@pytest.mark.parametrize("path",["/openapi.json","/docs","/redoc","/ci/m42390/financial","/ci/m42390/activate","/ci/m42390/context/"])
def test_m42390_no_extra_routes(http_client,path):
    r=http_client.post(path,json={})
    assert r.status_code==404 and r.headers["cache-control"]=="no-store"


def test_m42390_fail_closed(http_client,monkeypatch):
    monkeypatch.setenv("PIX_REAL","ON")
    denied(http_client.post("/ci/m42390/challenge",json={}),503)
    from app.m42390_http_session_candidate import create_ci_app
    with pytest.raises(RuntimeError,match="DISPOSABLE_ONLY"):
        create_ci_app(issue=request_challenge,redeem=redeem_challenge,session_action=http_session_action)


def test_m42390_internal_error(http_client,admin,monkeypatch):
    data=http_challenge(http_client,admin_intent(admin))
    def broken(*args): raise RuntimeError("synthetic-secret-never-return")
    from app.m42390_http_session_candidate import create_ci_app
    from fastapi.testclient import TestClient
    with TestClient(create_ci_app(issue=request_challenge,redeem=broken,session_action=http_session_action),
                    base_url="https://testserver") as client:
        denied(client.post("/ci/m42390/login",json=http_login_body(data)),503)


def test_m42390_claimed_but_unsuccessful_origin(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    body=http_login_body(data)
    body["password"]="incorrect-synthetic-password"
    denied(http_client.post("/ci/m42390/login",json=body))
    # Historical helper can mint a binding, but cannot attest successful challenge redemption.
    session=submit_login(data)
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


def test_m42390_request_rollback(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    body=http_action_body(data,session,"LOGOUT")
    from uuid import UUID
    nonce=UUID(body["request_nonce"])
    signature=bytes.fromhex(body["signature"])
    # Force a database error after claim insertion by rolling back an outer transaction
    # only in the fixture, then verify both state and proof remain usable.
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                verify_session(conn,data[0],session[0],session[1])
                conn.execute("INSERT INTO m42240.session_request_claim VALUES(%s,%s,'LOGOUT',%s)",
                             (session[0],nonce,db_now(conn)))
                conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(session[0],))
                raise RuntimeError("synthetic_rollback")
    assert len(signature)==64
    assert http_client.post("/ci/m42390/logout",json=body,headers=auth(session)).json()["status"]=="SESSION_REVOKED"


def test_m42400_bounded_http_pg_lifecycle(admin):
    from fastapi.testclient import TestClient
    from app.m42400_http_admission_candidate import create_bounded_ci_app, LIMITS, WINDOW_NS
    app=create_bounded_ci_app(issue=request_challenge,redeem=redeem_challenge,
                              session_action=http_session_action)
    # Freeze only the admission clock; database expiry and identity budgets remain real.
    tick=[0]
    app.admission.clock=lambda:tick[0]
    with TestClient(app,base_url="https://testserver") as client:
        data=http_challenge(client,admin_intent(admin))
        fresh=http_challenge(client,admin_intent(admin))
        assert budget(admin[0])==0 and claims(fresh[0])==0 and count(admin[0])==0
        session=http_login(client,data)
        # M42380 charges successful password verification too.
        assert budget(admin[0])==1 and claims(data[0])==1 and count(admin[0])==1
        for _ in range(LIMITS["login"][0]-1):
            denied(client.post("/ci/m42390/login",json={}),400)
        r=client.post("/ci/m42390/login",json=http_login_body(fresh))
        assert r.status_code==429 and r.json()=={"error":"busy"}
        assert r.headers["cache-control"]=="no-store"
        assert budget(admin[0])==1 and claims(data[0])==1
        assert claims(fresh[0])==0 and count(admin[0])==1
        assert client.post("/ci/m42390/context",json=http_action_body(data,session),
                           headers=auth(session)).status_code==200
        assert client.post("/ci/m42390/logout",json=http_action_body(data,session,"LOGOUT"),
                           headers=auth(session)).json()["status"]=="SESSION_REVOKED"
        denied(client.post("/ci/m42390/context",json=http_action_body(data,session),
                           headers=auth(session)))
        # A previously throttled, still valid challenge can be redeemed exactly once.
        tick[0]=WINDOW_NS
        second=http_login(client,fresh)
        assert second[0]!=session[0] and second[1]!=session[1]
        assert budget(admin[0])==2 and claims(fresh[0])==1 and count(admin[0])==2
        denied(client.post("/ci/m42390/login",json=http_login_body(fresh)))
        assert budget(admin[0])==2 and count(admin[0])==2
        denied(client.post("/ci/m42390/context",json=http_action_body(data,session),
                           headers=auth(session)))
        assert client.post("/ci/m42390/context",json=http_action_body(fresh,second),
                           headers=auth(second)).status_code==200


def m42410_toggle(conn,c,field,restore):
    if field=="grant":
        conn.execute("UPDATE m42240.admin_role_grant SET revoked=%s WHERE id=%s",(not restore,c.grant))
    elif field=="revision":
        conn.execute("UPDATE m42240.admin_role_grant SET revision=%s WHERE id=%s",(0 if restore else 1,c.grant))
    elif field=="tenant":
        conn.execute("UPDATE m42240.tenant SET active=%s WHERE id=%s",(restore,c.tenant))
    elif field=="identity":
        conn.execute("UPDATE m42240.identity SET active=%s WHERE id=%s",(restore,c.actor))
    elif field=="email":
        conn.execute("UPDATE m42240.identity SET email_verified=%s WHERE id=%s",(restore,c.actor))
    elif field=="generation":
        conn.execute("UPDATE m42240.authenticator_state SET generation=%s WHERE actor=%s",(0 if restore else 1,c.actor))
    elif field=="document":
        conn.execute("""UPDATE m42240.document SET published=%s WHERE id=
          (SELECT document FROM m42240.request WHERE id=%s)""",(restore,c.request))
    elif field=="request":
        conn.execute("UPDATE m42240.request SET state=%s WHERE id=%s",
                     ("APPROVED" if restore else "MASTER_REVIEW",c.request))
    else:
        raise AssertionError("unknown fixture field")


@pytest.mark.parametrize("field",["grant","revision","tenant","identity","email","generation"])
def test_m42410_no_session_or_challenge_resurrection(http_client,admin,field):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    pending=http_challenge(http_client,admin_intent(admin))
    for restore in (False,True):
        with connect() as conn:
            m42410_toggle(conn,data[0],field,restore)
        denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))
        denied(http_client.post("/ci/m42390/login",json=http_login_body(pending)))
        assert claims(pending[0])==0 and budget(data[0].actor)==1 and count(data[0].actor)==1
    fresh=http_challenge(http_client,admin_intent(admin))
    second=http_login(http_client,fresh)
    assert http_client.post("/ci/m42390/context",json=http_action_body(fresh,second),headers=auth(second)).status_code==200
    assert budget(data[0].actor)==2


@pytest.mark.parametrize("field",["document","request","tenant","identity","email"])
def test_m42410_preliminary_restored_context(http_client,preliminary,field):
    data=http_challenge(http_client,preliminary)
    session=http_login(http_client,data)
    pending=http_challenge(http_client,(replace(preliminary[0],nonce=uuid4()),*preliminary[1:]))
    # Even a change and reversal in one committed transaction advances history.
    with connect() as conn:
        with conn.transaction():
            m42410_toggle(conn,data[0],field,False)
            m42410_toggle(conn,data[0],field,True)
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))
    denied(http_client.post("/ci/m42390/login",json=http_login_body(pending)))
    assert claims(pending[0])==0 and budget(data[0].actor)==1
    fresh=http_challenge(http_client,(replace(preliminary[0],nonce=uuid4()),*preliminary[1:]))
    second=http_login(http_client,fresh)
    assert http_client.post("/ci/m42390/context",json=http_action_body(fresh,second),headers=auth(second)).json()["status"]=="PRELIMINARY_STATUS_ONLY"


def test_m42410_password_restore(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    pending=http_challenge(http_client,admin_intent(admin))
    with connect() as conn:
        before=conn.execute("SELECT password_hash FROM m42240.identity WHERE id=%s",(data[0].actor,)).fetchone()[0]
        conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",
                     (HASHER.hash("other-synthetic-password"),data[0].actor))
        conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",(before,data[0].actor))
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))
    denied(http_client.post("/ci/m42390/login",json=http_login_body(pending)))
    assert claims(pending[0])==0 and budget(data[0].actor)==1


def test_m42410_other_tenant_isolated(http_client,admin):
    a=http_challenge(http_client,admin_intent(admin))
    b=http_challenge(http_client,admin_intent(admin,"TENANT_MEMBER"))
    s1=http_login(http_client,a); s2=http_login(http_client,b)
    with connect() as conn:
        m42410_toggle(conn,a[0],"tenant",False)
        m42410_toggle(conn,a[0],"tenant",True)
    denied(http_client.post("/ci/m42390/context",json=http_action_body(a,s1),headers=auth(s1)))
    assert http_client.post("/ci/m42390/context",json=http_action_body(b,s2),headers=auth(s2)).status_code==200


def test_m42410_rollback_and_noop_preserve_context(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    pending=http_challenge(http_client,admin_intent(admin))
    with connect() as conn:
        before=context_epochs(conn,[("tenant",data[0].tenant)])
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                m42410_toggle(conn,data[0],"tenant",False)
                raise RuntimeError("synthetic_rollback")
        m42410_toggle(conn,data[0],"tenant",True)
        assert context_epochs(conn,[("tenant",data[0].tenant)])==before
    assert http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)).status_code==200
    http_login(http_client,pending)


def test_m42410_master_restore(http_client,enrolled):
    old,key,_,_,password=enrolled[0]
    with connect() as conn: now=db_now(conn)
    raw=SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90)
    data=http_challenge(http_client,(raw,key,password))
    session=http_login(http_client,data)
    pending=http_challenge(http_client,(replace(raw,nonce=uuid4()),key,password))
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET master=false WHERE id=%s",(raw.actor,))
        conn.execute("UPDATE m42240.identity SET master=true WHERE id=%s",(raw.actor,))
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))
    denied(http_client.post("/ci/m42390/login",json=http_login_body(pending)))
    assert claims(pending[0])==0


@pytest.mark.parametrize("field",["revoked","expiry","bearer_digest","role"])
def test_m42410_session_row_cannot_restore(http_client,admin,field):
    from psycopg.errors import RaiseException
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    sid=session[0]
    with connect() as conn:
        if field=="revoked":
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(sid,))
            query="UPDATE m42240.session SET revoked=false WHERE id=%s"
        elif field=="expiry":
            conn.execute("UPDATE m42240.session SET expiry=0 WHERE id=%s",(sid,))
            query="UPDATE m42240.session SET expiry=1 WHERE id=%s"
        elif field=="bearer_digest":
            query="UPDATE m42240.session SET bearer_digest=repeat('f',64) WHERE id=%s"
        else:
            query="UPDATE m42240.session SET role='MASTER' WHERE id=%s"
        with pytest.raises(RaiseException,match="M42410_SESSION_IMMUTABLE"):
            with conn.transaction():
                conn.execute(query,(sid,))
    r=http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session))
    if field in ("revoked","expiry"): denied(r)
    else: assert r.status_code==200


def test_m42410_concurrent_restoration(http_client,admin):
    from threading import Event
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    body=http_action_body(data,session)
    started=Event()
    def attempt():
        started.set()
        return http_client.post("/ci/m42390/context",json=body,headers=auth(session))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with connect() as conn:
            with conn.transaction():
                m42410_toggle(conn,data[0],"tenant",False)
                m42410_toggle(conn,data[0],"tenant",True)
                future=pool.submit(attempt)
                assert started.wait(5)
        denied(future.result(timeout=10))


def m42420_history(conn,kind,obj):
    return conn.execute("""SELECT epoch FROM m42240.context_epoch_event
        WHERE kind=%s AND object_id=%s ORDER BY epoch""",(kind,obj)).fetchall()


def test_m42420_transactional_history(admin):
    obj=admin[3]
    with connect() as conn:
        assert m42420_history(conn,"tenant",obj)==[(1,)]
        m42410_toggle(conn,admin_intent(admin)[0],"tenant",False)
        m42410_toggle(conn,admin_intent(admin)[0],"tenant",True)
        assert m42420_history(conn,"tenant",obj)==[(1,),(2,),(3,)]
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(obj,))
                assert m42420_history(conn,"tenant",obj)[-1]==(4,)
                raise RuntimeError("synthetic_rollback")
        conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(obj,))
        assert m42420_history(conn,"tenant",obj)==[(1,),(2,),(3,)]
        assert context_epochs(conn,[("tenant",obj)])=="3"


@pytest.mark.parametrize("mutation",["rewind","skip","rename","delete","truncate","event_update",
                                    "event_delete","event_truncate"])
def test_m42420_head_and_history_mutation(admin,mutation):
    from psycopg.errors import RaiseException,InsufficientPrivilege
    obj=admin[3]
    queries={
        "rewind":"UPDATE m42240.context_epoch SET epoch=epoch-1 WHERE kind='tenant' AND object_id=%s",
        "skip":"UPDATE m42240.context_epoch SET epoch=epoch+2 WHERE kind='tenant' AND object_id=%s",
        "rename":"UPDATE m42240.context_epoch SET object_id=gen_random_uuid() WHERE kind='tenant' AND object_id=%s",
        "delete":"DELETE FROM m42240.context_epoch WHERE kind='tenant' AND object_id=%s",
        "truncate":"TRUNCATE m42240.context_epoch CASCADE",
        "event_update":"UPDATE m42240.context_epoch_event SET epoch=100 WHERE kind='tenant' AND object_id=%s",
        "event_delete":"DELETE FROM m42240.context_epoch_event WHERE kind='tenant' AND object_id=%s",
        "event_truncate":"TRUNCATE m42240.context_epoch_event",
    }
    with connect() as conn:
        conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(obj,))
        conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(obj,))
        before=m42420_history(conn,"tenant",obj)
        query=queries[mutation]
        with pytest.raises((RaiseException,InsufficientPrivilege)):
            with conn.transaction():
                conn.execute(query,(obj,) if "%s" in query else ())
        assert m42420_history(conn,"tenant",obj)==before
        assert context_epochs(conn,[("tenant",obj)])=="3"


def test_m42420_unmatched_history_fails_closed(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    pending=http_challenge(http_client,admin_intent(admin))
    with connect() as conn:
        conn.execute("""INSERT INTO m42240.context_epoch_event(kind,object_id,epoch)
          VALUES('tenant',%s,100)""",(data[0].tenant,))
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))
    denied(http_client.post("/ci/m42390/login",json=http_login_body(pending)))
    assert claims(pending[0])==0 and budget(data[0].actor)==1
    with connect() as conn:
        with pytest.raises(RecoveryDenied,match="M42420_EPOCH_HISTORY"):
            context_epochs(conn,[("tenant",uuid4())])


def m42420_revocation_count(conn,sid):
    return conn.execute("SELECT count(*) FROM m42240.session_revocation_event WHERE session_id=%s",(sid,)).fetchone()[0]


def test_m42420_revocation_atomic_and_idempotent(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    sid=session[0]
    with connect() as conn:
        assert m42420_revocation_count(conn,sid)==0
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(sid,))
                assert m42420_revocation_count(conn,sid)==1
                raise RuntimeError("synthetic_rollback")
        assert m42420_revocation_count(conn,sid)==0
    body=http_action_body(data,session,"LOGOUT")
    assert http_client.post("/ci/m42390/logout",json=body,headers=auth(session)).status_code==200
    denied(http_client.post("/ci/m42390/logout",json=body,headers=auth(session)))
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(sid,))
        assert m42420_revocation_count(conn,sid)==1


@pytest.mark.parametrize("operation",["UPDATE","DELETE","TRUNCATE","TRUNCATE_ALL","TRUNCATE_CASCADE"])
def test_m42420_revocation_history_append_only(http_client,admin,operation):
    from psycopg.errors import InsufficientPrivilege, FeatureNotSupported
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    sid=session[0]
    assert http_client.post("/ci/m42390/logout",json=http_action_body(data,session,"LOGOUT"),
                            headers=auth(session)).status_code==200
    query={"UPDATE":"UPDATE m42240.session_revocation_event SET recorded_at=clock_timestamp() WHERE session_id=%s",
           "DELETE":"DELETE FROM m42240.session_revocation_event WHERE session_id=%s",
           "TRUNCATE":"TRUNCATE m42240.session_revocation_event",
           "TRUNCATE_ALL":"TRUNCATE m42240.session_revocation_event,m42240.m42500_revocation_outbox,m42240.m42500_publication_ack,m42240.m42510_publication_plan,m42240.m42510_publication_receipt",
           "TRUNCATE_CASCADE":"TRUNCATE m42240.session_revocation_event CASCADE"}[operation]
    with connect() as conn:
        # PostgreSQL rejects single-table TRUNCATE on the new FK before
        # firing triggers. Explicit all-table/CASCADE attempts MUST still
        # reach the existing append-only guard, not merely the FK.
        error = FeatureNotSupported if operation=="TRUNCATE" else InsufficientPrivilege
        message = "cannot truncate a table referenced in a foreign key constraint" if operation=="TRUNCATE" else "M42250_AUDIT_APPEND_ONLY"
        with pytest.raises(error,match=message):
            with conn.transaction():
                conn.execute(query,(sid,) if "%s" in query else ())
        assert m42420_revocation_count(conn,sid)==1
        assert conn.execute("SELECT count(*) FROM m42240.m42500_revocation_outbox WHERE session_id=%s",(sid,)).fetchone()==(1,)
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


def test_m42420_recovery_revokes_with_history(http_client,admin):
    a=http_challenge(http_client,admin_intent(admin))
    b=http_challenge(http_client,admin_intent(admin,"TENANT_MEMBER"))
    s1=http_login(http_client,a); s2=http_login(http_client,b)
    req=command(admin)
    reset_call(admin,req,"ISSUE");reset_call(admin,req,"EXECUTE")
    with connect() as conn:
        for sid,_ in (s1,s2):
            assert m42420_revocation_count(conn,sid)==1
    for data,session in ((a,s1),(b,s2)):
        denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


@pytest.mark.parametrize("index",[0,1])
def test_m42420_existing_login_acl(index):
    import psycopg
    from psycopg.conninfo import make_conninfo
    from m42250_master_security_disposable import ROLES
    login,password,role=ROLES[index]
    tables=("context_epoch","context_epoch_event","session_revocation_event",
            "scoped_session_binding","login_challenge_session","session_request_claim",
            "login_challenge","login_challenge_claim","scoped_session_budget","m42490_receipt",
            "m42500_issuance_pin","m42500_issuance_receipt","m42500_revocation_outbox","m42500_publication_ack",
            "m42510_publication_plan","m42510_publication_receipt")
    functions=("guard_epoch_head","record_epoch_event","record_session_revocation",
               "bump_context_epoch","guard_session_monotonic","m42500_enqueue_revocation")
    # Resolve OIDs in the already attested disposable owner connection.
    # Name-based privilege introspection under a NOINHERIT login itself
    # requires schema USAGE. Never grant that privilege just to run a test.
    with connect() as owner:
        assert owner.info.dbname=="fr_m40700_disposable_ci"
        table_oids={t:owner.execute("SELECT %s::regclass::oid",("m42240."+t,)).fetchone()[0]
                    for t in tables}
        function_oids={fn:owner.execute("SELECT %s::regprocedure::oid",
                       ("m42240."+fn+"()",)).fetchone()[0] for fn in functions}
        assert len(set(table_oids.values()))==len(tables)
        assert len(set(function_oids.values()))==len(functions)
    dsn=make_conninfo(os.environ["CI_M40700_DATABASE_URL"],user=login,password=password)
    with psycopg.connect(dsn,autocommit=True,connect_timeout=5) as conn:
        assert conn.execute("SELECT current_database(),session_user,current_user").fetchone()==(
            "fr_m40700_disposable_ci",login,login)
        for effective in (login,role):
            if effective==role:
                conn.execute("SET ROLE "+role)
            assert conn.execute("SELECT session_user,current_user").fetchone()==(login,effective)
            assert conn.execute("""SELECT rolsuper,rolbypassrls,rolcreaterole
                 FROM pg_roles WHERE rolname=current_user""").fetchone()==(False,False,False)
            assert conn.execute("SELECT has_schema_privilege(current_user,'m42240','USAGE')").fetchone()==(
                effective==role,)
            assert conn.execute("SELECT has_schema_privilege(current_user,'m42240','CREATE')").fetchone()==(False,)
            for table,oid in table_oids.items():
                for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE","TRIGGER","REFERENCES","MAINTAIN"):
                    assert conn.execute("SELECT has_table_privilege(current_user,%s::oid,%s)",
                        (oid,privilege)).fetchone()==(False,)
                for sql in ("SELECT * FROM m42240."+table,
                            "DELETE FROM m42240."+table+" WHERE false",
                            "TRUNCATE m42240."+table):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        conn.execute(sql)
            for fn,oid in function_oids.items():
                assert conn.execute("SELECT has_function_privilege(current_user,%s::oid,'EXECUTE')",
                    (oid,)).fetchone()==(False,)
            for sql in ("ALTER TABLE m42240.session DISABLE TRIGGER ALL",
                        "SET ROLE m40650_owner"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(sql)
        conn.execute("RESET ROLE")
        assert conn.execute("SELECT current_user").fetchone()==(login,)


def test_m42420_concurrent_epoch_history(admin):
    obj=admin[3]
    barrier=Barrier(4,timeout=10)
    def work(_):
        with connect() as conn:
            barrier.wait()
            conn.execute("UPDATE m42240.tenant SET active=NOT active WHERE id=%s",(obj,))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work,range(4)))
    with connect() as conn:
        assert m42420_history(conn,"tenant",obj)==[(1,),(2,),(3,),(4,),(5,)]
        assert context_epochs(conn,[("tenant",obj)])=="5"
        assert conn.execute("SELECT active FROM m42240.tenant WHERE id=%s",(obj,)).fetchone()==(True,)


# M42430: independent synthetic verifier consumes actual disposable SQL rows.
def m42430_export(conn,scope):
    from app.m42430_security_evidence_candidate import Event,MAX_EVENTS
    if scope.kind=="session_revocation":
        rows=conn.execute("""SELECT 1,(extract(epoch from recorded_at)*1000000)::bigint
          FROM m42240.session_revocation_event WHERE session_id=%s""",(scope.object_id,)).fetchall()
    else:
        rows=conn.execute("""SELECT epoch,(extract(epoch from recorded_at)*1000000)::bigint
          FROM m42240.context_epoch_event WHERE kind=%s AND object_id=%s
          ORDER BY epoch LIMIT %s""",(scope.kind,scope.object_id,MAX_EVENTS+1)).fetchall()
    return tuple(Event(*row) for row in rows)


def m42430_sign(key,scope,rows):
    from app.m42430_security_evidence_candidate import snapshot,anchor_message,SignedAnchor
    a=snapshot(scope,rows)
    return SignedAnchor(a,key.sign(anchor_message(a)))


def test_m42430_actual_epoch_extension_and_restore_detection(admin):
    from app.m42430_security_evidence_candidate import Scope,verify_continuity,EvidenceDenied
    key=Ed25519PrivateKey.generate()
    scope=Scope(uuid4(),"tenant",admin[3])
    with connect() as conn:
        before=m42430_export(conn,scope)
        previous=m42430_sign(key,scope,before)
        conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(scope.object_id,))
        conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(scope.object_id,))
        rows=m42430_export(conn,scope)
    current=m42430_sign(key,scope,rows)
    assert len(before)==1 and len(rows)==3
    assert verify_continuity(scope,rows,previous,current,public(key))==current.anchor
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        verify_continuity(scope,before,current,previous,public(key))
    with pytest.raises(EvidenceDenied,match="LENGTH"):
        verify_continuity(scope,before,previous,current,public(key))


def test_m42430_actual_revocation_evidence(http_client,admin):
    from app.m42430_security_evidence_candidate import Scope,verify_continuity,EvidenceDenied
    key=Ed25519PrivateKey.generate()
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    scope=Scope(uuid4(),"session_revocation",session[0])
    with connect() as conn:
        assert m42430_export(conn,scope)==()
        previous=m42430_sign(key,scope,())
    assert http_client.post("/ci/m42390/logout",json=http_action_body(data,session,"LOGOUT"),
                            headers=auth(session)).status_code==200
    with connect() as conn:
        rows=m42430_export(conn,scope)
    current=m42430_sign(key,scope,rows)
    assert len(rows)==1
    assert verify_continuity(scope,rows,previous,current,public(key))==current.anchor
    with pytest.raises(EvidenceDenied,match="LENGTH"):
        verify_continuity(scope,(),previous,current,public(key))
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


def test_m42430_concurrent_committed_history(admin):
    from app.m42430_security_evidence_candidate import Scope,verify_continuity
    key=Ed25519PrivateKey.generate()
    scope=Scope(uuid4(),"tenant",admin[3])
    with connect() as conn:
        previous=m42430_sign(key,scope,m42430_export(conn,scope))
    barrier=Barrier(4,timeout=10)
    def work(_):
        with connect() as conn:
            barrier.wait()
            conn.execute("UPDATE m42240.tenant SET active=NOT active WHERE id=%s",(scope.object_id,))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work,range(4)))
    with connect() as conn:
        rows=m42430_export(conn,scope)
    assert len(rows)==5
    assert verify_continuity(scope,rows,previous,m42430_sign(key,scope,rows),public(key)).count==5


def test_m42440_actual_revocation_witness_and_rollback(http_client,admin):
    from app.m42430_security_evidence_candidate import Scope,EvidenceDenied
    from app.m42440_anchor_freshness_candidate import FreshnessVerifier,witness_message
    anchor_key,witness_key=Ed25519PrivateKey.generate(),Ed25519PrivateKey.generate()
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    scope=Scope(uuid4(),"session_revocation",session[0])
    with connect() as conn:
        empty=m42430_export(conn,scope)
    old=m42430_sign(anchor_key,scope,empty)
    verifier=FreshnessVerifier(scope,public(anchor_key),public(witness_key),old)
    challenge=verifier.begin()
    assert http_client.post("/ci/m42390/logout",json=http_action_body(data,session,"LOGOUT"),
                            headers=auth(session)).status_code==200
    with connect() as conn:
        rows=m42430_export(conn,scope)
    latest=m42430_sign(anchor_key,scope,rows)
    proof=witness_key.sign(witness_message(challenge,latest))
    assert verifier.accept(challenge,rows,latest,proof).count==1
    challenge=verifier.begin()
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        verifier.accept(challenge,empty,old,witness_key.sign(witness_message(challenge,old)))
    assert verifier.latest()==latest
    denied(http_client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


# M42490: same disposable database, same existing locks and synthetic authority.
# No operational DDL. The receipt is committed with the M42390 claim/action.
DDL += """
CREATE TABLE m42240.m42490_receipt(
 session_id uuid NOT NULL, nonce uuid NOT NULL,
 proof_digest bytea NOT NULL CHECK(octet_length(proof_digest)=32),
 pin_digest bytea NOT NULL CHECK(octet_length(pin_digest)=32),
 result text NOT NULL CHECK(result IN ('SESSION_REVOKED','PRELIMINARY_STATUS_ONLY','ROLE_CONTEXT_SYNTHETIC_ONLY')),
 PRIMARY KEY(session_id,nonce),
 FOREIGN KEY(session_id,nonce) REFERENCES m42240.session_request_claim(session_id,nonce)
);
REVOKE ALL ON m42240.m42490_receipt FROM PUBLIC,m40680_auth,m40650_app,
 m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42490_receipt_rows BEFORE UPDATE OR DELETE ON m42240.m42490_receipt
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42490_receipt_truncate BEFORE TRUNCATE ON m42240.m42490_receipt
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def m42490_action(evidence,c,sid,bearer,nonce,action,signature,*,before_commit=None,after_commit=None):
    from app.m42430_security_evidence_candidate import EvidenceDenied
    from app.m42490_locked_evidence_candidate import receipt_digest,pin_digest
    from app.m42390_http_session_candidate import gate as http_gate
    http_gate()
    try:
        proof=receipt_digest(evidence.pin,c,sid,bearer,nonce,action,signature)
        with connect() as conn:
            with conn.transaction():
                # Existing identity/tenant/grant/document/session locks survive
                # until this transaction commits, including HTTP proof/claim.
                verify_session(conn,c,sid,bearer)
                _,_,_,keys=context(conn,c,include_keys=True)
                export=lambda scope: m42430_export(conn,scope)
                evidence.verify(keys,sid,export)
                result=http_session_action_locked(conn,c,sid,bearer,nonce,action,signature)
                evidence.verify(keys,sid,export,logout_post=action=="LOGOUT")
                conn.execute("INSERT INTO m42240.m42490_receipt VALUES(%s,%s,%s,%s,%s)",
                             (sid,nonce,proof,pin_digest(evidence.pin),result))
                if before_commit is not None:
                    before_commit()
                if db_now(conn)>=c.expires:
                    raise RecoveryDenied("M42490_EXPIRED")
        if after_commit is not None:
            after_commit()
        return result
    except EvidenceDenied:
        raise RecoveryDenied("M42490_TRUST_DENIED") from None


def m42490_reconcile(evidence,c,sid,bearer,nonce,action,signature):
    """Internal evidence lookup only. Never replays the action or returns a bearer."""
    from app.m42490_locked_evidence_candidate import receipt_digest,pin_digest
    from app.m42390_http_session_candidate import gate as http_gate
    http_gate()
    proof=receipt_digest(evidence.pin,c,sid,bearer,nonce,action,signature)
    with connect() as conn:
        row=conn.execute("""SELECT r.proof_digest,r.pin_digest,r.result,q.action
            FROM m42240.m42490_receipt r JOIN m42240.session_request_claim q
            USING(session_id,nonce) WHERE r.session_id=%s AND r.nonce=%s""",(sid,nonce)).fetchone()
    if row is None:
        # Absence is not a proof that an uncertain transaction aborted.
        return "UNKNOWN"
    if row[:2]!=(proof,pin_digest(evidence.pin)) or row[3]!=action:
        raise RecoveryDenied("M42490_RECEIPT_MISMATCH")
    return "COMMITTED_EVIDENCE_ONLY"


def m42490_fixture(data,session):
    from app.m42430_security_evidence_candidate import Scope,_scope
    from app.m42450_trust_state_candidate import TrustState,state_digest
    from app.m42460_trust_journal_candidate import Journal,JournaledTrustStore
    from app.m42490_locked_evidence_candidate import Binding,LockedPin,LockedEvidence
    from test_m42460_trust_journal_candidate import MemoryBackend,MemoryWitness,pub
    c,_,_=data
    sid,bearer=session
    deployment=uuid4()
    stores,authorities={},{}
    with connect() as conn:
        with conn.transaction():
            verify_session(conn,c,sid,bearer)
            _,_,_,keys=context(conn,c,include_keys=True)
            scopes=tuple(sorted(tuple(Scope(deployment,k,o) for k,o in keys)
                                +(Scope(deployment,"session_revocation",sid),),key=_scope))
            for scope in scopes:
                a,w,floor=(Ed25519PrivateKey.generate() for _ in range(3))
                rows=m42430_export(conn,scope)
                state=TrustState(scope,0,pub(a),pub(w),m42430_sign(a,scope,rows),(pub(a),pub(w)))
                raw=MemoryBackend(scope,Journal(state_digest(state),state))
                witness=MemoryWitness(raw,floor)
                store=JournaledTrustStore(scope,state_digest(state),raw,witness,pub(floor))
                stores[scope]=store
                authorities[scope.kind]=(scope,a,w,floor,raw,witness,store)
    # Test-only provisioning of an independent pin. No automatic production
    # signing of SQL state, no re-pinning of an existing session.
    pin=LockedPin(deployment,sid,tuple(Binding(scope,store._digest(store.inspect(scope)))
                                      for scope,store in stores.items()))
    return LockedEvidence(stores,pin),authorities


def m42490_params(data,session,action="CONTEXT_READ",nonce=None):
    from app.m42390_http_session_candidate import session_proof
    c,key,_=data
    sid,bearer=session
    nonce=nonce or uuid4()
    return c,sid,bearer,nonce,action,key.sign(session_proof(c,sid,bearer,nonce,action))


def m42490_counts(sid,nonce):
    with connect() as conn:
        return tuple(conn.execute("SELECT count(*) FROM m42240."+table+
              " WHERE session_id=%s AND nonce=%s",(sid,nonce)).fetchone()[0]
              for table in ("session_request_claim","m42490_receipt"))


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_m42490_http_and_receipt_atomic(http_client,admin,role):
    from fastapi.testclient import TestClient
    from app.m42390_http_session_candidate import create_ci_app
    data=http_challenge(http_client,admin_intent(admin,role))
    session=http_login(http_client,data)
    evidence,_=m42490_fixture(data,session)
    params=m42490_params(data,session)
    app=create_ci_app(issue=request_challenge,redeem=redeem_challenge,
                      session_action=lambda *args:m42490_action(evidence,*args))
    with TestClient(app,base_url="https://testserver") as client:
        body=http_action_body(data,session,nonce=params[3])
        assert client.post("/ci/m42390/context",json=body,headers=auth(session)).status_code==200
        denied(client.post("/ci/m42390/context",json=body,headers=auth(session)))
        assert m42490_counts(session[0],params[3])==(1,1)
        assert m42490_reconcile(evidence,*params)=="COMMITTED_EVIDENCE_ONLY"
        logout=m42490_params(data,session,"LOGOUT")
        assert client.post("/ci/m42390/logout",json=http_action_body(data,session,"LOGOUT",logout[3]),
                           headers=auth(session)).status_code==200
        assert m42490_reconcile(evidence,*logout)=="COMMITTED_EVIDENCE_ONLY"
        denied(client.post("/ci/m42390/context",json=http_action_body(data,session),headers=auth(session)))


def test_m42490_preliminary_and_master(http_client,preliminary,enrolled):
    old,key,_,_,password=enrolled[0]
    with connect() as conn: now=db_now(conn)
    for initial in (preliminary,(SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90),key,password)):
        data=http_challenge(http_client,initial)
        session=http_login(http_client,data)
        evidence,_=m42490_fixture(data,session)
        params=m42490_params(data,session)
        result=m42490_action(evidence,*params)
        assert result==("PRELIMINARY_STATUS_ONLY" if data[0].role=="PRELIMINARY" else "ROLE_CONTEXT_SYNTHETIC_ONLY")
        assert m42490_reconcile(evidence,*params)=="COMMITTED_EVIDENCE_ONLY"


@pytest.mark.parametrize("mode",["down","replay","bad","quarantine","pending","new_head"])
def test_m42490_independent_evidence_denial(http_client,admin,mode):
    from app.m42460_trust_journal_candidate import Intent
    from app.m42450_trust_state_candidate import state_digest
    from app.m42470_incident_recovery_candidate import RecoveryPolicy,IncidentController,quarantine_message
    from test_m42460_trust_journal_candidate import pub
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    evidence,authorities=m42490_fixture(data,session)
    scope,a,w,floor,raw,witness,store=authorities["tenant"]
    record=store.inspect(scope)
    if mode in ("down","replay","bad"):
        witness.mode=mode
    elif mode=="quarantine":
        keys=tuple(Ed25519PrivateKey.generate() for _ in range(3))
        policy=RecoveryPolicy(*(pub(k) for k in keys))
        incident,e=sha256(b"incident").digest(),sha256(b"evidence").digest()
        msg=quarantine_message(record,policy,pub(floor),incident,e)
        IncidentController(store,policy).quarantine(scope,store._digest(record),incident,e,
                                                   tuple(k.sign(msg) for k in keys))
    else:
        new=replace(record.state,revision=record.state.revision+1)
        if mode=="pending":
            raw.record=raw.latest=replace(record,pending=Intent(sha256(b"intent").digest(),
                                      state_digest(record.state),new))
        else:
            assert store.compare_and_swap(scope,state_digest(record.state),new)
    params=m42490_params(data,session)
    with pytest.raises(RecoveryDenied):
        m42490_action(evidence,*params)
    assert m42490_counts(session[0],params[3])==(0,0)


def test_m42490_history_mismatch_even_with_valid_witness(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    evidence,authorities=m42490_fixture(data,session)
    scope,a,w,floor,raw,witness,store=authorities["tenant"]
    # Independently signed but false event timestamp: valid signature, wrong SQL history.
    from app.m42430_security_evidence_candidate import Event
    from app.m42450_trust_state_candidate import TrustState,state_digest
    from app.m42460_trust_journal_candidate import Journal
    from app.m42490_locked_evidence_candidate import Binding,LockedEvidence
    record=store.inspect(scope)
    forged=replace(record.state,head=m42430_sign(a,scope,(Event(1,0),)))
    # Construct a test-only independent registry with a mismatched anchor.
    from app.m42460_trust_journal_candidate import JournaledTrustStore
    from test_m42460_trust_journal_candidate import MemoryBackend,MemoryWitness,pub
    raw=MemoryBackend(scope,Journal(state_digest(forged),forged))
    fake=JournaledTrustStore(scope,state_digest(forged),raw,MemoryWitness(raw,floor),pub(floor))
    stores=dict(evidence._stores);stores[scope]=fake
    pin=replace(evidence.pin,bindings=tuple(Binding(b.scope,fake._digest(fake.inspect(scope)))
         if b.scope==scope else b for b in evidence.pin.bindings))
    params=m42490_params(data,session)
    with pytest.raises(RecoveryDenied,match="TRUST_DENIED"):
        m42490_action(LockedEvidence(stores,pin),*params)
    assert m42490_counts(session[0],params[3])==(0,0)


@pytest.mark.parametrize("stage",["before","after"])
def test_m42490_uncertain_commit_reconcile(http_client,admin,stage):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    evidence,_=m42490_fixture(data,session)
    params=m42490_params(data,session,"LOGOUT")
    def broken():
        raise OSError("synthetic response loss")
    with pytest.raises(OSError):
        m42490_action(evidence,*params,**{stage+"_commit":broken})
    assert m42490_counts(session[0],params[3])==((0,0) if stage=="before" else (1,1))
    assert m42490_reconcile(evidence,*params)==("UNKNOWN" if stage=="before" else "COMMITTED_EVIDENCE_ONLY")
    with connect() as conn:
        assert m42420_revocation_count(conn,session[0])==(0 if stage=="before" else 1)
    if stage=="after":
        with pytest.raises(RecoveryDenied):
            m42490_action(evidence,*params)
        wrong=tuple(params[:-1])+(bytes(64),)
        with pytest.raises(RecoveryDenied,match="RECEIPT_MISMATCH"):
            m42490_reconcile(evidence,*wrong)


def test_m42490_database_lock_blocks_competing_writer(http_client,admin):
    import psycopg
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    evidence,_=m42490_fixture(data,session)
    params=m42490_params(data,session)
    def writer():
        with connect() as conn:
            with conn.transaction():
                conn.execute("SET LOCAL lock_timeout='200ms'")
                conn.execute("UPDATE m42240.tenant SET active=false WHERE id=%s",(data[0].tenant,))
    def inside():
        with ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(psycopg.errors.LockNotAvailable):
                pool.submit(writer).result(timeout=5)
    assert m42490_action(evidence,*params,before_commit=inside)=="ROLE_CONTEXT_SYNTHETIC_ONLY"
    assert m42490_counts(session[0],params[3])==(1,1)
    writer()
    with connect() as conn:
        conn.execute("UPDATE m42240.tenant SET active=true WHERE id=%s",(data[0].tenant,))
    with pytest.raises(RecoveryDenied):
        m42490_action(evidence,*m42490_params(data,session))


def test_m42490_concurrent_nonce_exactly_one_commit(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    session=http_login(http_client,data)
    evidence,_=m42490_fixture(data,session)
    params=m42490_params(data,session)
    barrier=Barrier(4,timeout=10)
    def work(_):
        barrier.wait()
        try:
            return m42490_action(evidence,*params)
        except RecoveryDenied:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(work,range(4))).count("ROLE_CONTEXT_SYNTHETIC_ONLY")==1
    assert m42490_counts(session[0],params[3])==(1,1)


# M42500: same PG18 disposable fixture; no production schema or service.
DDL += """
CREATE TABLE m42240.m42500_issuance_pin(
 nonce uuid PRIMARY KEY REFERENCES m42240.login_challenge,
 session_id uuid NOT NULL UNIQUE, binding bytea NOT NULL CHECK(octet_length(binding)=32)
);
CREATE TABLE m42240.m42500_issuance_receipt(
 nonce uuid PRIMARY KEY REFERENCES m42240.login_challenge_session,
 session_id uuid NOT NULL UNIQUE REFERENCES m42240.session,
 binding bytea NOT NULL CHECK(octet_length(binding)=32)
);
CREATE TABLE m42240.m42500_revocation_outbox(
 session_id uuid PRIMARY KEY REFERENCES m42240.session_revocation_event,
 recorded_at timestamptz NOT NULL
);
CREATE TABLE m42240.m42500_publication_ack(
 session_id uuid PRIMARY KEY REFERENCES m42240.m42500_revocation_outbox,
 evidence bytea NOT NULL CHECK(octet_length(evidence)=32)
);
CREATE FUNCTION m42240.m42500_enqueue_revocation() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $m42500$
BEGIN
 INSERT INTO m42240.m42500_revocation_outbox VALUES(NEW.session_id,NEW.recorded_at);
 RETURN NEW;
END $m42500$;
REVOKE ALL ON FUNCTION m42240.m42500_enqueue_revocation() FROM PUBLIC,
 m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42500_enqueue AFTER INSERT ON m42240.session_revocation_event
 FOR EACH ROW EXECUTE FUNCTION m42240.m42500_enqueue_revocation();
"""
for _table in ("m42500_issuance_pin","m42500_issuance_receipt",
               "m42500_revocation_outbox","m42500_publication_ack"):
    DDL += f"""
REVOKE ALL ON m42240.{_table} FROM PUBLIC,m40680_auth,m40650_app,
 m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42500_rows BEFORE UPDATE OR DELETE ON m42240.{_table}
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42500_truncate BEFORE TRUNCATE ON m42240.{_table}
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def m42500_bind(evidence,c):
    """Internal CI provisioning, not a client-controlled pin or real signer."""
    from app.m42500_issuance_candidate import issuance_digest
    from app.m42430_security_evidence_candidate import EvidenceDenied
    binding=issuance_digest(evidence,c)
    sid=evidence.pin.session
    try:
        with connect() as conn:
            with conn.transaction():
                _,fingerprint,now,keys=context(conn,c,include_keys=True)
                row=conn.execute("""SELECT actor,intent_digest,context_hash,created,deadline
                    FROM m42240.login_challenge WHERE nonce=%s FOR UPDATE""",(c.nonce,)).fetchone()
                if (not row or row[:3]!=(c.actor,sha256(canonical(c)).hexdigest(),fingerprint)
                        or not row[3]<=now<row[4]
                        or conn.execute("SELECT 1 FROM m42240.login_challenge_claim WHERE nonce=%s",(c.nonce,)).fetchone()
                        or conn.execute("SELECT 1 FROM m42240.session WHERE id=%s",(sid,)).fetchone()):
                    raise RecoveryDenied("M42500_CHALLENGE")
                evidence.verify(keys,sid,lambda scope:m42430_export(conn,scope))
                if conn.execute("""INSERT INTO m42240.m42500_issuance_pin VALUES(%s,%s,%s)
                    ON CONFLICT DO NOTHING RETURNING nonce""",(c.nonce,sid,binding)).fetchone()!=(c.nonce,):
                    raise RecoveryDenied("M42500_PIN_EXISTS")
    except EvidenceDenied:
        raise RecoveryDenied("M42500_TRUST_DENIED") from None


def m42500_redeem(evidence,c,password,signature,*,before_commit=None,after_commit=None):
    from app.m42500_issuance_candidate import issuance_digest
    from app.m42430_security_evidence_candidate import EvidenceDenied
    binding=issuance_digest(evidence,c)
    sid=evidence.pin.session
    denied=None
    result=None
    try:
        with connect() as conn:
            with conn.transaction():
                a,fingerprint,now,keys=context(conn,c,include_keys=True)
                possession(c,a,signature)
                row=conn.execute("""SELECT actor,intent_digest,context_hash,created,deadline
                    FROM m42240.login_challenge WHERE nonce=%s FOR UPDATE""",(c.nonce,)).fetchone()
                if (not row or row[:3]!=(c.actor,sha256(canonical(c)).hexdigest(),fingerprint)
                        or not row[3]<=now<row[4]):
                    raise RecoveryDenied("M42500_CHALLENGE")
                if conn.execute("SELECT session_id,binding FROM m42240.m42500_issuance_pin WHERE nonce=%s",
                                (c.nonce,)).fetchone()!=(sid,binding):
                    raise RecoveryDenied("M42500_PIN")
                if conn.execute("SELECT 1 FROM m42240.login_challenge_claim WHERE nonce=%s",(c.nonce,)).fetchone():
                    raise RecoveryDenied("M42380_REPLAY")
                export=lambda scope:m42430_export(conn,scope)
                evidence.verify(keys,sid,export)
                charge_locked(conn,c.actor,now)
                conn.execute("INSERT INTO m42240.login_challenge_claim VALUES(%s,%s)",(c.nonce,now))
                try:
                    with conn.transaction():
                        result=issue_locked(conn,c,password,signature,reserved_sid=sid)
                        conn.execute("INSERT INTO m42240.login_challenge_session VALUES(%s,%s)",(c.nonce,sid))
                        evidence.verify(keys,sid,export)
                        conn.execute("INSERT INTO m42240.m42500_issuance_receipt VALUES(%s,%s,%s)",
                                     (c.nonce,sid,binding))
                        if not row[3]<=db_now(conn)<row[4]:
                            raise RecoveryDenied("M42500_EXPIRED")
                except (RecoveryDenied,EvidenceDenied) as exc:
                    denied=exc
                    result=None
                if before_commit is not None:
                    before_commit()
        if denied is not None:
            raise RecoveryDenied("M42500_REDEEM_DENIED") from None
        if after_commit is not None:
            after_commit()
        return result
    except EvidenceDenied:
        raise RecoveryDenied("M42500_TRUST_DENIED") from None


def m42500_reconcile(evidence,c):
    from app.m42500_issuance_candidate import issuance_digest
    binding=issuance_digest(evidence,c)
    with connect() as conn:
        row=conn.execute("SELECT session_id,binding FROM m42240.m42500_issuance_receipt WHERE nonce=%s",
                         (c.nonce,)).fetchone()
    if row is None:
        return "UNKNOWN"
    if row!=(evidence.pin.session,binding):
        raise RecoveryDenied("M42500_RECEIPT")
    return "COMMITTED_EVIDENCE_ONLY"


def m42500_ack(evidence,store):
    """Internal evidence-only reconciliation of committed outbox, not a signer."""
    from app.m42500_issuance_candidate import verify_publication
    from app.m42430_security_evidence_candidate import EvidenceDenied
    sid=evidence.pin.session
    binding=next(b for b in evidence.pin.bindings if b.scope.kind=="session_revocation")
    if evidence._stores[binding.scope] is not store:
        raise RecoveryDenied("M42500_REGISTRY")
    try:
        with connect() as conn:
            with conn.transaction():
                row=conn.execute("""SELECT o.recorded_at=e.recorded_at
                  FROM m42240.m42500_revocation_outbox o
                  JOIN m42240.session_revocation_event e USING(session_id)
                  WHERE o.session_id=%s FOR UPDATE OF o""",(sid,)).fetchone()
                if row!=(True,):
                    raise RecoveryDenied("M42500_OUTBOX")
                events=m42430_export(conn,binding.scope)
                proof=verify_publication(store,binding.scope,events,binding.digest)
                existing=conn.execute("SELECT evidence FROM m42240.m42500_publication_ack WHERE session_id=%s",
                                      (sid,)).fetchone()
                if existing is None:
                    conn.execute("INSERT INTO m42240.m42500_publication_ack VALUES(%s,%s)",(sid,proof))
                elif existing!=(proof,):
                    raise RecoveryDenied("M42500_ACK_CONFLICT")
        return "PUBLICATION_EVIDENCE_ONLY"
    except EvidenceDenied:
        raise RecoveryDenied("M42500_PUBLICATION_DENIED") from None


def m42500_fixture(data):
    from app.m42430_security_evidence_candidate import Scope,_scope
    from app.m42450_trust_state_candidate import TrustState,state_digest
    from app.m42460_trust_journal_candidate import Journal,JournaledTrustStore
    from app.m42490_locked_evidence_candidate import Binding,LockedPin,LockedEvidence
    from test_m42460_trust_journal_candidate import MemoryBackend,MemoryWitness,pub
    c,_,_=data
    sid,deployment=uuid4(),uuid4()
    stores,authorities={},{}
    with connect() as conn:
        with conn.transaction():
            _,_,_,keys=context(conn,c,include_keys=True)
            scopes=tuple(sorted(tuple(Scope(deployment,k,o) for k,o in keys)
                                +(Scope(deployment,"session_revocation",sid),),key=_scope))
            for scope in scopes:
                a,w,floor=(Ed25519PrivateKey.generate() for _ in range(3))
                rows=m42430_export(conn,scope)
                state=TrustState(scope,0,pub(a),pub(w),m42430_sign(a,scope,rows),(pub(a),pub(w)))
                raw=MemoryBackend(scope,Journal(state_digest(state),state))
                witness=MemoryWitness(raw,floor)
                store=JournaledTrustStore(scope,state_digest(state),raw,witness,pub(floor))
                stores[scope]=store
                authorities[scope.kind]=(scope,a,w,floor,raw,witness,store)
    pin=LockedPin(deployment,sid,tuple(Binding(scope,store._digest(store.inspect(scope)))
                                      for scope,store in stores.items()))
    evidence=LockedEvidence(stores,pin)
    m42500_bind(evidence,c)
    return evidence,authorities


def m42500_params(data):
    c,key,password=data
    return c,password,key.sign(canonical(c))


def m42500_counts(c):
    with connect() as conn:
        return tuple(conn.execute("SELECT count(*) FROM m42240."+table+" WHERE nonce=%s",
            (c.nonce,)).fetchone()[0] for table in ("login_challenge_claim",
                "login_challenge_session","m42500_issuance_receipt"))


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_m42500_http_issuance_and_action(http_client,admin,role):
    from fastapi.testclient import TestClient
    from app.m42390_http_session_candidate import create_ci_app
    data=http_challenge(http_client,admin_intent(admin,role))
    evidence,_=m42500_fixture(data)
    app=create_ci_app(issue=request_challenge,redeem=lambda *a:m42500_redeem(evidence,*a),
                       session_action=lambda *a:m42490_action(evidence,*a))
    with TestClient(app,base_url="https://testserver") as client:
        session=http_login(client,data)
        assert session[0]==evidence.pin.session
        assert client.post("/ci/m42390/context",json=http_action_body(data,session),
                           headers=auth(session)).status_code==200
        denied(client.post("/ci/m42390/login",json=http_login_body(data)))
    assert m42500_counts(data[0])==(1,1,1)
    assert m42500_reconcile(evidence,data[0])=="COMMITTED_EVIDENCE_ONLY"


@pytest.mark.parametrize("mode",["wrong_password","wrong_signature","witness_down","pin_changed"])
def test_m42500_denied_issuance(http_client,admin,mode):
    data=http_challenge(http_client,admin_intent(admin))
    evidence,auths=m42500_fixture(data)
    c,password,sig=m42500_params(data)
    if mode=="wrong_password": password="synthetic-incorrect-password"
    elif mode=="wrong_signature": sig=bytes(64)
    elif mode=="witness_down": auths["tenant"][5].mode="down"
    else:
        scope,a,w,floor,raw,witness,store=auths["tenant"]
        from app.m42450_trust_state_candidate import state_digest
        state=store.read(scope)
        assert store.compare_and_swap(scope,state_digest(state),replace(state,revision=1))
    with pytest.raises(RecoveryDenied):
        m42500_redeem(evidence,c,password,sig)
    assert m42500_counts(c)==((1,0,0) if mode=="wrong_password" else (0,0,0))
    assert m42500_reconcile(evidence,c)=="UNKNOWN"


@pytest.mark.parametrize("stage",["before","after"])
def test_m42500_lost_response_no_bearer_recovery(http_client,admin,stage):
    data=http_challenge(http_client,admin_intent(admin))
    evidence,_=m42500_fixture(data)
    def broken(): raise OSError("synthetic response loss")
    with pytest.raises(OSError):
        m42500_redeem(evidence,*m42500_params(data),**{stage+"_commit":broken})
    assert m42500_counts(data[0])==((0,0,0) if stage=="before" else (1,1,1))
    assert m42500_reconcile(evidence,data[0])==("UNKNOWN" if stage=="before" else "COMMITTED_EVIDENCE_ONLY")
    if stage=="after":
        with pytest.raises(RecoveryDenied):
            m42500_redeem(evidence,*m42500_params(data))


def test_m42500_concurrent_redemption(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    evidence,_=m42500_fixture(data)
    barrier=Barrier(4,timeout=10)
    def work(_):
        barrier.wait()
        try:
            return m42500_redeem(evidence,*m42500_params(data))
        except RecoveryDenied:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(work,range(4)))
    assert sum(x is not None for x in results)==1
    assert m42500_counts(data[0])==(1,1,1)


def test_m42500_no_repin_or_missing_pin(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    evidence,_=m42500_fixture(data)
    with pytest.raises(RecoveryDenied,match="PIN_EXISTS"):
        m42500_bind(evidence,data[0])
    other=http_challenge(http_client,admin_intent(admin))
    with pytest.raises(RecoveryDenied,match="PIN"):
        m42500_redeem(evidence,*m42500_params(other))


def test_m42500_publication_and_ack(http_client,admin):
    from app.m42450_trust_state_candidate import Advance
    from app.m42440_anchor_freshness_candidate import witness_message
    data=http_challenge(http_client,admin_intent(admin))
    evidence,auths=m42500_fixture(data)
    session=m42500_redeem(evidence,*m42500_params(data))
    scope,a,w,floor,raw,witness,store=auths["session_revocation"]
    with pytest.raises(RecoveryDenied,match="OUTBOX"):
        m42500_ack(evidence,store)
    assert m42490_action(evidence,*m42490_params(data,session,"LOGOUT"))=="SESSION_REVOKED"
    with pytest.raises(RecoveryDenied,match="PUBLICATION_DENIED"):
        m42500_ack(evidence,store)
    with connect() as conn:
        rows=m42430_export(conn,scope)
    # Explicit synthetic publisher proves continuity using the prior pinned
    # journal and independent freshness signature, after SQL commit only.
    op=Advance(store,scope)
    head=m42430_sign(a,scope,rows)
    op.accept(rows,head,w.sign(witness_message(op.challenge,head)))
    assert m42500_ack(evidence,store)=="PUBLICATION_EVIDENCE_ONLY"
    assert m42500_ack(evidence,store)=="PUBLICATION_EVIDENCE_ONLY"
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.m42500_publication_ack WHERE session_id=%s",
                            (session[0],)).fetchone()==(1,)
    with pytest.raises(RecoveryDenied):
        m42490_action(evidence,*m42490_params(data,session))


def test_m42500_revocation_outbox_rollback(http_client,admin):
    data=http_challenge(http_client,admin_intent(admin))
    evidence,auths=m42500_fixture(data)
    session=m42500_redeem(evidence,*m42500_params(data))
    def broken(): raise OSError("synthetic")
    with pytest.raises(OSError):
        m42490_action(evidence,*m42490_params(data,session,"LOGOUT"),before_commit=broken)
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.m42500_revocation_outbox WHERE session_id=%s",
                            (session[0],)).fetchone()==(0,)
    assert m42490_action(evidence,*m42490_params(data,session))=="ROLE_CONTEXT_SYNTHETIC_ONLY"


def test_m42500_password_recovery_enqueues_all_sessions(http_client,admin):
    first=http_challenge(http_client,admin_intent(admin))
    second=http_challenge(http_client,admin_intent(admin,"TENANT_MEMBER"))
    a,_=m42500_fixture(first);b,_=m42500_fixture(second)
    s1=m42500_redeem(a,*m42500_params(first));s2=m42500_redeem(b,*m42500_params(second))
    req=command(admin)
    reset_call(admin,req,"ISSUE");reset_call(admin,req,"EXECUTE")
    with connect() as conn:
        for sid,_ in (s1,s2):
            assert conn.execute("SELECT count(*) FROM m42240.m42500_revocation_outbox WHERE session_id=%s",
                                (sid,)).fetchone()==(1,)
    for e,d,session in ((a,first,s1),(b,second,s2)):
        with pytest.raises(RecoveryDenied):
            m42490_action(e,*m42490_params(d,session))


# M42510: durable intent/receipt digests in the SAME disposable fixture.
# No actual publisher service. Independent evidence retained by test caller.
DDL += """
CREATE TABLE m42240.m42510_publication_plan(
 session_id uuid PRIMARY KEY REFERENCES m42240.m42500_revocation_outbox,
 plan_digest bytea NOT NULL CHECK(octet_length(plan_digest)=32)
);
CREATE TABLE m42240.m42510_publication_receipt(
 session_id uuid PRIMARY KEY REFERENCES m42240.m42510_publication_plan,
 proof_digest bytea NOT NULL CHECK(octet_length(proof_digest)=32)
);
"""
for _table in ("m42510_publication_plan","m42510_publication_receipt"):
    DDL += f"""
REVOKE ALL ON m42240.{_table} FROM PUBLIC,m40680_auth,m40650_app,
 m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42510_rows BEFORE UPDATE OR DELETE ON m42240.{_table}
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42510_truncate BEFORE TRUNCATE ON m42240.{_table}
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def m42510_outbox(conn,evidence):
    sid=evidence.pin.session
    binding=next(b for b in evidence.pin.bindings if b.scope.kind=="session_revocation")
    row=conn.execute("""SELECT o.recorded_at=e.recorded_at AND s.revoked
        FROM m42240.m42500_revocation_outbox o
        JOIN m42240.session_revocation_event e USING(session_id)
        JOIN m42240.session s ON s.id=o.session_id
        WHERE o.session_id=%s FOR UPDATE OF o,s""",(sid,)).fetchone()
    if row!=(True,):
        raise RecoveryDenied("M42510_OUTBOX")
    return m42430_export(conn,binding.scope)


def m42510_prepare(evidence,plan):
    from app.m42510_publication_candidate import plan_digest,prepare
    from app.m42430_security_evidence_candidate import EvidenceDenied
    try:
        with connect() as conn:
            with conn.transaction():
                events=m42510_outbox(conn,evidence)
                digest=plan_digest(evidence,plan,events)
                sid=evidence.pin.session
                existing=conn.execute("SELECT plan_digest FROM m42240.m42510_publication_plan WHERE session_id=%s",
                                      (sid,)).fetchone()
                if existing is None:
                    if prepare(evidence,plan,events)!=digest:
                        raise RecoveryDenied("M42510_PLAN_CONFLICT")
                    conn.execute("INSERT INTO m42240.m42510_publication_plan VALUES(%s,%s)",(sid,digest))
                elif existing!=(digest,):
                    raise RecoveryDenied("M42510_PLAN_CONFLICT")
        return "PLAN_EVIDENCE_ONLY"
    except EvidenceDenied:
        raise RecoveryDenied("M42510_TRUST_DENIED") from None


def m42510_reconcile(evidence,plan,*,before_commit=None,after_commit=None):
    from app.m42510_publication_candidate import plan_digest,observe
    from app.m42430_security_evidence_candidate import EvidenceDenied
    try:
        with connect() as conn:
            with conn.transaction():
                events=m42510_outbox(conn,evidence)
                digest=plan_digest(evidence,plan,events)
                sid=evidence.pin.session
                if conn.execute("SELECT plan_digest FROM m42240.m42510_publication_plan WHERE session_id=%s",
                                (sid,)).fetchone()!=(digest,):
                    raise RecoveryDenied("M42510_PLAN_REQUIRED")
                status,proof=observe(evidence,plan,events)
                existing=conn.execute("SELECT proof_digest FROM m42240.m42510_publication_receipt WHERE session_id=%s",
                                      (sid,)).fetchone()
                if existing is not None and (proof is None or existing!=(proof,)):
                    raise RecoveryDenied("M42510_RECEIPT_CONFLICT")
                if proof is not None and existing is None:
                    conn.execute("INSERT INTO m42240.m42510_publication_receipt VALUES(%s,%s)",(sid,proof))
                if before_commit is not None:
                    before_commit()
                # Re-observe before committing a new or repeated local ack.
                # A changed or unavailable witness must roll back the receipt.
                if observe(evidence,plan,events)!=(status,proof):
                    raise RecoveryDenied("M42680_PUBLICATION_CHANGED")
        if after_commit is not None:
            after_commit()
        return status
    except EvidenceDenied:
        raise RecoveryDenied("M42510_TRUST_DENIED") from None


def m42510_fixture(http_client,admin):
    from app.m42510_publication_candidate import PublicationPlan
    data=http_challenge(http_client,admin_intent(admin))
    evidence,auths=m42500_fixture(data)
    session=m42500_redeem(evidence,*m42500_params(data))
    scope,a,w,floor,raw,witness,store=auths["session_revocation"]
    old=store.inspect(scope)
    assert m42490_action(evidence,*m42490_params(data,session,"LOGOUT"))=="SESSION_REVOKED"
    with connect() as conn:
        rows=m42430_export(conn,scope)
    plan=PublicationPlan(old,m42430_sign(a,scope,rows))
    return evidence,plan,rows,auths["session_revocation"],data,session


def m42510_publish(plan,rows,authority):
    from app.m42450_trust_state_candidate import Advance
    from app.m42440_anchor_freshness_candidate import witness_message
    scope,a,w,floor,raw,witness,store=authority
    op=Advance(store,scope)
    return op.accept(rows,plan.candidate,w.sign(witness_message(op.challenge,plan.candidate)))


def m42510_counts(sid):
    with connect() as conn:
        return tuple(conn.execute("SELECT count(*) FROM m42240."+t+" WHERE session_id=%s",
            (sid,)).fetchone()[0] for t in ("m42510_publication_plan","m42510_publication_receipt"))


def test_m42510_plan_and_ack_idempotent(http_client,admin):
    e,p,rows,authority,data,session=m42510_fixture(http_client,admin)
    with pytest.raises(RecoveryDenied,match="PLAN_REQUIRED"):
        m42510_reconcile(e,p)
    assert m42510_prepare(e,p)==m42510_prepare(e,p)=="PLAN_EVIDENCE_ONLY"
    assert m42510_reconcile(e,p)=="UNKNOWN"
    m42510_publish(p,rows,authority)
    assert m42510_reconcile(e,p)==m42510_reconcile(e,p)=="COMMITTED_EVIDENCE_ONLY"
    assert m42510_counts(session[0])==(1,1)
    assert authority[4].calls==2
    with pytest.raises(RecoveryDenied):
        m42490_action(e,*m42490_params(data,session))


@pytest.mark.parametrize("step,expected",[(1,"PENDING_RECONCILIATION"),(2,"COMMITTED_EVIDENCE_ONLY")])
def test_m42510_external_commit_uncertainty(http_client,admin,step,expected):
    from app.m42430_security_evidence_candidate import EvidenceDenied
    e,p,rows,authority,_,session=m42510_fixture(http_client,admin)
    scope,a,w,floor,raw,witness,store=authority
    m42510_prepare(e,p)
    raw.fail_at,raw.failure=step,"after"
    with pytest.raises(EvidenceDenied,match="COMMIT_UNCERTAIN"):
        m42510_publish(p,rows,authority)
    assert m42510_reconcile(e,p)==expected
    if step==1:
        assert m42510_counts(session[0])==(1,0)
        pending=store.inspect(scope).pending
        assert store.reconcile(scope,pending.operation).committed is False
        assert m42510_reconcile(e,p)=="ABORTED_EVIDENCE_ONLY"
    else:
        assert m42510_counts(session[0])==(1,1)
    assert raw.calls==2


@pytest.mark.parametrize("stage",["before","after"])
def test_m42510_local_ack_uncertainty(http_client,admin,stage):
    e,p,rows,authority,_,session=m42510_fixture(http_client,admin)
    m42510_prepare(e,p)
    m42510_publish(p,rows,authority)
    def lost(): raise OSError("synthetic response loss")
    with pytest.raises(OSError):
        m42510_reconcile(e,p,**{stage+"_commit":lost})
    assert m42510_counts(session[0])==((1,0) if stage=="before" else (1,1))
    assert m42510_reconcile(e,p)=="COMMITTED_EVIDENCE_ONLY"
    assert m42510_counts(session[0])==(1,1)
    assert authority[4].calls==2


@pytest.mark.parametrize("mode",["down","replay","bad","restore","divergent","wrong_signature","wrong_origin"])
def test_m42510_evidence_denial(http_client,admin,mode):
    from app.m42430_security_evidence_candidate import Event
    from app.m42450_trust_state_candidate import state_digest
    e,p,rows,authority,_,session=m42510_fixture(http_client,admin)
    scope,a,w,floor,raw,witness,store=authority
    m42510_prepare(e,p)
    if mode=="wrong_signature":
        p=replace(p,candidate=replace(p.candidate,signature=bytes(64)))
    elif mode=="wrong_origin":
        p=replace(p,original=replace(p.original,genesis=bytes(32)))
    elif mode=="divergent":
        different=m42430_sign(a,scope,(Event(1,0),))
        assert store.compare_and_swap(scope,state_digest(p.original.state),
            replace(p.original.state,revision=p.original.state.revision+1,head=different))
    else:
        m42510_publish(p,rows,authority)
        if mode=="restore": raw.record=p.original
        else: witness.mode=mode
    with pytest.raises(RecoveryDenied,match="TRUST_DENIED"):
        m42510_reconcile(e,p)
    assert m42510_counts(session[0])==(1,0)


def test_m42510_no_plan_after_unplanned_external_write(http_client,admin):
    e,p,rows,authority,_,session=m42510_fixture(http_client,admin)
    m42510_publish(p,rows,authority)
    with pytest.raises(RecoveryDenied,match="TRUST_DENIED"):
        m42510_prepare(e,p)
    assert m42510_counts(session[0])==(0,0)


def test_m42510_concurrent_reconciliation(http_client,admin):
    e,p,rows,authority,_,session=m42510_fixture(http_client,admin)
    m42510_prepare(e,p)
    m42510_publish(p,rows,authority)
    barrier=Barrier(4,timeout=10)
    def work(_):
        barrier.wait()
        return m42510_reconcile(e,p)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(work,range(4)))==["COMMITTED_EVIDENCE_ONLY"]*4
    assert m42510_counts(session[0])==(1,1)
    assert authority[4].calls==2


# M42650: exercise real CI candidate issuer and credential executor, not a
# privileged session INSERT. Old-generation login must never survive reset.
@pytest.mark.parametrize("ordering",["login_first","change_first","concurrent"])
@pytest.mark.parametrize("flow",["MASTER_PASSWORD","MASTER_KEY","ADMIN_PASSWORD"])
def test_m42650_credential_change_serializes_session_issuance(http_client,enrolled,admin,ordering,flow):
    from app.m42390_http_session_candidate import PREFIX
    from m42270_password_recovery_disposable import proposed,reset
    from m42260_authenticator_lifecycle_disposable import challenge,execute
    if flow=="ADMIN_PASSWORD":
        original=admin_intent(admin)
        req=command(admin)
        reset_call(admin,req,"ISSUE")
        change=lambda:reset_call(admin,req,"EXECUTE")
    else:
        old,key,_,_,password=enrolled[0]
        with connect() as conn: now=db_now(conn)
        original=(SessionIntent(old.master,uuid4(),"MASTER",None,None,None,0,0,now+90),key,password)
        if flow=="MASTER_PASSWORD":
            req=proposed(enrolled)
            change=lambda:reset(*req)
        else:
            req,new=challenge(enrolled)
            change=lambda:execute(enrolled,req,new)
    first=http_challenge(http_client,original)
    live=http_login(http_client,first)
    second=http_challenge(http_client,(replace(original[0],nonce=uuid4()),*original[1:]))
    body=http_login_body(second)
    def login():
        return http_client.post(PREFIX+"/login",json=body)
    if ordering=="login_first":
        result=login()
        assert result.status_code==201
        change()
    elif ordering=="change_first":
        change()
        result=login()
        denied(result)
    else:
        barrier=Barrier(2,timeout=10)
        def race(fn):
            barrier.wait()
            return fn()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(race,login)
            b=pool.submit(race,change)
            result=a.result(timeout=20)
            b.result(timeout=20)
    actor=original[0].actor
    with connect() as conn:
        assert conn.execute("SELECT generation FROM m42240.authenticator_state WHERE actor=%s",(actor,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM m42240.session WHERE actor=%s AND NOT revoked",(actor,)).fetchone()==(0,)
        assert m42420_revocation_count(conn,live[0])==1
    denied(http_client.post(PREFIX+"/context",json=http_action_body(first,live),headers=auth(live)))
    if result.status_code==201:
        from uuid import UUID
        racing=(UUID(result.json()["session"]),result.json()["bearer"])
        denied(http_client.post(PREFIX+"/context",json=http_action_body(second,racing),headers=auth(racing)))
        with connect() as conn:
            assert m42420_revocation_count(conn,racing[0])==1
    else:
        denied(result)
    denied(login())
    # A stale signed login challenge cannot revive or transfer its authority.
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.session WHERE actor=%s AND NOT revoked",(actor,)).fetchone()==(0,)


# M42660: stricter composition of existing CI-only candidates. No real issuer,
# signer, registry, production route, or schema. Legacy fixtures remain for
# regression; this composition requires pinned issuance evidence on all paths.
def m42660_origin(registry,conn,command,bearer,*,historical=False,strict_history=False):
    from app.m42539_master_approval_core import ApprovalDenied
    from app.m42500_issuance_candidate import issuance_digest
    from app.m42430_security_evidence_candidate import EvidenceDenied
    from app.m42490_locked_evidence_candidate import LockedEvidence
    gate()
    attest(conn)
    lock_identities(conn,command.master)
    try:
        evidence=registry.get(command.session)
    except EvidenceDenied:
        raise ApprovalDenied("M42670_ORIGIN_REGISTRY") from None
    if type(evidence) is not LockedEvidence or evidence.pin.session!=command.session:
        raise ApprovalDenied("M42660_ORIGIN_REGISTRY")
    row=conn.execute("""SELECT b.actor,b.nonce,b.role,b.tenant,b.grant_id,b.request_id,
        b.revision,b.generation,b.expiry,b.intent_digest,b.context_hash,
        q.actor,q.intent_digest,q.context_hash,q.created,q.deadline,h.claimed_at,
        p.session_id,p.binding,r.session_id,r.binding,s.actor,s.role,s.expiry,s.revoked
        FROM m42240.scoped_session_binding b
        JOIN m42240.session s ON s.id=b.session_id
        JOIN m42240.login_challenge q ON q.nonce=b.nonce
        JOIN m42240.login_challenge_claim h ON h.nonce=q.nonce
        JOIN m42240.login_challenge_session o ON o.nonce=q.nonce AND o.session_id=s.id
        JOIN m42240.m42500_issuance_pin p ON p.nonce=q.nonce
        JOIN m42240.m42500_issuance_receipt r ON r.nonce=q.nonce
        WHERE s.id=%s FOR UPDATE OF s""",(command.session,)).fetchone()
    if (not row or row[0]!=command.master or row[2]!="MASTER"
            or row[11:14]!=(row[0],row[9],row[10])
            or not row[14]<=row[16]<row[15]<=row[8]
            or row[17]!=command.session or row[19]!=command.session
            or row[18]!=row[20] or row[21:24]!=(command.master,"MASTER",row[8])):
        raise ApprovalDenied("M42660_ORIGIN_CHAIN")
    c=SessionIntent(*row[:9])
    try:
        if (sha256(canonical(c)).hexdigest()!=row[9]
                or issuance_digest(evidence,c)!=row[18]):
            raise ApprovalDenied("M42660_ORIGIN_DIGEST")
        if historical:
            # Only the original terminal receipt can use this branch.
            # Never treat a revoked/expired session as a live authorization.
            if bearer is not None or not (row[24] or db_now(conn)>=row[8]):
                raise ApprovalDenied("M42660_ORIGIN_HISTORY")
            if row[24] and not conn.execute("SELECT 1 FROM m42240.session_revocation_event WHERE session_id=%s",
                                           (command.session,)).fetchone():
                raise ApprovalDenied("M42660_ORIGIN_REVOCATION")
            if strict_history:
                revoked=conn.execute("""SELECT e.recorded_at=o.recorded_at
                    FROM m42240.session_revocation_event e
                    JOIN m42240.m42500_revocation_outbox o USING(session_id)
                    WHERE e.session_id=%s""",(command.session,)).fetchone()
                if (row[24] and revoked!=(True,)) or (not row[24] and revoked is not None):
                    raise ApprovalDenied("M42670_HISTORY_REVOCATION")
                keys=(("identity",c.actor),("authenticator_state",c.actor))
                export=lambda scope:m42430_export(conn,scope)
                from app.m42510_publication_candidate import verify_published_history
                plan_row=conn.execute("SELECT plan_digest FROM m42240.m42510_publication_plan WHERE session_id=%s",
                                      (command.session,)).fetchone()
                receipt_row=conn.execute("SELECT proof_digest FROM m42240.m42510_publication_receipt WHERE session_id=%s",
                                         (command.session,)).fetchone()
                retained=registry.publication(command.session)
                if plan_row is None and receipt_row is None and retained is None:
                    # Previous local-only historical evidence path. A changed
                    # external journal cannot be treated as the initial pin.
                    evidence.verify(keys,command.session,export,logout_post=row[24])
                else:
                    if not row[24] or plan_row is None or receipt_row is None or retained is None:
                        raise ApprovalDenied("M42680_PUBLICATION_INCOMPLETE")
                    plan,digest=retained
                    events=m42510_outbox(conn,evidence)
                    verify_published_history(evidence,plan,events,keys=keys,session=command.session,
                        export=export,retained_digest=digest,persisted_plan=plan_row[0],
                        persisted_receipt=receipt_row[0])
            return
        verify_session(conn,c,command.session,bearer)
        _,_,_,keys=context(conn,c,include_keys=True)
        evidence.verify(keys,command.session,lambda scope:m42430_export(conn,scope))
    except (RecoveryDenied,EvidenceDenied) as exc:
        raise ApprovalDenied("M42660_ORIGIN_DENIED") from exc


@pytest.fixture
def m42660_master():
    from functools import partial
    from fastapi.testclient import TestClient
    from app.m42390_http_session_candidate import create_master_ci_app
    import m42250_master_security_disposable as master
    registry={}
    origin=partial(m42660_origin,registry)
    with TestClient(create_master_ci_app(
        context=partial(master.obtain_approval_context,origin=origin),
        issue=partial(master.issue_from_context,origin=origin),
        redeem=partial(master.redeem_approval,origin=origin),
        revoke=partial(master.revoke_pending,origin=origin),
        receipt=partial(master.recover_receipt,origin=origin),
        recover=partial(master.recover_pending,origin=origin),
        history=partial(master.recover_historical,origin=origin)),
        base_url="https://testserver") as client:
        yield client,registry


def m42660_login(http_client,base,registry,*,mode="pinned"):
    from fastapi.testclient import TestClient
    from app.m42390_http_session_candidate import create_ci_app
    original,key,_,_,password=base[0]
    with connect() as conn: now=db_now(conn)
    intent=SessionIntent(original.master,uuid4(),"MASTER",None,None,None,0,0,now+90)
    data=http_challenge(http_client,(intent,key,password))
    evidence,authorities=m42500_fixture(data)
    if mode=="plain":
        session=http_login(http_client,data)
    else:
        with TestClient(create_ci_app(issue=request_challenge,
                redeem=lambda *a:m42500_redeem(evidence,*a),
                session_action=lambda *a:m42490_action(evidence,*a)),
                base_url="https://testserver") as client:
            session=http_login(client,data)
    if mode!="missing_registry":
        registry[session[0]]=evidence
    return session,authorities


def m42660_rebind(base,session):
    from m42240_master_approval_disposable import approval_epochs,approval_authenticators
    c,key,reviewer,_,password=base[0]
    c=replace(c,session=session[0])
    with connect() as conn:
        with conn.transaction():
            lock_identities(conn,c.master,c.reviewer,c.candidate)
            c=replace(c,epochs=approval_epochs(conn,c),authenticator_context=approval_authenticators(conn,c))
    return (c,key,reviewer,session[1],password),replace(base[1],session=session[0],nonce=uuid4(),
        epochs=c.epochs,authenticator_context=c.authenticator_context)


from m42250_master_security_disposable import issuance_sample


@pytest.mark.parametrize("decision",["APPROVED","REVOKED"])
def test_m42660_pinned_origin_full_approval(m42660_master,http_client,issuance_sample,decision):
    import m42250_master_security_disposable as m
    client,registry=m42660_master
    session,_=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,session)
    intent=m.http_context(client,data)
    assert m.recover_http(client,data,m.original_context(data)).status_code==200
    c=m.http_issue(client,data,intent)
    assert m.recover_http(client,data,intent).status_code==200
    path="/redeem" if decision=="APPROVED" else "/revoke"
    body=m.http_redeem_body(data,c) if decision=="APPROVED" else m.revoke_body(data,c)
    result=client.post(m.MASTER_PREFIX+path,json=body,headers=m.master_header(data))
    assert result.status_code==200
    receipt=client.post(m.MASTER_PREFIX+"/receipt",json=m.receipt_body(data,c),headers=m.master_header(data))
    assert receipt.status_code==200 and receipt.json()["receipt"]["decision"]==decision
    assert m.count(c)==3
    assert m.state(c)[0][0]==decision


@pytest.mark.parametrize("mode",["legacy","plain","missing_registry","witness_down","credential_restore","wrong_bearer"])
def test_m42660_unproven_origin_denied(m42660_master,http_client,issuance_sample,mode):
    import m42250_master_security_disposable as m
    client,registry=m42660_master
    data=issuance_sample
    if mode!="legacy":
        session,authorities=m42660_login(http_client,data,registry,mode=mode)
        data=m42660_rebind(data,session)
        if mode=="witness_down": authorities["identity"][5].mode="down"
        elif mode=="credential_restore":
            with connect() as conn:
                with conn.transaction():
                    conn.execute("UPDATE m42240.identity SET active=false WHERE id=%s",(data[0][0].master,))
                    conn.execute("UPDATE m42240.identity SET active=true WHERE id=%s",(data[0][0].master,))
        elif mode=="wrong_bearer":
            c,a,b,_,pw=data[0]
            data=((c,a,b,"0"*64,pw),data[1])
    result=client.post(m.MASTER_PREFIX+"/context",json=m.context_body(data),headers=m.master_header(data))
    m.http_denied(result)
    c=data[0][0]
    assert m.count(c)==0 and m.context_claim_count(c)==0
    m.unchanged(c)


@pytest.mark.parametrize("stage",["context","issue","redeem","recover_context","recover_issue","receipt"])
def test_m42660_origin_rechecked_after_budget(m42660_master,http_client,issuance_sample,monkeypatch,stage):
    import m42250_master_security_disposable as m
    client,registry=m42660_master
    session,_=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,session)
    c=data[0][0]
    intent=m.http_context(client,data) if stage!="context" else None
    if stage in ("redeem","recover_issue","receipt"):
        c=m.http_issue(client,data,intent)
    if stage=="receipt":
        assert client.post(m.MASTER_PREFIX+"/redeem",json=m.http_redeem_body(data,c),
                           headers=m.master_header(data)).status_code==200
    before=m.state(c)
    reserve=m.reserve_identity_attempt
    def revoke_after_budget(*args,**kwargs):
        reserve(*args,**kwargs)
        with connect() as conn:
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(session[0],))
    monkeypatch.setattr(m,"reserve_identity_attempt",revoke_after_budget)
    if stage=="context":
        path,body="/context",m.context_body(data)
    elif stage=="issue":
        path,body="/issue",m.http_issue_body(data,intent)
    elif stage=="redeem":
        path,body="/redeem",m.http_redeem_body(data,c)
    elif stage=="recover_context":
        path,body="/recover-context",m.pending_recovery_body(data,m.original_context(data))
    elif stage=="recover_issue":
        path,body="/recover-issue",m.pending_recovery_body(data,intent)
    else:
        path,body="/receipt",m.receipt_body(data,c)
    m.http_denied(client.post(m.MASTER_PREFIX+path,json=body,headers=m.master_header(data)))
    assert m.state(c)==before
    with connect() as conn:
        assert m42420_revocation_count(conn,session[0])==1
        assert conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()==(0,)


@pytest.mark.parametrize("mode",["pinned","legacy_new","missing_old_registry"])
def test_m42660_history_requires_two_issued_origins(m42660_master,http_client,issuance_sample,mode):
    import m42250_master_security_disposable as m
    client,registry=m42660_master
    first,_=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,first)
    c=m.http_issue(client,data,m.http_context(client,data))
    assert client.post(m.MASTER_PREFIX+"/redeem",json=m.http_redeem_body(data,c),
                       headers=m.master_header(data)).status_code==200
    before=m.state(c)
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(first[0],))
    if mode=="legacy_new":
        second=m.m42640_session(c)
    else:
        second,_=m42660_login(http_client,issuance_sample,registry)
    if mode=="missing_old_registry":
        registry.pop(first[0])
    result,_,_=m.m42650_history_http(client,data,c,*second)
    if mode=="pinned":
        assert result.status_code==200 and result.json()["receipt"]["decision"]=="APPROVED"
    else:
        m.http_denied(result)
    assert m.state(c)==before


# M42670 strict composition: no optional or client-supplied origin callback.
def m42670_master_app(registry):
    from functools import partial
    from app.m42390_http_session_candidate import create_master_ci_app,gate_master
    from app.m42490_locked_evidence_candidate import MasterOriginRegistry
    import m42250_master_security_disposable as master
    gate_master()
    if type(registry) is not MasterOriginRegistry:
        raise RuntimeError("M42670_REGISTRY_REQUIRED")
    def origin(conn,command,bearer,*,historical=False):
        return m42660_origin(registry,conn,command,bearer,historical=historical,strict_history=True)
    return create_master_ci_app(
        context=partial(master.obtain_approval_context,origin=origin),
        issue=partial(master.issue_from_context,origin=origin),
        redeem=partial(master.redeem_approval,origin=origin),
        revoke=partial(master.revoke_pending,origin=origin),
        receipt=partial(master.recover_receipt,origin=origin),
        recover=partial(master.recover_pending,origin=origin),
        history=partial(master.recover_historical,origin=origin))


@pytest.fixture
def m42670_master():
    from fastapi.testclient import TestClient
    from app.m42490_locked_evidence_candidate import MasterOriginRegistry
    registry=MasterOriginRegistry()
    with TestClient(m42670_master_app(registry),base_url="https://testserver") as client:
        yield client,registry


def test_m42670_registry_required():
    with pytest.raises(RuntimeError,match="M42670_REGISTRY_REQUIRED"):
        m42670_master_app({})


@pytest.mark.parametrize("mode",["duplicate","other_session","pin_change","adapter_change","witness_key_change"])
def test_m42670_registry_pin_integrity(m42670_master,http_client,issuance_sample,mode):
    from app.m42430_security_evidence_candidate import EvidenceDenied
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    session,authorities=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,session)
    evidence=registry.get(session[0])
    if mode in ("duplicate","other_session"):
        with pytest.raises(EvidenceDenied):
            registry[session[0] if mode=="duplicate" else uuid4()]=evidence
        assert client.post(m.MASTER_PREFIX+"/context",json=m.context_body(data),
                           headers=m.master_header(data)).status_code==201
        return
    scope,_,_,_,_,_,store=authorities["identity"]
    if mode=="pin_change":
        evidence.pin=replace(evidence.pin,deployment=uuid4())
    elif mode=="adapter_change":
        store._witness=object()
    else:
        store._witness_key=bytes(32)
    m.http_denied(client.post(m.MASTER_PREFIX+"/context",json=m.context_body(data),
                             headers=m.master_header(data)))
    c=data[0][0]
    assert m.count(c)==0 and m.context_claim_count(c)==0
    m.unchanged(c)


@pytest.mark.parametrize("stage",["context","issue","redeem","revoke","recover_context","recover_issue","receipt","history"])
def test_m42670_final_witness_failure_rolls_back(m42670_master,http_client,issuance_sample,monkeypatch,stage):
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    first,authorities=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,first)
    c=data[0][0]
    intent=m.http_context(client,data) if stage!="context" else None
    if stage in ("redeem","revoke","recover_issue","receipt","history"):
        c=m.http_issue(client,data,intent)
    if stage in ("receipt","history"):
        assert client.post(m.MASTER_PREFIX+"/redeem",json=m.http_redeem_body(data,c),
                           headers=m.master_header(data)).status_code==200
    active=first
    headers=m.master_header(data)
    if stage=="history":
        with connect() as conn:
            conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(first[0],))
        active,authorities=m42660_login(http_client,issuance_sample,registry)
        args=m.m42640_history_args(data,c,*active)
        body={"command":m.master_wire(c),"session":str(active[0]),"nonce":str(args["nonce"]),
              "expires":args["expires"],"password":args["password"],"signature":args["signature"].hex()}
        path="/history"
        headers={"Authorization":"Bearer "+active[1]}
    elif stage=="context":
        path,body="/context",m.context_body(data)
    elif stage=="issue":
        path,body="/issue",m.http_issue_body(data,intent)
    elif stage=="redeem":
        path,body="/redeem",m.http_redeem_body(data,c)
    elif stage=="revoke":
        path,body="/revoke",m.revoke_body(data,c)
    elif stage=="recover_context":
        path,body="/recover-context",m.pending_recovery_body(data,m.original_context(data))
    elif stage=="recover_issue":
        path,body="/recover-issue",m.pending_recovery_body(data,intent)
    else:
        path,body="/receipt",m.receipt_body(data,c)
    before=(m.state(c),m.context_claim_count(c),m.issuance_row(c),m.count(c))
    with connect() as conn:
        prior=conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()
        used=conn.execute("SELECT attempts FROM m42240.receipt_budget WHERE actor=%s",(c.master,)).fetchone()
    calls=[]
    actual=m42660_origin
    def fail_final(reg,conn,command,bearer,**kw):
        if command.session==active[0] and not kw.get("historical"):
            calls.append(command.session)
            if len(calls)==3:
                authorities["identity"][5].mode="down"
        return actual(reg,conn,command,bearer,**kw)
    monkeypatch.setitem(globals(),"m42660_origin",fail_final)
    m.http_denied(client.post(m.MASTER_PREFIX+path,json=body,headers=headers))
    assert len(calls)==3
    assert (m.state(c),m.context_claim_count(c),m.issuance_row(c))==before[:3]
    reading=stage in ("receipt","history","recover_context","recover_issue")
    assert m.count(c)==before[3]+(0 if reading else 1)
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()==prior
        after=conn.execute("SELECT attempts FROM m42240.receipt_budget WHERE actor=%s",(c.master,)).fetchone()
        assert after==(((used[0] if used else 0)+1,) if reading else used)


@pytest.mark.parametrize("mode",["available","old_witness_down","old_witness_bad","old_witness_replay"])
def test_m42670_history_checks_original_witness(m42670_master,http_client,issuance_sample,mode):
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    first,old=m42660_login(http_client,issuance_sample,registry)
    data=m42660_rebind(issuance_sample,first)
    c=m.http_issue(client,data,m.http_context(client,data))
    assert client.post(m.MASTER_PREFIX+"/redeem",json=m.http_redeem_body(data,c),
                       headers=m.master_header(data)).status_code==200
    before=m.state(c)
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(first[0],))
    second,_=m42660_login(http_client,issuance_sample,registry)
    if mode!="available":
        old["identity"][5].mode=mode.removeprefix("old_witness_")
    result,_,_=m.m42650_history_http(client,data,c,*second)
    if mode=="available":
        assert result.status_code==200 and result.json()["receipt"]["decision"]=="APPROVED"
    else:
        m.http_denied(result)
    assert m.state(c)==before


# M42680: compose exact publication reconciliation with historical Master
# receipts. All changes remain in existing disposable schema and CI app.
def m42680_prepare(registry,evidence,plan,events):
    result=m42510_prepare(evidence,plan)
    registry.retain_publication(evidence.pin.session,plan,events)
    return result


def m42680_history_fixture(client,registry,http_client,base,decision="APPROVED"):
    from app.m42510_publication_candidate import PublicationPlan
    import m42250_master_security_disposable as m
    first,authorities=m42660_login(http_client,base,registry)
    data=m42660_rebind(base,first)
    c=m.http_issue(client,data,m.http_context(client,data))
    path="/redeem" if decision=="APPROVED" else "/revoke"
    body=m.http_redeem_body(data,c) if decision=="APPROVED" else m.revoke_body(data,c)
    assert client.post(m.MASTER_PREFIX+path,json=body,headers=m.master_header(data)).status_code==200
    before=m.state(c)
    e=registry.get(first[0])
    authority=authorities["session_revocation"]
    scope,a,_,_,_,_,store=authority
    original=store.inspect(scope)
    with connect() as conn:
        conn.execute("UPDATE m42240.session SET revoked=true WHERE id=%s",(first[0],))
    with connect() as conn:
        rows=m42430_export(conn,scope)
    plan=PublicationPlan(original,m42430_sign(a,scope,rows))
    second,_=m42660_login(http_client,base,registry)
    return data,c,before,first,second,e,plan,rows,authority


@pytest.mark.parametrize("decision",["APPROVED","REVOKED"])
def test_m42680_published_history_success(m42670_master,http_client,issuance_sample,decision):
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    data,c,before,first,second,e,plan,rows,authority=m42680_history_fixture(
        client,registry,http_client,issuance_sample,decision)
    assert m42680_prepare(registry,e,plan,rows)==m42680_prepare(registry,e,plan,rows)=="PLAN_EVIDENCE_ONLY"
    m42510_publish(plan,rows,authority)
    assert m42510_reconcile(e,plan)==m42510_reconcile(e,plan)=="COMMITTED_EVIDENCE_ONLY"
    result,body,headers=m.m42650_history_http(client,data,c,*second)
    assert result.status_code==200 and result.json()["receipt"]["decision"]==decision
    m.http_denied(client.post(m.MASTER_PREFIX+"/history",json=body,headers=headers))
    # The old session cannot authorize an action even after publication.
    m.http_denied(client.post(m.MASTER_PREFIX+"/context",json=m.context_body(data),
                             headers=m.master_header(data)))
    assert m.state(c)==before and m.count(c)==3
    assert m42510_counts(first[0])==(1,1) and authority[4].calls==2


@pytest.mark.parametrize("mode",["planned","pending","aborted","no_ack","unplanned",
    "missing_retained","restore","down","bad","replay","divergent"])
def test_m42680_incomplete_or_changed_publication_denied(m42670_master,http_client,issuance_sample,mode):
    from app.m42430_security_evidence_candidate import EvidenceDenied,Event
    from app.m42450_trust_state_candidate import state_digest
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    data,c,before,first,second,e,plan,rows,authority=m42680_history_fixture(
        client,registry,http_client,issuance_sample)
    scope,a,w,floor,raw,witness,store=authority
    if mode=="missing_retained":
        m42510_prepare(e,plan)
    elif mode!="unplanned":
        m42680_prepare(registry,e,plan,rows)
    if mode in ("pending","aborted"):
        raw.fail_at,raw.failure=1,"after"
        with pytest.raises(EvidenceDenied,match="COMMIT_UNCERTAIN"):
            m42510_publish(plan,rows,authority)
        assert m42510_reconcile(e,plan)=="PENDING_RECONCILIATION"
        if mode=="aborted":
            pending=store.inspect(scope).pending
            assert store.reconcile(scope,pending.operation).committed is False
            assert m42510_reconcile(e,plan)=="ABORTED_EVIDENCE_ONLY"
    elif mode=="divergent":
        different=m42430_sign(a,scope,(Event(1,0),))
        assert store.compare_and_swap(scope,state_digest(plan.original.state),
            replace(plan.original.state,revision=plan.original.state.revision+1,head=different))
        with pytest.raises(RecoveryDenied):
            m42510_reconcile(e,plan)
    elif mode!="planned":
        m42510_publish(plan,rows,authority)
        if mode not in ("no_ack","unplanned"):
            assert m42510_reconcile(e,plan)=="COMMITTED_EVIDENCE_ONLY"
        if mode=="restore":
            raw.record=plan.original
        elif mode in ("down","bad","replay"):
            witness.mode=mode
    result,_,_=m.m42650_history_http(client,data,c,*second)
    m.http_denied(result)
    assert m.state(c)==before
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM m42240.receipt_claim WHERE request_id=%s",(c.request,)).fetchone()==(0,)


@pytest.mark.parametrize("stage",["before","after","witness"])
def test_m42680_ack_loss_reconciles_without_republication(m42670_master,http_client,issuance_sample,stage):
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    data,c,before,first,second,e,plan,rows,authority=m42680_history_fixture(
        client,registry,http_client,issuance_sample)
    m42680_prepare(registry,e,plan,rows)
    m42510_publish(plan,rows,authority)
    witness=authority[5]
    def lost():
        if stage=="witness":
            witness.mode="down"
        else:
            raise OSError("synthetic response loss")
    if stage=="witness":
        with pytest.raises(RecoveryDenied):
            m42510_reconcile(e,plan,before_commit=lost)
        witness.mode=None
    else:
        with pytest.raises(OSError):
            m42510_reconcile(e,plan,**{stage+"_commit":lost})
    assert m42510_counts(first[0])==((1,1) if stage=="after" else (1,0))
    if stage!="after":
        result,_,_=m.m42650_history_http(client,data,c,*second)
        m.http_denied(result)
    assert m42510_reconcile(e,plan)=="COMMITTED_EVIDENCE_ONLY"
    result,_,_=m.m42650_history_http(client,data,c,*second)
    assert result.status_code==200
    assert m.state(c)==before and authority[4].calls==2


def test_m42680_plan_cannot_cross_session(m42670_master,http_client,issuance_sample):
    from app.m42430_security_evidence_candidate import EvidenceDenied
    client,registry=m42670_master
    data,c,before,first,second,e,plan,rows,authority=m42680_history_fixture(
        client,registry,http_client,issuance_sample)
    m42680_prepare(registry,e,plan,rows)
    with pytest.raises(EvidenceDenied):
        registry.retain_publication(second[0],plan,rows)
    assert registry.publication(second[0]) is None
    assert registry.publication(first[0])[0]==plan


def test_m42680_concurrent_reconciliation_and_history(m42670_master,http_client,issuance_sample):
    import m42250_master_security_disposable as m
    client,registry=m42670_master
    data,c,before,first,second,e,plan,rows,authority=m42680_history_fixture(
        client,registry,http_client,issuance_sample)
    m42680_prepare(registry,e,plan,rows)
    m42510_publish(plan,rows,authority)
    barrier=Barrier(3,timeout=10)
    def work(_):
        barrier.wait()
        return m42510_reconcile(e,plan)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(work,range(3)))==["COMMITTED_EVIDENCE_ONLY"]*3
    result,_,_=m.m42650_history_http(client,data,c,*second)
    assert result.status_code==200
    assert m42510_counts(first[0])==(1,1) and authority[4].calls==2
    assert m.state(c)==before
