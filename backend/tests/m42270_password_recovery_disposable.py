"""M42270 isolated transaction candidate; previous M42260 suite installs schema.
No connection outside the existing attested M40700 disposable service.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import os
from uuid import uuid4

from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from app.m42270_password_recovery_candidate import (
    Reset, RecoveryDenied, PURPOSES, payload, verify_one, verify_reset, hash_digest,
)
from m42260_authenticator_lifecycle_disposable import (
    enrolled, challenge as old_challenge, connect as prior_connect, attest as prior_attest,
)
from m42240_master_approval_disposable import sample, public, HASHER, submit, ApprovalDenied
from m42230_invitation_transaction_disposable import db_now

LIMIT, WINDOW = 3, 60  # laboratory parameters, not production policy
DDL = """
CREATE TABLE m42240.reset_challenge(
 id uuid PRIMARY KEY, actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 generation bigint NOT NULL, expires bigint NOT NULL,
 new_hash text NOT NULL, new_recovery bytea NOT NULL CHECK(octet_length(new_recovery)=32),
 consumed boolean NOT NULL DEFAULT false, CHECK(actor<>reviewer)
);
CREATE TABLE m42240.reset_budget(
 actor uuid PRIMARY KEY REFERENCES m42240.identity,
 window_start bigint NOT NULL, attempts integer NOT NULL CHECK(attempts>0),
 last_seen bigint NOT NULL
);
CREATE TABLE m42240.reset_event(
 challenge uuid PRIMARY KEY REFERENCES m42240.reset_challenge,
 actor uuid NOT NULL REFERENCES m42240.identity,
 reviewer uuid NOT NULL REFERENCES m42240.identity,
 generation bigint NOT NULL, command_digest text NOT NULL,
 UNIQUE(actor,generation), CHECK(actor<>reviewer)
);
REVOKE ALL ON m42240.reset_challenge,m42240.reset_budget,m42240.reset_event
 FROM PUBLIC,m40680_auth,m40650_app,m40680_auth_login,m40650_ci_login;
CREATE TRIGGER m42270_event_rows BEFORE UPDATE OR DELETE ON m42240.reset_event
 FOR EACH ROW EXECUTE FUNCTION m42240.reject_audit_mutation();
CREATE TRIGGER m42270_event_truncate BEFORE TRUNCATE ON m42240.reset_event
 FOR EACH STATEMENT EXECUTE FUNCTION m42240.reject_audit_mutation();
