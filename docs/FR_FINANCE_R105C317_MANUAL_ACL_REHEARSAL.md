# R105C317 — ensaio da ACL mínima de recebimentos manuais

Base 36f5c87c7e55d40a5a597f4d99b4cf8edd823274; R105C315 source-only, CI 169/169. Evidência de Oracle R105C316: cinco hashes PASS (actor, record, review, receipt, state), todos SECURITY DEFINER sob frc_ai_v23_owner; record/review sem EXECUTE do app; 14 relações com RLS forçado, nenhuma escrita direta app, cinco tabelas de lançamento sem INSERT do definer, contribuições e contas sem UPDATE. O predecessor deve permanecer íntegro. CTM 6.3, 7.1, 7.2 e 7.5; RET-11/12, TEC-07 e FINANCIAL_RECONCILIATION; 330/2310 sem mudança de aceite.

## Rehearsal (somente PG18 descartável existente)

O teste `exercise_r105c317_manual_acl` do M41320 exercita os mesmos objetos e perfis já existentes no PG18 CI. Dentro de uma transação revertida em todos os casos, remove ACL direta do app nas 14 relações e todos os EXECUTE V2.3 exceto record, review e receipt. Limita grants de INSERT/UPDATE do definer nas relações afetadas a:

| Relação | INSERT | UPDATE |
|---|---|---|
| fr_v23_receipts | tenant_id, cycle_id, contribution_id, request_id, actor, cents, method, occurred, reference, evidence | nenhum |
| fr_v23_events | receipt_id, tenant_id, request_id, actor, action, occurred, evidence, ledger_id | nenhum |
| ledger_accounts | tenant_id, cycle_id, cycle_account_kind, account_code, account_name, account_type, balance_cents | balance_cents |
| ledger_transactions | tenant_id, cycle_id, transaction_date, description, reference_id | nenhum |
| ledger_entries | tenant_id, transaction_id, account_id, entry_type, amount_cents | nenhum |
| contributions | nenhum | amount_paid, payment_status, due_status, paid_at |

Preserva, somente para bloqueios de linha, os direitos de UPDATE da fixture de identidade (sessions, users, tenants, memberships), já acompanhados das políticas restritivas de não escrita; usa políticas RLS de escrita existentes na fixture CI. O ensaio verifica registro/replay, confirmação, leitura pelo membro, contestação, estorno, membro sem permissão de registro/confirmação, token inválido, DML direto negado, e rollback de valores, lançamentos e ACLs de tabela, coluna e função. O teste utiliza SET LOCAL ROLE apenas no PG descartável; não representa uma conexão de produção. O restante do M41320 usa o login real descartável e a API original, mas não sob esse recorte temporário.

## Próximo passo de liberação

Esta não é uma migração Oracle. O recorte de ACL precisa ser transportado para um artefato operacional revisado, com políticas RLS específicas do definer, hashes e ACLs exatos, preservação de todas as interfaces de consulta admitidas, mecanismo de liberação independente que não contorne M40840 e plano de backup/rollback comprovável. As permissões do app para outras mutações, Pix e SaaS permanecem negadas no candidato real. A prova de autorização e custódia, aceite jurídico e conciliação documental ainda não foram concluídas. O ambiente de produção e a base autoritativa permanecem intocados; não aplicar os comandos da fixture à Oracle.
