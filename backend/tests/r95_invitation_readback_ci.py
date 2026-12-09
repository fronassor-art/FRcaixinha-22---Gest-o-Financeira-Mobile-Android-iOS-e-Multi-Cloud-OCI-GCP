"""R95: scoped invitation readback on the existing disposable PG18 login.
No original DB runner, runtime grant, new role, or public release binding.
The new function is deliberately outside the historical 49-function install.
"""
import os
import psycopg
from psycopg.rows import dict_row
from app.onboarding_readback_ci import TEXTS
from app.v23_onboarding_execution import assemble_invitation_readback

APP="frcaixinha_pg18_app"
OWNER="frcaixinha_pg18_v23_owner_ci"
SIG="public.fr_r95_invitation_terms_ci(text,text)"
DSN="postgresql://frcaixinha_pg18_app:ci-test-only@127.0.0.1:5432/frcaixinha_ci"
DDL=r"""
CREATE FUNCTION public.fr_r95_invitation_terms_ci(p_inv text,p_proof text)
RETURNS TABLE(invitation_id uuid,role text,document_id uuid,kind text,version text,
 document_hash text,source_reference text,cycle uuid,policy_hash text,joined date,quotas int)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $r95$
DECLARE x record; hi text; hp text;
BEGIN
 IF current_database()<>'frcaixinha_ci' OR session_user<>'frcaixinha_pg18_app'
 OR current_user<>'frcaixinha_pg18_v23_owner_ci' OR inet_server_port()<>5432
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR p_inv IS NULL OR p_proof IS NULL OR p_inv=p_proof
 OR length(p_inv) NOT BETWEEN 32 AND 512 OR length(p_proof) NOT BETWEEN 32 AND 512
 OR p_inv !~ '^[A-Za-z0-9_-]+$' OR p_proof !~ '^[A-Za-z0-9_-]+$'
 THEN RAISE EXCEPTION 'R95 invitation unavailable' USING ERRCODE='42501'; END IF;
 -- Proofs are preimages, never stored hashes accepted as credentials.
 hi:=encode(public.digest(p_inv,'sha256'),'hex');
 hp:=encode(public.digest(p_proof,'sha256'),'hex');
 SELECT i.id iid,i.target_role::text rr,d.id did,d.document_kind::text dk,
        d.version_label::text ver,d.sha256::text dh,d.source_reference::text sr,
        b.cycle_id cid,b.policy_hash::text ph,b.joined jd,b.quotas qt,
        i.tenant_id tid,i.inviter_user_id actor
 INTO STRICT x
 FROM public.invitations i
 JOIN public.invite_email_verification v ON v.invitation_id=i.id
 JOIN public.contract_documents d ON d.id=i.required_document_id AND d.published_at IS NOT NULL
 LEFT JOIN public.fr_v23_admin_invite_bindings a ON a.invitation_id=i.id
 LEFT JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id
 WHERE i.token_hash=hi AND v.token_hash=hp
 AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp()
 AND i.delivery_status='DELIVERED' AND v.consumed_at IS NULL AND v.revoked_at IS NULL
 AND v.expires_at>clock_timestamp() AND lower(v.recipient_email)=lower(i.target_email)
 AND i.target_email LIKE '%@example.invalid'
 AND (
 (i.target_role='TENANT_ADMIN' AND i.tenant_id IS NULL AND b.invitation_id IS NULL
  AND a.master_id=i.inviter_user_id AND a.master_id<>a.reviewer_id
  AND a.document_id=d.id AND a.document_hash=d.sha256
  AND d.document_kind='PLATFORM_LICENSE' AND d.source_reference='CI_M41430_A'
  AND EXISTS(SELECT 1 FROM public.users u WHERE u.id=a.master_id AND u.is_master
   AND u.status='ACTIVE' AND u.email_verified_at IS NOT NULL)
  AND EXISTS(SELECT 1 FROM public.users u WHERE u.id=a.reviewer_id
   AND u.status='ACTIVE' AND u.email_verified_at IS NOT NULL))
 OR
 (i.target_role='TENANT_MEMBER' AND i.tenant_id IS NOT NULL AND a.invitation_id IS NULL
  AND b.tenant_id=i.tenant_id AND b.document_id=d.id
  AND d.document_kind='TENANT_MEMBERSHIP' AND d.source_reference='CI_M41430_B'
  AND EXISTS(SELECT 1 FROM public.fr_v23_policy p
   JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id
   JOIN public.tenants t ON t.id=p.tenant_id AND t.admin_user_id=i.inviter_user_id
   JOIN public.users u ON u.id=t.admin_user_id
   JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
   WHERE p.tenant_id=i.tenant_id AND p.cycle_id=b.cycle_id
   AND p.document_id=d.id AND p.policy_hash=b.policy_hash AND c.status='ABERTO'
   AND b.joined BETWEEN c.start_date AND p.last_due AND b.quotas BETWEEN 1 AND 400
   AND b.quotas::bigint*p.quota_cents<=100000000
   AND t.status='ATIVO' AND u.status='ACTIVE' AND NOT u.is_master
   AND m.role='TENANT_ADMIN' AND m.status='ATIVA'))
 );
 IF x.rr='TENANT_MEMBER' THEN
  PERFORM * FROM public.fr_v23_license(x.tid,x.actor);
  IF NOT FOUND THEN RAISE EXCEPTION 'R95 invitation unavailable' USING ERRCODE='42501'; END IF;
 END IF;
 -- License locks can wait. Never return an already expired/consumed proof.
 -- Registration must still recheck all authority in its own transaction.
 IF NOT EXISTS(SELECT 1 FROM public.invitations i
  JOIN public.invite_email_verification v ON v.invitation_id=i.id
  WHERE i.id=x.iid AND i.token_hash=hi AND v.token_hash=hp
  AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp()
  AND i.delivery_status='DELIVERED' AND v.consumed_at IS NULL AND v.revoked_at IS NULL
  AND v.expires_at>clock_timestamp() AND lower(v.recipient_email)=lower(i.target_email))
 THEN RAISE EXCEPTION 'R95 invitation unavailable' USING ERRCODE='42501'; END IF;
 RETURN QUERY SELECT x.iid,x.rr,x.did,x.dk,x.ver,x.dh,x.sr,x.cid,x.ph,x.jd,x.qt;
EXCEPTION WHEN no_data_found OR too_many_rows THEN
 RAISE EXCEPTION 'R95 invitation unavailable' USING ERRCODE='42501';
END $r95$;
REVOKE ALL ON FUNCTION public.fr_r95_invitation_terms_ci(text,text) FROM PUBLIC;
ALTER FUNCTION public.fr_r95_invitation_terms_ci(text,text) OWNER TO frcaixinha_pg18_v23_owner_ci;
GRANT EXECUTE ON FUNCTION public.fr_r95_invitation_terms_ci(text,text) TO frcaixinha_pg18_app;
"""

