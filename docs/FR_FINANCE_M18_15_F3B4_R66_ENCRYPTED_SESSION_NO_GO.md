# R66 — sessão cifrada e adaptador de recuperação E6 (NO-GO)
Base: f3cddf387067798f1b3661d0803d8649352d3a2d. Requisitos CP26-0215, CP26-0265, CP26-0022, CP26-0076.
R65 161/161 aprovado; testes R65 e R63 no run 47904018762.
R66 usa age real por frame, vincula destinatário/captura/SHA/desafio, valida
ordem, tamanho, integridade, EOF obrigatório e sessão de uso único inclusive
após falha. Não autentica o remetente por age: exige SSH autenticado e
manifesto esperado fornecido por supervisor verificado. Não aumenta limites históricos.
Adaptador usa R3 assert_overlay antes de processos, socket privado, extração
R15, composição R63, renderização somente do arquivo protegido, psql -X
ON_ERROR_STOP e transação única. Não inicia namespace nem emite recibo.
CI inclui age real (chaves efêmeras sintéticas) e testes negativos; o adaptador
é testado por callbacks; a prova real PG18 do R63 permanece no workflow.
Ainda faltam entrega SSH nativa/remote pinada, supervisor de três frames,
frescor read-only, preservação/cleanup e recibo novo compatível com executor.
R58, R59 e dependências históricas preservados byte a byte.
Sem mudanças SQL, banco, serviços, flags ou autoridade.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
