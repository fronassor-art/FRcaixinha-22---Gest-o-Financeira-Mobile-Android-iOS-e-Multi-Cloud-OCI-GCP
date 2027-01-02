from datetime import datetime, timezone, timedelta

import pytest

from app.annual_consent import ActiveMember, ConsentEvent, assess_annual_consent


def event(member, kind, when, year=2027, version='termo-v1'):
    return ConsentEvent('tenant-a', year, 'admin', member, version, kind, when)


def assess(members, events, when):
    return assess_annual_consent(
        tenant_id='tenant-a', cycle_year=2027, admin_user_id='admin',
        members=members, events=events, terms_version='termo-v1', at=when)


def test_unanimity_zero_members_new_member_revocation_and_expiry():
    now = datetime(2027, 6, 1, 12, tzinfo=timezone.utc)
    admin = ActiveMember('admin-link', 'admin')
    one = ActiveMember('member-1', 'user-1')
    two = ActiveMember('member-2', 'user-2')
    assert assess([admin], [], now).reason == 'SEM_OUTROS_MEMBROS'
    assert assess([ActiveMember('member-1', 'user-1')], [], now).reason == 'ADMIN_NAO_MEMBRO_ATIVO'
    signed = [event('member-1', 'SIGNED', now - timedelta(days=1))]
    assert assess([admin, one], signed, now).authorized
    assert not assess([admin, one, two], signed, now).authorized
    signed.append(event('member-2', 'SIGNED', now - timedelta(hours=1)))
    assert assess([admin, one, two], signed, now).authorized
    signed.append(event('member-1', 'REVOKED', now))
    result = assess([admin, one, two], signed, now)
    assert not result.authorized and result.missing_membership_ids == ('member-1',)
    assert assess([admin, one, two], signed, datetime(2028, 1, 10, tzinfo=timezone.utc)).reason == 'FORA_DO_CICLO'


def test_wrong_tenant_version_future_event_and_naive_time_are_rejected():
    now = datetime(2027, 6, 1, tzinfo=timezone.utc)
    member = ActiveMember('m', 'user')
    wrong = [event('m', 'SIGNED', now + timedelta(days=1)),
             event('m', 'SIGNED', now, version='old'),
             ConsentEvent('tenant-b', 2027, 'admin', 'm', 'termo-v1', 'SIGNED', now)]
    assert not assess([member], wrong, now).authorized
    with pytest.raises(ValueError):
        assess([member], [], datetime(2027, 6, 1))


@pytest.mark.asyncio
async def test_legacy_vote_cannot_claim_annual_authorization():
    from fastapi import HTTPException
    from app.dependencies import AuthenticatedSession
    from app.models import AdminConsentVotePayload
    from app.routers.consents import get_admin_self_loan_consent_status, vote_admin_self_loan_consent
    session = AuthenticatedSession('user', 'TENANT_MEMBER', 'tenant-a',
                                   'synthetic@example.invalid', 'Sintético', False)
    status = await get_admin_self_loan_consent_status('tenant-a', None, session)
    assert status.is_unanimous is False
    assert status.status == 'BLOQUEADO_ASSINATURA_ANUAL_INDISPONIVEL'
    with pytest.raises(HTTPException) as error:
        await vote_admin_self_loan_consent(
            'tenant-a', AdminConsentVotePayload(decision='FAVORAVEL'), 'loan', session)
    assert error.value.status_code == 503


# M42700: explicit cycle dates, membership generations and three-stage evidence.
from dataclasses import replace
from uuid import UUID
from app.annual_consent import (
    CycleScope,CycleMember,CycleConsentEvent,LockedCycleConsent,
    CycleConsentDenied,review_cycle_consent,
)

def cycle_uid(n):
    return UUID(int=n)

def cycle_fixture(*,at=None):
    start=datetime(2026,12,10,tzinfo=timezone.utc)
    end=datetime(2027,12,21,tzinfo=timezone.utc)
    now=at or datetime(2027,1,10,tzinfo=timezone.utc)
    scope=CycleScope(cycle_uid(1),cycle_uid(2),cycle_uid(3),cycle_uid(4),"a"*64,start,end)
    admin=CycleMember(cycle_uid(4),cycle_uid(3),1,start)
    one=CycleMember(cycle_uid(5),cycle_uid(6),1,start)
    two=CycleMember(cycle_uid(7),cycle_uid(8),1,start)
    events=tuple(CycleConsentEvent(scope,i,m.membership_id,m.user_id,1,"SIGNED",
                                   start+timedelta(hours=i),str(i)*64)
                 for i,m in enumerate((one,two),1))
    return LockedCycleConsent(scope,1,(admin,one,two),events,now)

def cycle_review(snapshot,stage="APPROVAL",previous=None,**kw):
    args=dict(snapshot=snapshot,tenant_id=snapshot.scope.tenant_id,
              cycle_id=snapshot.scope.cycle_id,loan_id=cycle_uid(9),
              admin_membership_id=snapshot.scope.admin_membership_id,
              principal_cents=15000,stage=stage,checked_at=snapshot.observed_at,previous=previous)
    args.update(kw)
    return review_cycle_consent(**args)