def gate():
    required={"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1","PGHOST":"127.0.0.1",
              "PGPORT":"5432","PGDATABASE":"frcaixinha_ci","PGUSER":"postgres",
              "PGPASSWORD":"ci-test-only","DATABASE_URL":DSN,"ENVIRONMENT":"development",
              "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}
    if any(os.getenv(k)!=v for k,v in required.items()):
        raise RuntimeError("R95_DISPOSABLE_ONLY")

def install():
    gate()
    from m41400_cycle_identity_ci import connection
    with connection() as db, db.transaction():
        assert db.execute("SELECT current_user=session_user AND session_user='postgres' "
            "AND current_database()='frcaixinha_ci' AND inet_server_port()=5432 "
            "AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999").fetchone()==(True,)
        assert db.execute("SELECT NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls "
            "AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication "
            "FROM pg_roles WHERE rolname=%s",(OWNER,)).fetchone()==(True,)
        db.execute(DDL)
        # Verify exactly one external grantee, no grant option; no new table
        # grants, RLS policy, role, or modification of historical 49 functions.
        assert db.execute("""SELECT r.rolname,a.privilege_type,a.is_grantable
          FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
          LEFT JOIN pg_roles r ON r.oid=a.grantee
          WHERE p.oid=%s::regprocedure AND a.grantee<>p.proowner""",(SIG,)).fetchall()==[(APP,"EXECUTE",False)]
        assert db.execute("""SELECT prosecdef AND proowner=(SELECT oid FROM pg_roles WHERE rolname=%s)
          AND proconfig=ARRAY['search_path=pg_catalog, pg_temp'] FROM pg_proc WHERE oid=%s::regprocedure""",
          (OWNER,SIG)).fetchone()==(True,)
    print("R95_CI_FUNCTION_OWNER_AND_EXACT_EXTERNAL_EXECUTE=PASS")

def connect_restricted():
    gate()
    db=psycopg.connect(DSN,autocommit=True,connect_timeout=5,row_factory=dict_row)
    try:
        identity=db.execute("""SELECT current_user=session_user AND session_user='frcaixinha_pg18_app'
          AND current_database()='frcaixinha_ci' AND inet_server_port()=5432
          AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
          AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreaterole
          AND NOT r.rolcreatedb AND NOT r.rolreplication AS ok FROM pg_roles r WHERE r.rolname=current_user""").fetchone()
        assert identity=={"ok":True}
        return db
    except BaseException:
        db.close()
        raise

def assert_restricted_login():
    with connect_restricted() as db:
        for query,args in [
            ("SELECT * FROM public.fr_v23_identity_invite_bindings",()),
            ("SELECT * FROM public.fr_v23_admin_invite_bindings",()),
            ("SELECT * FROM public.fr_v23_license(%s,%s)",("00000000-0000-4000-8000-000000000001",)*2),
        ]:
            try:
                db.execute(query,args)
            except psycopg.errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("R95_DIRECT_ACCESS")
    print("R95_REAL_LOGIN_PRIVATE_BINDINGS_AND_HELPER_DENIED=PASS")

def restricted_terms(*,invitation_token,verification_token):
    # Actual restricted login, not SET ROLE and not postgres/owner.
    with connect_restricted() as db, db.transaction():
        rows=db.execute("SELECT * FROM public.fr_r95_invitation_terms_ci(%s,%s)",
                        (invitation_token,verification_token)).fetchall()
        if len(rows)!=1:
            raise psycopg.errors.InsufficientPrivilege("R95 invitation unavailable")
        def text_loader(document_id,digest,reference):
            # Only fixed synthetic reference, not arbitrary filesystem/URL.
            return TEXTS.get(reference)
        return assemble_invitation_readback(rows[0],text_loader)
