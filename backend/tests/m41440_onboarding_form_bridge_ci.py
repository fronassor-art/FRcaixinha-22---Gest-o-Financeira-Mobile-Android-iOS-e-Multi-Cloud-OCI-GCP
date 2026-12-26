"""Compose actual TypeScript mobile form payloads with existing ASGI/PG18 tests.
Only synthetic secrets on subprocess pipes; no files, logs, shell or network.
"""
import json,os,re,subprocess
from pathlib import Path
from fastapi.encoders import jsonable_encoder
ROOT=Path(__file__).resolve().parents[2]

def _invoke(op,**kw):
    if (os.environ.get("GITHUB_ACTIONS")!="true" or os.environ.get("FRCAIXINHA_CI_ISOLATED")!="1"
        or os.environ.get("PGDATABASE")!="frcaixinha_ci" or os.environ.get("PGPORT")!="5432"
        or any(os.environ.get(k)!="OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))):
        raise RuntimeError("M41440 requires isolated CI")
    try:
        result=subprocess.run([str(ROOT/"node_modules/.bin/tsx"),str(ROOT/"src/tests/m41440_onboarding_form_bridge.ts")],
            input=json.dumps(jsonable_encoder(dict(op=op,**kw))),text=True,capture_output=True,timeout=30,cwd=ROOT)
    except subprocess.TimeoutExpired as exc:
        raise AssertionError("M41440_TIMEOUT") from exc
    if result.returncode!=0:
        stage=re.fullmatch(r"M41440_STAGE=([a-z-]+)\n?",result.stderr)
        reason=stage.group(1) if stage else "unclassified"
        raise AssertionError(f"M41440_REJECTED:{reason}")
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError,TypeError) as exc:
        raise AssertionError("M41440_INVALID_JSON_OUTPUT") from exc

def form_request(op,**kw):
    request=_invoke(op,**kw)
    assert set(request)=={"path","body"}
    return request

def preliminary_view(op,**kw):
    assert op in ("PRELIMINARY_LOGIN_VIEW","PRELIMINARY_JOURNEY_VIEW")
    result=_invoke(op,**kw)
    assert result["operational_access"] is False and result["ci_only"] is True
    return result

def administrator_view(op,**kw):
    assert op in ("ADMIN_REAUTH_VIEW","ADMIN_READINESS_VIEW","MEMBER_REAUTH_VIEW")
    result=_invoke(op,**kw)
    assert result["ci_only"] is True and result["production_authorized"] is False
    return result

def scope_of(row):
    return dict(userId=row["user_id"],tenantId=row["tenant_id"],role=row["role"])
