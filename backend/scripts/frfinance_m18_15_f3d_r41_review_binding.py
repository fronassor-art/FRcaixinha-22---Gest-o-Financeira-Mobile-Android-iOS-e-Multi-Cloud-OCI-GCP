#!/usr/bin/env python3
"""R41: bind a source-only installation/rollback to a fresh offline review.

Internal supervisor contract, no operational CLI. The caller must establish
an independently authenticated root transport, verify the R27 bundle and
recovery/offline evidence, and own the existing exclusive lock. A digest is
a binding, not a signature or evidence that a supplied observation is true.
"""
import os
import re
from pathlib import Path
import frfinance_m18_15_f3d_r27_supervisor as r27

TOKENS={
    "install":"AUTORIZO_R41_INSTALAR_FONTE_SEM_BANCO",
    "rollback":"AUTORIZO_R41_REVERTER_FONTE_SEM_BANCO",
}
class Blocked(RuntimeError):pass

def req(ok,reason):
    if not ok:raise Blocked(reason)

def hex64(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}",value) is not None

def witness(value):
    req(type(value) is dict and set(value)=={
        "host_sha256","recovery_sha256","services_offline","database_authority"
    },"R41_WITNESS_SCHEMA")
    req(hex64(value["host_sha256"]) and hex64(value["recovery_sha256"])
        and value["services_offline"] is True
        and value["database_authority"]=="TERMUX","R41_WITNESS_NO_GO")
    # Return a detached canonical value; do not emit the raw host/recovery data.
    return dict(value)

def state(tx,guard,operation):
    guard.check()
    current=tx.current()
    if operation=="install":
        req(current==r27.old_delta(tx) and not os.path.lexists(tx.journal),
            "R41_INSTALL_NOT_OLD")
        journal=None
    else:
        req(os.path.lexists(tx.journal),"R41_ROLLBACK_JOURNAL_REQUIRED")
        tx.read_journal()
        # The existing engine rejects unknown source bytes and validates custody.
        import frfinance_m18_15_f3d_source_install as f
        journal=r27.sha(f.r8.regular(tx.journal,f.LIMIT))
        req(current!=r27.old_delta(tx),"R41_ROLLBACK_ALREADY_OLD")
    guard.check()
    return {"current":current,"journal_sha256":journal}

def plan(tx,guard,snapshot,head,bundle_sha256,operation):
    r27.head_ok(head)
    req(hex64(bundle_sha256) and hex64(tx.binding),"R41_BINDING")
    req(operation in TOKENS,"R41_OPERATION")
    before=witness(r27.observe(guard,snapshot))
    first=state(tx,guard,operation)
    req(witness(r27.observe(guard,snapshot))==before
        and state(tx,guard,operation)==first,"R41_REVIEW_DRIFT")
    body={"version":1,"operation":operation,"head":head,
          "bundle_sha256":bundle_sha256,"transaction":tx.binding,
          "witness":before,"source":first}
    return body,r27.sha(r27.canonical(body))

def authorization(operation,digest):
    req(operation in TOKENS and hex64(digest),"R41_AUTHORIZATION_FORMAT")
    return TOKENS[operation]+":"+digest

def apply_reviewed(tx,guard,snapshot,head,bundle_sha256,operation,
                   reviewed_digest,approval):
    """Only callable by a separately authorized supervisor under its lock.

    No automatic retry or rollback on a post-operation observation failure.
    The existing transaction's own failure recovery remains unchanged.
    """
    req(approval==authorization(operation,reviewed_digest),"R41_AUTHORIZATION")
    body,digest=plan(tx,guard,snapshot,head,bundle_sha256,operation)
    req(digest==reviewed_digest,"R41_STALE_REVIEW")
    def checked_snapshot():
        actual=witness(snapshot())
        req(actual==body["witness"],"R41_HOST_OR_RECOVERY_DRIFT")
        return actual
    # Recheck immediately before dispatch, including the journal for rollback.
    req(r27.observe(guard,checked_snapshot)==body["witness"]
        and state(tx,guard,operation)==body["source"],"R41_PRE_DISPATCH_DRIFT")
    if operation=="install":
        result=r27.install_offline(tx,guard,checked_snapshot)
    else:
        result=r27.rollback_offline(tx,guard,checked_snapshot)
    # Do not permit success based only on the engine's return string.
    guard.check()
    tx.read_journal()
    expected=r27.new_delta(tx) if operation=="install" else r27.old_delta(tx)
    req(tx.current()==expected,"R41_POST_SOURCE")
    req(r27.observe(guard,checked_snapshot)==body["witness"],"R41_POST_WITNESS")
    return {"operation":operation,"review_sha256":digest,"result":result,
            "journal_preserved":True,"database_authority":"TERMUX",
            "production":"BLOCKED"}

if __name__=="__main__":
    raise SystemExit("R41_INTERNAL_CONTRACT_NO_OPERATIONAL_CLI")
