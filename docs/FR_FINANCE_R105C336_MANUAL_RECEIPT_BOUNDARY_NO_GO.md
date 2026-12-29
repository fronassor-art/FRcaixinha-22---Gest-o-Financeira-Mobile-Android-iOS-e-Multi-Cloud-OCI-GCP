# R105C336 — fronteira específica de recebimentos manuais (NO-GO)

Base `49d690d004d50238a79e7ad737dd69c3ad391477`, PR #2 Draft e Issue #5. CTM/Caderno V2.3 §§6.3, 7.1, 7.2, 7.5, 9.3; CP26-0272 / FINANCIAL_RECONCILIATION, RET-11/12, TEC-07. Nenhuma promoção de aceite na matriz 330/2310.

## Predecessor operacional informado pelo proprietário

R105C333: backup AGE e cópia Termux 5/5, restore isolado comparado. R105C334: aplicação/inversa dos bytes exatos testadas, catálogo Oracle coincidente com backup. R105C335: commit confirmado do candidato R105C322 (40 ACLs de coluna, 14 políticas), 22 EXECUTE de consulta preservados; 14 relações com RLS forçado; app record/review sem EXECUTE; globals e serviços preservados. HTTP local/público 200/200/401, não homologação autenticada. Nenhuma DML financeira pelo procedimento. Backup anterior ao corte preservado; inversa ensaiada, não executada no original.

## Alteração source-only

- `app/v23_manual_boundary.py`: dependência manual própria, sempre 503. Não contém switch de ambiente, credencial, override real ou aceite derivado do catálogo. Facade request-scoped limita exatamente record/review, tipos e comprimento dos argumentos e uma chamada mesmo concorrente. A transação original mantém identidade, bearer, ACK e readback correlato antes de COMMIT; a autorização de perfil/tenant continua no servidor SQL. Não há pool novo, retry, SQL arbitrário, novo endpoint ou grant.
- `routers/product_v23.py`: somente os dois POST de recibo usam a dependência específica; GET permanece na fronteira read-only, outras mutações continuam no bloqueio geral. Capabilities e piloto HTTP de consulta permanecem bloqueados para escrita.
- Inspetor SELECT-only do perfil owner: papéis, 14 relações, ausência de escrita app, 40 privilégios explícitos/efetivos nas seis relações alvo, grantor/option, 14 políticas e ausência das temporárias de verificação; digest determinístico das expressões analisadas. A inspeção não é comprovação de toda a topologia, das funções transitivas, do executor ou da custódia. Não imprime dado financeiro. Um digest Oracle precisa de evidência de catálogo read-only e pin explícito revisado; não aceitar digest recolhido na mesma request como autorização.
- Testes existentes de API: independência dos gates nas duas direções, ações e SQL exclusivos, argumento inválido, concorrência e consumo único, delta exato derivado do SQL congelado, ACL/policy drift e digest ausente/divergente.
- M41320 PG18 descartável: override in-process separado somente no harness existente, removido ao final; o inspetor é executado no perfil estreito já ensaiado e rejeita alteração de predicado antes de restaurar a fixture. Mantém testes anteriores de sessão, papel, tenant, replay, confirmação, contestação, estorno e integridade de ledger. Digest CI não é pin Oracle.

## Próximo corte (não executar)

Recolher por autorização read-only independente o digest Oracle, conferir catálogo de dependências e privilégios efetivos incluindo caminhos legados, custódia e condições do runtime. Um perfil sucessor de EXECUTE precisará preservar os 22 atuais e acrescentar exclusivamente record/review se autorizado, com atestação de leitura compatível (não aceitar automaticamente 24), candidato e inversa revisados, novo backup/restore aplicável, CI e autorização operacional. A fronteira staging, perímetro HTTP e aceites documentais/legais ainda precisam de alteração/revisão separada. Não modificar M40840, M40930 ou M40570/M40730 por atestado parcial; nenhuma ativação financeira. Não há SQL novo nem alteração de matriz neste pacote.

PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED. Sem acesso Oracle ou banco original, deploy, reinício, merge, APK comercial ou aceite real.
