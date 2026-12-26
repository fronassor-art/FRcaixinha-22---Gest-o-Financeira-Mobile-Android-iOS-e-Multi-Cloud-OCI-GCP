"""Synthetic external CAS adapter: no files, database or operational service."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier,Lock
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from app.m42430_security_evidence_candidate import (
    Scope,Event,SignedAnchor,EvidenceDenied,snapshot,anchor_message,
)
from app.m42440_anchor_freshness_candidate import witness_message
from app.m42450_trust_state_candidate import (
    TrustState,Advance,state_digest,rotate,rotation_message,
)


def public(k):
    return k.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)


def sign(k,scope,rows):
    a=snapshot(scope,rows)
    return SignedAnchor(a,k.sign(anchor_message(a)))


class SyntheticStore:
    def __init__(self,state):
        self.state=state
        self.lock=Lock()
        self.failure=None

    def read(self,scope):
        with self.lock:
            if self.failure=="read":
                raise OSError("synthetic")
            if self.state.scope!=scope:
                raise KeyError("scope")
            return self.state

    def compare_and_swap(self,scope,expected,new):
        with self.lock:
            if self.failure=="before":
                raise OSError("synthetic")
            if self.state.scope!=scope or state_digest(self.state)!=expected:
                return False
            if self.failure=="false_success":
                return True
            assert new.revision==self.state.revision+1
            self.state=new
            if self.failure=="after":
                raise OSError("synthetic")
            return True


@pytest.fixture
def data():
    scope=Scope(uuid4(),"tenant",uuid4())
    a,w,b,z=(Ed25519PrivateKey.generate() for _ in range(4))
    rows=(Event(1,100),Event(2,101))
    old=TrustState(scope,0,public(a),public(w),sign(a,scope,rows[:1]),(public(a),public(w)))
    return scope,a,w,b,z,rows,old,SyntheticStore(old)


def advance(store,scope,a,w,rows):
    op=Advance(store,scope)
    head=sign(a,scope,rows)
    proof=w.sign(witness_message(op.challenge,head))
    return op,head,proof


def rotation(old,a,w,b,z,rows):
    head=sign(b,old.scope,rows)
    msg=rotation_message(old,public(b),public(z),head)
    return head,tuple(k.sign(msg) for k in (a,w,b,z))


def test_advance_and_reopen(data):
    scope,a,w,b,z,rows,old,store=data
    op,head,proof=advance(store,scope,a,w,rows)
    new=op.accept(rows,head,proof)
    assert new.revision==1 and new.head==head and store.read(scope)==new
    with pytest.raises(EvidenceDenied,match="CONSUMED"):
        op.accept(rows,head,proof)
    other,h,p=advance(store,scope,a,w,rows[:1])
    with pytest.raises(EvidenceDenied,match="ROLLBACK"):
        other.accept(rows[:1],h,p)
    assert store.read(scope)==new


def test_concurrent_cas_only_one_winner(data):
    scope,a,w,b,z,rows,old,store=data
    ops=[advance(store,scope,a,w,rows) for _ in range(4)]
    barrier=Barrier(4,timeout=10)
    def work(args):
        op,h,p=args
        barrier.wait()
        try:return op.accept(rows,h,p)
        except EvidenceDenied as e:
            assert str(e)=="M42450_CONFLICT"
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(work,ops))
    assert results.count(None)==3 and store.read(scope).revision==1


@pytest.mark.parametrize("failure,committed",[
    ("before",False),("after",True),("false_success",False),
])
def test_uncertain_never_retries(data,failure,committed):
    scope,a,w,b,z,rows,old,store=data
    op,h,p=advance(store,scope,a,w,rows)
    store.failure=failure
    with pytest.raises(EvidenceDenied,match="COMMIT_UNCERTAIN"):
        op.accept(rows,h,p)
    with pytest.raises(EvidenceDenied,match="CONSUMED"):
        op.accept(rows,h,p)
    store.failure=None
    assert store.read(scope).revision==int(committed)
    if committed:
        assert store.read(scope).head==h
    else:
        assert store.read(scope)==old


def test_unavailable_bootstrap(data):
    scope,a,w,b,z,rows,old,store=data
    store.failure="read"
    with pytest.raises(EvidenceDenied,match="STORE_UNAVAILABLE"):
        Advance(store,scope)


def test_rotation_and_retired_keys(data):
    scope,a,w,b,z,rows,old,store=data
    stale,h,p=advance(store,scope,a,w,rows)
    new_head,proofs=rotation(old,a,w,b,z,rows[:1])
    new=rotate(store,scope,state_digest(old),public(b),public(z),new_head,proofs)
    assert new.revision==1 and new.used_keys==old.used_keys+(public(b),public(z))
    assert new.head.anchor==old.head.anchor
    with pytest.raises(EvidenceDenied,match="CONFLICT"):
        stale.accept(rows,h,p)
    with pytest.raises(EvidenceDenied,match="CONFLICT"):
        rotate(store,scope,state_digest(old),public(b),public(z),new_head,proofs)
    op,h,p=advance(store,scope,b,z,rows)
    assert op.accept(rows,h,p).revision==2
    op,h,p=advance(store,scope,a,w,rows)
    with pytest.raises(EvidenceDenied):
        op.accept(rows,h,p)
    assert store.read(scope).revision==2


@pytest.mark.parametrize("index",range(4))
def test_rotation_requires_all_proofs(data,index):
    scope,a,w,b,z,rows,old,store=data
    h,proofs=rotation(old,a,w,b,z,rows[:1])
    bad=list(proofs);bad[index]=bytes(64)
    with pytest.raises(EvidenceDenied,match="PROOF"):
        rotate(store,scope,state_digest(old),public(b),public(z),h,tuple(bad))
    assert store.read(scope)==old


@pytest.mark.parametrize("kind",["same","old_anchor","old_witness","advance","different_scope"])
def test_rotation_rejects_key_reuse_or_history_change(data,kind):
    scope,a,w,b,z,rows,old,store=data
    ak,wk=public(b),public(z)
    h=sign(b,scope,rows[:1])
    if kind=="same": wk=ak
    elif kind=="old_anchor": ak=public(a)
    elif kind=="old_witness": wk=public(w)
    elif kind=="advance": h=sign(b,scope,rows)
    else: h=sign(b,replace(scope,object_id=uuid4()),rows[:1])
    with pytest.raises(EvidenceDenied):
        rotation_message(old,ak,wk,h)
    assert store.read(scope)==old


def test_old_key_reuse_after_rotation(data):
    scope,a,w,b,z,rows,old,store=data
    h,p=rotation(old,a,w,b,z,rows[:1])
    new=rotate(store,scope,state_digest(old),public(b),public(z),h,p)
    with pytest.raises(EvidenceDenied,match="KEY_REUSE"):
        rotation_message(new,public(a),public(w),old.head)


@pytest.mark.parametrize("field",["revision","used_keys","anchor_key","witness_key","head"])
def test_invalid_store_state(data,field):
    scope,a,w,b,z,rows,old,store=data
    value={"revision":True,"used_keys":(public(a),public(a)),
           "anchor_key":public(b),"witness_key":public(a),
           "head":sign(b,scope,rows[:1])}[field]
    store.state=replace(old,**{field:value})
    with pytest.raises(EvidenceDenied):
        Advance(store,scope)


def test_rotation_conflict_against_advance(data):
    scope,a,w,b,z,rows,old,store=data
    h,p=rotation(old,a,w,b,z,rows[:1])
    op,current,proof=advance(store,scope,a,w,rows)
    op.accept(rows,current,proof)
    with pytest.raises(EvidenceDenied,match="CONFLICT"):
        rotate(store,scope,state_digest(old),public(b),public(z),h,p)
    assert store.read(scope).head==current


def test_invalid_witness_does_not_write(data):
    scope,a,w,b,z,rows,old,store=data
    op,h,p=advance(store,scope,a,w,rows)
    with pytest.raises(EvidenceDenied):
        op.accept(rows,h,bytes(64))
    assert store.read(scope)==old
