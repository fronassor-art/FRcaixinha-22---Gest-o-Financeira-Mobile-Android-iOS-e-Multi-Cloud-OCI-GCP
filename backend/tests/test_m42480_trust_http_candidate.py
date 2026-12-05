"""M42480 isolated ASGI + synthetic journal/credential fixtures; no real database."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from threading import Event as Signal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature

from app.m42270_password_recovery_candidate import RecoveryDenied
from app.m42370_session_context_candidate import SessionIntent, canonical, challenge_request_message
from app.m42390_http_session_candidate import intent_wire, intent_from_wire, session_proof, PREFIX
from app.m42430_security_evidence_candidate import Scope, Event, EvidenceDenied
from app.m42450_trust_state_candidate import TrustState, state_digest
from app.m42460_trust_journal_candidate import Journal, JournaledTrustStore
from app.m42470_incident_recovery_candidate import RecoveryPolicy, IncidentController, quarantine_message
from app.m42480_trust_http_candidate import (
    SyntheticFence, FencedBackend, TrustAdmission, create_trust_ci_app,
)
from test_m42460_trust_journal_candidate import MemoryBackend, MemoryWitness, pub, signed

BEARER = "ab" * 32
PASSWORD = "synthetic-password-only"


@pytest.fixture(autouse=True)
def gate_env(monkeypatch):
    for k, v in {"GITHUB_ACTIONS":"true", "FRCAIXINHA_CI_ISOLATED":"1",
                 "CI_M42390_HTTP":"1", "CI_M42370_DISPOSABLE":"1",
                 "PIX_REAL":"OFF", "PAGAMENTOS_REAIS":"OFF", "ATIVACAO_REAL":"OFF"}.items():
        monkeypatch.setenv(k, v)


class Fixture:
    def __init__(self, role):
        self.deployment, actor, tenant, grant, request, self.sid = (uuid4() for _ in range(6))
        self.doc, self.initial = uuid4(), uuid4()
        self.c = SessionIntent(actor, uuid4(), role, None if role=="MASTER" else tenant,
                               grant if role.startswith("TENANT_") else None,
                               request if role=="PRELIMINARY" else None, 0, 0, 100)
        self.credential = Ed25519PrivateKey.generate()
        self.fence = SyntheticFence()
        self.stores, self.data = {}, {}
        self.calls = []
        self.nonces = set()
        self.issued = None
        self.logged = False
        self.before_action = lambda: None
        fields = [("identity", actor), ("authenticator_state", actor), ("session_revocation", self.sid)]
        if role != "MASTER":
            fields.append(("tenant", tenant))
            if role == "PRELIMINARY":
                fields.extend((("request", request), ("document", self.doc),
                               ("initial_credential_challenge", self.initial)))
            else:
                fields.append(("admin_role_grant", grant))
        for kind, obj in fields:
            scope = Scope(self.deployment, kind, obj)
            a, w, floor = (Ed25519PrivateKey.generate() for _ in range(3))
            old = TrustState(scope, 0, pub(a), pub(w), signed(a, scope, ()), (pub(a), pub(w)))
            raw = MemoryBackend(scope, Journal(state_digest(old), old))
            witness = MemoryWitness(raw, floor)
            store = JournaledTrustStore(scope, state_digest(old), FencedBackend(self.fence, raw),
                                       witness, pub(floor))
            self.stores[scope] = store
            self.data[kind] = (scope, a, w, floor, old, raw, witness, store)
        self.admission = self.build()

    def build(self):
        return TrustAdmission(self.deployment, self.fence, self.stores,
                              lambda c: (self.doc, self.initial),
                              issue=self.issue, redeem=self.redeem, session_action=self.action)

    def verify(self, message, sig):
        try:
            self.credential.public_key().verify(sig, message)
        except InvalidSignature:
            raise RecoveryDenied("synthetic denied") from None

    def issue(self, c, sig):
        self.calls.append("issue")
        self.verify(challenge_request_message(c), sig)
        self.issued = replace(c, nonce=uuid4(), expires=c.expires-1)
        return self.issued

    def redeem(self, c, password, sig):
        self.calls.append("redeem")
        self.verify(canonical(c), sig)
        if c != self.issued or password != PASSWORD or self.logged:
            raise RecoveryDenied("synthetic denied")
        self.logged = True
        return self.sid, BEARER

    def action(self, c, sid, bearer, nonce, action, sig):
        self.calls.append(action)
        self.verify(session_proof(c, sid, bearer, nonce, action), sig)
        if not self.logged or c != self.issued or nonce in self.nonces:
            raise RecoveryDenied("synthetic denied")
        self.before_action()
        self.nonces.add(nonce)
        if action == "LOGOUT":
            self.logged = False
        return "SYNTHETIC_ONLY"

    def advance(self, kind):
        scope, a, w, floor, old, raw, witness, store = self.data[kind]
        current = store.read(scope)
        new = replace(current, revision=current.revision+1,
                      head=signed(a, scope, (Event(1, 1),)))
        return store.compare_and_swap(scope, state_digest(current), new)

    def contain(self, kind):
        scope, a, w, floor, old, raw, witness, store = self.data[kind]
        keys = tuple(Ed25519PrivateKey.generate() for _ in range(3))
        policy = RecoveryPolicy(*(pub(k) for k in keys))
        record = store.inspect(scope)
        incident, evidence = sha256(b"incident").digest(), sha256(b"evidence").digest()
        msg = quarantine_message(record, policy, pub(floor), incident, evidence)
        return IncidentController(store, policy).quarantine(
            scope, store._digest(record), incident, evidence, tuple(k.sign(msg) for k in keys))

    def challenge(self, client):
        out = client.post(PREFIX+"/challenge", json={
            "intent":intent_wire(self.c), "signature":self.credential.sign(challenge_request_message(self.c)).hex()})
        assert out.status_code == 201, out.text
        return intent_from_wire(out.json()["intent"])

    def login(self, client, c, password=PASSWORD):
        return client.post(PREFIX+"/login", json={"intent":intent_wire(c), "password":password,
                           "signature":self.credential.sign(canonical(c)).hex()})

    def call(self, client, c, action="CONTEXT_READ", nonce=None, bearer=BEARER):
        nonce = nonce or uuid4()
        return client.post(PREFIX+("/logout" if action=="LOGOUT" else "/context"),
            headers={"Authorization":"Bearer "+bearer}, json={"intent":intent_wire(c),
            "session":str(self.sid), "request_nonce":str(nonce),
            "signature":self.credential.sign(session_proof(c,self.sid,bearer,nonce,action)).hex()})


@pytest.mark.parametrize("role", ["MASTER","PRELIMINARY","TENANT_ADMIN","TENANT_MEMBER"])
def test_full_http_session(role):
    f = Fixture(role)
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c = f.challenge(client)
        assert f.login(client,c).status_code == 201
        assert f.call(client,c).status_code == 200
        assert f.call(client,c,"LOGOUT").status_code == 200
        assert f.call(client,c).status_code == 401
    assert f.calls == ["issue","redeem","CONTEXT_READ","LOGOUT"]


@pytest.mark.parametrize("kind", ["identity","authenticator_state","tenant","admin_role_grant"])
def test_change_between_challenge_and_login(kind):
    f = Fixture("TENANT_ADMIN")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c = f.challenge(client)
        assert f.advance(kind)
        assert f.login(client,c).status_code == 401
        assert f.login(client,c).status_code == 401
    assert f.calls == ["issue"]


@pytest.mark.parametrize("kind", ["identity","authenticator_state","tenant","admin_role_grant","session_revocation"])
@pytest.mark.parametrize("mode", ["advance","quarantine"])
def test_existing_session_denied_on_change(kind,mode):
    f = Fixture("TENANT_ADMIN")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        assert getattr(f, "advance" if mode=="advance" else "contain")(kind)
        out=f.call(client,c)
        assert out.status_code==401 and out.json()=={"error":"denied"}
        assert out.headers["cache-control"]=="no-store"
    assert f.calls==["issue","redeem"]


@pytest.mark.parametrize("kind", ["request","document","initial_credential_challenge"])
def test_preliminary_links_bound(kind):
    f=Fixture("PRELIMINARY")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        f.contain(kind)
        assert f.call(client,c).status_code==401


def test_missing_evidence_fails_before_credential_callback():
    f=Fixture("TENANT_ADMIN")
    f.stores.pop(f.data["tenant"][0])
    f.admission=f.build()
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        out=client.post(PREFIX+"/challenge",json={"intent":intent_wire(f.c),
            "signature":f.credential.sign(challenge_request_message(f.c)).hex()})
        assert out.status_code==401
    assert not f.calls


def test_missing_session_genesis_no_bearer():
    f=Fixture("MASTER")
    f.stores.pop(f.data["session_revocation"][0])
    f.admission=f.build()
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        out=f.login(client,c)
        assert out.status_code==401 and "bearer" not in out.json()
        assert f.call(client,c).status_code==401
    assert not f.admission.sessions


@pytest.mark.parametrize("mode", ["down","replay","bad"])
def test_witness_loss_and_replay(mode):
    f=Fixture("MASTER")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        f.data["identity"][6].mode=mode
        assert f.call(client,c).status_code==401
    assert f.calls==["issue","redeem"]


def test_restart_and_wrong_bearer_and_replay():
    f=Fixture("MASTER")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        assert f.call(client,c,bearer="cd"*32).status_code==401
        nonce=uuid4()
        assert f.call(client,c,nonce=nonce).status_code==200
        assert f.call(client,c,nonce=nonce).status_code==401
    with TestClient(create_trust_ci_app(f.build()), base_url="https://testserver") as client:
        assert f.call(client,c).status_code==401


def test_wrong_password_consumes_pin():
    f=Fixture("MASTER")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c,"wrong-password-123").status_code==401
        assert f.login(client,c).status_code==401
    assert f.calls==["issue","redeem"]


def test_concurrent_revocation_ordered_after_admitted_callback():
    f=Fixture("MASTER")
    entered, release, writer=Signal(),Signal(),Signal()
    def hold():
        entered.set()
        assert release.wait(5)
    f.before_action=hold
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        def revoke():
            writer.set()
            return f.advance("session_revocation")
        with ThreadPoolExecutor(max_workers=2) as pool:
            action=pool.submit(f.call,client,c)
            assert entered.wait(5)
            changed=pool.submit(revoke)
            assert writer.wait(5)
            try:
                assert not changed.done()
            finally:
                release.set()
            assert action.result(timeout=5).status_code==200
            assert changed.result(timeout=5)
        assert f.call(client,c).status_code==401


def test_reentrant_write_denied_and_lock_released():
    f=Fixture("MASTER")
    f.before_action=lambda: f.advance("identity")
    with TestClient(create_trust_ci_app(f.admission), base_url="https://testserver") as client:
        c=f.challenge(client)
        assert f.login(client,c).status_code==201
        assert f.call(client,c).status_code==401
        assert not f.fence.active
        assert f.advance("identity")
        assert f.call(client,c).status_code==401


def test_gate_rechecked(monkeypatch):
    f=Fixture("MASTER")
    with TestClient(create_trust_ci_app(f.admission),base_url="https://testserver") as client:
        c=f.challenge(client)
        monkeypatch.setenv("PIX_REAL","ON")
        assert f.login(client,c).status_code==503
    assert f.calls==["issue"]


def test_registry_rejects_other_fence_or_deployment():
    f=Fixture("MASTER")
    with pytest.raises(EvidenceDenied):
        TrustAdmission(uuid4(),f.fence,f.stores,lambda c:(),issue=f.issue,
                       redeem=f.redeem,session_action=f.action)
    with pytest.raises(EvidenceDenied):
        TrustAdmission(f.deployment,SyntheticFence(),f.stores,lambda c:(),issue=f.issue,
                       redeem=f.redeem,session_action=f.action)
