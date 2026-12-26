# FR Finance — R93 ingresso: provas, recibos e fotografia do contrato

Base R92 8f062b49bdff1dfd81e13b776654ff270ef73113; retorno do operador M40600 SYNCED/M40941 PASS_SOURCE_ONLY_NO_GO, árvore rastreada limpa, CI 162/162 e ambas principais 7/7. CM/CTM V2.3, CP26-0254/0258, AT-45/48; matriz 330/2310 e issue #5 preservadas.

- Fronteira original OnboardingExecution: duas provas opacas distintas e válidas antes de delegar registro/consulta; recibos exatos de convite e cadastro com UUID não nulo, sem campos arbitrários de ativação ou credenciais. Termos conferem papel, contrato, hash do texto e estrutura de ciclo/cotas; apenas instrumentos sintéticos CI (ci_only=true). Nenhuma confirmação se o retorno for inválido. Um resultado incerto pode ocorrer após commit; não presumir rollback nem repetir automaticamente.
- Android: fotografia dos termos e versão antes do digest assíncrono; imutabilidade do resultado. Não muda a regra de negócio, não envia POST real nem publica instrumento jurídico.
- Testes existentes ampliados: provas malformadas, recibos incompletos, vazamento por campos extras, termos adulterados, concorrência de uma requisição e resultado ambíguo; mutação durante digest. Executar CI geral e integração PG18 existente. Não confundir concorrência local com idempotência persistente ou aceite real.

Executor autoritativo continua 503; falta custódia, grants operacionais revisados, restauração transacional, staging e E2E. Não criar conta/ciclo nem liberar comunicação. Sem SQL, migração, DB, restart/reload, merge ou release. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF; PRODUCTION BLOCKED. Nenhum requisito promovido a aceite independente.
