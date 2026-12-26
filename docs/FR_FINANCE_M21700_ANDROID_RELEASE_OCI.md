# M21700 — Preparação de APK release OCI (sem publicação)

A aplicação debug AI Studio utiliza sufixo .aistudio. Release usa outra identidade Android; não atualiza o debug instalado por cima. O identificador comercial definitivo deve ser aprovado antes de publicar.

## Fronteiras implementadas

- Tarefa Gradle release exige keystore PKCS12 dedicado e quatro variáveis FR_FINANCE_ANDROID_RELEASE_*; não aceita a chave persistente do debug.
- Artefato nativo release deve ter androidScheme=https, cleartext=false e não pode carregar URL do FastAPI local http://127.0.0.1:8000.
- Perfil FR_FINANCE_ANDROID_RELEASE_PROFILE=1 exige VITE_API_URL HTTPS pública sem login, query, path ou domínio local. A sincronização Capacitor falha se esses limites não forem atendidos.
- CI valida os contratos estaticamente. Nenhuma chave ou certificado real foi criada nem transmitida.

## Somente depois da API OCI homologada

    export FR_FINANCE_ANDROID_RELEASE_PROFILE=1
    export VITE_API_URL=https://api.SEUDOMINIO.com.br
    npm run cap:build
    cd android
    # Injetar as quatro variáveis FR_FINANCE_ANDROID_RELEASE_* via cofre.
    ./gradlew --no-daemon assembleRelease

Não executar com domínio fictício. Antes da produção faltam: autenticação de produção (explicitamente bloqueada hoje), OCI e HTTPS, banco com RLS/backup, OAuth de cada tenant, webhooks de testes, conciliação independente, assinatura release e testes Android completos. M21700 não libera dinheiro real.

## M42919 — correção da fronteira de compilação existente

A configuração Gradle bloqueia tarefas indiretas que incluam release sem seleção explícita, exige perfil HTTPS, versionCode explícito válido e PKCS12 com entrada privada cujo certificado SHA-256 corresponda a `FR_FINANCE_ANDROID_RELEASE_CERT_SHA256` (pin público aprovado pelo proprietário, não segredo). O certificado debug original é recusado. Não criar/substituir chave, não alterar o applicationId e não distribuir APK antes de aprovação expressa da identidade comercial. A CI geral executa negativas Gradle diretas e agregadas e mantém a compilação debug original; teste negativo não prova custódia real. Usar o versionCode do script existente `backend/scripts/frfinance_android_version_code.py` com HEAD exato e histórico integral, conferir pacote/versão/certificado no APK por aapt/apksigner antes de qualquer distribuição. O perfil e o pin devem estar no ambiente da execução Gradle, além das quatro variáveis de assinatura. O endpoint HTTPS efetivo continua dependente de homologação OCI. CP26-0264, matriz 330/2310 e issue #5 preservados; nenhum novo módulo, função de produto, função SQL, deploy ou liberação financeira.
