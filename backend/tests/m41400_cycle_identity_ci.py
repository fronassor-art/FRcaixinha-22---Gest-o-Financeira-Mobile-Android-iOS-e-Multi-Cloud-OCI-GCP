"""Executed by the existing M41320 disposable PG18 integration after its regression assertions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import date
from uuid import uuid4
import psycopg
from app.account_lifecycle import LifecycleDenied, simulate_invitation_delivery_ci, revoke_invitation_ci
from app.security import hash_token
from app.invite_registration_ci import prepare_invite_email_verification_ci, register_new_invited_identity_ci
from app.cycle_identity_registration_ci import (
    stage_cycle_identity_invite_ci, register_cycle_identity_ci,
    register_and_admit_cycle_identity_ci, issue_identity_admission_approval_ci,
    redeem_identity_admission_approval_ci,
)

def connection():
    return psycopg.connect(host="127.0.0.1",port=5432,dbname="frcaixinha_ci",
                           user="postgres",password="ci-test-only",autocommit=True)

def reject(fn,*args,**kwargs):
    try: fn(*args,**kwargs)
    except (LifecycleDenied,psycopg.errors.InsufficientPrivilege,psycopg.errors.CheckViolation,psycopg.errors.UniqueViolation): return
    raise AssertionError("M41400 unexpected success")

def exercise(tenant,cycle,other_cycle,admin_token,member_token,doc,digest):
    email=f"m41400-{uuid4()}@example.invalid"
    joined=date(2027,1,10)
    # No literal CPF may collide with historical fixtures: use a valid synthetic checksum.
    prefix=str(uuid4().int)[:9]
    digits=[int(v) for v in prefix]
    for n in (9,10):
        rem=(sum(digits[i]*(n+1-i) for i in range(n))*10)%11
        digits.append(0 if rem==10 else rem)
    cpf="".join(map(str,digits))
    with connection() as conn:
        stage=dict(admin_token=admin_token,tenant=tenant,cycle=cycle,email=email,joined=joined,quotas=2)
        reject(stage_cycle_identity_invite_ci,conn,**{**stage,"admin_token":member_token})
        inv,raw=stage_cycle_identity_invite_ci(conn,**stage)
        reject(stage_cycle_identity_invite_ci,conn,**stage)
        reject(stage_cycle_identity_invite_ci,conn,**stage,previous_id=inv)
        assert simulate_invitation_delivery_ci(conn,inv)
        old_proof=prepare_invite_email_verification_ci(conn,invitation_id=inv)
        assert revoke_invitation_ci(conn,inv)
        reject(stage_cycle_identity_invite_ci,conn,**{**stage,"cycle":other_cycle},previous_id=inv)
        new,raw2=stage_cycle_identity_invite_ci(conn,**stage,previous_id=inv)
        assert new!=inv and raw2!=raw
        assert conn.execute("SELECT revoked_at IS NOT NULL FROM public.invite_email_verification WHERE invitation_id=%s",(inv,)).fetchone()[0]
        assert simulate_invitation_delivery_ci(conn,new)
        expired_proof=prepare_invite_email_verification_ci(conn,invitation_id=new)
        # Simulate passage of time in the disposable fixture only.
        conn.execute("UPDATE public.invitations SET expires_at=now()-interval '1 minute' WHERE id=%s",(new,))
        final,raw3=stage_cycle_identity_invite_ci(conn,**stage,previous_id=new)
        assert final!=new and raw3!=raw2
        assert conn.execute("SELECT revoked_at IS NOT NULL FROM public.invite_email_verification WHERE invitation_id=%s",(new,)).fetchone()[0]
        assert simulate_invitation_delivery_ci(conn,final)
        proof=prepare_invite_email_verification_ci(conn,invitation_id=final)
        args=dict(invitation_token=raw3,verification_token=proof,cycle=cycle,policy_hash=digest,
            document_id=doc,document_hash="a"*64,joined=joined,quotas=2,accepted=True,
            name="Membro sintético M41400",cpf=cpf,phone="11999990000",password="CI-Only-M41400-Test-Password!")
        for change in ({"accepted":False},{"accepted":1},{"cycle":other_cycle},{"policy_hash":"f"*64},
                       {"document_hash":"f"*64},{"document_id":uuid4()},{"quotas":3},{"invitation_token":raw},{"invitation_token":raw2},{"verification_token":old_proof},{"verification_token":expired_proof}):
            reject(register_cycle_identity_ci,conn,**{**args,**change})
        # Full quotas: atomic registration must leave identity, proof and obligations unchanged.
        before=conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s AND action='CI_ATOMIC_MEMBER_ADMITTED'",(tenant,)).fetchone()[0]
        reject(register_and_admit_cycle_identity_ci,conn,tenant=tenant,admin_token=admin_token,**args)
        assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()[0]==0
        assert conn.execute("SELECT accepted_at IS NULL FROM public.invitations WHERE id=%s",(final,)).fetchone()[0]
        assert conn.execute("SELECT consumed_at IS NULL FROM public.invite_email_verification WHERE invitation_id=%s",(final,)).fetchone()[0]
        assert conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s AND action='CI_ATOMIC_MEMBER_ADMITTED'",(tenant,)).fetchone()[0]==before
        # Legacy registration alone must roll back the identity, not skip V2.3 consent.
        reject(register_new_invited_identity_ci,conn,verification_token=proof,name=args["name"],cpf=cpf,
               phone=args["phone"],password=args["password"],document_id=doc,consent=True,accepted_document_sha256="a"*64)
        assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()[0]==0
        assert conn.execute("SELECT consumed_at IS NULL FROM public.invite_email_verification WHERE invitation_id=%s",(final,)).fetchone()[0]
        # R94: late invalidation after consent insertion in registration-only
        # path, before commit. Use the same real PG18 fixture, no extra tenant.
        before_audit=conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s",(tenant,)).fetchone()[0]
        before_capacity=conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()
        before_consent=conn.execute("SELECT count(*) FROM public.fr_v23_member_consent WHERE cycle_id=%s",(cycle,)).fetchone()[0]
        late=(
            ("UPDATE public.invitations SET expires_at=clock_timestamp() WHERE id=%s",(final,)),
            ("UPDATE public.invite_email_verification SET expires_at=clock_timestamp() WHERE token_hash=%s",(hash_token(proof),)),
            ("UPDATE public.saas_license_entitlements SET valid_until=clock_timestamp() WHERE tenant_id=%s AND status='ACTIVE' AND valid_from<clock_timestamp() AND valid_until>clock_timestamp()",(tenant,)),
        )
        for sql,params in late:
            proxy=_LateEvidenceChange(conn,sql,params,after="SET CONSTRAINTS fr_v23_identity_binding_acceptance DEFERRED")
            reject(register_cycle_identity_ci,proxy,**args)
            assert proxy.fired
            assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()[0]==0
            assert conn.execute("SELECT accepted_at IS NULL AND expires_at>clock_timestamp() FROM public.invitations WHERE id=%s",(final,)).fetchone()[0]
            assert conn.execute("SELECT consumed_at IS NULL AND expires_at>clock_timestamp() FROM public.invite_email_verification WHERE invitation_id=%s",(final,)).fetchone()[0]
            assert conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s",(tenant,)).fetchone()[0]==before_audit
            assert conn.execute("SELECT count(*) FROM public.fr_v23_member_consent WHERE cycle_id=%s",(cycle,)).fetchone()[0]==before_consent
            assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==before_capacity
        print("R94_REGISTRATION_LATE_EVIDENCE_ROLLBACK=PASS")
        def attempt():
            with connection() as db:
                try: return register_cycle_identity_ci(db,**args)
                except LifecycleDenied: return None
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(lambda _:attempt(),range(2)))
        assert sum(x is not None for x in results)==1
        person,member,consent=next(x for x in results if x is not None)
        reject(register_cycle_identity_ci,conn,**args)
        assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s AND NOT is_master AND email_verified_at IS NOT NULL",(email,)).fetchone()[0]==1
        assert conn.execute("SELECT count(*) FROM public.fr_v23_member_consent WHERE id=%s AND membership_id=%s AND actor=%s AND cycle_id=%s",(consent,member,person,cycle)).fetchone()[0]==1
        assert conn.execute("SELECT count(*) FROM public.contributions WHERE membership_id=%s",(member,)).fetchone()[0]==0
        assert conn.execute("SELECT count(*) FROM public.sessions WHERE user_id=%s",(person,)).fetchone()[0]==0
        reject(stage_cycle_identity_invite_ci,conn,**stage)
        return person,member

class _LateEvidenceChange:
    """Test-only proxy: real SQL mutation after the atomic admission audit insert."""
    def __init__(self, conn, sql, params, *, after=None):
        self.conn,self.sql,self.params=conn,sql,params
        self.after=after
        self.fired=False

    def __getattr__(self, name):
        return getattr(self.conn,name)

    def execute(self, query, params=None, **kwargs):
        result=self.conn.execute(query,params,**kwargs)
        if isinstance(query,str) and (query==self.after if self.after is not None else
                                      "'CI_ATOMIC_MEMBER_ADMITTED'" in query and query.startswith("INSERT")):
            assert not self.fired
            assert self.conn.execute(self.sql,self.params).rowcount==1
            self.fired=True
        return result


def exercise_atomic(tenant,cycle,admin_token,member_token,doc,digest):
    """Run before the existing 36-quota race; rollback all extra fixture data."""
    email=f"m42526-{uuid4()}@example.invalid"
    digits=[int(v) for v in str(uuid4().int)[:9]]
    for n in (9,10):
        rem=(sum(digits[i]*(n+1-i) for i in range(n))*10)%11
        digits.append(0 if rem==10 else rem)
    cpf="".join(map(str,digits))
    joined=date(2027,1,10)
    with connection() as conn, conn.transaction(force_rollback=True):
        original=conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        limit=conn.execute("SELECT members_limit FROM public.fr_v23_license(%s,%s)",(tenant,actor)).fetchone()[0]
        inv,raw=stage_cycle_identity_invite_ci(conn,admin_token=admin_token,tenant=tenant,
            cycle=cycle,email=email,joined=joined,quotas=2)
        assert simulate_invitation_delivery_ci(conn,inv)
        proof=prepare_invite_email_verification_ci(conn,invitation_id=inv)
        args=dict(invitation_token=raw,verification_token=proof,cycle=cycle,policy_hash=digest,
            document_id=doc,document_hash="a"*64,joined=joined,quotas=2,accepted=True,
            name="Membro sintético M42526",cpf=cpf,phone="11999990000",password="CI-Only-M42526-Test-Password!")
        reject(register_and_admit_cycle_identity_ci,conn,tenant=tenant,admin_token=member_token,**args)
        reject(register_and_admit_cycle_identity_ci,conn,tenant=uuid4(),admin_token=admin_token,**args)
        reject(register_and_admit_cycle_identity_ci,conn,tenant=tenant,admin_token=admin_token,
               **{**args,"document_hash":"f"*64})
        # Fill the last member seats with suspended synthetic identities, without quotas.
        with conn.transaction(force_rollback=True):
            assert original[0]<limit<=200
            for _ in range(limit-original[0]):
                u=uuid4()
                conn.execute("INSERT INTO public.users(id,email,full_name,cpf,phone,status) "
                    "VALUES(%s,%s,'CI suspended',%s,'+550000000000','ACTIVE')",
                    (u,f"m42526-seat-{u}@example.invalid",u.hex[:14]))
                conn.execute("INSERT INTO public.memberships(tenant_id,user_id,role,status) "
                    "VALUES(%s,%s,'TENANT_MEMBER','SUSPENSA')",(tenant,u))
            assert conn.execute("SELECT members_used FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()[0]==limit
            reject(register_cycle_identity_ci,conn,**args)
            reject(register_and_admit_cycle_identity_ci,conn,tenant=tenant,admin_token=admin_token,**args)
            assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()[0]==0
            assert conn.execute("SELECT consumed_at IS NULL FROM public.invite_email_verification WHERE invitation_id=%s",(inv,)).fetchone()[0]
        # Deterministically simulate evidence crossing its validity boundary
        # after identity, admission, contributions and audit have been written.
        # The final guard must abort the entire savepoint, including the test mutation.
        audit_before=conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s",(tenant,)).fetchone()[0]
        contribution_before=conn.execute("SELECT count(*) FROM public.contributions WHERE cycle_id=%s",(cycle,)).fetchone()[0]
        late_changes=(
            ("UPDATE public.sessions SET revoked_at=clock_timestamp() WHERE token_hash=%s",(hash_token(admin_token),)),
            ("UPDATE public.sessions SET expires_at=clock_timestamp() WHERE token_hash=%s",(hash_token(admin_token),)),
            ("UPDATE public.invite_email_verification SET expires_at=clock_timestamp() WHERE token_hash=%s",(hash_token(proof),)),
            ("UPDATE public.invitations SET expires_at=clock_timestamp() WHERE id=%s",(inv,)),
            ("UPDATE public.saas_license_entitlements SET valid_until=clock_timestamp() WHERE tenant_id=%s AND status='ACTIVE' AND valid_from<clock_timestamp() AND valid_until>clock_timestamp()",(tenant,)),
        )
        for sql,params in late_changes:
            proxy=_LateEvidenceChange(conn,sql,params)
            reject(register_and_admit_cycle_identity_ci,proxy,tenant=tenant,admin_token=admin_token,**args)
            assert proxy.fired
            assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()[0]==0
            assert conn.execute("SELECT accepted_at IS NULL AND expires_at>clock_timestamp() FROM public.invitations WHERE id=%s",(inv,)).fetchone()[0]
            assert conn.execute("SELECT consumed_at IS NULL AND expires_at>clock_timestamp() FROM public.invite_email_verification WHERE invitation_id=%s",(inv,)).fetchone()[0]
            assert conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s",(tenant,)).fetchone()[0]==audit_before
            assert conn.execute("SELECT count(*) FROM public.contributions WHERE cycle_id=%s",(cycle,)).fetchone()[0]==contribution_before
            assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==original
        print("M42527_FINAL_AUTHORITY_FIVE_LATE_CHANGES_ROLLBACK=PASS")
        person,member,consent,count=register_and_admit_cycle_identity_ci(
            conn,tenant=tenant,admin_token=admin_token,**args)
        assert count==11
        assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==(original[0]+1,original[1]+2)
        assert conn.execute("SELECT count(*) FROM public.contributions WHERE cycle_id=%s AND membership_id=%s AND amount_paid=0",(cycle,member)).fetchone()[0]==count
        assert conn.execute("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=%s AND membership_id=%s AND consent_id=%s AND quotas=2",(cycle,member,consent)).fetchone()[0]==1
        assert conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s AND actor_id=%s AND action='CI_ATOMIC_MEMBER_ADMITTED' AND object_id=%s AND evidence_ref=%s",(tenant,actor,str(member),str(consent))).fetchone()[0]==1
        assert conn.execute("SELECT count(*) FROM public.sessions WHERE user_id=%s",(person,)).fetchone()[0]==0
        reject(register_and_admit_cycle_identity_ci,conn,tenant=tenant,admin_token=admin_token,**args)
        assert conn.execute("SELECT count(*) FROM public.contributions WHERE cycle_id=%s AND membership_id=%s",(cycle,member)).fetchone()[0]==count
    print("M42526_ATOMIC_IDENTITY_ADMISSION_CAPACITY_ROLLBACK=PASS")
    exercise_scoped(tenant,cycle,admin_token,member_token,doc,digest)


def exercise_scoped(tenant,cycle,admin_token,member_token,doc,digest):
    """Separate issuer/redeemer arguments; all synthetic records rolled back."""
    email=f"m42528-{uuid4()}@example.invalid"
    digits=[int(v) for v in str(uuid4().int)[:9]]
    for n in (9,10):
        rem=(sum(digits[i]*(n+1-i) for i in range(n))*10)%11
        digits.append(0 if rem==10 else rem)
    joined=date(2027,1,10)
    with connection() as conn, conn.transaction(force_rollback=True):
        original=conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()
        for role in ("frcaixinha_pg18_app","frcaixinha_pg18_auth","frcaixinha_pg18_verifier"):
            assert conn.execute("SELECT has_function_privilege(%s,'public.fr_v23_admit_internal(uuid,uuid,uuid,uuid,date,int)','EXECUTE')",(role,)).fetchone()==(False,)
            for privilege in ("SELECT","INSERT","UPDATE","DELETE","TRUNCATE"):
                assert conn.execute("SELECT has_table_privilege(%s,'public.fr_v23_identity_admission_approvals',%s)",(role,privilege)).fetchone()==(False,)
        inv,raw=stage_cycle_identity_invite_ci(conn,admin_token=admin_token,tenant=tenant,
            cycle=cycle,email=email,joined=joined,quotas=2)
        issuer=dict(admin_token=admin_token,tenant=tenant,invitation_id=inv)
        reject(issue_identity_admission_approval_ci,conn,**{**issuer,"admin_token":member_token})
        reject(issue_identity_admission_approval_ci,conn,**{**issuer,"tenant":uuid4()})
        approval=issue_identity_admission_approval_ci(conn,**issuer)
        reject(issue_identity_admission_approval_ci,conn,**issuer)
        assert conn.execute("SELECT token_hash FROM public.fr_v23_identity_admission_approvals WHERE invitation_id=%s",(inv,)).fetchone()==(hash_token(approval),)
        assert simulate_invitation_delivery_ci(conn,inv)
        proof=prepare_invite_email_verification_ci(conn,invitation_id=inv)
        args=dict(tenant=tenant,approval=approval,invitation_token=raw,verification_token=proof,
            cycle=cycle,policy_hash=digest,document_id=doc,document_hash="a"*64,joined=joined,quotas=2,
            accepted=True,name="Membro sintético M42528",cpf="".join(map(str,digits)),phone="11999990000",
            password="CI-Only-M42528-Test-Password!")
        for change in ({"approval":admin_token},{"approval":"x"*43},{"tenant":uuid4()},
                       {"cycle":uuid4()},{"quotas":3},{"document_hash":"f"*64},
                       {"verification_token":"x"*43},{"admin_token":admin_token}):
            reject(redeem_identity_admission_approval_ci,conn,**{**args,**change})
        for sql,params in (
            ("UPDATE public.sessions SET revoked_at=clock_timestamp() WHERE token_hash=%s",(hash_token(admin_token),)),
            ("UPDATE public.fr_v23_identity_admission_approvals SET expires_at=clock_timestamp() WHERE invitation_id=%s",(inv,)),
            ("UPDATE public.fr_v23_identity_admission_approvals SET quotas=3 WHERE invitation_id=%s",(inv,)),
        ):
            with conn.transaction(force_rollback=True):
                assert conn.execute(sql,params).rowcount==1
                reject(redeem_identity_admission_approval_ci,conn,**args)
        assert conn.execute("SELECT accepted_at IS NULL FROM public.invitations WHERE id=%s",(inv,)).fetchone()[0]
        assert conn.execute("SELECT consumed_at IS NULL FROM public.fr_v23_identity_admission_approvals WHERE invitation_id=%s",(inv,)).fetchone()[0]
        assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()==(0,)
        # Restore visible state, never its source version. Each case rolls back.
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        transitions=(
            ("UPDATE public.sessions SET active_role=%s WHERE token_hash=%s","TENANT_MEMBER","TENANT_ADMIN",hash_token(admin_token)),
            ("UPDATE public.memberships SET status=%s WHERE user_id=(SELECT admin_user_id FROM public.tenants WHERE id=%s) AND tenant_id=%s AND role='TENANT_ADMIN'","SUSPENSA","ATIVA",tenant),
            ("UPDATE public.users SET status=%s WHERE id=%s","SUSPENDED","ACTIVE",actor),
            ("UPDATE public.tenants SET status=%s WHERE id=%s","SUSPENSO","ATIVO",tenant),
            ("UPDATE public.saas_license_entitlements SET status=%s WHERE tenant_id=%s","SUSPENDED","ACTIVE",tenant),
        )
        for sql,disabled,restored,key in transitions:
            keys=(key,key) if "memberships" in sql else (key,)
            with conn.transaction(force_rollback=True):
                assert conn.execute(sql,(disabled,*keys)).rowcount==1
                reject(redeem_identity_admission_approval_ci,conn,**args)
                assert conn.execute(sql,(restored,*keys)).rowcount==1
                assert conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]==actor
                assert conn.execute("SELECT members_limit FROM public.fr_v23_license(%s,%s)",(tenant,actor)).fetchone()[0]>0
                reject(redeem_identity_admission_approval_ci,conn,**args)
                assert conn.execute("SELECT consumed_at IS NULL FROM public.fr_v23_identity_admission_approvals WHERE invitation_id=%s",(inv,)).fetchone()[0]
                assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()==(0,)
        with conn.transaction(force_rollback=True):
            version=conn.execute("SELECT fr_v23_approval_version FROM public.sessions WHERE token_hash=%s",(hash_token(admin_token),)).fetchone()[0]
            conn.execute("UPDATE public.sessions SET fr_v23_approval_version=%s WHERE token_hash=%s",(version,hash_token(admin_token)))
            assert conn.execute("SELECT fr_v23_approval_version FROM public.sessions WHERE token_hash=%s",(hash_token(admin_token),)).fetchone()[0]!=version
            reject(redeem_identity_admission_approval_ci,conn,**args)
        print("M42529_AUTHORITY_RESTORED_STATE_OLD_APPROVAL_DENIED=PASS")
        person,member,consent,count=redeem_identity_admission_approval_ci(conn,**args)
        assert count==11
        assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==(original[0]+1,original[1]+2)
        assert conn.execute("SELECT consumed_at IS NOT NULL FROM public.fr_v23_identity_admission_approvals WHERE invitation_id=%s",(inv,)).fetchone()[0]
        assert conn.execute("SELECT count(*) FROM public.contributions WHERE membership_id=%s AND amount_paid=0",(member,)).fetchone()==(count,)
        assert conn.execute("SELECT count(*) FROM public.sessions WHERE user_id=%s",(person,)).fetchone()==(0,)
        reject(redeem_identity_admission_approval_ci,conn,**args)
        assert conn.execute("SELECT count(*) FROM public.audit_events WHERE action='CI_SCOPED_MEMBER_ADMITTED' AND object_id=%s AND evidence_ref=%s",(str(member),str(inv))).fetchone()==(1,)
    print("M42528_SCOPED_ADMISSION_APPROVAL_NO_ADMIN_BEARER=PASS")


def exercise_scoped_race(tenant,cycle,admin_token,doc,digest):
    """Real committed races in a dedicated synthetic tenant of the existing CI DB."""
    email=f"m42529-{uuid4()}@example.invalid"
    digits=[int(v) for v in str(uuid4().int)[:9]]
    for n in (9,10):
        rem=(sum(digits[i]*(n+1-i) for i in range(n))*10)%11
        digits.append(0 if rem==10 else rem)
    joined=date(2027,1,10)
    with connection() as conn:
        assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==(0,0)
        inv,raw=stage_cycle_identity_invite_ci(conn,admin_token=admin_token,tenant=tenant,
            cycle=cycle,email=email,joined=joined,quotas=2)
        assert simulate_invitation_delivery_ci(conn,inv)
        proof=prepare_invite_email_verification_ci(conn,invitation_id=inv)
        def race(fn,kwargs):
            barrier=Barrier(2)
            def attempt(_):
                with connection() as db:
                    db.execute("SET statement_timeout='30s'")
                    barrier.wait(timeout=15)
                    try:
                        return fn(db,**kwargs)
                    except (LifecycleDenied,psycopg.errors.InsufficientPrivilege,psycopg.errors.UniqueViolation):
                        return None
            with ThreadPoolExecutor(max_workers=2) as executor:
                results=list(executor.map(attempt,range(2)))
            assert sum(x is not None for x in results)==1
            return next(x for x in results if x is not None)
        approval=race(issue_identity_admission_approval_ci,dict(admin_token=admin_token,tenant=tenant,invitation_id=inv))
        args=dict(tenant=tenant,approval=approval,invitation_token=raw,verification_token=proof,
            cycle=cycle,policy_hash=digest,document_id=doc,document_hash="a"*64,joined=joined,quotas=2,
            accepted=True,name="Membro sintético M42529",cpf="".join(map(str,digits)),phone="11999990000",
            password="CI-Only-M42529-Test-Password!")
        person,member,consent,count=race(redeem_identity_admission_approval_ci,args)
        assert count==11
        assert conn.execute("SELECT count(*) FROM public.users WHERE email=%s",(email,)).fetchone()==(1,)
        assert conn.execute("SELECT * FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()==(1,2)
        assert conn.execute("SELECT count(*) FROM public.fr_v23_identity_admission_approvals WHERE invitation_id=%s AND consumed_at IS NOT NULL",(inv,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM public.fr_v23_admission WHERE cycle_id=%s AND membership_id=%s AND consent_id=%s",(cycle,member,consent)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM public.contributions WHERE membership_id=%s AND amount_paid=0",(member,)).fetchone()==(count,)
        assert conn.execute("SELECT count(*) FROM public.sessions WHERE user_id=%s",(person,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM public.audit_events WHERE tenant_id=%s AND action='CI_SCOPED_MEMBER_ADMITTED' AND object_id=%s AND evidence_ref=%s",(tenant,str(member),str(inv))).fetchone()==(1,)
        reject(redeem_identity_admission_approval_ci,conn,**args)
    print("M42529_SCOPED_APPROVAL_CONCURRENT_ISSUE_REDEEM_COMMITTED_ONCE=PASS")
