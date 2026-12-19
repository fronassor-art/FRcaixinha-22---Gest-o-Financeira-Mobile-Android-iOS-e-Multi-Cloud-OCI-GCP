# FR Finance M42010 — configuração efetiva systemd: evidência offline (NO-GO)

Base 3d833d83c4332d26c87bb6024be3032ef535faec; M42000 CI 146/146, geral 7/7, 43/43 testes OCI e M40600/M40941 source-only confirmados pelo operador. Caderno Mestre e Contrato Técnico V2.3 de 26/11/2026; CP26-0022/CP26-0076, CP26-0274; issue #5. Não atualizar aceite independente nem os 330 IDs/2310 etapas.

## Implementação
O módulo oci_staging_unit_evidence.py compara bytes do fragmento instalado com pin revisado M42000 e uma observação offline de propriedades selecionadas de systemd. Rejeita ausência, duplicidade, propriedades extras, drop-ins, reload pendente, privilégios, comandos adicionais, arquivos de ambiente alternativos, bind/argv divergentes e sintaxe inesperada. Não coleta credenciais, executa shell, instala ou inicia serviço. A suíte M37323/M37330 existente recebe regressões sintéticas; não são provas da VM.

## Coleta futura — somente após autorização operacional
Na VM já existente e identificada, operador independente deve comprovar Ubuntu 24.04 ARM64, versão systemd, patches, SSH e identidade do host; comparar SHA do código e bytes do fragmento da unidade fr-finance-staging-api.service. Capturar systemctl show --all com --property para cada nome de OBSERVATION_PROPERTIES, nunca Environment nem conteúdo de runtime.env. O formato real de systemd deve ser validado na VM antes de aceitar observação. O caminho proposto /etc/systemd/system é uma escolha de implantação a revisar; não instalar neste pacote. Não confundir arquivo de condição com autorização. Qualquer formato não previsto bloqueia; não relaxar silenciosamente.

O verificador é uma função pura que recebe texto e bytes em memória. Não fornece coletor remoto, não autentica evidências, não comprova PID/UID efetivos, grupos reais, proprietário do código, configuração integral, flags, listeners ou saúde. Uma observação forjada pode ser consistente. Próxima evidência: cadeia de custódia do host, configuração efetiva completa, identidade do processo, SHA e sockets; só depois autorização explícita para qualquer start/reload. Validar ambiente e Vault/IAM sem imprimir segredos. Não ler PostgreSQL original, não criar role/banco, não aplicar SQL. Nenhuma exposição de porta, compra, DNS, release ou ativação financeira.

## Aceite
Requisito -> oci_staging_unit_evidence.py -> test_m37323_m37330_oci_bootstrap_plan_ci.py -> SHA/run CI -> observação independente da VM -> revisão humana. O PASS sintético não fecha CP26-0022/0076/0274 nem issue #5. PIX_REAL, PAGAMENTOS_REAIS, ATIVACAO_REAL e comunicações reais OFF; PRODUCTION=BLOCKED. M40840 e M40930 preservados.
