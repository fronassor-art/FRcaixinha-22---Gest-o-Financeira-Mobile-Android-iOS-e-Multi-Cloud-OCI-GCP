# R105C328 — correção de sintaxe dos perfis manuais (source-only)

R105C327 Oracle PG18.7: guard e fronteira de 22 EXECUTE de leitura PASS; perfil abortou com syntax error em IF n <> CASE WHEN ... END. A transação era READ ONLY e não aplicou ACL. A expressão CASE precisa ser parentizada no IF PL/pgSQL; não altera o predicado ou a regra de negócio.

Este commit prepara substituição exata do par R105C322. Ambos os antigos SQL são DO_NOT_APPLY (superados por erro de sintaxe). O manifesto vincula hashes antigos e corrigidos. M40600 exige o manifesto imutável em ambos os commits, ambos os blobs antigos e ambos os hashes novos; nunca autoriza migração. O inventário nega pares misturados. Após CI integral e sincronização do preparatório, publicar somente os dois SQL corrigidos e repetir CI. A CI passa a executar os blocos de perfil e ACL explícita antes/depois e após a inversa, e rejeitar remoção parcial de política em PG18 descartável.

Sem alteração de DML, ACL/RLS operacional, funções, permissões do app ou flags reais. Repetir preflight read-only e comprovar restauração/autorizar corte antes de aplicar.
