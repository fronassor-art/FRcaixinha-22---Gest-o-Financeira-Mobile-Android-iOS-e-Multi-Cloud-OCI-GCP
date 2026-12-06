# M41841 — reduzir pressão Maven Central, preservar gate APK

Base 881431a7e44105c8c9d2732864f4720662795e67; M41840 run 46165203797, dois attempts com seis jobs aprovados e APK falho; jobs 141042776862 e 141046705611. Causa reproduzida: HTTP 429 na resolução Maven, cache npm restaurado porém Gradle User Home vazio e somente leitura. O retry interno de três tentativas repetiu 429. Não confundir com falha TypeScript ou assinatura.

Medida: cache gravável apenas no repositório autorizado, push da branch exata ou PR #2 interna da mesma branch; inclui dependências Gradle modules-2, sem armazenar outputs de build, assinatura, credenciais ou configuration cache. Outros escopos somente leitura. 429 termina a tentativa sem bombardear Maven; demais falhas transitórias mantêm limite anterior. Sem trocar endpoints, espelhos, versões, TLS ou política de assinatura. Todos os gates e verificações independentes do APK continuam obrigatórios. Teste regressivo no teste M39089 existente. Ainda depende de acesso Maven e cache aquecido; não promete remover bloqueio externo. Referência: https://central.sonatype.org/faq/429-error/ e https://github.com/gradle/actions/blob/main/docs/setup-gradle.md.

Nenhum acesso ao banco original, migração, restart, nova infraestrutura ou ativação real. M41830 último Termux; M41840 ainda não sincronizado. M41841 candidato até CI integral, APK e verificação pós-sync.
