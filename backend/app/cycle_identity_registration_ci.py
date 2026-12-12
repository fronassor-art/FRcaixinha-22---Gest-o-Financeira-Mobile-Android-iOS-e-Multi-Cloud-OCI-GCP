"""M41400: compose existing identity registration and V2.3 consent in disposable PG18.
Never wired to public HTTP, provider delivery, or the authoritative database.
"""
from datetime import date, datetime, timezone
from uuid import UUID
import os
import re

from .account_lifecycle import _ci_only, _email, LifecycleDenied, prepare_invitation_ci
from .invite_registration_ci import register_new_invited_identity_ci
from .security import hash_token, generate_session_token


def _guard(conn):
    flags = {"GITHUB_ACTIONS":"true","FRCAIXINHA_CI_ISOLATED":"1",
             "PIX_REAL":"OFF","PAGAMENTOS_REAIS":"OFF","ATIVACAO_REAL":"OFF"}
    if any(os.getenv(k)!=v for k,v in flags.items()):
        raise LifecycleDenied("M41400: somente CI isolado.")
    _ci_only(conn)
    if not conn.execute("SELECT current_setting('server_version_num')::int BETWEEN 180000 AND 189999").fetchone()[0]:
        raise LifecycleDenied("M41400: PG18 obrigatório.")


def _policy(conn, tenant, cycle, actor, joined, quotas):
    row=conn.execute(
        "SELECT p.document_id,p.policy_hash,p.quota_cents,d.sha256 "
        "FROM public.fr_v23_policy p JOIN public.cycles c ON c.id=p.cycle_id AND c.tenant_id=p.tenant_id "
        "JOIN public.tenants t ON t.id=p.tenant_id JOIN public.users u ON u.id=t.admin_user_id "
        "JOIN public.memberships m ON m.tenant_id=t.id AND m.user_id=u.id "
        "JOIN public.contract_documents d ON d.id=p.document_id "
        "WHERE p.tenant_id=%s AND p.cycle_id=%s AND t.admin_user_id=%s "
        "AND t.status='ATIVO' AND u.status='ACTIVE' AND NOT u.is_master AND m.role='TENANT_ADMIN' AND m.status='ATIVA' "
        "AND c.status='ABERTO' AND %s BETWEEN c.start_date AND p.last_due "
        "AND d.document_kind='TENANT_MEMBERSHIP' AND d.published_at IS NOT NULL "
        "FOR SHARE OF p,c,t,u,m,d",(tenant,cycle,actor,joined)).fetchone()
    if not row or type(quotas) is not int or not 1<=quotas<=400 or quotas*row[2]>100000000:
        raise LifecycleDenied("Política ou escopo incompatível.")
    conn.execute("SELECT * FROM public.fr_v23_license(%s,%s)",(tenant,actor)).fetchone()
    return row


