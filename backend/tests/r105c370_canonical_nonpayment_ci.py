"""R105C370: canonical onboarding draft + isolated nonpayment review, CI only.

Called after actual HTTP registration, before any CI checkout. Temporary
objects and all experiment effects are rolled back. No production executor.
"""
import json
import os
from uuid import uuid4

import psycopg


def fingerprint(conn, protected):
    # Reuse R105C360's precise 14-table query, not an approximate row count.
    from pathlib import Path
    import runpy
    p = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts' /
                           'frfinance_r105c360_fixture_plan.py'))
    draft = p['proposed'](str(protected), 2027)
    source = p['inventory_sql'](draft)
    lines = [line for line in source.splitlines()
             if line.startswith("SELECT jsonb_build_object('identity'")]
    assert len(lines) == 1
    query = lines[0]
    assert query.count("has_function_privilege('frc_ai_app',") == 1
    query = query.replace("has_function_privilege('frc_ai_app',",
                          "has_function_privilege('frcaixinha_pg18_app',", 1)
    value = conn.execute(query).fetchone()[0]
    if isinstance(value,str):
        value=json.loads(value)
    p["validate_fingerprints"](value["official_fingerprints"])
    return value["official_fingerprints"], value["execute"]


def commercial_counts(conn, tenant):
    return conn.execute("""
        SELECT (SELECT count(*) FROM public.saas_subscription_preparations WHERE tenant_id=%s),
               (SELECT count(*) FROM public.saas_payment_intents WHERE tenant_id=%s),
               (SELECT count(*) FROM public.saas_license_entitlements WHERE tenant_id=%s),
               (SELECT count(*) FROM public.pix_payment_intents WHERE tenant_id=%s),
               (SELECT count(*) FROM public.cycles WHERE tenant_id=%s),
               (SELECT count(*) FROM public.contributions WHERE tenant_id=%s),
               (SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=%s)
        """, (tenant,)*7).fetchone()


