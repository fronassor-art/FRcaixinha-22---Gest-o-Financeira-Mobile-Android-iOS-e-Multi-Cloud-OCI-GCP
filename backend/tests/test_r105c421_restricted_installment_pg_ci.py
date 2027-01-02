"""R105C421: restricted commit and independent readback of a loan installment.

Synthetic CI fixtures only; not a migration or production implementation.
The first payment has zero fee, no mora/fine, and two fixed installments.
"""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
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
from app.pix_automation_contract import (
    FinancialOperationBlocked, LoanDueComponents, ObligationKind, PaymentObligation, build_pix_command,
)
from app.r105c410_locked_posting import LockedAccount, LockedReceivable, prepare_locked_posting
from app.r105c415_commit_ack import verify_synthetic_commit_ack
from app.r105c421_installment_receipt import confirm_ci_installment
from app.r105c423_residual_reservation import build_ci_residual_command, verify_ci_residual_reservation
from app.r105c425_installment_chain import confirm_ci_installment_chain
from app.r105c397_incoming_pix import MemberReceivableScope
from app.r105c427_member_receipts import project_ci_member_receipts

TENANT=UUID("ffffffff-0000-4000-8000-000000000011")
WORKER="frcaixinha_mp_financial_worker"
AT=datetime(2027,7,10,tzinfo=timezone.utc)

