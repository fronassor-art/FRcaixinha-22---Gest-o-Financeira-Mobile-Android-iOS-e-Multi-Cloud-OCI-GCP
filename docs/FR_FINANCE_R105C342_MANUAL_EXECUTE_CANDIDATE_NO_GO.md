# FR Finance R105C342 — compatibilidade de consulta, transação manual e par candidato (NO-GO)

Base `283f4803d9e83f2c2a7eb24f6153a11a6cd25c49`, PR #2 Draft, Issue #5. CTM/Caderno V2.3 §§6.3, 7.1, 7.2, 7.5, 9.3; RET-11/12; CP26-0272. Sem promoção de aceite na matriz 330/2310.

## Predecessor comprovado

R105C341-A/B: IP público da VM inalterado, origem SSH mudou. Operador substituiu apenas a origem anterior /32 pela nova, ETag conferido, outras regras preservadas, SSH e host aarch64 confirmados. Sem DB, migração ou restart. M40600/M40941 de R105C341: fonte sincronizada, árvore rastreada limpa, flags reais OFF. R105C339/340 preservados: digest Oracle, 14 políticas, 40 ACLs explícitas, 22 EXECUTE e cinco hashes críticos. Nenhuma nova autorização operacional.

## Pacote source-only

- O verificador read-only mantém o contrato anterior por padrão. O sucessor explícito requer exatamente as 22 consultas mais record/review, inclusive as projeções opcionais da Oracle. Um grant extra, um grant ausente, PUBLIC, corpo/configuração/owner divergente continuam negados. Nenhum chamador de leitura de produção seleciona o sucessor automaticamente.
- `_execute_attested_oracle_manual_call` prepara o passo comum sobre a mesma conexão: valida formato e SQL manual, exige o gate específico (continua sempre 503), atesta perfil owner/runtime e o catálogo read-only sucessor, executa a instrução única, valida ACK e readback correlato. A transação original ou o roteador não chamam esse novo passo ainda. Não abre conexão, pool, transação, não altera identidade, não faz commit/retry. A prova de isolamento sob DDL concorrente e a integração staging exigem revisão.
- `v23_manual_execute_candidate.py` gera os bytes determinísticos de ida/inversa. Contém pre/post guard de identidade, roles, 22/24 EXECUTE, PUBLIC, helper legado, hashes críticos, ACL direta app sem grant option, RLS, 44 privilégios efetivos (40+4 bloqueios id), 40 explícitos e 14 predicados hashados conforme R105C339. Duas concessões e somente as duas revogações RESTRICT; sem DML, ALTER ROLE ou alterações de política. Geração não executa SQL. Os arquivos .sql ainda não foram publicados; devem ser materializados com revisão e compatibilidade do M40600, sem contornar o guard.
- Testes unitários: pin e hash de bytes, perfil 22/24, negação se digest/ACL/função mudou, gate e ordem de chamadas, readback divergente. Harness PG18 descartável usa as instruções GRANT/REVOKE geradas com o papel fixo da CI, verifica retorno exato das ACLs e rejeição do guard com identidade CI. O guard Oracle completo ainda precisa ser ensaiado no backup novo restaurado e revisado, antes de qualquer corte.

## Hashes do candidato renderizado

| Artefato proposto | SHA-256 |
|---|---|
| r105c342_manual_execute.sql | `8a0a97dcb412744987a0b915b89dc48012f469732b5993b9cb73243a4b6435ff` |
| r105c342_manual_execute_rollback.sql | `0676fd272df1d08f25a21d4188d8d176dc770e673ba6879f6da6b453c196a5fe` |

A aprovação CI não valida execução do SQL Oracle com os dados reais, autorização ou disponibilidade de release. Próxima etapa: obter backup pós-R105C335 restaurável, materializar e revisar par exato, ensaio completo e inversa em ambiente isolado, resolver condições de transação/custódia/staging e seleção explícita do perfil de leitura. M40840/M40930 preservados. Nenhum grant, DDL, deploy, reset ou restart real. PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED.
