# R105C374 — executor transacional reduzido de homologação não comercial (NO-GO)

R105C373=SOURCE_SYNC_PASS, predecessor cbf356e5c2c7b95b8c933d679f00e39a6815f2ba,
CI integral 171/171. Autorização R105C372 exclusivamente source-only.

## Implementação e escopo

backend/tests/r105c374_transactional_homologation_pg18_ci.py usa o mesmo
serviço PG18 descartável R105C362/R105C368, sem porta do host, sem DSN
externo, com identidade CI e usuário postgres conferidos. O caso cria
um novo conjunto totalmente sintético na mesma base de CI, sem tocar
nos registros do tenant oficial simulado nem modificar o caso R105C368.
Não é schema canônico nem executor de produção. As tabelas e funções
r105c374_* são instaladas apenas na CI descartável; SECURITY INVOKER,
sem EXECUTE/ACL para a aplicação. Sem migração versionada.

A autorização R105C372 é exercitada nos seis pedidos/etapas, com scopes
e payloads vinculados independentemente. A custódia do digest é um
fixture confiável de CI, não assinatura ou prova real. O adaptador SQL
bloqueia o conjunto de tabelas do modelo em ordem fixa (modo conservador
exclusivamente para CI), bloqueia permit e estado, valida escopo, prazo,
revogação, ator, payload, sequência e integridade do diário. O pedido e
a alteração do modelo são persistidos na mesma transação. Replay igual
é somente leitura, exige validade e readback; conflito, drift ou replay
fora do escopo negam. APPLIED_CI é estado dentro da transação, não
declara commit antes da confirmação do cliente.

O rascunho recebe status modelado pela coluna note; aceite B, convite e
consentimento são eventos ordenados no diário reduzido, não aceites
legais ou verificação externa de identidade. Abertura cria ciclo/política
MANUAL de modelo, R$150, 15/85, 90 dias/3 competências, uma cota e datas
2027-01-10 a 2027-12-10. Admissão cria um vínculo no modelo e doze
contribuições fictícias de R$150, não recebimentos nem ledger. O registro
do membro é setup explícito de fixture entre ciclo e admissão; não
constitui executor de cadastro nem prova de titularidade real.

## Provas planejadas no PG18 descartável

- R105C374_DRAFT_ATOMIC_CONCURRENT_REPLAY: falta de permit, app role,
  tenant/ator/digest incorretos, rollback e dois concorrentes, replay
  após descarte de resposta.
- R105C374_MANUAL_CYCLE_ATOMIC_ORDER: ordem, payload HYBRID negado,
  rollback após inserir ciclo/política e disputa do mesmo pedido.
- R105C374_ADMISSION_12_OBLIGATIONS_ATOMIC_CONCURRENT: ausência de
  membro, consentimento de ator errado, ordem, rollback de admissão/
  contribuições e disputa, readback das doze competências exatas.
- R105C374_EXPIRY_REVOCATION_AND_DRIFT: rejeição de replay após desvio,
  expiração e revogação; histórico preservado.
- R105C374_OFFICIAL_14_HASHES_24_EXECUTE_UNCHANGED: compara fingerprints
  e perfil EXECUTE do oficial antes/depois e dentro de cada ação.
- R105C374=REDUCED_TRANSACTION_EXECUTOR_CI_PASS: só será evidência após
  saída real da execução GitHub.

Validação local: sintaxe Python e seis decisões R105C372 com escopos
fixture. Sem PG18/Docker local nesta rodada; execução SQL depende do
workflow existente frfinance-r105c360-fixture-plan-ci. Não se promove
requisito 330/2310 nem se alega recuperação real de commit ambíguo
por perda de rede (simulação por descarte de resposta e replay).

## Próxima fronteira

Integrar executor e custódia à identidade canônica e às operações reais
da API/PG18 descartável, sem mudar licença comercial, com proteção
transacional granular, revogação e idempotência. O desenho ainda não
autoriza instalação, ACL, mudança do licenciamento real, novos registros
Oracle, divulgação ou movimentação; issue #5 e PR #2 draft preservados.
Nenhuma alteração de runtime, banco autoritativo ou flags reais.

## R105C374.1 — correção de análise PL/pgSQL

CI do SHA f136b18f5ddd04c8db5c6bf94d5f8944f20ac59f: 169/171,
CI geral push/PR aprovada, workflow R105C360 push 52816561917 e PR
52816576693 falharam ao instalar o DDL de teste (syntax error at end of
input, primeiro CASE diretamente em expressão IF). Agrupar a expressão
IF completa e os operandos CASE conserva integralmente as condições,
inclusive o CASE de ator na função executor. Não retirar nenhum teste
ou predicado. Sintaxe Python e agrupamento verificados localmente;
a compilação PL/pgSQL e o exercício de transações exigem a nova CI
PG18. Nenhuma sincronização do SHA com falha e nenhuma alteração em
Oracle, SQL de migração, app, licença, ou privilégios operacionais.
