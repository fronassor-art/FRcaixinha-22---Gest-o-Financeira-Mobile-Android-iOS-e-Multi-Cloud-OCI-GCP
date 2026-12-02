"""Motor puro de verificação da autorização anual, sem efeito financeiro.

A coleta de assinaturas e a persistência ainda não estão ligadas a este motor.
"""
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Iterable
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ActiveMember:
    membership_id: str
    user_id: str


@dataclass(frozen=True)
class ConsentEvent:
    tenant_id: str
    cycle_year: int
    beneficiary_admin_user_id: str
    voter_membership_id: str
    terms_version: str
    kind: str  # SIGNED ou REVOKED
    occurred_at: datetime


@dataclass(frozen=True)
class AnnualConsentAssessment:
    authorized: bool
    required_count: int
    signed_count: int
    missing_membership_ids: tuple[str, ...]
    reason: str


def assess_annual_consent(*, tenant_id: str, cycle_year: int, admin_user_id: str,
                          members: Iterable[ActiveMember], events: Iterable[ConsentEvent],
                          terms_version: str, at: datetime) -> AnnualConsentAssessment:
    """Exige assinatura vigente de cada outro membro ativo; revogação prevalece."""
    if at.tzinfo is None or not terms_version:
        raise ValueError('Data com fuso e versão dos termos são obrigatórias.')
    local_day = at.astimezone(ZoneInfo('America/Belem')).date()
    if local_day.year != cycle_year:
        return AnnualConsentAssessment(False, 0, 0, (), 'FORA_DO_CICLO')
    active_members = tuple(members)
    if (any(not m.membership_id or not m.user_id for m in active_members) or
            len({m.membership_id for m in active_members}) != len(active_members)):
        return AnnualConsentAssessment(False, 0, 0, (), 'VINCULOS_INVALIDOS')
    if not any(m.user_id == admin_user_id for m in active_members):
        return AnnualConsentAssessment(False, 0, 0, (), 'ADMIN_NAO_MEMBRO_ATIVO')
    required = {m.membership_id for m in active_members if m.user_id != admin_user_id}
    if not required:
        return AnnualConsentAssessment(False, 0, 0, (), 'SEM_OUTROS_MEMBROS')
    latest: dict[str, ConsentEvent] = {}
    for event in events:
        if (event.tenant_id != tenant_id or event.cycle_year != cycle_year
                or event.beneficiary_admin_user_id != admin_user_id
                or event.terms_version != terms_version
                or event.voter_membership_id not in required
                or event.occurred_at.tzinfo is None or event.occurred_at > at):
            continue
        previous = latest.get(event.voter_membership_id)
        if (previous is None or event.occurred_at > previous.occurred_at or
                (event.occurred_at == previous.occurred_at and
                 previous.kind == 'SIGNED' and event.kind != 'SIGNED')):
            # Mesmo instante: revogação ou estado desconhecido prevalece,
            # independentemente da ordem dos eventos.
            latest[event.voter_membership_id] = event
    signed = {member_id for member_id, event in latest.items() if event.kind == 'SIGNED'}
    missing = tuple(sorted(required - signed))
    return AnnualConsentAssessment(
        not missing, len(required), len(signed), missing,
        'UNANIME_VIGENTE' if not missing else 'ANUENCIA_PENDENTE_OU_REVOGADA')


# M42700 — cycle-scoped candidate; the year-based function above remains
# historical and MUST NOT be used for the V2.3 cross-year cycle.
from hashlib import sha256
import json
import re
from uuid import UUID
from datetime import timezone

_HEX = re.compile(r"[0-9a-f]{64}\Z")
_STAGES = ("APPROVAL", "RESERVATION", "PAYOUT")


class CycleConsentDenied(ValueError):
    """Fixed error codes, no identities, credentials or private evidence."""


@dataclass(frozen=True, slots=True)
class CycleScope:
    tenant_id: UUID
    cycle_id: UUID
    admin_user_id: UUID
    admin_membership_id: UUID
    terms_sha256: str
    starts_at: datetime
    ends_before: datetime


@dataclass(frozen=True, slots=True)
class CycleMember:
    membership_id: UUID
    user_id: UUID
    generation: int
    active_since: datetime