"""


def gate():
    if os.environ.get("CI_M42270_DISPOSABLE") != "1":
        raise RuntimeError("M42270_DISPOSABLE_ONLY")


def connect():
    gate()
    return prior_connect()


def context(conn,c):
    gate()
    prior_attest(conn)
    payload(c,"POSSESSION")
    # Stable identity lock order within this candidate.
    rows=conn.execute("""
      SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s) ORDER BY id FOR UPDATE
    """,(c.actor,c.reviewer)).fetchall()
    ids={r[0]:r for r in rows}
    a,v=ids.get(c.actor),ids.get(c.reviewer)
    if not a or not v or not (a[1] and a[2] and a[4] and v[1] and v[3]):
        raise RecoveryDenied("M42270_CONTEXT")
    state=conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s FOR UPDATE",
                       (c.actor,)).fetchone()
    q=conn.execute("""SELECT actor,reviewer,generation,expires,new_hash,new_recovery
       FROM m42240.reset_challenge WHERE id=%s AND NOT consumed FOR UPDATE""",
       (c.challenge,)).fetchone()
    now=db_now(conn)
    if (state is None or q is None or state[0]!=c.generation
            or not 0<=now<c.expires<=now+120
            or Reset(q[0],q[1],c.challenge,q[2],q[3],hash_digest(q[4]),q[5])!=c):
        raise RecoveryDenied("M42270_CONTEXT")
    return a,v,state,q,now


def reserve(c, signature):
    # Possession-authenticated, exact challenge only; no arbitrary actor lockout.
    # Reservation commits independently of subsequent failed proof or rollback.
    with connect() as conn:
        with conn.transaction():
            a,_,_,_,now=context(conn,c)
            verify_one(c,"POSSESSION",a[6],signature)
            row=conn.execute("SELECT window_start,attempts,last_seen FROM m42240.reset_budget WHERE actor=%s FOR UPDATE",
                             (c.actor,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO m42240.reset_budget VALUES(%s,%s,1,%s)",(c.actor,now,now))
            elif now<row[2] or (now<row[0]+WINDOW and row[1]>=LIMIT):
                raise RecoveryDenied("M42270_RATE_LIMIT")
            elif now>=row[0]+WINDOW:
                conn.execute("UPDATE m42240.reset_budget SET window_start=%s,attempts=1,last_seen=%s WHERE actor=%s",
                             (now,now,c.actor))
            else:
                conn.execute("UPDATE m42240.reset_budget SET attempts=attempts+1,last_seen=%s WHERE actor=%s",
                             (now,c.actor))


def matches(encoded,password):
    try:
        return HASHER.verify(encoded,password)
    except (VerificationError,InvalidHashError):
        return False


def reset(c,signatures,new_password,conn=None):
    gate()
    if type(signatures) is not tuple or len(signatures)!=4:
        raise RecoveryDenied("M42270_SIGNATURE")
    if type(new_password) is not str or not 16<=len(new_password)<=256:
        raise RecoveryDenied("M42270_PASSWORD")
    reserve(c,signatures[0])
    if conn is not None:
        return apply(conn,c,signatures,new_password)
    with connect() as fresh:
        return apply(fresh,c,signatures,new_password)


def apply(conn,c,signatures,new_password):
    # Internal synthetic executor; not an API. Caller must use reset().
    gate()
    prior_attest(conn)
    with conn.transaction():
        a,v,state,q,now=context(conn,c)
        verify_reset(c,expected=c,current=a[6],recovery=state[1],
                     reviewer=v[6],signatures=signatures,now=now)
        hash_digest(a[5])
        if not matches(q[4],new_password) or matches(a[5],new_password):
            raise RecoveryDenied("M42270_PASSWORD")
        digest=sha256(c.new_recovery).hexdigest()
        if conn.execute("SELECT 1 FROM m42240.authenticator_history WHERE actor=%s AND key_digest=%s",
                        (c.actor,digest)).fetchone():
            raise RecoveryDenied("M42270_RETIRED_KEY")
        conn.execute("UPDATE m42240.identity SET password_hash=%s WHERE id=%s",(q[4],c.actor))
        conn.execute("UPDATE m42240.authenticator_state SET generation=generation+1,recovery_key=%s WHERE actor=%s",
                     (c.new_recovery,c.actor))
        conn.execute("INSERT INTO m42240.authenticator_history VALUES(%s,%s)",(c.actor,digest))
        conn.execute("UPDATE m42240.reset_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
        conn.execute("UPDATE m42240.authenticator_challenge SET consumed=true WHERE actor=%s AND NOT consumed",(c.actor,))
        conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(c.actor,))
        conn.execute("INSERT INTO m42240.reset_event VALUES(%s,%s,%s,%s,%s)",
                     (c.challenge,c.actor,c.reviewer,c.generation+1,sha256(payload(c,"POSSESSION")).hexdigest()))
        if db_now(conn)>=c.expires:
            raise RecoveryDenied("M42270_EXPIRY")
    return "PASSWORD_RESET_SYNTHETIC_ONLY"


@pytest.fixture(scope="module",autouse=True)
def install():
    with connect() as conn:
        with conn.transaction():
            conn.execute(DDL)


def proposed(enrolled,new_key=None,password="synthetic-new-password-123"):
    # Privileged fixture only: no claim of authenticated challenge issuance.
    old,recovery=enrolled
    key=new_key or Ed25519PrivateKey.generate()
    encoded=HASHER.hash(password)
    with connect() as conn:
        generation=conn.execute("SELECT generation FROM m42240.authenticator_state WHERE actor=%s",
                                (old[0].master,)).fetchone()[0]
        c=Reset(old[0].master,old[0].reviewer,uuid4(),generation,db_now(conn)+90,
                hash_digest(encoded),public(key))
        conn.execute("INSERT INTO m42240.reset_challenge VALUES(%s,%s,%s,%s,%s,%s,%s,false)",
                     (c.challenge,c.actor,c.reviewer,c.generation,c.expires,encoded,c.new_recovery))
    signatures=tuple(k.sign(payload(c,p)) for k,p in zip((old[1],recovery,key,old[2]),PURPOSES))
    return c,signatures,password


def snapshot(c):
    with connect() as conn:
        return (
          conn.execute("SELECT i.password_hash,a.generation,a.recovery_key FROM m42240.identity i JOIN m42240.authenticator_state a ON a.actor=i.id WHERE i.id=%s",(c.actor,)).fetchone(),
          conn.execute("SELECT count(*) FROM m42240.session WHERE actor=%s AND NOT revoked",(c.actor,)).fetchone()[0],
          conn.execute("SELECT consumed FROM m42240.reset_challenge WHERE id=%s",(c.challenge,)).fetchone()[0],
          conn.execute("SELECT count(*) FROM m42240.reset_event WHERE actor=%s",(c.actor,)).fetchone()[0])


def budget(c):
    with connect() as conn:
        r=conn.execute("SELECT attempts FROM m42240.reset_budget WHERE actor=%s",(c.actor,)).fetchone()
        return r[0] if r else 0


def test_reset_atomic_revocation(enrolled):
    c,s,p=proposed(enrolled)
    other,_,_=proposed(enrolled)
    old,_=old_challenge(enrolled)
    before=snapshot(c)
    assert reset(c,s,p)=="PASSWORD_RESET_SYNTHETIC_ONLY"
    after=snapshot(c)
    assert matches(after[0][0],p) and not matches(after[0][0],enrolled[0][4])
    assert after[0][1:]==(1,c.new_recovery) and after[1:]==(0,True,1)
    assert before[0][0]!=after[0][0]
    assert snapshot(other)[2] is True
    with connect() as conn:
        assert conn.execute("SELECT consumed FROM m42240.authenticator_challenge WHERE id=%s",(old.challenge,)).fetchone()==(True,)
    with pytest.raises(ApprovalDenied):
        submit(enrolled[0])
    with pytest.raises(RecoveryDenied):
        reset(c,s,p)


@pytest.mark.parametrize("idx",range(4))
def test_each_signature_required(enrolled,idx):
    c,s,p=proposed(enrolled)
    before=snapshot(c)
    bad=list(s); bad[idx]=b"\0"*64
    with pytest.raises(RecoveryDenied):
        reset(c,tuple(bad),p)
    assert snapshot(c)==before
    assert budget(c)==(0 if idx==0 else 1)


@pytest.mark.parametrize("field",["actor","reviewer","challenge","generation","password_digest","new_recovery"])
def test_context_binding(enrolled,field):
    c,s,p=proposed(enrolled)
    values=dict(actor=uuid4(),reviewer=uuid4(),challenge=uuid4(),generation=1,
                password_digest="f"*64,new_recovery=public(Ed25519PrivateKey.generate()))
    before=snapshot(c)
    with pytest.raises(RecoveryDenied):
        reset(replace(c,**{field:values[field]}),s,p)
    assert snapshot(c)==before and budget(c)==0


def test_wrong_new_password(enrolled):
    c,s,p=proposed(enrolled)
    before=snapshot(c)
    with pytest.raises(RecoveryDenied,match="PASSWORD"):
        reset(c,s,"different-synthetic-password")
    assert snapshot(c)==before and budget(c)==1


def test_old_password_reuse(enrolled):
    c,s,p=proposed(enrolled,password=enrolled[0][4])
    with pytest.raises(RecoveryDenied,match="PASSWORD"):
        reset(c,s,p)
    assert snapshot(c)[0][1]==0


def test_old_recovery_key_reuse(enrolled):
    c,s,p=proposed(enrolled,new_key=enrolled[1])
    with pytest.raises(RecoveryDenied):
        reset(c,s,p)
    assert snapshot(c)[0][1]==0


def test_reviewer_revoked(enrolled):
    c,s,p=proposed(enrolled)
    with connect() as conn:
        conn.execute("UPDATE m42240.identity SET reviewer_eligible=false WHERE id=%s",(c.reviewer,))
    with pytest.raises(RecoveryDenied):
        reset(c,s,p)
    assert snapshot(c)[0][1]==0


def test_expiry(enrolled):
    c,s,p=proposed(enrolled)
    with connect() as conn:
        conn.execute("UPDATE m42240.reset_challenge SET expires=0 WHERE id=%s",(c.challenge,))
    with pytest.raises(RecoveryDenied):
        reset(c,s,p)
    assert snapshot(c)[0][1]==0


def test_budget_across_challenges(enrolled):
    pairs=[proposed(enrolled) for _ in range(4)]
    for c,s,p in pairs[:LIMIT]:
        bad=(s[0],b"\0"*64,s[2],s[3])
        with pytest.raises(RecoveryDenied,match="SIGNATURE"):
            reset(c,bad,p)
    with pytest.raises(RecoveryDenied,match="RATE_LIMIT"):
        reset(*pairs[-1])
    assert budget(pairs[0][0])==LIMIT


def test_concurrency_one_winner(enrolled):
    pairs=[proposed(enrolled) for _ in range(6)]
    def attempt(pair):
        try:
            return reset(*pair)
        except RecoveryDenied:
            return "DENIED"
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(attempt,pairs))
    assert results.count("PASSWORD_RESET_SYNTHETIC_ONLY")==1
    assert results.count("DENIED")==5
    assert snapshot(pairs[0][0])[1:]==(0,True,1)


def test_business_rollback_does_not_refund_budget(enrolled):
    c,s,p=proposed(enrolled)
    before=snapshot(c)
    with connect() as conn:
        with pytest.raises(RuntimeError,match="synthetic_rollback"):
            with conn.transaction():
                assert reset(c,s,p,conn=conn)=="PASSWORD_RESET_SYNTHETIC_ONLY"
                raise RuntimeError("synthetic_rollback")
    assert snapshot(c)==before and budget(c)==1
    assert reset(c,s,p)=="PASSWORD_RESET_SYNTHETIC_ONLY"


def test_other_identity_preserved(enrolled):
    c,s,p=proposed(enrolled)
    with connect() as conn:
        other=uuid4()
        conn.execute("INSERT INTO m42240.identity VALUES(%s,true,true,false,true,%s,%s)",
                     (other,HASHER.hash("other-synthetic-password"),public(Ed25519PrivateKey.generate())))
        sid=uuid4()
        conn.execute("INSERT INTO m42240.session VALUES(%s,%s,%s,'MASTER',%s,false)",
                     (sid,other,"d"*64,c.expires))
    assert reset(c,s,p)=="PASSWORD_RESET_SYNTHETIC_ONLY"
    with connect() as conn:
        assert conn.execute("SELECT revoked FROM m42240.session WHERE id=%s",(sid,)).fetchone()==(False,)


def test_gate_before_connect(monkeypatch):
    monkeypatch.setenv("CI_M42270_DISPOSABLE","0")
    with pytest.raises(RuntimeError,match="M42270_DISPOSABLE_ONLY"):
        connect()
