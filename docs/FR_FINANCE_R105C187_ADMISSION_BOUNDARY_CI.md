# R105C187 — correção da fronteira de admissão V2.3 (source-only)

Base: e313a4609af4741c1bc6fcab20a55f6d3a9780e9. CI principal 51323134684, job 158551201432, falha M42800: SELECT efetivo de quotas ainda concedido após candidato C175. Oracle R105C178 e HTTPS R105C186 são evidências operacionais separadas, não autorização de migração.

## Decisão e evidências esperadas
- R105C173 e R105C174 e respectivas inversas permanecem byte a byte iguais. O perfil C173/C174 permite SELECT legado de quotas; o teste de leitura conserva sua lista de EXECUTE e seus negativos (HTTP 503 para escritor/desvio).
- C175 tem fase exclusiva em PG18 descartável após essa prova. Revoga SELECT legado de quotas, preserva os proprietários e hashes das três funções de admissão/capacidade, exige ausência de ACL divergente, abre apenas o entrypoint autenticado para o app e os auxiliares privados para o proprietário não-login, e INSERT restrito às duas relações. Não altera RLS FORCE.
- A inversa exige o pós-estado candidato, retira somente os grants/policies de C175 e restaura SELECT legado. A fixture recria seu prestate artificial apenas após comparar recibos. A primeira admissão e replay são ensaiados com login real do app e rollback de dados; o replay HTTP, papel incorreto, tenant incorreto e capacidade esgotada são verificados na fase C175. O teste M42800 anterior continua incluindo os cenários de concorrência.
- Atestação de leitura atual não admite writer no mesmo login. C175 não é um plano de ativação simultânea em Oracle: antes de qualquer corte real é preciso provar fronteira compatível de leitura/escrita sem relaxar autenticação, isolamento ou release gate, comparar prestate real completo e revisar backup restaurável/inversa.
- O Caddy não precisa de mudança nesta rodada: R105C186 confirmou Origin Android, TLS e 401 anônimo; não há autorização de abertura de rotas adicionais.

## Rastreabilidade
CP26-0062 / CTM-08 (RLS), CP26-0257 / TENANT_RLS (prova adversarial), CP26-0045 / CM-ANX-8-16 (migração/homologação), CP26-0050 / CM-ANX-9-21 (escopo de leitura): os arquivos candidatos, M42800, teste estático C175 e CI do novo SHA são evidência de desenvolvimento; estados da matriz 330/2310 permanecem pendentes. Não é evidência de produção.

CI integral e PG18: pendentes até conclusão no SHA publicado. APK release anterior não substitui compilação/homologação nova. Não sincronizar antes da CI aprovada. Issue #5 permanece aberta; PR #2 Draft. Nenhuma conexão, migração, implantação, restart ou ativação real solicitada nesta rodada.


## R105C187.1 — correção de sintaxe comprovada pela CI

No SHA 64739ff1a83550afc9de80061246cce01cb023a5, run 51840347974, job 160269419214, M42800 aprovou o catálogo de leitura V2.3 e o isolamento de contribuições, mas falhou ao compilar o guardião C175 (`PostgresSyntaxError`, posição 2832). Os dois SQL agora atribuem os valores CASE a variáveis antes das expressões condicionais; os hashes e as condições de segurança são preservados. Os testes negativos exigem SQLSTATE P0001 e o marcador específico, e verificam inversa prematura e reaplicação indevida. A execução PG18 do novo SHA permanece pendente. Não é autorização de aplicação em Oracle.
