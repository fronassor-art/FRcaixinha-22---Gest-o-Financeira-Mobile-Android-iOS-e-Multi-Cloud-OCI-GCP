"""R105C415: disposable-only restricted contribution posting and committed replay.

The inline DDL is a CI experiment, not a migration or deployable SQL artifact.
Uses the existing financial worker (no new role), fixed synthetic tenant,
one-shot ticket, full contribution with zero or explicit synthetic fee. The provider proof here is
synthetic. Never run against the Oracle or original Termux database.
"""
import asyncio
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from urllib.parse import urlparse
from uuid import UUID, uuid4

import asyncpg
import pytest

from app.mp_orders_api import OrdersPixCheckout, OrdersReadReport
from app.mp_orders_reservation import StagingOrdersJournal
from app.mp_orders_settlement import AuthenticatedSettlementRow
from app.pix_automation_contract import FinancialOperationBlocked, ObligationKind, PaymentObligation, build_pix_command
from app.r105c410_locked_posting import LockedAccount, LockedReceivable, SyntheticPspFeeBinding, prepare_locked_posting
from app.r105c415_commit_ack import verify_synthetic_commit_ack
from app.r105c417_durable_receipt import confirm_durable_ci_receipt
from app.r105c397_incoming_pix import MemberReceivableScope
from app.r105c427_member_receipts import project_ci_member_receipts
from dataclasses import replace

TENANT = UUID("ffffffff-0000-4000-8000-000000000011")
AT = datetime(2027, 9, 10, tzinfo=timezone.utc)
WORKER = "frcaixinha_mp_financial_worker"

