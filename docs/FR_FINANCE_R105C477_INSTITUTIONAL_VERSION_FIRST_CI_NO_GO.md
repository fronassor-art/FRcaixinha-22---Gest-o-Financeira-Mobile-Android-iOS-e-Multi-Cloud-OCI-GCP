# FR Finance R105C477 — versionar antes de reservar (CI, NO-GO)

Data: 01/01/2027. Predecessor: `87ec369f603a0f2c34affd78508078c7b7efc67f`, PR #2 Draft, branch exclusiva.

## Evidência observada no predecessor
173/175 workflows success. Gerais push 53196876834 e PR 53196886869: 5/7 jobs aprovados, PG18 M42800 falhou e APK debug skipped. Ambos os logs comprovam `R105C475_ACTUAL_TABLE_ISSUANCE_FENCE_ROLLBACK_CI=PASS`, mas a segunda suíte, em tentativa sobre snapshot RR obsoleto, recebeu `CheckViolationError` na restrição `r105c475_disjoint_domains` em lugar de 40001. Isso foi uma rejeição, não uma concessão concorrente; o gate de serialização específico não foi comprovado.

## Correção e regressão
Em `backend/tests/m41320_product_pg18_ci.py`, a função sintética `r105c475_ci_reserve_institutional` altera primeiro somente a revisão da linha de exclusão, antes de atribuir o intervalo institucional. A avaliação de CHECK do novo intervalo não deve anteceder a detecção de versão obsoleta. O segundo UPDATE continua sujeito à mesma restrição; ambos pertencem à transação da concessão, sem COMMIT parcial. A função comercial mantém sua atualização de revisão seguida de agregação.

Teste real da suíte M42800 mantém as duas ordens de concorrência e o CHECK exato. Acrescenta estado da revisão e multirange antes/depois da suspensão, visibilidade antiga em RR, exigência exclusiva de 40001 e ausência de alteração após rejeição, repetição em transação RR nova permitida e revertida, conferência de estado e nenhuma concessão persistida. Não se amplia o conjunto de erros aceitos. Marcadores exigidos: R105C475_ACTUAL_TABLE_ISSUANCE_FENCE_ROLLBACK_CI, R105C475_ACTUAL_COMMERCIAL_TRIGGER_LOCK_ORDERS_CI e R105C477_STALE_RR_VERSION_FIRST_AND_FRESH_RETRY_CI, em ambas CIs gerais. DDL embutido SHA256 `9fd4af675f3ec919a8e6f33e4c9b0fc30ad26c2b779d30f28e25ebd3f1b8bf26`. Verificação local: AST, delimitadores SQL, ordem estática e diff; PG18 real aguarda CI.

## Preservação
Parâmetros aprovados em R105C475 inalterados; Caderno/Contrato V2.3 e matriz 330/2310 intactos. Nenhum SQL operacional, alteração ACL real, migração, concessão, ciclo, pagamento, deploy, reinício ou sincronização Termux. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF; produção bloqueada. Preparação de checkout e emissão comercial antes de cobrança continuam exigindo fence e revisão operacional independente, além de catálogo Oracle R105C473/identidade autorizada e rollback/backup testado. Pix e pagamento manual permanecem entrega conjunta.

CI integral e gerais 7/7 no SHA exato ainda pendentes; não autoriza aplicar SQL ou liberar APK.
