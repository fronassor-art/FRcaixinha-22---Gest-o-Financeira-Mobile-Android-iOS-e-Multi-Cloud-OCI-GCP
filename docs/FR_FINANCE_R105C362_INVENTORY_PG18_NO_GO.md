# FR Finance R105C362 — ensaio do inventário no PG18 descartável (NO-GO)

Predecessor: 7b9b5c6eee1d95770f80901778467bb5d6eb6937.
R105C361=SOURCE_SYNC_PASS confirmado pelo operador; sem alterações no runtime
ou banco. Autorização source-only R105C360 permanece o limite.

O workflow específico ganhou job com serviço postgres:18, banco frcaixinha_ci,
sem porta publicada e sem bind mount de dados do host. Identidade do container
é obtida do próprio serviço Actions e validada antes de qualquer conexão.
Apenas docker exec com socket Unix interno, nunca URI externa, SSH ou Oracle.
O SQL original do R105C360 é executado primeiro e deve recusar o serviço CI.
Em seguida, um envelope exclusivo de teste substitui exatamente quatro
identificadores fixos da identidade/role; o gerador original não muda.

O teste usa schema-shaped fixtures mínimas sintéticas, não restauração nem
cópia da caixinha oficial. Cria 14 relações e 24 assinaturas simuladas em PG18,
testa inventário positivo, vínculo do administrador/membro, cada hash,
repetibilidade, read-only, colisão de ID, segundo tenant, deriva de EXECUTE
inclusive mantendo a contagem de 24 e modificação/reversão de todos os hashes.
As operações de teste só existem no serviço descartável. Nenhuma chamada API,
nenhum SQL autoritativo, nenhum provisionamento ou autorização financeira.

Limites: este ensaio executa o SELECT, funções de hashing e semântica de
transação reais do PostgreSQL 18, mas não prova equivalência estrutural integral
com o esquema autoritativo nem o RLS efetivo ou comportamento das funções
financeiras. A função de inventário deve ser validada no esquema real somente
por auditoria explicitamente autorizada; não se permite mudar identidade,
ACL ou política para fazer o ensaio passar. O fingerprint cobre apenas as
14 relações previstas pelo R105C360 e não prova ausência de outras escritas.

A próxima fase após CI integral e sincronização permanece revisão do inventário
read-only, depois candidato de provisionamento pelo fluxo de produto, com
aprovação separada. Sem alteração da matriz 330/2310; nenhum aceite real.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