@dataclass(frozen=True, slots=True)
class CycleConsentEvent:
    scope: CycleScope
    sequence: int
    membership_id: UUID
    actor_id: UUID
    generation: int
    decision: str
    occurred_at: datetime
    evidence_sha256: str


@dataclass(frozen=True, slots=True, repr=False)
class LockedCycleConsent:
    scope: CycleScope
    membership_revision: int
    members: tuple[CycleMember, ...]
    events: tuple[CycleConsentEvent, ...]
    observed_at: datetime


@dataclass(frozen=True, slots=True, repr=False)
class ConsentCheckpoint:
    stage: str
    tenant_id: UUID
    cycle_id: UUID
    loan_id: UUID
    admin_membership_id: UUID
    principal_cents: int
    snapshot_sha256: str
    checked_at: datetime
    previous_sha256: str
    digest: str


def _need(ok, code):
    if not ok:
        raise CycleConsentDenied("M42700_" + code)


def _uuid(x):
    return type(x) is UUID and x.int != 0


def _hash(x):
    return type(x) is str and _HEX.fullmatch(x) is not None and x != "0"*64


def _counter(x):
    return type(x) is int and 1 <= x < 2**63


def _time(x):
    _need(type(x) is datetime and x.tzinfo is not None and x.utcoffset() is not None, "TIME")
    return x.astimezone(timezone.utc)


def _canonical(domain, fields):
    return sha256(json.dumps([domain,fields],sort_keys=True,separators=(",",":"),
                             ensure_ascii=True).encode("ascii")).hexdigest()


def _scope_fields(scope):
    _need(type(scope) is CycleScope and all(_uuid(x) for x in (
        scope.tenant_id,scope.cycle_id,scope.admin_user_id,scope.admin_membership_id))
        and _hash(scope.terms_sha256), "SCOPE")
    start,end=_time(scope.starts_at),_time(scope.ends_before)
    _need(start<end,"CYCLE")
    return [str(scope.tenant_id),str(scope.cycle_id),str(scope.admin_user_id),
            str(scope.admin_membership_id),scope.terms_sha256,start.isoformat(),end.isoformat()]


def _snapshot_digest(snapshot, now):
    """Requires a complete authoritative snapshot held under executor locks.

    Completeness, revision monotonicity, signature custody and evidence hashes
    must be established by the future trusted executor. No DB or verifier here.
    """
    _need(type(snapshot) is LockedCycleConsent,"SNAPSHOT")
    scope=snapshot.scope
    fields=_scope_fields(scope)
    start,end=_time(scope.starts_at),_time(scope.ends_before)
    _need(start<=now<end and _time(snapshot.observed_at)==now,"STALE_OR_OUTSIDE_CYCLE")
    _need(_counter(snapshot.membership_revision) and type(snapshot.members) is tuple
          and 2<=len(snapshot.members)<=10000 and type(snapshot.events) is tuple
          and len(snapshot.events)<=100000,"INVENTORY")
    members={}
    users=set()
    for m in snapshot.members:
        _need(type(m) is CycleMember and _uuid(m.membership_id) and _uuid(m.user_id)
              and _counter(m.generation) and m.membership_id not in members
              and m.user_id not in users,"MEMBERSHIP")
        _need(_time(m.active_since)<=now,"MEMBERSHIP")
        members[m.membership_id]=m
        users.add(m.user_id)
    admin=members.get(scope.admin_membership_id)
    _need(admin is not None and admin.user_id==scope.admin_user_id,"ADMIN")
    latest={}
    last_time=start
    encoded_events=[]
    for seq,event in enumerate(snapshot.events,1):
        _need(type(event) is CycleConsentEvent and type(event.sequence) is int
              and event.sequence==seq and event.scope==scope
              and _uuid(event.membership_id) and _uuid(event.actor_id)
              and _counter(event.generation) and _hash(event.evidence_sha256)
              and event.decision in ("SIGNED","REVOKED")
              and event.actor_id!=scope.admin_user_id
              and event.membership_id!=scope.admin_membership_id,"EVENT")
        stamp=_time(event.occurred_at)
        _need(last_time<=stamp<=now,"EVENT_ORDER")
        last_time=stamp
        member=members.get(event.membership_id)
        if member is not None:
            _need(event.generation<=member.generation,"GENERATION")
            if event.generation==member.generation:
                _need(event.actor_id==member.user_id and stamp>=_time(member.active_since),"ACTOR")
                previous=latest.get(member.membership_id)
                # Equal timestamps cannot restore an effective revocation.
                if previous is None or _time(previous.occurred_at)<stamp or event.decision=="REVOKED":
                    latest[member.membership_id]=event
        encoded_events.append([seq,str(event.membership_id),str(event.actor_id),
                               event.generation,event.decision,stamp.isoformat(),event.evidence_sha256])
    required=set(members)-{scope.admin_membership_id}
    _need(required and all(k in latest and latest[k].decision=="SIGNED" for k in required),
          "UNANIMITY")
    roster=sorted([str(m.membership_id),str(m.user_id),m.generation,
                   _time(m.active_since).isoformat()] for m in members.values())
    return _canonical("FR_FINANCE_M42700_SNAPSHOT_V1",
                      [fields,snapshot.membership_revision,roster,encoded_events])


