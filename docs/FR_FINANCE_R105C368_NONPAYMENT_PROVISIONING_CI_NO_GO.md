# R105C368 — experimento PG18 separado de licença comercial (NO-GO)

Operador confirmou R105C367-A=SOURCE_SYNC_AND_BASELINE_PASS em
05b825187981da62fc1eee89043970b3a4f2d33d. Baseline local íntegra,
FRESH_INVENTORY=NOT_ATTESTED. Sem acesso ao PostgreSQL autoritativo.

A função comercial fr_v23_license no candidato M41320 exige entitlement,
preparation, pagamento APPROVED, provider Mercado Pago, identificador
do pagamento, datas de pagamento e conciliação, aceite contratual e
preço exato. Não fabricar tais registros na Oracle nem relaxar o predicado.
O guard atual de onboarding retorna 503. O executor CI não será instalado.

## Experimento concreto no mesmo PG18 descartável R105C362
O teste usa o mesmo container GitHub Actions sem porta publicada, já com
as 14 relações mínimas sintéticas e caixinha simulada do R105C362. O
guard exige frcaixinha_ci, postgres, socket Unix, porta 5432 e PG18.
O SQL está somente em teste Python; nenhuma migração, arquivo .sql ou
função de runtime é alterada. Cria uma autorização de teste e um grant
separado do comercial (CI_NONPAYMENT_ONLY); limite experimental dois
atores e uma cota. Não chama PSP, não gera pagamento ou entitlement SaaS
comercial, não cria credenciais ou envia mensagens.

A transação experimental cria dois usuários simbólicos, um tenant e dois
vínculos, e o grant, com IDs sintéticos e escopo pré-registrado. Testa
recusa da caixinha oficial, colisão, APP sem EXECUTE, rollback, disputa de
dois clientes com mesmo pedido, replay, pedido diferente, deriva de vínculo,
expiração, revogação e preservação do registro de grant. Compara os 14
fingerprints da oficial fictícia antes/depois e o conjunto 24 EXECUTE.

## Limitações e próximo passo
O teste é deliberadamente incompatível com Oracle. Modelo mínimo, não
as tabelas completas do produto, sem identidade real, documentos ou
consentimento. Não é executor de contratação V2.3, não altera
fr_v23_license, não autoriza ciclo/admissão, não prova RLS de produção
ou inexistência de alterações fora do escopo. A tabela e os labels
CI_* são só protótipo, não migração operacional. Os dois limites
experimentais não alteram planos comerciais nem contrato.
Para integração futura, revisar modelo canônico e autoridade específica
de homologação, política de licença sem pagamento e efeito contratual,
execução com privilégio mínimo, custódia, RLS, ciclo/admissão, provas
de autorização separadas, backup restaurável e rollback. Não contornar
o executor oficial ou as 24 permissões. Matriz 330/2310 sem promoção.

Corrigida a instrução R105C366 para execução via python -B -m.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
