# FR Finance R105C102 — manifesto sanitizado de continuidade

Data da preparação: 18/12/2026. HEAD base:
69d79702caf653643365bfcfe01faf45ee7f861f.
Branch: atualizacao-ai-studio-9b46a63187. PR #2 permanece Draft e
issue #5 permanece aberta segundo o checkpoint recebido. Nenhum commit,
push, deploy ou comando Oracle foi executado nesta rodada.

## Evidência e escopo

Os digests privados R105C97 e R105C98 foram conferidos localmente:
f979fe5f731489b195a2d5e3da76e7bdfc7d129b1e6081eb9352096d12a909c1
e 0755e7bd6d7fa9037dda30c87a103e91b80e24776a4e52e9ce7044c42df919bf.
Os catálogos e definições SQL não integram este pacote.

A fronteira V2.3 conserva 49 funções com hashes fixados e 23 relações de
leitura. A cadeia transitiva de leitura usa public.digest, pertencente ao
pgcrypto, nas assinaturas digest(bytea,text) e digest(text,text). O
atestador verifica corpo, owner, SECURITY DEFINER, search_path, ACL e
vínculo com extensão. Os nomes de chamadas públicas inesperadas são
rejeitados. Objetos nativos sem qualificação resolvem primeiro em
pg_catalog pelo search_path fixado, sob PostgreSQL 18 atestado; não há
chamada pg_catalog qualificada nas 49 definições do catálogo privado.

## Consumidores e risco de regressão

O inventário estático em FR_FINANCE_R105C102_SQL_CONSUMERS.md localizou
48 módulos de backend com referências literais às 12 relações atingidas.
Inclui leitura de Master e Administrador, contratos, onboarding,
contribuições, empréstimos, ledger, pagamentos e conciliação. A leitura
de funções geradas dinamicamente ou SQL fora de literais exige revisão
adicional. Revogar agora os privilégios de frcaixinha_app_role quebraria
consumidores legítimos, inclusive escritas; as funções V2.3 de leitura
não autorizam substituir essas escritas.

A migração R105C100 foi revisada como artefato transacional com preflight
de banco/identidade/PG18, herança de role, owner, RLS/FORCE RLS, políticas
e ACL exata. A preflight compara grantor e grant options. Há captura
transacional das ACLs e consulta somente leitura para recibo privado
durável antes de qualquer cutover. A revogação abrange SELECT em quatro
tabelas, SELECT/INSERT/UPDATE/DELETE em quatro, SELECT/INSERT em três e
SELECT das colunas users.id e users.full_name. A inversa restaura
exatamente essas entradas sob o grantor original, sem CASCADE ou DML de
dados. A branch Oracle da candidata termina com
R105C102_CONSUMER_CUTOVER_PENDING antes dos REVOKEs. A retirada desse
bloqueio depende da migração comprovada de todos os consumidores.

## PostgreSQL 18 descartável e testes

O harness M41320 agora lê e executa o arquivo SQL candidato diretamente.
Prepara a ACL equivalente ao catálogo de referência na fixture, testa
preflight rejeitado por identidade e ACL divergente, captura ACL e
contagens de dados, executa a migração, exercita as rotas reais V2.3,
nega SELECT direto, executa a inversa e compara ACL/data antes/depois.
Também repete migração e inversa. O workflow inclui explicitamente os
três testes R105C98 de wiring, fronteira e transação.

Execução local pertinente: 279 testes aprovados, seis ignorados por
fronteiras de processo/credenciais Linux do CI, zero falhas e um aviso
de depreciação Starlette. py_compile e git diff --check passaram. O
harness PG18, os artefatos SQL e o workflow ainda não foram executados
no runner descartável: PG18_REAL=NAO_EXECUTADO. O parser YAML local
não está instalado; a validação efetiva do workflow ocorrerá no CI.

## Funcionalidades

- Membro e Administrador: rotas GET V2.3 existentes usam
  V23ReadTransaction, com token SQL e transação somente leitura.
  Telas de contribuições existentes consomem as projeções. A ACL atual
  bloqueia a ativação operacional; nenhum dado é inventado.
- Master: as funções V2.3 atuais não oferecem escopo Master. As rotas
  legadas seguem sob M41180 até existir fronteira própria.
- Empréstimos: algoritmo Price e rota de simulação existentes dependem
  de política/limite do ciclo por SQL legado. Falta projeção autenticada
  para parâmetros e saldo elegível. Nenhuma concessão é liberada.
