"""Real FastAPI route and SQL transactions; canonical schema in disposable PG18."""
import asyncio,inspect,os,json,re,subprocess,sys
from pathlib import Path
from datetime import date,datetime,timedelta,timezone
from uuid import UUID,uuid4
import asyncpg

def _cleanup_exception_text(exc):
    """Sanitized, bounded cleanup diagnostic; never includes SQL or secrets."""
    detail = str(exc).replace("\n", " ")[:240]
    return f"{type(exc).__name__}:{detail}"


async def _run_cleanup_step(name, action, failures):
    """Run one cleanup/verification step without masking earlier failures."""
    try:
        result = action()
        if inspect.isawaitable(result):
            await result
        return True
    except BaseException as exc:
        entry = (name, _cleanup_exception_text(exc))
        failures.append(entry)
        print(f"R105C116_CLEANUP_FAILURE={name}:{entry[1]}")
        return False


async def _run_reapply_if_restored(restoration_proven, action, failures):
    """Reapply only after rollback and all required readbacks are proven."""
    if restoration_proven is not True:
        failures.append(("reapply_skipped", "RESTORATION_NOT_PROVEN"))
        print("R105C116_REAPPLY_SKIPPED=RESTORATION_NOT_PROVEN")
        return False
    return await _run_cleanup_step("reapply_candidate", action, failures)


def _compose_cleanup_failure(primary_failure, cleanup_failures):
    if not cleanup_failures:
        return None
    cleanup_error = AssertionError(tuple(cleanup_failures))
    if primary_failure is not None:
        return ExceptionGroup(
            "R105C116_PRIMARY_AND_CLEANUP_FAILURES",
            [primary_failure, cleanup_error],
        )
    return cleanup_error
import httpx
from app.routers import product_v23
from app.config import settings
from app.database import get_db_pool, close_db_pool
from app.v23_transaction import require_v23_runtime_release
from app.v23_manual_boundary import (
    require_manual_receipt_runtime_release, inspect_manual_owner_profile,
    require_reviewed_policy_digest, ManualCatalogDrift,
)
from app.v23_onboarding_execution import require_onboarding_executor



# CI-only DDL, not a migration artifact. The entrypoint and SQL both guard the target.
R105C475_FENCE_CI_DDL = """-- R105C475: disposable PostgreSQL18 ONLY, invoked inside the guarded
-- R105C468 canonical test transaction. Never a production migration.
-- A pre-seeded single official-tenant fence excludes overlapping terms;
-- every change to the real-schema commercial entitlement table refreshes
-- its active multirange after updating the same serialization tuple.
DO $guard$
BEGIN
  IF current_database()<>'frcaixinha_ci' OR current_user<>'postgres'
     OR session_user<>'postgres' OR inet_server_port() IS DISTINCT FROM 5432
     OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
  THEN RAISE EXCEPTION 'R105C475_DISPOSABLE_ONLY' USING ERRCODE='42501';
  END IF;
END $guard$;
CREATE TABLE public.fr_v23_institutional_issuance_fence_ci (
  singleton boolean PRIMARY KEY CHECK (singleton),
  tenant_id uuid NOT NULL UNIQUE REFERENCES public.tenants(id),
  revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
  institutional tstzrange,
  commercial tstzmultirange NOT NULL DEFAULT '{}'::tstzmultirange,
  CONSTRAINT r105c475_disjoint_domains CHECK (
    institutional IS NULL OR NOT (commercial && tstzmultirange(institutional))
  ),
  CHECK (institutional IS NULL OR (
    NOT isempty(institutional) AND NOT lower_inf(institutional)
    AND NOT upper_inf(institutional) AND lower_inc(institutional)
    AND NOT upper_inc(institutional)
  ))
);
ALTER TABLE public.fr_v23_institutional_issuance_fence_ci ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fr_v23_institutional_issuance_fence_ci FORCE ROW LEVEL SECURITY;
REVOKE ALL ON public.fr_v23_institutional_issuance_fence_ci FROM
  PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
  frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier,
  frcaixinha_pg18_v23_owner_ci;

CREATE FUNCTION public.r105c475_ci_reserve_institutional() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
  -- Updating a tuple (rather than a read-only lock) rejects stale RR
  -- snapshots and serializes against commercial creation/renewal.
  -- Lock/version the tuple BEFORE assigning a range. PostgreSQL can
  -- evaluate a CHECK on a proposed row before detecting a stale UPDATE.
  -- The first statement leaves the disjoint-domain values unchanged;
  -- a stale RR transaction therefore must fail with 40001, not a CHECK.
  UPDATE public.fr_v23_institutional_issuance_fence_ci
    SET revision=revision+1
    WHERE singleton AND tenant_id=NEW.tenant_id AND institutional IS NULL;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'institutional issuance fence missing or already reserved'
      USING ERRCODE='42501';
  END IF;
  UPDATE public.fr_v23_institutional_issuance_fence_ci
    SET institutional=tstzrange(NEW.valid_from,NEW.valid_until,'[)')
    WHERE singleton AND tenant_id=NEW.tenant_id AND institutional IS NULL;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'institutional issuance fence lost' USING ERRCODE='42501';
  END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION public.r105c475_ci_refresh_commercial() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old_tenant uuid; new_tenant uuid; scoped_tenant uuid;
BEGIN
  IF TG_OP <> 'INSERT' THEN old_tenant:=OLD.tenant_id; END IF;
  IF TG_OP <> 'DELETE' THEN new_tenant:=NEW.tenant_id; END IF;
  UPDATE public.fr_v23_institutional_issuance_fence_ci
    SET revision=revision+1
    WHERE singleton AND (tenant_id=old_tenant OR tenant_id=new_tenant)
    RETURNING tenant_id INTO scoped_tenant;
  IF FOUND THEN
    -- Separate VOLATILE statement after the lock: READ COMMITTED obtains
    -- a fresh snapshot. RR/serializable stale writers fail on the UPDATE.
    -- Aggregate all active terms, not just the most recently changed row.
    UPDATE public.fr_v23_institutional_issuance_fence_ci f
       SET commercial=COALESCE((
         SELECT range_agg(tstzrange(e.valid_from,e.valid_until,'[)'))
         FROM public.saas_license_entitlements e
         WHERE e.tenant_id=scoped_tenant AND e.status='ACTIVE'
       ),'{}'::tstzmultirange)
       WHERE f.tenant_id=scoped_tenant;
  END IF;
  RETURN NULL;
END $$;

CREATE FUNCTION public.r105c475_ci_deny_truncate() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
  RAISE EXCEPTION 'institutional issuance fence requires row history' USING ERRCODE='42501';
END $$;
REVOKE ALL ON FUNCTION public.r105c475_ci_reserve_institutional(),
  public.r105c475_ci_refresh_commercial(),public.r105c475_ci_deny_truncate()
  FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
  frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier,
  frcaixinha_pg18_v23_owner_ci;

CREATE TRIGGER r105c475_ci_grant_reserve
 AFTER INSERT ON public.fr_v23_institutional_grant_ci
 FOR EACH ROW EXECUTE FUNCTION public.r105c475_ci_reserve_institutional();
CREATE TRIGGER r105c475_ci_commercial_refresh
 AFTER INSERT OR UPDATE OR DELETE ON public.saas_license_entitlements
 FOR EACH ROW EXECUTE FUNCTION public.r105c475_ci_refresh_commercial();
CREATE TRIGGER r105c475_ci_commercial_no_truncate
 BEFORE TRUNCATE ON public.saas_license_entitlements
 FOR EACH STATEMENT EXECUTE FUNCTION public.r105c475_ci_deny_truncate();
"""


async def exercise_r105c468_institutional_license(owner, paid_tenant, paid_admin, seed_license):
    """CI-only canonical license branch; no real grant or persistent DDL."""
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("FRCAIXINHA_CI_ISOLATED") != "1"
            or any(os.getenv(k) != "OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))
            or not await owner.fetchval("""SELECT current_database()='frcaixinha_ci'
                AND session_user='postgres' AND current_user='postgres'
                AND inet_server_port()=5432
                AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999""")):
        raise RuntimeError("R105C468_DISPOSABLE_ONLY")
    signature = "public.fr_v23_license(uuid,uuid)"
    read = "SELECT members_limit,quotas_limit FROM public.fr_v23_license($1,$2)"
    definition = await owner.fetchval("SELECT pg_get_functiondef($1::text::regprocedure)", signature)
    definer = await owner.fetchrow("""SELECT r.rolname,p.prosecdef,r.rolcanlogin,r.rolsuper,r.rolbypassrls
       FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner WHERE p.oid=$1::text::regprocedure""",signature)
    assert tuple(definer)==("frcaixinha_pg18_v23_owner_ci",True,False,False,False), "unexpected license definer"
    paid_before = await owner.fetchrow(read, paid_tenant, paid_admin)
    assert paid_before is not None
    entitlement_acl_query="""SELECT c.relacl::text,a.attname,a.attacl::text
       FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
       WHERE c.oid='public.saas_license_entitlements'::regclass
         AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum"""
    entitlement_acl_before=await owner.fetch(entitlement_acl_query)
    commercial_triggers_before=await owner.fetch("""
       SELECT tgname,pg_get_triggerdef(oid) AS definition FROM pg_trigger
       WHERE tgrelid='public.saas_license_entitlements'::regclass AND NOT tgisinternal
       ORDER BY tgname""")
    tx = owner.transaction()
    await tx.start()
    try:
        await owner.execute("""
          CREATE TABLE public.fr_v23_institutional_grant_ci (
            singleton boolean PRIMARY KEY CHECK(singleton),
            tenant_id uuid NOT NULL REFERENCES public.tenants(id),
            admin_id uuid NOT NULL REFERENCES public.users(id),
            plan_tier varchar(20) NOT NULL REFERENCES public.platform_license_plans(tier)
                CHECK(plan_tier IN ('ESSENCIAL','INTERMEDIARIO')),
            members_limit integer NOT NULL CHECK(members_limit>0),
            quotas_limit integer NOT NULL CHECK(quotas_limit>0),
            valid_from timestamptz NOT NULL,
            valid_until timestamptz NOT NULL CHECK(valid_until>valid_from),
            decision_hash text NOT NULL CHECK(decision_hash ~ '^[0-9a-f]{64}$'),
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK(recorded_at<=valid_from)
          );
          CREATE TABLE public.fr_v23_institutional_revocation_ci (
            singleton boolean PRIMARY KEY REFERENCES public.fr_v23_institutional_grant_ci(singleton),
            decision_hash text CHECK(decision_hash ~ '^[0-9a-f]{64}$'),
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            revoked_at timestamptz,
            CHECK ((revoked_at IS NULL) = (decision_hash IS NULL)),
            CHECK (revoked_at IS NULL OR revoked_at >= recorded_at)
          );
          -- A committed state row must exist before any institutional right is
          -- usable. On revocation update that same tuple; a stale SELECT FOR
          -- SHARE then rechecks it (or gets serialization failure).
          CREATE FUNCTION public.r105c471_ci_revoke_once() RETURNS trigger
          LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
          BEGIN
            IF OLD.revoked_at IS NOT NULL OR OLD.decision_hash IS NOT NULL
               OR NEW.singleton IS DISTINCT FROM OLD.singleton
               OR NEW.recorded_at IS DISTINCT FROM OLD.recorded_at
               OR NEW.decision_hash IS NULL OR NEW.revoked_at IS NULL
            THEN RAISE EXCEPTION 'institutional revocation immutable' USING ERRCODE='23514'; END IF;
            NEW.revoked_at:=clock_timestamp();
            RETURN NEW;
          END $$;
          REVOKE ALL ON FUNCTION public.r105c471_ci_revoke_once() FROM PUBLIC,
              frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
              frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
          ALTER TABLE public.fr_v23_institutional_grant_ci ENABLE ROW LEVEL SECURITY;
          ALTER TABLE public.fr_v23_institutional_grant_ci FORCE ROW LEVEL SECURITY;
          ALTER TABLE public.fr_v23_institutional_revocation_ci ENABLE ROW LEVEL SECURITY;
          ALTER TABLE public.fr_v23_institutional_revocation_ci FORCE ROW LEVEL SECURITY;
          REVOKE ALL ON public.fr_v23_institutional_grant_ci,public.fr_v23_institutional_revocation_ci
            FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
                 frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
          -- Canonical SECURITY DEFINER is the existing NOLOGIN/NOBYPASSRLS CI role.
          -- Row locking needs UPDATE on one column, not permission to change rows.
          GRANT SELECT ON public.fr_v23_institutional_grant_ci,public.fr_v23_institutional_revocation_ci
            TO frcaixinha_pg18_v23_owner_ci;
          GRANT UPDATE (singleton) ON public.fr_v23_institutional_grant_ci,public.fr_v23_institutional_revocation_ci
            TO frcaixinha_pg18_v23_owner_ci;
          CREATE POLICY r105c469_grant_read ON public.fr_v23_institutional_grant_ci
            FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true);
          CREATE POLICY r105c469_revocation_read ON public.fr_v23_institutional_revocation_ci
            FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true);
          CREATE POLICY r105c469_grant_lock ON public.fr_v23_institutional_grant_ci
            FOR UPDATE TO frcaixinha_pg18_v23_owner_ci USING (true) WITH CHECK (false);
          CREATE POLICY r105c469_grant_no_write ON public.fr_v23_institutional_grant_ci AS RESTRICTIVE
            FOR UPDATE TO frcaixinha_pg18_v23_owner_ci USING (true) WITH CHECK (false);
          CREATE TRIGGER immutable_row BEFORE UPDATE OR DELETE ON public.fr_v23_institutional_grant_ci
            FOR EACH ROW EXECUTE FUNCTION public.fr_v23_immutable();
          CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON public.fr_v23_institutional_grant_ci
            FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_immutable();
          CREATE POLICY r105c471_revocation_lock ON public.fr_v23_institutional_revocation_ci
            FOR UPDATE TO frcaixinha_pg18_v23_owner_ci USING (true) WITH CHECK (false);
          CREATE POLICY r105c471_revocation_no_write ON public.fr_v23_institutional_revocation_ci AS RESTRICTIVE
            FOR UPDATE TO frcaixinha_pg18_v23_owner_ci USING (true) WITH CHECK (false);
          CREATE TRIGGER immutable_row BEFORE DELETE ON public.fr_v23_institutional_revocation_ci
            FOR EACH ROW EXECUTE FUNCTION public.fr_v23_immutable();
          CREATE TRIGGER revoke_once BEFORE UPDATE ON public.fr_v23_institutional_revocation_ci
            FOR EACH ROW EXECUTE FUNCTION public.r105c471_ci_revoke_once();
          CREATE TRIGGER immutable_truncate BEFORE TRUNCATE ON public.fr_v23_institutional_revocation_ci
            FOR EACH STATEMENT EXECUTE FUNCTION public.fr_v23_immutable();
        """)
        # Retain the exact commercial function body; insert one guarded branch
        # without renaming the existing function or touching its callers or ACL.
        anchor = " FOR row_data IN SELECT pl.members_limit"
        assert definition.count(anchor) == 1
        institutional = """
 IF EXISTS(SELECT 1 FROM public.fr_v23_institutional_grant_ci WHERE tenant_id=p_tenant) THEN
  SELECT g.members_limit,g.quotas_limit INTO members_limit,quotas_limit
  FROM public.fr_v23_institutional_grant_ci g
  JOIN public.fr_v23_institutional_revocation_ci r ON r.singleton=g.singleton
  JOIN public.tenants t ON t.id=g.tenant_id
  JOIN public.users u ON u.id=g.admin_id
  JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
  JOIN public.platform_license_plans p ON p.tier=g.plan_tier
  WHERE g.tenant_id=p_tenant AND g.admin_id=p_admin
    AND t.admin_user_id=u.id AND t.is_owner_box AND t.status='ATIVO'
    AND u.is_master AND u.status='ACTIVE' AND m.role='TENANT_ADMIN' AND m.status='ATIVA'
    AND p.status='ACTIVE' AND p.members_limit=g.members_limit AND p.quotas_limit=g.quotas_limit
    AND g.recorded_at<=g.valid_from AND g.valid_from<=clock_timestamp()
    AND g.valid_until>clock_timestamp()
    AND r.revoked_at IS NULL AND r.decision_hash IS NULL
    AND NOT EXISTS(SELECT 1 FROM public.saas_license_entitlements e WHERE e.tenant_id=g.tenant_id
        AND e.status='ACTIVE' AND e.valid_from<g.valid_until AND g.valid_from<e.valid_until)
  FOR SHARE OF g,t,u,m,p,r;
  IF NOT FOUND THEN RAISE EXCEPTION 'institutional license unavailable' USING ERRCODE='42501'; END IF;
  RETURN NEXT;
  RETURN;
 END IF;
"""
        await owner.execute(definition.replace(anchor, institutional + anchor, 1))
        check = await owner.fetchrow(read, paid_tenant, paid_admin)
        assert tuple(check) == tuple(paid_before), "commercial regression"
        who, box, second = uuid4(), uuid4(), uuid4()
        await owner.execute("""INSERT INTO public.users(id,email,full_name,cpf,phone,status,is_master)
           VALUES($1,$2,'CI institutional',$3,'+550000000000','ACTIVE',true)""",
           who, f"ci-institutional-{who}@example.invalid", who.hex[:14])
        await owner.execute("""INSERT INTO public.tenants(id,display_name,contracting_party_id,admin_user_id,status,is_owner_box)
           VALUES($1,'CI official',$3,$4,'ATIVO',true),($2,'CI other',$3,$4,'ATIVO',false)""",
           box, second, str(who), who)
        await owner.execute("""INSERT INTO public.memberships(tenant_id,user_id,role,status)
           VALUES($1,$3,'TENANT_ADMIN','ATIVA'),($2,$3,'TENANT_ADMIN','ATIVA')""", box, second, who)
        # R105C490: actual schema joins, synthetic UUIDs only, no extra DB/role.
        from hashlib import sha256
        from scripts.frfinance_r105c490_oracle_institutional_binding import BINDING_SQL, binding_report
        tp=sha256(str(box).encode()).hexdigest()
        ap=sha256(str(who).encode()).hexdigest()
        observed=dict(await owner.fetchrow(BINDING_SQL,tp,ap))
        assert observed["pinned_boxes"]==observed["eligible_bindings"]==observed["eligible_plans"]==1
        assert observed["commercial_overlaps"]==observed["commercial_review_required"]==0
        assert observed["operator_full_visibility"] is True
        assert binding_report(observed)["binding_prerequisites_match"] is True
        assert not binding_report(dict(await owner.fetchrow(BINDING_SQL,tp,"0"*64)))["binding_prerequisites_match"]
        assert binding_report(dict(await owner.fetchrow(BINDING_SQL,"0"*64,ap)))["binding_prerequisites_match"] is False
        await owner.execute("UPDATE public.memberships SET status='SUSPENSA' WHERE tenant_id=$1 AND user_id=$2",box,who)
        denied_binding=dict(await owner.fetchrow(BINDING_SQL,tp,ap))
        assert denied_binding["eligible_bindings"]==0 and not binding_report(denied_binding)["binding_prerequisites_match"]
        await owner.execute("UPDATE public.memberships SET status='ATIVA' WHERE tenant_id=$1 AND user_id=$2",box,who)
        print("R105C490_PINNED_OWNER_ADMIN_BINDING_PG18_CI=PASS")
        async def denied(tenant, admin, reason="institutional license unavailable"):
            # Savepoint because expected SQL errors abort a PostgreSQL transaction.
            try:
                async with owner.transaction():
                    await owner.fetchrow(read,tenant,admin)
            except asyncpg.InsufficientPrivilegeError as exc:
                # ACL errors must never masquerade as a valid domain denial.
                assert exc.message == reason, "unexpected denial: "+exc.message
                return
            raise AssertionError("R105C468_UNEXPECTED_ENTITLEMENT")
        await denied(box,who,"license missing or ambiguous")  # Master/owner flag alone is insufficient.
        await denied(second,who,"license missing or ambiguous")
        # Fixture capacity is read from the real catalog in CI; no production
        # capacity or duration is implied by these synthetic values.
        async def grant(start_seconds,end_seconds, with_fence=True):
            await owner.execute("""INSERT INTO public.fr_v23_institutional_grant_ci
               (singleton,tenant_id,admin_id,plan_tier,members_limit,quotas_limit,valid_from,valid_until,decision_hash,recorded_at)
               SELECT true,$1,$2,tier,members_limit,quotas_limit,
                 now()+$4::integer*interval '1 second',now()+$5::integer*interval '1 second',$3,
                 LEAST(now(),now()+($4::integer-1)*interval '1 second')
               FROM public.platform_license_plans WHERE tier='INTERMEDIARIO'""",box,who,"a"*64,start_seconds,end_seconds)
            if with_fence:
                await owner.execute("INSERT INTO public.fr_v23_institutional_revocation_ci(singleton) VALUES(true)")
        # Preserve the R105C474 canonical reader regression before adding
        # issuance protection: without triggers it must still fail closed.
        baseline=owner.transaction()
        await baseline.start()
        try:
            await grant(-1,3600)
            await seed_license(box,who,"MONTHLY",8990)
            await denied(box,who)
        finally:
            await baseline.rollback()
        # Install the actual-table trigger design only in this disposable
        # transaction. No production migration, role or application grant.
        await owner.execute(R105C475_FENCE_CI_DDL)
        import runpy
        review=runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                  "scripts/frfinance_r105c478_institutional_storage_review.py"))
        for undo in (False,True):
            preview=review["render_review"](undo)
            assert preview.endswith("ROLLBACK;\n") and "COMMIT;" not in preview
        # Use the same empty-storage forward/reverse builder in PG18 CI,
        # with isolated names and a pinned CI target, no real grant.
        ci_pins=dict(ci=True,ci_server_addr=await owner.fetchval("SELECT host(inet_server_addr())"),
                     ci_backend_pid=owner.get_server_pid())
        # Parent already attested GITHUB_ACTIONS, isolation, flags, database,
        # role, port and PG version. A mismatching server or backend must fail
        # before DDL, even within this authenticated disposable session.
        for bad in (
            {**ci_pins,"ci_server_addr":"127.0.0.2" if ci_pins["ci_server_addr"]!="127.0.0.2" else "127.0.0.3"},
            {**ci_pins,"ci_backend_pid":ci_pins["ci_backend_pid"]+1},
        ):
            try:
                async with owner.transaction():
                    await owner.execute(review["forward"](**bad))
            except asyncpg.RaiseError as exc:
                assert exc.message=="R105C478_WRONG_TARGET"
            else:
                raise AssertionError("R105C479_WRONG_CI_PIN_ACCEPTED")
        for invalid in ({"ci":True}, {**ci_pins,"ci_server_addr":"8.8.8.8"},
                        {**ci_pins,"ci":False}, {**ci_pins,"ci_backend_pid":True}):
            try:
                review["forward"](**invalid)
            except ValueError:
                pass
            else:
                raise AssertionError("R105C479_INVALID_CI_PIN_ACCEPTED")
        storage=review["names"](ci=True)
        for relation in storage:
            assert await owner.fetchval("SELECT to_regclass($1)",relation) is None
        print("R105C479_CI_ADDRESS_AND_SESSION_PIN_NEGATIVES=PASS")
        await owner.execute(review["forward"](**ci_pins))
        for relation in storage:
            assert await owner.fetchval("""SELECT c.relrowsecurity AND c.relforcerowsecurity
              AND r.rolname='frc_ai_owner' FROM pg_class c JOIN pg_roles r ON r.oid=c.relowner
              WHERE c.oid=$1::text::regclass""",relation)
            assert await owner.fetchval("SELECT count(*) FROM "+relation)==0
            for role in ("frcaixinha_pg18_app","frcaixinha_pg18_auth",
                         "frcaixinha_pg18_verifier","frcaixinha_pg18_v23_owner_ci"):
                for priv in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
                    assert not await owner.fetchval("SELECT has_table_privilege($1::name,$2::text,$3::text)",role,relation,priv)
                for priv in ("SELECT","INSERT","UPDATE","REFERENCES"):
                    assert not await owner.fetchval("SELECT has_any_column_privilege($1::name,$2::text,$3::text)",role,relation,priv)
        occupied=owner.transaction()
        await occupied.start()
        try:
            await owner.execute("INSERT INTO "+storage[0]+"(singleton,tenant_id) VALUES(true,$1)",box)
            try:
                async with owner.transaction():
                    await owner.execute(review["reverse"](**ci_pins))
            except asyncpg.RaiseError as exc:
                assert exc.message=="R105C478_REVERSE_REFUSES_NOT_EMPTY_OR_DRIFT"
            else:
                raise AssertionError("R105C478_REVERSE_DROPPED_OCCUPIED_STATE")
            assert await owner.fetchval("SELECT count(*) FROM "+storage[0])==1
        finally:
            await occupied.rollback()
        await owner.execute(review["reverse"](**ci_pins))
        for relation in storage:
            assert await owner.fetchval("SELECT to_regclass($1)",relation) is None
        print("R105C478_EMPTY_STORAGE_FORWARD_REVERSE_AND_OCCUPIED_DENIAL_CI=PASS")
        # The exact R105C477 trigger bodies now run under the existing
        # nonsuperuser owner. No new role and no grant to the V2.3 reader.
        await owner.execute(review["CI_TRIGGER_OWNER_SQL"])
        for fn in ("r105c475_ci_reserve_institutional","r105c475_ci_refresh_commercial"):
            assert await owner.fetchval("""SELECT p.prosecdef AND r.rolname='frc_ai_owner'
               AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcanlogin
               AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp']
               FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner
               WHERE p.oid=$1::text::regprocedure""","public."+fn+"()")
        await owner.execute("""INSERT INTO public.fr_v23_institutional_issuance_fence_ci(singleton,tenant_id,commercial)
            SELECT true,$1,COALESCE(range_agg(tstzrange(valid_from,valid_until,'[)')),'{}'::tstzmultirange)
            FROM public.saas_license_entitlements WHERE tenant_id=$1 AND status='ACTIVE'""",box)
        async with owner.transaction():
            await owner.execute("SET LOCAL ROLE frc_ai_owner")
            assert await owner.fetchval("""SELECT count(tenant_id) FROM public.saas_license_entitlements
                WHERE tenant_id=$1""",paid_tenant)==0
            assert not await owner.fetchval("""SELECT has_column_privilege(current_user,
                'public.saas_license_entitlements','id','SELECT')""")
            assert not await owner.fetchval("""SELECT has_table_privilege(current_user,
                'public.saas_license_entitlements','UPDATE')""")
            await owner.execute("RESET ROLE")
        assert await owner.fetchval("""SELECT commercial='{}'::tstzmultirange
            FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton""")
        async def overlap_denied(operation):
            try:
                async with owner.transaction():
                    await operation()
            except asyncpg.CheckViolationError as exc:
                assert exc.constraint_name=="r105c475_disjoint_domains", exc.constraint_name
            else:
                raise AssertionError("R105C475_ISSUANCE_OVERLAP_ACCEPTED")
        # Commercial first: the institution cannot reserve the same period.
        savepoint=owner.transaction()
        await savepoint.start()
        try:
            await seed_license(box,who,"MONTHLY",8990)
            await overlap_denied(lambda: grant(-1,3600))
            assert await owner.fetchval("""SELECT institutional IS NULL
                FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton""")
        finally:
            await savepoint.rollback()
        savepoint=owner.transaction()
        await savepoint.start()
        try:
            await grant(-1,3600,with_fence=False)
            await denied(box,who)
        finally:
            await savepoint.rollback()
        for begin,end in ((-3600,-1800),(1800,3600)):
            savepoint=owner.transaction()
            await savepoint.start()
            try:
                await grant(begin,end)
                await denied(box,who)
            finally:
                await savepoint.rollback()
        await grant(-1,3600)
        limits = await owner.fetchrow(read,box,who)
        assert tuple(limits)==tuple(await owner.fetchrow(
            "SELECT members_limit,quotas_limit FROM public.platform_license_plans WHERE tier='INTERMEDIARIO'"))
        assert tuple(limits)==(50,50)
        # Institutional first: the real-schema commercial issue is denied
        # at the write boundary, not just at later authorization.
        await overlap_denied(lambda: seed_license(box,who,"MONTHLY",8990))
        assert tuple(await owner.fetchrow(read,box,who))==tuple(limits)
        # Adjacent commercial term is permitted; moving it into the reserved
        # window or reactivating a suspended overlapping term is rejected.
        adjacent_tx=owner.transaction()
        await adjacent_tx.start()
        try:
            start,end=await owner.fetchrow("""SELECT valid_from,valid_until
               FROM public.fr_v23_institutional_grant_ci WHERE singleton""")
            adjacent,_=await seed_license(box,who,"MONTHLY",8990,
                valid_from=end,valid_until=end+timedelta(days=30))
            assert await owner.fetchval("""SELECT commercial=tstzmultirange(tstzrange($1,$2,'[)'))
                FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton""",
                end,end+timedelta(days=30))
            assert tuple(await owner.fetchrow(read,box,who))==tuple(limits)
            await overlap_denied(lambda: owner.execute("""UPDATE public.saas_license_entitlements
                SET valid_from=$2,valid_until=$3 WHERE id=$1""",adjacent,start,end))
            await owner.execute("UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1",adjacent)
            assert await owner.fetchval("""SELECT commercial='{}'::tstzmultirange
                FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton""")
            await owner.execute("""UPDATE public.saas_license_entitlements
                SET valid_from=$2,valid_until=$3 WHERE id=$1""",adjacent,start,end)
            await overlap_denied(lambda: owner.execute("""UPDATE public.saas_license_entitlements
                SET status='ACTIVE' WHERE id=$1""",adjacent))
        finally:
            await adjacent_tx.rollback()
        assert tuple(await owner.fetchrow(read,box,who))==tuple(limits)
        assert await owner.fetchval("""SELECT commercial='{}'::tstzmultirange
             FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton""")
        await denied(box,paid_admin)
        await denied(second,who,"license missing or ambiguous")
        for role in ("frcaixinha_pg18_app","frcaixinha_pg18_auth","frcaixinha_pg18_verifier",
                     "frcaixinha_app_role","frcaixinha_auth_role","frcaixinha_verifier_role"):
            for relation in ("fr_v23_institutional_grant_ci","fr_v23_institutional_revocation_ci",
                             "fr_v23_institutional_issuance_fence_ci"):
                for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
                    assert not await owner.fetchval("SELECT has_table_privilege($1::name,$2::text,$3::text)",role,"public."+relation,privilege)
                for privilege in ("SELECT","INSERT","UPDATE","REFERENCES"):
                    assert not await owner.fetchval("SELECT has_any_column_privilege($1::name,$2::text,$3::text)",role,"public."+relation,privilege)
            assert not await owner.fetchval("SELECT has_function_privilege($1::name,$2::text,$3::text)",role,signature,"EXECUTE")
            for helper in ("r105c475_ci_reserve_institutional","r105c475_ci_refresh_commercial","r105c475_ci_deny_truncate"):
                assert not await owner.fetchval("SELECT has_function_privilege($1::name,$2::text,'EXECUTE')",role,"public."+helper+"()")
        for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
            assert not await owner.fetchval("SELECT has_table_privilege('frcaixinha_pg18_v23_owner_ci'::name,'public.fr_v23_institutional_issuance_fence_ci'::text,$1::text)",privilege)
        assert await owner.fetchval("""SELECT relrowsecurity AND relforcerowsecurity
            FROM pg_class WHERE oid='public.fr_v23_institutional_issuance_fence_ci'::regclass""")
        # Confirm neither row lock grants the definer authority to mutate.
        for sql in (
            "UPDATE public.fr_v23_institutional_grant_ci SET singleton=true WHERE singleton",
            "UPDATE public.fr_v23_institutional_revocation_ci SET singleton=true WHERE singleton",
        ):
            savepoint=owner.transaction()
            await savepoint.start()
            try:
                await owner.execute("SET LOCAL ROLE frcaixinha_pg18_v23_owner_ci")
                try:
                    await owner.execute(sql)
                except asyncpg.PostgresError as exc:
                    # Immutable/monotonic triggers may precede restrictive WITH CHECK.
                    assert (exc.sqlstate=="42501" or
                            (exc.sqlstate=="P0001" and exc.message=="immutable V23") or
                            (exc.sqlstate=="23514" and exc.message=="institutional revocation immutable")), exc.sqlstate
                else:
                    raise AssertionError("R105C469_DEFINER_MUTATION_ACCEPTED")
            finally:
                await savepoint.rollback()
        assert await owner.fetchval("SELECT current_user")=="postgres"
        assert await owner.fetchval("SELECT count(*) FROM public.saas_license_entitlements WHERE tenant_id=$1",box)==0
        assert await owner.fetchval("SELECT count(*) FROM public.saas_payment_intents WHERE tenant_id=$1",box)==0
        await owner.execute("UPDATE public.tenants SET is_owner_box=false WHERE id=$1",box)
        await denied(box,who)
        await owner.execute("UPDATE public.tenants SET is_owner_box=true WHERE id=$1",box)
        await owner.execute("UPDATE public.users SET is_master=false WHERE id=$1",who)
        await denied(box,who)
        await owner.execute("UPDATE public.users SET is_master=true WHERE id=$1",who)
        await owner.execute("UPDATE public.memberships SET status='SUSPENSA' WHERE tenant_id=$1 AND user_id=$2",box,who)
        await denied(box,who)
        await owner.execute("UPDATE public.memberships SET status='ATIVA' WHERE tenant_id=$1 AND user_id=$2",box,who)
        await owner.execute("""UPDATE public.fr_v23_institutional_revocation_ci
          SET decision_hash=$1,revoked_at=clock_timestamp() WHERE singleton""","b"*64)
        await denied(box,who)
        for sql in (
            "UPDATE public.fr_v23_institutional_revocation_ci SET revoked_at=NULL,decision_hash=NULL WHERE singleton",
            "UPDATE public.fr_v23_institutional_revocation_ci SET decision_hash=repeat('c',64) WHERE singleton",
        ):
            try:
                async with owner.transaction():
                    await owner.execute(sql)
            except asyncpg.CheckViolationError as exc:
                assert exc.message=="institutional revocation immutable"
            else:
                raise AssertionError("R105C471_REVOCATION_REWRITTEN")
        assert tuple(await owner.fetchrow(read,paid_tenant,paid_admin)) == tuple(paid_before)
    finally:
        await tx.rollback()
    assert await owner.fetchval("SELECT pg_get_functiondef($1::text::regprocedure)",signature)==definition
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_grant_ci')") is None
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_revocation_ci')") is None
    print("R105C468_INSTITUTIONAL_CANONICAL_LICENSE_CI_ROLLBACK=PASS")
    assert await owner.fetchval("SELECT to_regprocedure('public.r105c471_ci_revoke_once()')") is None
    print("R105C469_OWNER_RLS_AND_DOMAIN_DENIALS=PASS")
    print("R105C471_MONOTONIC_REVOCATION_CANONICAL_CI=PASS")
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_issuance_fence_ci')") is None
    for name in ("r105c475_ci_reserve_institutional","r105c475_ci_refresh_commercial","r105c475_ci_deny_truncate"):
        assert await owner.fetchval("SELECT to_regprocedure($1)","public."+name+"()") is None
    assert await owner.fetch("""SELECT tgname,pg_get_triggerdef(oid) AS definition FROM pg_trigger
        WHERE tgrelid='public.saas_license_entitlements'::regclass AND NOT tgisinternal ORDER BY tgname""")==commercial_triggers_before
    print("R105C475_ACTUAL_TABLE_ISSUANCE_FENCE_ROLLBACK_CI=PASS")
    assert not await owner.fetchval("""SELECT EXISTS(SELECT 1 FROM pg_policy
        WHERE polrelid='public.saas_license_entitlements'::regclass AND polname='r105c478_scoped_entitlement')""")
    assert await owner.fetch(entitlement_acl_query)==entitlement_acl_before
    print("R105C478_NONSUPERUSER_SCOPED_TRIGGER_AND_ROLLBACK_CI=PASS")


