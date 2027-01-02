# R105C340 — pin do catálogo Oracle e perfis explícitos (NO-GO)

Base `98be04a69124138cdc81a77cfffaa6027fa56a8a`, PR #2 Draft, Issue #5. CTM/Caderno V2.3 §§6.3, 7.1, 7.2, 7.5, 9.3; RET-11/12; CP26-0272. Sem promoção automática na matriz 330/2310.

## Evidência do operador

R105C338: M40600/M40941 PASS source-only, Git e Termux iguais, sem SQL, deploy, reinício ou conexão ao banco.
R105C339: sessão PostgreSQL 18 no socket privado, owner autenticado, REPEATABLE READ READ ONLY, search_path pg_catalog,pg_temp e ROLLBACK. 14 políticas e 40 ACLs explícitas de coluna, conjunto de 22 EXECUTE V2.3 conferido, cinco hashes das funções críticas iguais aos do candidato R105C322 já aplicado. Helper legado sem EXECUTE para o definer. O relatório de pg_depend foi limitado a nove registros de linguagem/schema; não comprova o grafo PL/pgSQL.

Os predicados da saída foram conferidos com o SQL congelado: ciclo aberto, modo manual/híbrido, relação tenant/ciclo/contribuição, recibo/evento e contas/lançamentos V23. Os 14 registros reconstruídos da saída do operador estão na fixture r105c339_oracle_policy_rows.json. Digest reproduzido: `83a407ea926a367a9559677c601b4f10c6acacabda9894b5a2a3a60cc4b56fa0`. Não é segredo, autorização, assinatura, prova de todos os privilégios efetivos nem de runtime. O pin é explícito e não vem da própria request.

## Source-only

- Preserva a dependência manual sempre 503 e a transação de escrita existente sem alterações. M40840/M40930 continuam.
- Atestador de predecessor separado do atestador de sucessor proposto: comparação do conjunto exato de 22 ou 24 EXECUTE, digest, cinco hashes/configuração/custódia, PUBLIC negado nas funções V2.3, helper legado negado. Não amplia a leitura existente automaticamente. Trava de sessão e identidade, modos de transação e search_path explícitos; não cria conexão ou pool. Requer 44 privilégios efetivos de escrita (40 manuais + quatro UPDATE(id) históricos para bloqueio) nas 14 relações e nenhuma escrita de tabela ampla. Estas condições adicionais devem ser comprovadas; R105C339 coletou o delta explícito, não todas as ACLs efetivas ou proconfig.
- Teste de contrato utiliza a evidência de políticas congelada, simula explicitamente o catálogo e exige falha quanto a troca de perfil, digest, assinatura, PUBLIC, owner, funções e privilégio de coluna. A fixture de CI não é Oracle. A função de sucessor está sem chamador operacional e não retorna autorização ou token.

## Próximo passo

Preparar candidato e inversa dos dois EXECUTE, compatibilidade explícita do verificador read-only para o sucessor e integração do atestador dentro da mesma transação de escrita (incluindo serialização/DDL concorrente, condições de staging, prova de sessão e custódia). Validar PG18 descartável, sem contornar guard existente, e obter recuperação pós-R105C335, revisão e autorização separadas antes de SQL/deploy. Não ativar pagamentos, Pix, comunicações, contas reais nem comercializar APK.

Sem alterações em SQL, serviços, banco, flags ou deploy neste pacote.