DDL = """
CREATE TEMP TABLE r105c370_scope(
 permit uuid PRIMARY KEY, request_id uuid UNIQUE NOT NULL,
 protected_tenant uuid NOT NULL, tenant uuid UNIQUE NOT NULL, actor uuid NOT NULL,
 invitation uuid NOT NULL, acceptance uuid NOT NULL, reviewer uuid NOT NULL,
 expires_at timestamptz NOT NULL, revoked boolean NOT NULL DEFAULT false
) ON COMMIT DROP;
CREATE TEMP TABLE r105c370_grant(
 permit uuid PRIMARY KEY REFERENCES pg_temp.r105c370_scope(permit),
 request_id uuid UNIQUE NOT NULL, tenant uuid UNIQUE NOT NULL, actor uuid NOT NULL,
 authority text NOT NULL CHECK(authority='CI_NONPAYMENT_REVIEW_ONLY')
) ON COMMIT DROP;
CREATE FUNCTION pg_temp.r105c370_issue(p_permit uuid,p_request uuid,p_tenant uuid,p_actor uuid)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s pg_temp.r105c370_scope%ROWTYPE; g pg_temp.r105c370_grant%ROWTYPE;
BEGIN
 IF current_database()<>'frcaixinha_ci' OR current_user<>'postgres'
 OR session_user<>'postgres' OR inet_server_port() IS DISTINCT FROM 5432
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR pg_is_in_recovery()
 THEN RAISE EXCEPTION 'R105C370_CI_ONLY' USING ERRCODE='42501'; END IF;
 SELECT * INTO s FROM pg_temp.r105c370_scope WHERE permit=p_permit FOR UPDATE;
 IF NOT FOUND OR s.revoked OR s.expires_at<=clock_timestamp()
 OR s.expires_at>clock_timestamp()+interval '2 hours'
 OR p_request IS DISTINCT FROM s.request_id OR p_tenant IS DISTINCT FROM s.tenant
 OR p_actor IS DISTINCT FROM s.actor OR s.tenant=s.protected_tenant OR s.actor=s.reviewer
 THEN RAISE EXCEPTION 'R105C370_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 IF NOT EXISTS (
   SELECT 1 FROM public.tenants t
   JOIN public.users u ON u.id=t.admin_user_id
   JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
   JOIN public.invitations i ON i.tenant_id=t.id AND i.accepted_user_id=u.id
        AND i.accepted_membership_id=m.id AND i.accepted_at IS NOT NULL
   JOIN public.fr_v23_admin_invite_bindings b ON b.invitation_id=i.id
   JOIN public.contract_acceptances a ON a.user_id=u.id AND a.document_id=b.document_id
   JOIN public.contract_documents d ON d.id=b.document_id AND d.sha256=b.document_hash
   JOIN public.memberships rm ON rm.tenant_id=s.protected_tenant AND rm.user_id=s.reviewer
   WHERE t.id=s.tenant AND u.id=s.actor AND t.status='RASCUNHO_INATIVO'
     AND NOT t.is_owner_box AND NOT u.is_master AND u.status='ACTIVE'
     AND u.email_verified_at IS NOT NULL AND u.email LIKE '%@example.invalid'
     AND m.role='TENANT_ADMIN' AND m.status='ATIVA'
     AND i.id=s.invitation AND i.target_role='TENANT_ADMIN' AND b.reviewer_id=s.reviewer
     AND rm.role='TENANT_ADMIN' AND rm.status='ATIVA'
     AND a.id=s.acceptance AND a.document_kind='PLATFORM_LICENSE' AND a.tenant_id IS NULL
     AND d.document_kind='PLATFORM_LICENSE' AND d.published_at IS NOT NULL
     AND a.accepted_at>=d.published_at
 ) OR EXISTS(SELECT 1 FROM public.memberships WHERE user_id=s.actor AND tenant_id<>s.tenant)
 OR EXISTS(SELECT 1 FROM public.saas_subscription_preparations WHERE tenant_id=s.tenant)
 OR EXISTS(SELECT 1 FROM public.saas_payment_intents WHERE tenant_id=s.tenant)
 OR EXISTS(SELECT 1 FROM public.saas_license_entitlements WHERE tenant_id=s.tenant)
 THEN RAISE EXCEPTION 'R105C370_CANONICAL_SCOPE_DENIED' USING ERRCODE='42501'; END IF;
 SELECT * INTO g FROM pg_temp.r105c370_grant WHERE permit=s.permit;
 IF FOUND THEN
   IF g.request_id<>s.request_id OR g.tenant<>s.tenant OR g.actor<>s.actor
   THEN RAISE EXCEPTION 'R105C370_DRIFT' USING ERRCODE='42501'; END IF;
   RETURN 'REPLAY_CI';
 END IF;
 INSERT INTO pg_temp.r105c370_grant VALUES(s.permit,s.request_id,s.tenant,s.actor,'CI_NONPAYMENT_REVIEW_ONLY');
 RETURN 'ISSUED_CI';
END $$;
REVOKE ALL ON FUNCTION pg_temp.r105c370_issue(uuid,uuid,uuid,uuid) FROM PUBLIC,frcaixinha_pg18_app;
"""


def deny(conn, query, parameters=()):
    try:
        with conn.transaction():
            conn.execute(query, parameters).fetchall() if query.startswith("SELECT") else conn.execute(query, parameters)
    except psycopg.errors.InsufficientPrivilege:
        return
    raise AssertionError("R105C370_EXPECTED_DENIAL")


