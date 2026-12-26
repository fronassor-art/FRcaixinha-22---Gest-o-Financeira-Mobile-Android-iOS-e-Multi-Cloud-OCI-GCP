import copy
import hashlib
import pytest
from app.m42100_homologation_evidence import (
    scenario_catalog, validate_candidate, EvidenceBlocked, CERT, PHYSICAL,
)

SHA, APK, VERSION = "a"*40, "b"*64, 4000050

@pytest.fixture(scope="module")
def catalog():
    return scenario_catalog()

@pytest.fixture
def candidate(catalog):
    return {"schema": "FR_FINANCE_M42100_CANDIDATE_V1", "context": {
        "source_sha": SHA, "runtime_sha": SHA, "apk_sha256": APK,
        "version_code": VERSION, "certificate_sha256": CERT,
        "contract_sha256": catalog["contract_sha256"],
        "environment": "OCI_STAGING_DEBUG", "data_class": "SYNTHETIC_ONLY",
        "real_flags": {k:"OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS",
            "ATIVACAO_REAL","PUSH_REAL","EMAIL_REAL","WHATSAPP_REAL","SMS_REAL")},
    }, "observations": []}

def record(id, outcome="PASS_REPORTED"):
    return {"id":id,"outcome":outcome,
            "positive_sha256":hashlib.sha256((id+"pos").encode()).hexdigest(),
            "negative_sha256":hashlib.sha256((id+"neg").encode()).hexdigest()}

def validate(candidate):
    return validate_candidate(candidate, SHA, APK, VERSION)

def test_catalog_preserves_all_ids_and_stages(catalog):
    rows=catalog["scenarios"]
    assert len(rows)==50 and len({t for x in rows for t in x["task_ids"]})==350
    assert all(x["check_id"]==f"CP26-{i+280:04d}" and x["expected"] for i,x in enumerate(rows,1))
    assert "cobranças e sorteios reais impossíveis" in rows[25]["expected"]
    assert "Uma identidade" in rows[48]["expected"]
    assert rows[34]["contract_review_required"]
    assert catalog["production"]=="BLOCKED"

def test_empty_and_reported_pass_never_accept(candidate):
    assert len(validate(candidate)["missing"])==59
    candidate["observations"]=[record("AT-01"),record(PHYSICAL[0])]
    out=validate(candidate)
    assert out["observations"]["PASS_REPORTED"]==2
    assert out["independent_acceptances"]==out["AT_e2e_verified"]==0
    assert out["runtime_attested"] is out["artifact_bytes_verified"] is False
    assert out["production"]=="BLOCKED"

@pytest.mark.parametrize("key,value",[
    ("runtime_sha","c"*40),("source_sha","c"*40),("apk_sha256","c"*64),
    ("version_code",True),("version_code",4000048),("certificate_sha256","c"*64),
    ("contract_sha256","c"*64),("data_class","REAL"),("environment","PRODUCTION"),
])
def test_context_mismatch(candidate,key,value):
    candidate["context"][key]=value
    with pytest.raises(EvidenceBlocked): validate(candidate)

@pytest.mark.parametrize("flag",["PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL",
    "PUSH_REAL","EMAIL_REAL","WHATSAPP_REAL","SMS_REAL"])
def test_each_real_flag_denied(candidate,flag):
    candidate["context"]["real_flags"][flag]="ON"
    with pytest.raises(EvidenceBlocked): validate(candidate)

@pytest.mark.parametrize("kind",["duplicate_id","duplicate_hash","zero","missing_negative",
    "unknown_id","fake_approval","secret_field","unreviewed_contract","local_AT"])
def test_evidence_replay_and_promotion(candidate,kind):
    row=record("AT-01")
    candidate["observations"]=[row]
    if kind=="duplicate_id": candidate["observations"].append(copy.deepcopy(row))
    if kind=="duplicate_hash": row["negative_sha256"]=row["positive_sha256"]
    if kind=="zero": row["negative_sha256"]="0"*64
    if kind=="missing_negative": row["negative_sha256"]=None
    if kind=="unknown_id": row["id"]="AT-51"
    if kind=="fake_approval": row["outcome"]="APPROVED"
    if kind=="secret_field": row["password"]="do-not-echo"
    if kind=="unreviewed_contract": row["id"]="AT-35"
    if kind=="local_AT": candidate["context"]["environment"]="LOCAL_DEBUG"
    with pytest.raises(EvidenceBlocked): validate(candidate)

def test_blocked_missing_hashes_and_local_physical(candidate):
    candidate["context"]["environment"]="LOCAL_DEBUG"
    candidate["observations"]=[record(PHYSICAL[0]),{
        "id":"AT-35","outcome":"BLOCKED_REPORTED","positive_sha256":None,
        "negative_sha256":None}]
    out=validate(candidate)
    assert out["observations"]=={"PASS_REPORTED":1,"FAIL_REPORTED":0,"BLOCKED_REPORTED":1}
    assert out["production"]=="BLOCKED"
