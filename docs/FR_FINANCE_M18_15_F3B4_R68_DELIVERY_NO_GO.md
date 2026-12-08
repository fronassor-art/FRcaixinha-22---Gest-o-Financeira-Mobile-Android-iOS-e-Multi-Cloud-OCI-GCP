# R68 — entrega SSH pinada (NO-GO)
Base 008197b96d0ba00dd3a4f40349720ddc2cc214cf; R67 161/161, run 47910262059.
CP26-0215, CP26-0265, CP26-0022, CP26-0076: sem aceite operacional.
36 blobs pinados: 32 históricos R58 e R63/R65/R66/R67.
R68 entrega apenas cifrado pelo Debian; reusa localizador OCI verificado,
chave e known_hosts existentes, SSH estrito sem forwarding e sem retry.
Bootstrap remoto valida bundle, escopo e todos os blobs antes de importar.
Lock existente exclusivo, arquivos temporários 0400, cleanup e prior_absent
antes de liberar resultado v2 vinculado a desafio, bundle e três capturas.
O resultado remoto não é recibo local persistente nem autorização de R59.
CI offline testa pins reais, adulteração, framing, cleanup e SSH argv.
Entrada nativa, custódia e frescor R62 e recibo local agora implementados abaixo.
Ainda falta integração R59 e evidência de execução autorizada na VM.
Nenhuma operação OCI executada, nenhum SQL alterado.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.

## Complemento de entrega — entrada nativa no próprio R68
Sem novo módulo de produto. Usa três backups existentes e hashes explícitos,
ancestralidade, checkout limpo, confirmação específica, leitura PG18 antes/depois,
composição R63, SSH R68 e publicação local atômica 0600 do recibo v2.
O recibo não é R58, não autoriza R59 automaticamente e não prova write freeze.
Se o backup mudou, falha sem retry e sem criar nova captura automaticamente.
CI adiciona testes de recibo, drift e publicação. Operação real ainda não executada.

## Integração ao executor R59
R59 aceita recibo R68 v2 sem conversão para R58 v1, mantendo suporte histórico.
Valida custódia 0600, hash, esquema, UTC, ancestralidade, pin R68 e bundle;
reabre as três capturas cifradas existentes e confere cada frame, sem PG.
Reusa review/apply R41, digest de revisão, manutenção e rollback R59.
O recibo é prova local de ensaio isolado, não restauração persistente nem cutover.
Sem autorização de operação, sem novas funções de produto, sem mudança SQL.

## Correção operacional após R68 EOF repetido
R27 e ensaio inicial R68 confirmaram SSH, oferta e limpeza; duas tentativas reais
terminaram R6_EOF sem recibo. Não atribuir causa definitiva sem evidência.
O R68 agora preserva códigos restritos de falha remota e Debian, distingue EOF
antes da oferta e antes do recibo e imprime fases locais sem dados sensíveis.
Testes adicionados de framing negativo e subprocesso bidirecional real sintético.
Nenhum retry automático, nenhuma redução de segurança, nenhum novo SQL.

## EPIPE após transmissão R68 (operador)
Último retorno R68_BROKEN_PIPE após envio local dos três cifrados, sem recibo.
Fechamento prematuro agora drena frame terminal estrito e espera EOF/exit;
nenhum upload incompleto pode produzir sucesso. Distinguir SSH/DEBIAN sem
frame, falha interna no staging OCI e pós-recibo nativo. Nenhum retry.
Testes reais de subprocesso com input fechado, erro sanitizado, ausência de
frame, recibo indevido e status incoerente. Sem operação real ou dados de clientes.
Causa interna OCI ainda não demonstrada; requer prova operacional separada.

## EOF sem recibo após oferta e três cifrados (auditoria OCI)
Operador: VM ativa, sem resíduos PG/workspace, 11,1 GiB disponíveis; journal
kernel sem linhas e dois eventos de desconexão SSH. Não prova causa interna.
R68 recolhe exit real antes de classificar EOF e drena stderr concorrentemente
com memória limitada, sem logs brutos; somente fases fixas e razões restritas.
R67 indica recepção verificada, limpeza da identidade, início/retorno do worker
privado e preservação; staging/recibo continuam exigidos, sem aceite via stderr.
Testes com subprocessos, inundação stderr, EOF, rc 255/1/0 e recibo inválido.
Sem alteração de SQL, retry, promoção, configuração OCI ou banco autoritativo.

## R67 worker framing — operator R68_WORKER_BAD_FAILURE
Operator on 6bea6980876e: authenticated offer and three encrypted frames sent,
R67_WORKER_BAD_FAILURE returned. The pinned R8 mount_scope always prints
R8_ORIGINAL_AND_CANDIDATE_LOWER_READONLY=PASS after validating the overlay.
R67 previously rejected this prefix on both success and failure. Corrected
exact ordered success contract and optional fixed failure prefix, preserving
nonzero-exit rejection, cleanup, no promotion and strict unknown-output denial.
Regression uses actual historical mount_scope with mocked syscalls plus
subprocess pipe tests. The underlying remote restore outcome remains unproven;
no claim of CP26-0265 / CP26-0215 / CP26-0076 acceptance or production.

## R63 typed COPY equivalence — operator R67_WORKER_COMPOSE_R63_UNCHANGED_COPY
On c600c25e92df, R68 reached COMPOSE and rejected unequal COPY text for
an unchanged table. Existing R20 proves typed equivalence (e.g. timestamptz
UTC versus -03), not arbitrary normalization. Reuse R19 temporary-table
reconstruction and exact report fingerprints for BOTH protected and fresh
archives, against verified E6 metadata; retain protected bytes on unchanged
tables and use only the authorized fresh delta. R63 literal comparator,
protected template, sequence checks, post-restore fingerprints and rollback
remain mandatory. CI exercises PG18 timezone dumps, NULL/text/instant and
changed-data tampering, protected tampering and transactional FK rollback.
Actual representation causing operator failure is not independently known.
No SQL migration or original DB change. CP26-0265 remains pending OCI receipt.
