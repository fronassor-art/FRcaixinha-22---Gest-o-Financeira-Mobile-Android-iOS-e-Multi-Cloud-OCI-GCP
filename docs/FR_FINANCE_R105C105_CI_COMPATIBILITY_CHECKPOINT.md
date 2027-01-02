# FR Finance R105C105 — compatibilidade CI source-only

Base: `22cf1e7df4e1036b880c6bdd9d8c3245d65e0722`, branch
`atualizacao-ai-studio-9b46a63187`. A PR #2 segue Draft e a issue #5
aberta conforme R105C104. Este pacote não foi publicado nem executado na
Oracle. O manifesto R105C102 foi preservado como recibo histórico; seu hash
é `30a0f3c62ca25a88509a739b38607520d1f046ca4067813945420d878daad560`.

## Falhas R105C104 e correções preparadas

1. M42540_TREE: o planejador histórico percorria todo SQL em
   `backend/migrations` e rejeitava caminhos fora do padrão numérico da
   raiz. Agora conserva o catálogo histórico intacto e verifica, em inventário
   separado e fechado, exatamente três SQL em `candidates/`. Cada entrada
   tem `CANDIDATE_ONLY`, `DO_NOT_APPLY`,
   `OPERATIONAL_AUTHORIZATION_REQUIRED` e `apply_authorized=false`.
   Caminho desconhecido, ausência, hash divergente ou manifesto divergente
   falham antes do plano. M40800 continua a classificar esses arquivos como
   delta que exige revisão independente.
2. M42855 e M42820_PINNED_SQL_CHANGED/M42851: o fixture histórico
   `m41320_v23_candidate_ci_only.sql` foi restaurado exatamente do commit
   `69d79702caf653643365bfcfe01faf45ee7f861f`, blob Git
   `243d7fd1ae841f85f9531118855741956151ad75`. Seu SHA-256 é
   `70502c69d1e387994e0c4e16e0b83505a86b0f3d3ce713ec771724b7c110e3ab`.
   O conteúdo de busca SQL atualizado permanece em
   `r105c102_v23_attested_ci_only.sql`, blob Git
   `df3e7af3b3ec21b3e4f4d0902e81c16dde5dc6c4`, SHA-256
   `48f6007b5fe0836fd5f73154ab5566c33e3008aed0b1fe3af30ecad2e7e809f2`.
   M42855, M42820, M42851 e M42871 seguem no fixture original. O plano
   de revisão M42810 também permanece coerente com esse caminho e blob.
   Somente o ensaio novo M42800 e o teste de wiring R105C98 usam o fixture
   atualizado. A linha do fixture no manifesto R105C102 descreve o snapshot
   publicado em R105C104; o novo caminho acima registra sua continuidade.

## Inventário fechado dos candidatos SQL

Os três corpos SQL candidatos não mudaram nesta rodada:

| Caminho | SHA-256 |
|---|---|
| backend/migrations/candidates/r105c100_revoke_legacy_app_read_acl.sql | 3a80d3d6ae73ed577de8bfb625e0844135776a3b87e65f7ef49a41badf3e89f5 |
| backend/migrations/candidates/r105c102_restore_legacy_app_read_acl.sql | 99585621a154b033e73e05993007b00ac3715158ecf8295eabbd8a1c0048c7e2 |
| backend/migrations/candidates/r105c102_acl_receipt_readonly.sql | c762682eab1d696f6f919368bca1b471d7e3f92cff758b3696c0c2ef1bb14734 |

O planejador confere também o manifesto R105C102 e a identidade dos blobs
Git. A verificação histórica de SQL110–SQL113 e os controles de aplicação
local permanecem ativos. Nenhuma migration é aplicável por este plano.

## Testes e limite da evidência

Os testes locais pertinentes de M40800, M42540, M42820/M42851, M41320,
R105C98 e R105C105 passaram. Os testes R105C105 cobrem classificação
positiva, arquivo desconhecido, ausência, alteração de blob, alteração de
manifesto, pins históricos e preservação dos blobs SQL110–SQL113.
`git diff --check` e compilação Python passaram. A migração candidata, a
inversa e o isolamento V2.3 em PostgreSQL 18 descartável continuam
**não executados nesta revisão**; dependerão da CI de um futuro commit
autorizado. Não houve instalação, acesso à Oracle ou leitura de segredos.

## Arquivos exatos candidatos à revisão e publicação posterior

| Caminho | SHA-256 |
|---|---|
| .github/workflows/frfinance-m40800-security-migration-preflight-ci.yml | 82c32461708e36078d71e9f907214b05e37f31da57a20176f7823157d83ae7f6 |
| .github/workflows/validacao-atualizacao.yml | 96c7c2d147dd4e29cc32feec0bd393b12be8f763964d0d2c724275a1359eac06 |
| backend/scripts/frfinance_m42540_release_schema_plan.py | 836559b90cfa9e015657ce7945b78f88f2d2eb5020fbe39d1349269ce7e255bb |
| backend/tests/sql/m41320_v23_candidate_ci_only.sql | 70502c69d1e387994e0c4e16e0b83505a86b0f3d3ce713ec771724b7c110e3ab |
| backend/tests/sql/r105c102_v23_attested_ci_only.sql | 48f6007b5fe0836fd5f73154ab5566c33e3008aed0b1fe3af30ecad2e7e809f2 |
| backend/tests/test_r105c98_route_wiring.py | e446bd56bc57c7cb165a6b994a495444f612b790afb03a7bed1231c4fa7c4b2c |
| backend/tests/test_r105c105_ci_compatibility.py | d5ca67d905021e9480a810ef433f12e0272754f2ae1e0f300e50e91dd56d0ab7 |

Este documento é o oitavo arquivo candidato; seu hash é externo após a
última edição. Nenhum arquivo operacional privado ou catálogo Oracle integra
o pacote. Não houve commit, push, deploy ou migração.

M41180 e M40740 preservados. `PIX_REAL=OFF`, `PAGAMENTOS_REAIS=OFF`,
`ATIVACAO_REAL=OFF`, `PRODUCTION=BLOCKED`.
