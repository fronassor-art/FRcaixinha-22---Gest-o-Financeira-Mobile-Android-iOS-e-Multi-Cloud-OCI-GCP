"""M42430 pure verifier tests; synthetic Ed25519 signer remains outside SQL."""
from dataclasses import replace
from uuid import UUID,uuid4
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from app.m42430_security_evidence_candidate import (
    Scope,Event,Anchor,SignedAnchor,EvidenceDenied,MAX_EVENTS,KINDS,
    roots,snapshot,anchor_message,verify_continuity,
)


def signed(key,scope,events):
    a=snapshot(scope,events)
    return SignedAnchor(a,key.sign(anchor_message(a)))


def pub(key):
    return key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)


@pytest.fixture
def sample():
    scope=Scope(uuid4(),"tenant",uuid4())
    key=Ed25519PrivateKey.generate()
    rows=(Event(1,100),Event(2,101),Event(3,102))
    return scope,key,rows,signed(key,scope,rows[:2]),signed(key,scope,rows)


@pytest.mark.parametrize("kind",KINDS)
def test_scope_and_genesis(kind):
    scope=Scope(uuid4(),kind,uuid4())
    key=Ed25519PrivateKey.generate()
    rows=(Event(1,100),)
    old=signed(key,scope,())
    new=signed(key,scope,rows)
    assert verify_continuity(scope,rows,old,new,pub(key))==new.anchor


def test_equal_checkpoint_and_extension(sample):
    scope,key,rows,old,new=sample
    assert verify_continuity(scope,rows,old,new,pub(key))==new.anchor
    assert verify_continuity(scope,rows,new,new,pub(key))==new.anchor
    assert roots(scope,rows)[:3]==roots(scope,rows[:2])


@pytest.mark.parametrize("mutation",["prefix","tail","truncate","append","reorder","duplicate","gap"])
def test_history_tamper(sample,mutation):
    scope,key,rows,old,new=sample
    bad={
        "prefix":(replace(rows[0],recorded_us=500),*rows[1:]),
        "tail":(*rows[:2],replace(rows[2],recorded_us=500)),
        "truncate":rows[:2],
        "append":(*rows,Event(4,103)),
        "reorder":(rows[1],rows[0],rows[2]),
        "duplicate":(rows[0],rows[0],rows[2]),
        "gap":(rows[0],Event(3,101),Event(4,102)),
    }[mutation]
    with pytest.raises(EvidenceDenied):
        verify_continuity(scope,bad,old,new,pub(key))


def test_signed_rollback_and_signed_fork(sample):
    scope,key,rows,old,new=sample
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        verify_continuity(scope,rows[:2],new,old,pub(key))
    fork=(Event(1,900),*rows[1:])
    with pytest.raises(EvidenceDenied,match="PREFIX"):
        verify_continuity(scope,fork,old,signed(key,scope,fork),pub(key))


@pytest.mark.parametrize("field",["deployment","kind","object_id"])
def test_cross_scope(sample,field):
    scope,key,rows,old,new=sample
    other=replace(scope,**{field:"identity" if field=="kind" else uuid4()})
    with pytest.raises(EvidenceDenied,match="SCOPE"):
        verify_continuity(other,rows,old,new,pub(key))


@pytest.mark.parametrize("which",["old","new","key","count","root"])
def test_signatures(sample,which):
    scope,key,rows,old,new=sample
    public=pub(key)
    if which=="old": old=replace(old,signature=bytes(64))
    elif which=="new": new=replace(new,signature=bytes(64))
    elif which=="key": public=pub(Ed25519PrivateKey.generate())
    elif which=="count": new=replace(new,anchor=replace(new.anchor,count=2))
    else: new=replace(new,anchor=replace(new.anchor,root=bytes(32)))
    with pytest.raises(EvidenceDenied,match="SIGNATURE"):
        verify_continuity(scope,rows,old,new,public)


@pytest.mark.parametrize("bad",[
    (Event(True,100),),(Event(1,True),),(Event(1,-1),),(Event(1,2**63),),
    (Event(2,100),),[Event(1,100)],(None,),
])
def test_invalid_events(bad):
    with pytest.raises(EvidenceDenied):
        snapshot(Scope(uuid4(),"tenant",uuid4()),bad)


@pytest.mark.parametrize("kind,limit",[("tenant",MAX_EVENTS),("session_revocation",1)])
def test_bound(kind,limit):
    scope=Scope(uuid4(),kind,uuid4())
    assert snapshot(scope,tuple(Event(i,100) for i in range(1,limit+1))).count==limit
    with pytest.raises(EvidenceDenied):
        snapshot(scope,tuple(Event(i,100) for i in range(1,limit+2)))


@pytest.mark.parametrize("bad",[
    Scope(UUID(int=0),"tenant",uuid4()),Scope(uuid4(),"unknown",uuid4()),
    Scope(uuid4(),"tenant",UUID(int=0)),
])
def test_invalid_scope(bad):
    with pytest.raises(EvidenceDenied):
        snapshot(bad,())


def test_invalid_anchor_fields(sample):
    scope,key,rows,old,new=sample
    for anchor in (Anchor(scope,True,bytes(32)),Anchor(scope,-1,bytes(32)),
                   Anchor(scope,MAX_EVENTS+1,bytes(32)),Anchor(scope,1,b"short")):
        with pytest.raises(EvidenceDenied):
            anchor_message(anchor)


def test_domain_separation(sample):
    scope,key,rows,old,new=sample
    assert snapshot(scope,rows).root!=snapshot(replace(scope,kind="identity"),rows).root
    assert snapshot(scope,()).root!=snapshot(scope,rows).root
    assert b"FR_FINANCE_M42430_EVIDENCE_V1\x00ANCHOR\x00" in anchor_message(new.anchor)
