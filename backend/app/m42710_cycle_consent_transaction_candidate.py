"""M42710: transactional consent evidence candidate ONLY in existing disposable CI.

No route, runtime adapter, real financial operation, new credential or grant.
The synthetic owner is deliberately NOT the production executor or custody proof.
"""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .annual_consent import (
    CycleScope, CycleMember, CycleConsentEvent, LockedCycleConsent,
    ConsentCheckpoint, CycleConsentDenied, review_cycle_consent,
)

ENV = {"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1",
       "PGHOST":"127.0.0.1","PGPORT":"5432","PGUSER":"postgres",
       "PGPASSWORD":"ci-test-only","PGDATABASE":"frcaixinha_ci",
       "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}
STAGES=("APPROVAL","RESERVATION","PAYOUT")


@dataclass(frozen=True, slots=True, repr=False)
class ConsentIntent:
    tenant: UUID
    cycle: UUID
    member: UUID
    actor: UUID
    request: UUID
    generation: int
    revision: int
    head: int
    terms: str
    decision: str


def _uid(value):
    return type(value) is UUID and value.int != 0


def intent_message(intent):
    if (type(intent) is not ConsentIntent or not all(_uid(x) for x in
            (intent.tenant,intent.cycle,intent.member,intent.actor,intent.request))
            or any(type(x) is not int or not 0<=x<2**63 for x in
                   (intent.head,intent.generation,intent.revision))
            or not intent.generation or not intent.revision
            or type(intent.terms) is not str or len(intent.terms)!=64
            or any(c not in "0123456789abcdef" for c in intent.terms)
            or type(intent.decision) is not str or intent.decision not in ("SIGNED","REVOKED")):
        raise CycleConsentDenied("M42710_INTENT")
    return json.dumps(["FR_FINANCE_M42710_CI_INTENT_V1",str(intent.tenant),
        str(intent.cycle),str(intent.member),str(intent.actor),str(intent.request),
        intent.generation,intent.revision,intent.head,intent.terms,intent.decision],
        separators=(",",":"),ensure_ascii=True).encode("ascii")


async def _guard(conn):
    if any(os.getenv(k)!=v for k,v in ENV.items()) or not conn.is_in_transaction():
        raise CycleConsentDenied("M42710_DISPOSABLE_ONLY")
    if await conn.fetchval("""SELECT current_database()='frcaixinha_ci'
        AND session_user='postgres' AND current_user='postgres'
        AND inet_server_addr() IS NOT NULL AND inet_server_port()=5432
        AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
        AND current_setting('frfinance.m42710_ci',true)='DISPOSABLE_ONLY'""") is not True:
        raise CycleConsentDenied("M42710_DISPOSABLE_ONLY")


async def _lock(conn,tenant,cycle):
    await _guard(conn)
    if not _uid(tenant) or not _uid(cycle):
        raise CycleConsentDenied("M42710_SCOPE")
    row=await conn.fetchrow("""SELECT * FROM public.m42710_scope
        WHERE tenant=$1 AND cycle=$2 FOR UPDATE""",tenant,cycle)
    if row is None:
        raise CycleConsentDenied("M42710_SCOPE")
    return row


def _db_uuid(value):
    """Normalize typed PostgreSQL UUID columns at the trusted read boundary.

    asyncpg can return its own UUID implementation. Do not change the pure
    domain's exact-type validation or coerce external request identifiers.
    """
    try:
        if not isinstance(value, UUID):
            raise ValueError("invalid database UUID type")
        canonical = UUID(str(value))
        if not _uid(canonical):
            raise ValueError("invalid database UUID")
    except (ValueError, TypeError, AttributeError):
        raise CycleConsentDenied("M42710_DB_UUID") from None
    return canonical


def _scope(row):
    return CycleScope(*(_db_uuid(row[k]) for k in
                        ("tenant","cycle","admin_user","admin_member")),
                      row["terms"],row["starts_at"],row["ends_before"])


async def _now(conn):
    return await conn.fetchval("SELECT clock_timestamp()")


async def _head(conn,tenant,cycle):
    return await conn.fetchval("""SELECT coalesce(max(seq),0) FROM public.m42710_events
        WHERE tenant=$1 AND cycle=$2""",tenant,cycle)


async def record_consent_ci(conn,intent,signature):
    """Own transaction; identical replay is historical evidence, never authorization."""
    payload=intent_message(intent)
    if type(signature) is not bytes or len(signature)!=64 or conn.is_in_transaction():
        raise CycleConsentDenied("M42710_PROOF")
    digest=sha256(payload+signature).hexdigest()
    async with conn.transaction(isolation="read_committed"):
        row=await _lock(conn,intent.tenant,intent.cycle)
        member=await conn.fetchrow("""SELECT * FROM public.m42710_members
          WHERE tenant=$1 AND cycle=$2 AND member=$3""",intent.tenant,intent.cycle,intent.member)
        if (member is None or not member["active"] or member["actor"]!=intent.actor
                or member["generation"]!=intent.generation or intent.member==row["admin_member"]
                or intent.actor==row["admin_user"] or intent.terms!=row["terms"]):
            raise CycleConsentDenied("M42710_ACTOR")
        try:
            Ed25519PublicKey.from_public_bytes(member["key_bytes"]).verify(signature,payload)
        except (InvalidSignature,ValueError,TypeError):
            raise CycleConsentDenied("M42710_PROOF") from None
        prior=await conn.fetchrow("SELECT tenant,cycle,intent_digest FROM public.m42710_events WHERE request=$1",intent.request)
        if prior is not None:
            if (prior["tenant"],prior["cycle"],prior["intent_digest"])!=(intent.tenant,intent.cycle,digest):
                raise CycleConsentDenied("M42710_REPLAY_CONFLICT")
            return "REPLAY_HISTORICAL_CI"
        now=await _now(conn)
        head=await _head(conn,intent.tenant,intent.cycle)
        if (intent.revision!=row["revision"] or intent.head!=head
                or not row["starts_at"]<=now<row["ends_before"]
                or member["active_since"]>now):
            raise CycleConsentDenied("M42710_STALE_INTENT")
        # A concurrent request for the same global id in another scope must fail closed.
        inserted=await conn.fetchval("""INSERT INTO public.m42710_events
          (tenant,cycle,seq,request,member,actor,generation,decision,occurred_at,evidence,intent_digest)
          VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10)
          ON CONFLICT(request) DO NOTHING RETURNING seq""",
          intent.tenant,intent.cycle,head+1,intent.request,intent.member,intent.actor,
          intent.generation,intent.decision,now,digest)
        if inserted!=head+1:
            raise CycleConsentDenied("M42710_REPLAY_CONFLICT")
        return "RECORDED_CI_NOT_AUTHORIZED"


async def change_membership_ci(conn,tenant,cycle,member,active):
    """Synthetic lifecycle fixture uses the same scope lock as reviews."""
    if type(active) is not bool or not _uid(member) or conn.is_in_transaction():
        raise CycleConsentDenied("M42710_MEMBERSHIP")
    async with conn.transaction(isolation="read_committed"):
        row=await _lock(conn,tenant,cycle)
        if member==row["admin_member"]:
            raise CycleConsentDenied("M42710_MEMBERSHIP")
        now=await _now(conn)
        changed=await conn.fetchval("""UPDATE public.m42710_members
          SET active=$4,generation=generation+1,active_since=$5
          WHERE tenant=$1 AND cycle=$2 AND member=$3 AND active<>$4 RETURNING generation""",
          tenant,cycle,member,active,now)
        if changed is None:
            raise CycleConsentDenied("M42710_MEMBERSHIP")
        await conn.execute("UPDATE public.m42710_scope SET revision=revision+1 WHERE tenant=$1 AND cycle=$2",tenant,cycle)


async def _snapshot(conn,row,now):
    scope=_scope(row)
    args=(scope.tenant_id,scope.cycle_id)
    members=await conn.fetch("""SELECT * FROM public.m42710_members
        WHERE tenant=$1 AND cycle=$2 AND active ORDER BY member""",*args)
    events=await conn.fetch("""SELECT * FROM public.m42710_events
        WHERE tenant=$1 AND cycle=$2 ORDER BY seq""",*args)
    return LockedCycleConsent(scope,row["revision"],
        tuple(CycleMember(_db_uuid(m["member"]),_db_uuid(m["actor"]),m["generation"],m["active_since"]) for m in members),
        tuple(CycleConsentEvent(scope,e["seq"],_db_uuid(e["member"]),_db_uuid(e["actor"]),e["generation"],
                                 e["decision"],e["occurred_at"],e["evidence"]) for e in events),now)


@dataclass(frozen=True, slots=True)
class _Operation:
    tenant_id: UUID
    cycle_id: UUID
    loan_id: UUID
    admin_membership_id: UUID
    principal_cents: int


def _operation(row):
    return _Operation(*(_db_uuid(row[k]) for k in
        ("tenant","cycle","loan","member")),row["principal"])


def _review(snapshot,op,stage,at,previous=None):
    return review_cycle_consent(snapshot=snapshot,tenant_id=op.tenant_id,
        cycle_id=op.cycle_id,loan_id=op.loan_id,
        admin_membership_id=op.admin_membership_id,principal_cents=op.principal_cents,
        stage=stage,checked_at=at,previous=previous)


def _receipt(row,op):
    return ConsentCheckpoint(row["stage"],op.tenant_id,op.cycle_id,
        op.loan_id,op.admin_membership_id,op.principal_cents,row["snapshot"],
        row["checked_at"],row["previous"],row["digest"])


async def _bind_original_operation_ci(conn, row, op, stage):
    """Compare candidate evidence against actual legacy rows in disposable CI.

    Table SHARE locks deliberately prevent phantom members and uncoordinated
    legacy writes in this rehearsal. They are NOT a production lock design.
    Original tables remain read-only here. The legacy schema has no trusted
    cycle membership generation or signature version; matching rows alone
    cannot establish those facts or authorize a real financial operation.
    """
    await _guard(conn)
    await conn.execute("""LOCK TABLE public.tenants, public.cycles,
        public.memberships, public.users, public.loans, public.policies
        IN SHARE MODE""")
    original = await conn.fetchrow("""SELECT t.admin_user_id,
        c.start_date::timestamp AT TIME ZONE 'America/Belem' AS starts_at,
        (c.end_date + 1)::timestamp AT TIME ZONE 'America/Belem' AS ends_before,
        l.borrower_membership_id, l.principal, l.status, l.is_admin_loan
        FROM public.loans l
        JOIN public.cycles c ON c.id=l.cycle_id AND c.tenant_id=l.tenant_id
        JOIN public.tenants t ON t.id=l.tenant_id
        JOIN public.policies p ON p.id=l.policy_id AND p.tenant_id=l.tenant_id
            AND p.cycle_id=l.cycle_id AND p.status='ACTIVE'
        WHERE l.tenant_id=$1 AND l.cycle_id=$2 AND l.id=$3
            AND t.status='ATIVO' AND c.status='ABERTO'""",
        op.tenant_id, op.cycle_id, op.loan_id)
    expected_status = {"APPROVAL":"SOLICITADO", "RESERVATION":"APROVADO",
                       "PAYOUT":"RESERVADO"}[stage]
    if (original is None or original["admin_user_id"] != row["admin_user"]
            or original["borrower_membership_id"] != op.admin_membership_id
            or original["principal"] * 100 != op.principal_cents
            or original["starts_at"] != row["starts_at"]
            or original["ends_before"] != row["ends_before"]
            or original["status"] != expected_status
            or not original["is_admin_loan"]):
        raise CycleConsentDenied("M42720_ORIGINAL_OPERATION")
    roster = await conn.fetch("""SELECT m.id, m.user_id, m.role, u.status
        FROM public.memberships m JOIN public.users u ON u.id=m.user_id
        WHERE m.tenant_id=$1 AND m.status='ATIVA' ORDER BY m.id""", op.tenant_id)
    candidates = await conn.fetch("""SELECT member,actor
        FROM public.m42710_members WHERE tenant=$1 AND cycle=$2 AND active
        ORDER BY member""", op.tenant_id, op.cycle_id)
    # Never silently omit a suspended identity, unknown role or duplicate
    # identity. Tenant-wide legacy membership is only a conservative proxy.
    if (not roster or any(m["status"] != "ACTIVE" for m in roster)
            or len({m["user_id"] for m in roster}) != len(roster)
            or any(m["role"] != ("TENANT_ADMIN" if m["id"] == op.admin_membership_id
                                 else "TENANT_MEMBER") for m in roster)
            or {(m["id"],m["user_id"]) for m in roster}
               != {(m["member"],m["actor"]) for m in candidates}
            or (op.admin_membership_id, row["admin_user"]) not in
               {(m["id"],m["user_id"]) for m in roster}):
        raise CycleConsentDenied("M42720_ORIGINAL_ROSTER")


async def review_original_operation_ci(conn, tenant, cycle, loan, stage):
    """Persist candidate receipts only after original-schema binding in CI."""
    return await review_operation_ci(conn, tenant, cycle, loan, stage,
                                     _bind_original=True)


async def review_operation_ci(conn,tenant,cycle,loan,stage,*,_bind_original=False):
    """Derive scope and principal from locked storage; commit evidence or suspension.
    
    A committed synthetic receipt never authorizes a financial operation.
    Replays are accepted only for the current stage with unchanged consent.
    """
    if type(stage) is not str or stage not in STAGES or not _uid(loan) or conn.is_in_transaction():
        raise CycleConsentDenied("M42710_OPERATION")
    async with conn.transaction(isolation="read_committed"):
        row=await _lock(conn,tenant,cycle)
        op=await conn.fetchrow("""SELECT * FROM public.m42710_operations
          WHERE tenant=$1 AND cycle=$2 AND loan=$3""",tenant,cycle,loan)
        if op is None:
            raise CycleConsentDenied("M42710_OPERATION")
        op=_operation(op)
        if ((op.tenant_id,op.cycle_id,op.loan_id)!=(tenant,cycle,loan)
                or op.admin_membership_id!=_db_uuid(row["admin_member"])):
            raise CycleConsentDenied("M42710_OPERATION")
        if _bind_original is True:
            await _bind_original_operation_ci(conn,row,op,stage)
        args=(tenant,cycle,loan)
        if await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM public.m42710_suspensions
            WHERE tenant=$1 AND cycle=$2 AND loan=$3)""",*args):
            return "SUSPENDED_CI",None
        receipts=await conn.fetch("""SELECT * FROM public.m42710_receipts
            WHERE tenant=$1 AND cycle=$2 AND loan=$3 ORDER BY
            CASE stage WHEN 'APPROVAL' THEN 0 WHEN 'RESERVATION' THEN 1 ELSE 2 END""",*args)
        idx=STAGES.index(stage)
        if len(receipts) not in (idx,idx+1) or tuple(x["stage"] for x in receipts)!=STAGES[:len(receipts)]:
            raise CycleConsentDenied("M42710_STAGE")
        now=await _now(conn)
        snapshot=await _snapshot(conn,row,now)
        try:
            # Rebuild each persisted phase from the same locked history,
            # checking its original time, exact chain and digest.
            prev=None
            for saved in receipts:
                old=_receipt(saved,op)
                rebuilt=_review(replace(snapshot,observed_at=old.checked_at),
                    op,old.stage,old.checked_at,prev)
                if rebuilt!=old or old.checked_at>now:
                    raise CycleConsentDenied("M42710_HISTORY_CHANGED")
                prev=old
            if len(receipts)==idx+1:
                # Still require current authorization; historical replay alone
                # is not sufficient even if every stored receipt matched.
                old=prev
                parent=_receipt(receipts[idx-1],op) if idx else None
                fresh=_review(snapshot,op,stage,now,parent)
                if fresh.snapshot_sha256!=old.snapshot_sha256:
                    raise CycleConsentDenied("M42710_HISTORY_CHANGED")
                return "REPLAY_CURRENT_CI_NOT_AUTHORIZED",old.digest
            proof=_review(snapshot,op,stage,now,prev)
        except CycleConsentDenied:
            if receipts:
                await conn.execute("""INSERT INTO public.m42710_suspensions
                    (tenant,cycle,loan,stage,reason,recorded_at)
                    VALUES($1,$2,$3,$4,'CONSENT_CHANGED_OR_INVALID', $5)""",*args,stage,now)
                return "SUSPENDED_CI",None
            return "DENIED_CI",None
        await conn.execute("""INSERT INTO public.m42710_receipts
          (tenant,cycle,loan,stage,snapshot,checked_at,previous,digest)
          VALUES($1,$2,$3,$4,$5,$6,$7,$8)""",*args,stage,proof.snapshot_sha256,
          proof.checked_at,proof.previous_sha256,proof.digest)
        return "RECORDED_CI_NOT_AUTHORIZED",proof.digest
