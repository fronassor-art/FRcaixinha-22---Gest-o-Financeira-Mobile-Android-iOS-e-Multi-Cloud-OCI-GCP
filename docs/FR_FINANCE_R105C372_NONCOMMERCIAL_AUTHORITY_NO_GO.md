# R105C372 — autorização não comercial de homologação (candidato source-only)

Predecessor 8b6d968f8f732f3b1b7efe72b2a5a2ca37e0607e:
R105C371=SOURCE_SYNC_PASS; CI integral 171/171. Aprovação do operador
restrita a desenvolvimento/testes; nenhuma criação de registros autoritativos.

## Escopo e decisão de desenho

Contrato e Caderno Mestre vigentes mantêm licenciamento comercial, segregação,
aceites e gates externos. A exceção de homologação proposta não é um plano
SaaS, pagamento aprovado, entitlement ou autorização financeira; não altera
fr_v23_license nem qualquer consumidor. A análise do SQL canônico CI
m41320 encontrou consumo de licença em ativação, ciclo, convite de ciclo,
aceite de política, admissão interna, despesas e reservas. Não se libera o
último par nem os recebimentos manuais por associação.

O candidato isolado em backend/scripts contém três escopos independentes:
DRAFT (ativação do rascunho), CYCLE (aceite B do administrador, abertura de
um ciclo manual), ADMISSION (convite de ciclo, aceite da política pelo
membro e admissão). Os UUIDs efetivamente gerados pelo cadastro canônico
substituem somente mediante vinculação e nova revisão os UUIDs preliminares
do plano R105C360; não se força o ID do banco. A fase de admissão exige
identidade e vínculo já verificados, contrato B, ciclo e hash de política.
Cadastro, convites de identidade e prova de titularidade do e-mail seguem
como dependências separadas, não implementadas por este candidato.

O formato fixa oficial, tenant de teste, admin, revisor independente,
convite e aceite A; vincula baseline/draft e, quando pertinente, documento
B/hash, calendário e membro/vínculo/ciclo/política. Cada ação tem UUID
distinto e digest de payload; ordem exata, ator por etapa, expiração
máxima de duas horas, revogação, sem associação externa e sem registros
comerciais ou obrigações anteriores; flags reais OFF. Calendário de
R105C360 (10/01–10/12 e fechamento 20/12), MANUAL, R$150, 15/85,
90 dias/3 competências, uma cota. Nenhum privilégio é concedido.

A função retorna REVIEW_ONLY_MATCH e runtime_authorized=false. O digest
não é assinatura ou prova de autorização; o adaptador futuro deverá
obter digest e fatos de custódia independente, proteger contra troca de
arquivo e manter locks até commit. Os fatos de entrada NÃO podem vir do
cliente. Não existe integração FastAPI, executor, permissão de instalação,
autorização operacional, armazenamento persistente ou emissão de permit.
O review não consome requisição: chamadas concorrentes podem retornar
review idêntico; transação, deduplicação e recuperação após commit
ambíguo ainda deverão ser implementadas no executor, com testes reais.
O histórico apresentado recusa replay já concluído, sem alegar
idempotência transacional. Não substitui o grant/lock SQL R105C368.

## Evidências e rastreabilidade

- Identidade/escopo/validade/flags: test_r105c372_homologation_authority,
  sete métodos, cenários negativos com troca de tenant, ator, hashes,
  ações financeiras e regras de ciclo; sem I/O.
- Rascunho canônico: extensão R105C370 para a suíte existente M41410,
  após registro real HTTP CI e grant temporário. Usa IDs de convite,
  aceite, revisor e tenant observados, conta vínculos e verifica
  fingerprint oficial e ausência de registros comerciais. Digest e
  flags neste experimento são dados sintéticos CI, não custódia Oracle.
  Espera R105C372_CANONICAL_SCOPE_REVIEW_ONLY=PASS. A função comercial e
  trigger de ativação continuam negadas no teste anterior.
- CYCLE/ADMISSION: testes offline de contrato somente, sem executar SQL
  de ciclo/admissão ou activar rascunho canônico. Não é homologação real.
- Matriz 330/2310: nenhuma promoção de estado; issue #5 permanece NO-GO.

Próximo pacote: executor candidato restrito e trilha transacional em PG18
descartável, com nova vinculação das IDs canônicas, prova de identidade
fictícia sem simular verificação de terceiros, decisão independente de
custódia e escopo, provas de não interferência na licença comercial,
rollback e manutenção do bloqueio de despesas/reservas/pagamentos.
Não aplicar na Oracle sem revisão e autorização específica.

Sem SQL de migração, implantação, APK release ou conexão Oracle.

## R105C372.1 — correção de parametrização da integração CI

CI do SHA 879f59a6ae332e17838cddfa496ede466a18a749: 169/171, jobs
principais push 52810764298 e PR 52810785404 falharam com ProgrammingError
do psycopg ao interpretar o caractere % literal na consulta parametrizada
de domínio sintético. O APK debug dependente ficou skipped. Não alterar
a condição de identidade: o padrão LIKE passa como parâmetro vinculado,
com a mesma semântica. Regressão offline adicional inspeciona os dois
comandos parametrizados do hook canônico. CI PG18 real ainda necessária;
sem sync do SHA com falha. Nenhuma mudança em licença, ACL ou SQL de migração.
