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
from app.r105c410_locked_posting import (
    LockedAccount, LockedReceivable, SyntheticPspFeeBinding, prepare_locked_posting,
)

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
@pytest.mark.parametrize("fee",[0,300])
async def test_real_tables_lock_balanced_receipt_rollback(fee):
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
            expense = None
            if fee:
                expense = uuid4()
                await c.execute("INSERT INTO public.ledger_accounts(id,tenant_id,account_code,account_name,account_type) "
                                "VALUES($1,$2,\'CI.PSP.FEE\',\'Synthetic fee expense\',\'EXPENSE\')",expense,TENANT)
            accounts = tuple(LockedAccount(UUID(str(a["id"])),UUID(str(a["tenant_id"])),
                                           a["account_code"],a["account_type"])
                for a in await c.fetch("SELECT id,tenant_id,account_code,account_type "
                                      "FROM public.ledger_accounts WHERE tenant_id=$1 FOR UPDATE",TENANT))
            holds = tuple(r["reason_code"] for r in await c.fetch(
                "SELECT reason_code FROM public.mp_orders_reconciliation_holds_staging "
                "WHERE tenant_id=$1 AND operation_id=$2",TENANT,OP))
            re = await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=$1)",OP)
            ev = await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_settlement_evidence_staging WHERE operation_id=$1)",OP)
            fee_binding = (SyntheticPspFeeBinding(TENANT,ob.provider_account_id,ob.terms_version,
                                                  expense,"c"*64) if fee else None)
            locked = LockedReceivable(command,co,op["status"],holds,re,ev,accounts,
                                      fee_binding=fee_binding)
            report = OrdersReadReport(co.order_id,co.payment_id,"processed","accredited",
                                      "processed","accredited",True,True)
            statement = AuthenticatedSettlementRow(TENANT,ob.provider_account_id,co.order_id,co.payment_id,
                command.external_reference,"R105C410-SYNTHETIC-ONLY","b"*64,"BRL",
                15000,fee,15000-fee,"SETTLED",AT,AT,True,True,True)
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
                prepare(s=replace(locked,fee_binding=None),st=replace(statement,fee_cents=300,net_cents=14700))
            if fee:
                assert p.fee_policy_sha256=="c"*64 and (expense,"DR",fee) in p.lines
                assert p.journal.net_cents==14700 and p.new_paid_cents==15000
                for bad in (replace(fee_binding,tenant_id=uuid4()),
                            replace(fee_binding,provider_account_id="9999"),
                            replace(fee_binding,terms_version="different-policy"),
                            replace(fee_binding,policy_sha256="not-a-hash"),
                            replace(fee_binding,source="PRODUCTION"),
                            replace(fee_binding,expense_account_id=uuid4()),
                            replace(fee_binding,expense_account_id=next(a.id for a in accounts if a.kind=="EQUITY"))):
                    with pytest.raises(FinancialOperationBlocked):
                        prepare(s=replace(locked,fee_binding=bad))
            with pytest.raises(FinancialOperationBlocked):
                prepare(r=replace(report,payment_id="PAYOTHER012345678901"))
            # Contractual allocation of an independently locked installment.
            loan, installment = uuid4(),uuid4()
            loan_ob = replace(ob,kind=ObligationKind.LOAN_INSTALLMENT,obligation_id=installment,loan_id=loan)
            lc = build_pix_command(loan_ob,requested_cents=10000)
            due = LoanDueComponents(installment,TENANT,loan,2000,500,500,12000)
            ls = replace(locked,command=lc,checkout=replace(co,operation_id=lc.operation_id,amount_cents=10000),
                         loan_due=due)
            st = replace(statement,external_reference=lc.external_reference,gross_cents=10000,fee_cents=0,net_cents=10000)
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
                15000,fee,15000-fee,statement.statement_reference,statement.statement_source_hash,AT)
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
            assert await counts()==[before[0]+1,before[1]+len(p.lines),before[2]+1,before[3]+1]
            assert tuple((await c.fetchrow("SELECT gross_cents,fee_cents,net_cents "
                           "FROM public.mp_pix_settlement_evidence_staging WHERE id=$1",eid)).values()) == (15000,fee,15000-fee)
        finally:
            await tx.rollback()
        assert await counts()==before
        if expense is not None:
            assert not await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.ledger_accounts WHERE id=$1)",expense)
        assert await c.fetchval("SELECT amount_paid FROM public.contributions WHERE id=$1",row["id"])==Decimal(0)
        assert await c.fetchval("SELECT status FROM public.mp_pix_collection_operations_staging WHERE operation_id=$1",OP)=="AGUARDANDO_PROVEDOR"
    finally:
        await other.close()
        await c.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('gross', [10000, 15000])