def stage_cycle_identity_invite_ci(conn, *, admin_token: str, tenant: UUID, cycle: UUID,
                                  email: str, joined: date, quotas: int,
                                  previous_id: UUID | None = None):
    """Existing 24h laboratory invitation, fresh token, explicit predecessor for reissue."""
    _guard(conn)
    email=_email(email)
    if not email.endswith("@example.invalid") or type(joined) is not date:
        raise LifecycleDenied("Somente identidade sintética e data civil.")
    with conn.transaction():
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text,41320))",(str(tenant),))
        # A session can expire or be revoked while waiting for the tenant lock.
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        doc,policy_hash,_,_=_policy(conn,tenant,cycle,actor,joined,quotas)
        if conn.execute("SELECT 1 FROM public.users WHERE lower(email)=%s",(email,)).fetchone():
            raise LifecycleDenied("Identidade existente: usar vínculo autenticado.")
        prior=conn.execute(
            "SELECT i.id,i.accepted_at,i.revoked_at,i.expires_at,b.cycle_id "
            "FROM public.invitations i JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
            "WHERE b.tenant_id=%s AND lower(i.target_email)=%s "
            "ORDER BY b.created_at DESC,i.id DESC LIMIT 1 FOR UPDATE OF i",(tenant,email)).fetchone()
        if prior:
            if (previous_id!=prior[0] or prior[1] is not None or prior[4]!=cycle
                or (prior[2] is None and prior[3]>datetime.now(timezone.utc))):
                raise LifecycleDenied("Convite anterior não elegível para reemissão.")
            # Expiration alone is insufficient for an old proof to remain active.
            conn.execute("UPDATE public.invitations SET revoked_at=coalesce(revoked_at,now()) WHERE id=%s",(prior[0],))
            conn.execute("UPDATE public.invite_email_verification SET revoked_at=now() "
                         "WHERE invitation_id=%s AND consumed_at IS NULL AND revoked_at IS NULL",(prior[0],))
        elif previous_id is not None:
            raise LifecycleDenied("Predecessor incompatível.")
        invitation,raw=prepare_invitation_ci(conn,tenant_id=tenant,inviter_id=actor,
            recipient_email=email,target_role="TENANT_MEMBER",required_document_id=doc)
        conn.execute("INSERT INTO public.fr_v23_identity_invite_bindings "
                     "(invitation_id,tenant_id,cycle_id,document_id,policy_hash,joined,quotas,previous_id) "
                     "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                     (invitation,tenant,cycle,doc,policy_hash,joined,quotas,previous_id))
        return invitation,raw


def register_cycle_identity_ci(conn, *, invitation_token: str, verification_token: str,
                               cycle: UUID, policy_hash: str, document_id: UUID,
                               document_hash: str, joined: date, quotas: int,
                               accepted: bool, name: str, cpf: str, phone: str, password: str):
    """Both proofs, exact document and policy; registration + consent commit together.
    No session is issued here; admission and capacity enforcement remain separate.
    """
    _guard(conn)
    if (accepted is not True or type(joined) is not date or type(quotas) is not int
        or type(policy_hash) is not str or re.fullmatch(r"[0-9a-f]{64}",policy_hash) is None
        or type(document_hash) is not str or re.fullmatch(r"[0-9a-f]{64}",document_hash) is None
        or any(type(x) is not str or not 32<=len(x)<=512 for x in (invitation_token,verification_token))
        or invitation_token==verification_token):
        raise LifecycleDenied("Provas ou consentimento inválidos.")
    with conn.transaction():
        identity=conn.execute("SELECT tenant_id FROM public.invitations WHERE token_hash=%s",
                              (hash_token(invitation_token),)).fetchone()
        if not identity or identity[0] is None:
            raise LifecycleDenied("Convite indisponível.")
        tenant=identity[0]
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text,41320))",(str(tenant),))
        row=conn.execute(
            "SELECT i.id,i.inviter_user_id,i.expires_at,b.cycle_id,b.document_id,b.policy_hash,b.joined,b.quotas "
            "FROM public.invitations i JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
            "JOIN public.invite_email_verification v ON v.invitation_id=i.id "
            "WHERE i.token_hash=%s AND v.token_hash=%s AND i.tenant_id=b.tenant_id AND i.tenant_id=%s "
            "AND i.target_role='TENANT_MEMBER' AND i.required_document_id=b.document_id "
            "AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp() "
            "AND i.delivery_status='DELIVERED' AND v.consumed_at IS NULL AND v.revoked_at IS NULL "
            "AND v.expires_at>clock_timestamp() AND lower(v.recipient_email)=lower(i.target_email) "
            "FOR UPDATE OF i,v FOR SHARE OF b",
            (hash_token(invitation_token),hash_token(verification_token),tenant)).fetchone()
        if not row or tuple(row[3:])!=(cycle,document_id,policy_hash,joined,quotas):
            raise LifecycleDenied("Convite ou termos incompatíveis.")
        doc,digest,_,sha=_policy(conn,tenant,cycle,row[1],joined,quotas)
        if (doc,digest,sha)!=(document_id,policy_hash,document_hash):
            raise LifecycleDenied("Versão contratual incompatível.")
        # Creating an active identity consumes a seat, even before financial admission.
        seat_limit=conn.execute("SELECT members_limit FROM public.fr_v23_license(%s,%s)",(tenant,row[1])).fetchone()[0]
        seats=conn.execute(
            "SELECT members_used FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()[0]
        if seats>=seat_limit:
            raise LifecycleDenied("Capacidade de identidade indisponível.")
        person=register_new_invited_identity_ci(conn,verification_token=verification_token,
            name=name,cpf=cpf,phone=phone,password=password,document_id=document_id,
            consent=True,accepted_document_sha256=document_hash)
        member,acc=conn.execute(
            "SELECT m.id,a.id FROM public.memberships m JOIN public.contract_acceptances a "
            "ON a.user_id=m.user_id AND a.tenant_id=m.tenant_id "
            "WHERE m.user_id=%s AND m.tenant_id=%s AND m.role='TENANT_MEMBER' "
            "AND m.status='ATIVA' AND m.joined_at<=%s AND a.document_id=%s",
            (person,tenant,joined,document_id)).fetchone() or (None,None)
        if not member or not acc:
            raise LifecycleDenied("Vínculo ou ingresso incompatível.")
        conn.execute("INSERT INTO public.fr_v23_cycle_invites "
                     "(tenant_id,cycle_id,membership_id,actor,policy_hash,joined,quotas,expires_at) "
                     "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                     (tenant,cycle,member,row[1],policy_hash,joined,quotas,row[2]))
        consent=conn.execute("INSERT INTO public.fr_v23_member_consent "
                     "(cycle_id,membership_id,acceptance_id,actor,policy_hash,joined,quotas) "
                     "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                     (cycle,member,acc,person,policy_hash,joined,quotas)).fetchone()[0]
        # Force the deferred fence while still inside the outer atomic operation.
        conn.execute("SET CONSTRAINTS fr_v23_identity_binding_acceptance IMMEDIATE")
        conn.execute("SET CONSTRAINTS fr_v23_identity_binding_acceptance DEFERRED")
        # R94: the registration-only path must also revalidate time-sensitive
        # evidence after the identity, consent and audit writes. Locks do not
        # freeze clock_timestamp(), and admission is a separate operation.
        final_policy=_policy(conn,tenant,cycle,row[1],joined,quotas)
        if (final_policy[0],final_policy[1],final_policy[3])!=(document_id,policy_hash,document_hash):
            raise LifecycleDenied("Autorização final indisponível.")
        final_limit=conn.execute("SELECT members_limit FROM public.fr_v23_license(%s,%s)",(tenant,row[1])).fetchone()[0]
        final_used=conn.execute("SELECT members_used FROM public.fr_v23_capacity_usage(%s)",(tenant,)).fetchone()[0]
        if final_used>final_limit:
            raise LifecycleDenied("Capacidade de identidade indisponível.")
        evidence=conn.execute(
            "SELECT 1 FROM public.invitations i "
            "JOIN public.invite_email_verification v ON v.invitation_id=i.id "
            "JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
            "JOIN public.memberships m ON m.id=i.accepted_membership_id AND m.tenant_id=i.tenant_id "
            "JOIN public.users u ON u.id=m.user_id AND u.id=i.accepted_user_id "
            "JOIN public.fr_v23_member_consent c ON c.membership_id=m.id AND c.id=%s "
            "JOIN public.contract_acceptances a ON a.id=c.acceptance_id AND a.user_id=u.id AND a.tenant_id=m.tenant_id "
            "WHERE i.id=%s AND i.token_hash=%s AND v.token_hash=%s AND i.tenant_id=%s "
            "AND i.inviter_user_id=%s AND u.id=%s AND m.id=%s AND m.role='TENANT_MEMBER' AND m.status='ATIVA' "
            "AND u.status='ACTIVE' AND NOT u.is_master AND u.email_verified_at IS NOT NULL "
            "AND lower(u.email)=lower(i.target_email) AND lower(v.recipient_email)=lower(i.target_email) "
            "AND i.target_role='TENANT_MEMBER' AND i.delivery_status='DELIVERED' "
            "AND i.accepted_at IS NOT NULL AND v.consumed_at IS NOT NULL "
            "AND i.revoked_at IS NULL AND v.revoked_at IS NULL "
            "AND i.expires_at>clock_timestamp() AND v.expires_at>clock_timestamp() "
            "AND b.tenant_id=i.tenant_id AND b.cycle_id=%s AND b.document_id=%s "
            "AND i.required_document_id=b.document_id AND b.policy_hash=%s AND b.joined=%s AND b.quotas=%s "
            "AND c.actor=u.id AND c.cycle_id=b.cycle_id AND c.policy_hash=b.policy_hash "
            "AND c.joined=b.joined AND c.quotas=b.quotas AND a.id=%s AND a.document_id=b.document_id "
            "AND a.document_kind='TENANT_MEMBERSHIP' FOR SHARE OF i,v,b,m,u,c,a",
            (consent,row[0],hash_token(invitation_token),hash_token(verification_token),
             tenant,row[1],person,member,cycle,document_id,policy_hash,joined,quotas,acc)).fetchall()
        if len(evidence)!=1:
            raise LifecycleDenied("Autorização final indisponível.")
        return person,member,consent

def _final_admission_authority(conn, admin_token, tenant, actor, person, member, consent, registration, *, approval=None):
    """Recheck time-sensitive evidence at the last application write boundary.

    Row locks serialize changes by other transactions; they cannot freeze time.
    Use the existing canonical actor/license predicates and DB clock, never GUC.
    The owner CI connection is not a production trust boundary.
    """
    if approval is None:
        current=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
    else:
        current=_approval_authority(conn,tenant,registration,approval,consumed=True)[1]
    if current!=actor:
        raise LifecycleDenied("Autorização final indisponível.")
    doc,digest,_,sha=_policy(conn,tenant,registration["cycle"],actor,
        registration["joined"],registration["quotas"])
    if (doc,digest,sha)!=(registration["document_id"],registration["policy_hash"],registration["document_hash"]):
        raise LifecycleDenied("Autorização final indisponível.")
    evidence=conn.execute(
        "SELECT 1 FROM public.invitations i JOIN public.invite_email_verification v ON v.invitation_id=i.id "
        "JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
        "JOIN public.fr_v23_member_consent c ON c.id=%s AND c.membership_id=i.accepted_membership_id "
        "JOIN public.fr_v23_admission a ON a.consent_id=c.id AND a.membership_id=c.membership_id "
        "WHERE i.token_hash=%s AND v.token_hash=%s AND i.tenant_id=%s AND b.tenant_id=i.tenant_id "
        "AND i.inviter_user_id=%s AND i.accepted_user_id=%s AND i.accepted_membership_id=%s "
        "AND i.target_role='TENANT_MEMBER' AND i.delivery_status='DELIVERED' "
        "AND i.accepted_at IS NOT NULL AND v.consumed_at IS NOT NULL "
        "AND i.revoked_at IS NULL AND v.revoked_at IS NULL "
        "AND i.expires_at>clock_timestamp() AND v.expires_at>clock_timestamp() "
        "AND lower(i.target_email)=lower(v.recipient_email) "
        "AND b.cycle_id=%s AND b.document_id=%s AND b.policy_hash=%s AND b.joined=%s AND b.quotas=%s "
        "AND c.actor=i.accepted_user_id AND c.cycle_id=b.cycle_id AND c.policy_hash=b.policy_hash "
        "AND c.joined=b.joined AND c.quotas=b.quotas "
        "AND a.cycle_id=c.cycle_id AND a.joined=c.joined AND a.quotas=c.quotas "
        "AND a.acceptance_id=c.acceptance_id FOR SHARE OF i,v,b,c,a",
        (consent,hash_token(registration["invitation_token"]),hash_token(registration["verification_token"]),
         tenant,actor,person,member,registration["cycle"],doc,digest,registration["joined"],
         registration["quotas"])).fetchall()
    if len(evidence)!=1:
        raise LifecycleDenied("Autorização final indisponível.")


def register_and_admit_cycle_identity_ci(conn, *, admin_token: str, tenant: UUID, **registration):
    """Synthetic two-party composition; no live endpoint or SQL046 privileges.

    The inviter's current scoped session and the invitee's two distinct proofs
    are required. Identity, credentials, consent, admission, obligations and
    audit either commit together or all roll back. This is not a session issuer.
    """
    _guard(conn)
    raw=registration.get("invitation_token")
    if type(raw) is not str or not 32<=len(raw)<=512:
        raise LifecycleDenied("Convite indisponível.")
    with conn.transaction():
        conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text,41320))",(str(tenant),))
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        if not conn.execute(
            "SELECT 1 FROM public.invitations i JOIN public.fr_v23_identity_invite_bindings b "
            "ON b.invitation_id=i.id WHERE i.token_hash=%s AND i.tenant_id=%s "
            "AND b.tenant_id=i.tenant_id AND i.inviter_user_id=%s",
            (hash_token(raw),tenant,actor)).fetchone():
            raise LifecycleDenied("Convite indisponível.")
        person,member,consent=register_cycle_identity_ci(conn,**registration)
        obligations=conn.execute("SELECT public.fr_v23_admit(%s,%s,%s,%s,%s,%s)",
            (admin_token,tenant,registration["cycle"],member,registration["joined"],
             registration["quotas"])).fetchone()[0]
        if type(obligations) is not int or obligations<=0:
            raise LifecycleDenied("Admissão sem competências.")
        conn.execute(
            "INSERT INTO public.audit_events "
            "(actor_id,actor_role,tenant_id,action,object_type,object_id,reason,evidence_ref) "
            "VALUES(%s,'TENANT_ADMIN',%s,'CI_ATOMIC_MEMBER_ADMITTED','MEMBERSHIP',%s,%s,%s)",
            (actor,tenant,str(member),"Admissão CI com aceite e capacidade transacional",str(consent)))
        _final_admission_authority(conn,admin_token,tenant,actor,person,member,consent,registration)
        return person,member,consent,obligations


def issue_identity_admission_approval_ci(conn, *, admin_token: str, tenant: UUID, invitation_id: UUID):
    """Separate admin action; never store or return the administrative bearer."""
    _guard(conn)
    if type(tenant) is not UUID or type(invitation_id) is not UUID:
        raise LifecycleDenied("Autorização indisponível.")
    with conn.transaction():
        conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text,41320))",(str(tenant),))
        actor=conn.execute("SELECT public.fr_v23_actor(%s,%s,true)",(admin_token,tenant)).fetchone()[0]
        row=conn.execute(
            "SELECT s.id,b.cycle_id,b.document_id,b.policy_hash,b.joined,b.quotas "
            "FROM public.sessions s JOIN public.invitations i ON i.inviter_user_id=s.user_id "
            "JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
            "WHERE s.token_hash=%s AND s.active_tenant_id=%s AND s.active_role='TENANT_ADMIN' "
            "AND s.user_id=%s AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() "
            "AND i.id=%s AND i.tenant_id=s.active_tenant_id AND b.tenant_id=i.tenant_id "
            "AND i.target_role='TENANT_MEMBER' AND i.required_document_id=b.document_id "
            "AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp() "
            "FOR SHARE OF s,i,b",(hash_token(admin_token),tenant,actor,invitation_id)).fetchone()
        if not row:
            raise LifecycleDenied("Autorização indisponível.")
        sid,cycle,doc,digest,joined,quotas=row
        p=_policy(conn,tenant,cycle,actor,joined,quotas)
        if p[:2]!=(doc,digest):
            raise LifecycleDenied("Autorização indisponível.")
        authority=conn.execute("SELECT public.fr_v23_approval_authority_hash(%s,%s,%s)",
                               (sid,tenant,actor)).fetchone()[0]
        if not authority:
            raise LifecycleDenied("Autorização indisponível.")
        raw,hashed=generate_session_token()
        conn.execute(
            "INSERT INTO public.fr_v23_identity_admission_approvals "
            "(invitation_id,session_id,actor,token_hash,cycle_id,document_id,policy_hash,joined,quotas,document_hash,authority_hash,expires_at) "
            "SELECT i.id,s.id,%s,%s,%s,%s,%s,%s,%s,%s,%s,least(s.expires_at,i.expires_at,clock_timestamp()+interval '10 minutes') "
            "FROM public.sessions s CROSS JOIN public.invitations i WHERE s.id=%s AND i.id=%s",
            (actor,hashed,cycle,doc,digest,joined,quotas,p[3],authority,sid,invitation_id))
        return raw


