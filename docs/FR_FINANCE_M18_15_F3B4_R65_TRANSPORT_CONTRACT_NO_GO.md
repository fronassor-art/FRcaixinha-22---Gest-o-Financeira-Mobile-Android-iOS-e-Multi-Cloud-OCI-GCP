# R65 — primeiro incremento do contrato de transporte protegido (NO-GO)
Base: 85df4924041bbff5d9d41b0d815a91b59a74f731 (R63). CP26-0215, CP26-0265, CP26-0022, CP26-0076.
Preserva R58/R59 e todas as autorizações existentes. O R63 não possui CLI operacional.
O contrato R65 vincula três frames distintos (referência, catálogo protegido e captura recente)
ao SHA da fonte e ao desafio da sessão. Valida captura, digest, tamanho, ordenação,
manifesto canônico, duplicidade e escopo; delega a comparação semântica ao R63.
Não é um transporte SSH executável, não produz recibo nem prova de recuperação.
O codec trabalha somente em memória; cada frame deve ser encapsulado por canal
autenticado e cifrado antes de transmissão. Não enviar plaintext ou chaves ao GitHub.
O próximo incremento deve integrar supervisor E6 existente, guarda exclusiva,
transporte autenticado com desafio e limites por pacote, confirmação de EOF,
restauração transacional isolada, verificação pós-restore, cleanup e recibo novo.
O R59 deverá verificar explicitamente o novo recibo e os hashes independentes,
sem alterar nem sintetizar o recibo R58. Nenhuma aprovação operacional implícita.
Teste unitário no workflow M18-15; testes reais PG18 R63 permanecem.
Não altera SQL, banco, roles, serviços, flags, aplicativo ou autoridade.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