DDL = """
CREATE TABLE public.r105c415_ci_ticket(
  op varchar(64) PRIMARY KEY, tenant uuid NOT NULL, cycle uuid NOT NULL,
  member uuid NOT NULL, obligation uuid NOT NULL, collector varchar(40) NOT NULL,
  external_ref varchar(64) NOT NULL, order_id varchar(80) NOT NULL,
  payment_id varchar(40) NOT NULL, terms varchar(100) NOT NULL,
  cents bigint NOT NULL CHECK(cents=15000), token_hash bytea NOT NULL,
  fee_cents bigint NOT NULL CHECK(fee_cents IN (0,300)), expense_id uuid, policy_hash char(64),
  CHECK((fee_cents=0 AND expense_id IS NULL AND policy_hash IS NULL) OR
        (fee_cents=300 AND expense_id IS NOT NULL AND policy_hash IS NOT NULL)),
  statement_ref varchar(128) NOT NULL, statement_hash char(64) NOT NULL,
  journal_ref varchar(100) NOT NULL, settled_at timestamptz NOT NULL,
  receipt_id uuid NOT NULL, ledger_id uuid NOT NULL, evidence_id uuid NOT NULL,
  consumed boolean NOT NULL DEFAULT false
);
REVOKE ALL ON public.r105c415_ci_ticket FROM PUBLIC,frcaixinha_mp_financial_worker;

CREATE FUNCTION public.r105c415_ci_post(p_tenant uuid,p_op varchar,p_token text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
  t public.r105c415_ci_ticket%ROWTYPE;
  o public.mp_pix_collection_operations_staging%ROWTYPE;
  b public.contributions%ROWTYPE;
  cash uuid; capital uuid; fee_account uuid; outcome text;
BEGIN
  IF current_database()<>'frcaixinha_staging' OR session_user<>'frcaixinha_mp_financial_worker'
     OR p_tenant IS DISTINCT FROM 'ffffffff-0000-4000-8000-000000000011'::uuid
     OR p_token IS NULL OR length(p_token)<>64 OR p_token ~ '[^0-9a-f]' THEN
    RAISE EXCEPTION 'R105C415 CI scope denied';
  END IF;
  SELECT * INTO t FROM public.r105c415_ci_ticket WHERE op=p_op FOR UPDATE;
  IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant
     OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
    RAISE EXCEPTION 'R105C415 ticket denied';
  END IF;
  SELECT * INTO o FROM public.mp_pix_collection_operations_staging WHERE operation_id=t.op FOR UPDATE;
  IF NOT FOUND OR (o.tenant_id,o.cycle_id,o.membership_id,o.obligation_id,o.expected_collector_id,
     o.external_reference,o.provider_order_id,o.provider_payment_id,o.amount_cents,o.terms_version)
    IS DISTINCT FROM (t.tenant,t.cycle,t.member,t.obligation,t.collector,
     t.external_ref,t.order_id,t.payment_id,t.cents,t.terms)
     OR o.environment<>'HOMOLOGACAO' OR o.obligation_kind<>'CONTRIBUTION' OR o.loan_id IS NOT NULL THEN
    RAISE EXCEPTION 'R105C415 reservation denied';
  END IF;
  SELECT * INTO b FROM public.contributions WHERE id=t.obligation FOR UPDATE;
  IF NOT FOUND OR (b.tenant_id,b.cycle_id,b.membership_id,b.amount_due)
     IS DISTINCT FROM (t.tenant,t.cycle,t.member,t.cents::numeric/100) THEN
    RAISE EXCEPTION 'R105C415 obligation denied';
  END IF;
  SELECT id INTO STRICT cash FROM public.ledger_accounts
    WHERE tenant_id=t.tenant AND account_code='1.1.1' AND account_type='ASSET' FOR UPDATE;
  SELECT id INTO STRICT capital FROM public.ledger_accounts
    WHERE tenant_id=t.tenant AND account_code='2.1.1' AND account_type='EQUITY' FOR UPDATE;
  IF t.fee_cents>0 THEN
    SELECT id INTO STRICT fee_account FROM public.ledger_accounts
      WHERE tenant_id=t.tenant AND id=t.expense_id AND account_code='CI.PSP.FEE.419'
        AND account_type='EXPENSE' FOR UPDATE;
    IF t.policy_hash IS DISTINCT FROM repeat('c',64)::char(64) THEN
      RAISE EXCEPTION 'R105C419 fee policy denied';
    END IF;
  END IF;
  IF NOT t.consumed THEN
    IF o.status<>'AGUARDANDO_PROVEDOR' OR b.payment_status<>'PENDENTE' OR b.amount_paid<>0
      OR EXISTS(SELECT 1 FROM public.mp_orders_reconciliation_holds_staging WHERE tenant_id=t.tenant AND operation_id=t.op)
      OR EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=t.op)
      OR EXISTS(SELECT 1 FROM public.mp_pix_settlement_evidence_staging WHERE operation_id=t.op) THEN
      RAISE EXCEPTION 'R105C415 held or duplicate';
    END IF;
    INSERT INTO public.ledger_transactions(id,tenant_id,transaction_date,description,reference_id)
      VALUES(t.ledger_id,t.tenant,t.settled_at,'R105C415 synthetic CI only',t.journal_ref);
    INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents)
      VALUES(t.tenant,t.ledger_id,cash,'DR',t.cents-t.fee_cents),(t.tenant,t.ledger_id,capital,'CR',t.cents);
    IF t.fee_cents>0 THEN
      INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents)
        VALUES(t.tenant,t.ledger_id,fee_account,'DR',t.fee_cents);
    END IF;
    INSERT INTO public.mp_pix_settlement_evidence_staging(id,operation_id,tenant_id,provider_payment_id,
      collector_id,external_reference,gross_cents,fee_cents,net_cents,statement_reference,
      statement_external_evidence_hash,provider_read_verified,independent_settlement_verified,confirmed_at)
      VALUES(t.evidence_id,t.op,t.tenant,t.payment_id,t.collector,t.external_ref,t.cents,t.fee_cents,t.cents-t.fee_cents,
      t.statement_ref,t.statement_hash,true,true,t.settled_at);
    INSERT INTO public.mp_pix_receipts_staging(id,tenant_id,membership_id,operation_id,provider_payment_id,
      provider_order_id,statement_reference,obligation_id,amount_cents,ledger_transaction_id,paid_at)
      VALUES(t.receipt_id,t.tenant,t.member,t.op,t.payment_id,t.order_id,t.statement_ref,t.obligation,
      t.cents,t.ledger_id,t.settled_at);
    UPDATE public.contributions SET amount_paid=t.cents::numeric/100,payment_status='QUITADA',paid_at=t.settled_at
      WHERE id=t.obligation AND tenant_id=t.tenant;
    UPDATE public.mp_pix_collection_operations_staging SET status='LIQUIDADO_CONCILIADO' WHERE operation_id=t.op;
    UPDATE public.r105c415_ci_ticket SET consumed=true WHERE op=t.op;
    outcome='POSTED';
  ELSE
    outcome='REPLAY';
  END IF;
  -- Re-read from all existing tables before returning either ACK.
  IF NOT EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging r
    JOIN public.mp_pix_settlement_evidence_staging e ON e.operation_id=r.operation_id
    JOIN public.ledger_transactions j ON j.id=r.ledger_transaction_id
    JOIN public.contributions c ON c.id=r.obligation_id
    JOIN public.mp_pix_collection_operations_staging p ON p.operation_id=r.operation_id
    WHERE r.id=t.receipt_id AND r.tenant_id=t.tenant AND r.membership_id=t.member
      AND r.operation_id=t.op AND r.obligation_id=t.obligation AND r.provider_order_id=t.order_id
      AND r.provider_payment_id=t.payment_id AND r.statement_reference=t.statement_ref
      AND r.amount_cents=t.cents AND r.ledger_transaction_id=t.ledger_id AND r.paid_at=t.settled_at
      AND e.id=t.evidence_id AND e.tenant_id=t.tenant AND e.collector_id=t.collector
      AND e.provider_payment_id=t.payment_id AND e.external_reference=t.external_ref
      AND e.gross_cents=t.cents AND e.net_cents=t.cents-t.fee_cents AND e.fee_cents=t.fee_cents
      AND e.statement_reference=t.statement_ref AND e.statement_external_evidence_hash=t.statement_hash
      AND e.provider_read_verified AND e.independent_settlement_verified AND e.confirmed_at=t.settled_at
      AND j.tenant_id=t.tenant AND j.reference_id=t.journal_ref
      AND c.tenant_id=t.tenant AND c.amount_paid=t.cents::numeric/100 AND c.payment_status='QUITADA'
      AND p.status='LIQUIDADO_CONCILIADO')
   OR (SELECT count(*) FROM public.ledger_entries WHERE transaction_id=t.ledger_id)<>(CASE WHEN t.fee_cents>0 THEN 3 ELSE 2 END)
   OR (t.fee_cents>0 AND NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id
                 AND tenant_id=t.tenant AND account_id=fee_account AND entry_type='DR' AND amount_cents=t.fee_cents))
   OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
                 AND account_id=cash AND entry_type='DR' AND amount_cents=t.cents-t.fee_cents)
   OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
                 AND account_id=capital AND entry_type='CR' AND amount_cents=t.cents) THEN
    RAISE EXCEPTION 'R105C415 readback denied';
  END IF;
  RETURN jsonb_build_object('result',outcome,'tenant_id',t.tenant,'operation_id',t.op,
   'obligation_id',t.obligation,'order_id',t.order_id,'payment_id',t.payment_id,
   'statement_reference',t.statement_ref,'statement_hash',t.statement_hash,'journal_reference',t.journal_ref,
   'gross_cents',t.cents,'fee_cents',t.fee_cents,'net_cents',t.cents-t.fee_cents,'receipt_id',t.receipt_id,'ledger_id',t.ledger_id);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c415_ci_post(uuid,varchar,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.r105c415_ci_post(uuid,varchar,text) TO frcaixinha_mp_financial_worker;

CREATE FUNCTION public.r105c417_ci_read(p_tenant uuid,p_op varchar,p_token text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
  t public.r105c415_ci_ticket%ROWTYPE;
  cash uuid; capital uuid; fee_account uuid;
BEGIN
  IF current_database()<>'frcaixinha_staging' OR session_user<>'frcaixinha_mp_financial_worker'
     OR current_setting('transaction_read_only')<>'on'
     OR p_tenant IS DISTINCT FROM 'ffffffff-0000-4000-8000-000000000011'::uuid
     OR p_token IS NULL OR length(p_token)<>64 OR p_token ~ '[^0-9a-f]' THEN
    RAISE EXCEPTION 'R105C417 read scope denied';
  END IF;
  SELECT * INTO t FROM public.r105c415_ci_ticket WHERE op=p_op;
  IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant
     OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
    RAISE EXCEPTION 'R105C417 read ticket denied';
  END IF;
  IF NOT t.consumed THEN RETURN NULL; END IF;
  SELECT id INTO STRICT cash FROM public.ledger_accounts
    WHERE tenant_id=t.tenant AND account_code='1.1.1' AND account_type='ASSET';
  SELECT id INTO STRICT capital FROM public.ledger_accounts
    WHERE tenant_id=t.tenant AND account_code='2.1.1' AND account_type='EQUITY';
  IF t.fee_cents>0 THEN
    SELECT id INTO STRICT fee_account FROM public.ledger_accounts
      WHERE tenant_id=t.tenant AND id=t.expense_id AND account_code='CI.PSP.FEE.419'
        AND account_type='EXPENSE';
    IF t.policy_hash IS DISTINCT FROM repeat('c',64)::char(64) THEN
      RAISE EXCEPTION 'R105C419 fee policy denied';
    END IF;
  END IF;
  -- Independent snapshot: do not invoke or reuse the writer.
  IF NOT EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging r
    JOIN public.mp_pix_settlement_evidence_staging e ON e.operation_id=r.operation_id
    JOIN public.ledger_transactions j ON j.id=r.ledger_transaction_id
    JOIN public.contributions c ON c.id=r.obligation_id
    JOIN public.mp_pix_collection_operations_staging p ON p.operation_id=r.operation_id
    WHERE r.id=t.receipt_id AND r.tenant_id=t.tenant AND r.membership_id=t.member
      AND r.operation_id=t.op AND r.obligation_id=t.obligation AND r.provider_order_id=t.order_id
      AND r.provider_payment_id=t.payment_id AND r.statement_reference=t.statement_ref
      AND r.amount_cents=t.cents AND r.ledger_transaction_id=t.ledger_id AND r.paid_at=t.settled_at
      AND e.id=t.evidence_id AND e.tenant_id=t.tenant AND e.collector_id=t.collector
      AND e.provider_payment_id=t.payment_id AND e.external_reference=t.external_ref
      AND e.gross_cents=t.cents AND e.net_cents=t.cents-t.fee_cents AND e.fee_cents=t.fee_cents
      AND e.statement_reference=t.statement_ref AND e.statement_external_evidence_hash=t.statement_hash
      AND e.provider_read_verified AND e.independent_settlement_verified AND e.confirmed_at=t.settled_at
      AND j.tenant_id=t.tenant AND j.reference_id=t.journal_ref
      AND c.tenant_id=t.tenant AND c.amount_paid=t.cents::numeric/100 AND c.payment_status='QUITADA'
      AND p.status='LIQUIDADO_CONCILIADO' AND p.tenant_id=t.tenant AND p.cycle_id=t.cycle
      AND p.membership_id=t.member AND p.obligation_id=t.obligation AND p.expected_collector_id=t.collector
      AND p.provider_order_id=t.order_id AND p.provider_payment_id=t.payment_id AND p.amount_cents=t.cents
      AND p.external_reference=t.external_ref AND p.terms_version=t.terms AND p.environment='HOMOLOGACAO'
      AND p.obligation_kind='CONTRIBUTION' AND p.loan_id IS NULL
      AND c.cycle_id=t.cycle AND c.membership_id=t.member AND c.amount_due=t.cents::numeric/100
      AND c.paid_at=t.settled_at AND j.transaction_date=t.settled_at)
   OR (SELECT count(*) FROM public.ledger_entries WHERE transaction_id=t.ledger_id)<>(CASE WHEN t.fee_cents>0 THEN 3 ELSE 2 END)
   OR (t.fee_cents>0 AND NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id
                 AND tenant_id=t.tenant AND account_id=fee_account AND entry_type='DR' AND amount_cents=t.fee_cents))
   OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
                 AND account_id=cash AND entry_type='DR' AND amount_cents=t.cents-t.fee_cents)
   OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
                 AND account_id=capital AND entry_type='CR' AND amount_cents=t.cents) THEN
    RAISE EXCEPTION 'R105C417 readback denied';
  END IF;
  RETURN jsonb_build_object('result','REPLAY','tenant_id',t.tenant,'operation_id',t.op,
   'obligation_id',t.obligation,'order_id',t.order_id,'payment_id',t.payment_id,
   'statement_reference',t.statement_ref,'statement_hash',t.statement_hash,'journal_reference',t.journal_ref,
   'gross_cents',t.cents,'fee_cents',t.fee_cents,'net_cents',t.cents-t.fee_cents,'receipt_id',t.receipt_id,'ledger_id',t.ledger_id);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c417_ci_read(uuid,varchar,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.r105c417_ci_read(uuid,varchar,text) TO frcaixinha_mp_financial_worker;
"""


