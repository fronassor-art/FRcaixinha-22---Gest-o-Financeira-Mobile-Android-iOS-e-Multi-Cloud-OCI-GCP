# FR Finance M42200 — fronteira de outbox de acesso e produção (NO-GO)

Base df2e1bb95aa131dc3d7ed8667ed3af2d4c3d2eeb: M42100 CI 146/146, principal 7/7, 378 testes de rastreabilidade/homologação, M40600/M40941 source-only confirmados pelo operador; APK debug 4000051, teste físico pendente. Contrato/Caderno V2.3, 9.9, 13.6, 15.4, issue #5.

## Correção
M40820 bloqueia SMTP real antes de abrir socket. Entretanto o worker M38990 ainda podia instalar-se por configuração histórica e reservar mensagens em PostgreSQL, encontrando o bloqueio somente após claim; o ACK falso podia colocar mensagens em quarentena sem uma tentativa possível de envio. O caminho de instalação também afirmava autorização externa por configuração. M42200 impede ambos antes de ler segredos, verificar schema, reservar mensagens, ACK ou registrar binding/worker. O caminho OFF permanece no-op; tentativa de startup explicitamente habilitada falha fechada, sem tocar DB. Não é correção de transporte SMTP nem habilitação de convite real. As operações de validação de configuração e catálogo readonly continuam disponíveis para procedimento separado autorizado.

O algoritmo candidato de claim/ack conserva seu teste explícito com submitter sintético; nenhum caller operacional é instalado. Não se trata de sandbox de Python contra código comprometido, nem atestado de que todo o sistema está livre de efeitos externos. Nenhum SQL ou schema alterado, nenhuma autorização removida do histórico, nenhuma restauração ou reenvio de itens existentes. Não alterar flags nem reiniciar o processo atual.

## Testes e rastreabilidade
CP26-0020, CP26-0073, gates INVITE_TRANSACTION/MAIL_OUTBOX/PASSWORD_RECOVERY, MAIL_PROVIDER e AT-47/48 -> access_delivery_pg18.py, M40820, M38990 -> regressões de instalação, startup, dispatch, caminho desativado e resultado incerto sintético -> SHA/run -> outbox, egress, identidades e aceites operacionais independentes ainda pendentes. Preservar 330 IDs/2310 etapas. CI integral e APK obrigatório antes de sync source-only. Runtime não atestado. M40840/M40930 intactos; PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL/comunicações reais OFF; PRODUCTION=BLOCKED.
