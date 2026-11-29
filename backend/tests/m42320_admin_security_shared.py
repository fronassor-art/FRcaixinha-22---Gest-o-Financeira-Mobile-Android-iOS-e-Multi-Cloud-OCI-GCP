"""Shared transaction helpers for existing Admin CI candidates, never production.
Caller must hold the actor identity lock for budget/invalidation.
"""
from app.m42270_password_recovery_candidate import RecoveryDenied
from m42260_authenticator_lifecycle_disposable import attest
from m42230_invitation_transaction_disposable import db_now
from m42340_identity_key_ownership_disposable import check_key_ownership

LIMIT,WINDOW=4,60
CHALLENGES=("admin_reset_challenge","admin_replace_challenge","reset_challenge","authenticator_challenge")


def locked_context(conn,c,prefix):
    attest(conn)
    rows=conn.execute("""SELECT id,active,master,reviewer_eligible,email_verified,password_hash,public_key
      FROM m42240.identity WHERE id IN (%s,%s) ORDER BY id FOR UPDATE""",(c.actor,c.reviewer)).fetchall()
    by_id={r[0]:r for r in rows}
    a,v=by_id.get(c.actor),by_id.get(c.reviewer)
    if not a or not v or not (a[1] and not a[2] and a[4] and v[1] and v[3] and v[4]):
        raise RecoveryDenied(prefix+"_IDENTITY")
    g=conn.execute("""SELECT actor,tenant,role,revision,active_from,active_until,revoked
       FROM m42240.admin_role_grant WHERE id=%s FOR UPDATE""",(c.grant,)).fetchone()
    t=conn.execute("SELECT active FROM m42240.tenant WHERE id=%s FOR UPDATE",(c.tenant,)).fetchone()
    state=conn.execute("SELECT generation,recovery_key FROM m42240.authenticator_state WHERE actor=%s FOR UPDATE",(c.actor,)).fetchone()
    now=db_now(conn)
    if (not g or g[:4]!=(c.actor,c.tenant,"TENANT_ADMIN",c.grant_version)
            or g[6] or not g[4]<=now<g[5] or c.expires>g[5] or t!=(True,)
            or not state or state[0]!=c.generation or not now<c.expires<=now+120):
        raise RecoveryDenied(prefix+"_SCOPE")
    return a,v,state,now


def charge_locked(conn,actor,now,prefix):
    attest(conn)
    row=conn.execute("SELECT window_start,attempts,last_seen FROM m42240.admin_recovery_budget WHERE actor=%s FOR UPDATE",(actor,)).fetchone()
    if row is None:
        conn.execute("INSERT INTO m42240.admin_recovery_budget VALUES(%s,%s,1,%s)",(actor,now,now))
    elif now<row[2]:
        raise RecoveryDenied(prefix+"_CLOCK")
    elif now>=row[0]+WINDOW:
        conn.execute("UPDATE m42240.admin_recovery_budget SET window_start=%s,attempts=1,last_seen=%s WHERE actor=%s",(now,now,actor))
    elif row[1]>=LIMIT:
        raise RecoveryDenied(prefix+"_RATE_LIMIT")
    else:
        conn.execute("UPDATE m42240.admin_recovery_budget SET attempts=attempts+1,last_seen=%s WHERE actor=%s",(now,actor))


def invalidate_locked(conn,actor):
    attest(conn)
    conn.execute("UPDATE m42240.session SET revoked=true WHERE actor=%s AND NOT revoked",(actor,))
    for table in CHALLENGES:
        conn.execute("UPDATE m42240."+table+" SET consumed=true WHERE actor=%s AND NOT consumed",(actor,))


def verify_key_ownership_locked(conn, actor, reviewer, current, reviewer_key, new_key):
    attest(conn)
    if actor == reviewer:
        raise RecoveryDenied("M42330_KEY_SEPARATION")
    check_key_ownership(conn, tuple((key,actor) for key in current)+((reviewer_key,reviewer),),
                        (new_key,), RecoveryDenied)
