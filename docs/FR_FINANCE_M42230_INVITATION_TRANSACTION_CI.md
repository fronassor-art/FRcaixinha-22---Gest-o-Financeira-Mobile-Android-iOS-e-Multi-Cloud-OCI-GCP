# M42230 — transação candidata de convite, PostgreSQL descartável, NO-GO

Base 1d6b49b48694f1b5736e9d67f316e2f8b73fe11e: Termux M42220 confirmado, 146/146 workflows, 7/7 principal, 137/137 acesso, APK debug 4000054. Caderno e Contrato V2.3, cláusulas 3.1-A.1, 6.1, 6.1-A.2; issue #5. CP26-0018/0019/0020 e CP26-0073 (vínculos M42210/M42220), INVITE_TRANSACTION, MAIL_OUTBOX, AT-47/48: nenhuma etapa promovida.

## Código e evidência
- backend/tests/m42230_invitation_transaction_disposable.py: reutiliza serviço PG18 descartável do workflow M40700 (porta 55439), novo schema exclusivamente de fixture dentro desse banco CI. Nenhuma nova role, nenhum novo banco operacional. Verifica alvo e gates antes de conectar; não aceita DSN arbitrário. Sem alteração em migrations/SQL autoritativo, sem import no runtime.
- Uma transação bloqueia e revalida identidade, sessão, membership, tenant, publicação/hash do contrato e licença sintética; valida assinaturas M42220 com relógio PG; grava nonce/hash e evento sintético juntos; conflito de nonce rejeitado, repetição idêntica retorna estado já registrado sem novo evento. Sem destinatário em claro, sem SMTP, sem criação de usuário ou convite real.
- Testes: concorrência em 16 conexões, idempotência entre conexões, conflito com assinaturas válidas, contexto cruzado, revogação, alteração de papel, contrato/licença inativos, expiração, assinatura inválida, rollback e gate. Preserva execução anterior M40700.
- CI executa a fixture somente no serviço existente. O resultado depende da execução no SHA; não é evidência da base original.

## Limitações
SQL embutido em fixture, não migração candidata para produção. Uso de postgres superusuário no laboratório NÃO demonstra ACL/RLS nem custódia independente. Persistência entre conexões demonstrável; não reinicia PG e não testa recuperação física de backup. Documento/licença e identidade são dados sintéticos, não catálogo real; capacidade SaaS, segregação das roles, prevenção de revogação concorrente em modelo real, origens de chaves e atestação da transação M047/M048 permanecem pendentes. Duração 120s é parâmetro de teste, não regra contratual. MFA Master e dupla aprovação humana ainda não implementados por este pacote. M42200/M42210/M40840/M40930 preservados. Nenhuma operação real autorizada. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED.