async def exercise_r105c471_fence_concurrency(owner):
    """Exercise the exact revocation tuple predicate/lock in disposable PG18.

    The preceding canonical license exercise proves integration/RLS; this
    independent committed fixture proves the lock primitive across connections,
    not an operational grant or a live-cycle financial transaction.
    """
    if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("FRCAIXINHA_CI_ISOLATED")!="1"
            or any(os.getenv(k)!="OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))
            or not await owner.fetchval("""SELECT current_database()='frcaixinha_ci'
                AND session_user='postgres' AND current_user='postgres'
                AND inet_server_port()=5432
                AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999""")):
        raise RuntimeError("R105C471_DISPOSABLE_ONLY")
    assert not owner.is_in_transaction()
    relation="public.fr_v23_institutional_fence_race_ci"
    assert await owner.fetchval("SELECT to_regclass($1)",relation) is None
    peer=None
    pending=None
    created=False
    read="""SELECT r.id FROM public.fr_v23_institutional_fence_race_ci r
        WHERE r.id=$1 AND r.revoked_at IS NULL AND r.decision_hash IS NULL FOR SHARE OF r"""
    revoke="""UPDATE public.fr_v23_institutional_fence_race_ci
        SET revoked_at=clock_timestamp(),decision_hash=repeat('a',64)
        WHERE id=$1 AND revoked_at IS NULL AND decision_hash IS NULL"""
    async def expect_blocked():
        for _ in range(500):
            if pending.done():
                raise AssertionError("R105C471_EXPECTED_LOCK_WAIT_NOT_OBSERVED")
            if await owner.fetchval("SELECT $1::int=ANY(pg_blocking_pids($2::int))",
                                    owner.get_server_pid(),peer.get_server_pid()):
                return
            await asyncio.sleep(0.02)
        raise AssertionError("R105C471_LOCK_WAIT_TIMEOUT")
    try:
        await owner.execute("""CREATE TABLE public.fr_v23_institutional_fence_race_ci (
            id integer PRIMARY KEY, revoked_at timestamptz,
            decision_hash text CHECK(decision_hash ~ '^[0-9a-f]{64}$'),
            CHECK ((revoked_at IS NULL) = (decision_hash IS NULL))
        )""")
        created=True
        await owner.execute("""ALTER TABLE public.fr_v23_institutional_fence_race_ci ENABLE ROW LEVEL SECURITY;
            ALTER TABLE public.fr_v23_institutional_fence_race_ci FORCE ROW LEVEL SECURITY;
            REVOKE ALL ON public.fr_v23_institutional_fence_race_ci FROM PUBLIC,
              frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
              frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier;
            INSERT INTO public.fr_v23_institutional_fence_race_ci(id) VALUES(1),(2),(3)""")
        peer=await asyncpg.connect(host="127.0.0.1",port=5432,database="frcaixinha_ci",
                                   user="postgres",password="ci-test-only")
        await peer.execute("SET statement_timeout='20s'")
        # Revocation wins: a read with an older statement snapshot blocks
        # on the changed tuple; READ COMMITTED must recheck and deny it.
        async with owner.transaction(isolation="read_committed"):
            assert await owner.execute(revoke,1)=="UPDATE 1"
            pending=asyncio.create_task(peer.fetchval(read,1))
            await expect_blocked()
        assert await asyncio.wait_for(pending,10) is None
        pending=None
        # The active right wins first: revocation waits until the operation
        # releases its share lock, then subsequent admission sees no right.
        async with owner.transaction(isolation="read_committed"):
            assert await owner.fetchval(read,2)==2
            pending=asyncio.create_task(peer.execute(revoke,2))
            await expect_blocked()
        assert await asyncio.wait_for(pending,10)=="UPDATE 1"
        pending=None
        assert await owner.fetchval(read,2) is None
        # A stale REPEATABLE READ snapshot must not treat the old tuple as
        # current. PostgreSQL returns serialization failure (40001).
        try:
            async with peer.transaction(isolation="repeatable_read"):
                assert await peer.fetchval("SELECT id FROM "+relation+" WHERE id=3")==3
                assert await owner.execute(revoke,3)=="UPDATE 1"
                await peer.fetchval(read,3)
        except asyncpg.SerializationError as exc:
            assert exc.sqlstate=="40001"
        else:
            raise AssertionError("R105C471_STALE_SNAPSHOT_ACCEPTED")
        assert await owner.fetchval(read,3) is None
    finally:
        if pending is not None:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)
        try:
            if peer is not None:
                await peer.close()
        finally:
            if created:
                await owner.execute("DROP TABLE public.fr_v23_institutional_fence_race_ci")
    assert await owner.fetchval("SELECT to_regclass($1)",relation) is None
    print("R105C471_REVOCATION_LOCK_ORDER_AND_STALE_SNAPSHOT_CI=PASS")

async def exercise_r105c474_cross_domain_fence(owner):
    """A shared-row exclusion primitive for commercial/institutional issuance.

    Only disposable PG18. This tests the cross-domain serialization rule,
    not an operational grant, a production trigger, or a financial release.
    """
    if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("FRCAIXINHA_CI_ISOLATED")!="1"
            or any(os.getenv(k)!="OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))
            or not await owner.fetchval("""SELECT current_database()='frcaixinha_ci'
                AND session_user='postgres' AND current_user='postgres'
                AND inet_server_port()=5432
                AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999""")):
        raise RuntimeError("R105C474_DISPOSABLE_ONLY")
    assert not owner.is_in_transaction()
    name="public.fr_v23_license_overlap_ci"
    assert await owner.fetchval("SELECT to_regclass($1)",name) is None
    created=False
    peer=None
    pending=None
    start=datetime.now(timezone.utc)
    end=start+timedelta(days=30)
    later=end+timedelta(days=30)
    # Each command updates the SAME row, rather than relying on a stale
    # NOT EXISTS snapshot of the other domain. The CHECK enforces disjoint
    # half-open ranges even when a blocked UPDATE is re-evaluated.
    institutional=f"""UPDATE {name} SET institutional=tstzrange($2,$3,'[)')
        WHERE id=$1 AND institutional IS NULL"""
    commercial=f"""UPDATE {name} SET commercial=tstzrange($2,$3,'[)')
        WHERE id=$1 AND commercial IS NULL"""
    async def blocked():
        for _ in range(500):
            if pending.done():
                raise AssertionError("R105C474_EXPECTED_LOCK_WAIT_NOT_OBSERVED")
            if await owner.fetchval("SELECT $1::int=ANY(pg_blocking_pids($2::int))",
                                    owner.get_server_pid(),peer.get_server_pid()):
                return
            await asyncio.sleep(.02)
        raise AssertionError("R105C474_LOCK_WAIT_TIMEOUT")
    try:
        await owner.execute(f"""CREATE TABLE {name} (
          id integer PRIMARY KEY,
          institutional tstzrange, commercial tstzrange,
          CONSTRAINT r105c474_disjoint CHECK
              (institutional IS NULL OR commercial IS NULL OR NOT (institutional && commercial)),
          CHECK (institutional IS NULL OR
             (NOT isempty(institutional) AND NOT lower_inf(institutional) AND NOT upper_inf(institutional)
              AND lower_inc(institutional) AND NOT upper_inc(institutional))),
          CHECK (commercial IS NULL OR
             (NOT isempty(commercial) AND NOT lower_inf(commercial) AND NOT upper_inf(commercial)
              AND lower_inc(commercial) AND NOT upper_inc(commercial)))
        );
        ALTER TABLE {name} ENABLE ROW LEVEL SECURITY;
        ALTER TABLE {name} FORCE ROW LEVEL SECURITY;
        REVOKE ALL ON {name} FROM PUBLIC,frcaixinha_app_role,frcaixinha_auth_role,
          frcaixinha_verifier_role,frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier,
          frcaixinha_pg18_v23_owner_ci;
        INSERT INTO {name}(id) VALUES(1),(2),(3),(4),(5)""")
        created=True
        peer=await asyncpg.connect(host="127.0.0.1",port=5432,database="frcaixinha_ci",
                                   user="postgres",password="ci-test-only")
        await peer.execute("SET statement_timeout='20s'")
        for row_id,first,second in ((1,institutional,commercial),(2,commercial,institutional)):
            async with owner.transaction(isolation="read_committed"):
                assert await owner.execute(first,row_id,start,end)=="UPDATE 1"
                pending=asyncio.create_task(peer.execute(second,row_id,start,end))
                await blocked()
            try:
                await asyncio.wait_for(pending,10)
            except asyncpg.CheckViolationError as exc:
                assert exc.constraint_name=="r105c474_disjoint"
            else:
                raise AssertionError("R105C474_OVERLAP_COMMITTED")
            finally:
                pending=None
            state=await owner.fetchrow(f"SELECT institutional IS NOT NULL i,commercial IS NOT NULL c FROM {name} WHERE id=$1",row_id)
            assert tuple(state)==((True,False) if row_id==1 else (False,True))
        # Adjacent (non-overlapping) terms are permitted by the interval rule.
        assert await owner.execute(institutional,3,start,end)=="UPDATE 1"
        assert await owner.execute(commercial,3,end,later)=="UPDATE 1"
        assert await owner.execute(institutional,3,start,end)=="UPDATE 0"
        # A transaction with an older snapshot cannot admit a conflicting term.
        try:
            async with peer.transaction(isolation="repeatable_read"):
                assert await peer.fetchval(f"SELECT id FROM {name} WHERE id=4")==4
                assert await owner.execute(commercial,4,start,end)=="UPDATE 1"
                await peer.execute(institutional,4,start,end)
        except asyncpg.SerializationError as exc:
            assert exc.sqlstate=="40001"
        else:
            raise AssertionError("R105C474_STALE_SNAPSHOT_ACCEPTED")
        # Rollback of the first issuer must leave the other issuer free to win.
        tx=owner.transaction(isolation="read_committed")
        await tx.start()
        try:
            assert await owner.execute(institutional,5,start,end)=="UPDATE 1"
            pending=asyncio.create_task(peer.execute(commercial,5,start,end))
            await blocked()
        finally:
            await tx.rollback()
        assert await asyncio.wait_for(pending,10)=="UPDATE 1"
        pending=None
        assert await owner.fetchval(f"SELECT institutional IS NULL AND commercial IS NOT NULL FROM {name} WHERE id=5")
    finally:
        if pending is not None:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)
        try:
            if peer is not None:
                await peer.close()
        finally:
            if created:
                await owner.execute(f"DROP TABLE {name}")
    assert await owner.fetchval("SELECT to_regclass($1)",name) is None
    print("R105C474_CROSS_DOMAIN_OVERLAP_LOCK_CI=PASS")


async def exercise_r105c475_actual_commercial_race(owner, tenant, entitlement):
    """Both issuance orders through the same trigger on actual CI tables.

    The tenant and entitlement already exist as synthetic paid fixtures. This
    does not assert official identity or grant a real institutional license.
    """
    if (os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("FRCAIXINHA_CI_ISOLATED")!="1"
            or any(os.getenv(k)!="OFF" for k in ("PIX_REAL","PAGAMENTOS_REAIS","ATIVACAO_REAL"))
            or not await owner.fetchval("""SELECT current_database()='frcaixinha_ci'
                AND session_user='postgres' AND current_user='postgres'
                AND inet_server_port()=5432
                AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999""")):
        raise RuntimeError("R105C475_DISPOSABLE_ONLY")
    assert not owner.is_in_transaction()
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_grant_ci')") is None
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_issuance_fence_ci')") is None
    before=await owner.fetchrow("""SELECT status,valid_from,valid_until FROM public.saas_license_entitlements
       WHERE id=$1 AND tenant_id=$2""",entitlement,tenant)
    assert before is not None and before["status"]=="ACTIVE"
    assert await owner.fetchval("""SELECT count(*) FROM public.saas_license_entitlements
       WHERE tenant_id=$1 AND status='ACTIVE'""",tenant)==1
    start,end=before["valid_from"],before["valid_until"]
    catalog_query="""SELECT tgname,pg_get_triggerdef(oid) AS definition FROM pg_trigger
      WHERE tgrelid='public.saas_license_entitlements'::regclass AND NOT tgisinternal ORDER BY tgname"""
    triggers_before=await owner.fetch(catalog_query)
    grant="""INSERT INTO public.fr_v23_institutional_grant_ci(singleton,tenant_id,valid_from,valid_until)
       VALUES(true,$1,$2,$3)"""
    activate="UPDATE public.saas_license_entitlements SET status='ACTIVE' WHERE id=$1"
    suspend="UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1"
    pending=None
    peer=None
    installed=False
    async def blocked():
        for _ in range(500):
            if pending.done():
                raise AssertionError("R105C475_ACTUAL_EXPECTED_LOCK_WAIT")
            if await owner.fetchval("SELECT $1::int=ANY(pg_blocking_pids($2::int))",
                                    owner.get_server_pid(),peer.get_server_pid()):
                return
            await asyncio.sleep(.02)
        raise AssertionError("R105C475_ACTUAL_LOCK_WAIT_TIMEOUT")
    async def reject_pending():
        try:
            await asyncio.wait_for(pending,10)
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name=="r105c475_disjoint_domains",exc.constraint_name
        else:
            raise AssertionError("R105C475_ACTUAL_OVERLAP_COMMITTED")
    try:
        async with owner.transaction():
            assert await owner.execute(suspend,entitlement)=="UPDATE 1"
            # Minimal synthetic grant input for trigger concurrency; canonical
            # grant/identity/immutability are tested by R105C468 separately.
            await owner.execute("""CREATE TABLE public.fr_v23_institutional_grant_ci(
              singleton boolean PRIMARY KEY CHECK(singleton),
              tenant_id uuid NOT NULL REFERENCES public.tenants(id),
              valid_from timestamptz NOT NULL,
              valid_until timestamptz NOT NULL CHECK(valid_until>valid_from));
              ALTER TABLE public.fr_v23_institutional_grant_ci ENABLE ROW LEVEL SECURITY;
              ALTER TABLE public.fr_v23_institutional_grant_ci FORCE ROW LEVEL SECURITY;
              REVOKE ALL ON public.fr_v23_institutional_grant_ci FROM PUBLIC,
               frcaixinha_app_role,frcaixinha_auth_role,frcaixinha_verifier_role,
               frcaixinha_pg18_app,frcaixinha_pg18_auth,frcaixinha_pg18_verifier,
               frcaixinha_pg18_v23_owner_ci""")
            await owner.execute(R105C475_FENCE_CI_DDL)
            await owner.execute("""INSERT INTO public.fr_v23_institutional_issuance_fence_ci(singleton,tenant_id,commercial)
            SELECT true,$1,COALESCE(range_agg(tstzrange(valid_from,valid_until,'[)')),'{}'::tstzmultirange)
            FROM public.saas_license_entitlements WHERE tenant_id=$1 AND status='ACTIVE'""",tenant)
        installed=True
        peer=await asyncpg.connect(host="127.0.0.1",port=5432,database="frcaixinha_ci",
                                    user="postgres",password="ci-test-only")
        await peer.execute("SET statement_timeout='20s'")
        # Grant wins: real entitlement reactivation waits then rejects.
        async with owner.transaction(isolation="read_committed"):
            assert await owner.execute(grant,tenant,start,end)=="INSERT 0 1"
            pending=asyncio.create_task(peer.execute(activate,entitlement))
            await blocked()
        await reject_pending()
        pending=None
        assert await owner.fetchval("SELECT status FROM public.saas_license_entitlements WHERE id=$1",entitlement)=="SUSPENDED"
        # Reset ONLY the removable synthetic fixture for the opposite order.
        async with owner.transaction():
            await owner.execute("DELETE FROM public.fr_v23_institutional_grant_ci")
            await owner.execute("""UPDATE public.fr_v23_institutional_issuance_fence_ci
              SET institutional=NULL,revision=revision+1 WHERE singleton""")
        async with owner.transaction(isolation="read_committed"):
            assert await owner.execute(activate,entitlement)=="UPDATE 1"
            pending=asyncio.create_task(peer.execute(grant,tenant,start,end))
            await blocked()
        await reject_pending()
        pending=None
        assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_institutional_grant_ci")==0
        # Stale snapshot of the active commercial term must not create a
        # grant after a concurrent state change, even if it now fits.
        state_sql="""SELECT revision,commercial='{}'::tstzmultirange AS empty,
                          institutional IS NULL AS unreserved
                    FROM public.fr_v23_institutional_issuance_fence_ci WHERE singleton"""
        try:
            async with peer.transaction(isolation="repeatable_read"):
                stale=await peer.fetchrow(state_sql)
                assert stale is not None and not stale["empty"] and stale["unreserved"]
                assert await owner.execute(suspend,entitlement)=="UPDATE 1"
                fresh=await owner.fetchrow(state_sql)
                assert fresh["revision"]==stale["revision"]+1
                assert fresh["empty"] and fresh["unreserved"]
                assert await peer.fetchrow(state_sql)==stale
                await peer.execute(grant,tenant,start,end)
        except asyncpg.SerializationError as exc:
            assert exc.sqlstate=="40001"
        else:
            raise AssertionError("R105C475_ACTUAL_STALE_ISSUANCE_ACCEPTED")
        assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_institutional_grant_ci")==0
        assert await owner.fetchrow(state_sql)==fresh, "stale attempt mutated fence"
        # A new transaction can legitimately reserve the now-empty range.
        # Roll it back to prove retry eligibility without changing the fixture.
        retry=peer.transaction(isolation="repeatable_read")
        await retry.start()
        try:
            assert await peer.execute(grant,tenant,start,end)=="INSERT 0 1"
            reserved=await peer.fetchrow(state_sql)
            assert reserved["revision"]==fresh["revision"]+1
            assert reserved["empty"] and not reserved["unreserved"]
        finally:
            await retry.rollback()
        assert await owner.fetchrow(state_sql)==fresh
        assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_institutional_grant_ci")==0
        print("R105C477_STALE_RR_VERSION_FIRST_AND_FRESH_RETRY_CI=PASS")
    finally:
        if pending is not None:
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)
        try:
            if peer is not None:
                await peer.close()
        finally:
            if installed:
                async with owner.transaction():
                    await owner.execute("""DROP TRIGGER r105c475_ci_commercial_refresh ON public.saas_license_entitlements;
                      DROP TRIGGER r105c475_ci_commercial_no_truncate ON public.saas_license_entitlements;
                      DROP TABLE public.fr_v23_institutional_grant_ci;
                      DROP FUNCTION public.r105c475_ci_reserve_institutional();
                      DROP FUNCTION public.r105c475_ci_refresh_commercial();
                      DROP FUNCTION public.r105c475_ci_deny_truncate();
                      DROP TABLE public.fr_v23_institutional_issuance_fence_ci""")
                    assert await owner.execute(activate,entitlement)=="UPDATE 1"
    assert await owner.fetch(catalog_query)==triggers_before
    assert await owner.fetchrow("""SELECT status,valid_from,valid_until FROM public.saas_license_entitlements
      WHERE id=$1 AND tenant_id=$2""",entitlement,tenant)==before
    assert await owner.fetchval("SELECT to_regclass('public.fr_v23_institutional_issuance_fence_ci')") is None
    print("R105C475_ACTUAL_COMMERCIAL_TRIGGER_LOCK_ORDERS_CI=PASS")