- Notificações: faltam projeções SQL autenticadas.
- Mercado Pago/Pix: R105C62–R105C70, Vault, Orders, QR Code, journal
  sandbox, idempotência e conciliação permanecem preservados. Falta
  a reserva autoritativa da obrigação e a associação transacional ao
  journal financeiro. Nenhuma Order foi criada. M40740 permanece.
- APK: release comercial 4000311 preservado; novo build depende do
  SHA publicado, CI PG18 e homologação dos três perfis.

## Arquivos candidatos para revisão e eventual publicação source-only

SHA-256 completo, calculado em 18/12/2026. O próprio manifesto deve ter
hash externo após a última edição.

| Arquivo | SHA-256 |
|---|---|
| .github/workflows/validacao-atualizacao.yml | 13811e585adff8f41e100ead5c324a1fa3a2b39017c1cb8f6eb4c50e28859ab2 |
| backend/app/routers/product_v23.py | e44ba05cb46af588523f979100f66cf756eb9d20af37d245df2b3aa7926b0e83 |
| backend/app/v23_transaction.py | a855f517dc504e125b24116e8cabf4efb884e608a52884e91d17eac06edf507a |
| backend/app/v23_read_boundary.py | cfc46a93bb1ccd609c9c0da8c74b895e29031e4f3fcafb7b1d25bdf2d8756f72 |
| backend/app/m41150_catalog_gate.py | 7f289c68f0eb6fcdce01fc69f21c027146ae29478d8dd36eadbc62ab5fbe3b09 |
| backend/migrations/candidates/r105c100_revoke_legacy_app_read_acl.sql | 3a80d3d6ae73ed577de8bfb625e0844135776a3b87e65f7ef49a41badf3e89f5 |
| backend/migrations/candidates/r105c102_restore_legacy_app_read_acl.sql | 99585621a154b033e73e05993007b00ac3715158ecf8295eabbd8a1c0048c7e2 |
| backend/tests/m41320_product_pg18_ci.py | 2b06eddf6103222b60387f94cf639a0e90126e41fdee0838185bf0b8eb225494 |
| backend/tests/sql/m41320_v23_candidate_ci_only.sql | 48f6007b5fe0836fd5f73154ab5566c33e3008aed0b1fe3af30ecad2e7e809f2 |
| backend/tests/test_m41320_product_api_ci.py | a46a53acc92e6b546567937429777fe13d6cedeea9b69074c90f6d3db83022e4 |
| backend/tests/test_r105c98_v23_read_boundary.py | bfbdf801e81af2248eff7866ed23b8ce0d64c4a917fa53ed739b4b92e213a81e |
| backend/tests/test_r105c98_v23_read_transaction.py | c8132117f7d23f17d8badd9bd39b1ec1df507ebe28f500d12a31e6a8123e2d32 |
| backend/tests/test_r105c98_route_wiring.py | a9e66788d40610f14766ffe3470d26cceb70e169b799df3eca0a63ca0ee29675 |
| backend/tests/test_r105c97_catalog_gate.py | 1ffb1730bd36b876406cfac1ce8a4882052527db03af5ef85ecd5a73b2cfcfff |
| backend/scripts/r105c102_consumer_map.py | fffad06a149bcfc35cdf13b5fc420629c162a6899f59cf95f8bb55840cef1386 |
| docs/FR_FINANCE_R105C102_SQL_CONSUMERS.md | 59b56abe4f713ea1ea454e0f5a21cf00aa7e1a327900daabef69c2a34b7dd2d3 |
| backend/migrations/candidates/r105c102_acl_receipt_readonly.sql | c762682eab1d696f6f919368bca1b471d7e3f92cff758b3696c0c2ef1bb14734 |

Este manifesto também é candidato. Excluem-se os catálogos privados,
o probe local de catálogo, a cópia oculta R105C100 anterior, runbooks
privados e todos os artefatos operacionais antigos não listados.

## Próxima dependência concreta

1. Revisão independente dos arquivos listados e publicação source-only
   mediante autorização do proprietário.
2. CI integral no novo SHA, especialmente M41320 com PostgreSQL 18 real.
3. Integrar e provar os consumidores legados por fronteiras específicas
   de leitura e escrita; manter M41180 e M40740.
4. Somente então revisar o bloqueio Oracle da migração, obter autorização
   operacional específica, capturar ACLs em arquivo privado 0600, aplicar
   SQL e backend de forma coordenada, validar readback e testar perfis
   fisicamente. Implantação e alterações financeiras exigem autorizações
   separadas.

PIX_REAL=OFF. PAGAMENTOS_REAIS=OFF. ATIVACAO_REAL=OFF.
PRODUCTION=BLOCKED. Decisão de entrega e primeiro pagamento: NO-GO.
