"""R105C410: rollback-only exercise on actual CI ledger and receipt tables.

The disposable test harness uses postgres, not the runtime worker. No new
role, grant, SQL migration or production posting capability is introduced.
"""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import os
from urllib.parse import urlparse
from uuid import UUID, uuid4

import asyncpg
import pytest

from app.mp_orders_api import OrdersPixCheckout, OrdersReadReport
from app.mp_orders_settlement import AuthenticatedSettlementRow
from app.pix_automation_contract import (
    FinancialOperationBlocked, LoanDueComponents, ObligationKind,
    PaymentObligation, PixPaymentCommand, build_pix_command,
)
from app.r105c410_locked_posting import LockedAccount, LockedReceivable, prepare_locked_posting

OP = "P_" + "a"*32
TENANT = UUID("ffffffff-0000-4000-8000-000000000011")
AT = datetime(2027, 1, 10, tzinfo=timezone.utc)


def _dsn():
    for k, v in dict(GITHUB_ACTIONS="true", FRCAIXINHA_CI_ISOLATED="1",
                     ENVIRONMENT="ci", PRODUCTION="BLOCKED", PIX_REAL="OFF",
                     PAGAMENTOS_REAIS="OFF", ATIVACAO_REAL="OFF").items():
        if os.environ.get(k) != v:
            raise RuntimeError("CI isolation required")
    url = os.environ["CI_M5800_ADMIN_URL"]
    p = urlparse(url)
    if (p.scheme,p.hostname,p.port,p.username,p.path) != (
        "postgresql","127.0.0.1",5432,"postgres","/frcaixinha_staging"):
        raise RuntimeError("Disposable PostgreSQL required")
    return url


async def _identity(c):
    r = await c.fetchrow("SELECT current_database() AS db, session_user AS usr, "
                         "current_setting('server_version_num')::int AS ver, "
                         "current_setting('is_superuser') AS super")
    assert (r["db"],r["usr"],r["ver"]//10000,r["super"]) == (
        "frcaixinha_staging","postgres",18,"on")


