# FR Finance M42550 — seleção integral de Crédito Especial (NO-GO real)

Base: cf7f8ce0dae0572f86b8e829ec9b46016346158b. PR #2 Draft. CP26-0030, 0031, 0033, 0034, 0084, 0085; IDs e estados originais preservados.
M39086 e M39087 falharam no M42540 porque M39083 ainda exigia expressões JSX anteriores à seleção explícita de ciclo. Atualização mantém todos os bloqueios existentes.
Correção funcional: lote de 1 a 50 membros/autorizações, seleção inteira válida, sem duplicidade, ciclo vigente selecionado, autorização ativa do mesmo ciclo e um destinatário por membro. Não reduzir silenciosamente um lote. Servidor permanece autoritativo para sessão, tenant, RLS, validade, risco e concorrência. Revogação e cancelamento continuam disponíveis sem ciclo aberto.
Teste M39083 preserva asserções de fronteira, amplia asserções estáticas e exercita seleção unitária, múltipla, máximo, excesso, duplicidades, ausência/ciclo incorreto, seleção obsoleta e revogação. CI principal inclui o teste. Evidência de execução depende dos runs do SHA publicado; não confundir código com homologação física ou financeira.
Sem SQL, migrações, acesso ao PG original, alteração de flags, restart ou autorização de produção. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF. M40840 NO-GO, M40930 503, PRODUCTION BLOCKED. Divergências documentais financeiras fora deste escopo.

## M42551 — complemento de regressão backend
Run 46571898798 de M42550: frontend aprovado; 57 testes Python aprovados e cinco falhas por chamada legada de `_cycle` sem terceiro argumento. Atualizar o cursor sintético para os dois parâmetros SQL, preservar a rejeição de ciclo futuro/vencido/fechado/ausente, cobrir seleção explícita, ambiguidade legada, outro tenant e ciclo errado. CI principal passa a executar M39081/82/83 Python. Nenhuma alteração na função de autorização, no SQL ou no runtime. Prova PG real e homologação independente continuam pendentes.

## M42552 — gatilho e cobertura integral do SHA
O workflow M39083 passa a disparar para todos os seis testes Python que executa e para alterações da apresentação e fronteira de transporte. A CI principal também executa os seis testes, além do M39083 frontend já incluído. Não reduzir gates nem reutilizar resultado de outro SHA como aprovação final.