def _dsn(name, role):
    for k,v in dict(GITHUB_ACTIONS="true",FRCAIXINHA_CI_ISOLATED="1",ENVIRONMENT="ci",
        PRODUCTION="BLOCKED",PIX_REAL="OFF",PAGAMENTOS_REAIS="OFF",ATIVACAO_REAL="OFF").items():
        if os.environ.get(k)!=v:
            raise RuntimeError("CI isolation required")
    url=os.environ[name]
    p=urlparse(url)
    if (p.scheme,p.hostname,p.port,p.username,p.path)!=("postgresql","127.0.0.1",5432,role,"/frcaixinha_staging"):
        raise RuntimeError("Disposable PostgreSQL required")
    return url


@pytest.mark.asyncio
@pytest.mark.parametrize('fee', [0, 300])
async def test_restricted_commit_lost_ack_and_replay(fee):
    # Separate synthetic ticket/function namespaces preserve the zero-fee trial.
    suffix = '_fee' if fee else ''
    def scoped_sql(sql):
        return (sql.replace('r105c415_ci_ticket','r105c415_ci_ticket'+suffix)
                   .replace('r105c415_ci_post','r105c415_ci_post'+suffix)
                   .replace('r105c417_ci_read','r105c417_ci_read'+suffix))
    admin=await asyncpg.connect(_dsn("CI_M5800_ADMIN_URL","postgres"))
    pool=await asyncpg.create_pool(_dsn("CI_M5800_WORKER_URL",WORKER),min_size=1,max_size=5)
    try:
        assert await admin.fetchval("SELECT current_database()='frcaixinha_staging' AND session_user='postgres' "
                                    "AND current_setting('server_version_num')::int/10000=18")
        fixture=await admin.fetchrow("SELECT cycle_id,membership_id FROM public.contributions "
                                     "WHERE tenant_id=$1 ORDER BY due_date LIMIT 1",TENANT)
        cycle,member=UUID(str(fixture["cycle_id"])),UUID(str(fixture["membership_id"]))
        obligation=uuid4()
        settled_at=AT.replace(month=10) if fee else AT
        expense = uuid4() if fee else None
        if fee:
            await admin.execute("INSERT INTO public.ledger_accounts(id,tenant_id,account_code,account_name,account_type) "
                                "VALUES($1,$2,'CI.PSP.FEE.419','Synthetic fee expense','EXPENSE')",expense,TENANT)
        await admin.execute("INSERT INTO public.contributions(id,tenant_id,cycle_id,membership_id,competence,due_date,amount_due) "
                            "VALUES($1,$2,$3,$4,$5,$6,150)",obligation,TENANT,cycle,member,
                            '2027-10' if fee else '2027-09', settled_at.date())
        ob=PaymentObligation(TENANT,cycle,member,obligation,ObligationKind.CONTRIBUTION,
                             15000,0,settled_at.date(),"policy-2027-ci","2002","HOMOLOGACAO")
        cmd=build_pix_command(ob)
        journal=StagingOrdersJournal(pool,tenant_id=TENANT,provider_account_id="2002")
        assert await journal.reserve_idempotent(cmd)=="NEW"
        checkout=OrdersPixCheckout(cmd.operation_id,"ORD01HRYFWNYRE1MR1E60MW3X0T6A" if fee else "ORD01HRYFWNYRE1MR1E60MW3X0T5A",
                                   "PAY01HRYFXQ53Q3JPEC48MYWMR6A" if fee else "PAY01HRYFXQ53Q3JPEC48MYWMR5A",15000,
                                   "action_required","waiting_transfer","SYNTHETIC-CI-ONLY",None,None)
        await journal.write_checkout(cmd,checkout)
        accounts=tuple(LockedAccount(UUID(str(a["id"])),UUID(str(a["tenant_id"])),a["account_code"],a["account_type"])
            for a in await admin.fetch("SELECT id,tenant_id,account_code,account_type FROM public.ledger_accounts WHERE tenant_id=$1",TENANT))
        report=OrdersReadReport(checkout.order_id,checkout.payment_id,"processed","accredited","processed","accredited",True,True)
        st=AuthenticatedSettlementRow(TENANT,"2002",checkout.order_id,checkout.payment_id,cmd.external_reference,
            "R105C419-SYNTHETIC-FEE" if fee else "R105C415-SYNTHETIC-COMMIT","e"*64,"BRL",15000,fee,15000-fee,"SETTLED",settled_at,settled_at,True,True,True)
        binding=SyntheticPspFeeBinding(TENANT,'2002',ob.terms_version,expense,'c'*64) if fee else None
        candidate=prepare_locked_posting(command=cmd,locked=LockedReceivable(cmd,checkout,"AGUARDANDO_PROVEDOR",(),
                                    False,False,accounts,fee_binding=binding),report=report,statement=st)
        plan=candidate.journal
        assert plan.net_cents==15000-fee and plan.fee_cents==fee
        receipt,ledger,evidence=uuid4(),uuid4(),uuid4()
        token=uuid4().hex+uuid4().hex
        async with admin.transaction():
            await admin.execute(scoped_sql(DDL))
            await admin.execute(scoped_sql("INSERT INTO public.r105c415_ci_ticket"
                "(op,tenant,cycle,member,obligation,collector,external_ref,order_id,payment_id,terms,cents,"
                "token_hash,statement_ref,statement_hash,journal_ref,settled_at,receipt_id,ledger_id,evidence_id,fee_cents,expense_id,policy_hash)"
                "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,15000,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)"),
                cmd.operation_id,TENANT,cycle,member,obligation,"2002",cmd.external_reference,checkout.order_id,
                checkout.payment_id,ob.terms_version,sha256(token.encode()).digest(),st.statement_reference,
                st.statement_source_hash,plan.journal_reference,settled_at,receipt,ledger,evidence,fee,expense,'c'*64 if fee else None)
        call=scoped_sql("SELECT public.r105c415_ci_post($1,$2,$3)")
        read_call=scoped_sql("SELECT public.r105c417_ci_read($1,$2,$3)")
        async def read_committed():
            # A different physical session is required during the in-flight trial.
            # The read-only transaction cannot call a path that consumes a ticket.
            async with pool.acquire() as reader:
                async with reader.transaction(readonly=True):
                    assert await reader.fetchval("SHOW transaction_read_only")=="on"
                    raw = await reader.fetchval(read_call,TENANT,cmd.operation_id,token)
                    return None if raw is None else json.loads(raw)
        scope=MemberReceivableScope(TENANT,cycle,member,obligation,ObligationKind.CONTRIBUTION,
            None,"TENANT_MEMBER",True,True,True)
        async def member_snapshot():
            return (await read_committed(),)
        pending=await project_ci_member_receipts(scope,((cmd,candidate),),member_snapshot)
        assert pending["status"]=="PENDENTE" and pending["receipts"]==[] and pending["paid_cents"]==0
        for wrong in (replace(scope,member_id=uuid4()),replace(scope,cycle_id=uuid4()),replace(scope,role="TENANT_ADMIN")):
            with pytest.raises(FinancialOperationBlocked):
                await project_ci_member_receipts(wrong,((cmd,candidate),),member_snapshot)
        assert await confirm_durable_ci_receipt(plan,read_committed) is None
        if fee:
            # The privileged fixture issuer changes only the synthetic policy;
            # neither the worker nor the request can supply an expense account.
            await admin.execute(scoped_sql("UPDATE public.r105c415_ci_ticket SET policy_hash=$1 WHERE op=$2"),
                                "d"*64,cmd.operation_id)
            async with pool.acquire() as c:
                with pytest.raises(asyncpg.RaiseError,match="fee policy denied"):
                    await c.fetchval(call,TENANT,cmd.operation_id,token)
            await admin.execute(scoped_sql("UPDATE public.r105c415_ci_ticket SET policy_hash=$1 WHERE op=$2"),
                                "c"*64,cmd.operation_id)
            assert await confirm_durable_ci_receipt(plan,read_committed) is None
        assert not await admin.fetchval(scoped_sql("SELECT has_function_privilege('frcaixinha_mp_webhook_ingest',"
            "'public.r105c417_ci_read(uuid,character varying,text)','EXECUTE')"))
        async with pool.acquire() as c:
            with pytest.raises(asyncpg.RaiseError):
                await c.fetchval(read_call,TENANT,cmd.operation_id,token)
            with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
                async with c.transaction(readonly=True):
                    await c.fetchval(call,TENANT,cmd.operation_id,token)
            async with c.transaction(readonly=True):
                # Separate transactions for errors (PG aborts a failed transaction).
                assert await c.fetchval(read_call,TENANT,cmd.operation_id,token) is None
            with pytest.raises(asyncpg.RaiseError):
                async with c.transaction(readonly=True):
                    await c.fetchval(read_call,TENANT,cmd.operation_id,"0"*64)
            with pytest.raises(asyncpg.RaiseError):
                async with c.transaction(readonly=True):
                    await c.fetchval(read_call,uuid4(),cmd.operation_id,token)
        assert not await admin.fetchval(scoped_sql("SELECT has_function_privilege('frcaixinha_mp_webhook_ingest',"
            "'public.r105c415_ci_post(uuid,character varying,text)','EXECUTE')"))
        with pytest.raises(asyncpg.RaiseError):
            await admin.fetchval(call,TENANT,cmd.operation_id,token)
        async with pool.acquire() as c:
            assert await c.fetchval("SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname=current_user")
            for table in ("ledger_entries","mp_pix_receipts_staging","r105c415_ci_ticket"):
                assert not await c.fetchval("SELECT has_table_privilege(current_user,$1,'INSERT')",scoped_sql("public."+table))
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.fetchval(scoped_sql("SELECT count(*) FROM public.r105c415_ci_ticket"))
            with pytest.raises(asyncpg.RaiseError):
                await c.fetchval(call,TENANT,cmd.operation_id,"0"*64)
            with pytest.raises(asyncpg.RaiseError):
                await c.fetchval(call,uuid4(),cmd.operation_id,token)
            # The function returned a valid ACK, but outer rollback must undo
            # all rows AND ticket consumption.
            with pytest.raises(RuntimeError,match="synthetic rollback"):
                async with c.transaction():
                    ack=verify_synthetic_commit_ack(plan,json.loads(await c.fetchval(call,TENANT,cmd.operation_id,token)))
                    assert ack.result=="POSTED"
                    # PostgreSQL MVCC: another session cannot see uncommitted
                    # ticket consumption or receipts, even with valid token.
                    assert await confirm_durable_ci_receipt(plan,read_committed,provisional=ack) is None
                    raise RuntimeError("synthetic rollback")
        assert not await admin.fetchval(scoped_sql("SELECT consumed FROM public.r105c415_ci_ticket WHERE op=$1"),cmd.operation_id)
        assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.ledger_transactions WHERE id=$1)",ledger)
        assert await admin.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==0
        assert await confirm_durable_ci_receipt(plan,read_committed) is None
        async def execute():
            async with pool.acquire() as c:
                async with c.transaction():
                    raw=await c.fetchval(call,TENANT,cmd.operation_id,token)
                    ack=verify_synthetic_commit_ack(plan,json.loads(raw))
                return ack
        # Two concurrent calls to the same ticket can commit only one posting.
        results=await asyncio.gather(execute(),execute())
        assert sorted(x.result for x in results)==["POSTED","REPLAY"]
        assert all(x.receipt_id==receipt and x.ledger_id==ledger and not x.production_authorized for x in results)
        durable=await confirm_durable_ci_receipt(plan,read_committed,provisional=results[0])
        assert durable.receipt_id==receipt and durable.ledger_id==ledger
        assert durable.synthetic_ci_only and not durable.production_authorized
        assert (durable.gross_cents,durable.fee_cents,durable.net_cents)==(15000,fee,15000-fee)
        panel=await project_ci_member_receipts(scope,((cmd,candidate),),member_snapshot)
        assert panel["status"]=="QUITADA" and panel["remaining_cents"]==0
        assert panel["source"]=="SYNTHETIC_CI_ONLY" and panel["production_authorized"] is False
        assert panel["receipts"]==[dict(receipt_id=str(receipt),operation_id=cmd.operation_id,ledger_id=str(ledger),
            gross_cents=15000,fee_cents=fee,net_cents=15000-fee,capital_cents=15000,
            principal_cents=0,interest_cents=0,mora_cents=0,fine_cents=0,paid_after_cents=15000,remaining_after_cents=0)]
        async def inconsistent_fee():
            raw=await read_committed()
            return dict(raw,fee_cents=fee+1,net_cents=15000-fee-1)
        with pytest.raises(FinancialOperationBlocked):
            await confirm_durable_ci_receipt(plan,inconsistent_fee)
        async def wrong_identity():
            raw=await read_committed()
            return dict(raw,receipt_id=str(uuid4()))
        with pytest.raises(FinancialOperationBlocked):
            await confirm_durable_ci_receipt(plan,wrong_identity,provisional=results[0])
        async def forged_write_ack():
            raw=await read_committed()
            return dict(raw,result="POSTED")
        with pytest.raises(FinancialOperationBlocked):
            await confirm_durable_ci_receipt(plan,forged_write_ack)
        # Discard initial results (lost response model); reconnect and read back.
        async with pool.acquire() as c:
            raw=await c.fetchval(call,TENANT,cmd.operation_id,token)
        replay=verify_synthetic_commit_ack(plan,json.loads(raw))
        assert replay.result=="REPLAY" and replay.receipt_id==receipt and replay.ledger_id==ledger
        modified=json.loads(raw)
        modified["gross_cents"]=14999
        with pytest.raises(FinancialOperationBlocked):
            verify_synthetic_commit_ack(plan,modified)
        assert await admin.fetchval(scoped_sql("SELECT consumed FROM public.r105c415_ci_ticket WHERE op=$1"),cmd.operation_id)
        assert await admin.fetchval("SELECT count(*) FROM public.mp_pix_receipts_staging WHERE operation_id=$1",cmd.operation_id)==1
        assert await admin.fetchval("SELECT count(*) FROM public.ledger_entries WHERE transaction_id=$1",ledger)==(3 if fee else 2)
        actual=await admin.fetch("SELECT account_id,entry_type,amount_cents FROM public.ledger_entries WHERE transaction_id=$1",ledger)
        assert sorted((str(x["account_id"]),x["entry_type"],x["amount_cents"]) for x in actual)==sorted(
            (str(i),side,n) for i,side,n in candidate.lines)
        assert await admin.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",obligation)==150
        # Revoke trial interface in the same disposable database. Its committed
        # synthetic financial rows remain for audit until the CI container dies.
        await admin.execute(scoped_sql("REVOKE EXECUTE ON FUNCTION public.r105c415_ci_post(uuid,varchar,text) FROM frcaixinha_mp_financial_worker"))
        async with pool.acquire() as c:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.fetchval(call,TENANT,cmd.operation_id,token)
        # Recover lost response without any write permission or provisional ACK.
        recovered=await confirm_durable_ci_receipt(plan,read_committed)
        assert recovered==durable
        await admin.execute(scoped_sql("REVOKE EXECUTE ON FUNCTION public.r105c417_ci_read(uuid,varchar,text) FROM frcaixinha_mp_financial_worker"))
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await confirm_durable_ci_receipt(plan,read_committed)
    finally:
        await pool.close()
        await admin.close()