def exercise_authority_candidate(conn, *, permit, request, reviewer, protected,
                                 tenant, actor, invitation, acceptance, before, counts):
    """Bind review decision to the canonical CI draft; no activation performed."""
    from pathlib import Path
    import runpy
    a = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" /
                           "frfinance_r105c372_homologation_authority.py"))
    import time
    now = int(time.time())
    ids = {k: str(v) for k,v in dict(permit=permit, official=protected, tenant=tenant,
           admin=actor, reviewer=reviewer, invitation=invitation, acceptance=acceptance).items()}
    scope = dict(ids, release=a["RELEASE"], stage="DRAFT", member=None, cycle=None,
        membership=None, contract_b=None, contract_b_sha256=None, calendar=None, policy_hash=None,
        baseline_sha256=a["digest"](before), draft_sha256=a["digest"](ids),
        not_before=now-1, expires_at=now+60, policy=a["POLICY"].copy(),
        actions=[dict(name="ACTIVATE_DRAFT", request_id=str(request),
                      payload_sha256=a["digest"]({}))])
    facts = {k: scope[k] for k in ("official","tenant","admin","reviewer","member","cycle",
        "invitation","acceptance","membership","contract_b","contract_b_sha256","calendar",
        "policy_hash","baseline_sha256","draft_sha256")}
    state, synthetic, members, foreign = conn.execute("""
        SELECT t.status, u.email LIKE %s,
            (SELECT count(*) FROM public.memberships WHERE tenant_id=t.id),
            (SELECT count(*) FROM public.memberships WHERE user_id=u.id AND tenant_id<>t.id)
        FROM public.tenants t JOIN public.users u ON u.id=t.admin_user_id
        WHERE t.id=%s AND u.id=%s
        """, ("%@example.invalid",tenant,actor)).fetchone()
    canonical = conn.execute("""SELECT EXISTS (
        SELECT 1 FROM pg_temp.r105c370_scope s JOIN pg_temp.r105c370_grant g USING(permit)
        WHERE s.permit=%s AND s.request_id=%s AND g.request_id=s.request_id
        AND s.tenant=%s AND g.tenant=s.tenant AND s.actor=%s AND g.actor=s.actor
        AND s.protected_tenant=%s AND s.reviewer=%s AND s.invitation=%s AND s.acceptance=%s
        AND NOT s.revoked AND s.expires_at>clock_timestamp())""",
        (permit,request,tenant,actor,protected,reviewer,invitation,acceptance)).fetchone()[0]
    # Flags and approved digest are synthetic CI inputs, not host authorization.
    facts.update(flags=a["FLAGS"].copy(), revoked=False, canonical_identity_proof=canonical,
        commercial_rows=sum(counts[:4]), official_unchanged=fingerprint(conn,protected)==before,
        synthetic_identities=synthetic, external_links=foreign, member_count=members,
        existing_obligations=counts[5], tenant_state=state, admin_contract_b=False,
        member_contract_b=False, member_verified=False, cycle_count=counts[4], cycle_mode=None,
        invite_verified=False, consent_verified=False, completed=[])
    req = dict(tenant=str(tenant), actor=str(actor), name="ACTIVATE_DRAFT",
               request_id=str(request), payload={})
    digest = a["digest"](scope)
    assert a["review"](scope,approved_digest=digest,facts=facts,request=req,now=now)[
        "runtime_authorized"] is False
    for bad in (dict(req,tenant=str(protected)),dict(req,name="PAY"),dict(req,actor=str(reviewer))):
        try:
            a["review"](scope,approved_digest=digest,facts=facts,request=bad,now=now)
        except a["Denied"]:
            pass
        else:
            raise AssertionError("R105C372_EXPECTED_DENIAL")
    # The canonical license and activation trigger remain closed. This is
    # checked again by the caller immediately after the review decision.
    print("R105C372_CANONICAL_SCOPE_REVIEW_ONLY=PASS")