def test_m42700_cross_year_and_three_stages():
    s=cycle_fixture()
    a=cycle_review(s)
    r=cycle_review(replace(s,observed_at=s.observed_at+timedelta(hours=1)),"RESERVATION",a)
    p=cycle_review(replace(s,observed_at=s.observed_at+timedelta(hours=2)),"PAYOUT",r)
    assert a.snapshot_sha256==r.snapshot_sha256==p.snapshot_sha256
    assert p.previous_sha256==r.digest and r.previous_sha256==a.digest
    assert len({a.digest,r.digest,p.digest})==3

@pytest.mark.parametrize("field,value",[
    ("tenant_id",cycle_uid(99)),("cycle_id",cycle_uid(99)),("loan_id",cycle_uid(99)),
    ("admin_membership_id",cycle_uid(99)),("principal_cents",15001),
])
def test_m42700_cross_operation_denied(field,value):
    s=cycle_fixture()
    a=cycle_review(s)
    with pytest.raises(CycleConsentDenied):
        cycle_review(s,"RESERVATION",a,**{field:value})

def test_m42700_no_skip_or_forged_checkpoint():
    s=cycle_fixture()
    a=cycle_review(s)
    for stage,previous in (("RESERVATION",None),("PAYOUT",a),
                           ("RESERVATION",replace(a,digest="f"*64))):
        with pytest.raises(CycleConsentDenied):
            cycle_review(s,stage,previous)

def test_m42700_revocation_and_resign_cannot_revive_old_approval():
    s=cycle_fixture()
    a=cycle_review(s)
    revoke=replace(s.events[0],sequence=3,decision="REVOKED",occurred_at=s.observed_at)
    revoked=replace(s,events=s.events+(revoke,))
    with pytest.raises(CycleConsentDenied,match="UNANIMITY"):
        cycle_review(revoked,"RESERVATION",a)
    stamp=s.observed_at+timedelta(seconds=1)
    resign=replace(revoke,sequence=4,decision="SIGNED",occurred_at=stamp)
    resigned=replace(revoked,events=revoked.events+(resign,),observed_at=stamp)
    assert cycle_review(resigned).stage=="APPROVAL"
    with pytest.raises(CycleConsentDenied,match="PREVIOUS"):
        cycle_review(resigned,"RESERVATION",a)
    tied=replace(resigned,events=revoked.events+(replace(resign,occurred_at=s.observed_at),))
    with pytest.raises(CycleConsentDenied,match="UNANIMITY"):
        cycle_review(tied)

def test_m42700_ingress_exit_and_reentry():
    s=cycle_fixture()
    a=cycle_review(s)
    new=CycleMember(cycle_uid(20),cycle_uid(21),1,s.observed_at)
    with pytest.raises(CycleConsentDenied,match="UNANIMITY"):
        cycle_review(replace(s,members=s.members+(new,),membership_revision=2))
    with pytest.raises(CycleConsentDenied,match="PREVIOUS"):
        cycle_review(replace(s,members=s.members[:2],membership_revision=2),"RESERVATION",a)
    rejoined=replace(s.members[1],generation=2,active_since=s.observed_at)
    with pytest.raises(CycleConsentDenied,match="UNANIMITY"):
        cycle_review(replace(s,members=(s.members[0],rejoined,s.members[2]),membership_revision=3))

@pytest.mark.parametrize("change",["wrong_actor","wrong_terms","future","gap","duplicate_user","no_other","stale","end"])
def test_m42700_invalid_snapshot_denied(change):
    s=cycle_fixture()
    e=s.events[0]
    changes={
        "wrong_actor":replace(s,events=(replace(e,actor_id=cycle_uid(99)),s.events[1])),
        "wrong_terms":replace(s,scope=replace(s.scope,terms_sha256="b"*64)),
        "future":replace(s,events=(e,replace(s.events[1],occurred_at=s.observed_at+timedelta(days=1)))),
        "gap":replace(s,events=(e,replace(s.events[1],sequence=3))),
        "duplicate_user":replace(s,members=(s.members[0],s.members[1],replace(s.members[2],user_id=s.members[1].user_id))),
        "no_other":replace(s,members=s.members[:1]),
        "stale":s,
        "end":replace(s,observed_at=s.scope.ends_before),
    }
    with pytest.raises(CycleConsentDenied):
        cycle_review(changes[change],**({"checked_at":s.observed_at+timedelta(seconds=1)} if change=="stale" else {}))


def test_m42700_backdated_checkpoint_cannot_claim_later_signatures():
    from app.annual_consent import _checkpoint_digest
    s=cycle_fixture()
    a=cycle_review(s)
    earlier=s.scope.starts_at
    forged=replace(a,checked_at=earlier,digest=_checkpoint_digest(
        a.stage,a.tenant_id,a.cycle_id,a.loan_id,a.admin_membership_id,
        a.principal_cents,a.snapshot_sha256,earlier,a.previous_sha256))
    with pytest.raises(CycleConsentDenied,match="EVENT_ORDER"):
        cycle_review(s,"RESERVATION",forged)

def test_m42700_concurrent_pure_reviews_are_deterministic_and_revocation_denies():
    from concurrent.futures import ThreadPoolExecutor
    s=cycle_fixture()
    a=cycle_review(s)
    revoke=replace(s.events[0],sequence=3,decision="REVOKED",occurred_at=s.observed_at)
    changed=replace(s,events=s.events+(revoke,))
    def evaluate(current):
        try:
            return cycle_review(current,"RESERVATION",a).digest
        except CycleConsentDenied:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        values=list(pool.map(evaluate,[s,changed]*8))
    assert len(set(values[::2]))==1 and values[0] is not None
    assert values[1::2]==[None]*8