def _approval_authority(conn, tenant, registration, approval, *, consumed=False):
    if (type(approval) is not str or re.fullmatch(r"[A-Za-z0-9_-]{43}",approval) is None
            or type(registration.get("invitation_token")) is not str
            or not 32<=len(registration["invitation_token"])<=512):
        raise LifecycleDenied("Autorização indisponível.")
    row=conn.execute(
        "SELECT a.invitation_id,a.actor,a.cycle_id,a.document_id,a.policy_hash,a.joined,a.quotas,a.document_hash,a.session_id,a.authority_hash "
        "FROM public.fr_v23_identity_admission_approvals a "
        "JOIN public.sessions s ON s.id=a.session_id AND s.user_id=a.actor "
        "JOIN public.invitations i ON i.id=a.invitation_id AND i.inviter_user_id=a.actor "
        "JOIN public.fr_v23_identity_invite_bindings b ON b.invitation_id=i.id "
        "WHERE a.token_hash=%s AND i.token_hash=%s AND i.tenant_id=%s AND b.tenant_id=i.tenant_id "
        "AND s.active_tenant_id=i.tenant_id AND s.active_role='TENANT_ADMIN' "
        "AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND a.expires_at>clock_timestamp() "
        "AND i.target_role='TENANT_MEMBER' AND i.required_document_id=b.document_id "
        "AND i.revoked_at IS NULL AND i.expires_at>clock_timestamp() "
        "AND (a.cycle_id,a.document_id,a.policy_hash,a.joined,a.quotas)=(b.cycle_id,b.document_id,b.policy_hash,b.joined,b.quotas) "
        "AND (a.consumed_at IS NOT NULL)=%s AND (i.accepted_at IS NOT NULL)=%s "
        "FOR UPDATE OF a FOR SHARE OF s,i,b",
        (hash_token(approval),hash_token(registration["invitation_token"]),tenant,consumed,consumed)).fetchone()
    if not row or tuple(row[2:8])!=tuple(registration.get(k) for k in
            ("cycle","document_id","policy_hash","joined","quotas","document_hash")):
        raise LifecycleDenied("Autorização indisponível.")
    p=_policy(conn,tenant,row[2],row[1],row[5],row[6])
    if (p[0],p[1],p[3])!=(row[3],row[4],row[7]):
        raise LifecycleDenied("Autorização indisponível.")
    authority=conn.execute("SELECT public.fr_v23_approval_authority_hash(%s,%s,%s)",
                           (row[8],tenant,row[1])).fetchone()[0]
    if not authority or authority!=row[9]:
        raise LifecycleDenied("Autorização indisponível.")
    return row[0],row[1]