async def test_real_installment_partial_receipt_and_loan_payment_rollback(gross):
    """Only synthetic fixtures inside one rollback-only transaction."""
    remaining=15000-gross
    new_status="PARCIAL" if remaining else "QUITADA"
    payment_type="PARCIAL" if remaining else "REGULAR"
    c = await asyncpg.connect(_dsn())
    try:
        await _identity(c)
        before = await c.fetchval("SELECT count(*) FROM public.loan_payments")
        tx = c.transaction(isolation="serializable")
        await tx.start()
        try:
            fixture = await c.fetchrow("SELECT cycle_id,membership_id FROM public.contributions "
                                       "WHERE tenant_id=$1 ORDER BY due_date LIMIT 1",TENANT)
            cycle,member = UUID(str(fixture["cycle_id"])),UUID(str(fixture["membership_id"]))
            policy,loan,installment = uuid4(),uuid4(),uuid4()
            await c.execute("INSERT INTO public.policies(id,tenant_id,cycle_id,contribution_per_quota) "
                            "VALUES($1,$2,$3,150)",policy,TENANT,cycle)
            await c.execute("INSERT INTO public.loans(id,tenant_id,cycle_id,borrower_membership_id,policy_id,"
                            "principal,monthly_rate,term_months,monthly_payment,last_payment,total_interest,status,disbursed_at)"
                            "VALUES($1,$2,$3,$4,$5,$6,0.1538,$7,150,150,$8,'DESEMBOLSADO',$9)",
                            loan,TENANT,cycle,member,policy,130 if remaining else 260,
                            1 if remaining else 2,20 if remaining else 40,AT)
            await c.execute("INSERT INTO public.loan_installments(id,tenant_id,loan_id,installment_number,due_date,"
                            "principal_due,interest_due,total_due) VALUES($1,$2,$3,1,$4,130,20,150)",
                            installment,TENANT,loan,AT.date())
            # Full first installment is not a full loan settlement: second stays open.
            second=uuid4() if not remaining else None
            if second:
                await c.execute("INSERT INTO public.loan_installments(id,tenant_id,loan_id,installment_number,due_date,"
                                "principal_due,interest_due,total_due) VALUES($1,$2,$3,2,$4,130,20,150)",
                                second,TENANT,loan,AT.date().replace(month=2))
            row = await c.fetchrow("SELECT i.*,l.borrower_membership_id,l.cycle_id,l.status AS loan_status "
                "FROM public.loan_installments i JOIN public.loans l ON l.id=i.loan_id "
                "WHERE i.id=$1 AND i.tenant_id=$2 AND l.tenant_id=$2 FOR UPDATE OF i,l",installment,TENANT)
            assert row["loan_status"]=="DESEMBOLSADO" and row["status"]=="PENDENTE"
            assert UUID(str(row["borrower_membership_id"]))==member and UUID(str(row["cycle_id"]))==cycle
            due = LoanDueComponents(installment,TENANT,loan,
                int((row["interest_due"]-row["paid_interest"])*100),0,0,
                int((row["principal_due"]-row["paid_principal"])*100))
            ob = PaymentObligation(TENANT,cycle,member,installment,ObligationKind.LOAN_INSTALLMENT,
                due.total,0,row["due_date"],"policy-2027-ci","2002","HOMOLOGACAO",loan_id=loan)
            cmd = build_pix_command(ob,requested_cents=gross)
            # Reservation fixture is not a runtime writer; M5800 proves the
            # restricted reservation adapter separately.
            order,payment = "ORD01HRYFWNYRE1MR1E60MW3X0T4A","PAY01HRYFXQ53Q3JPEC48MYWMR4A"
            await c.execute("INSERT INTO public.mp_pix_collection_operations_staging"
                "(operation_id,tenant_id,cycle_id,membership_id,obligation_id,obligation_kind,loan_id,"
                "amount_cents,attempt,external_reference,idempotency_key,expected_collector_id,"
                "terms_version,environment,status,provider_order_id,provider_payment_id,qr_code)"
                "VALUES($1,$2,$3,$4,$5,'LOAN_INSTALLMENT',$6,$7,$8,$9,$10,$11,$12,'HOMOLOGACAO',"
                "'AGUARDANDO_PROVEDOR',$13,$14,'SYNTHETIC-ROLLBACK-ONLY')",
                cmd.operation_id,TENANT,cycle,member,installment,loan,cmd.amount_cents,cmd.attempt,
                cmd.external_reference,cmd.idempotency_key,ob.provider_account_id,ob.terms_version,order,payment)
            op = await c.fetchrow("SELECT * FROM public.mp_pix_collection_operations_staging "
                                  "WHERE operation_id=$1 AND tenant_id=$2 FOR UPDATE",cmd.operation_id,TENANT)
            co = OrdersPixCheckout(op["operation_id"],op["provider_order_id"],op["provider_payment_id"],
                                    op["amount_cents"],"action_required","waiting_transfer",op["qr_code"],None,None)
            accounts = tuple(LockedAccount(UUID(str(a["id"])),UUID(str(a["tenant_id"])),a["account_code"],a["account_type"])
                for a in await c.fetch("SELECT id,tenant_id,account_code,account_type FROM public.ledger_accounts "
                                      "WHERE tenant_id=$1 FOR UPDATE",TENANT))
            locked = LockedReceivable(cmd,co,op["status"],(),False,False,accounts,loan_due=due)
            report = OrdersReadReport(order,payment,"processed","accredited","processed","accredited",True,True)
            st = AuthenticatedSettlementRow(TENANT,ob.provider_account_id,order,payment,cmd.external_reference,
                "R105C413-SYNTHETIC-LOAN","d"*64,"BRL",gross,0,gross,"SETTLED",AT,AT,True,True,True)
            p = prepare_locked_posting(command=cmd,locked=locked,report=report,statement=st)
            a = p.loan_allocation
            assert (a.paid_interest,a.paid_principal,p.remaining_cents)==(2000,gross-2000,remaining)
            assert not p.ready_for_database_commit
            ledger,evidence,receipt,loanpay = uuid4(),uuid4(),uuid4(),uuid4()
            await c.execute("INSERT INTO public.ledger_transactions(id,tenant_id,transaction_date,description,reference_id) "
                            "VALUES($1,$2,$3,'R105C413 synthetic loan partial rollback',$4)",
                            ledger,TENANT,AT,p.journal.journal_reference)
            for aid,side,cents in p.lines:
                await c.execute("INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents) "
                                "VALUES($1,$2,$3,$4,$5)",TENANT,ledger,aid,side,cents)
            await c.execute("INSERT INTO public.mp_pix_settlement_evidence_staging"
                "(id,operation_id,tenant_id,provider_payment_id,collector_id,external_reference,gross_cents,"
                "fee_cents,net_cents,statement_reference,statement_external_evidence_hash,provider_read_verified,"
                "independent_settlement_verified,confirmed_at) VALUES($1,$2,$3,$4,$5,$6,$7,0,$7,$8,$9,true,true,$10)",
                evidence,cmd.operation_id,TENANT,payment,ob.provider_account_id,cmd.external_reference,
                gross,st.statement_reference,st.statement_source_hash,AT)
            await c.execute("INSERT INTO public.mp_pix_receipts_staging"
                "(id,tenant_id,membership_id,operation_id,provider_payment_id,provider_order_id,statement_reference,"
                "obligation_id,amount_cents,interest_cents,mora_cents,fine_cents,principal_cents,ledger_transaction_id,paid_at)"
                "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)",
                receipt,TENANT,member,cmd.operation_id,payment,order,st.statement_reference,installment,gross,
                a.paid_interest,a.paid_mora,a.paid_fine,a.paid_principal,ledger,AT)
            await c.execute("INSERT INTO public.loan_payments(id,tenant_id,loan_id,installment_id,amount_paid,"
                "allocated_interest,allocated_principal,payment_type,payment_date) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)",
                loanpay,TENANT,loan,installment,Decimal(gross)/100,Decimal(a.paid_interest)/100,Decimal(a.paid_principal)/100,payment_type,AT)
            await c.execute("UPDATE public.loan_installments SET paid_interest=$1,paid_principal=$2,status=$3,paid_at=$4 "
                "WHERE id=$5 AND tenant_id=$6",Decimal(a.paid_interest)/100,Decimal(a.paid_principal)/100,new_status,AT,installment,TENANT)
            await c.execute("UPDATE public.mp_pix_collection_operations_staging SET status='LIQUIDADO_CONCILIADO' "
                            "WHERE operation_id=$1 AND tenant_id=$2",cmd.operation_id,TENANT)
            await c.execute("SET CONSTRAINTS ALL IMMEDIATE")
            readback = await c.fetchrow("SELECT i.paid_interest,i.paid_principal,i.status,"
                "i.total_due-i.paid_interest-i.paid_principal AS remaining,l.status AS loan_status,"
                "r.interest_cents,r.principal_cents,r.amount_cents,p.amount_paid "
                "FROM public.loan_installments i JOIN public.loans l ON l.id=i.loan_id "
                "JOIN public.mp_pix_receipts_staging r ON r.obligation_id=i.id "
                "JOIN public.loan_payments p ON p.installment_id=i.id "
                "WHERE i.id=$1 AND i.tenant_id=$2 AND p.id=$3",installment,TENANT,loanpay)
            assert tuple(readback.values())==(Decimal(20),Decimal(gross-2000)/100,new_status,Decimal(remaining)/100,
                "DESEMBOLSADO",2000,gross-2000,gross,Decimal(gross)/100)
            if second:
                assert await c.fetchval("SELECT status FROM public.loan_installments WHERE id=$1",second)=="PENDENTE"
            actual = await c.fetch("SELECT account_id,entry_type,amount_cents FROM public.ledger_entries "
                                   "WHERE transaction_id=$1",ledger)
            assert sorted((str(x["account_id"]),x["entry_type"],x["amount_cents"]) for x in actual)==sorted(
                (str(i),side,n) for i,side,n in p.lines)
            with pytest.raises(FinancialOperationBlocked):
                prepare_locked_posting(command=cmd,locked=replace(locked,receipt_exists=True),
                                       report=report,statement=st)
        finally:
            await tx.rollback()
        assert await c.fetchval("SELECT count(*) FROM public.loan_payments")==before
        if second:
            assert not await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.loan_installments WHERE id=$1)",second)
        for table,key in (("policies",policy),("loans",loan),("loan_installments",installment),
                          ("ledger_transactions",ledger),("mp_pix_receipts_staging",receipt),
                          ("mp_pix_settlement_evidence_staging",evidence)):
            assert not await c.fetchval("SELECT EXISTS(SELECT 1 FROM public."+table+" WHERE id=$1)",key)
        assert not await c.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_collection_operations_staging "
                                    "WHERE operation_id=$1)",cmd.operation_id)
    finally:
        await c.close()
