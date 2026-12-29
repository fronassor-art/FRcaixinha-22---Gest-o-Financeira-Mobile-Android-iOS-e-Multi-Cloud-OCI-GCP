# R105C314 — recibos manuais: confirmação transacional por leitura correlata

Base: 9c8703687eb857a2dbc47a207efac2a3a3613410, R105C313 source-only confirmado, CI 170/170. Requisitos relacionados: CTM 6.3, 7.1, 7.2 e 7.5; RET-11/12, TEC-07, FINANCIAL_RECONCILIATION (evidência parcial, não aceite). Nenhum dos 330 IDs e 2310 passos foi promovido.

- Registro `fr_v23_record`: após ACK UUID válido, consulta `fr_v23_receipt` com o mesmo bearer, tenant e UUID retornado, dentro da mesma transação. Verifica contribuição, centavos, modalidade e data imutáveis; replays podem reportar estados posteriores. Retorna apenas o ACK original.
- Conferência/contestação/compensação `fr_v23_review`: estado retornado deve coincidir com a projeção do mesmo recibo antes do commit. Nenhuma nova mutação, retry ou prova bancária. Falha na leitura/validação aborta a transação.
- GET individual no executor exclusivamente de leitura: valida a forma do recibo e a identidade solicitada antes de retornar.
- Testes: M42854/M42914 estendidos para ACK válido com readback divergente, rollback, concorrência no executor e commit ambíguo; M41320 PG18 inclui mesma referência com request ID e centavos diferentes. CI comprova somente o ambiente descartável.

## Fronteira de liberação ainda pendente

A instalação Oracle R105C297 é de consulta; conforme R105C308/309, `fr_v23_record` e `fr_v23_review` existem, mas o app não tem EXECUTE. `require_v23_runtime_release` segue 503 e M40840 NO-GO. Não aplicar GRANT isolado nem remover guards. A etapa operacional precisa de revisão independente do catálogo/digests/ACL transitiva e RLS, prova de isolamento e de restauração, aceitação do instrumento e da evidência documental da caixinha, plano de privilégios e rollback, aceite explícito da finalidade, homologação real de perfis e prova de conciliação conforme origem. O token Mercado Pago validado em GET não prova recebimento nem autoriza SaaS ou Pix.

Sem migração, deploy, DB live, credencial, movimento de fundos ou liberação de produção. APK comercial pendente; PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL=OFF.