@pytest.mark.asyncio
async def test_real_tables_lock_balanced_receipt_rollback():
    c = await asyncpg.connect(_dsn())
    other = await asyncpg.connect(_dsn())
    try:
        await _identity(c)
        await _identity(other)
        assert not await c.fetchval("SELECT has_table_privilege('frcaixinha_mp_financial_worker',"
                                    "'public.ledger_entries','INSERT')")
        assert not await c.fetchval("SELECT has_table_privilege('frcaixinha_mp_financial_worker',"
                                    "'public.mp_pix_receipts_staging','INSERT')")
        tables = ("ledger_transactions","ledger_entries","mp_pix_receipts_staging",
                  "mp_pix_settlement_evidence_staging")
        async def counts():
            return [await c.fetchval("SELECT count(*) FROM public."+t) for t in tables]
        before = await counts()
        tx = c.transaction(isolation="serializable")
        await tx.start()
        try:
            op = await c.fetchrow("SELECT * FROM public.mp_pix_collection_operations_staging "
                                  "WHERE operation_id=$1 AND tenant_id=$2 FOR UPDATE",OP,TENANT)
            row = await c.fetchrow("SELECT * FROM public.contributions "
                                   "WHERE id=$1 AND tenant_id=$2 FOR UPDATE",op["obligation_id"],TENANT)
            assert row["membership_id"] == op["membership_id"] and row["cycle_id"] == op["cycle_id"]
            assert row["payment_status"] == "PENDENTE"
            with pytest.raises(asyncpg.LockNotAvailableError):
                await other.fetchrow("SELECT id FROM public.contributions WHERE id=$1 FOR UPDATE NOWAIT",row["id"])
            # asyncpg UUID values can use a driver-specific type. Normalize only
            # database IDs at the adapter boundary; the domain keeps exact UUID checks.
            ob = PaymentObligation(TENANT,UUID(str(row["cycle_id"])),
                UUID(str(row["membership_id"])),UUID(str(row["id"])),
                ObligationKind.CONTRIBUTION,int(row["amount_due"]*100),int(row["amount_paid"]*100),
                row["due_date"],op["terms_version"],op["expected_collector_id"],op["environment"])
            command = PixPaymentCommand(ob,op["amount_cents"],OP,op["external_reference"],
                                        op["idempotency_key"],op["attempt"])
            co = OrdersPixCheckout(OP,op["provider_order_id"],op["provider_payment_id"],
                op["amount_cents"],"action_required","waiting_transfer",op["qr_code"],
                op["qr_code_base64"],op["ticket_url"])
            accounts = tuple(LockedAccount(UUID(str(a["id"])),UUID(str(a["tenant_id"])),
                                           a["account_code"],a["account_type"])
                for a in await c.fetch("SELECT id,tenant_id,account_code,account_type "
                                      "FROM public.ledger_accounts WHERE tenant_id=$1 FOR UPDATE",TENANT))
            holds = tuple(r["reason_code"] for r in await c.fetch(
                "SELECT reason_code FROM public.mp_orders_reconciliation_holds_staging "
                "WHERE tenant_id=$1 AND operation_id=$2",TENANT,OP))
            re = await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=$1)",OP)
            ev = await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_settlement_evidence_staging WHERE operation_id=$1)",OP)
            locked = LockedReceivable(command,co,op["status"],holds,re,ev,accounts)
            report = OrdersReadReport(co.order_id,co.payment_id,"processed","accredited",
                                      "processed","accredited",True,True)
            statement = AuthenticatedSettlementRow(TENANT,ob.provider_account_id,co.order_id,co.payment_id,
                command.external_reference,"R105C410-SYNTHETIC-ONLY","b"*64,"BRL",
                15000,0,15000,"SETTLED",AT,AT,True,True,True)
            def prepare(s=locked,st=statement,r=report):
                return prepare_locked_posting(command=command,locked=s,report=r,statement=st)
            p = prepare()
            assert (p.new_paid_cents,p.remaining_cents)==(15000,0)
            assert not p.ready_for_database_commit and not p.financial_effect_applied
            for change in (dict(holds=("BANK_MISSING",)),dict(receipt_exists=True),
                           dict(evidence_exists=True),dict(operation_status="PENDENTE"),
                           dict(accounts=()),dict(accounts=accounts+accounts[:1]),
                           dict(accounts=(replace(accounts[0],tenant_id=uuid4()),)+accounts[1:])):
                with pytest.raises(FinancialOperationBlocked):
                    prepare(replace(locked,**change))
            with pytest.raises(FinancialOperationBlocked):
                prepare(st=replace(statement,fee_cents=300,net_cents=14700))
            with pytest.raises(FinancialOperationBlocked):
                prepare(r=replace(report,payment_id="PAYOTHER012345678901"))
            # Contractual allocation of an independently locked installment.
            loan, installment = uuid4(),uuid4()
            loan_ob = replace(ob,kind=ObligationKind.LOAN_INSTALLMENT,obligation_id=installment,loan_id=loan)
            lc = build_pix_command(loan_ob,requested_cents=10000)
            due = LoanDueComponents(installment,TENANT,loan,2000,500,500,12000)
            ls = replace(locked,command=lc,checkout=replace(co,operation_id=lc.operation_id,amount_cents=10000),
                         loan_due=due)
            st = replace(statement,external_reference=lc.external_reference,gross_cents=10000,net_cents=10000)
            lp = prepare_locked_posting(command=lc,locked=ls,report=report,statement=st)
            a = lp.loan_allocation
            assert (a.paid_interest,a.paid_mora,a.paid_fine,a.paid_principal,lp.remaining_cents)==(2000,500,500,7000,5000)
            with pytest.raises(FinancialOperationBlocked):
                prepare_locked_posting(command=lc,locked=replace(ls,loan_due=replace(due,loan_id=uuid4())),
                                       report=report,statement=st)
            # Failure after provisional update must roll back to savepoint.
            with pytest.raises(RuntimeError,match="synthetic failure"):
                async with c.transaction():
                    await c.execute("UPDATE public.contributions SET amount_paid=150 WHERE id=$1",row["id"])
                    raise RuntimeError("synthetic failure")
            assert await c.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",row["id"])==Decimal(0)
            lid,eid,rid = uuid4(),uuid4(),uuid4()
            await c.execute("INSERT INTO public.ledger_transactions(id,tenant_id,transaction_date,description,reference_id) "
                            "VALUES($1,$2,$3,'R105C410 synthetic rollback',$4)",lid,TENANT,AT,p.journal.journal_reference)
            for aid,side,cents in p.lines:
                await c.execute("INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents) "
                                "VALUES($1,$2,$3,$4,$5)",TENANT,lid,aid,side,cents)
            await c.execute("INSERT INTO public.mp_pix_settlement_evidence_staging"
                "(id,operation_id,tenant_id,provider_payment_id,collector_id,external_reference,"
                "gross_cents,fee_cents,net_cents,statement_reference,statement_external_evidence_hash,"
                "provider_read_verified,independent_settlement_verified,confirmed_at)"
                "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,true,true,$12)",
                eid,OP,TENANT,co.payment_id,ob.provider_account_id,command.external_reference,
                15000,0,15000,statement.statement_reference,statement.statement_source_hash,AT)
            sql = ("INSERT INTO public.mp_pix_receipts_staging"
                   "(id,tenant_id,membership_id,operation_id,provider_payment_id,provider_order_id,"
                   "statement_reference,obligation_id,amount_cents,ledger_transaction_id,paid_at)"
                   "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)")
            args = (TENANT,ob.member_id,OP,co.payment_id,co.order_id,statement.statement_reference,
                    ob.obligation_id,p.journal.gross_cents,lid,AT)
            await c.execute(sql,rid,*args)
            await c.execute("UPDATE public.contributions SET amount_paid=$1,payment_status='QUITADA',paid_at=$2 "
                            "WHERE id=$3 AND tenant_id=$4",Decimal(p.new_paid_cents)/100,AT,ob.obligation_id,TENANT)
            await c.execute("UPDATE public.mp_pix_collection_operations_staging SET status='LIQUIDADO_CONCILIADO' "
                            "WHERE operation_id=$1 AND tenant_id=$2",OP,TENANT)
            await c.execute("SET CONSTRAINTS ALL IMMEDIATE")
            readback = await c.fetchrow("SELECT r.amount_cents,r.ledger_transaction_id,c.amount_paid,c.payment_status,o.status "
                "FROM public.mp_pix_receipts_staging r JOIN public.contributions c ON c.id=r.obligation_id "
                "JOIN public.mp_pix_collection_operations_staging o ON o.operation_id=r.operation_id "
                "WHERE r.id=$1 AND r.tenant_id=$2",rid,TENANT)
            assert (readback["amount_cents"],UUID(str(readback["ledger_transaction_id"])),
                    readback["amount_paid"],readback["payment_status"],readback["status"]) == (
                        15000,lid,Decimal(150),"QUITADA","LIQUIDADO_CONCILIADO")
            actual = await c.fetch("SELECT account_id,entry_type,amount_cents FROM public.ledger_entries WHERE transaction_id=$1",lid)
            assert set((UUID(str(x["account_id"])),x["entry_type"],x["amount_cents"])
                       for x in actual)==set(p.lines)
            with pytest.raises(asyncpg.UniqueViolationError):
                async with c.transaction():
                    await c.execute(sql,uuid4(),*args)
            assert await counts()==[before[0]+1,before[1]+2,before[2]+1,before[3]+1]
        finally:
            await tx.rollback()
        assert await counts()==before
        assert await c.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",row["id"])==Decimal(0)
        assert await c.fetchval("SELECT status FROM public.mp_pix_collection_operations_staging WHERE operation_id=$1",OP)=="AGUARDANDO_PROVEDOR"
    finally:
        await other.close()
        await c.close()