async def exercise_r105c317_manual_acl(owner, tenant, contribution, admin_token, member_token):
    """Rehearse a narrow manual-only ACL in the existing disposable transaction.

    No role, schema, database or service creation. All grants, policies and
    synthetic financial changes are rolled back, even on test failure.
    """
    assert await owner.fetchval("""
        SELECT current_database()='frcaixinha_ci' AND current_user='postgres'
        AND session_user='postgres' AND inet_server_port()=5432
        AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
    """) is True
    before = await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1", contribution)
    tables = ("sessions","users","tenants","memberships","cycles","contributions",
              "fr_v23_policy","fr_v23_admission","fr_v23_receipts","fr_v23_events",
              "pix_payment_intents","ledger_accounts","ledger_transactions","ledger_entries")
    role = "frcaixinha_pg18_v23_owner_ci"
    app = "frcaixinha_pg18_app"
    entry = ("public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text)",
             "public.fr_v23_review(text,uuid,uuid,text,uuid,date,text)",
             "public.fr_v23_receipt(text,uuid,uuid)")
    # Same SQL statements as the review-only Oracle renderer, with fixed CI role.
    import runpy
    candidate = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "scripts/frfinance_r105c319_manual_acl_candidate.py"))
    assert candidate["CI_OWNER"] == role
    for undo in (False, True):
        preview = candidate["render_review"](undo=undo)
        assert preview.endswith("ROLLBACK;\n") and "COMMIT;" not in preview
        assert "GRANT EXECUTE" not in preview
    inserts, updates = candidate["INSERTS"], candidate["UPDATES"]
    acl = await owner.fetch("""
        SELECT c.oid, c.relacl::text AS acl
        FROM pg_class c WHERE c.relnamespace='public'::regnamespace
        AND c.relname=ANY($1::text[]) ORDER BY c.oid
    """, list(tables))
    column_acl_sql = """SELECT a.attrelid,a.attnum,a.attacl::text AS acl FROM pg_attribute a
        JOIN pg_class c ON c.oid=a.attrelid WHERE c.relnamespace='public'::regnamespace
        AND c.relname=ANY($1::text[]) AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY a.attrelid,a.attnum"""
    column_acl = await owner.fetch(column_acl_sql,list(tables))
    policy_sql = """SELECT polrelid,polname,polcmd,polpermissive,polroles,
        pg_get_expr(polqual,polrelid) AS qual,pg_get_expr(polwithcheck,polrelid) AS check_expr
        FROM pg_policy WHERE polrelid IN (SELECT oid FROM pg_class
        WHERE relnamespace='public'::regnamespace AND relname=ANY($1::text[]))
        ORDER BY polrelid,polname"""
    before_policies = await owner.fetch(policy_sql,list(tables))
    cycle = await owner.fetchval("SELECT cycle_id FROM public.contributions WHERE id=$1", contribution)
    before_ledger = await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",tenant)
    f_acl = await owner.fetch("""
        SELECT p.oid,p.proacl::text AS acl FROM pg_proc p
        WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_'
        ORDER BY p.oid
    """)
    tx = owner.transaction()
    await tx.start()
    try:
        assert await owner.fetchval("""
            SELECT NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
            AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication
            AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE roleid=r.oid OR member=r.oid)
            FROM pg_roles r WHERE rolname=$1
        """, role) is True
        for table in tables:
            assert await owner.fetchval("""
                SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
                WHERE oid=to_regclass('public.'||$1)
            """, table) is True
            cols = await owner.fetchval("""
                SELECT string_agg(quote_ident(attname),',' ORDER BY attnum)
                FROM pg_attribute WHERE attrelid=to_regclass('public.'||$1)
                AND attnum>0 AND NOT attisdropped
            """, table)
            # Only fixed relation/role names and catalog-quoted column identifiers.
            await owner.execute(f"REVOKE ALL ON public.{table} FROM {app},frcaixinha_app_role,PUBLIC")
            await owner.execute(f"REVOKE ALL PRIVILEGES ({cols}) ON public.{table} FROM {app},frcaixinha_app_role,PUBLIC")
            await owner.execute(f"REVOKE INSERT,DELETE,TRUNCATE ON public.{table} FROM {role}")
            await owner.execute(f"REVOKE INSERT ({cols}) ON public.{table} FROM {role}")
            if table not in ("sessions","users","tenants","memberships"):
                await owner.execute(f"REVOKE UPDATE ON public.{table} FROM {role}")
                await owner.execute(f"REVOKE UPDATE ({cols}) ON public.{table} FROM {role}")
        # Remove the broad CI-only owner write policies on the candidate tables,
        # retaining public legacy policies, owner SELECT and identity locks.
        for cmd, mapping in (("INSERT", inserts), ("UPDATE", updates)):
            for table in mapping:
                prior_policies = await owner.fetch("""
                    SELECT quote_ident(policyname) AS name FROM pg_policies
                    WHERE schemaname='public' AND tablename=$1
                    AND cmd=$2 AND roles=ARRAY[$3::name]
                """, table, cmd, role)
                for policy in prior_policies:
                    await owner.execute(f"DROP POLICY {policy['name']} ON public.{table}")
        # Execute actual PL/pgSQL profiles, not just the DDL builder.
        artifacts = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "scripts/frfinance_r105c322_manual_acl_artifacts.py"))
        async def exact_profile(installed):
            for guard in (candidate["_profile"](installed=installed),
                          artifacts["_explicit_grants"](installed=installed)):
                await owner.execute(guard.replace(candidate["OWNER"], role))
        await exact_profile(False)
        for stmt in candidate["acl_steps"](role):
            await owner.execute(stmt)
        await exact_profile(True)
        try:
            async with owner.transaction():
                await owner.execute("DROP POLICY r105c319_manual_insert_limit ON public.fr_v23_receipts")
                await exact_profile(True)
        except asyncpg.PostgresError as exc:
            assert exc.sqlstate == "P0001" and "R105C319_POLICY_STATE" in str(exc)
        else:
            raise AssertionError("R105C328_PARTIAL_POLICY_ACCEPTED")
        await exact_profile(True)
        assert await owner.fetchval("""
            SELECT count(*) FROM pg_policies WHERE schemaname='public'
            AND policyname LIKE 'r105c319_manual_%' AND roles=ARRAY[$1::name]
        """, role) == 14
        # The actual candidate rollback must reject policy expression drift,
        # not just matching names/roles. Reparse expected expressions under
        # the same relation OIDs; the transient comparison policies disappear.
        artifacts = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "scripts/frfinance_r105c322_manual_acl_artifacts.py"))
        for stmt in artifacts["expression_check_steps"](role):
            await owner.execute(stmt)
        try:
            async with owner.transaction():
                await owner.execute("""
                    ALTER POLICY r105c319_manual_update_limit ON public.contributions
                    USING (true) WITH CHECK (true)
                """)
                for stmt in artifacts["expression_check_steps"](role):
                    await owner.execute(stmt)
        except asyncpg.PostgresError as exc:
            assert exc.sqlstate == "P0001" and "R105C322_POLICY_EXPRESSION" in str(exc)
        else:
            raise AssertionError("R105C322_DRIFT_ACCEPTED")
        for stmt in artifacts["expression_check_steps"](role):
            await owner.execute(stmt)
        assert await owner.fetchval("""
            SELECT count(*) FROM pg_policies WHERE schemaname='public'
            AND policyname LIKE 'r105c322_verify_%'
        """) == 0
        # Do not grant the forbidden legacy GUC helper to make the test pass.
        assert await owner.fetchval("""
            SELECT count(*)>0 AND bool_and(NOT has_function_privilege($1::name,p.oid,'EXECUTE'))
            FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
            AND p.proname='rls_user_active_tenants'
        """, role) is True
        # A valid-shape INSERT with a wrong tenant/cycle pair must be rejected
        # specifically by the restrictive RLS predicate, not by missing helper ACLs.
        await owner.execute(f"SET LOCAL ROLE {role}")
        try:
            async with owner.transaction():
                await owner.execute("""
                    INSERT INTO public.ledger_accounts
                    (tenant_id,cycle_id,cycle_account_kind,account_code,account_name,account_type,balance_cents)
                    VALUES($1,$2,'MANUAL_DOCUMENTED','R105C319-INVALID','CI','ASSET',0)
                """, uuid4(), cycle)
        except asyncpg.InsufficientPrivilegeError as exc:
            assert "row-level security policy" in str(exc) and "ledger_accounts" in str(exc), (
                "R105C320_SCOPE_NOT_PROVEN", type(exc).__name__, str(exc))
        else:
            raise AssertionError("R105C319_RLS_WRONG_SCOPE")
        await owner.execute("RESET ROLE")
        functions = await owner.fetch("""
            SELECT format('%I.%I(%s)',n.nspname,p.proname,oidvectortypes(p.proargtypes)) AS sig
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_'
        """)
        for fn in functions:
            await owner.execute(f"REVOKE EXECUTE ON FUNCTION {fn['sig']} FROM {app},frcaixinha_app_role,PUBLIC")
        # R105C342 exercise the exact generated GRANT/REVOKE statements with
        # only the already isolated test role substituted. The full Oracle
        # guard must reject this disposable identity.
        from app.v23_manual_execute_candidate import render_manual_execute_candidates
        evidence = json.loads(Path(__file__).with_name("r105c339_oracle_policy_rows.json").read_text())
        forward, inverse = render_manual_execute_candidates(evidence["policies"])
        guard = forward[forward.index("DO $r105c342$"):forward.index("END $r105c342$;")+len("END $r105c342$;")]
        try:
            async with owner.transaction():
                await owner.execute(guard)
        except asyncpg.PostgresError as exc:
            assert exc.sqlstate=="P0001" and "R105C342_IDENTITY" in str(exc)
        else:
            raise AssertionError("R105C342_ORACLE_GUARD_ACCEPTED_CI")
        await owner.execute(f"GRANT EXECUTE ON FUNCTION {entry[2]} TO {app}")
        manual_acl_sql = """
            SELECT p.oid,ARRAY(SELECT format('%s:%s:%s:%s',x.grantor,x.grantee,
               x.privilege_type,x.is_grantable)
               FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) x
               ORDER BY x.grantor,x.grantee,x.privilege_type,x.is_grantable) AS acl
            FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
            AND starts_with(p.proname::text,'fr_v23_') ORDER BY p.oid
        """
        before_manual_execute = await owner.fetch(manual_acl_sql)
        for stmt in forward.splitlines():
            if stmt.startswith("GRANT EXECUTE "):
                await owner.execute(stmt.replace(" TO frc_ai_app;",f" TO {app};"))
        enabled = set(await owner.fetchval("""
            SELECT array_agg(p.oid) FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
            AND left(p.proname,7)='fr_v23_' AND has_function_privilege($1::name,p.oid,'EXECUTE')
        """, app))
        assert enabled == set(await owner.fetchval(
            "SELECT array_agg(to_regprocedure(s)::oid) FROM unnest($1::text[]) u(s)", list(entry)))
        assert await owner.fetchval("""
            SELECT NOT EXISTS(SELECT 1 FROM pg_class c WHERE c.relnamespace='public'::regnamespace
            AND c.relname=ANY($1::text[]) AND (
                has_table_privilege($2::name,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE')
                OR has_any_column_privilege($2::name,c.oid,'INSERT,UPDATE,REFERENCES')))
        """, list(tables), app) is True
        # The SELECT-only profile inspector runs against the same narrowed
        # fixture, after the canonical expression checks above. This CI digest
        # is not an Oracle pin or an operational release token.
        policy_digest = await inspect_manual_owner_profile(owner, disposable_ci=True)
        require_reviewed_policy_digest(policy_digest, policy_digest)
        try:
            async with owner.transaction():
                await owner.execute("""
                    ALTER POLICY r105c319_manual_update_limit ON public.contributions
                    USING (tenant_id IS NOT NULL) WITH CHECK (tenant_id IS NOT NULL)
                """)
                changed = await inspect_manual_owner_profile(owner, disposable_ci=True)
                require_reviewed_policy_digest(changed, policy_digest)
        except ManualCatalogDrift:
            pass
        else:
            raise AssertionError("R105C336_POLICY_DIGEST_DRIFT_ACCEPTED")
        require_reviewed_policy_digest(
            await inspect_manual_owner_profile(owner, disposable_ci=True), policy_digest
        )
        print("R105C336_NARROW_OWNER_PROFILE_AND_DIGEST=PASS")
        await owner.execute("SET LOCAL ROLE frcaixinha_pg18_app")
        request, ref, day = uuid4(), "CI-R105C317-"+uuid4().hex, date(2027,1,10)
        record = "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9)"
        review = "SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7)"
        args = (tenant,request,contribution,100,"DINHEIRO",day,ref,"CI-R105C317")
        for invalid_token in (member_token, "z"*64):
            try:
                async with owner.transaction():
                    await owner.fetchval(record, invalid_token, *args)
            except asyncpg.InsufficientPrivilegeError:
                pass
            else:
                raise AssertionError("R105C317_UNAUTHORIZED_RECORD")
        try:
            async with owner.transaction():
                await owner.execute("UPDATE public.contributions SET amount_paid=0 WHERE id=$1", contribution)
        except asyncpg.InsufficientPrivilegeError:
            pass
        else:
            raise AssertionError("R105C317_DIRECT_DML")
        try:
            async with owner.transaction():
                await owner.fetchval(record, admin_token, uuid4(), *args[1:])
        except asyncpg.InsufficientPrivilegeError:
            pass
        else:
            raise AssertionError("R105C319_WRONG_TENANT")
        rid = await owner.fetchval(record, admin_token, *args)
        assert await owner.fetchval(record, admin_token, *args) == rid
        try:
            async with owner.transaction():
                await owner.fetchval(review, member_token,tenant,rid,"CONFIRM",uuid4(),day,"CI-R105C317")
        except asyncpg.InsufficientPrivilegeError:
            pass
        else:
            raise AssertionError("R105C317_MEMBER_CONFIRM")
        assert await owner.fetchval(review, admin_token,tenant,rid,"CONFIRM",uuid4(),day,"CI-R105C317") == "CONFIRMED"
        receipt = await owner.fetchrow("SELECT * FROM public.fr_v23_receipt($1,$2,$3)",member_token,tenant,rid)
        assert receipt["state"] == "CONFIRMED" and receipt["amount_cents"] == 100 and receipt["bank_reconciled"] is False
        assert await owner.fetchval(review, member_token,tenant,rid,"CONTEST",uuid4(),day,"CI-R105C317") == "CONTESTED"
        assert await owner.fetchval(review, admin_token,tenant,rid,"REVERSE",uuid4(),day,"CI-R105C317") == "REVERSED"
        await owner.execute("RESET ROLE")
        await owner.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",contribution) == before
        assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_events WHERE receipt_id=$1",rid) == 3
        # Exercise the inverse DDL too. It removes only candidate grants/policies,
        # never the ledger or audit history; outer transaction restores fixture.
        for stmt in inverse.splitlines():
            if stmt.startswith("REVOKE EXECUTE "):
                await owner.execute(stmt.replace(" FROM frc_ai_app RESTRICT;",f" FROM {app} RESTRICT;"))
        assert before_manual_execute == await owner.fetch(manual_acl_sql)
        assert set(await owner.fetchval("""
            SELECT array_agg(p.oid) FROM pg_proc p WHERE p.pronamespace='public'::regnamespace
            AND left(p.proname,7)='fr_v23_' AND has_function_privilege($1::name,p.oid,'EXECUTE')
        """, app)) == {await owner.fetchval("SELECT to_regprocedure($1)::oid", entry[2])}
        print("R105C342_GENERATED_EXECUTE_ROUNDTRIP_CI=PASS")
        for stmt in candidate["acl_steps"](role, undo=True):
            await owner.execute(stmt)
        await exact_profile(False)
        for cmd, mapping in (("INSERT", inserts), ("UPDATE", updates)):
            for table in mapping:
                assert await owner.fetchval(
                    "SELECT has_any_column_privilege($1::name,to_regclass('public.'||$2),$3)",
                    role, table, cmd) is False
        assert await owner.fetchval("""
            SELECT count(*) FROM pg_policies WHERE schemaname='public'
            AND policyname LIKE 'r105c319_manual_%'
        """) == 0
        assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_events WHERE receipt_id=$1",rid) == 3
    finally:
        await tx.rollback()
    assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",contribution) == before
    assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_receipts WHERE tenant_id=$1 AND reference=$2",tenant,ref) == 0
    assert acl == await owner.fetch("""
        SELECT c.oid,c.relacl::text AS acl FROM pg_class c WHERE c.relnamespace='public'::regnamespace
        AND c.relname=ANY($1::text[]) ORDER BY c.oid
    """, list(tables))
    assert column_acl == await owner.fetch(column_acl_sql,list(tables))
    assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",tenant) == before_ledger
    assert f_acl == await owner.fetch("""
        SELECT p.oid,p.proacl::text AS acl FROM pg_proc p
        WHERE p.pronamespace='public'::regnamespace AND left(p.proname,7)='fr_v23_' ORDER BY p.oid
    """)
    assert before_policies == await owner.fetch(policy_sql,list(tables))
    print("R105C317_MANUAL_ONLY_NARROW_ACL_ROLLBACK=PASS")
    print("R105C319_MANUAL_ACL_RLS_INVERSE=PASS")
    print("R105C320_LEGACY_HELPER_DENIED_AND_SCOPE_ENFORCED=PASS")
    print("R105C322_CANONICAL_POLICY_DRIFT_DENIED=PASS")
    print("R105C328_ACTUAL_PLPGSQL_PROFILES_AND_INVERSE=PASS")

