# FR Finance R105C345 — continuidade de leitura durante corte futuro, NO-GO

Base d34632b382003b7e7f3dc6282a52e33c22f01553. PR #2 Draft, Issue #5. CTM/Caderno V2.3 §§6.3, 7.1, 7.2, 7.5, 9.3; RET-11/12; CP26-0272. Nenhuma promoção da matriz 330/2310.

## Evidência do operador

R105C344-A: candidatos exatos, hashes R105C342. R105C344-B.1: backup cifrado, integridade verificada. R105C344-C.0: cópia externa e transferência dos candidatos verificadas. R105C344-C: PG18 restaurado em tmpfs, namespace isolado, TCP desativado. Globais e banco restaurados, 22 EXECUTE antes, forward 24, dados íntegros, inverse 22, schema/dados/globais exatamente restaurados. Cluster descartado e serviços originais preservados. Avisos pg_dump de FK circular referiram-se à comparação data-only, não falha do restore integral. Nenhum SQL candidato aplicado ao original. Backup R105C344_20261230T023938Z.

## Mudança de fonte

O verificador read-only conserva o comportamento histórico se o novo seletor estiver ausente. A seleção explícita FRFINANCE_V23_READ_EXECUTE_PROFILE=R105C342_TRANSITION admite somente os dois conjuntos completos Oracle revisados (22 ou 24); R105C342_SUCCESSOR admite somente 24. Não aceita 23, qualquer outro grant, perfis de CI/local, nem tenta outra atestação quando uma falha. O conjunto é selecionado na mesma coleção de metadados, sem reconsulta ou fallback. Permanecem verificações de definição, owner, configuração, PUBLIC, RLS e ACL de relações. O seletor é limitado ao staging, DSN TLS verify-full, piloto de consulta configurado e flags reais OFF. É parte da identificação do pool e verificado antes e depois da atestação. Nenhuma nova instrução SQL de escrita ou rota.

## Plano operacional (ainda não autorizado)

Após CI integral: sincronizar a fonte no Termux. Preparar deploy reversível dos arquivos necessários e atestar runtime e configuração atualmente efetivos; validar seleção explícita TRANSITION com 22 no staging e verificar consultas autenticadas antes de aprovar o corte. Revalidar predecessor e validade do backup. Somente mediante autorização específica, executar exatamente o par candidato ensaiado (forward; inverse reservado a rollback), atestar 24 e validar todas as consultas e bloqueios ainda vigentes. Depois, avaliar pin SUCCESSOR; qualquer mudança de configuração/restart exige autorização. Durante reversão, manter compatibilidade de leitura estritamente sob TRANSITION. Não confundir plano com prova de disponibilidade sem interrupção; precisa de ensaio de runtime.

Os POST manuais ainda retornam 503, o executor staging de escrita e a coordenação concorrente de DDL ainda não estão liberados. M40840 e M40930 intactos. Nenhuma configuração operacional, SQL, deploy, restart, pagamento, Pix, ativação ou distribuição. PRODUCTION=BLOCKED.
