import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from backend.app.dependencies import AuthenticatedSession
from backend.app.v23_quota_read import read_tenant_quotas
from backend.app.v23_own_contracts_read import read_own_tenant_contracts
from backend.app.v23_read_boundary import (
    OWN_CONTRACTS_PROSRC, QUOTA_DIRECTORY_PROSRC,
    EXPECTED_R105C174_CONTRACTS_SOURCE_SHA256, EXPECTED_R105C174_QUOTA_SOURCE_SHA256,
)


def request():
    return Request({"type":"http","method":"GET","headers":[(b"authorization",b"Bearer "+b"a"*48)],"scheme":"https","server":("test",443),"path":"/"})


def session(role, tenant):
    return AuthenticatedSession(str(uuid4()),role,str(tenant),"m@example.test","M",False)


@pytest.mark.parametrize("role",["TENANT_ADMIN","TENANT_MEMBER"])
def test_quota_projection_exact_scope_and_shape(role):
    tenant=uuid4(); member=uuid4(); item={"id":str(uuid4()),"tenant_id":str(tenant),"membership_id":str(member),"quota_number":1,"value_brl":"150.00","status":"ATIVA","created_at":"2026-01-01T00:00:00+00:00"}
    class Conn:
        async def fetchrow(self,sql,*args):
            assert sql=="SELECT public.fr_v23_quota_directory($1,$2)::text AS payload"
            assert args==("a"*48,tenant)
            return {"payload":json.dumps({"source":"POSTGRESQL_RLS","tenant_id":str(tenant),"role":role,"items":[item]})}
    got=asyncio.run(read_tenant_quotas(Conn(),request(),tenant,session(role,tenant)))
    assert got==[item]


def test_own_contracts_read_is_tenant_scoped_and_exact():
    tenant=uuid4(); contract={"id":str(uuid4()),"document_id":str(uuid4()),"kind":"TENANT_MEMBERSHIP","version":"v1","sha256":"a"*64,"source_reference":"policy://member","accepted_at":"2026-01-01T00:00:00+00:00"}
    class Conn:
        async def fetchrow(self,sql,*args):
            assert sql=="SELECT public.fr_v23_own_contracts($1,$2)::text AS payload"
            return {"payload":json.dumps({"source":"POSTGRESQL_RLS","tenant_id":str(tenant),"contracts":[contract]})}
    assert asyncio.run(read_own_tenant_contracts(Conn(),request(),tenant,session("TENANT_MEMBER",tenant)))==[contract]


def test_c174_candidate_sources_are_pinned_and_rollback_never_changes_table_acl():
    root=Path(__file__).resolve().parents[1]
    candidate=(root/"migrations/candidates/r105c174_quota_directory_v23.sql").read_text()
    rollback=(root/"migrations/candidates/r105c174_quota_directory_v23_rollback.sql").read_text()
    quota=candidate.split("fr_v23_quota_directory(p_token text,p_tenant uuid)",1)[1].split("$$;",1)[0].split("AS $$",1)[1]
    contracts=candidate.split("fr_v23_own_contracts(p_token text,p_tenant uuid)",1)[1].split("$$;",1)[0].split("AS $$",1)[1]
    import hashlib
    assert hashlib.sha256(quota.encode()).hexdigest()==EXPECTED_R105C174_QUOTA_SOURCE_SHA256
    assert hashlib.sha256(contracts.encode()).hexdigest()==EXPECTED_R105C174_CONTRACTS_SOURCE_SHA256
    assert quota==QUOTA_DIRECTORY_PROSRC and contracts==OWN_CONTRACTS_PROSRC
    assert "GRANT ALL PRIVILEGES" not in rollback and "public.quotas" not in rollback


@pytest.mark.parametrize("table,column",[
    ("contract_acceptances","document_kind"),
    ("contract_documents","version_label"),
    ("contract_documents","source_reference"),
])
def test_r105c205_contract_column_acl_pair(table,column):
    root=Path(__file__).resolve().parents[1]
    base=root/"migrations/candidates"
    forward=(base/"r105c174_quota_directory_v23.sql").read_text()
    reverse=(base/"r105c174_quota_directory_v23_rollback.sql").read_text()
    assert f"GRANT SELECT ({column}) ON public.{table} TO %I" in forward
    assert f"REVOKE SELECT ({column}) ON public.{table} FROM %I" in reverse
    assert "R105C205_CONTRACT_ACL_PRESTATE" in forward
    assert "R105C205_CONTRACT_ACL_POSTSTATE" in reverse
    assert "R105C205_CONTRACT_ACL_ROLLBACK" in reverse
    assert "GRANT ALL" not in forward
    assert "GRANT SELECT ON public.contract" not in forward
