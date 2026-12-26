# M42220 — prova candidata independente para convite nominal (NO-GO)

Base M42210 e9fb577ab7e15261a452b72b1770c308c77e4997, confirmada pelo operador no Termux: 146/146 workflows, 7/7 principal, 111 testes específicos e APK debug 4000053. A issue #5 permanece aberta.

## Implementação e rastreabilidade
Contrato/Caderno V2.3: 2.9, 3.1-A.1, 6.1/6.1-A.2, TEC-02/09; CP26-0018/0019/0020 e CP26-0073 (vínculos M42210); gates INVITE_TRANSACTION e MAIL_OUTBOX; AT-47/48. Sem promoção de IDs/etapas.
- backend/app/m42220_invitation_proof_candidate.py: comando canônico com domínio separado por autoridade Ed25519, duas chaves públicas distintas, ator/sessão/tenant/documento/hash/destinatário (digest já protegido pelo chamador), finalidade, vigência e nonce. Somente TENANT_ADMIN -> TENANT_MEMBER. Master não recebe autorização.
- backend/tests/test_m42220_invitation_proof_candidate_ci.py: chaves descartáveis; contexto trocado, falsificação, escopo, expiração, reutilização, concorrência, capacidade e regressão do relógio.
- Workflow M40820 ampliado sem retirar testes existentes.

## Limites e critérios ainda pendentes
O algoritmo NÃO é uma autorização operacional, não consulta sessão real nem documento, não emite, persiste ou entrega convite, e não está ligado a nenhuma rota. Esperado/contexto e relógio são parâmetros de um candidato; a política de duração/capacidade usada nos testes não é regra de negócio. Não confundir duas chaves distintas com custódia independente atestada. O controle de replay é local, limitado e NÃO durável, nem distribuído: uma nova instância/reinício não preserva o estado; persistência atômica com rechecagem de revogação, documento e escopo no PG18 é etapa necessária, com revisão/autorização separada para SQL real. Não há segredo real, nova role, conexão ou migração. M42200/M42210, M40840/M40930 preservados; todas as flags reais OFF, PRODUCTION=BLOCKED. MFA Master, recuperação de acesso e prova de origem do worker ainda pendentes. CI não substitui homologação.
