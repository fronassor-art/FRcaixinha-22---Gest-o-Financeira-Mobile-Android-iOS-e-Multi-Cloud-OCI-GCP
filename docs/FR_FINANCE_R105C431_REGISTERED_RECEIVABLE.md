# R105C431 — posição individual registrada V2.3 (source-only)

Predecessor: R105C430 / bb06f59bb90c3ae33ebcaeb8455d5a3094fa37a7. Requisitos: §1.7, §2.1/2.2 do Caderno e Contrato V2.3; preservar matriz 330/2310 (nenhum aceite promovido).

- GET /api/v1/tenants/{tenant_id}/cycles/{year}/member-obligations/me/receivables/{kind}/{obligation_id}/position exige Bearer, sessão verificada e vigente, tenant do membro, cycle_id e, exclusivamente para LOAN_INSTALLMENT, loan_id. Sem seleção de outro membro nem valor fornecido pelo cliente.
- Reutiliza fr_v23_member_obligations em V23ReadTransaction, com a checagem de escopo e a auditoria integral existentes; nenhum SQL novo. Valores em centavos, principal e juros separados, mora e multa registradas separadamente. Propostas sem desembolso não são dívidas.
- Posição registrada não é cobrança, saldo bancário ou comprovante. Flags de Pix, evidência de pagamento e autorização ficam falsas. Estado atual de ciclo, aceite/política vigente e conciliação/autorizações independentes ainda precisam de prova para o checkout.
- Evidências esperadas: testes HTTP positivos/negativos em test_r105c215_http_routes.py (sessão/porta SQL sintéticas), teste da projeção efetiva no PG18 descartável em m41320_product_pg18_ci.py e CI integral no SHA. Não confundir CI com runtime Oracle.
- Nenhuma alteração de APK, PostgreSQL autoritativo, migração, credencial, provedor, flags reais ou implantação. Não autoriza gerar QR pagável ou desembolso.
