"""Shared ownership protocol for existing attested disposable PG18 only.

No database constraint or real identity registry. Every cooperating writer
uses the same lock domain; direct privileged fixture writes are not covered.
"""
from hashlib import sha256
from m42230_invitation_transaction_disposable import attest


def lock_identities(conn,*actors):
    attest(conn)
    for actor in sorted(set(actors)):
        conn.execute("SELECT id FROM m42240.identity WHERE id=%s FOR UPDATE",(actor,)).fetchone()


def check_key_ownership(conn, current, prospective, denied):
    attest(conn)
    keys=tuple(key for key,_ in current)+tuple(prospective)
    if (any(type(k) is not bytes or len(k)!=32 for k in keys)
            or len(set(keys))!=len(keys)):
        raise denied("M42330_KEY_SEPARATION")
    if conn.execute("SHOW transaction_isolation").fetchone()!=("read committed",):
        raise denied("M42330_ISOLATION")
    # Preserve M42330 lock namespace so Master and Admin serialize together.
    lock_ids=sorted({int.from_bytes(sha256(b"FR_FINANCE_ADMIN_KEY_V1|"+k).digest()[:8],
                                   "big",signed=True) for k in keys})
    for lock_id in lock_ids:
        conn.execute("SELECT pg_advisory_xact_lock(%s::bigint)",(lock_id,))
    for key,owner in (*current,*((k,None) for k in prospective)):
        owners=conn.execute("""
            SELECT id FROM m42240.identity WHERE public_key=%s
            UNION SELECT actor FROM m42240.authenticator_state WHERE recovery_key=%s
            UNION SELECT actor FROM m42240.authenticator_history WHERE key_digest=%s
        """,(key,key,sha256(key).hexdigest())).fetchall()
        if (owner is None and owners) or (owner is not None and owners!=[(owner,)]):
            raise denied("M42330_KEY_OWNERSHIP")


def revoke_actor_sessions_locked(conn,actor):
    """M42650: common CI executor for an already authenticated credential change.

    Use inside the caller's transaction with its sorted identity locks acquired
    BEFORE updating credential state. The issuer must use the same lock domain.
    No independent commit, session issuance, authorization, or production SQL.
    """
    from psycopg.pq import TransactionStatus
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("M42650_TRANSACTION_REQUIRED")
    attest(conn)
    lock_identities(conn,actor)
    return conn.execute("""UPDATE m42240.session SET revoked=true
        WHERE actor=%s AND NOT revoked RETURNING id""",(actor,)).fetchall()