DDL="""
CREATE TABLE public.r105c421_ci_ticket(
 op varchar(64) PRIMARY KEY, tenant uuid NOT NULL, cycle uuid NOT NULL,
 member uuid NOT NULL, loan uuid NOT NULL, installment uuid NOT NULL,
 collector varchar(40) NOT NULL, external_ref varchar(64) NOT NULL,
 order_id varchar(80) NOT NULL, payment_id varchar(40) NOT NULL,
 terms varchar(100) NOT NULL, gross bigint NOT NULL,
 prior_op varchar(64) UNIQUE REFERENCES public.r105c421_ci_ticket(op),
 CHECK ((prior_op IS NULL AND gross IN (10000,15000)) OR (prior_op IS NOT NULL AND gross=5000)),
 token_hash bytea NOT NULL, statement_ref varchar(128) NOT NULL,
 statement_hash char(64) NOT NULL, journal_ref varchar(100) NOT NULL,
 settled_at timestamptz NOT NULL, receipt_id uuid NOT NULL, ledger_id uuid NOT NULL,
 evidence_id uuid NOT NULL, loan_payment_id uuid NOT NULL, consumed boolean NOT NULL DEFAULT false
);
REVOKE ALL ON public.r105c421_ci_ticket FROM PUBLIC,frcaixinha_mp_financial_worker;

-- Private readback. All fields derive from the actual committed tables; no
-- call to the writer and no mutation. Owner-only helper, not a worker port.
CREATE FUNCTION public.r105c421_ci_snapshot(p_op varchar)
RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
 t public.r105c421_ci_ticket%ROWTYPE;
 cash uuid; principal uuid; revenue uuid;
 expected_status text; expected_type text; interest bigint; paid_total bigint;
 current_status text; current_at timestamptz; payment_count bigint;
BEGIN
 SELECT * INTO STRICT t FROM public.r105c421_ci_ticket WHERE op=p_op;
 IF NOT t.consumed THEN RETURN NULL; END IF;
 -- Historical allocation remains tied to this payment, not the mutable balance.
 interest:=CASE WHEN t.prior_op IS NULL THEN 2000 ELSE 0 END;
 expected_status:=CASE WHEN t.gross=10000 THEN 'PARCIAL' ELSE 'QUITADA' END;
 expected_type:=CASE WHEN t.gross=10000 THEN 'PARCIAL' ELSE 'REGULAR' END;
 SELECT sum(gross),max(settled_at),count(*) INTO paid_total,current_at,payment_count
 FROM public.r105c421_ci_ticket WHERE tenant=t.tenant AND installment=t.installment AND consumed;
 current_status:=CASE WHEN paid_total=15000 THEN 'QUITADA' ELSE 'PARCIAL' END;
 IF paid_total NOT IN (10000,15000) OR payment_count NOT IN (1,2)
 OR (payment_count=2 AND (paid_total<>15000 OR NOT EXISTS(
     SELECT 1 FROM public.r105c421_ci_ticket a JOIN public.r105c421_ci_ticket b ON b.prior_op=a.op
     WHERE a.tenant=t.tenant AND a.installment=t.installment AND a.consumed AND b.consumed
       AND a.gross=10000 AND b.gross=5000
       AND (a.tenant,a.cycle,a.member,a.loan,a.installment,a.collector,a.terms)
       =(b.tenant,b.cycle,b.member,b.loan,b.installment,b.collector,b.terms)
       AND b.settled_at>=a.settled_at)))
 OR (SELECT count(*) FROM public.loan_payments WHERE tenant_id=t.tenant AND installment_id=t.installment)<>payment_count
 OR EXISTS(SELECT 1 FROM public.r105c421_ci_ticket q
    WHERE q.tenant=t.tenant AND q.installment=t.installment AND q.consumed
      AND NOT EXISTS(SELECT 1 FROM public.loan_payments z WHERE z.id=q.loan_payment_id AND z.tenant_id=q.tenant
         AND z.loan_id=q.loan AND z.installment_id=q.installment AND z.amount_paid=q.gross::numeric/100
         AND z.allocated_interest=CASE WHEN q.prior_op IS NULL THEN 20 ELSE 0 END
         AND z.allocated_principal=(q.gross-CASE WHEN q.prior_op IS NULL THEN 2000 ELSE 0 END)::numeric/100
         AND z.allocated_mora=0 AND z.allocated_fine=0))
 THEN RAISE EXCEPTION 'R105C425 cumulative mismatch'; END IF;
 SELECT id INTO STRICT cash FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='1.1.1' AND account_type='ASSET';
 SELECT id INTO STRICT principal FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='1.2.1' AND account_type='ASSET';
 SELECT id INTO STRICT revenue FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='4.1.1' AND account_type='REVENUE';
 IF NOT EXISTS(
  SELECT 1 FROM public.mp_pix_receipts_staging r
  JOIN public.mp_pix_settlement_evidence_staging e ON e.operation_id=r.operation_id
  JOIN public.mp_pix_collection_operations_staging o ON o.operation_id=r.operation_id
  JOIN public.ledger_transactions j ON j.id=r.ledger_transaction_id
  JOIN public.loan_installments i ON i.id=r.obligation_id
  JOIN public.loans l ON l.id=i.loan_id
  JOIN public.loan_payments p ON p.id=t.loan_payment_id
  WHERE r.id=t.receipt_id AND r.tenant_id=t.tenant AND r.membership_id=t.member
    AND r.operation_id=t.op AND r.obligation_id=t.installment
    AND r.provider_order_id=t.order_id AND r.provider_payment_id=t.payment_id
    AND r.statement_reference=t.statement_ref AND r.paid_at=t.settled_at
    AND r.amount_cents=t.gross AND r.interest_cents=interest AND r.mora_cents=0
    AND r.fine_cents=0 AND r.principal_cents=t.gross-interest AND r.ledger_transaction_id=t.ledger_id
    AND e.id=t.evidence_id AND e.tenant_id=t.tenant AND e.collector_id=t.collector
    AND e.provider_payment_id=t.payment_id AND e.external_reference=t.external_ref
    AND e.gross_cents=t.gross AND e.net_cents=t.gross AND e.fee_cents=0
    AND e.statement_reference=t.statement_ref AND e.statement_external_evidence_hash=t.statement_hash
    AND e.provider_read_verified AND e.independent_settlement_verified AND e.confirmed_at=t.settled_at
    AND o.tenant_id=t.tenant AND o.cycle_id=t.cycle AND o.membership_id=t.member
    AND o.obligation_id=t.installment AND o.loan_id=t.loan AND o.obligation_kind='LOAN_INSTALLMENT'
    AND o.expected_collector_id=t.collector AND o.external_reference=t.external_ref
    AND o.provider_order_id=t.order_id AND o.provider_payment_id=t.payment_id
    AND o.amount_cents=t.gross AND o.terms_version=t.terms AND o.environment='HOMOLOGACAO'
    AND o.status='LIQUIDADO_CONCILIADO'
    AND j.tenant_id=t.tenant AND j.reference_id=t.journal_ref AND j.transaction_date=t.settled_at
    AND i.tenant_id=t.tenant AND i.loan_id=t.loan AND i.principal_due=130 AND i.interest_due=20 AND i.total_due=150
    AND i.paid_interest=20 AND i.paid_principal=(paid_total-2000)::numeric/100
    AND i.paid_mora=0 AND i.paid_fine=0 AND i.status=current_status AND i.paid_at=current_at
    AND l.tenant_id=t.tenant AND l.cycle_id=t.cycle AND l.borrower_membership_id=t.member
    AND l.status='DESEMBOLSADO'
    AND p.tenant_id=t.tenant AND p.loan_id=t.loan AND p.installment_id=t.installment
    AND p.amount_paid=t.gross::numeric/100 AND p.allocated_interest=interest::numeric/100
    AND p.allocated_principal=(t.gross-interest)::numeric/100 AND p.allocated_mora=0 AND p.allocated_fine=0
    AND p.payment_type=expected_type AND p.payment_date=t.settled_at
 ) OR (SELECT count(*) FROM public.ledger_entries WHERE transaction_id=t.ledger_id)<>(CASE WHEN interest=0 THEN 2 ELSE 3 END)
 OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
     AND account_id=cash AND entry_type='DR' AND amount_cents=t.gross)
 OR NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
     AND account_id=principal AND entry_type='CR' AND amount_cents=t.gross-interest)
 OR (interest>0 AND NOT EXISTS(SELECT 1 FROM public.ledger_entries WHERE transaction_id=t.ledger_id AND tenant_id=t.tenant
     AND account_id=revenue AND entry_type='CR' AND amount_cents=interest))
 THEN RAISE EXCEPTION 'R105C421 readback mismatch'; END IF;
 RETURN jsonb_build_object('ack',jsonb_build_object(
  'result','REPLAY','tenant_id',t.tenant,'operation_id',t.op,'obligation_id',t.installment,
  'order_id',t.order_id,'payment_id',t.payment_id,'statement_reference',t.statement_ref,
  'statement_hash',t.statement_hash,'journal_reference',t.journal_ref,
  'gross_cents',t.gross,'fee_cents',0,'net_cents',t.gross,'receipt_id',t.receipt_id,'ledger_id',t.ledger_id),
  'loan_id',t.loan,'loan_payment_id',t.loan_payment_id,'paid_interest',interest,'paid_mora',0,'paid_fine',0,
  'paid_principal',t.gross-interest,'remaining_cents',CASE WHEN t.prior_op IS NULL THEN 15000-t.gross ELSE 0 END,'installment_status',expected_status);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c421_ci_snapshot(varchar) FROM PUBLIC,frcaixinha_mp_financial_worker;

CREATE FUNCTION public.r105c421_ci_post(p_tenant uuid,p_op varchar,p_token text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
 t public.r105c421_ci_ticket%ROWTYPE;
 o public.mp_pix_collection_operations_staging%ROWTYPE;
 l public.loans%ROWTYPE; i public.loan_installments%ROWTYPE;
 cash uuid; principal uuid; revenue uuid; result jsonb;
 prior public.r105c421_ci_ticket%ROWTYPE; interest bigint; previous bigint; fingerprint text;
BEGIN
 IF current_database()<>'frcaixinha_staging' OR session_user<>'frcaixinha_mp_financial_worker'
  OR p_tenant IS DISTINCT FROM 'ffffffff-0000-4000-8000-000000000011'::uuid
  OR p_token IS NULL OR length(p_token)<>64 OR p_token ~ '[^0-9a-f]' THEN
  RAISE EXCEPTION 'R105C421 scope denied';
 END IF;
 SELECT * INTO t FROM public.r105c421_ci_ticket WHERE op=p_op;
 IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
  RAISE EXCEPTION 'R105C421 ticket denied'; END IF;
 PERFORM pg_advisory_xact_lock(pg_catalog.hashtextextended('FRC-M038|'||t.tenant||'|LOAN_INSTALLMENT|'||t.installment,0));
 SELECT * INTO t FROM public.r105c421_ci_ticket WHERE op=p_op FOR UPDATE;
 IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
  RAISE EXCEPTION 'R105C421 ticket denied';
 END IF;
 SELECT * INTO o FROM public.mp_pix_collection_operations_staging WHERE operation_id=t.op FOR UPDATE;
 IF NOT FOUND OR (o.tenant_id,o.cycle_id,o.membership_id,o.obligation_id,o.loan_id,o.expected_collector_id,
  o.external_reference,o.provider_order_id,o.provider_payment_id,o.amount_cents,o.terms_version)
  IS DISTINCT FROM (t.tenant,t.cycle,t.member,t.installment,t.loan,t.collector,
  t.external_ref,t.order_id,t.payment_id,t.gross,t.terms)
  OR o.environment<>'HOMOLOGACAO' OR o.obligation_kind<>'LOAN_INSTALLMENT' THEN
  RAISE EXCEPTION 'R105C421 reservation denied';
 END IF;
 SELECT * INTO l FROM public.loans WHERE id=t.loan FOR UPDATE;
 IF NOT FOUND OR (l.tenant_id,l.cycle_id,l.borrower_membership_id) IS DISTINCT FROM (t.tenant,t.cycle,t.member)
  OR l.status<>'DESEMBOLSADO' THEN RAISE EXCEPTION 'R105C421 loan denied'; END IF;
 SELECT * INTO i FROM public.loan_installments WHERE id=t.installment FOR UPDATE;
 IF NOT FOUND OR (i.tenant_id,i.loan_id,i.principal_due,i.interest_due,i.total_due)
   IS DISTINCT FROM (t.tenant,t.loan,130::numeric,20::numeric,150::numeric)
  OR i.due_date<>(t.settled_at AT TIME ZONE 'UTC')::date
  THEN RAISE EXCEPTION 'R105C421 installment denied'; END IF;
 interest:=CASE WHEN t.prior_op IS NULL THEN 2000 ELSE 0 END;
 previous:=CASE WHEN t.prior_op IS NULL THEN 0 ELSE 10000 END;
 IF t.prior_op IS NOT NULL THEN
  SELECT * INTO prior FROM public.r105c421_ci_ticket WHERE op=t.prior_op FOR UPDATE;
  IF NOT FOUND OR NOT prior.consumed OR prior.gross<>10000 OR prior.prior_op IS NOT NULL
    OR (prior.tenant,prior.cycle,prior.member,prior.loan,prior.installment,prior.collector,prior.terms)
       IS DISTINCT FROM (t.tenant,t.cycle,t.member,t.loan,t.installment,t.collector,t.terms)
    OR t.settled_at<prior.settled_at OR public.r105c421_ci_snapshot(prior.op) IS NULL
    OR EXISTS(SELECT 1 FROM public.mp_orders_reconciliation_holds_staging WHERE tenant_id=t.tenant AND operation_id=prior.op)
    THEN RAISE EXCEPTION 'R105C425 predecessor denied'; END IF;
  fingerprint:=encode(sha256(convert_to('FRC_PIX_V1|'||t.tenant||'|'||t.cycle||'|'||t.member||'|'||t.installment||
   '|LOAN_INSTALLMENT|5000|'||t.terms||'|2','UTF8')),'hex');
  IF o.attempt<>2 OR t.op<>'P_'||left(fingerprint,32) OR o.external_reference<>'FRC_'||left(fingerprint,40)
     OR o.idempotency_key<>'pix_'||left(fingerprint,40)
     OR EXISTS(SELECT 1 FROM public.mp_pix_collection_operations_staging other WHERE other.tenant_id=t.tenant
        AND other.obligation_id=t.installment AND other.obligation_kind='LOAN_INSTALLMENT'
        AND other.operation_id NOT IN(t.op,prior.op))
     THEN RAISE EXCEPTION 'R105C425 residual command denied'; END IF;
 ELSIF o.attempt<>1 THEN RAISE EXCEPTION 'R105C425 initial attempt denied'; END IF;
 IF t.consumed THEN RETURN public.r105c421_ci_snapshot(t.op); END IF;
 -- Loan lock serializes scope; no older outstanding obligation is bypassed.
 IF EXISTS(SELECT 1 FROM public.loan_installments old WHERE old.tenant_id=t.tenant AND old.loan_id=t.loan
   AND (old.due_date,old.installment_number)<(i.due_date,i.installment_number) AND old.status<>'QUITADA')
  THEN RAISE EXCEPTION 'R105C421 older installment pending'; END IF;
 IF o.status<>'AGUARDANDO_PROVEDOR'
  OR i.status<>(CASE WHEN previous=0 THEN 'PENDENTE' ELSE 'PARCIAL' END)
  OR i.paid_interest<>(CASE WHEN previous=0 THEN 0 ELSE 20 END)
  OR i.paid_principal<>(CASE WHEN previous=0 THEN 0 ELSE 80 END) OR i.paid_mora<>0 OR i.paid_fine<>0
  OR EXISTS(SELECT 1 FROM public.mp_orders_reconciliation_holds_staging WHERE tenant_id=t.tenant AND operation_id=t.op)
  OR EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=t.op)
  OR EXISTS(SELECT 1 FROM public.mp_pix_settlement_evidence_staging WHERE operation_id=t.op)
  OR (SELECT count(*) FROM public.loan_payments WHERE tenant_id=t.tenant AND installment_id=t.installment)<>(CASE WHEN previous=0 THEN 0 ELSE 1 END)
  THEN RAISE EXCEPTION 'R105C421 held, stale or duplicate'; END IF;
 SELECT id INTO STRICT cash FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='1.1.1' AND account_type='ASSET' FOR UPDATE;
 SELECT id INTO STRICT principal FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='1.2.1' AND account_type='ASSET' FOR UPDATE;
 SELECT id INTO STRICT revenue FROM public.ledger_accounts WHERE tenant_id=t.tenant AND account_code='4.1.1' AND account_type='REVENUE' FOR UPDATE;
 INSERT INTO public.ledger_transactions(id,tenant_id,transaction_date,description,reference_id)
  VALUES(t.ledger_id,t.tenant,t.settled_at,'R105C421 synthetic CI only',t.journal_ref);
 IF interest>0 THEN
  INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents)
   VALUES(t.tenant,t.ledger_id,cash,'DR',t.gross),(t.tenant,t.ledger_id,principal,'CR',t.gross-interest),
    (t.tenant,t.ledger_id,revenue,'CR',interest);
 ELSE
  INSERT INTO public.ledger_entries(tenant_id,transaction_id,account_id,entry_type,amount_cents)
   VALUES(t.tenant,t.ledger_id,cash,'DR',t.gross),(t.tenant,t.ledger_id,principal,'CR',t.gross);
 END IF;
 INSERT INTO public.mp_pix_settlement_evidence_staging(id,operation_id,tenant_id,provider_payment_id,collector_id,external_reference,
  gross_cents,fee_cents,net_cents,statement_reference,statement_external_evidence_hash,provider_read_verified,independent_settlement_verified,confirmed_at)
  VALUES(t.evidence_id,t.op,t.tenant,t.payment_id,t.collector,t.external_ref,t.gross,0,t.gross,t.statement_ref,t.statement_hash,true,true,t.settled_at);
 INSERT INTO public.mp_pix_receipts_staging(id,tenant_id,membership_id,operation_id,provider_payment_id,provider_order_id,statement_reference,
  obligation_id,amount_cents,interest_cents,mora_cents,fine_cents,principal_cents,ledger_transaction_id,paid_at)
  VALUES(t.receipt_id,t.tenant,t.member,t.op,t.payment_id,t.order_id,t.statement_ref,t.installment,t.gross,interest,0,0,t.gross-interest,t.ledger_id,t.settled_at);
 INSERT INTO public.loan_payments(id,tenant_id,loan_id,installment_id,amount_paid,allocated_interest,allocated_principal,payment_type,payment_date)
  VALUES(t.loan_payment_id,t.tenant,t.loan,t.installment,t.gross::numeric/100,interest::numeric/100,(t.gross-interest)::numeric/100,
   CASE WHEN previous+t.gross=15000 THEN 'REGULAR' ELSE 'PARCIAL' END,t.settled_at);
 UPDATE public.loan_installments SET paid_interest=20,paid_principal=(previous+t.gross-2000)::numeric/100,
  status=CASE WHEN previous+t.gross=15000 THEN 'QUITADA' ELSE 'PARCIAL' END,paid_at=t.settled_at WHERE id=t.installment AND tenant_id=t.tenant;
 UPDATE public.mp_pix_collection_operations_staging SET status='LIQUIDADO_CONCILIADO' WHERE operation_id=t.op AND tenant_id=t.tenant;
 UPDATE public.r105c421_ci_ticket SET consumed=true WHERE op=t.op;
 SELECT public.r105c421_ci_snapshot(t.op) INTO result;
 IF result IS NULL OR (t.prior_op IS NOT NULL AND public.r105c421_ci_snapshot(t.prior_op) IS NULL) THEN RAISE EXCEPTION 'R105C421 missing readback'; END IF;
 RETURN jsonb_set(result,'{ack,result}','"POSTED"'::jsonb);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c421_ci_post(uuid,varchar,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.r105c421_ci_post(uuid,varchar,text) TO frcaixinha_mp_financial_worker;

CREATE FUNCTION public.r105c421_ci_read(p_tenant uuid,p_op varchar,p_token text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE t public.r105c421_ci_ticket%ROWTYPE;
BEGIN
 IF current_database()<>'frcaixinha_staging' OR session_user<>'frcaixinha_mp_financial_worker'
  OR current_setting('transaction_read_only')<>'on'
  OR p_tenant IS DISTINCT FROM 'ffffffff-0000-4000-8000-000000000011'::uuid
  OR p_token IS NULL OR length(p_token)<>64 OR p_token ~ '[^0-9a-f]' THEN
  RAISE EXCEPTION 'R105C421 read scope denied';
 END IF;
 SELECT * INTO t FROM public.r105c421_ci_ticket WHERE op=p_op;
 IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
  RAISE EXCEPTION 'R105C421 read ticket denied';
 END IF;
 RETURN public.r105c421_ci_snapshot(t.op);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c421_ci_read(uuid,varchar,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.r105c421_ci_read(uuid,varchar,text) TO frcaixinha_mp_financial_worker;

-- R105C423: separate CI-only residual reservation, no change to M038.
-- No amount or attempt accepted from the caller. Only the predecessor ticket
-- can authorize deriving the second economic command in this narrow fixture.
CREATE FUNCTION public.r105c423_ci_reserve(p_tenant uuid,p_prior varchar,p_token text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
 t public.r105c421_ci_ticket%ROWTYPE;
 i public.loan_installments%ROWTYPE;
 o public.mp_pix_collection_operations_staging%ROWTYPE;
 n public.mp_pix_collection_operations_staging%ROWTYPE;
 fingerprint text; next_op text; next_ref text; next_key text; remaining bigint; outcome text;
BEGIN
 IF current_database()<>'frcaixinha_staging' OR session_user<>'frcaixinha_mp_financial_worker'
  OR p_tenant IS DISTINCT FROM 'ffffffff-0000-4000-8000-000000000011'::uuid
  OR p_token IS NULL OR length(p_token)<>64 OR p_token ~ '[^0-9a-f]' THEN
  RAISE EXCEPTION 'R105C423 scope denied';
 END IF;
 SELECT * INTO t FROM public.r105c421_ci_ticket WHERE op=p_prior;
 IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8')) THEN
  RAISE EXCEPTION 'R105C423 predecessor ticket denied';
 END IF;
 -- Same obligation-level serialization key as M038.
 PERFORM pg_advisory_xact_lock(pg_catalog.hashtextextended(
   'FRC-M038|'||t.tenant||'|LOAN_INSTALLMENT|'||t.installment,0));
 SELECT * INTO t FROM public.r105c421_ci_ticket WHERE op=p_prior FOR UPDATE;
 IF NOT FOUND OR t.tenant IS DISTINCT FROM p_tenant OR t.token_hash IS DISTINCT FROM sha256(convert_to(p_token,'UTF8'))
  OR NOT t.consumed OR t.gross<>10000 THEN RAISE EXCEPTION 'R105C423 prior not partial'; END IF;
 SELECT * INTO o FROM public.mp_pix_collection_operations_staging WHERE operation_id=t.op FOR UPDATE;
 IF NOT FOUND OR o.status<>'LIQUIDADO_CONCILIADO' OR o.attempt<>1
  OR o.tenant_id<>t.tenant OR o.obligation_id<>t.installment THEN RAISE EXCEPTION 'R105C423 prior not reconciled'; END IF;
 PERFORM 1 FROM public.loans WHERE id=t.loan AND tenant_id=t.tenant AND cycle_id=t.cycle
   AND borrower_membership_id=t.member AND status='DESEMBOLSADO' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'R105C423 loan denied'; END IF;
 SELECT * INTO i FROM public.loan_installments WHERE id=t.installment AND tenant_id=t.tenant AND loan_id=t.loan FOR UPDATE;
 IF NOT FOUND OR i.status<>'PARCIAL' OR i.paid_interest<>20 OR i.paid_principal<>80
   OR i.paid_mora<>0 OR i.paid_fine<>0 OR i.total_due<>150
   OR i.due_date<>(t.settled_at AT TIME ZONE 'UTC')::date
   OR public.r105c421_ci_snapshot(t.op) IS NULL
   OR EXISTS(SELECT 1 FROM public.loan_installments old WHERE old.tenant_id=t.tenant AND old.loan_id=t.loan
        AND (old.due_date,old.installment_number)<(i.due_date,i.installment_number) AND old.status<>'QUITADA')
   OR EXISTS(SELECT 1 FROM public.mp_orders_reconciliation_holds_staging WHERE tenant_id=t.tenant AND operation_id=t.op)
   OR NOT EXISTS(SELECT 1 FROM public.memberships m WHERE m.id=t.member AND m.tenant_id=t.tenant AND m.status='ATIVA')
   OR NOT EXISTS(SELECT 1 FROM public.cycles c WHERE c.id=t.cycle AND c.tenant_id=t.tenant AND c.status='ABERTO')
   OR NOT EXISTS(SELECT 1 FROM public.mp_seller_connections_staging s WHERE s.tenant_id=t.tenant AND s.seller_id=t.collector AND s.revoked_at IS NULL)
   THEN RAISE EXCEPTION 'R105C423 residual evidence denied'; END IF;
 remaining:=((i.principal_due-i.paid_principal)+(i.interest_due-i.paid_interest))*100;
 IF remaining<>5000 OR (i.total_due-i.paid_principal-i.paid_interest)*100<>remaining
   OR (SELECT count(*) FROM public.loan_payments WHERE tenant_id=t.tenant AND installment_id=t.installment)<>1
   THEN RAISE EXCEPTION 'R105C423 residual mismatch'; END IF;
 fingerprint:=encode(sha256(convert_to('FRC_PIX_V1|'||t.tenant||'|'||t.cycle||'|'||t.member||'|'||t.installment||
    '|LOAN_INSTALLMENT|'||remaining||'|'||t.terms||'|2','UTF8')),'hex');
 next_op:='P_'||left(fingerprint,32); next_ref:='FRC_'||left(fingerprint,40); next_key:='pix_'||left(fingerprint,40);
 IF EXISTS(SELECT 1 FROM public.mp_pix_collection_operations_staging other
    WHERE other.tenant_id=t.tenant AND other.obligation_kind='LOAN_INSTALLMENT' AND other.obligation_id=t.installment
      AND other.operation_id NOT IN(t.op,next_op)) THEN RAISE EXCEPTION 'R105C423 competing attempt denied'; END IF;
 SELECT * INTO n FROM public.mp_pix_collection_operations_staging WHERE operation_id=next_op FOR UPDATE;
 IF FOUND THEN
  IF (n.tenant_id,n.cycle_id,n.membership_id,n.obligation_id,n.loan_id,n.amount_cents,n.attempt,
    n.external_reference,n.idempotency_key,n.expected_collector_id,n.terms_version,n.environment,n.obligation_kind)
    IS DISTINCT FROM (t.tenant,t.cycle,t.member,t.installment,t.loan,remaining,2::smallint,
    next_ref,next_key,t.collector,t.terms,'HOMOLOGACAO'::varchar,'LOAN_INSTALLMENT'::varchar)
    OR n.status NOT IN('PENDENTE','AGUARDANDO_PROVEDOR')
    OR EXISTS(SELECT 1 FROM public.mp_orders_reconciliation_holds_staging WHERE tenant_id=t.tenant AND operation_id=next_op)
    OR EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=next_op)
    OR EXISTS(SELECT 1 FROM public.mp_pix_settlement_evidence_staging WHERE operation_id=next_op)
    THEN RAISE EXCEPTION 'R105C423 residual replay denied'; END IF;
  outcome:='EXISTS';
 ELSE
  INSERT INTO public.mp_pix_collection_operations_staging(operation_id,tenant_id,cycle_id,membership_id,
    obligation_id,obligation_kind,loan_id,amount_cents,attempt,external_reference,idempotency_key,
    expected_collector_id,terms_version,environment,status)
   VALUES(next_op,t.tenant,t.cycle,t.member,t.installment,'LOAN_INSTALLMENT',t.loan,remaining,2,
    next_ref,next_key,t.collector,t.terms,'HOMOLOGACAO','PENDENTE');
  outcome:='NEW';
 END IF;
 RETURN jsonb_build_object('result',outcome,'operation_id',next_op,'external_reference',next_ref,
    'idempotency_key',next_key,'amount_cents',remaining,'attempt',2);
END $fn$;
REVOKE ALL ON FUNCTION public.r105c423_ci_reserve(uuid,varchar,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.r105c423_ci_reserve(uuid,varchar,text) TO frcaixinha_mp_financial_worker;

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
async def test_restricted_installment_commit():
    admin=await asyncpg.connect(_dsn("CI_M5800_ADMIN_URL","postgres"))
    pool=await asyncpg.create_pool(_dsn("CI_M5800_WORKER_URL",WORKER),min_size=1,max_size=5)
    call="SELECT public.r105c421_ci_post($1,$2,$3)"
    read_call="SELECT public.r105c421_ci_read($1,$2,$3)"
    residual_call="SELECT public.r105c423_ci_reserve($1,$2,$3)"
    try:
        assert await admin.fetchval("SELECT current_database()='frcaixinha_staging' AND session_user='postgres' "
                                    "AND current_setting('server_version_num')::int/10000=18")
        async with admin.transaction():
            await admin.execute(DDL)
        for func in ("r105c421_ci_post(uuid,character varying,text)",
                     "r105c421_ci_read(uuid,character varying,text)",
                     "r105c423_ci_reserve(uuid,character varying,text)"):
            assert not await admin.fetchval("SELECT has_function_privilege('frcaixinha_mp_webhook_ingest',$1,'EXECUTE')",
                                            "public."+func)
        async with pool.acquire() as c:
            assert await c.fetchval("SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname=current_user")
            assert not await c.fetchval("SELECT has_function_privilege(current_user,"
                "'public.r105c421_ci_snapshot(character varying)','EXECUTE')")
            for table in ("ledger_entries","loan_payments","loan_installments","r105c421_ci_ticket"):
                assert not await c.fetchval("SELECT has_table_privilege(current_user,$1,'INSERT')","public."+table)
            assert not await c.fetchval("SELECT has_table_privilege(current_user,'public.loan_installments','UPDATE')")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.fetchval("SELECT count(*) FROM public.r105c421_ci_ticket")
        fixture=await admin.fetchrow("SELECT cycle_id,membership_id FROM public.contributions "
                                     "WHERE tenant_id=$1 ORDER BY due_date LIMIT 1",TENANT)
        cycle,member=UUID(str(fixture["cycle_id"])),UUID(str(fixture["membership_id"]))
        cases=[]
        for gross,suffix in ((10000,"7A"),(15000,"8A")):
            policy,loan,installment,second=uuid4(),uuid4(),uuid4(),uuid4()
            async with admin.transaction():
                await admin.execute("INSERT INTO public.policies(id,tenant_id,cycle_id,contribution_per_quota) "
                                    "VALUES($1,$2,$3,150)",policy,TENANT,cycle)
                await admin.execute("INSERT INTO public.loans(id,tenant_id,cycle_id,borrower_membership_id,policy_id,"
                                    "principal,monthly_rate,term_months,monthly_payment,last_payment,total_interest,status,disbursed_at)"
                                    "VALUES($1,$2,$3,$4,$5,260,0.1538,2,150,150,40,'DESEMBOLSADO',$6)",
                                    loan,TENANT,cycle,member,policy,AT)
                await admin.execute("INSERT INTO public.loan_installments(id,tenant_id,loan_id,installment_number,due_date,"
                                    "principal_due,interest_due,total_due) VALUES($1,$2,$3,1,$4,130,20,150),"
                                    "($5,$2,$3,2,$6,130,20,150)",installment,TENANT,loan,AT.date(),second,AT.date().replace(month=8))
            due=LoanDueComponents(installment,TENANT,loan,2000,0,0,13000)
            ob=PaymentObligation(TENANT,cycle,member,installment,ObligationKind.LOAN_INSTALLMENT,
                                 due.total,0,AT.date(),"policy-2027-ci","2002","HOMOLOGACAO",loan_id=loan)
            cmd=build_pix_command(ob,requested_cents=gross)
            journal=StagingOrdersJournal(pool,tenant_id=TENANT,provider_account_id="2002")
            assert await journal.reserve_idempotent(cmd)=="NEW"
            co=OrdersPixCheckout(cmd.operation_id,"ORD01HRYFWNYRE1MR1E60MW3X0T"+suffix,
                                 "PAY01HRYFXQ53Q3JPEC48MYWMR"+suffix,gross,
                                 "action_required","waiting_transfer","SYNTHETIC-CI-ONLY",None,None)
            await journal.write_checkout(cmd,co)
            accounts=tuple(LockedAccount(UUID(str(a["id"])),UUID(str(a["tenant_id"])),a["account_code"],a["account_type"])
                for a in await admin.fetch("SELECT id,tenant_id,account_code,account_type FROM public.ledger_accounts WHERE tenant_id=$1",TENANT))
            report=OrdersReadReport(co.order_id,co.payment_id,"processed","accredited","processed","accredited",True,True)
            st=AuthenticatedSettlementRow(TENANT,"2002",co.order_id,co.payment_id,cmd.external_reference,
                "R105C421-LOAN-"+suffix,"f"*64,"BRL",gross,0,gross,"SETTLED",AT,AT,True,True,True)
            candidate=prepare_locked_posting(command=cmd,locked=LockedReceivable(cmd,co,"AGUARDANDO_PROVEDOR",(),
                                            False,False,accounts,loan_due=due),report=report,statement=st)
            receipt,ledger,evidence,loanpay=uuid4(),uuid4(),uuid4(),uuid4()
            token=uuid4().hex+uuid4().hex
            await admin.execute("INSERT INTO public.r105c421_ci_ticket(op,tenant,cycle,member,loan,installment,collector,"
                "external_ref,order_id,payment_id,terms,gross,token_hash,statement_ref,statement_hash,journal_ref,settled_at,"
                "receipt_id,ledger_id,evidence_id,loan_payment_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,"
                "$14,$15,$16,$17,$18,$19,$20,$21)",cmd.operation_id,TENANT,cycle,member,loan,installment,"2002",
                cmd.external_reference,co.order_id,co.payment_id,ob.terms_version,gross,sha256(token.encode()).digest(),
                st.statement_reference,st.statement_source_hash,candidate.journal.journal_reference,AT,receipt,ledger,evidence,loanpay)
            async def read_committed():
                async with pool.acquire() as c:
                    async with c.transaction(readonly=True):
                        raw=await c.fetchval(read_call,TENANT,cmd.operation_id,token)
                        return None if raw is None else json.loads(raw)
            assert await confirm_ci_installment(candidate,loan,read_committed) is None
            with pytest.raises(asyncpg.RaiseError):
                await admin.fetchval(call,TENANT,cmd.operation_id,token)
            async with pool.acquire() as c:
                with pytest.raises(asyncpg.RaiseError,match="read scope denied"):
                    await c.fetchval(read_call,TENANT,cmd.operation_id,token)
                with pytest.raises(asyncpg.RaiseError,match="read ticket denied"):
                    async with c.transaction(readonly=True):
                        await c.fetchval(read_call,TENANT,cmd.operation_id,"0"*64)
                with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
                    async with c.transaction(readonly=True):
                        await c.fetchval(call,TENANT,cmd.operation_id,token)
            # An adversarial earlier due date on the other fixture must prevent posting.
            await admin.execute("UPDATE public.loan_installments SET due_date=$1 WHERE id=$2",
                                AT.date().replace(month=6),second)
            async with pool.acquire() as c:
                with pytest.raises(asyncpg.RaiseError,match="older installment pending"):
                    await c.fetchval(call,TENANT,cmd.operation_id,token)
                with pytest.raises(asyncpg.RaiseError):
                    await c.fetchval(call,TENANT,cmd.operation_id,"0"*64)
                with pytest.raises(asyncpg.RaiseError):
                    await c.fetchval(call,uuid4(),cmd.operation_id,token)
            await admin.execute("UPDATE public.loan_installments SET due_date=$1 WHERE id=$2",
                                AT.date().replace(month=8),second)
            async with pool.acquire() as c:
                with pytest.raises(RuntimeError,match="rollback trial"):
                    async with c.transaction():
                        raw=json.loads(await c.fetchval(call,TENANT,cmd.operation_id,token))
                        provisional=verify_synthetic_commit_ack(candidate.journal,raw["ack"])
                        assert provisional.result=="POSTED"
                        assert await confirm_ci_installment(candidate,loan,read_committed,provisional=provisional) is None
                        raise RuntimeError("rollback trial")
            assert not await admin.fetchval("SELECT consumed FROM public.r105c421_ci_ticket WHERE op=$1",cmd.operation_id)
            assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.loan_payments WHERE id=$1)",loanpay)
            assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.ledger_transactions WHERE id=$1)",ledger)
            assert await admin.fetchval("SELECT paid_principal FROM public.loan_installments WHERE id=$1",installment)==0
            async def execute():
                async with pool.acquire() as c:
                    async with c.transaction():
                        raw=json.loads(await c.fetchval(call,TENANT,cmd.operation_id,token))
                        return verify_synthetic_commit_ack(candidate.journal,raw["ack"])
            results=await asyncio.gather(execute(),execute())
            assert sorted(x.result for x in results)==["POSTED","REPLAY"]
            durable=await confirm_ci_installment(candidate,loan,read_committed,provisional=results[0])
            assert durable.receipt.receipt_id==receipt and durable.receipt.ledger_id==ledger
            assert (durable.loan_payment_id,durable.paid_interest,durable.paid_principal,durable.remaining_cents)==(
                loanpay,2000,gross-2000,15000-gross)
            assert durable.installment_status==("PARCIAL" if gross==10000 else "QUITADA")
            scope=MemberReceivableScope(TENANT,cycle,member,installment,ObligationKind.LOAN_INSTALLMENT,
                loan,"TENANT_MEMBER",True,True,True)
            async def member_snapshot():
                return (await read_committed(),)
            panel=await project_ci_member_receipts(scope,((cmd,candidate),),member_snapshot)
            assert panel["paid_cents"]==gross and panel["remaining_cents"]==15000-gross
            assert panel["receipts"][0]["principal_cents"]==gross-2000 and panel["receipts"][0]["interest_cents"]==2000
            assert panel["receipts"][0]["capital_cents"]==0
            assert await admin.fetchval("SELECT status FROM public.loan_installments WHERE id=$1",second)=="PENDENTE"
            assert await admin.fetchval("SELECT status FROM public.loans WHERE id=$1",loan)=="DESEMBOLSADO"
            assert await admin.fetchval("SELECT count(*) FROM public.loan_payments WHERE installment_id=$1",installment)==1
            assert await admin.fetchval("SELECT count(*) FROM public.mp_pix_receipts_staging WHERE operation_id=$1",cmd.operation_id)==1
            rows=await admin.fetch("SELECT account_id,entry_type,amount_cents FROM public.ledger_entries WHERE transaction_id=$1",ledger)
            assert sorted((str(r["account_id"]),r["entry_type"],r["amount_cents"]) for r in rows)==sorted(
                (str(i),side,n) for i,side,n in candidate.lines)
            async def bad_allocation():
                raw=await read_committed()
                return dict(raw,paid_principal=gross-1999)
            with pytest.raises(FinancialOperationBlocked):
                await confirm_ci_installment(candidate,loan,bad_allocation)
            # A fully paid predecessor cannot authorize another collection.
            fresh=replace(ob,already_paid_cents=gross)
            if gross==15000:
                with pytest.raises(FinancialOperationBlocked):
                    build_ci_residual_command(cmd,durable,fresh)
                async with pool.acquire() as c:
                    with pytest.raises(asyncpg.RaiseError,match="prior not partial"):
                        await c.fetchval(residual_call,TENANT,cmd.operation_id,token)
            else:
                residual=build_ci_residual_command(cmd,durable,fresh)
                assert residual.amount_cents==5000 and residual.attempt==2
                assert residual.operation_id!=cmd.operation_id and residual.idempotency_key!=cmd.idempotency_key
                with pytest.raises(FinancialOperationBlocked):
                    build_ci_residual_command(cmd,durable,replace(fresh,already_paid_cents=9999))
                with pytest.raises(FinancialOperationBlocked):
                    build_ci_residual_command(cmd,durable,replace(fresh,member_id=uuid4()))
                # Old M038 still denies second reservation; no migration or override.
                with pytest.raises(asyncpg.RaiseError,match="active or uncertain Pix attempt"):
                    await journal.reserve_idempotent(residual)
                async with pool.acquire() as c:
                    with pytest.raises(asyncpg.RaiseError,match="predecessor ticket denied"):
                        await c.fetchval(residual_call,TENANT,cmd.operation_id,"0"*64)
                    with pytest.raises(asyncpg.RaiseError,match="scope denied"):
                        await c.fetchval(residual_call,uuid4(),cmd.operation_id,token)
                    with pytest.raises(RuntimeError,match="residual rollback"):
                        async with c.transaction():
                            raw=json.loads(await c.fetchval(residual_call,TENANT,cmd.operation_id,token))
                            assert verify_ci_residual_reservation(residual,raw)=="NEW"
                            raise RuntimeError("residual rollback")
                assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_collection_operations_staging WHERE operation_id=$1)",residual.operation_id)
                async def reserve_residual():
                    async with pool.acquire() as c:
                        async with c.transaction():
                            raw=json.loads(await c.fetchval(residual_call,TENANT,cmd.operation_id,token))
                            result=verify_ci_residual_reservation(residual,raw)
                        return result
                assert sorted(await asyncio.gather(reserve_residual(),reserve_residual()))==["EXISTS","NEW"]
                # Checkout reuse is existing M038; QR is a synthetic fixture.
                next_checkout=OrdersPixCheckout(residual.operation_id,"ORD01HRYFWNYRE1MR1E60MW3X0T9A",
                    "PAY01HRYFXQ53Q3JPEC48MYWMR9A",5000,"action_required","waiting_transfer",
                    "SYNTHETIC-CI-RESIDUAL",None,None)
                await journal.write_checkout(residual,next_checkout)
                assert await journal.lookup_checkout(residual.operation_id)==next_checkout
                assert await reserve_residual()=="EXISTS"
                assert await admin.fetchval("SELECT count(*) FROM public.mp_pix_collection_operations_staging "
                    "WHERE tenant_id=$1 AND obligation_id=$2",TENANT,installment)==2
                assert await admin.fetchval("SELECT amount_cents FROM public.mp_pix_collection_operations_staging "
                    "WHERE operation_id=$1",residual.operation_id)==5000
                assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.mp_pix_receipts_staging WHERE operation_id=$1)",residual.operation_id)
                assert await admin.fetchval("SELECT paid_principal FROM public.loan_installments WHERE id=$1",installment)==80
                assert await confirm_ci_installment(candidate,loan,read_committed)==durable
                # Adversarial ACK cannot inflate authenticated reservation amount.
                async with pool.acquire() as c:
                    raw=json.loads(await c.fetchval(residual_call,TENANT,cmd.operation_id,token))
                with pytest.raises(FinancialOperationBlocked):
                    verify_ci_residual_reservation(residual,dict(raw,amount_cents=5001))
                # R105C425: independently attributed residual settlement, not a new loan.
                residual_due=LoanDueComponents(installment,TENANT,loan,0,0,0,5000)
                next_report=OrdersReadReport(next_checkout.order_id,next_checkout.payment_id,
                    "processed","accredited","processed","accredited",True,True)
                next_st=AuthenticatedSettlementRow(TENANT,"2002",next_checkout.order_id,next_checkout.payment_id,
                    residual.external_reference,"R105C425-LOAN-9A","e"*64,"BRL",5000,0,5000,
                    "SETTLED",AT,AT,True,True,True)
                next_candidate=prepare_locked_posting(command=residual,locked=LockedReceivable(
                    residual,next_checkout,"AGUARDANDO_PROVEDOR",(),False,False,accounts,loan_due=residual_due),
                    report=next_report,statement=next_st)
                next_receipt,next_ledger,next_evidence,next_pay=uuid4(),uuid4(),uuid4(),uuid4()
                next_token=uuid4().hex+uuid4().hex
                await admin.execute("INSERT INTO public.r105c421_ci_ticket(op,tenant,cycle,member,loan,installment,collector,"
                    "external_ref,order_id,payment_id,terms,gross,token_hash,statement_ref,statement_hash,journal_ref,settled_at,"
                    "receipt_id,ledger_id,evidence_id,loan_payment_id,prior_op) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,"
                    "$14,$15,$16,$17,$18,$19,$20,$21,$22)",residual.operation_id,TENANT,cycle,member,loan,installment,"2002",
                    residual.external_reference,next_checkout.order_id,next_checkout.payment_id,ob.terms_version,5000,
                    sha256(next_token.encode()).digest(),next_st.statement_reference,next_st.statement_source_hash,
                    next_candidate.journal.journal_reference,AT,next_receipt,next_ledger,next_evidence,next_pay,cmd.operation_id)
                async def read_next():
                    async with pool.acquire() as c:
                        async with c.transaction(readonly=True):
                            raw=await c.fetchval(read_call,TENANT,residual.operation_id,next_token)
                            return None if raw is None else json.loads(raw)
                async def read_pair():
                    async with pool.acquire() as c:
                        async with c.transaction(readonly=True,isolation="repeatable_read"):
                            first=await c.fetchval(read_call,TENANT,cmd.operation_id,token)
                            last=await c.fetchval(read_call,TENANT,residual.operation_id,next_token)
                            return (json.loads(first),None if last is None else json.loads(last))
                assert await confirm_ci_installment_chain(candidate,next_candidate,loan,read_pair) is None
                member_ops=((cmd,candidate),(residual,next_candidate))
                pending_residual=await project_ci_member_receipts(scope,member_ops,read_pair)
                assert pending_residual==panel
                async with pool.acquire() as c:
                    with pytest.raises(asyncpg.RaiseError,match="ticket denied"):
                        await c.fetchval(call,TENANT,residual.operation_id,token)
                    with pytest.raises(asyncpg.RaiseError,match="scope denied"):
                        await c.fetchval(call,uuid4(),residual.operation_id,next_token)
                    with pytest.raises(RuntimeError,match="residual posting rollback"):
                        async with c.transaction():
                            raw=json.loads(await c.fetchval(call,TENANT,residual.operation_id,next_token))
                            assert verify_synthetic_commit_ack(next_candidate.journal,raw["ack"]).result=="POSTED"
                            assert await confirm_ci_installment_chain(candidate,next_candidate,loan,read_pair) is None
                            raise RuntimeError("residual posting rollback")
                assert not await admin.fetchval("SELECT consumed FROM public.r105c421_ci_ticket WHERE op=$1",residual.operation_id)
                assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.loan_payments WHERE id=$1)",next_pay)
                assert not await admin.fetchval("SELECT EXISTS(SELECT 1 FROM public.ledger_transactions WHERE id=$1)",next_ledger)
                assert await confirm_ci_installment(candidate,loan,read_committed)==durable
                async def execute_next():
                    async with pool.acquire() as c:
                        async with c.transaction():
                            raw=json.loads(await c.fetchval(call,TENANT,residual.operation_id,next_token))
                            return verify_synthetic_commit_ack(next_candidate.journal,raw["ack"])
                next_results=await asyncio.gather(execute_next(),execute_next())
                assert sorted(x.result for x in next_results)==["POSTED","REPLAY"]
                final=await confirm_ci_installment(next_candidate,loan,read_next,provisional=next_results[0])
                assert (final.receipt.receipt_id,final.receipt.ledger_id,final.loan_payment_id)==(next_receipt,next_ledger,next_pay)
                assert (final.paid_interest,final.paid_principal,final.remaining_cents,final.installment_status)==(0,5000,0,"QUITADA")
                chain=await confirm_ci_installment_chain(candidate,next_candidate,loan,read_pair)
                assert chain==(durable,final)
                closed=await project_ci_member_receipts(scope,member_ops,read_pair)
                assert (closed["paid_cents"],closed["remaining_cents"],closed["status"])==(15000,0,"QUITADA")
                assert closed["receipts"][0]==panel["receipts"][0]
                assert closed["receipts"][1]==dict(receipt_id=str(next_receipt),operation_id=residual.operation_id,
                    ledger_id=str(next_ledger),gross_cents=5000,fee_cents=0,net_cents=5000,capital_cents=0,
                    principal_cents=5000,interest_cents=0,mora_cents=0,fine_cents=0,
                    paid_after_cents=15000,remaining_after_cents=0)
                for wrong in (replace(scope,tenant_id=uuid4()),replace(scope,loan_id=uuid4()),replace(scope,membership_active=False)):
                    with pytest.raises(FinancialOperationBlocked):
                        await project_ci_member_receipts(wrong,member_ops,read_pair)
                with pytest.raises(FinancialOperationBlocked):
                    await project_ci_member_receipts(scope,tuple(reversed(member_ops)),read_pair)
                async def missing_first():
                    _,last=await read_pair()
                    return None,last
                with pytest.raises(FinancialOperationBlocked):
                    await project_ci_member_receipts(scope,member_ops,missing_first)
                assert await confirm_ci_installment(candidate,loan,read_committed)==durable
                async def forged_pair():
                    first,last=await read_pair()
                    return first,dict(last,paid_interest=1)
                with pytest.raises(FinancialOperationBlocked):
                    await confirm_ci_installment_chain(candidate,next_candidate,loan,forged_pair)
                assert await admin.fetchval("SELECT count(*) FROM public.loan_payments WHERE installment_id=$1",installment)==2
                aggregate=await admin.fetchrow("SELECT paid_interest,paid_principal,status FROM public.loan_installments WHERE id=$1",installment)
                assert tuple(aggregate)==(20,130,"QUITADA")
                assert await admin.fetchval("SELECT status FROM public.loan_installments WHERE id=$1",second)=="PENDENTE"
                assert await admin.fetchval("SELECT status FROM public.loans WHERE id=$1",loan)=="DESEMBOLSADO"
                rows=await admin.fetch("SELECT account_id,entry_type,amount_cents FROM public.ledger_entries WHERE transaction_id=$1",next_ledger)
                assert sorted((str(r["account_id"]),r["entry_type"],r["amount_cents"]) for r in rows)==sorted(
                    (str(i),side,n) for i,side,n in next_candidate.lines)
                async with pool.acquire() as c:
                    with pytest.raises(asyncpg.RaiseError,match="residual evidence denied"):
                        await c.fetchval(residual_call,TENANT,cmd.operation_id,token)
                cases.append((residual.operation_id,next_token,next_candidate,loan,final))
                residual_prior=(cmd.operation_id,token)
            cases.append((cmd.operation_id,token,candidate,loan,durable))
        await admin.execute("REVOKE EXECUTE ON FUNCTION public.r105c423_ci_reserve(uuid,varchar,text) FROM frcaixinha_mp_financial_worker")
        async with pool.acquire() as c:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await c.fetchval(residual_call,TENANT,*residual_prior)
        await admin.execute("REVOKE EXECUTE ON FUNCTION public.r105c421_ci_post(uuid,varchar,text) FROM frcaixinha_mp_financial_worker")
        for operation,token,candidate,loan,durable in cases:
            async with pool.acquire() as c:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await c.fetchval(call,TENANT,operation,token)
            async def recover():
                async with pool.acquire() as c:
                    async with c.transaction(readonly=True):
                        return json.loads(await c.fetchval(read_call,TENANT,operation,token))
            assert await confirm_ci_installment(candidate,loan,recover)==durable
        await admin.execute("REVOKE EXECUTE ON FUNCTION public.r105c421_ci_read(uuid,varchar,text) FROM frcaixinha_mp_financial_worker")
        async with pool.acquire() as c:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with c.transaction(readonly=True):
                    await c.fetchval(read_call,TENANT,operation,token)
    finally:
        await pool.close()
        await admin.close()