def _checkpoint_digest(stage,tenant,cycle,loan,admin,amount,snapshot,at,previous):
    return _canonical("FR_FINANCE_M42700_CHECKPOINT_V1",
                      [stage,str(tenant),str(cycle),str(loan),str(admin),amount,
                       snapshot,_time(at).isoformat(),previous])


def review_cycle_consent(*,snapshot,tenant_id,cycle_id,loan_id,admin_membership_id,
                         principal_cents,stage,checked_at,previous=None):
    """CI/preview evidence only. Caller must retain original committed proof.

    A changed roster, consent history, version or epoch invalidates the old
    operation, including revoke then re-sign. This conservative candidate
    requires renewed review; it is not a production approval or payout.
    """
    _need(type(stage) is str and stage in _STAGES and all(_uuid(x) for x in
          (tenant_id,cycle_id,loan_id,admin_membership_id))
          and type(principal_cents) is int and 0<principal_cents<=999999999999,
          "OPERATION")
    now=_time(checked_at)
    current=_snapshot_digest(snapshot,now)
    _need((snapshot.scope.tenant_id,snapshot.scope.cycle_id,snapshot.scope.admin_membership_id)
          ==(tenant_id,cycle_id,admin_membership_id),"SCOPE_MISMATCH")
    parent=""
    if stage=="APPROVAL":
        _need(previous is None,"PREVIOUS")
    else:
        _need(type(previous) is ConsentCheckpoint
              and previous.stage==_STAGES[_STAGES.index(stage)-1]
              and (previous.tenant_id,previous.cycle_id,previous.loan_id,
                   previous.admin_membership_id,previous.principal_cents)
              ==(tenant_id,cycle_id,loan_id,admin_membership_id,principal_cents)
              and previous.snapshot_sha256==current
              and _time(snapshot.scope.starts_at)<=_time(previous.checked_at)<=now
              and _hash(previous.digest)
              and (previous.previous_sha256=="" if previous.stage=="APPROVAL"
                   else _hash(previous.previous_sha256)),"PREVIOUS")
        _need(previous.digest==_checkpoint_digest(
            previous.stage,tenant_id,cycle_id,loan_id,admin_membership_id,
            principal_cents,current,previous.checked_at,previous.previous_sha256),"PREVIOUS_DIGEST")
        # The same complete roster/history must have been valid at the prior
        # checkpoint, not assembled later and assigned an earlier timestamp.
        prior_time=_time(previous.checked_at)
        _need(_snapshot_digest(replace(snapshot,observed_at=prior_time),prior_time)==current,
              "PREVIOUS_HISTORY")
        parent=previous.digest
    digest=_checkpoint_digest(stage,tenant_id,cycle_id,loan_id,admin_membership_id,
                             principal_cents,current,now,parent)
    return ConsentCheckpoint(stage,tenant_id,cycle_id,loan_id,admin_membership_id,
                             principal_cents,current,now,parent,digest)