def redeem_identity_admission_approval_ci(conn, *, tenant: UUID, approval: str, **registration):
    """Member-side CI operation; no admin token accepted, no runtime route."""
    _guard(conn)
    if type(tenant) is not UUID or "admin_token" in registration:
        raise LifecycleDenied("Autorização indisponível.")
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text,41320))",(str(tenant),))
        inv,actor=_approval_authority(conn,tenant,registration,approval)
        person,member,consent=register_cycle_identity_ci(conn,**registration)
        obligations=conn.execute("SELECT public.fr_v23_admit_internal(%s,%s,%s,%s,%s,%s)",
            (actor,tenant,registration["cycle"],member,registration["joined"],registration["quotas"])).fetchone()[0]
        if type(obligations) is not int or obligations<=0:
            raise LifecycleDenied("Admissão sem competências.")
        if conn.execute("UPDATE public.fr_v23_identity_admission_approvals SET consumed_at=clock_timestamp() "
                        "WHERE invitation_id=%s AND consumed_at IS NULL AND expires_at>clock_timestamp()", (inv,)).rowcount!=1:
            raise LifecycleDenied("Autorização indisponível.")
        conn.execute("INSERT INTO public.audit_events "
            "(actor_id,actor_role,tenant_id,action,object_type,object_id,reason,evidence_ref) "
            "VALUES(%s,'TENANT_ADMIN',%s,'CI_SCOPED_MEMBER_ADMITTED','MEMBERSHIP',%s,%s,%s)",
            (actor,tenant,str(member),"Admissão CI por autorização específica do convite",str(inv)))
        _final_admission_authority(conn,None,tenant,actor,person,member,consent,registration,approval=approval)
        return person,member,consent,obligations