def exercise(conn, *, reviewer, protected, tenant, actor, invitation, acceptance):
    expected=dict(GITHUB_ACTIONS="true",FRCAIXINHA_CI_ISOLATED="1",
                  PGHOST="127.0.0.1",PGPORT="5432",PGUSER="postgres",
                  PGDATABASE="frcaixinha_ci",PIX_REAL="OFF",PAGAMENTOS_REAIS="OFF",
                  ATIVACAO_REAL="OFF")
    assert all(os.getenv(k)==v for k,v in expected.items()) and conn.autocommit
    assert conn.execute("""SELECT current_database()='frcaixinha_ci'
        AND current_user='postgres' AND session_user='postgres'
        AND inet_server_port()=5432 AND current_setting('server_version_num')::int
        BETWEEN 180000 AND 189999 AND NOT pg_is_in_recovery()""").fetchone()[0]
    assert protected!=tenant and reviewer!=actor
    permit, request=uuid4(),uuid4()
    call="SELECT pg_temp.r105c370_issue(%s,%s,%s,%s)"
    # Fingerprinting and experiment share the same transaction. Rollback of
    # the temporary objects avoids changing the later existing checkout test.
    with conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL timezone='UTC'")
        conn.execute("SET LOCAL DateStyle='ISO,YMD'")
        before=fingerprint(conn,protected)
        counts=commercial_counts(conn,tenant)
        assert counts==(0,)*7
        conn.execute(DDL)
        deny(conn,call,(permit,request,tenant,actor))
        conn.execute("""INSERT INTO pg_temp.r105c370_scope
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '20 minutes',false)""",
            (permit,request,protected,tenant,actor,invitation,acceptance,reviewer))
        deny(conn,call,(permit,request,protected,actor))
        deny(conn,call,(permit,request,tenant,reviewer))
        deny(conn,call,(permit,uuid4(),tenant,actor))
        assert conn.execute(call,(permit,request,tenant,actor)).fetchone()[0]=="ISSUED_CI"
        assert conn.execute(call,(permit,request,tenant,actor)).fetchone()[0]=="REPLAY_CI"
        assert conn.execute("SELECT count(*) FROM pg_temp.r105c370_grant").fetchone()[0]==1
        assert not conn.execute("""SELECT has_function_privilege('frcaixinha_pg18_app',
                'pg_temp.r105c370_issue(uuid,uuid,uuid,uuid)','EXECUTE')""").fetchone()[0]
        print("R105C370_CANONICAL_DRAFT_PROOF_AND_REPLAY=PASS")
        exercise_authority_candidate(conn, permit=permit, request=request, reviewer=reviewer,
            protected=protected, tenant=tenant, actor=actor, invitation=invitation,
            acceptance=acceptance, before=before, counts=counts)
        # Experimental review does not activate commercial license, draft,
        # contract B, cycle or member; the actual canonical predicates deny.
        deny(conn,"SELECT * FROM public.fr_v23_license(%s,%s)",(tenant,actor))
        deny(conn,"UPDATE public.tenants SET status='ATIVO' WHERE id=%s",(tenant,))
        assert conn.execute("SELECT status FROM public.tenants WHERE id=%s",(tenant,)).fetchone()[0]=="RASCUNHO_INATIVO"
        assert commercial_counts(conn,tenant)==counts
        assert fingerprint(conn,protected)==before
        print("R105C370_COMMERCIAL_ENFORCEMENT_AND_PROTECTED_HASHES=PASS")
        conn.execute("UPDATE pg_temp.r105c370_scope SET expires_at=clock_timestamp()-interval '1 second'")
        deny(conn,call,(permit,request,tenant,actor))
        conn.execute("UPDATE pg_temp.r105c370_scope SET expires_at=clock_timestamp()+interval '1 minute',revoked=true")
        deny(conn,call,(permit,request,tenant,actor))
        assert conn.execute("SELECT count(*) FROM pg_temp.r105c370_grant").fetchone()[0]==1
        print("R105C370_EXPIRY_REVOCATION_AND_HISTORY=PASS")
    assert conn.execute("SELECT to_regclass('pg_temp.r105c370_scope') IS NULL AND to_regclass('pg_temp.r105c370_grant') IS NULL").fetchone()[0]
    assert commercial_counts(conn,tenant)==(0,)*7
    print("R105C370=CANONICAL_DRAFT_NONPAYMENT_REVIEW_PASS")
