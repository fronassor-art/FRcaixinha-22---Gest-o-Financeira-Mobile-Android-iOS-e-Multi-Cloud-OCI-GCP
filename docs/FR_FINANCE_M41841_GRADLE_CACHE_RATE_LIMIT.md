# M41841 — reduzir pressão Maven Central, preservar gate APK

Base 881431a7e44105c8c9d2732864f4720662795e67; M41840 run 46165203797, dois attempts com seis jobs aprovados e APK falho; jobs 141042776862 e 141046705611. Causa reproduzida: HTTP 429 na resolução Maven, cache npm restaurado porém Gradle User Home vazio e somente leitura. O retry interno de três tentativas repetiu 429. Não confundir com falha TypeScript ou assinatura.

Medida: cache gravável apenas no repositório autorizado, push da branch exata ou PR #2 interna da mesma branch; inclui dependências Gradle modules-2, sem armazenar outputs de build, assinatura, credenciais ou configuration cache. Outros escopos somente leitura. 429 termina a tentativa sem bombardear Maven; demais falhas transitórias mantêm limite anterior. Sem trocar endpoints, espelhos, versões, TLS ou política de assinatura. Todos os gates e verificações independentes do APK continuam obrigatórios. Teste regressivo no teste M39089 existente. Ainda depende de acesso Maven e cache aquecido; não promete remover bloqueio externo. Referência: https://central.sonatype.org/faq/429-error/ e https://github.com/gradle/actions/blob/main/docs/setup-gradle.md.

Nenhum acesso ao banco original, migração, restart, nova infraestrutura ou ativação real. M41830 último Termux; M41840 ainda não sincronizado. M41841 candidato até CI integral, APK e verificação pós-sync.


## Extensão M39052 — 08/12/2026

No SHA R75.2 8f16623b00b3, workflow 48052591985 attempts 1/2, jobs 147429845958 e 147443173823 falharam na resolução Maven HTTP 429. CI geral 14/14 e demais 160/161 workflows aprovados, APK principal compilado. M39052 não tinha setup-gradle com cache explícito; aplicar exatamente o escopo de cache M41841 já aprovado na CI principal, apenas modules-2 e mesma política de escrita restrita. Build diagnóstico mantém uma tentativa, pipefail, falha real e mensagem 429; sem novos endpoints, versões, bypass TLS, assinatura persistente ou mudança de pacote. Teste M39089 compara os dois blocos de cache e verifica gate obrigatório, loopback, flags OFF e artefato diagnóstico. O cache reduz downloads; pode não estar aquecido, e não garante disponibilidade Maven. Revalidar CI integral no novo SHA; não sincronizar antes de aprovação. R75.2 operacional continua pendente; nenhuma alteração SQL, serviço, rede ou produção.
