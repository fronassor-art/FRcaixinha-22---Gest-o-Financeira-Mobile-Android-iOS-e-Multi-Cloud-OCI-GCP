# FR Finance — R91 e prioridade de entrega aos membros

Base d1b7155726209869ec2c263aa9e8705d6a6daf9f. Branch autorizada atualizacao-ai-studio-9b46a63187, PR #2 Draft. Retorno real do operador, R91, com hash do procedimento c216b6a4fc8567bdc0574f30bdcde079f67d30144a68244a3862d02954221e37; M40941 PASS_SOURCE_ONLY_NO_GO no SHA-base.

## Evidência operacional delimitada (não promoção de gate)
- R91_RECOVERY=PASS_COW_EXT4_READONLY_SOURCE_DETACHED; 14 marcos; capacidade 107374182400 bytes, GPT primária/secundária CRC PASS.
- Journal recuperado somente na COW; contador 23900977 -> 23900974; 792 grupos, descritores preservados, checksum primário PASS, e2fsck -f -n código 0, CLEAN_CHECK, categorias de inconsistências 0.
- Origem permanece needs_recovery=true, superbloco preservado, amostras de base preservadas. A camada temporária foi descartada. Não equivale a reparo persistente nem hash integral do volume.
- Backup e original preservados, cópia desconectada, limpeza de sessão/workspace PASS, SSH exit 0.
- Um candidato PostgreSQL com PG_VERSION (3 bytes), global/pg_control (8192), pg_wal (diretório). Não prova versão/conteúdo/consistência transacional nem RPO/RTO. NBD mode do overlay rc2 NONZERO_UNCLASSIFIED; ensaio de escrita isolada e proteção do backing comprovados pelos demais controles, não por esse rc.
- CP26-0215 e CP26-0265 continuam pendentes de restore PostgreSQL autorizado, RPO/RTO e reconciliação. Não repetir R78–R91 somente para diagnóstico já aceito.

## Incremento de software
Login Android/web: valida token de header e TTL representável, revoga best-effort token recebido com TTL inválido, revalida expiração após prova Master, não cacheia POST login. Reset atrasado revalida sessão posterior pelo servidor em vez de descartá-la cegamente; sem fallback offline. Sem mudança de contrato HTTP, SQL ou flags. Testes de regressão nos arquivos existentes session_resilience_ci.test.ts e owner_login_hardening_ci.test.ts (envelopes inválidos, expiração na prova Master, resposta de reset tardia com sessão válida/revogada e reset atual), acionados pela CI geral. O teste de reset exercita o handler privado após validação do contrato HTTP; não é teste de entrega de e-mail. Resultados dependem de execução no novo SHA.

## Caminho crítico da entrega
1. CP26-0254/0258, AT-45/48: executor autoritativo onboarding ainda 503 (M42810); revisar fronteira SQL/custódia e plano local, sem copiar grants/SQL CI. Integrar cadastro/convite e sessão real somente após provas e autorizações.
2. CP26-0264/0266/0267: staging único OCI, TLS, firewall restrito, identidade runtime, paridade catálogo SQL, backup restaurável; seguir F3C–H; mudanças operacionais separadamente autorizadas.
3. CP26-0268: APK/AAB release com identidade comercial e pin certificado aprovados, HTTPS homologado, assinatura e reteste físico dos três perfis. Debug não é release; não enviar aos membros agora.
4. Validar AT-01–50 e gates 20+7; PSP/financeiro/jurídico/LGPD/independente. Nenhuma conta/comunicação/ativação/pagamento real por esta rodada. A entrega de homologação com dados fictícios não substitui distribuição real.

CI da base 161/161, geral 7/7, job APK debug success; não transferir esse PASS ao novo SHA. Issue #5 continua aberta. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF; M40840/M40930 preservados; PRODUCTION=BLOCKED. Sem DB, migrations, restart, reload, merge ou release.
