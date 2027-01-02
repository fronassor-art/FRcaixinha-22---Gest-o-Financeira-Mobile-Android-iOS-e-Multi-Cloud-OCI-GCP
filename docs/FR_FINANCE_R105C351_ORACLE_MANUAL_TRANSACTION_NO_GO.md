# FR Finance R105C351 — executor manual staging integrado em fonte, NO-GO

Base `8b200399f3e6d4192e98c653e28bdc54a772bf97`, PR #2 Draft, Issue #5 aberto. CTM/Caderno V2.3 RET-11/12, CP26-0272, §§6.3, 7.1, 7.2, 7.5, 9.3. Sem promoção automática da matriz 330/2310.

## Evidências operacionais recebidas

R105C346 fonte sincronizada. R105C347-C implantou seis arquivos e perfil TRANSITION; 269/269 e FastAPI/Caddy ativos, PG PID preservado. R105C348-B antes da concessão: Admin e Membro login, cinco consultas, escopo aleatório 403, anônimo 401, logout e revogação aprovados. R105C349: backup/hash conferidos, concessão exata 22→24 COMMIT confirmado, duas ACL diretas, demais ACL revisadas e schema sem ACL iguais, serviços preservados. R105C350: ambos os perfis novamente aprovados. UUID aleatório não é prova entre duas caixinhas existentes. Nenhuma escrita financeira ou liquidação pelo procedimento; emissão/renovação/revogação técnica das sessões foi autorizada.

## Mudança source-only

- Dependência manual existente seleciona adaptador Oracle exclusivo em staging; executor geral e comportamento CI/local preservados. O adaptador exige o gate independente **antes** do pool, perfil explícito SUCCESSOR, piloto configurado, TLS verify-full, identidade e role efetivas, flags reais OFF. O perfil TRANSITION atualmente implantado não permite esta chamada.
- Um único checkout do pool original, transação REPEATABLE READ, search_path local restrito, timeouts e identidade na mesma conexão. Executa somente record/review validado; atestação full manual e de leitura sucessora, ACK e releitura correlata antes do commit. Rechecagem de configuração e gate antes do commit. Sem retry, SET ROLE, contexto custom-GUC, novo pool ou outro banco. Erro de concorrência/commit desconhecido não é sucesso.
- Atestação inclui, além dos conjuntos efetivos, ACL direta exata dos dois EXECUTE, grantor frc_ai_v23_owner, sem grant option. Rejeita drift, duplicatas e grant parcial. Candidato R105C342 não modificado; hashes preservados.
- Testes de transporte mockado com record/review, gate antes de pool, binding incorreto, identidade, deriva de catálogo, ACK/readback, mudança de configuração, revogação do gate e commit ambíguo. Mantidos testes existentes com PG18 descartável para regras SQL, concorrência e replay. Nenhuma operação real.

## Bloqueios operacionais ainda presentes

Gate manual continua 503 incondicional e piloto HTTP continua somente leitura. Perfil SUCCESSOR sozinho não libera nada. A escolha de um mecanismo de autorização independente, revisado e revogável e a coordenação de DDL/ACL em manutenção devem ser tratadas antes do corte HTTP; snapshot REPEATABLE READ e pré-atestação não são prova contra DDL externo concorrente. O administrador superuser é fronteira de confiança e não deve operar DDL durante chamadas manuais. Não se permite GUC, configuração isolada, CI ou catálogo como autorização de pagamentos. Teste real de registro/revisão exige ambiente, conta/ciclo e autorização operacional específicos, sem liquidação PSP. M40840/M40930 preservados. Nenhum deploy, restart, migração, ou distribuição nesta rodada. PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED.