async def main():
    expected={"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1","PGHOST":"127.0.0.1","PGPORT":"5432","PGUSER":"postgres","PGPASSWORD":"ci-test-only","PGDATABASE":"frcaixinha_ci","PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}
    if any(os.getenv(k)!=v for k,v in expected.items()): raise RuntimeError("M41320_DISPOSABLE_ONLY")
    owner=await asyncpg.connect(host="127.0.0.1",port=5432,database="frcaixinha_ci",user="postgres",password="ci-test-only")
    assert await owner.fetchval("SELECT current_setting('server_version_num')::int BETWEEN 180000 AND 189999")
    # Exercise the existing application, middleware, /api/v1 URLs and its
    # original pool/transaction implementation, not a second FastAPI app.
    expected_dsn="postgresql://frcaixinha_pg18_app:ci-test-only@127.0.0.1:5432/frcaixinha_ci"
    if os.getenv("ENVIRONMENT")!="development" or settings.DATABASE_URL!=expected_dsn or os.getenv("DATABASE_URL")!=expected_dsn:
        raise RuntimeError("M42800_ORIGINAL_CI_DSN")
    from app.main import app
    pool=await get_db_pool()
    # Keep the API 403 mapping while retaining a narrow diagnostic in disposable PG18.
    # Never include bound arguments, SQL text, exception text, or PL/pgSQL source lines.
    admission_sql="SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6) AS obligations"
    admission_errors=[]
    original_fetchrow=product_v23.V23Transaction.fetchrow
    async def capture_admission_error(self,statement,*args):
        try:
            return await original_fetchrow(self,statement,*args)
        except asyncpg.PostgresError as exc:
            if statement==admission_sql and exc.sqlstate=="42501":
                where=getattr(exc,"where","") or ""
                match=re.search(r"PL/pgSQL function ([A-Za-z0-9_.(), ]+) line ([0-9]+)",where)
                source=match.group(1).strip() if match else "UNRESOLVED"
                if not re.fullmatch(r"[A-Za-z0-9_.(), ]+",source): source="UNRESOLVED"
                admission_errors.append({"sqlstate":"42501","function":source,
                    "line":int(match.group(2)) if match else None,
                    "schema":getattr(exc,"schema_name",None),
                    "table":getattr(exc,"table_name",None),
                    "constraint":getattr(exc,"constraint_name",None)})
            raise
    async def isolated_ci_release():
        # In-process test override of the release gate only. The real
        # transaction implementation and original routes are NOT overridden.
        return None
    assert product_v23.unreleased_transaction not in app.dependency_overrides
    assert not any(dependency in app.dependency_overrides for dependency in (
        require_v23_runtime_release, require_manual_receipt_runtime_release, product_v23.read_only_transaction,
        require_onboarding_executor,
    ))
    async def user():
        u=uuid4()
        await owner.execute("INSERT INTO public.users(id,email,full_name,cpf,phone,status) VALUES($1,$2,'CI V23',$3,'+550000000000','ACTIVE')",u,f"ci-v23-{u}@example.invalid",u.hex[:14])
        return u
    async def tenant(admin):
        t=uuid4()
        await owner.execute("INSERT INTO public.tenants(id,display_name,contracting_party_id,admin_user_id,status) VALUES($1,'CI V23',$2,$3,'ATIVO')",t,str(t),admin)
        await owner.execute("INSERT INTO public.memberships(tenant_id,user_id,role,status,joined_at) VALUES($1,$2,'TENANT_ADMIN','ATIVA','2026-12-10')",t,admin)
        return t
    async def member(t,u):
        return await owner.fetchval("INSERT INTO public.memberships(tenant_id,user_id,role,status,joined_at) VALUES($1,$2,'TENANT_MEMBER','ATIVA','2026-12-10') RETURNING id",t,u)
    async def token(t,u,role):
        raw=uuid4().hex+uuid4().hex
        await owner.execute("INSERT INTO public.sessions(token_hash,user_id,active_role,active_tenant_id,expires_at) VALUES(encode(public.digest($1,'sha256'),'hex'),$2,$3,$4,now()+interval '30 minutes')",raw,u,role,t)
        return {"Authorization":"Bearer "+raw}
    try:
        product_v23.V23Transaction.fetchrow=capture_admission_error
        app.dependency_overrides[require_v23_runtime_release]=isolated_ci_release
        app.dependency_overrides[require_manual_receipt_runtime_release]=isolated_ci_release
        app.dependency_overrides[product_v23.read_only_transaction]=lambda:product_v23.V23Transaction()
        # M42867: additional tenant-bound FK on the new event table only.
        # This suite is already fenced to the original disposable CI service.
        await owner.execute("ALTER TABLE public.fr_v23_events ADD CONSTRAINT fr_v23_event_ledger_tenant_fk FOREIGN KEY(ledger_id,tenant_id) REFERENCES public.ledger_transactions(id,tenant_id)")
        admin,member_a,member_b,other_admin=await user(),await user(),await user(),await user()
        t,other=await tenant(admin),await tenant(other_admin)
        ma,mb=await member(t,member_a),await member(t,member_b)
        h,ha,hb,ho=await token(t,admin,"TENANT_ADMIN"),await token(t,member_a,"TENANT_MEMBER"),await token(t,member_b,"TENANT_MEMBER"),await token(other,other_admin,"TENANT_ADMIN")
        doc=await owner.fetchval("INSERT INTO public.contract_documents(document_kind,version_label,sha256,source_reference,published_at) VALUES('TENANT_MEMBERSHIP',$1,$2,'CI_ONLY_V23',now()) RETURNING id","CI-"+uuid4().hex,"a"*64)
        for u in (admin,member_a):
            await owner.execute("INSERT INTO public.contract_acceptances(document_id,document_kind,user_id,tenant_id,evidence_hash,evidence_method) VALUES($1,'TENANT_MEMBERSHIP',$2,$3,$4,'CI_VERIFIED_IDENTITY')",doc,u,t,"b"*64)
        # Synthetic Contract A, price and payment in the SAME disposable canonical schema.
        contract_a=await owner.fetchval("INSERT INTO public.contract_documents(document_kind,version_label,sha256,source_reference,published_at) VALUES('PLATFORM_LICENSE',$1,$2,'CI_ONLY_V23_A',now()) RETURNING id","CI-"+uuid4().hex,"c"*64)
        price=await owner.fetchval("INSERT INTO public.platform_license_price_versions(plan_tier,monthly_price,annual_price,reason) VALUES('ESSENCIAL',89.90,700.33,'CI independent pricing only') RETURNING id")
        async def seed_license(tenant_id,actor,period,amount,*,valid_from=None,valid_until=None):
            acc=await owner.fetchval("INSERT INTO public.contract_acceptances(document_id,document_kind,user_id,tenant_id,evidence_hash,evidence_method) VALUES($1,'PLATFORM_LICENSE',$2,NULL,$3,'CI_VERIFIED_IDENTITY') RETURNING id",contract_a,actor,"d"*64)
            prep=await owner.fetchval("INSERT INTO public.saas_subscription_preparations(tenant_id,admin_user_id,plan_tier,price_version_id,billing_period,contract_acceptance_id) VALUES($1,$2,'ESSENCIAL',$3,$4,$5) RETURNING id",tenant_id,actor,price,period,acc)
            pay=await owner.fetchval("INSERT INTO public.saas_payment_intents(preparation_id,tenant_id,admin_user_id,price_version_id,expected_amount_cents,external_reference,idempotency_key,provider_payment_id,platform_collector_id,live_mode,status,paid_at,reconciled_at) VALUES($1,$2,$3,$4,$5,$6,$7,$8,'123',false,'APPROVED',now(),now()) RETURNING id",prep,tenant_id,actor,price,amount,"CI-"+uuid4().hex,uuid4().hex,str(uuid4().int)[:38])
            ent=await owner.fetchval("INSERT INTO public.saas_license_entitlements(preparation_id,payment_intent_id,tenant_id,plan_tier,valid_from,valid_until) VALUES($1,$2,$3,'ESSENCIAL',COALESCE($4::timestamptz,now()-interval '1 day'),COALESCE($5::timestamptz,now()+interval '30 days')) RETURNING id",prep,pay,tenant_id,valid_from,valid_until)
            return ent,pay
        prefix=f"{settings.API_V1_STR}/tenants/{t}/v23"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://ci.invalid") as client:
            cycle=dict(request_id=str(uuid4()),start="2026-12-10",first_due="2026-12-10",last_due="2027-11-10",closing="2027-12-20",quota_cents=5000,admin_bps=1300,late_days=75,late_competences=2,mode="MANUAL",document_id=str(doc))
            async def post(path,body,headers=h,status=200):
                res=await client.post(prefix+path,json=body,headers=headers)
                if status==200 and res.status_code==403 and path.endswith("/admissions"):
                    raise AssertionError(("M42800_ADMISSION_SQL_DENIED",
                        admission_errors[-1] if admission_errors else "NO_SERVER_DIAGNOSTIC"))
                assert res.status_code==status,(path,status,res.status_code,res.text)
                return res.json()
            async def accepted(policy):
                digest=(await post("/policies/preview",policy))["policy_hash"]
                return {**policy,"policy_hash":digest,"accepted":True}
            await post("/policies/preview",cycle,ha,403)
            await post("/policies/preview",cycle,ho,403)
            payload=await accepted(cycle)
            await post("/cycles",payload,h,403)
            ent,pay=await seed_license(t,admin,"MONTHLY",8990)
            other_ent,other_pay=await seed_license(other,other_admin,"ANNUAL",70033)
            await exercise_r105c468_institutional_license(owner,t,admin,seed_license)
            await exercise_r105c471_fence_concurrency(owner)
            await exercise_r105c474_cross_domain_fence(owner)
            await exercise_r105c475_actual_commercial_race(owner,t,ent)
            assert await owner.fetchval("SELECT quotas_limit FROM public.fr_v23_license($1,$2)",other,other_admin)==40
            await owner.execute("UPDATE public.saas_payment_intents SET expected_amount_cents=70034 WHERE id=$1",other_pay)
            try:
                await owner.fetchval("SELECT quotas_limit FROM public.fr_v23_license($1,$2)",other,other_admin)
            except asyncpg.InsufficientPrivilegeError: pass
            else: raise AssertionError("incorrect annual price accepted")
            await owner.execute("UPDATE public.saas_payment_intents SET expected_amount_cents=70033 WHERE id=$1",other_pay)
            await post("/cycles",{**payload,"policy_hash":"0"*64},h,409)
            await post("/cycles",payload,ha,403)
            await post("/cycles",payload,ho,403)
            c=(await post("/cycles",payload))["cycle_id"]
            assert (await post("/cycles",payload))["cycle_id"]==c
            await post("/cycles",{**payload,"quota_cents":5001},h,409)
            payload2=await accepted({**cycle,"request_id":str(uuid4()),"mode":"HYBRID"})
            c2=(await post("/cycles",payload2))["cycle_id"]
            assert c!=c2 and payload["policy_hash"]!=payload2["policy_hash"]
            try:
                await owner.execute("UPDATE public.cycles SET settlement_date=settlement_date+1 WHERE id=$1",UUID(c))
            except asyncpg.CheckViolationError: pass
            else: raise AssertionError("accepted dates editable")
            # M41390: no policy discovery without a scoped cycle invitation.
            assert (await client.get(prefix+f"/cycles/{c}/policy",headers=ha)).status_code==403
            assert (await client.get(prefix+"/cycles",headers=ha)).json()["items"]==[]
            expires=(datetime.now(timezone.utc)+timedelta(hours=12)).isoformat()
            async def bind_invite(cid,quotas=2,member_id=ma,headers=h,status=200,expiry=expires):
                return await post(f"/cycles/{cid}/invitations",dict(membership_id=str(member_id),joined="2027-01-10",quotas=quotas,expires_at=expiry),headers,status)
            await bind_invite(c,status=403)
            await owner.execute("UPDATE public.users SET email_verified_at=now() WHERE id=$1",member_a)
            await bind_invite(c,headers=ha,status=403)
            await bind_invite(c,headers=ho,status=403)
            await bind_invite(c,member_id=mb,status=403)
            await bind_invite(c,expiry=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),status=422)
            i1,i2=await asyncio.gather(bind_invite(c),bind_invite(c))
            assert i1==i2
            await bind_invite(c,quotas=3,status=409)
            await bind_invite(c2)
            await owner.execute("UPDATE public.users SET email_verified_at=now() WHERE id=$1",member_b)
            ib=(await bind_invite(c2,member_id=mb))["invitation_id"]
            await post(f"/cycles/{c}/invitations/{ib}/revoke",{},h,403)
            await post(f"/cycles/{c2}/invitations/{ib}/revoke",{},hb,403)
            assert (await post(f"/cycles/{c2}/invitations/{ib}/revoke",{}))["state"]=="REVOKED"
            assert (await post(f"/cycles/{c2}/invitations/{ib}/revoke",{}))["state"]=="REVOKED"
            assert (await client.get(prefix+f"/cycles/{c2}/workspace",headers=hb)).status_code==403
            discovered=(await client.get(prefix+"/cycles",headers=ha)).json()
            assert {x["cycle_id"] for x in discovered["items"]}=={c,c2}
            assert all(x["membership_state"]=="INVITED" for x in discovered["items"])
            pending=(await client.get(prefix+f"/cycles/{c}/workspace",headers=ha)).json()
            assert pending["invitation"]["id"]==i1["invitation_id"] and pending["invitation"]["quotas"]==2
            assert pending["summary"] is None and pending["reserves"] is None and pending["items"]==[]
            assert (await client.get(prefix+f"/cycles/{c}/my-contributions",headers=ha)).status_code==403
            policy=await client.get(prefix+f"/cycles/{c}/policy",headers=ha)
            assert policy.status_code==200 and policy.json()["policy_hash"]==payload["policy_hash"] and policy.json()["quota_cents"]==5000
            assert (await client.get(prefix+f"/cycles/{c}/policy",headers=ho)).status_code==403
            admission=dict(membership_id=str(ma),joined="2027-01-10",quotas=2)
            consent=dict(policy_hash=payload["policy_hash"],joined=admission["joined"],quotas=2,accepted=True)
            await post(f"/cycles/{c}/admissions",admission,h,403)
            await post(f"/cycles/{c}/policy-acceptance",consent,h,403)
            await post(f"/cycles/{c}/policy-acceptance",consent,hb,403)
            await post(f"/cycles/{c}/policy-acceptance",consent,ho,403)
            await post(f"/cycles/{c2}/policy-acceptance",consent,ha,409)
            await post(f"/cycles/{c}/policy-acceptance",{**consent,"quotas":3},ha,409)
            consent_id=(await post(f"/cycles/{c}/policy-acceptance",consent,ha))["consent_id"]
            await post(f"/cycles/{c}/invitations/{i1['invitation_id']}/revoke",{},h,409)
            assert (await post(f"/cycles/{c}/policy-acceptance",consent,ha))["consent_id"]==consent_id
            await post(f"/cycles/{c}/policy-acceptance",{**consent,"quotas":3},ha,409)
            assert (await post(f"/cycles/{c}/admissions",admission))["obligations"]==11
            await post(f"/cycles/{c2}/admissions",admission,h,403)
            await post(f"/cycles/{c2}/policy-acceptance",{**consent,"policy_hash":payload2["policy_hash"]},ha)
            assert (await post(f"/cycles/{c2}/admissions",admission))["obligations"]==11
            await post(f"/cycles/{c}/admissions",{**admission,"membership_id":str(mb)},h,403)
            await post(f"/cycles/{c}/admissions",{**admission,"quotas":3},h,409)
            # Capacity race: 4 existing quotas; two separate 36-quota admissions compete.
            extras=[]
            for _ in range(2):
                ex=await accepted({**cycle,"request_id":str(uuid4())})
                ec=(await post("/cycles",ex))["cycle_id"]
                await bind_invite(ec,quotas=36)
                await post(f"/cycles/{ec}/policy-acceptance",{**consent,"policy_hash":ex["policy_hash"],"quotas":36},ha)
                extras.append(ec)
            await owner.execute("UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1",ent)
            await post(f"/cycles/{extras[0]}/admissions",{**admission,"quotas":36},h,403)
            assert (await post(f"/cycles/{c}/admissions",admission))["obligations"]==11
            blocked_cycle=await accepted({**cycle,"request_id":str(uuid4())})
            await post("/cycles",blocked_cycle,h,403)
            await bind_invite(extras[0],member_id=mb,status=403)
            assert (await post("/cycles",payload))["cycle_id"]==c
            await owner.execute("UPDATE public.saas_license_entitlements SET status='ACTIVE' WHERE id=$1",ent)
            # M42525: a suspended legacy member with no cycle admission still
            # occupies a seat. A second cycle must not count the same member twice.
            base_usage=await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t)
            assert tuple(base_usage)==(2,4)
            from m41400_cycle_identity_ci import exercise_atomic
            await asyncio.to_thread(exercise_atomic,t,UUID(c),h["Authorization"].split()[1],
                ha["Authorization"].split()[1],doc,payload["policy_hash"])
            assert tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t))==(2,4)
            assert tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",other))==(0,0)
            async with pool.acquire() as app_conn:
                try:
                    await app_conn.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t)
                except asyncpg.InsufficientPrivilegeError: pass
                else: raise AssertionError("private capacity helper exposed to app role")
            # Synthetic changes are confined to the existing disposable owner
            # transaction, rolled back before the real API concurrency test.
            tx=owner.transaction()
            await tx.start()
            try:
                await owner.execute("UPDATE public.memberships SET status='SUSPENSA' WHERE id=$1",mb)
                assert tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t))==(2,4)
                limit=await owner.fetchval("SELECT members_limit FROM public.fr_v23_license($1,$2)",t,admin)
                assert 2<=limit<=200
                for _ in range(limit-1):
                    synthetic=await user()
                    await owner.execute("INSERT INTO public.memberships(tenant_id,user_id,role,status) VALUES($1,$2,'TENANT_MEMBER','SUSPENSA')",t,synthetic)
                assert tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t))==(limit+1,4)
                before=await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1",UUID(extras[0]))
                try:
                    async with owner.transaction():
                        await owner.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",
                            h["Authorization"].split()[1],t,UUID(extras[0]),ma,date(2027,1,10),36)
                except asyncpg.CheckViolationError as exc:
                    assert "capacity" in str(exc)
                else: raise AssertionError("suspended seats released without evidence")
                assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1",UUID(extras[0]))==before
                assert await owner.fetchval("SELECT count(*) FROM public.contributions WHERE cycle_id=$1",UUID(extras[0]))==0
                # Existing admission replay preserves obligations, does not claim a new seat.
                assert await owner.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",
                    h["Authorization"].split()[1],t,UUID(c),ma,date(2027,1,10),2)==11
            finally:
                await tx.rollback()
            assert tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t))==(2,4)
            outcomes=await asyncio.gather(*[client.post(prefix+f"/cycles/{ec}/admissions",json={**admission,"quotas":36},headers=h) for ec in extras])
            assert sorted(x.status_code for x in outcomes)==[200,409],[(x.status_code,x.text) for x in outcomes]
            assert await owner.fetchval("SELECT sum(ad.quotas) FROM public.fr_v23_admission ad JOIN public.cycles c ON c.id=ad.cycle_id WHERE c.tenant_id=$1",t)==40
            assert await owner.fetchval("SELECT count(*) FROM public.platform_license_plans WHERE tier='AMPLIADO' AND members_limit=200 AND quotas_limit=400 AND status='BLOCKED_PENDING_CEILING'")==1
            assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_member_consent WHERE cycle_id=$1 AND id=$2",UUID(c),UUID(consent_id))==1
            obligation=await owner.fetchval("SELECT id FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2 ORDER BY due_date LIMIT 1",UUID(c),ma)
            await exercise_r105c317_manual_acl(owner,t,obligation,h["Authorization"].split()[1],ha["Authorization"].split()[1])
            row=dict(request_id=str(uuid4()),contribution_id=str(obligation),cents=6000,method="DINHEIRO",occurred="2027-01-10",reference="CI-"+uuid4().hex,evidence_ref="CI-RECIBO-001")
            # M41660: the same selection and centavo preparation used by Android,
            # fed with actual scoped API readback. No network or secrets in Node.
            root=Path(__file__).resolve().parents[2]
            admin_scope={"userId":str(admin),"tenantId":str(t),"role":"TENANT_ADMIN"}
            async def mobile_form(kind,fields,request_id,scope,headers,options_kind=None):
                workspace=await client.get(prefix+f"/cycles/{c}/workspace",headers=headers)
                assert workspace.status_code==200 and workspace.headers["cache-control"]=="no-store"
                options=None
                if options_kind:
                    response=await client.get(prefix+f"/cycles/{c}/form-options?kind={options_kind}",headers=headers)
                    assert response.status_code==200 and response.headers["cache-control"]=="no-store"
                    options=response.json()
                payload=dict(op="PRODUCT_FORM",scope=scope,cycle=c,workspace=workspace.json(),
                             options=options,kind=kind,fields=fields,id=request_id,accepted=True)
                proc=await asyncio.to_thread(subprocess.run,
                    [str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                    input=json.dumps(payload),text=True,capture_output=True,cwd=root,timeout=30)
                assert proc.returncode==0,"M41660_MOBILE_FORM_REJECTED"
                return json.loads(proc.stdout)
            async def position(reference,headers=h,member=ma,cid=c,status=200):
                response=await client.get(prefix+f"/cycles/{cid}/members/{member}/contribution-position",
                    params={"reference_date":reference},headers=headers)
                assert response.status_code==status and response.headers["cache-control"]=="no-store"
                return response.json()
            empty=await position("2027-01-10")
            assert empty["overdue_cents"]==0 and empty["oldest_overdue"] is None
            january=await position("2027-01-11")
            assert january["overdue_cents"]==10000 and january["overdue_days"]==1
            await position("2027-01-11",hb,status=403)
            await position("2027-01-11",ho,status=403)
            await position("2027-01-11",ha,member=mb,status=403)
            await position("2026-12-09",status=422)
            await position("2027-12-21",status=422)
            march=await position("2027-03-11",ha)
            assert march["overdue_days"]==60 and march["unpaid_competences"]==march["consecutive_competences"]==3
            assert march["days_threshold_reached"] is False and march["competences_threshold_reached"] is True
            assert march["overdue_cents"]==30000 and march["eligibility_decided"] is False
            assert (await position("2027-03-26"))["days_threshold_reached"] is True
            async def capital_days(cutoff,headers=h,member=ma,cid=c,status=200):
                response=await client.get(prefix+f"/cycles/{cid}/members/{member}/capital-days-scenario",
                    params={"cutoff_exclusive":cutoff},headers=headers)
                assert response.status_code==status and response.headers["cache-control"]=="no-store"
                return response.json()
            initial_capital=await capital_days("2027-01-12")
            assert initial_capital["capital_days_cents"]=="0" and initial_capital["current_capital_cents"]==0
            await capital_days("2027-01-12",hb,status=403)
            await capital_days("2027-01-12",ho,status=403)
            await capital_days("2027-01-12",ha,member=mb,status=403)
            await capital_days("2026-12-10",status=422)
            await capital_days("2027-12-22",status=422)
            prepared=await mobile_form("RECEIPT",dict(contribution_id=str(obligation),amount="60,00",
                method=row["method"],occurred=row["occurred"],reference=row["reference"],
                evidence_ref=row["evidence_ref"]),row["request_id"],admin_scope,h)
            assert prepared["path"]=="/manual-receipts" and prepared["body"]==row
            row=prepared["body"]
            await post("/manual-receipts",row,ha,403)
            await post("/manual-receipts",row,ho,403)
            row2={**row,"request_id":str(uuid4()),"reference":"CI-"+uuid4().hex}
            responses=await asyncio.gather(client.post(prefix+"/manual-receipts",json=row,headers=h),client.post(prefix+"/manual-receipts",json=row2,headers=h))
            assert sorted(x.status_code for x in responses)==[200,409],[(x.status_code,x.text) for x in responses]
            winner=next(i for i,x in enumerate(responses) if x.status_code==200)
            selected=(row,row2)[winner];rid=responses[winner].json()["receipt_id"]
            assert (await post("/manual-receipts",selected))["receipt_id"]==rid
            # Different request ID and amount, same external reference: not a new payment.
            duplicate={**selected,"request_id":str(uuid4()),"cents":100}
            await post("/manual-receipts",duplicate,h,409)
            assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_receipts WHERE tenant_id=$1 AND contribution_id=$2",t,obligation)==1
            print("R105C314_DUPLICATE_EXTERNAL_REFERENCE_DENIED=PASS")
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==0
            waiting=await position("2027-01-11")
            assert waiting["overdue_cents"]==10000 and waiting["pending_overdue_cents"]==6000
            pending_capital=await capital_days("2027-01-12",ha)
            assert pending_capital["capital_days_cents"]=="0" and pending_capital["current_pending_cents"]==6000
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==0
            # A real foreign-tenant ledger row, not a nonexistent UUID, must
            # be rejected by the new composite FK even for an owner writer.
            outer=owner.transaction()
            await outer.start()
            try:
                foreign_tx=await owner.fetchval("INSERT INTO public.ledger_transactions(tenant_id,transaction_date,description,reference_id) VALUES($1,now(),'CI cross tenant journal',$2) RETURNING id",other,"CI-M42867-"+uuid4().hex)
                try:
                    async with owner.transaction():
                        await owner.execute("INSERT INTO public.fr_v23_events(receipt_id,tenant_id,request_id,actor,action,occurred,evidence,ledger_id) VALUES($1,$2,$3,$4,'CONFIRM','2027-01-10','CI scope',$5)",UUID(rid),t,uuid4(),admin,foreign_tx)
                except asyncpg.ForeignKeyViolationError as exc:
                    assert exc.constraint_name=="fr_v23_event_ledger_tenant_fk"
                else:
                    raise AssertionError("M42867 cross tenant ledger accepted")
            finally:
                await outer.rollback()
            assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_events WHERE receipt_id=$1",UUID(rid))==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==0
            print("M42867_CROSS_TENANT_JOURNAL_DENIED=PASS")
            review=dict(request_id=str(uuid4()),occurred="2027-01-10",evidence_ref="CI-CONFERENCIA")
            prepared_review=await mobile_form("CONFIRM",dict(receipt_id=rid,occurred=review["occurred"],
                evidence_ref=review["evidence_ref"]),review["request_id"],admin_scope,h,"CONFIRM")
            assert prepared_review["path"]==f"/manual-receipts/{rid}/CONFIRM" and prepared_review["body"]==review
            review=prepared_review["body"]
            assert (await post(f"/manual-receipts/{rid}/CONFIRM",review))["state"]=="CONFIRMED"
            assert (await post(f"/manual-receipts/{rid}/CONFIRM",review))["state"]=="CONFIRMED"
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==60
            partial=await position("2027-01-11",ha)
            assert partial["overdue_cents"]==4000 and partial["pending_overdue_cents"]==0
            day0=await capital_days("2027-01-10",ha)
            assert day0["capital_at_cutoff_cents"]==0 and day0["capital_days_cents"]=="0"
            assert (await capital_days("2027-01-11"))["capital_days_cents"]=="6000"
            days=await capital_days("2027-01-12",ha)
            assert days["capital_at_cutoff_cents"]==6000 and days["capital_days_cents"]=="12000"
            assert days["cutoff_approved"] is False and days["eligibility_decided"] is False
            assert (await capital_days("2027-01-12",cid=c2))["capital_days_cents"]=="0"
            view=dict(op="CAPITAL_DAYS_VIEW",raw=days,scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"},cycle=c,member=str(ma),cutoff="2027-01-12",policyHash=payload["policy_hash"])
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41820_MOBILE_CAPITAL_REJECTED"
            assert json.loads(proc.stdout)["capital_days_cents"]=="12000"
            view=dict(op="POSITION_VIEW",raw=partial,scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"},cycle=c,member=str(ma),reference="2027-01-11",policyHash=payload["policy_hash"])
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41800_MOBILE_POSITION_REJECTED"
            assert json.loads(proc.stdout)["overdue_cents"]==4000
            assert await owner.fetchval("SELECT payment_status FROM public.contributions WHERE id=$1",obligation)=="PARCIAL"
            receipt=await client.get(prefix+f"/manual-receipts/{rid}",headers=ha)
            assert receipt.status_code==200 and receipt.json()["bank_reconciled"] is False
            assert (await client.get(prefix+f"/manual-receipts/{rid}",headers=hb)).status_code==403
            await post(f"/manual-receipts/{rid}/CONTEST",{**review,"request_id":str(uuid4())},hb,403)
            contest_review={**review,"request_id":str(uuid4())}
            assert (await post(f"/manual-receipts/{rid}/CONTEST",contest_review,ha))["state"]=="CONTESTED"
            assert (await capital_days("2027-01-12"))["current_contested_cents"]==6000
            rev={**review,"request_id":str(uuid4()),"occurred":"2027-01-11"}
            assert (await post(f"/manual-receipts/{rid}/REVERSE",rev))["state"]=="REVERSED"
            # M42854: exact confirmation replay returns current REVERSED state.
            # It must never restore payment or create another journal entry.
            replay=await post(f"/manual-receipts/{rid}/CONFIRM",review)
            assert replay["state"]=="REVERSED"
            contest_replay=await post(f"/manual-receipts/{rid}/CONTEST",contest_review,ha)
            assert contest_replay["state"]=="REVERSED"
            assert (await post(f"/manual-receipts/{rid}/REVERSE",rev))["state"]=="REVERSED"
            # The existing Android candidate decoder must preserve SQL's current state.
            # No production transport is connected: the HTTP responses are passed by CI stdin.
            member_scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"}
            for form,scope,raw_ack in ((prepared_review,admin_scope,replay),
                (dict(scope=json.dumps([str(member_a),str(t),"TENANT_MEMBER"],separators=(",",":")),
                      kind="CONTEST",path=f"/manual-receipts/{rid}/CONTEST",body=contest_review),
                 member_scope,contest_replay)):
                view=dict(op="PRODUCT_REVIEW_ACK",prepared=form,scope=scope,raw=raw_ack)
                proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                    input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
                assert proc.returncode==0,"M42925_MOBILE_REPLAY_REJECTED"
                assert json.loads(proc.stdout)=={"state":"REVERSED"}
            print("M42925_ANDROID_HTTP_PG18_REPLAY_CURRENT_STATE=PASS")
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==2
            print("M42854_FINANCIAL_REPLAY_CURRENT_STATE_NO_DUPLICATE_JOURNAL=PASS")
            reversed_capital=await capital_days("2027-01-12")
            assert reversed_capital["capital_at_cutoff_cents"]==0 and reversed_capital["capital_days_cents"]=="6000"
            assert reversed_capital["current_contested_cents"]==0
            assert (await capital_days("2027-01-11"))["capital_at_cutoff_cents"]==6000
            # A paid balance not explained by the manual journal must fail closed.
            await owner.execute("UPDATE public.contributions SET amount_paid=1,payment_status='PARCIAL' WHERE id=$1",obligation)
            await capital_days("2027-01-12",status=409)
            await owner.execute("UPDATE public.contributions SET amount_paid=0,payment_status='PENDENTE' WHERE id=$1",obligation)
            print("M41820_CANONICAL_CAPITAL_DAYS_EXPLICIT_SCENARIO_REVERSAL_SCOPE=PASS")
            assert (await position("2027-01-11"))["overdue_cents"]==10000
            assert (await position("2027-01-11",cid=c2))["overdue_cents"]==10000
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==2
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_entries WHERE tenant_id=$1",t)==4
            assert await owner.fetchval("SELECT balance_cents FROM public.ledger_accounts WHERE tenant_id=$1 AND cycle_id=$2 AND cycle_account_kind='MANUAL_DOCUMENTED'",t,UUID(c))==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_accounts WHERE tenant_id=$1 AND cycle_id IS NULL AND balance_cents<>0",t)==0
            assert await owner.fetchval("SELECT coalesce(sum(CASE WHEN entry_type='DR' THEN amount_cents ELSE -amount_cents END),0) FROM public.ledger_entries WHERE tenant_id=$1",t)==0
            # M41330: two active cycles; another member and tenant cannot read.
            async def get(path,headers=h,status=200):
                res=await client.get(prefix+path,headers=headers)
                assert res.status_code==status,(path,status,res.status_code,res.text)
                return res.json()
            first=f"/cycles/{c}/financial-summary"
            second=f"/cycles/{c2}/financial-summary"
            assert (await get(first))["manual_documented_cents"]==0
            assert (await get(second))["manual_documented_cents"]==0
            await get(first,ha,403)
            await get(first,ho,403)
            await get(f"/cycles/{uuid4()}/financial-summary",h,403)
            mine=f"/cycles/{c}/my-contributions"
            await get(mine,h,403)
            await get(mine,hb,403)
            await get(mine,ho,403)
            assert (await get(mine,ha))["membership_id"]==str(ma)
            obligation2=await owner.fetchval("SELECT id FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2 ORDER BY due_date LIMIT 1",UUID(c2),ma)
            receipt_template = dict(row)

            def new_receipt(ob,cents):
                return {**receipt_template,"request_id":str(uuid4()),"reference":"CI-"+uuid4().hex,"contribution_id":str(ob),"cents":cents}
            rid1=(await post("/manual-receipts",new_receipt(obligation,3000)))["receipt_id"]
            rid2=(await post("/manual-receipts",new_receipt(obligation2,7000)))["receipt_id"]
            assert (await get(first))["manual_pending_cents"]==3000
            assert (await get(second))["manual_pending_cents"]==7000
            assert (await get(mine,ha))["manual_pending_cents"]==3000
            reviews=await asyncio.gather(*[client.post(prefix+f"/manual-receipts/{receipt_id}/CONFIRM",json={**review,"request_id":str(uuid4())},headers=h) for receipt_id in (rid1,rid2)])
            assert all(x.status_code==200 for x in reviews),[(x.status_code,x.text) for x in reviews]
            a1,a2=await get(first),await get(second)
            assert a1["manual_documented_cents"]==a1["member_capital_documented_cents"]==a1["paid_cents"]==3000
            assert a2["manual_documented_cents"]==a2["member_capital_documented_cents"]==a2["paid_cents"]==7000
            assert a1["bank_reconciled"] is False and a2["bank_reconciled"] is False
            own=await get(mine,ha)
            assert own["paid_cents"]==3000 and "manual_documented_cents" not in own
            assert (await get(f"/cycles/{c2}/my-contributions",ha))["paid_cents"]==7000
            tx=await owner.fetchval("SELECT id FROM public.ledger_transactions WHERE tenant_id=$1 AND cycle_id=$2 LIMIT 1",t,UUID(c))
            wrong_account=await owner.fetchval("SELECT id FROM public.ledger_accounts WHERE tenant_id=$1 AND cycle_id=$2 AND cycle_account_kind='MANUAL_DOCUMENTED'",t,UUID(c2))
            try:
                await owner.execute("INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents) VALUES($1,$2,$3,'DR',1)",t,tx,wrong_account)
            except asyncpg.CheckViolationError: pass
            else: raise AssertionError("cross-cycle entry accepted")
            try:
                await owner.execute("UPDATE public.ledger_transactions SET cycle_id=$2 WHERE id=$1",tx,UUID(c2))
            except asyncpg.CheckViolationError: pass
            else: raise AssertionError("cycle reassignment accepted")
            await post(f"/manual-receipts/{rid1}/CONTEST",{**review,"request_id":str(uuid4())},ha)
            assert (await get(first))["contested_receipts"]==1
            assert (await get(second))["contested_receipts"]==0
            await post(f"/manual-receipts/{rid1}/REVERSE",{**rev,"request_id":str(uuid4())})
            assert (await get(first))["manual_documented_cents"]==0
            assert (await get(second))["manual_documented_cents"]==7000
            assert (await get(mine,ha))["paid_cents"]==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_entries e JOIN public.ledger_transactions x ON x.id=e.transaction_id JOIN public.ledger_accounts a ON a.id=e.account_id WHERE e.tenant_id=$1 AND x.cycle_id IS DISTINCT FROM a.cycle_id",t)==0
            assert await owner.fetchval("SELECT count(*) FROM (SELECT x.cycle_id,sum(CASE WHEN e.entry_type='DR' THEN e.amount_cents ELSE -e.amount_cents END) n FROM public.ledger_entries e JOIN public.ledger_transactions x ON x.id=e.transaction_id WHERE e.tenant_id=$1 GROUP BY x.cycle_id HAVING sum(CASE WHEN e.entry_type='DR' THEN e.amount_cents ELSE -e.amount_cents END)<>0) q",t)==0
            # M41350: managerial holds are not bank liquidity or journal postings.
            res1=f"/cycles/{c}/reserves"
            res2=f"/cycles/{c2}/reserves"
            await get(res2,ha,403)
            await get(res2,ho,403)
            hold=dict(request_id=str(uuid4()),action="HOLD",cents=4000,reason="CI reserva gerencial")
            await post(res1,hold,h,409)
            await post(res2,hold,ha,403)
            await post(res2,hold,ho,403)
            base_tx=await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)
            holds=[hold,{**hold,"request_id":str(uuid4())}]
            hold_results=await asyncio.gather(*[client.post(prefix+res2,json=p,headers=h) for p in holds])
            assert sorted(x.status_code for x in hold_results)==[200,409],[(x.status_code,x.text) for x in hold_results]
            winner=next(i for i,x in enumerate(hold_results) if x.status_code==200)
            held=hold_results[winner].json()["event_id"]
            assert (await post(res2,holds[winner]))["event_id"]==held
            await post(res2,{**holds[winner],"cents":1},h,409)
            snap=await get(res2)
            assert snap["documented_cents"]==7000 and snap["reserved_cents"]==4000 and snap["unreserved_documented_cents"]==3000
            assert snap["bank_available_cents"]==0 and snap["payout_authorized"] is False and snap["bank_reconciled"] is False
            assert (await get(res1))["reserved_cents"]==0
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==base_tx
            # Suspension does not erase existing commitments or permit new holds.
            await owner.execute("UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1",ent)
            await post(res2,{**hold,"request_id":str(uuid4()),"cents":1},h,403)
            assert (await post(res2,holds[winner]))["event_id"]==held
            assert (await get(first))["paid_cents"]==0
            assert (await get(f"/cycles/{c2}/my-contributions",ha))["paid_cents"]==7000
            await get(f"/cycles/{c2}/my-contributions",hb,403)
            await post(f"/manual-receipts/{rid2}/CONTEST",{**review,"request_id":str(uuid4())},ha)
            assert (await get(res2))["reserve_deficit_cents"]==4000
            await post(res2,{**hold,"request_id":str(uuid4()),"cents":1},h,403)
            # Compensation remains possible even when it exposes a reservation deficit.
            await post(f"/manual-receipts/{rid2}/REVERSE",{**rev,"request_id":str(uuid4())})
            assert (await get(res2))["documented_cents"]==0 and (await get(res2))["reserve_deficit_cents"]==4000
            release={**hold,"request_id":str(uuid4()),"action":"RELEASE","related_hold":held}
            await post(res1,release,h,403)
            await post(res2,{**release,"cents":3999},h,409)
            opts=lambda cycle,kind:f"/cycles/{cycle}/form-options?kind={kind}"
            before=await get(opts(c2,"RELEASE"))
            assert before["cycle_id"]==c2 and before["kind"]=="RELEASE"
            assert [x["id"] for x in before["items"]]==[held] and before["items"][0]["cents"]==4000
            assert (await get(opts(c,"RELEASE")))["items"]==[]
            await get(opts(c2,"RELEASE"),ha,403)
            await get(opts(c2,"RELEASE"),ho,403)
            await get(opts(c2,"CONTEST"),h,403)
            released=(await post(res2,release))["event_id"]
            assert (await post(res2,release))["event_id"]==released
            await post(res2,{**release,"request_id":str(uuid4())},h,409)
            assert (await get(res2))["reserved_cents"]==0 and (await get(res2))["reserve_deficit_cents"]==0
            assert (await get(opts(c2,"RELEASE")))["items"]==[]
            # Existing obligation can still be documented and corrected in suspension.
            continuation_receipt=(await post("/manual-receipts",new_receipt(obligation,100)))["receipt_id"]
            assert (await post(f"/manual-receipts/{continuation_receipt}/CONFIRM",{**review,"request_id":str(uuid4())}))["state"]=="CONFIRMED"
            assert (await post(f"/manual-receipts/{continuation_receipt}/REVERSE",{**rev,"request_id":str(uuid4())}))["state"]=="REVERSED"
            assert (await get(first))["paid_cents"]==0
            await owner.execute("UPDATE public.saas_license_entitlements SET status='ACTIVE' WHERE id=$1",ent)
            print("M41470_SUSPENSION_NEW_COMMITMENTS_DENIED_CONTINUITY_PRESERVED=PASS")
            # M41810: existing journal only, no payout or profit eligibility.
            ep=f"/cycles/{c}/expenses"
            await get(ep,ha,403)
            await get(ep,ho,403)
            async def closing_basis(cid=c,headers=h,cutoff="2027-01-12",status=200):
                response=await client.get(prefix+f"/cycles/{cid}/closing-basis",params={"cutoff_exclusive":cutoff},headers=headers)
                assert response.status_code==status,(status,response.status_code,response.text)
                assert response.headers["cache-control"]=="no-store"
                return response.json()
            initial_basis=await closing_basis()
            assert initial_basis["current_capital_cents"]==0
            assert initial_basis["eligible_net_profit_cents"] is None
            await closing_basis(headers=ha,status=403)
            await closing_basis(headers=ho,status=403)
            await closing_basis(cid=str(uuid4()),status=403)
            await closing_basis(cutoff="2026-12-10",status=422)
            initial=await get(ep)
            assert initial["pending_cents"]==initial["documented_cents"]==initial["reversed_cents"]==0
            fund=(await post("/manual-receipts",new_receipt(obligation,6000)))["receipt_id"]
            await post(f"/manual-receipts/{fund}/CONFIRM",{**review,"request_id":str(uuid4())})
            reservation={**hold,"request_id":str(uuid4()),"cents":2000}
            hold_id=(await post(res1,reservation))["event_id"]
            exp=dict(request_id=str(uuid4()),action="RECORD",original_id=None,cents=3000,occurred="2027-01-10",reference="CI-EXP-"+uuid4().hex,evidence_ref="CI-DESPESA-RECIBO",accepted=True)
            await post(ep,exp,ha,403)
            await post(ep,exp,ho,403)
            tx_before=await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1 AND cycle_id=$2",t,UUID(c))
            one=(await post(ep,exp))["event_id"]
            assert (await post(ep,exp))["event_id"]==one
            await post(ep,{**exp,"cents":3001},h,409)
            await post(ep,{**exp,"request_id":str(uuid4())},h,409)
            two_exp={**exp,"request_id":str(uuid4()),"reference":"CI-EXP-"+uuid4().hex}
            two=(await post(ep,two_exp))["event_id"]
            assert (await get(ep))["pending_cents"]==6000
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1 AND cycle_id=$2",t,UUID(c))==tx_before
            confirms=[{**x,"request_id":str(uuid4()),"action":"CONFIRM","original_id":eid,"evidence_ref":"CI-DESPESA-CONFERIDA"} for x,eid in ((exp,one),(two_exp,two))]
            await post(f"/cycles/{c2}/expenses",confirms[0],h,403)
            await post(ep,{**confirms[0],"action":"REVERSE","request_id":str(uuid4())},h,409)
            await post(ep,{**confirms[0],"cents":2999},h,409)
            outcomes=await asyncio.gather(*[client.post(prefix+ep,json=x,headers=h) for x in confirms])
            assert sorted(x.status_code for x in outcomes)==[200,409]
            won=next(i for i,x in enumerate(outcomes) if x.status_code==200)
            assert (await post(ep,confirms[won]))==outcomes[won].json()
            snapshot=await get(ep)
            assert snapshot["pending_cents"]==3000 and snapshot["documented_cents"]==3000 and snapshot["profit_eligible"] is False
            assert (await get(res1))["unreserved_documented_cents"]==1000
            assert (await get(first))["member_capital_documented_cents"]==6000
            assert (await capital_days("2027-01-12"))["capital_days_cents"]=="21100"
            assert (await capital_days("2027-01-12"))["current_capital_cents"]==6000
            assert (await get(first))["manual_documented_cents"]==3000
            basis=await closing_basis()
            assert basis["current_capital_cents"]==6000 and basis["capital_at_cutoff_cents"]==6000 and basis["capital_days_cents"]=="21100"
            assert basis["current_documented_cash_cents"]==3000 and basis["current_documented_expense_cents"]==3000 and basis["pending_expense_cents"]==3000
            assert basis["reserved_cents"]==2000 and basis["reserve_deficit_cents"]==0
            assert basis["admin_bps"]==1300 and basis["member_bps"]==8700
            assert all(basis[k] is None for k in ("realized_revenue_cents","recognized_loss_cents","eligible_net_profit_cents","admin_distribution_cents","member_distribution_cents"))
            assert all(basis[k] is False for k in ("cutoff_approved","eligibility_decided","bank_reconciled","payout_authorized","production_authorized"))
            assert (await closing_basis(cid=c2))["current_capital_cents"]==0
            assert (await closing_basis(cutoff="2027-01-10"))["capital_days_cents"]=="0"
            assert (await closing_basis(cutoff="2027-01-10"))["journal_at_or_after_cutoff"]==basis["journal_transactions"]
            # CI-only adversarial test: tamper with a cached balance inside rollback.
            probe=owner.transaction()
            await probe.start()
            try:
                await owner.execute("UPDATE public.ledger_accounts SET balance_cents=balance_cents+1 WHERE tenant_id=$1 AND cycle_id=$2 AND cycle_account_kind='MANUAL_DOCUMENTED'",t,UUID(c))
                try:
                    await owner.fetchval("SELECT public.fr_v23_closing_basis($1,$2,$3,$4)",h["Authorization"].split(" ",1)[1],t,UUID(c),date(2027,1,12))
                except asyncpg.CheckViolationError: pass
                else: raise AssertionError("closing accepted divergent journal")
            finally:
                await probe.rollback()
            assert (await closing_basis())==basis
            view=dict(op="CLOSING_BASIS_VIEW",raw=basis,scope=admin_scope,cycle=c,cutoff="2027-01-12",policyHash=payload["policy_hash"])
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41830_MOBILE_CLOSING_BASIS_REJECTED"
            assert json.loads(proc.stdout)["eligible_net_profit_cents"] is None
            assert (await get(f"/cycles/{c2}/expenses"))["documented_cents"]==0
            view=dict(op="EXPENSE_VIEW",raw=snapshot,scope=admin_scope,cycle=c)
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41810_MOBILE_EXPENSE_REJECTED"
            assert json.loads(proc.stdout)["documented_cents"]==3000
            # A later contest may exceed cash left after the expense: expose deficit.
            await post(f"/manual-receipts/{fund}/CONTEST",{**review,"request_id":str(uuid4())},ha)
            deficit=await get(res1)
            assert deficit["contested_cents"]==6000 and deficit["documented_cents"]==3000
            assert deficit["unreserved_documented_cents"]==0 and deficit["reserve_deficit_cents"]==5000
            blocked_basis=await closing_basis()
            assert blocked_basis["contested_receipt_cents"]==6000 and blocked_basis["reserve_deficit_cents"]==5000
            assert blocked_basis["eligible_net_profit_cents"] is None
            await owner.execute("UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1",ent)
            await post(ep,{**exp,"request_id":str(uuid4()),"reference":"CI-EXP-"+uuid4().hex},h,403)
            reverse={**confirms[won],"request_id":str(uuid4()),"action":"REVERSE","occurred":"2027-01-11","evidence_ref":"CI-DESPESA-ESTORNO"}
            reversal=(await post(ep,reverse))["event_id"]
            assert (await post(ep,reverse))["event_id"]==reversal
            await post(ep,{**reverse,"request_id":str(uuid4())},h,409)
            assert (await get(ep))["documented_cents"]==0 and (await get(ep))["reversed_cents"]==3000
            assert (await get(res1))["unreserved_documented_cents"]==0
            assert (await get(res1))["reserve_deficit_cents"]==2000
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1 AND cycle_id=$2",t,UUID(c))==tx_before+2
            assert await owner.fetchval("SELECT count(*) FROM (SELECT transaction_id FROM public.ledger_entries WHERE tenant_id=$1 GROUP BY transaction_id HAVING sum(CASE WHEN entry_type='DR' THEN amount_cents ELSE -amount_cents END)<>0) q",t)==0
            async with pool.acquire() as db:
                try: await db.fetchval("SELECT count(*) FROM public.fr_v23_expense_events")
                except asyncpg.InsufficientPrivilegeError: pass
                else: raise AssertionError("direct expense metadata access")
            await post(res1,{**reservation,"request_id":str(uuid4()),"action":"RELEASE","related_hold":hold_id})
            await post(f"/manual-receipts/{fund}/REVERSE",{**rev,"request_id":str(uuid4())})
            await owner.execute("UPDATE public.saas_license_entitlements SET status='ACTIVE' WHERE id=$1",ent)
            assert (await get(first))["paid_cents"]==0
            final_basis=await closing_basis()
            assert final_basis["current_capital_cents"]==final_basis["current_documented_cash_cents"]==final_basis["current_documented_expense_cents"]==0
            assert final_basis["reversed_expense_cents"]==3000 and final_basis["pending_expense_cents"]==3000
            assert final_basis["eligible_net_profit_cents"] is None
            print("M41830_CLOSING_BASIS_CAPITAL_EXPENSE_RESERVES_NO_DISTRIBUTION=PASS")
            print("M41810_EXPENSE_PENDING_CONFIRM_RACE_LEDGER_REVERSAL=PASS")
            # Synthetic canonical intent only: no provider call, no settlement.
            async def pix(ob,tenant_id=t,payer=member_a):
                return await owner.fetchval("INSERT INTO public.pix_payment_intents(tenant_id,contribution_id,payer_user_id,amount_cents,idempotency_key,pix_copy_paste,expires_at) VALUES($1,$2,$3,1000,$4,'CI_NOT_A_PIX_CODE',now()+interval '10 minutes') RETURNING id",tenant_id,ob,payer,uuid4().hex)
            async def rejected(operation):
                try: await operation
                except asyncpg.CheckViolationError: pass
                else: raise AssertionError("unsafe canonical intent accepted")
            await rejected(pix(obligation))
            await rejected(pix(obligation2,other))
            await rejected(pix(obligation2,t,member_b))
            recon_path=f"/cycles/{c2}/members/{ma}/reconciliation-position"
            initial_recon=await get(recon_path,ha)
            assert initial_recon["status"]=="DOCUMENTARY_ONLY" and initial_recon["active_pix_count"]==0
            assert initial_recon["provider_verified_cents"] is None and initial_recon["independent_statement_cents"] is None
            await get(recon_path,hb,403)
            await get(recon_path,ho,403)
            intent=await pix(obligation2)
            active_recon=await get(recon_path,ha)
            assert active_recon["status"]=="REVIEW_REQUIRED" and active_recon["active_pix_count"]==1 and active_recon["active_pix_cents"]==1000
            assert active_recon["manual_documented_cents"]==0 and active_recon["unpaid_cents"]==initial_recon["unpaid_cents"]
            assert not active_recon["manual_fallback_authorized"] and not active_recon["payment_marked_paid"]
            assert (await get(f"/cycles/{c}/members/{ma}/reconciliation-position",ha))["active_pix_count"]==0
            await rejected(pix(obligation2))
            await post("/manual-receipts",new_receipt(obligation2,1000),h,409)
            await rejected(owner.execute("UPDATE public.pix_payment_intents SET status='LIQUIDADO_CONFIRMADO' WHERE id=$1",intent))
            await rejected(owner.execute("DELETE FROM public.pix_payment_intents WHERE id=$1",intent))
            await owner.execute("UPDATE public.pix_payment_intents SET status='EXPIRADO' WHERE id=$1",intent)
            expired_recon=await get(recon_path)
            assert expired_recon["active_pix_count"]==0 and expired_recon["terminal_pix_attempts"]==1
            assert expired_recon["status"]=="REVIEW_REQUIRED" and not expired_recon["manual_fallback_authorized"]
            await rejected(owner.execute("UPDATE public.pix_payment_intents SET status='PENDENTE' WHERE id=$1",intent))
            # M41920: terminal labels do not prove cancellation, and no second attempt.
            await post("/manual-receipts",new_receipt(obligation2,1000),h,409)
            await rejected(pix(obligation2))
            await rejected(owner.execute("UPDATE public.pix_payment_intents SET status='REJEITADO' WHERE id=$1",intent))
            await rejected(owner.execute("UPDATE public.pix_payment_intents SET reconciliation_proof='client assertion' WHERE id=$1",intent))
            await rejected(owner.execute("UPDATE public.pix_payment_intents SET reconciled_at=now() WHERE id=$1",intent))
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation2)==0
            # Manual operation remains valid for a DISTINCT obligation without PSP history.
            manual_ob=await owner.fetchval("SELECT id FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2 AND id<>$3 ORDER BY due_date LIMIT 1",UUID(c2),ma,obligation2)
            new=(await post("/manual-receipts",new_receipt(manual_ob,1000)))["receipt_id"]
            await rejected(pix(manual_ob))
            pending_options=await get(opts(c2,"CONFIRM"))
            assert [x["id"] for x in pending_options["items"]]==[new]
            assert pending_options["items"][0]["related_id"]==str(manual_ob)
            assert (await get(opts(c,"CONFIRM")))["items"]==[]
            await get(opts(c2,"CONFIRM"),ha,403)
            await post(f"/manual-receipts/{new}/CONFIRM",{**review,"request_id":str(uuid4())})
            assert (await get(opts(c2,"CONFIRM")))["items"]==[]
            assert [x["id"] for x in (await get(opts(c2,"CONTEST"),ha))["items"]]==[new]
            assert [x["id"] for x in (await get(opts(c2,"REVERSE")))["items"]]==[new]
            await get(opts(c2,"CONTEST"),hb,403)
            await get(opts(c2,"CONTEST"),ho,403)
            await rejected(pix(obligation2))
            reconc=await get(recon_path,ha)
            assert reconc["manual_documented_cents"]==1000 and reconc["terminal_pix_attempts"]==1
            assert reconc["historical_manual_overlap_count"]==0 and reconc["pix_obligation_count"]==1
            assert reconc["active_pix_cents"]==0 and reconc["unpaid_cents"]==reconc["obligation_cents"]-1000
            assert not reconc["bank_reconciled"] and not reconc["ledger_written"] and reconc["provider_verified_cents"] is None
            view=dict(op="RECON_VIEW",raw=reconc,scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"},cycle=c2,member=str(ma),policyHash=reconc["policy_hash"])
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41910_MOBILE_RECON_REJECTED"
            assert json.loads(proc.stdout)["historical_manual_overlap_count"]==0
            print("M41920_EXPIRED_PSP_NO_RETRY_NO_MANUAL_FALLBACK_NO_FAKE_PROOF=PASS")
            print("M41910_CANONICAL_PIX_MANUAL_RECONCILIATION_NO_SETTLEMENT=PASS")
            # M41840: existing lifecycle queue, no membership or ledger change.
            xp=f"/cycles/{c2}/members/{ma}/exit-request"
            initial_exit=await get(xp,ha)
            assert initial_exit["status"]=="NOT_REQUESTED" and initial_exit["capital_documented_cents"]==1000
            assert initial_exit["pending_pix_cases"]==1
            assert initial_exit["restitution_due_cents"] is None and initial_exit["legitimate_deduction_cents"] is None
            await get(xp,hb,403)
            await get(xp,ho,403)
            exit_payload=dict(request_id=str(uuid4()),policy_hash=initial_exit["policy_hash"],accepted=True)
            await post(xp,exit_payload,h,403)
            await post(xp,exit_payload,hb,403)
            await post(xp,{**exit_payload,"policy_hash":"0"*64},ha,422)
            tx_before_exit=await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)
            await owner.execute("UPDATE public.saas_license_entitlements SET status='SUSPENDED' WHERE id=$1",ent)
            exits=await asyncio.gather(*[client.post(prefix+xp,json=exit_payload,headers=ha) for _ in range(2)])
            assert all(x.status_code==200 for x in exits)
            assert exits[0].json()==exits[1].json()
            request_id=exits[0].json()["request_id"]
            await post(xp,{**exit_payload,"request_id":str(uuid4())},ha,409)
            assert await owner.fetchval("SELECT count(*) FROM public.member_lifecycle_requests WHERE tenant_id=$1 AND cycle_id=$2 AND membership_id=$3 AND request_kind='VOLUNTARY_EXIT'",t,UUID(c2),ma)==1
            result=await get(xp,ha)
            assert result["request_id"]==request_id and result["status"]=="PENDING_REVIEW" and result["rights_preserved"] is True
            assert result["capital_documented_cents"]==1000 and result["unpaid_scheduled_cents"]==result["scheduled_obligation_cents"]-1000
            assert (await get(xp))["request_id"]==request_id
            assert (await get(f"/cycles/{c}/members/{ma}/exit-request",ha))["status"]=="NOT_REQUESTED"
            assert await owner.fetchval("SELECT status FROM public.memberships WHERE id=$1",ma)=="ATIVA"
            assert await owner.fetchval("SELECT count(*) FROM public.ledger_transactions WHERE tenant_id=$1",t)==tx_before_exit
            assert result["member_profit_cents"] is None and result["restitution_due_cents"] is None and not result["financial_effect_applied"]
            view=dict(op="EXIT_VIEW",raw=result,scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"},cycle=c2,member=str(ma),policyHash=result["policy_hash"])
            proc=await asyncio.to_thread(subprocess.run,[str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
            assert proc.returncode==0,"M41840_MOBILE_EXIT_REJECTED"
            assert json.loads(proc.stdout)["request_id"]==request_id
            await owner.execute("UPDATE public.saas_license_entitlements SET status='ACTIVE' WHERE id=$1",ent)
            print("M41840_EXISTING_EXIT_QUEUE_OWN_SCOPE_RACE_NO_FINANCIAL_EFFECT=PASS")
            # Race on another contribution: only one channel can claim it.
            ob3=await owner.fetchval("SELECT id FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2 AND id NOT IN ($3,$4) ORDER BY due_date LIMIT 1",UUID(c2),ma,obligation2,manual_ob)
            async def pix_attempt():
                try: await pix(ob3)
                except asyncpg.CheckViolationError: return 409
                return 200
            async def manual_attempt():
                return (await client.post(prefix+"/manual-receipts",json=new_receipt(ob3,1000),headers=h)).status_code
            assert sorted(await asyncio.gather(pix_attempt(),manual_attempt()))==[200,409]
            assert await owner.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",ob3)==0
            # M41360 real API readback for mobile: no unrelated cycle or member data.
            directory=await get("/cycles")
            assert directory["tenant_id"]==str(t) and directory["role"]=="TENANT_ADMIN" and directory["user_id"]==str(admin)
            assert {x["cycle_id"] for x in directory["items"]}=={c,c2,*extras}
            own_dir=await get("/cycles",ha)
            assert own_dir["role"]=="TENANT_MEMBER" and all(x["membership_state"] in ("ADMITTED","CONSENTED") for x in own_dir["items"])
            assert (await get("/cycles",hb))["items"]==[]
            await get("/cycles",ho,403)
            admin_workspace=await get(f"/cycles/{c2}/workspace")
            assert admin_workspace["policy"]["quota_cents"]==5000
            assert admin_workspace["reserves"]["bank_available_cents"]==0
            assert admin_workspace["summary"]["paid_cents"]==1000
            assert len(admin_workspace["items"])==11
            own_workspace=await get(f"/cycles/{c2}/workspace",ha)
            assert own_workspace["membership_id"]==str(ma) and own_workspace["reserves"] is None
            assert "manual_documented_cents" not in own_workspace["summary"]
            assert all(x["membership_id"]==str(ma) for x in own_workspace["items"])
            assert (await get(f"/cycles/{c2}/workspace?offset=10",ha))["items"][0]["due_date"]=="2027-11-10"
            await get(f"/cycles/{c2}/workspace",hb,403)
            await get(f"/cycles/{c2}/workspace",ho,403)
            await get(f"/cycles/{uuid4()}/workspace",h,403)
            pending_cycle=extras[1] if (await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1",UUID(extras[0]))) else extras[0]
            docs=await get("/form-options")
            assert docs["kind"]=="DOCUMENT" and docs["cycle_id"] is None and docs["items"]
            assert all(len(x["document_hash"])==64 for x in docs["items"])
            await get("/form-options",ha,403)
            await get("/form-options",ho,403)
            assert (await get(opts(c2,"ADMIT")))["items"]==[]
            pending_options=await get(opts(pending_cycle,"ADMIT"))
            assert any(x["id"]==str(ma) and x["quotas"]>0 for x in pending_options["items"])
            await get(opts(pending_cycle,"ADMIT"),ha,403)
            assert (await get(opts(pending_cycle,"ADMIT")+"&offset=50"))["items"]==[]
            pending_workspace=await get(f"/cycles/{pending_cycle}/workspace",ha)
            assert pending_workspace["summary"] is None and pending_workspace["items"]==[] and pending_workspace["reserves"] is None
            async with pool.acquire() as conn:
                try: await conn.fetchval("SELECT count(*) FROM public.fr_v23_reservation_events")
                except asyncpg.InsufficientPrivilegeError: pass
                else: raise AssertionError("direct reserve access")
                try: await conn.fetchval("SELECT count(*) FROM public.fr_v23_receipts")
                except asyncpg.InsufficientPrivilegeError: pass
                else: raise AssertionError("direct table access")
                try: await conn.fetchval("SELECT count(*) FROM public.fr_v23_member_consent")
                except asyncpg.InsufficientPrivilegeError: pass
                else: raise AssertionError("direct consent table access")
            # C175: prepare one independent, fully consented CI admission before
            # the read-cut snapshot. Its new obligations will be rolled back.
            c175_admin,c175_person=await user(),await user()
            c175_tenant=await tenant(c175_admin)
            c175_member=await member(c175_tenant,c175_person)
            c175_admin_headers=await token(c175_tenant,c175_admin,"TENANT_ADMIN")
            c175_member_headers=await token(c175_tenant,c175_person,"TENANT_MEMBER")
            await seed_license(c175_tenant,c175_admin,"MONTHLY",8990)
            await owner.execute("UPDATE public.users SET email_verified_at=now() WHERE id=$1",c175_person)
            for actor in (c175_admin,c175_person):
                await owner.execute("INSERT INTO public.contract_acceptances(document_id,document_kind,user_id,tenant_id,evidence_hash,evidence_method) VALUES($1,'TENANT_MEMBERSHIP',$2,$3,$4,'CI_VERIFIED_IDENTITY')",doc,actor,c175_tenant,"b"*64)
            c175_prefix=f"{settings.API_V1_STR}/tenants/{c175_tenant}/v23"
            c175_form={**cycle,"request_id":str(uuid4())}
            c175_preview=await client.post(c175_prefix+"/policies/preview",json=c175_form,headers=c175_admin_headers)
            assert c175_preview.status_code==200,c175_preview.status_code
            c175_hash=c175_preview.json()["policy_hash"]
            c175_open=await client.post(c175_prefix+"/cycles",json={**c175_form,"policy_hash":c175_hash,"accepted":True},headers=c175_admin_headers)
            assert c175_open.status_code==200,c175_open.status_code
            c175_cycle=UUID(c175_open.json()["cycle_id"])
            c175_invite=await client.post(c175_prefix+f"/cycles/{c175_cycle}/invitations",json={**admission,"membership_id":str(c175_member),"expires_at":(datetime.now(timezone.utc)+timedelta(hours=12)).isoformat()},headers=c175_admin_headers)
            assert c175_invite.status_code==200,c175_invite.status_code
            c175_consent=await client.post(c175_prefix+f"/cycles/{c175_cycle}/policy-acceptance",json={**consent,"policy_hash":c175_hash},headers=c175_member_headers)
            assert c175_consent.status_code==200,c175_consent.status_code
            # M42915: actual application login + original HTTP routes with exactly
            # the fourteen EXECUTE signatures installed by M42913. The private
            # owner's broader fixture ACL is unchanged here; M42909 independently
            # verifies the column-level private boundary. No original DB access.
            import runpy
            read_contract=runpy.run_path(str(root/"backend/scripts/frfinance_m42908_cycle_read_ci.py"))
            read_signatures=list(read_contract["FULL_ENTRY"])
            expected_read_oids=set(await owner.fetchval(
                "SELECT array_agg(to_regprocedure('public.'||s)::oid) FROM unnest($1::text[]) AS u(s)",
                read_signatures))
            assert len(expected_read_oids)==14 and None not in expected_read_oids
            catalog_sql="""SELECT p.oid,format('%I.%I(%s)',n.nspname,p.proname,oidvectortypes(p.proargtypes)) AS sig,
                has_function_privilege('frcaixinha_pg18_app',p.oid,'EXECUTE') AS allowed,
                ARRAY(SELECT format('%s:%s:%s:%s',a.grantor,a.grantee,a.privilege_type,a.is_grantable)
                    FROM aclexplode(CASE WHEN p.proacl IS NULL THEN acldefault('f',p.proowner) WHEN cardinality(p.proacl)>0 THEN p.proacl END) a
                    ORDER BY a.grantor,a.grantee,a.privilege_type,a.is_grantable) AS acl,
                EXISTS(SELECT 1 FROM aclexplode(CASE WHEN p.proacl IS NULL THEN acldefault('f',p.proowner) WHEN cardinality(p.proacl)>0 THEN p.proacl END) a
                    WHERE a.grantee='frcaixinha_pg18_app'::regrole AND a.grantor=p.proowner
                      AND a.privilege_type='EXECUTE' AND NOT a.is_grantable) AS direct
                FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname='public' AND left(p.proname,7)='fr_v23_' ORDER BY p.oid"""
            before_acl=await owner.fetch(catalog_sql)
            assert len(before_acl)==49
            enabled_oids={f["oid"] for f in before_acl if f["allowed"]}
            assert len(enabled_oids)==25 and expected_read_oids<=enabled_oids
            removed=[f for f in before_acl if f["allowed"] and f["oid"] not in expected_read_oids]
            assert len(removed)==11 and all(f["direct"] for f in removed)
            sigs=",".join(f["sig"] for f in removed)
            # Committed only in the preflighted, disposable CI service, so the
            # existing asyncpg login (not SET ROLE) sees the ACL transition.
            await owner.execute("REVOKE EXECUTE ON FUNCTION "+sigs+" FROM frcaixinha_pg18_app")
            # Seed the exact R105C97 app-role ACL in this disposable fixture.
            # The candidate artifact itself performs every REVOKE.
            await owner.execute("""
                GRANT SELECT ON public.contract_acceptances,public.contract_documents,
                 public.contributions,public.member_lifecycle_requests TO frcaixinha_app_role;
                GRANT SELECT,INSERT,UPDATE,DELETE ON public.cycles,public.loans,
                 public.memberships,public.tenants TO frcaixinha_app_role;
                GRANT SELECT,INSERT ON public.ledger_accounts,public.ledger_entries,
                 public.ledger_transactions TO frcaixinha_app_role;
                GRANT SELECT(id,full_name) ON public.users TO frcaixinha_app_role;
            """)
            affected=(
                "contract_acceptances","contract_documents","contributions","cycles",
                "ledger_accounts","ledger_entries","ledger_transactions","loans",
                "member_lifecycle_requests","memberships","tenants","users",
            )
            async def acl_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    SELECT c.relname::text AS rel,NULL::text AS col,c.relacl IS NULL AS acl_is_null,pg_catalog.cardinality(c.relacl) AS acl_cardinality,CASE WHEN c.relacl IS NULL THEN NULL WHEN pg_catalog.cardinality(c.relacl)=0 THEN '{}'::text ELSE (SELECT pg_catalog.string_agg(pg_catalog.format('%s:%s:%s:%s',x.grantee,x.grantor,x.privilege_type,x.is_grantable),',' ORDER BY x.grantee,x.grantor,x.privilege_type,x.is_grantable) FROM pg_catalog.aclexplode(c.relacl) x) END AS raw_acl,x.grantee,x.grantor,x.privilege_type,x.is_grantable
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    LEFT JOIN LATERAL pg_catalog.aclexplode(
                      CASE WHEN c.relacl IS NULL THEN pg_catalog.acldefault('r',c.relowner) WHEN pg_catalog.cardinality(c.relacl)>0 THEN c.relacl END) x ON true
                    WHERE n.nspname='public' AND c.relname=ANY($1::text[])
                    UNION ALL
                    SELECT c.relname::text,a.attname::text,a.attacl IS NULL AS acl_is_null,pg_catalog.cardinality(a.attacl) AS acl_cardinality,CASE WHEN a.attacl IS NULL THEN NULL WHEN pg_catalog.cardinality(a.attacl)=0 THEN '{}'::text ELSE (SELECT pg_catalog.string_agg(pg_catalog.format('%s:%s:%s:%s',x.grantee,x.grantor,x.privilege_type,x.is_grantable),',' ORDER BY x.grantee,x.grantor,x.privilege_type,x.is_grantable) FROM pg_catalog.aclexplode(a.attacl) x) END AS raw_acl,x.grantee,x.grantor,x.privilege_type,x.is_grantable
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
                    LEFT JOIN LATERAL pg_catalog.aclexplode(
                      CASE WHEN pg_catalog.cardinality(a.attacl)>0 THEN a.attacl END) x ON true
                    WHERE n.nspname='public' AND c.relname=ANY($1::text[])
                      AND a.attnum>0 AND NOT a.attisdropped
                    ORDER BY 1,2,6,7,8,9
                """,affected))
            async def data_counts():
                result=[]
                for table in affected:
                    count=await owner.fetchval('SELECT count(*) FROM public."'+table+'"')
                    result.append((table,count))
                return tuple(result)
            async def security_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("SELECT c.relname::text,pg_catalog.pg_get_userbyid(c.relowner),c.relrowsecurity,c.relforcerowsecurity FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY($1::text[]) ORDER BY 1",affected))
            async def effective_acl_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    WITH roles AS (SELECT oid,rolname FROM pg_catalog.pg_roles WHERE rolname=ANY(ARRAY['frcaixinha_pg18_app','frcaixinha_app_role','frcaixinha_pg18_v23_owner_ci']))
                    SELECT c.relname::text,'TABLE'::text,r.rolname::text,p.privilege,pg_catalog.has_table_privilege(r.oid,c.oid,p.privilege)
                    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    CROSS JOIN roles r CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER')) p(privilege)
                    WHERE n.nspname='public' AND c.relname=ANY($1::text[])
                    UNION ALL
                    SELECT c.relname::text,a.attname::text,r.rolname::text,p.privilege,pg_catalog.has_column_privilege(r.oid,c.oid,a.attnum,p.privilege)
                    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
                    CROSS JOIN roles r CROSS JOIN (VALUES ('SELECT'),('INSERT'),('UPDATE'),('REFERENCES')) p(privilege)
                    WHERE n.nspname='public' AND c.relname=ANY($1::text[])
                    ORDER BY 1,2,3,4
                """,affected))
            def acl_delta(expected, observed):
                def grouped(receipt):
                    groups={}
                    for row in receipt:
                        groups.setdefault((row[0],row[1]),[]).append(row)
                    return groups
                left,right=grouped(expected),grouped(observed)
                result=[]
                for key in sorted(set(left)|set(right), key=lambda value: (value[0], value[1] is not None, value[1] or "")):
                    a,b=left.get(key,[]),right.get(key,[])
                    semantic=lambda rows: sorted(((r[2],r[3],r[5],r[6],r[7],r[8]) for r in rows), key=repr)
                    raw=lambda rows: sorted({r[4] for r in rows},key=repr)
                    if semantic(a)!=semantic(b): result.append((key,"PRIVILEGE_OR_STATE_DRIFT"))
                    elif raw(a)!=raw(b): result.append((key,"RAW_REPRESENTATION_ONLY"))
                return result
            acl_shape = await owner.fetchrow(
                "SELECT "
                "(SELECT count(*) FROM pg_catalog.aclexplode("
                "CASE WHEN pg_catalog.cardinality(NULL::pg_catalog.aclitem[])>0 "
                "THEN NULL::pg_catalog.aclitem[] END)) AS null_n, "
                "(SELECT count(*) FROM pg_catalog.aclexplode("
                "CASE WHEN pg_catalog.cardinality(ARRAY[]::pg_catalog.aclitem[])>0 "
                "THEN ARRAY[]::pg_catalog.aclitem[] END)) AS empty_n"
            )
            assert acl_shape["null_n"] == 0 and acl_shape["empty_n"] == 0
            await owner.execute("CREATE TEMP TABLE r105c111_acl_probe(id integer)")
            await owner.execute("GRANT SELECT ON pg_temp.r105c111_acl_probe TO frcaixinha_pg18_app WITH GRANT OPTION")
            acl_grant = await owner.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_class c "
                "CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) x "
                "WHERE c.relname=$1 AND x.grantee=$2::pg_catalog.regrole "
                "AND x.grantor=current_user::pg_catalog.regrole "
                "AND x.privilege_type=$3 AND x.is_grantable)",
                "r105c111_acl_probe", "frcaixinha_pg18_app", "SELECT"
            )
            assert acl_grant is True
            await owner.execute("DROP TABLE pg_temp.r105c111_acl_probe")
            print("R105C111_ACL_NULL_EMPTY_POPULATED_GRANTOR_GRANTEE_OPTION=PASS")
            # R105C173 owns the first quota SELECT grant; clear any prior
            # fixture grant so the candidate receives its declared exact prestate.
            await owner.execute("REVOKE SELECT ON TABLE public.quotas FROM frcaixinha_pg18_v23_owner_ci")
            # Model the exact R105C173 predecessor quota ACL inside this disposable
            # PG18 fixture. The production candidate rejects every other ACL.
            await owner.execute("REVOKE ALL PRIVILEGES ON TABLE public.quotas FROM frcaixinha_app_role")
            await owner.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.quotas TO frcaixinha_app_role")
            quota_prestate = await owner.fetch("""
                SELECT x.privilege_type,x.grantor::regrole::text,x.grantee::regrole::text,x.is_grantable
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) x
                WHERE n.nspname=$1 AND c.relname=$2 AND x.grantee=$3::regrole
                ORDER BY x.privilege_type
            """, "public", "quotas", "frcaixinha_app_role")
            assert len(quota_prestate)==4 and all(row[3] is False for row in quota_prestate)
            original_acl = await acl_receipt()
            async def quota_acl_receipt():
                rows = await owner.fetch("""
                    SELECT 'TABLE'::text AS scope,NULL::text AS column_name,
                           x.grantee,x.grantor,x.privilege_type,x.is_grantable
                    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    LEFT JOIN LATERAL pg_catalog.aclexplode(c.relacl) x ON true
                    WHERE n.nspname='public' AND c.relname='quotas'
                    UNION ALL
                    SELECT 'COLUMN'::text,a.attname::text,x.grantee,x.grantor,x.privilege_type,x.is_grantable
                    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
                    LEFT JOIN LATERAL pg_catalog.aclexplode(a.attacl) x ON true
                    WHERE n.nspname='public' AND c.relname='quotas'
                    ORDER BY 1,2,3,4,5,6
                """)
                return tuple(tuple(row.values()) for row in rows)
            original_quota_acl = await quota_acl_receipt()
            original_security=await security_receipt()
            original_effective_acl=await effective_acl_receipt()
            original_counts=await data_counts()
            candidate=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                       "r105c100_revoke_legacy_app_read_acl.sql").read_text()
            reverse=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                     "r105c102_restore_legacy_app_read_acl.sql").read_text()
            dashboard_candidate=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                     "r105c173_tenant_dashboard_v23.sql").read_text()
            dashboard_reverse=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                     "r105c173_tenant_dashboard_v23_rollback.sql").read_text()
            quota_candidate=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                     "r105c174_quota_directory_v23.sql").read_text()
            quota_reverse=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/
                     "r105c174_quota_directory_v23_rollback.sql").read_text()
            dashboard_candidate_applied=False
            quota_candidate_applied=False
            admission_candidate_applied=False
            admission_was_applied=False
            admission_fixture_stripped=False
            admission_prestate=None
            admission_functions="public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer),public.fr_v23_capacity_usage(uuid)"
            async def admission_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    SELECT 'function' AS kind,p.oid::text AS id,p.proowner::text AS owner,
                           (SELECT string_agg(x::text,',' ORDER BY x::text) FROM unnest(p.proacl) x) AS acl,
                           pg_get_functiondef(p.oid) AS definition
                    FROM pg_proc p WHERE p.oid IN (
                      'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)'::regprocedure,
                      'public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)'::regprocedure,
                      'public.fr_v23_capacity_usage(uuid)'::regprocedure)
                    UNION ALL
                    SELECT 'relation',c.oid::text,c.relowner::text,
                           (SELECT string_agg(x::text,',' ORDER BY x::text) FROM unnest(c.relacl) x),
                           c.relrowsecurity::text||':'||c.relforcerowsecurity::text
                    FROM pg_class c WHERE c.oid IN ('public.quotas'::regclass,
                        'public.fr_v23_admission'::regclass,'public.contributions'::regclass)
                    UNION ALL
                    SELECT 'policy',p.polrelid::text||':'||p.polname,NULL,NULL,
                           p.polcmd::text||':'||p.polpermissive::text||':'||p.polroles::text||':'||
                           coalesce(pg_get_expr(p.polqual,p.polrelid),'')||':'||
                           coalesce(pg_get_expr(p.polwithcheck,p.polrelid),'')
                    FROM pg_policy p WHERE p.polrelid IN ('public.quotas'::regclass,
                        'public.fr_v23_admission'::regclass,'public.contributions'::regclass)
                    ORDER BY 1,2
                """))
            admission_candidate=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/"r105c175_member_admission_capacity_v23.sql").read_text()
            admission_reverse=(Path(__file__).resolve().parents[1]/"migrations"/"candidates"/"r105c175_member_admission_capacity_v23_rollback.sql").read_text()
            await owner.execute("RESET frfinance.m41320_ci")
            try:
                await owner.execute(candidate)
            except asyncpg.PostgresError:
                await owner.execute("ROLLBACK")
            else:
                raise AssertionError("R105C102_IDENTITY_PREFLIGHT_ACCEPTED")
            assert await acl_receipt()==original_acl
            await owner.execute("SET frfinance.m41320_ci='DISPOSABLE_ONLY'")
            await owner.execute("GRANT TRUNCATE ON public.contributions TO frcaixinha_app_role")
            try:
                await owner.execute(candidate)
            except asyncpg.PostgresError:
                await owner.execute("ROLLBACK")
            else:
                raise AssertionError("R105C102_ACL_DRIFT_ACCEPTED")
            await owner.execute("REVOKE TRUNCATE ON public.contributions FROM frcaixinha_app_role")
            assert await acl_receipt()==original_acl
            async with pool.acquire() as db:
                assert await db.fetchval(
                    "SELECT pg_catalog.has_table_privilege(current_user,"
                    "'public.contributions','SELECT')") is True
            await owner.execute(candidate)
            await owner.execute(dashboard_candidate)
            dashboard_candidate_applied=True
            assert await owner.fetchval("SELECT has_table_privilege('frcaixinha_pg18_app','public.quotas','SELECT')") is True
            for privilege in ("INSERT","UPDATE","DELETE","TRUNCATE","REFERENCES","TRIGGER"):
                assert await owner.fetchval(
                    "SELECT NOT has_table_privilege('frcaixinha_pg18_app','public.quotas',$1)",
                    privilege) is True
            # R105C205: reproduce the operational column ACL gap
            # inside the existing disposable PostgreSQL 18 service.
            assert await owner.fetchval(
                "SELECT current_database()='frcaixinha_ci' "
                "AND current_user='postgres' "
                "AND session_user='postgres' "
                "AND current_setting('frfinance.m41320_ci',true)"
                "='DISPOSABLE_ONLY'"
            ) is True
            contract_acl_columns=(
                ("contract_acceptances","document_kind"),
                ("contract_documents","version_label"),
                ("contract_documents","source_reference"),
            )
            contract_acl_role="frcaixinha_pg18_v23_owner_ci"
            async def contract_acl_receipt():
                rows=await owner.fetch("""
                    SELECT c.relname,c.relacl::text,a.attname,
                           a.attacl::text
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    JOIN pg_attribute a ON a.attrelid=c.oid
                    WHERE n.nspname='public'
                      AND c.relname IN (
                        'contract_acceptances','contract_documents')
                      AND a.attnum>0 AND NOT a.attisdropped
                    ORDER BY c.relname,a.attnum
                """)
                return tuple(tuple(row.values()) for row in rows)
            contract_acl_original=await contract_acl_receipt()
            await owner.execute("BEGIN")
            try:
                for table in ("contract_acceptances","contract_documents"):
                    await owner.execute(
                        f"REVOKE SELECT ON public.{table} "
                        f"FROM {contract_acl_role}"
                    )
                for table,column in contract_acl_columns:
                    await owner.execute(
                        f"REVOKE SELECT ({column}) ON public.{table} "
                        f"FROM {contract_acl_role}"
                    )
                    assert await owner.fetchval(
                        "SELECT NOT has_column_privilege($1,"
                        "$2,$3,'SELECT')",
                        contract_acl_role,"public."+table,column
                    ) is True
                contract_acl_prestate=await contract_acl_receipt()
                for table,column in contract_acl_columns:
                    await owner.execute(
                        f"GRANT SELECT ({column}) ON public.{table} "
                        f"TO {contract_acl_role}"
                    )
                    assert await owner.fetchval(
                        "SELECT has_column_privilege($1,"
                        "$2,$3,'SELECT')",
                        contract_acl_role,"public."+table,column
                    ) is True
                    assert await owner.fetchval(
                        "SELECT NOT has_table_privilege($1,"
                        "$2,'SELECT')",
                        contract_acl_role,"public."+table
                    ) is True
                for table,column in contract_acl_columns:
                    await owner.execute(
                        f"REVOKE SELECT ({column}) ON public.{table} "
                        f"FROM {contract_acl_role}"
                    )
                    assert await owner.fetchval(
                        "SELECT NOT has_column_privilege($1,"
                        "$2,$3,'SELECT')",
                        contract_acl_role,"public."+table,column
                    ) is True
                assert await contract_acl_receipt()==contract_acl_prestate
            finally:
                await owner.execute("ROLLBACK")
            assert await contract_acl_receipt()==contract_acl_original
            print("R105C205_CONTRACT_COLUMN_ACL_PRIMITIVES=PASS")
            await owner.execute(quota_candidate)
            quota_candidate_applied=True

            # R105C208: isolated SQL compilation and custody test.
            # The entire experiment is rolled back before other V2.3 tests.
            assert await owner.fetchval(
                "SELECT current_database()"
            ) == "frcaixinha_ci"
            assert await owner.fetchval(
                "SELECT session_user"
            ) == "postgres"
            assert await owner.fetchval(
                "SELECT current_user"
            ) == "postgres"
            assert await owner.fetchval(
                "SELECT current_setting('frfinance.m41320_ci',true)"
            ) == "DISPOSABLE_ONLY"

            c208_sig = (
                "public.fr_v23_member_obligations"
                "(text,uuid,integer,uuid,uuid)"
            )
            c208_path = (
                Path(__file__).resolve().parents[1]
                / "migrations" / "candidates"
                / "r105c208_member_obligations_ci_only.sql"
            )
            c208_sql = c208_path.read_text()

            assert await owner.fetchval(
                "SELECT to_regprocedure($1)::text", c208_sig
            ) is None

            # Remove only the explicit outer transaction delimiters.
            # Preserve the identity guard and all function statements.
            assert c208_sql.count("BEGIN;") == 1
            assert c208_sql.count("COMMIT;") == 1
            c208_sql = c208_sql.replace("BEGIN;", "", 1)
            c208_sql = c208_sql.replace("COMMIT;", "", 1)

            await owner.execute("BEGIN")
            try:
                await owner.execute(c208_sql)

                c208_meta = await owner.fetchrow(
                    """
                    SELECT p.prosecdef AS definer,
                           pg_get_userbyid(p.proowner) AS owner_name,
                           p.proconfig AS config,
                           p.prosrc AS source,
                           pg_get_functiondef(p.oid) AS definition,
                           has_function_privilege(
                               'frcaixinha_pg18_app',
                               p.oid,'EXECUTE'
                           ) AS app_execute
                    FROM pg_proc p
                    WHERE p.oid=to_regprocedure($1)
                    """,
                    c208_sig,
                )

                assert c208_meta is not None
                assert c208_meta["definer"] is True
                assert c208_meta["owner_name"] == (
                    "frcaixinha_pg18_v23_owner_ci"
                )
                assert c208_meta["config"] == [
                    "search_path=pg_catalog, pg_temp"
                ]
                assert c208_meta["app_execute"] is False

                import hashlib as c208_hashlib

                print(
                    "R105C208_PROSRC_SHA256=" +
                    c208_hashlib.sha256(
                        c208_meta["source"].encode()
                    ).hexdigest()
                )
                print(
                    "R105C208_DEFINITION_SHA256=" +
                    c208_hashlib.sha256(
                        c208_meta["definition"].encode()
                    ).hexdigest()
                )

                # Verify required columns against the real PG18 schema.
                c208_columns = {
                    "cycles": (
                        "id", "tenant_id", "year", "start_date", "end_date",
                    ),
                    "memberships": (
                        "id", "tenant_id", "user_id",
                        "role", "status",
                    ),
                    "contributions": (
                        "id", "tenant_id", "cycle_id",
                        "membership_id", "competence",
                        "due_date", "amount_due",
                        "amount_paid", "payment_status",
                    ),
                    "loans": (
                        "id", "tenant_id", "cycle_id",
                        "borrower_membership_id",
                        "status", "disbursed_at",
                    ),
                    "loan_installments": (
                        "id", "tenant_id", "loan_id",
                        "installment_number", "due_date",
                        "principal_due", "interest_due",
                        "total_due", "paid_principal",
                        "paid_interest", "paid_mora",
                        "paid_fine", "status",
                    ),
                }

                for table, required in c208_columns.items():
                    observed = await owner.fetch(
                        """
                        SELECT a.attname
                        FROM pg_attribute a
                        WHERE a.attrelid=to_regclass($1)
                        AND a.attnum>0
                        AND NOT a.attisdropped
                        """,
                        "public." + table,
                    )
                    assert set(required) <= {
                        row["attname"] for row in observed
                    }, ("R105C208_SCHEMA_MISMATCH", table)

                    custody = await owner.fetchrow(
                        """
                        SELECT relrowsecurity,relforcerowsecurity
                        FROM pg_class
                        WHERE oid=to_regclass($1)
                        """,
                        "public." + table,
                    )
                    assert custody["relrowsecurity"] is True
                    assert custody["relforcerowsecurity"] is True

                print("R105C208_SCHEMA_AND_CUSTODY=PASS")

                # R105C211: exercise the candidate using the existing
                # synthetic identities, without publishing operational ACL.
                c211_role = "frcaixinha_pg18_v23_owner_ci"
                c211_app = "frcaixinha_pg18_app"

                assert await owner.fetchval(
                    "SELECT current_database()"
                ) == "frcaixinha_ci"

                for table, columns in c208_columns.items():
                    for column in columns:
                        if not await owner.fetchval(
                            "SELECT has_column_privilege($1,$2,$3,'SELECT')",
                            c211_role, "public."+table, column
                        ):
                            await owner.execute(
                                f"GRANT SELECT ({column}) ON "
                                f"public.{table} TO {c211_role}"
                            )

                # The new relation requires an explicit CI-only
                # owner read policy. All changes are rolled back.
                await owner.execute(
                    "CREATE POLICY r105c211_ci_owner_read "
                    "ON public.loan_installments FOR SELECT "
                    "TO frcaixinha_pg18_v23_owner_ci USING (true)"
                )

                await owner.execute(
                    f"GRANT EXECUTE ON FUNCTION {c208_sig} "
                    f"TO {c211_app}"
                )

                assert await owner.fetchval(
                    "SELECT has_function_privilege($1,$2,'EXECUTE')",
                    c211_app, c208_sig
                )

                assert not await owner.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM pg_proc p, "
                    "LATERAL aclexplode(coalesce(p.proacl,"
                    "acldefault('f',p.proowner))) a "
                    "WHERE p.oid=to_regprocedure($1) "
                    "AND a.grantee=0 AND a.privilege_type='EXECUTE')",
                    c208_sig
                )

                # Validate actual SQL execution and authorization
                # under the restricted effective role.
                await owner.execute("SET LOCAL ROLE "+c211_app)

                assert await owner.fetchval(
                    "SELECT current_user"
                ) == c211_app

                c211_statement = (
                    "SELECT public.fr_v23_member_obligations"
                    "($1,$2,$3,$4,$5)::text"
                )

                async def c211_call(headers, tenant_id, year,
                                    cycle_id=None, membership_id=None):
                    raw = headers["Authorization"].split(" ",1)[1]
                    return json.loads(await owner.fetchval(
                        c211_statement, raw, tenant_id, year,
                        cycle_id, membership_id
                    ))

                # A nonexistent year must not fabricate a cycle
                # or financial information.
                missing = await c211_call(ha,t,2099)
                assert missing == {"error":"CYCLE_NOT_FOUND"}

                # Each negative call uses a savepoint so a denied
                # statement cannot abort the surrounding experiment.
                async def c211_denied(label, headers, tenant_id,
                                      membership_id=None):
                    await owner.execute("SAVEPOINT c211_negative")
                    try:
                        await c211_call(
                            headers,tenant_id,2099,
                            membership_id=membership_id
                        )
                    except asyncpg.PostgresError as exc:
                        assert exc.sqlstate == "42501", (
                            label, exc.sqlstate
                        )
                    else:
                        raise AssertionError(label+"_ACCEPTED")
                    finally:
                        await owner.execute(
                            "ROLLBACK TO SAVEPOINT c211_negative"
                        )
                        await owner.execute(
                            "RELEASE SAVEPOINT c211_negative"
                        )
                    print(label+"=PASS")

                await c211_denied(
                    "R105C211_MEMBER_OTHER_MEMBERSHIP",ha,t,mb
                )
                await c211_denied(
                    "R105C211_CROSS_TENANT",ho,t,ma
                )
                await c211_denied(
                    "R105C211_ADMIN_WITHOUT_MEMBER",h,t
                )
                await c211_denied(
                    "R105C211_INVALID_TOKEN",
                    {"Authorization":"Bearer "+"0"*64},t
                )


                # Existing admitted member: cycle begins in 2026,
                # while the registered obligations mature in 2027.
                member_result = await c211_call(
                    ha,t,2026,UUID(c)
                )
                admin_result = await c211_call(
                    h,t,2026,UUID(c),ma
                )

                assert member_result["source"] == "POSTGRESQL_RLS"
                assert member_result["tenant_id"] == str(t)
                assert member_result["membership_id"] == str(ma)
                assert member_result["cycle_id"] == c
                assert member_result["role"] == "TENANT_MEMBER"
                assert admin_result["role"] == "TENANT_ADMIN"

                for field in (
                    "contributions","loans","installments"
                ):
                    assert member_result[field] == admin_result[field]

                assert len(member_result["contributions"]) == 11

                for contribution_row in member_result["contributions"]:
                    assert contribution_row["tenant_id"] == str(t)
                    assert contribution_row["cycle_id"] == c
                    assert contribution_row["membership_id"] == str(ma)

                assert any(
                    row["due_date"].startswith("2027-")
                    for row in member_result["contributions"]
                )

                ambiguous = await c211_call(ha,t,2026)
                assert ambiguous == {"error":"AMBIGUOUS_CYCLE"}

                await owner.execute("SAVEPOINT c211_unadmitted")
                try:
                    await c211_call(hb,t,2026,UUID(c))
                except asyncpg.PostgresError as exc:
                    assert exc.sqlstate == "42501"
                else:
                    raise AssertionError(
                        "R105C211_UNADMITTED_MEMBER_ACCEPTED"
                    )
                finally:
                    await owner.execute(
                        "ROLLBACK TO SAVEPOINT c211_unadmitted"
                    )
                    await owner.execute(
                        "RELEASE SAVEPOINT c211_unadmitted"
                    )

                print("R105C211_CROSS_YEAR_OBLIGATIONS=PASS")
                print("R105C211_ADMIN_MEMBER_PARITY=PASS")
                print("R105C211_UNADMITTED_MEMBER=DENIED")

                await owner.execute("RESET ROLE")
                print("R105C211_AUTHORIZATION_SQL=PASS")

                # R105C216: validate the actual PG18 projection
                # with the same adapter and financial algorithm
                # used by the new FastAPI routes.
                from app.v23_member_obligations_read import (
                    decode_projection as c216_decode,
                )
                from app.routers.member_obligations import (
                    _build_report as c216_report,
                )
                from app.dependencies import (
                    AuthenticatedSession as C216Session,
                )

                c216_reports = []

                for c216_payload, c216_member in (
                    (member_result, None),
                    (admin_result, ma),
                ):
                    c216_user = UUID(c216_payload["user_id"])
                    c216_role = c216_payload["role"]

                    c216_cycle, c216_membership, c216_start, c216_end, c216_contrib, c216_loans, c216_installments = c216_decode(
                        json.dumps(c216_payload),
                        tenant=t,
                        user=c216_user,
                        role=c216_role,
                        year=2026,
                        selected_cycle=UUID(c),
                        selected_member=c216_member,
                    )

                    c216_session = C216Session(
                        str(c216_user),
                        c216_role,
                        str(t),
                        "synthetic@example.invalid",
                        "CI USER",
                        False,
                    )

                    c216_result = c216_report(
                        t, c216_cycle, c216_membership,
                        2026, date(2027, 2, 1),
                        c216_session, c216_contrib,
                        c216_loans, c216_installments,
                        c216_start, c216_end,
                    )

                    assert c216_result.membership_id == str(ma)
                    assert c216_result.contribution_count == 11
                    assert c216_result.bank_reconciled is False
                    assert c216_result.payout_authorized is False
                    assert c216_result.closing_authorized is False
                    assert c216_result.profit_eligible is None

                    if c216_role == "TENANT_MEMBER":
                        from app.v23_member_obligations_read import project_registered_receivable
                        c431_row = c216_contrib[0]
                        c431_position = project_registered_receivable(
                            (c216_cycle, c216_membership, c216_start, c216_end,
                             c216_contrib, c216_loans, c216_installments),
                            tenant=t, year=2026, as_of=date(2027, 2, 1),
                            session=c216_session, kind="CONTRIBUTION",
                            obligation_id=c431_row["id"],
                        )
                        assert c431_position["membership_id"] == str(ma)
                        assert c431_position["base_due_cents"] == int(c431_row["amount_due"] * 100)
                        assert c431_position["base_open_cents"] == int(
                            (c431_row["amount_due"] - c431_row["amount_paid"]) * 100
                        )
                        assert c431_position["pix_payable"] is False
                        assert c431_position["bank_reconciled"] is False
                        print("R105C431_PG18_REGISTERED_POSITION=PASS")

                    c216_reports.append(
                        c216_result.model_dump(
                            exclude={"scope"}
                        )
                    )

                assert c216_reports[0] == c216_reports[1]

                print("R105C216_REAL_SQL_ADAPTER=PASS")
                print("R105C216_FINANCIAL_REPORT_PARITY=PASS")



            finally:
                await owner.execute("ROLLBACK")

            assert await owner.fetchval(
                "SELECT to_regprocedure($1)::text", c208_sig
            ) is None

            print("R105C208_TRANSACTION_ROLLBACK=PASS")
            assert await data_counts()==original_counts
            # C231 uses the second synthetic tenant, which has exactly one
            # 2026-start cycle. The primary tenant intentionally has two
            # same-year cycles to prove ambiguity handling in earlier tests.
            c231_member_id = await member(other, member_a)
            await owner.execute(
                "INSERT INTO public.contract_acceptances(document_id,document_kind,user_id,tenant_id,evidence_hash,evidence_method) "
                "VALUES($1,'TENANT_MEMBERSHIP',$2,$3,$4,'CI_VERIFIED_IDENTITY')",
                doc, other_admin, other, "c"*64)
            c231_cycle_input = {**cycle, "request_id": str(uuid4())}
            c231_raw_token = ho["Authorization"].split(" ", 1)[1]
            c231_policy_hash = await owner.fetchval(
                "SELECT public.fr_v23_preview($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)",
                c231_raw_token, other, UUID(c231_cycle_input["request_id"]),
                date.fromisoformat(c231_cycle_input["start"]),
                date.fromisoformat(c231_cycle_input["first_due"]),
                date.fromisoformat(c231_cycle_input["last_due"]),
                date.fromisoformat(c231_cycle_input["closing"]),
                c231_cycle_input["quota_cents"], c231_cycle_input["admin_bps"],
                c231_cycle_input["late_days"], c231_cycle_input["late_competences"],
                c231_cycle_input["mode"], UUID(c231_cycle_input["document_id"]))
            c231_cycle_id = await owner.fetchval(
                "SELECT public.fr_v23_cycle($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)",
                c231_raw_token, other, UUID(c231_cycle_input["request_id"]),
                date.fromisoformat(c231_cycle_input["start"]),
                date.fromisoformat(c231_cycle_input["first_due"]),
                date.fromisoformat(c231_cycle_input["last_due"]),
                date.fromisoformat(c231_cycle_input["closing"]),
                c231_cycle_input["quota_cents"], c231_cycle_input["admin_bps"],
                c231_cycle_input["late_days"], c231_cycle_input["late_competences"],
                c231_cycle_input["mode"], UUID(c231_cycle_input["document_id"]), c231_policy_hash)
            c231_raw_token = ho["Authorization"].split(" ", 1)[1]
            assert await owner.fetchval("SELECT public.fr_v23_actor($1,$2,true)", c231_raw_token, other) == other_admin, "R105C231_SYNTHETIC_ADMIN_SESSION"
            assert await owner.fetchval("SELECT EXISTS(SELECT 1 FROM public.contract_documents d JOIN public.contract_acceptances a ON a.document_id=d.id WHERE d.id=$1 AND d.document_kind=$4 AND d.published_at IS NOT NULL AND a.user_id=$2 AND a.tenant_id=$3 AND a.accepted_at>=d.published_at)", doc, other_admin, other, "TENANT_MEMBERSHIP"), "R105C231_SYNTHETIC_ADMIN_ACCEPTANCE"
            await owner.fetchval("""
                INSERT INTO public.contributions
                SELECT (pg_catalog.jsonb_populate_record(
                    NULL::public.contributions,
                    pg_catalog.to_jsonb(src) || pg_catalog.jsonb_build_object(
                        'id',pg_catalog.gen_random_uuid(),
                        'tenant_id',$1::uuid,'cycle_id',$2::uuid,'membership_id',$3::uuid
                    )
                )).*
                FROM public.contributions src
                WHERE src.tenant_id=$4 AND src.cycle_id=$5
                ORDER BY src.competence,src.id LIMIT 1
                RETURNING id
            """, other, c231_cycle_id, c231_member_id, t, UUID(c))
            c231_member_headers = await token(other, member_a, "TENANT_MEMBER")
            c231_due = await owner.fetchval(
                "SELECT coalesce(sum((amount_due*100)::bigint),0) FROM public.contributions WHERE tenant_id=$1 AND cycle_id=$2 AND membership_id=$3",
                other, c231_cycle_id, c231_member_id)
            c231_paid = await owner.fetchval(
                "SELECT coalesce(sum((amount_paid*100)::bigint),0) FROM public.contributions WHERE tenant_id=$1 AND cycle_id=$2 AND membership_id=$3",
                other, c231_cycle_id, c231_member_id)
            original_counts=await data_counts()
            c231_path = Path(__file__).resolve().parents[1] / "migrations" / "candidates" / "r105c231_authenticated_previews_operational.sql"
            c231_reverse_path = Path(__file__).resolve().parents[1] / "migrations" / "candidates" / "r105c231_authenticated_previews_operational_rollback.sql"
            c231_sql = c231_path.read_text()
            c231_reverse = c231_reverse_path.read_text()
            c231_applied = False
            # R105C100/R105C102 do not include policies. The successor
            # R105C138 establishes the V2.3 definer's policy read and removes
            # the app's direct read after legacy consumers are cut over. Model
            # those exact policy-table prerequisites in this disposable test,
            # then restore the predecessor ACL and policy catalog exactly.
            async def c231_policy_acl_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    SELECT c.relacl::text AS relation_acl,a.attname::text AS column_name,
                           a.attacl::text AS column_acl
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
                      AND a.attnum>0 AND NOT a.attisdropped
                    WHERE n.nspname='public' AND c.relname='policies'
                    ORDER BY a.attnum NULLS FIRST
                """))
            async def c231_policy_policy_receipt():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    SELECT p.polname::text,p.polcmd::text,p.polpermissive,p.polroles::text,
                           coalesce(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true'),
                           coalesce(pg_catalog.pg_get_expr(p.polwithcheck,p.polrelid),'')
                    FROM pg_catalog.pg_policy p
                    WHERE p.polrelid='public.policies'::regclass
                    ORDER BY p.polname
                """))
            async def c231_policy_target_acl():
                return tuple(tuple(row.values()) for row in await owner.fetch("""
                    SELECT grantee_role.rolname::text AS grantee,
                           a.privilege_type::text AS privilege,
                           a.is_grantable
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                    CROSS JOIN LATERAL pg_catalog.aclexplode(
                      CASE WHEN c.relacl IS NULL
                           THEN pg_catalog.acldefault('r',c.relowner)
                           ELSE c.relacl END) a
                    JOIN pg_catalog.pg_roles grantee_role ON grantee_role.oid=a.grantee
                    WHERE n.nspname='public' AND c.relname='policies'
                      AND grantee_role.rolname IN ('frcaixinha_app_role','frcaixinha_pg18_app')
                    ORDER BY grantee_role.rolname,a.privilege_type
                """))
            c231_policy_acl_before = await c231_policy_acl_receipt()
            c231_policy_policies_before = await c231_policy_policy_receipt()
            c231_policy_target_acl_before = await c231_policy_target_acl()
            c231_policy_owner_select = await owner.fetchval(
                "SELECT has_table_privilege('frcaixinha_pg18_v23_owner_ci','public.policies','SELECT')"
            )
            c231_policy_owner_policy = await owner.fetchval("""
                SELECT EXISTS(
                    SELECT 1 FROM pg_catalog.pg_policy p
                    WHERE p.polrelid='public.policies'::regclass
                      AND p.polcmd IN ('r','*') AND p.polpermissive
                      AND 'frcaixinha_pg18_v23_owner_ci'::regrole=ANY(p.polroles)
                      AND coalesce(pg_catalog.pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)')
                )
            """)
            c231_policy_app_cutover_added = False
            c231_policy_owner_select_added = False
            c231_policy_owner_policy_added = False
            async def c231_restore_policy_prestate():
                nonlocal c231_policy_app_cutover_added,c231_policy_owner_select_added,c231_policy_owner_policy_added
                if c231_policy_owner_policy_added:
                    await owner.execute("DROP POLICY fr_v23_owner_read_policies ON public.policies")
                    c231_policy_owner_policy_added = False
                if c231_policy_owner_select_added:
                    await owner.execute("REVOKE SELECT ON public.policies FROM frcaixinha_pg18_v23_owner_ci")
                    c231_policy_owner_select_added = False
                if c231_policy_app_cutover_added:
                    allowed_grantees = {"frcaixinha_app_role", "frcaixinha_pg18_app"}
                    allowed_privileges = {"SELECT", "INSERT", "UPDATE", "DELETE"}
                    for grantee, privilege, is_grantable in c231_policy_target_acl_before:
                        assert grantee in allowed_grantees and privilege in allowed_privileges
                        grant_option = " WITH GRANT OPTION" if is_grantable else ""
                        await owner.execute(
                            f"GRANT {privilege} ON public.policies TO {grantee}{grant_option}"
                        )
                    c231_policy_app_cutover_added = False
                assert await c231_policy_acl_receipt() == c231_policy_acl_before, "R105C231_POLICY_ACL_RESTORE_DRIFT"
                assert await c231_policy_policy_receipt() == c231_policy_policies_before, "R105C231_POLICY_POLICY_RESTORE_DRIFT"
            try:
                # Model the already-defined R105C138 policies cutover in this
                # disposable predecessor: remove all four legacy app grants,
                # while retaining the exact direct ACL receipt for rollback.
                await owner.execute(
                    "REVOKE SELECT,INSERT,UPDATE,DELETE ON public.policies "
                    "FROM frcaixinha_app_role,frcaixinha_pg18_app"
                )
                c231_policy_app_cutover_added = True
                if not c231_policy_owner_select:
                    await owner.execute("GRANT SELECT ON public.policies TO frcaixinha_pg18_v23_owner_ci")
                    c231_policy_owner_select_added = True
                if not c231_policy_owner_policy:
                    await owner.execute(
                        "CREATE POLICY fr_v23_owner_read_policies ON public.policies "
                        "FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true)"
                    )
                    c231_policy_owner_policy_added = True
                assert await owner.fetchval(
                    "SELECT NOT has_table_privilege('frcaixinha_pg18_app','public.policies','SELECT') "
                    "AND NOT has_any_column_privilege('frcaixinha_pg18_app','public.policies','SELECT') "
                    "AND has_table_privilege('frcaixinha_pg18_v23_owner_ci','public.policies','SELECT')"
                ) is True, "R105C231_POLICIES_APP_OWNER_ACL_PRESTATE"
                print("R105C231_POLICIES_OWNER_SELECT_POLICY_PRESTATE=PASS")
                await owner.execute(c231_sql)
                c231_applied = True
            except BaseException:
                await owner.execute("ROLLBACK")
                await c231_restore_policy_prestate()
                raise
            try:
                import hashlib as c231_hashlib
                for c231_signature in (
                    "public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)",
                    "public.fr_v23_financial_integrity_preview(text,uuid,integer)",
                ):
                    c231_definition = await owner.fetchval(
                        "SELECT pg_catalog.pg_get_functiondef($1::regprocedure)", c231_signature)
                    print("R105C231_DEFINITION_SHA256="+c231_signature+"="+
                          c231_hashlib.sha256(c231_definition.encode("utf-8")).hexdigest())
                c231_api_prefix = f"{settings.API_V1_STR}/tenants/{other}/cycles/2026"
                member_preview = await client.get(c231_api_prefix + "/member-risk/me?as_of=2027-12-15", headers=c231_member_headers)
                assert member_preview.status_code == 200, ("R105C231_MEMBER_HTTP", member_preview.status_code, member_preview.text)
                member_body = member_preview.json()
                assert member_body["membership_id"] == str(c231_member_id)
                assert member_body["bank_reconciled"] is False
                assert member_body["registered_due_cents"] == c231_due
                assert member_body["registered_paid_cents"] == c231_paid
                integrity_preview = await client.get(c231_api_prefix + "/financial-integrity/preview", headers=ho)
                assert integrity_preview.status_code == 200, ("R105C231_INTEGRITY_HTTP", integrity_preview.status_code, integrity_preview.text)
                integrity_body = integrity_preview.json()
                assert integrity_body["year"] == 2026 and integrity_body["bank_reconciled"] is False
                assert integrity_body["registered_due_cents"] >= integrity_body["registered_paid_cents"]
                expected_tenant_due = await owner.fetchval("SELECT coalesce(sum((amount_due*100)::bigint),0) FROM public.contributions WHERE tenant_id=$1 AND cycle_id=$2", other, c231_cycle_id)
                expected_tenant_paid = await owner.fetchval("SELECT coalesce(sum((amount_paid*100)::bigint),0) FROM public.contributions WHERE tenant_id=$1 AND cycle_id=$2", other, c231_cycle_id)
                assert integrity_body["registered_due_cents"] == expected_tenant_due
                assert integrity_body["registered_paid_cents"] == expected_tenant_paid
                assert await owner.fetchval("SELECT NOT has_table_privilege('frcaixinha_pg18_app','public.contributions','SELECT') AND NOT has_table_privilege('frcaixinha_pg18_app','public.policies','SELECT')") is True
                assert await owner.fetchval("SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE oid=ANY(ARRAY['public.sessions'::regclass,'public.tenants'::regclass,'public.cycles'::regclass,'public.memberships'::regclass,'public.contributions'::regclass,'public.policies'::regclass,'public.ledger_accounts'::regclass,'public.ledger_transactions'::regclass,'public.ledger_entries'::regclass])") is True
                # R105C244: actual PG18 candidate with temporary, exact
                # owner-read preparation inside one disposable transaction.
                # Rollback also removes the synthetic loans and ACL modelling.
                from app.v23_loan_directory_read import REQUIRED_COLUMNS as c244_columns, decode_loan_directory as c244_decode
                from app.routers.loans import _format_loan_response as c244_format
                c244_dir = Path(__file__).resolve().parents[1] / "migrations" / "candidates"
                c244_forward = (c244_dir / "r105c244_loan_directory_operational.sql").read_text()
                c244_reverse = (c244_dir / "r105c244_loan_directory_operational_rollback.sql").read_text()
                c244_sig = "public.fr_v23_loan_directory(text,uuid)"
                await owner.execute("BEGIN")
                try:
                    for table, columns in c244_columns.items():
                        await owner.execute(f"REVOKE ALL ON public.{table} FROM frcaixinha_app_role,frcaixinha_pg18_app")
                        for column in sorted(columns):
                            await owner.execute(f"REVOKE SELECT ({column}) ON public.{table} FROM frcaixinha_app_role,frcaixinha_pg18_app")
                            if not await owner.fetchval("SELECT has_column_privilege('frcaixinha_pg18_v23_owner_ci',$1,$2,'SELECT')", "public."+table,column):
                                await owner.execute(f"GRANT SELECT ({column}) ON public.{table} TO frcaixinha_pg18_v23_owner_ci")
                        if not await owner.fetchval("""
                            SELECT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=to_regclass($1)
                              AND p.polcmd IN ('r','*') AND p.polpermissive
                              AND 'frcaixinha_pg18_v23_owner_ci'::regrole=ANY(p.polroles)
                              AND coalesce(pg_get_expr(p.polqual,p.polrelid),'true') IN ('true','(true)'))
                        ""","public."+table):
                            await owner.execute(f"CREATE POLICY r105c244_ci_owner_read ON public.{table} FOR SELECT TO frcaixinha_pg18_v23_owner_ci USING (true)")
                    await owner.execute(c244_forward.replace("BEGIN;", "", 1).replace("COMMIT;", "", 1))
                    policy_id = await owner.fetchval("SELECT id FROM public.policies WHERE tenant_id=$1 AND cycle_id=$2 ORDER BY version DESC LIMIT 1",other,c231_cycle_id)
                    if policy_id is None:
                        policy_id = await owner.fetchval("INSERT INTO public.policies(tenant_id,cycle_id,contribution_per_quota) VALUES($1,$2,150.00) RETURNING id",other,c231_cycle_id)
                    c244_loan_id = await owner.fetchval("""
                        INSERT INTO public.loans(tenant_id,cycle_id,borrower_membership_id,policy_id,
                        principal,monthly_rate,term_months,monthly_payment,last_payment,total_interest,status)
                        VALUES($1,$2,$3,$4,100.00,0.20,1,120.00,120.00,20.00,'SOLICITADO') RETURNING id
                    """,other,c231_cycle_id,c231_member_id,policy_id)
                    await owner.execute("SET LOCAL ROLE frcaixinha_pg18_app")
                    c244_statement = "SELECT public.fr_v23_loan_directory($1,$2)::text"
                    member_raw = await owner.fetchval(c244_statement,c231_member_headers["Authorization"].split()[1],other)
                    admin_raw = await owner.fetchval(c244_statement,ho["Authorization"].split()[1],other)
                    for raw, uid, role in ((member_raw,member_a,"TENANT_MEMBER"),(admin_raw,other_admin,"TENANT_ADMIN")):
                        pairs = c244_decode(raw,tenant=other,user=uid,role=role)
                        assert len(pairs)==1 and pairs[0][0]["id"]==c244_loan_id
                        assert str(c244_format(*pairs[0],date(2027,1,1)).principal)=="100.00"
                    for token_value, requested_tenant in ((h["Authorization"].split()[1],other),("x"*64,other)):
                        await owner.execute("SAVEPOINT c244_negative")
                        try:
                            await owner.fetchval(c244_statement,token_value,requested_tenant)
                        except asyncpg.PostgresError as exc:
                            assert exc.sqlstate=="42501"
                        else:
                            raise AssertionError("R105C244_UNAUTHORIZED_READ")
                        finally:
                            await owner.execute("ROLLBACK TO SAVEPOINT c244_negative")
                            await owner.execute("RELEASE SAVEPOINT c244_negative")
                    await owner.execute("RESET ROLE")
                    await owner.execute(c244_reverse.replace("BEGIN;", "", 1).replace("COMMIT;", "", 1))
                    assert await owner.fetchval("SELECT to_regprocedure($1)::text",c244_sig) is None
                finally:
                    await owner.execute("ROLLBACK")
                assert await owner.fetchval("SELECT to_regprocedure($1)::text",c244_sig) is None
                assert await owner.fetchval("SELECT EXISTS(SELECT 1 FROM public.loans WHERE id=$1)",c244_loan_id) is False
                print("R105C244_PG18_AUTHENTICATED_LOAN_DIRECTORY_AND_ROLLBACK=PASS")
                bad_token_headers = {"Authorization": "Bearer " + ("x" * 64)}
                rejected = await client.get(c231_api_prefix + "/financial-integrity/preview", headers=bad_token_headers)
                assert rejected.status_code == 401, ("R105C231_INVALID_BEARER", rejected.status_code)
                revoked_headers = c231_member_headers
                await owner.execute("UPDATE public.sessions SET revoked_at=clock_timestamp() WHERE token_hash=encode(public.digest($1,'sha256'),'hex')", revoked_headers["Authorization"].split()[1])
                rejected = await client.get(c231_api_prefix + "/member-risk/me", headers=revoked_headers)
                assert rejected.status_code == 401, ("R105C231_REVOKED_BEARER", rejected.status_code)
                isolated = await client.get(c231_api_prefix + "/financial-integrity/preview", headers=h)
                assert isolated.status_code == 403, ("R105C231_TENANT_ISOLATION", isolated.status_code)
                print("R105C231_PG18_FASTAPI_AUTHENTICATED_PREVIEWS=PASS")
                print("R105C231_INTERANNUAL_RLS_ACL_CENTS_AND_NOT_BANK_RECONCILED=PASS")
                print("R105C231_INVALID_REVOKED_BEARER_AND_TENANT_ISOLATION=PASS")
            finally:
                try:
                    if c231_applied:
                        await owner.execute(c231_reverse)
                        c231_applied = False
                finally:
                    await c231_restore_policy_prestate()
            assert await owner.fetchval("SELECT to_regprocedure('public.fr_v23_member_cycle_preview(text,uuid,integer,uuid)') IS NULL AND to_regprocedure('public.fr_v23_financial_integrity_preview(text,uuid,integer)') IS NULL") is True
            print("R105C231_SQL_MIGRATION_ROLLBACK=PASS")
            print("R105C231_POLICIES_ACL_EXACT_RESTORE=PASS")
            await owner.execute("GRANT SELECT ON public.quotas TO frcaixinha_app_role")
            await owner.execute("GRANT SELECT(id,full_name) ON public.users TO frcaixinha_app_role")
            quota_oid=await owner.fetchval(
                "SELECT 'public.fr_v23_quota_directory(text,uuid)'::regprocedure::oid")
            contract_oid=await owner.fetchval(
                "SELECT 'public.fr_v23_own_contracts(text,uuid)'::regprocedure::oid")
            assert quota_oid is not None and contract_oid is not None
            expected_read_oids.update((quota_oid, contract_oid))
            dashboard_definition=await owner.fetchval(
                "SELECT pg_catalog.pg_get_functiondef('public.fr_v23_dashboard(text,uuid)'::regprocedure)")
            import hashlib
            dashboard_definition_sha=hashlib.sha256(dashboard_definition.encode("utf-8")).hexdigest()
            print("R105C173_PG_GET_FUNCTIONDEF_SHA256="+dashboard_definition_sha)
            assert dashboard_definition_sha=="311ac8cd7aa719376cf71fe69070311461f0697a811fd9efd99552625a8926b5"
            expected_function_definitions={
                "public.fr_v23_quota_directory(text,uuid)":"3b9c214333e7e0a17ff11bf099265703b1330c1367c246f003a6da1bbee18805",
                "public.fr_v23_own_contracts(text,uuid)":"25c9248c38c2f142e9338dce820c52c9e05bb4853704adb739e6c4fa2b91d4bd",
            }
            for sig, label in (("public.fr_v23_quota_directory(text,uuid)","R105C174_QUOTA"),
                               ("public.fr_v23_own_contracts(text,uuid)","R105C174_CONTRACTS")):
                definition=await owner.fetchval("SELECT pg_catalog.pg_get_functiondef($1::regprocedure)",sig)
                actual_definition_sha=hashlib.sha256(definition.encode("utf-8")).hexdigest()
                print(label+"_PG_GET_FUNCTIONDEF_SHA256="+actual_definition_sha)
                assert actual_definition_sha==expected_function_definitions[sig]
            from app.v23_read_boundary import V23ReadAttestationError, verify_v23_read_catalog
            async def reject_catalog_drift(label, statement):
                await owner.execute("BEGIN")
                try:
                    await owner.execute(statement)
                    try:
                        await verify_v23_read_catalog(owner, owner_name="frcaixinha_pg18_v23_owner_ci", relation_owner="postgres", disposable_ci=True)
                    except V23ReadAttestationError:
                        print(label+"=REJECTED")
                    else:
                        raise AssertionError(label+"_ACCEPTED")
                finally:
                    await owner.execute("ROLLBACK")
            dashboard_ddl=re.search(r"CREATE FUNCTION public\.fr_v23_dashboard\([\s\S]*?\$\$;",dashboard_candidate).group(0)
            dashboard_body_drift=dashboard_ddl.replace("CREATE FUNCTION","CREATE OR REPLACE FUNCTION",1).replace("PENDING_BANK_RECONCILIATION","PENDING_BANK_RECONCILIATION_TEST",1)
            await reject_catalog_drift("R105C173_BODY_DRIFT",dashboard_body_drift)
            await reject_catalog_drift("R105C173_OWNER_DRIFT","ALTER FUNCTION public.fr_v23_dashboard(text,uuid) OWNER TO frcaixinha_app_role")
            await reject_catalog_drift("R105C173_ACL_DRIFT","GRANT EXECUTE ON FUNCTION public.fr_v23_dashboard(text,uuid) TO PUBLIC")
            await reject_catalog_drift("R105C173_CONFIG_DRIFT","ALTER FUNCTION public.fr_v23_dashboard(text,uuid) SET search_path=public,pg_temp")
            dashboard_oid=await owner.fetchval(
                "SELECT 'public.fr_v23_dashboard(text,uuid)'::regprocedure::oid")
            assert dashboard_oid is not None
            expected_read_oids.add(dashboard_oid)
            assert await data_counts()==original_counts
            async with pool.acquire() as db:
                try:
                    await db.fetchval("SELECT count(*) FROM public.contributions")
                except asyncpg.PostgresError as exc:
                    assert exc.sqlstate=="42501"
                else:
                    raise AssertionError("R105C102_DIRECT_TABLE_READ_ACCEPTED")
            app.dependency_overrides.pop(product_v23.read_only_transaction, None)
            try:
                async with pool.acquire() as db:
                    assert await db.fetchval("SELECT current_user=session_user AND session_user='frcaixinha_pg18_app' AND current_database()='frcaixinha_ci' AND inet_server_port()=5432")
                    actual=set(await db.fetchval("""SELECT array_agg(p.oid) FROM pg_proc p
                        JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
                        AND left(p.proname,7)='fr_v23_' AND has_function_privilege(current_user,p.oid,'EXECUTE')"""))
                    assert actual==expected_read_oids
                cy=f"/cycles/{c2}"
                member_path=cy+f"/members/{ma}"
                routes=[
                    ("/cycles",h),
                    (cy+"/policy",ha),
                    (f"/manual-receipts/{rid}",ha),
                    (cy+"/financial-summary",h),
                    (cy+"/my-contributions",ha),
                    (member_path+"/contribution-position?reference_date=2027-01-12",ha),
                    (member_path+"/capital-days-scenario?cutoff_exclusive=2027-01-12",ha),
                    (member_path+"/reconciliation-position",ha),
                    (member_path+"/exit-request",ha),
                    (cy+"/closing-basis?cutoff_exclusive=2027-01-12",h),
                    (cy+"/expenses",h),
                    (cy+"/reserves",h),
                    (cy+"/workspace",ha),
                    ("/form-options",h),
                    (cy+"/form-options?kind=ADMIT",h),
                ]
                responses15={}
                from app.v23_read_boundary import verify_v23_read_catalog
                async with pool.acquire() as db:
                    async with db.transaction(isolation="serializable", readonly=True, deferrable=True):
                        observed = await db.fetch("SELECT p.proname||'('||pg_catalog.oidvectortypes(p.proargtypes)||')' AS signature,p.prosecdef AS security_definer,pg_catalog.has_function_privilege('frcaixinha_pg18_v23_owner_ci',p.oid,'EXECUTE') AS owner_execute FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname||'('||pg_catalog.oidvectortypes(p.proargtypes)||')'=ANY($1::text[])", ['fr_v23_admit_internal(uuid, uuid, uuid, uuid, date, integer)','fr_v23_capacity_usage(uuid)'])
                        observed_contract={(row["signature"].replace(", ", ","),row["security_definer"],row["owner_execute"]) for row in observed}; assert observed_contract == {("fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)",False,True),("fr_v23_capacity_usage(uuid)",False,True)}
                        try:
                            await verify_v23_read_catalog(db, owner_name="frcaixinha_pg18_v23_owner_ci", relation_owner="postgres", disposable_ci=True)
                        except Exception:
                            from app.v23_read_boundary import _RELATION_ATTESTATION_SQL, EXPECTED_V23_READ_RELATIONS, v23_relation_diagnostics
                            relation_rows = await db.fetch(_RELATION_ATTESTATION_SQL, sorted(EXPECTED_V23_READ_RELATIONS), "frcaixinha_pg18_v23_owner_ci")
                            print("V23_READ_RELATION_DIAGNOSTIC=" + json.dumps(v23_relation_diagnostics(relation_rows, EXPECTED_V23_READ_RELATIONS, relation_owner="postgres"), sort_keys=True, separators=(",",":")))
                            raise
                print("R105C114_PG18_INVOKER_OWNER_EXECUTE=PASS")
                print("M42915_PG18_CI_V23_CATALOG_ATTESTATION=PASS")
                for suffix,headers in routes:
                    response=await client.get(prefix+suffix,headers=headers)
                    assert response.status_code==200,("M42915_READ",suffix,response.status_code)
                    assert response.headers["cache-control"]=="no-store"
                    responses15[suffix]=response.json()
                member_dashboard=await client.get(f"{settings.API_V1_STR}/tenants/{t}/dashboard",headers=ha)
                admin_dashboard=await client.get(f"{settings.API_V1_STR}/tenants/{t}/dashboard",headers=h)
                assert member_dashboard.status_code==200 and member_dashboard.headers["cache-control"]=="no-store"
                assert admin_dashboard.status_code==200 and admin_dashboard.headers["cache-control"]=="no-store"
                assert member_dashboard.json()["role"]=="TENANT_MEMBER" and "member_count_visible" not in member_dashboard.json()
                assert admin_dashboard.json()["role"]=="TENANT_ADMIN" and "member_count_visible" in admin_dashboard.json()
                denied_members=await client.get(f"{settings.API_V1_STR}/tenants/{t}/members",headers=ha)
                assert denied_members.status_code==403
                quota_admin=await client.get(f"{settings.API_V1_STR}/tenants/{t}/quotas",headers=h)
                quota_member=await client.get(f"{settings.API_V1_STR}/tenants/{t}/quotas",headers=ha)
                assert quota_admin.status_code==200 and quota_member.status_code==200
                assert quota_admin.headers["cache-control"]=="no-store" and quota_member.headers["cache-control"]=="no-store"
                assert all(x["tenant_id"]==str(t) for x in quota_admin.json())
                assert all(x["membership_id"]==str(ma) for x in quota_member.json())
                own_contracts=await client.get(f"{settings.API_V1_STR}/tenants/{t}/my-contracts",headers=ha)
                admin_contracts=await client.get(f"{settings.API_V1_STR}/tenants/{t}/my-contracts",headers=h)
                assert own_contracts.status_code==200 and admin_contracts.status_code==200
                assert own_contracts.headers["cache-control"]=="no-store"
                assert all(set(x)=={"id","document_id","kind","version","sha256","source_reference","accepted_at"} for x in own_contracts.json()["contracts"])
                assert responses15[cy+"/workspace"]["membership_id"]==str(ma)
                assert responses15[cy+"/workspace"]["reserves"] is None
                assert responses15[cy+"/policy"]["policy_hash"]==payload2["policy_hash"]
                # R105C144: original contributions screen now reads only through
                # the same authenticated V2.3 cycle-directory/workspace contracts.
                contribution_path=f"{settings.API_V1_STR}/tenants/{t}/contributions/v23"
                contribution_list=await client.get(contribution_path,headers=ha)
                if contribution_list.status_code != 200:
                    try:
                        failure_detail = contribution_list.json().get("detail")
                    except (ValueError, AttributeError):
                        failure_detail = "NON_JSON_RESPONSE"
                    if type(failure_detail) is not str or len(failure_detail) > 160:
                        failure_detail = "INVALID_OR_OVERSIZED_DETAIL"
                    print("R105C144_CONTRIBUTION_HTTP=" + json.dumps(
                        {"status": contribution_list.status_code,
                         "detail": failure_detail,
                         "cache_control": contribution_list.headers.get("cache-control")},
                        sort_keys=True, separators=(",", ":")), flush=True)
                assert contribution_list.status_code==200, ("R105C144_MEMBER_CONTRIBUTIONS",contribution_list.status_code)
                assert contribution_list.headers["cache-control"]=="no-store"
                contribution_body=contribution_list.json()
                assert contribution_body["source"]=="POSTGRESQL_V23_ATTESTED"
                assert contribution_body["consistency"]=="PER_ATTESTED_READ"
                assert contribution_body["tenant_id"]==str(t) and contribution_body["user_id"]==str(member_a)
                assert contribution_body["role"]=="TENANT_MEMBER"
                assert all(row["tenant_id"]==str(t) and row["membership_id"]==str(ma)
                           for row in contribution_body["items"])
                same_tenant_contribution_list=await client.get(contribution_path,headers=hb)
                assert same_tenant_contribution_list.status_code==200
                assert all(row["tenant_id"]==str(t) and row["membership_id"]==str(mb)
                           for row in same_tenant_contribution_list.json()["items"])
                admin_contribution_list=await client.get(contribution_path,headers=h)
                assert admin_contribution_list.status_code==200
                assert all(row["tenant_id"]==str(t) and row["membership_id"] in {str(ma),str(mb)}
                           for row in admin_contribution_list.json()["items"])
                denied_contribution_list=await client.get(contribution_path,headers=ho)
                assert denied_contribution_list.status_code==403
                assert denied_contribution_list.headers["cache-control"]=="no-store"
                print("R105C144_V23_CONTRIBUTIONS_MEMBER_ADMIN_ISOLATION=PASS")
                # Real PG18 negative attestations: direct ACL, inherited ACL,
                # function EXECUTE drift and wrong session identity all fail closed.
                await owner.execute("GRANT SELECT ON public.contributions TO frcaixinha_pg18_app")
                denied=await client.get(prefix+cy+"/workspace",headers=ha)
                assert denied.status_code==503
                await owner.execute("REVOKE SELECT ON public.contributions FROM frcaixinha_pg18_app")
                await owner.execute("GRANT SELECT ON public.contributions TO frcaixinha_app_role")
                denied=await client.get(prefix+cy+"/workspace",headers=ha)
                assert denied.status_code==503
                await owner.execute("REVOKE SELECT ON public.contributions FROM frcaixinha_app_role")
                await owner.execute("GRANT EXECUTE ON FUNCTION public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text) TO frcaixinha_pg18_app")
                denied=await client.get(prefix+cy+"/workspace",headers=ha)
                assert denied.status_code==503
                await owner.execute("REVOKE EXECUTE ON FUNCTION public.fr_v23_record(text,uuid,uuid,uuid,bigint,text,date,text,text) FROM frcaixinha_pg18_app")
                from app.v23_transaction import _READ_EXECUTOR_IDENTITY
                assert await owner.fetchval(_READ_EXECUTOR_IDENTITY,
                    "frcaixinha_pg18_app","frcaixinha_ci",5432) is False
                for suffix,headers in [
                    (cy+"/workspace",ho),(cy+"/workspace",hb),
                    (cy+"/closing-basis?cutoff_exclusive=2027-01-12",ha),
                    ("/cycles",{"Authorization":"Bearer "+"z"*64}),
                ]:
                    response=await client.get(prefix+suffix,headers=headers)
                    assert response.status_code==403 and response.headers["cache-control"]=="no-store"
                # A valid authenticated admin still cannot call write SQL;
                # the HTTP test override only substitutes the release dependency.
                denied=await client.post(prefix+"/policies/preview",json=cycle,headers=h)
                assert denied.status_code==403 and denied.headers["cache-control"]=="no-store"
                receipt_probe = new_receipt(obligation2,1000)
                from app.routers.product_v23 import ReceiptInput
                from app.v23_transaction import _valid_call_shape, PRODUCT_SQL

                validated_receipt = ReceiptInput.model_validate(receipt_probe)

                receipt_statement = (
                    "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id"
                )
                receipt_args = (
                    h["Authorization"].split()[1],
                    t,
                    validated_receipt.request_id,
                    validated_receipt.contribution_id,
                    validated_receipt.cents,
                    validated_receipt.method,
                    validated_receipt.occurred,
                    validated_receipt.reference,
                    validated_receipt.evidence_ref,
                )

                print(
                    "R105C212_RECEIPT_STATEMENT_REGISTERED="
                    + str(receipt_statement in PRODUCT_SQL)
                )
                print(
                    "R105C212_RECEIPT_CALL_SHAPE="
                    + str(_valid_call_shape(
                        receipt_statement, receipt_args,
                        read_only=False
                    ))
                )

                denied = await client.post(
                    prefix+"/manual-receipts",
                    json=receipt_probe,
                    headers=h
                )

                print(
                    "R105C212_RECEIPT_HTTP_STATUS="
                    + str(denied.status_code)
                )
                print(
                    "R105C212_RECEIPT_NO_STORE="
                    + str(denied.headers.get("cache-control")=="no-store")
                )

                assert denied.status_code==403 and denied.headers.get("cache-control")=="no-store", (
                    "R105C212_RECEIPT_DENIAL_MISMATCH",
                    denied.status_code,
                    denied.headers.get("cache-control")=="no-store",
                )
                # Existing Android parsers consume actual HTTP readbacks under
                # the restricted login. No synthetic payload substitution.
                member_scope={"userId":str(member_a),"tenantId":str(t),"role":"TENANT_MEMBER"}
                for op,suffix in [
                    ("RECON_VIEW",member_path+"/reconciliation-position"),
                    ("EXIT_VIEW",member_path+"/exit-request"),
                ]:
                    data=responses15[suffix]
                    view=dict(op=op,raw=data,scope=member_scope,cycle=c2,member=str(ma),
                              policyHash=payload2["policy_hash"])
                    proc=await asyncio.to_thread(subprocess.run,
                        [str(root/"node_modules/.bin/tsx"),"src/tests/m41440_onboarding_form_bridge.ts"],
                        input=json.dumps(view),text=True,capture_output=True,cwd=root,timeout=30)
                    assert proc.returncode==0,("M42915_ANDROID_READBACK",op)
                    assert type(json.loads(proc.stdout)) is dict
                print("M42915_REAL_LOGIN_14_EXECUTE_15_HTTP_GET_11_WRITE_ACL_DENIED_ANDROID_READBACK=PASS")
                # Separate C175 write phase: model the exact predecessor rather
                # than silently depending on the broad disposable fixture grants.
                admission_fixture_before=await admission_receipt()
                await owner.execute("REVOKE EXECUTE ON FUNCTION "+admission_functions+" FROM frcaixinha_pg18_v23_owner_ci; "
                    "REVOKE INSERT ON public.fr_v23_admission,public.contributions FROM frcaixinha_pg18_v23_owner_ci")
                admission_fixture_stripped=True
                admission_prestate=await admission_receipt()
                async def assert_c175_rejected(script, marker, failure):
                    try:
                        await owner.execute(script)
                    except asyncpg.PostgresError as exc:
                        await owner.execute("ROLLBACK")
                        # Syntax errors and unrelated catalog failures are not
                        # evidence that the intended safety guard rejected input.
                        assert exc.sqlstate=="P0001" and str(exc).startswith(marker), (
                            failure, exc.sqlstate, type(exc).__name__, str(exc)[:160])
                    else:
                        raise AssertionError(failure)
                await owner.execute("RESET frfinance.m41320_ci")
                await assert_c175_rejected(admission_candidate,"R105C175_IDENTITY_BOUNDARY",
                                           "R105C175_IDENTITY_GUARD_ACCEPTED")
                await assert_c175_rejected(admission_reverse,"R105C175_IDENTITY_BOUNDARY",
                                           "R105C175_ROLLBACK_IDENTITY_GUARD_ACCEPTED")
                assert await admission_receipt()==admission_prestate
                await owner.execute("SET frfinance.m41320_ci='DISPOSABLE_ONLY'")
                await assert_c175_rejected(admission_reverse,"R105C175_FUNCTION_ACL_DRIFT",
                                           "R105C175_ROLLBACK_PRESTATE_ACCEPTED")
                assert await admission_receipt()==admission_prestate
                await owner.execute("GRANT SELECT ON public.quotas TO frcaixinha_pg18_app")
                try:
                    await assert_c175_rejected(admission_candidate,"R105C175_POSTSTATE",
                                               "R105C175_DIRECT_QUOTA_ACL_DRIFT_ACCEPTED")
                finally:
                    await owner.execute("REVOKE SELECT ON public.quotas FROM frcaixinha_pg18_app")
                assert await admission_receipt()==admission_prestate
                try:
                    await owner.execute(admission_candidate)
                except BaseException:
                    await owner.execute("ROLLBACK")
                    raise
                admission_candidate_applied=True
                admission_was_applied=True
                admission_poststate=await admission_receipt()
                await assert_c175_rejected(admission_candidate,"R105C175_FUNCTION_ACL_DRIFT",
                                           "R105C175_DUPLICATE_APPLY_ACCEPTED")
                assert await admission_receipt()==admission_poststate
                async with pool.acquire() as db:
                    actual=set(await db.fetchval("""SELECT array_agg(p.oid) FROM pg_proc p
                        JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public'
                        AND left(p.proname,7)='fr_v23_' AND has_function_privilege(current_user,p.oid,'EXECUTE')"""))
                    admit_oid=await db.fetchval("SELECT 'public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)'::regprocedure::oid")
                    assert actual==expected_read_oids|{admit_oid}
                    for table in ("quotas","fr_v23_admission","contributions"):
                        assert not await db.fetchval("SELECT has_any_column_privilege(current_user,$1,'SELECT,INSERT,UPDATE,REFERENCES')","public."+table)
                    for sig in ("public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,integer)","public.fr_v23_capacity_usage(uuid)"):
                        assert not await db.fetchval("SELECT has_function_privilege(current_user,$1,'EXECUTE')",sig)
                # Read attestation remains fail-closed while the writer is active.
                rejected_read=await client.get(prefix+cy+"/workspace",headers=ha)
                assert rejected_read.status_code==503
                assert (await post(f"/cycles/{c}/admissions",admission))["obligations"]==11
                await post(f"/cycles/{c}/admissions",admission,ha,403)
                await post(f"/cycles/{c}/admissions",admission,ho,403)
                await post(f"/cycles/{c}/admissions",{**admission,"quotas":3},h,409)
                await post(f"/cycles/{pending_cycle}/admissions",{**admission,"quotas":36},h,409)
                # First admission and idempotent replay through the actual app
                # login, without leaving test rows that invalidate rollback receipts.
                c175_args=(c175_admin_headers["Authorization"].split()[1],c175_tenant,c175_cycle,c175_member,date(2027,1,10),2)
                async with pool.acquire() as db:
                    tx=db.transaction()
                    await tx.start()
                    try:
                        assert await db.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",*c175_args)==11
                        assert await db.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",*c175_args)==11
                    finally:
                        await tx.rollback()
                assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1",c175_cycle)==0
                assert await owner.fetchval("SELECT count(*) FROM public.contributions WHERE cycle_id=$1",c175_cycle)==0
                assert await data_counts()==original_counts
                print("R105C175_SEPARATE_WRITER_REPLAY_SCOPE_CAPACITY=PASS")
            finally:
                primary_failure = sys.exception()
                cleanup_failures = []
                if isinstance(primary_failure, AssertionError):
                    print("R105C116_PRIMARY_FAILURE=" + repr(primary_failure.args))
                elif primary_failure is not None:
                    print("R105C116_PRIMARY_FAILURE=" + _cleanup_exception_text(primary_failure))

                admission_rollback_ok = True
                if admission_candidate_applied:
                    admission_rollback_ok = await _run_cleanup_step(
                        "r105c175_admission_rollback",
                        lambda: owner.execute(admission_reverse),
                        cleanup_failures,
                    )
                    if admission_rollback_ok:
                        admission_candidate_applied=False
                if admission_fixture_stripped and admission_rollback_ok:
                    async def restore_admission_fixture():
                        assert await admission_receipt()==admission_prestate, "R105C175_ROLLBACK_ACL_DRIFT"
                        await owner.execute("GRANT EXECUTE ON FUNCTION "+admission_functions+" TO frcaixinha_pg18_v23_owner_ci; "
                            "GRANT INSERT ON public.fr_v23_admission,public.contributions TO frcaixinha_pg18_v23_owner_ci")
                        assert await admission_receipt()==admission_fixture_before, "R105C175_FIXTURE_RESTORE_DRIFT"
                        assert await data_counts()==original_counts
                        print("R105C175_ROLLBACK_EXACT_CATALOG_AND_COUNTS=PASS" if admission_was_applied else
                              "R105C175_FIXTURE_ONLY_RESTORATION=PASS")
                    admission_rollback_ok=await _run_cleanup_step(
                        "r105c175_restore_disposable_fixture",restore_admission_fixture,cleanup_failures)
                quota_rollback_ok = admission_rollback_ok
                if quota_candidate_applied:
                    quota_rollback_ok = await _run_cleanup_step(
                        "r105c174_quota_rollback",
                        lambda: owner.execute(quota_reverse),
                        cleanup_failures,
                    )
                    if quota_rollback_ok:
                        quota_candidate_applied=False
                dashboard_rollback_ok = quota_rollback_ok
                if dashboard_candidate_applied:
                    dashboard_rollback_ok = await _run_cleanup_step(
                        "r105c173_dashboard_rollback",
                        lambda: owner.execute(dashboard_reverse),
                        cleanup_failures,
                    )
                    if dashboard_rollback_ok:
                        dashboard_candidate_applied=False
                        if await quota_acl_receipt() != original_quota_acl:
                            cleanup_failures.append(("r105c173_quota_acl_exact_restore", "ACL receipt differs"))
                grant_ok = dashboard_rollback_ok and await _run_cleanup_step(
                    "grant_restore_execute",
                    lambda: owner.execute("GRANT EXECUTE ON FUNCTION " + sigs + " TO frcaixinha_pg18_app"),
                    cleanup_failures,
                )
                # M42915 temporarily restored the legacy user-column read for
                # its consumer checks. Remove that fixture-only grant before
                # R105C102's inverse preflight, which requires a fully cut-over
                # app ACL; the inverse then restores the exact saved prestate.
                if grant_ok:
                    grant_ok = await _run_cleanup_step(
                        "r105c102_remove_temporary_user_column_read",
                        lambda: owner.execute(
                            "REVOKE SELECT(id,full_name) ON public.users "
                            "FROM frcaixinha_app_role"
                        ),
                        cleanup_failures,
                    )
                rollback_executed = False
                if grant_ok:
                    rollback_executed = await _run_cleanup_step(
                        "rollback_restore",
                        lambda: owner.execute(reverse),
                        cleanup_failures,
                    )
                else:
                    cleanup_failures.append(("rollback_restore", "PRECONDITION_GRANT_FAILED"))
                    print("R105C116_ROLLBACK_SKIPPED=GRANT_PRECONDITION_FAILED")

                restoration_proven = False
                if rollback_executed:
                    async def verify_restoration():
                        nonlocal restoration_proven
                        rollback_delta = acl_delta(original_acl, await acl_receipt())
                        if rollback_delta:
                            print("R105C102_ROLLBACK_ACL_DRIFT=" + repr(rollback_delta))
                            raise AssertionError("R105C102_ROLLBACK_ACL_DRIFT")
                        if await data_counts() != original_counts:
                            raise AssertionError("R105C102_ROLLBACK_DATA_DRIFT")
                        if await security_receipt() != original_security:
                            raise AssertionError("R105C102_ROLLBACK_OWNER_RLS_DRIFT")
                        if await effective_acl_receipt() != original_effective_acl:
                            raise AssertionError("R105C102_ROLLBACK_EFFECTIVE_PRIVILEGE_DRIFT")
                        if await owner.fetch(catalog_sql) != before_acl:
                            raise AssertionError("M42915_CI_ACL_RESTORE_DRIFT")
                        restoration_proven = True

                    await _run_cleanup_step("rollback_readback", verify_restoration, cleanup_failures)
                else:
                    cleanup_failures.append(("rollback_readback", "RESTORATION_NOT_PROVEN"))
                    print("R105C116_READBACK_SKIPPED=RESTORATION_NOT_PROVEN")

                # Historical assertion marker: await owner.execute(reverse) remains guarded below.
                async def _assert_reapply_state():
                    if acl_delta(original_acl, await acl_receipt()):
                        raise AssertionError("R105C102_REAPPLY_ACL_DRIFT")
                    if await data_counts() != original_counts:
                        raise AssertionError("R105C102_REAPPLY_DATA_DRIFT")
                    if await security_receipt() != original_security:
                        raise AssertionError("R105C102_REAPPLY_OWNER_RLS_DRIFT")
                    if await effective_acl_receipt() != original_effective_acl:
                        raise AssertionError("R105C102_REAPPLY_EFFECTIVE_PRIVILEGE_DRIFT")
                reapply_executed = await _run_reapply_if_restored(
                    restoration_proven,
                    lambda: owner.execute(candidate),
                    cleanup_failures,
                )
                if reapply_executed:
                    await _run_cleanup_step(
                        "reapply_inverse",
                        lambda: owner.execute(reverse),
                        cleanup_failures,
                    )
                    await _run_cleanup_step(
                        "reapply_readback",
                        lambda: _assert_reapply_state(),
                        cleanup_failures,
                    )

                await _run_cleanup_step("reset_ci_guc", lambda: owner.execute("RESET frfinance.m41320_ci"), cleanup_failures)
                app.dependency_overrides[product_v23.read_only_transaction] = lambda: product_v23.V23Transaction()
                cleanup_error = _compose_cleanup_failure(primary_failure, cleanup_failures)
                if cleanup_error is not None:
                    raise cleanup_error
            print("M42915_CI_FUNCTION_ACL_RESTORED=PASS")
            # C173 inverse restores its own predecessor (no quota SELECT for
            # the synthetic owner). Reinstall the earlier M42876 fixture grant
            # only AFTER all rollback checks; it is not an operational migration.
            await owner.execute("GRANT SELECT ON public.quotas TO frcaixinha_pg18_v23_owner_ci")
            print("R105C175_DISPOSABLE_QUOTA_FIXTURE_RESTORED=PASS")
            # M41400: compose canonical identity proof with cycle consent; no financial admission.
            from m41400_cycle_identity_ci import exercise
            person,new_member=await asyncio.to_thread(exercise,t,UUID(c),UUID(c2),h["Authorization"].split()[1],ha["Authorization"].split()[1],doc,payload["policy_hash"])
            new_headers=await token(t,person,"TENANT_MEMBER")
            new_directory=await get("/cycles",new_headers)
            assert [(x["cycle_id"],x["membership_state"]) for x in new_directory["items"]]==[(c,"CONSENTED")]
            new_ws=await get(f"/cycles/{c}/workspace",new_headers)
            assert new_ws["membership_id"]==str(new_member) and new_ws["summary"] is None and new_ws["items"]==[]
            await get(f"/cycles/{c2}/workspace",new_headers,403)
            # Consent grants identity visibility, not additional financial capacity.
            new_admission=dict(membership_id=str(new_member),joined="2027-01-10",quotas=2)
            usage_before=tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t))
            quota_limit=await owner.fetchval("SELECT quotas_limit FROM public.fr_v23_license($1,$2)",t,admin)
            assert quota_limit==40 and usage_before[1]+new_admission["quotas"]>quota_limit
            async def consented_member_receipt():
                return (
                    await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1 AND membership_id=$2",UUID(c),new_member),
                    await owner.fetchval("SELECT count(*) FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2",UUID(c),new_member),
                    tuple(await owner.fetchrow("SELECT * FROM public.fr_v23_capacity_usage($1)",t)),
                )
            consented_before=await consented_member_receipt()
            assert consented_before==(0,0,usage_before)
            await post(f"/cycles/{c}/admissions",new_admission,new_headers,403)
            assert await consented_member_receipt()==consented_before
            try:
                async with owner.transaction():
                    await owner.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",
                        h["Authorization"].split()[1],t,UUID(c),new_member,date(2027,1,10),2)
                    raise AssertionError("R105C187_2_CAPACITY_OVERFLOW_ACCEPTED")
            except asyncpg.CheckViolationError as exc:
                assert exc.sqlstate=="23514" and "capacity" in str(exc)
            await post(f"/cycles/{c}/admissions",new_admission,h,409)
            assert await consented_member_receipt()==consented_before
            new_ws=await get(f"/cycles/{c}/workspace",new_headers)
            assert new_ws["membership_id"]==str(new_member) and new_ws["summary"] is None and new_ws["items"]==[]
            print("R105C187_2_CONSENTED_MEMBER_CAPACITY_409_NO_WRITES=PASS")
            # M41410: initial administrator, exact A, checkout and independent B.
            from m41410_admin_license_ci import exercise as exercise_admin, accept_b_and_member
            from hashlib import sha256
            from app.onboarding_readback_ci import TEXTS
            a_hash=sha256(TEXTS["CI_M41430_A"].encode()).hexdigest()
            b_hash=sha256(TEXTS["CI_M41430_B"].encode()).hexdigest()
            doc_a=await owner.fetchval("INSERT INTO public.contract_documents(document_kind,version_label,sha256,source_reference,published_at) VALUES('PLATFORM_LICENSE',$1,$2,'CI_M41430_A',now()) RETURNING id","CI-"+uuid4().hex,a_hash)
            doc_b=await owner.fetchval("INSERT INTO public.contract_documents(document_kind,version_label,sha256,source_reference,published_at) VALUES('TENANT_MEMBERSHIP',$1,$2,'CI_M41430_B',now()) RETURNING id","CI-"+uuid4().hex,b_hash)
            # R95 uses the existing CI owner and the actual application login.
            # The additional candidate function is installed only in this disposable service.
            from r95_invitation_readback_ci import install, assert_restricted_login
            await asyncio.to_thread(install)
            await asyncio.to_thread(assert_restricted_login)
            admin_results=await asyncio.to_thread(exercise_admin,other_admin,other,ho["Authorization"].split()[1],doc_a,price,doc_b,a_hash,b_hash)
            for index,(new_admin,new_tenant,admin_raw) in enumerate(admin_results):
                ap=f"{settings.API_V1_STR}/tenants/{new_tenant}/v23"
                ah={"Authorization":"Bearer "+admin_raw}
                form={**cycle,"request_id":str(uuid4()),"document_id":str(doc_b)}
                denied=await client.post(ap+"/policies/preview",json=form,headers=ah)
                assert denied.status_code==403
                await asyncio.to_thread(accept_b_and_member,"B",new_tenant,admin_raw,doc_b,b_hash)
                preview=await client.post(ap+"/policies/preview",json=form,headers=ah)
                assert preview.status_code==200,preview.text
                digest=preview.json()["policy_hash"]
                opened=await client.post(ap+"/cycles",json={**form,"policy_hash":digest,"accepted":True},headers=ah)
                assert opened.status_code==200,opened.text
                nc=opened.json()["cycle_id"]
                assert (await client.get(ap+f"/cycles/{nc}/workspace",headers=ho)).status_code==403
                assert (await client.get(ap+"/cycles",headers=ah)).json()["items"][0]["cycle_id"]==nc
                person,mid,member_raw,revoked_raw=await asyncio.to_thread(accept_b_and_member,"MEMBER",new_tenant,admin_raw,doc_b,b_hash,UUID(nc),digest)
                mh={"Authorization":"Bearer "+member_raw}
                assert (await client.get(ap+"/cycles",headers={"Authorization":"Bearer "+revoked_raw})).status_code==403
                assert (await client.get(prefix+"/cycles",headers=mh)).status_code==403
                before=await client.get(ap+f"/cycles/{nc}/workspace",headers=mh)
                assert before.status_code==200 and before.json()["items"]==[] and before.json()["summary"] is None
                assert (await client.post(ap+f"/cycles/{nc}/admissions",json=dict(membership_id=str(mid),joined="2027-01-10",quotas=2),headers=mh)).status_code==403
                assert (await client.get(ap+"/cycles",headers=mh)).json()["items"][0]["membership_state"]=="CONSENTED"
                admitted_actor=await owner.fetchval("SELECT public.fr_v23_actor($1,$2,true)",admin_raw,new_tenant)
                assert admitted_actor==new_admin, "M41410_ADMIN_ACTOR_SCOPE"
                write_acl=await owner.fetchval("SELECT has_function_privilege($1,$2,$3)","frcaixinha_pg18_app","public.fr_v23_admit(text,uuid,uuid,uuid,date,integer)","EXECUTE")
                assert write_acl is True, "M41410_ADMISSION_FUNCTION_ACL"
                admin_gate=await owner.fetchval("SELECT EXISTS(SELECT 1 FROM public.tenants t JOIN public.users u ON u.id=t.admin_user_id JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id WHERE t.id=$1 AND t.admin_user_id=$2 AND t.status=$3 AND u.status=$4 AND NOT u.is_master AND m.role=$5 AND m.status=$6)",new_tenant,admitted_actor,"ATIVO","ACTIVE","TENANT_ADMIN","ATIVA")
                assert admin_gate is True, "M41410_ADMIN_MEMBERSHIP_GATE"
                acceptance_gate=await owner.fetchval("SELECT EXISTS(SELECT 1 FROM public.memberships m JOIN public.contract_acceptances x ON x.user_id=m.user_id AND x.tenant_id=m.tenant_id WHERE m.id=$1 AND m.tenant_id=$2 AND m.role=$3 AND m.status=$4 AND m.joined_at<=$5 AND x.document_id=$6)",mid,new_tenant,"TENANT_MEMBER","ATIVA",date(2027,1,10),doc_b)
                assert acceptance_gate is True, "M41410_MEMBER_ACCEPTANCE_GATE"
                consent_gate=await owner.fetchval("SELECT EXISTS(SELECT 1 FROM public.fr_v23_member_consent c WHERE c.cycle_id=$1 AND c.membership_id=$2 AND c.actor=$3 AND c.policy_hash=$4 AND c.joined=$5 AND c.quotas=2)",nc,mid,person,digest,date(2027,1,10))
                assert consent_gate is True, "M41410_CYCLE_CONSENT_GATE"
                admission_tx=owner.transaction()
                await admission_tx.start()
                try:
                    obligations=await owner.fetchval("SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6)",admin_raw,new_tenant,nc,mid,date(2027,1,10),2)
                    assert obligations==11
                    await admission_tx.commit()
                except Exception:
                    await admission_tx.rollback()
                    raise
                admitted=await client.post(ap+f"/cycles/{nc}/admissions",json=dict(membership_id=str(mid),joined="2027-01-10",quotas=2),headers=ah)
                assert admitted.status_code==200,admitted.text
                assert await owner.fetchval("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=$1 AND membership_id=$2",nc,mid)==1
                assert await owner.fetchval("SELECT count(*) FROM public.contributions WHERE cycle_id=$1 AND membership_id=$2 AND amount_paid=0",nc,mid)==11
                after=await client.get(ap+f"/cycles/{nc}/workspace",headers=mh)
                assert after.status_code==200 and len(after.json()["items"])==11
                assert after.json()["items"][0]["membership_id"]==str(mid)
                print("R105C175_AUTHENTICATED_ADMIN_ADMISSION_CAPACITY=PASS")
                from m41480_saas_renewal_ci import exercise as exercise_renewal
                # asyncpg UUID objects can be subclasses of uuid.UUID. At this
                # trusted fixture boundary normalize to the native UUID expected
                # by the strict psycopg-based renewal service, not user strings.
                await asyncio.to_thread(exercise_renewal,UUID(str(new_tenant)),UUID(str(new_admin)),admin_raw,
                                        UUID(str(other)),ho["Authorization"].split()[1],UUID(str(price)),
                                        UUID(str(doc_a)),a_hash,bool(index),True)
            # Independent synthetic tenant, same disposable database, so committed
            # concurrent admission cannot alter the original capacity race.
            race_admin=await user()
            race_tenant=await tenant(race_admin)
            race_headers=await token(race_tenant,race_admin,"TENANT_ADMIN")
            await seed_license(race_tenant,race_admin,"MONTHLY",8990)
            await owner.execute("INSERT INTO public.contract_acceptances(document_id,document_kind,user_id,tenant_id,evidence_hash,evidence_method) VALUES($1,'TENANT_MEMBERSHIP',$2,$3,$4,'CI_VERIFIED_IDENTITY')",doc,race_admin,race_tenant,"b"*64)
            race_prefix=f"{settings.API_V1_STR}/tenants/{race_tenant}/v23"
            race_form={**cycle,"request_id":str(uuid4())}
            race_preview=await client.post(race_prefix+"/policies/preview",json=race_form,headers=race_headers)
            assert race_preview.status_code==200,race_preview.text
            race_digest=race_preview.json()["policy_hash"]
            race_open=await client.post(race_prefix+"/cycles",json={**race_form,"policy_hash":race_digest,"accepted":True},headers=race_headers)
            assert race_open.status_code==200,race_open.text
            from m41400_cycle_identity_ci import exercise_scoped_race
            await asyncio.to_thread(exercise_scoped_race,UUID(str(race_tenant)),UUID(race_open.json()["cycle_id"]),
                                    race_headers["Authorization"].split()[1],UUID(str(doc)),race_digest)
            await owner.execute("UPDATE public.sessions SET revoked_at=now() WHERE token_hash=encode(public.digest($1,'sha256'),'hex')",h["Authorization"].split()[1])
            await post("/manual-receipts",selected,h,403)
            await get("/form-options",h,403)
        # The race tenant's administrator has already completed a successful
        # preview and cycle creation. Confirm the same session, role and tenant
        # remain valid before testing the release boundary independently.
        assert await owner.fetchval("""
            SELECT EXISTS (
                SELECT 1 FROM public.sessions s
                JOIN public.users u ON u.id=s.user_id
                JOIN public.tenants t ON t.id=s.active_tenant_id
                JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id
                WHERE s.token_hash=encode(public.digest($1,'sha256'),'hex')
                  AND s.user_id=$2 AND s.active_role='TENANT_ADMIN'
                  AND s.active_tenant_id=$3 AND s.revoked_at IS NULL
                  AND s.expires_at>clock_timestamp()
                  AND u.status='ACTIVE' AND t.status='ATIVO'
                  AND m.role='TENANT_ADMIN' AND m.status='ATIVA'
            )
        """, race_headers["Authorization"].split()[1], race_admin, race_tenant) is True
        for dependency in (require_onboarding_executor, require_v23_runtime_release, require_manual_receipt_runtime_release,
                           product_v23.read_only_transaction):
            app.dependency_overrides.pop(dependency, None)
        assert not any(dependency in app.dependency_overrides for dependency in (
            require_onboarding_executor, require_v23_runtime_release, require_manual_receipt_runtime_release,
            product_v23.read_only_transaction, product_v23.unreleased_transaction,
        ))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://ci.invalid") as client:
            blocked_write=await client.post(race_prefix+"/policies/preview",
                json=race_form,headers=race_headers)
            assert blocked_write.status_code==503 and blocked_write.headers["cache-control"]=="no-store"
            assert blocked_write.json()=={"detail":"Integração V2.3 aguarda instalação e aceite da fronteira SQL."}
            print("R105C136_WRITE_RELEASE_GATE_503=PASS")
            blocked_manual=await client.post(race_prefix+"/manual-receipts",
                json=selected,headers=race_headers)
            assert blocked_manual.status_code==503 and blocked_manual.headers["cache-control"]=="no-store"
            assert blocked_manual.json()=={"detail":"Recebimentos manuais aguardam autorização específica."}
            # ACL restoration intentionally returns the fixture to its legacy
            # state. The real read transaction must reject that catalog.
            from app.v23_read_boundary import V23ReadAttestationError, verify_v23_read_catalog
            async with pool.acquire() as db:
                async with db.transaction(isolation="serializable", readonly=True, deferrable=True):
                    assert await db.fetchval(
                        "SELECT pg_catalog.has_table_privilege(current_user,"
                        "'public.contributions','SELECT')") is True
                    try:
                        await verify_v23_read_catalog(db,
                            owner_name="frcaixinha_pg18_v23_owner_ci",
                            relation_owner="postgres",disposable_ci=True)
                    except V23ReadAttestationError:
                        pass
                    else:
                        raise AssertionError("R105C136_RESTORED_LEGACY_ACL_READ_ACCEPTED")
            blocked_read=await client.get(race_prefix+"/cycles",headers=race_headers)
            assert blocked_read.status_code==503 and blocked_read.headers["cache-control"]=="no-store"
            assert blocked_read.json()=={"detail":"Authenticated read unavailable."}
            print("R105C136_RESTORED_LEGACY_ACL_READ_503=PASS")
            blocked_onboarding=await client.post(settings.API_V1_STR+"/v23/onboarding/admin/preliminary-login",
                json={"email":"ci@example.invalid","password":"CI-Only-Password!"})
            assert blocked_onboarding.status_code==503 and blocked_onboarding.headers["cache-control"]=="no-store"
            assert blocked_onboarding.json()=={"detail":"Contratação V2.3 bloqueada."}
        print("M42810_ORIGINAL_ONBOARDING_HTTP_AND_SAAS=PASS")
        print("M42800_ORIGINAL_FASTAPI_POOL_AND_TRANSACTION=PASS")
        print("M41800_CONTRIBUTION_POSITION_SCOPE_PARTIAL_REVERSE_DISTINCT_THRESHOLDS=PASS")
        print("M41700_MEMBER_PASSWORD_PROOF_SESSION_ADMISSION_SCOPE_LOGOUT=PASS")
        print("M41660_ANDROID_SELECTED_RECEIPT_CONFIRM_HTTP_PG18_DISPOSABLE=PASS")
        print("M41320_CANONICAL_PG18_API_CYCLE_ADMISSION_MANUAL_CONCURRENCY=PASS")
        print("M41330_CANONICAL_LEDGER_CYCLE_SCOPE_SUMMARIES_REVERSAL=PASS")
        print("M41340_CANONICAL_POLICY_CONSENT_LICENSE_CAPACITY_RACE=PASS")
        print("M41350_CYCLE_RESERVES_DEFICIT_CANONICAL_PIX_EXCLUSION=PASS")
        print("M41360_CANONICAL_MOBILE_DIRECTORY_WORKSPACE_SCOPE=PASS")
        print("M41380_SCOPED_FORM_OPTIONS_READBACK=PASS")
        print("M41390_NOMINAL_CYCLE_INVITE_PRECONSENT_REVOCATION_SCOPE_RACE=PASS")
        print("M41400_NEW_IDENTITY_REISSUE_DUAL_PROOF_ATOMIC_CONSENT_RACE=PASS")
        print("M41410_PRELIMINARY_ADMIN_A_INDEPENDENT_SAAS_PERIODS_DRAFT_GATE_B=PASS")
    finally:
        primary_failure = sys.exception()
        for dependency in (require_onboarding_executor, require_v23_runtime_release, require_manual_receipt_runtime_release,
                           product_v23.read_only_transaction):
            app.dependency_overrides.pop(dependency, None)
        product_v23.V23Transaction.fetchrow = original_fetchrow
        cleanup_failures = []
        await _run_cleanup_step("close_db_pool", close_db_pool, cleanup_failures)
        await _run_cleanup_step("close_owner", owner.close, cleanup_failures)
        cleanup_error = _compose_cleanup_failure(primary_failure, cleanup_failures)
        if cleanup_error is not None:
            raise cleanup_error

if __name__=="__main__": asyncio.run(main())
