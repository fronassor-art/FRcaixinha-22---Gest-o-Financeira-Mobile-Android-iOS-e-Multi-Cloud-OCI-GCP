# M18-15-F3 — preparação sustentável de staging (NO-GO)

Autorização do operador em 05/12/2026: desenvolvimento e preparação técnica na VM existente; mudanças operacionais permanentes exigem autorização específica. Base d30c32ff5bf45d286101356f7e05b1a5bd4cf41e, CI 160/160, geral 14/14, APK debug 4000187, M40600/M40941 source-only. [Evidência operacional R8E/R8D](../issues/5#issuecomment-7441978392): supervisor remoto exit 0, integração privada e rollback PASS, transportador exit 1; sem equivalência integral dos manifestos históricos. Não repetir o ensaio para obter exit zero. Autorização R8E encerrada; não alterar origem SSH sem escopo renovado. CTM/CM V2.3 §§13.4/15.2, matriz 330/2310 grupos 03/18/20 e issue #5 preservados.

## Plano dependente de evidências (não executável como instalação)

| Etapa | Entrega e critério de aceite | Limite |
|---|---|---|
| F3A | Inventário offline no host existente: VM, hashes host/PGDATA antes/depois, units efetivas, boot/restart, marcador, runtime root:root 0600 e flags, CA, espaço livre. | Somente leitura; retorno real necessário. |
| F3B | Confirmar qual cópia Oracle corresponde ao backup autoritativo atual Termux, catálogo, WAL, identidades e reconciliação; backup restaurável e janela de cutover, rollback e titularidade única. | Não promover candidato E6, nem iniciar original, nem migrar sem autorização específica. |
| F3C | Revisar política de serviço e custódia após reboot; runtime.env em /run é volátil. Proposta: Restart=no, sem enable automático inicialmente, fail closed se segredo/CA ausente; fonte e venv root protegidos, processo UID997/GID987, -I -B -S, importação controlada como R8D, sem .pth. | Não instalar unit nem alterar marcador/segredos. IAM/Vault/custo requerem aprovação separada. |
| F3D | Ensaio de health privado sustentado, não login. Reutilizar o serviço existente e Caddy autenticado; loopback 8000/8443, admin off, h1/h2, única rota GET /api/health sem query, filtros e negativos R8. Definir stop, timeout, logs mínimos, verificação PID/commit e rollback. PG 5433 apenas loopback; não expor banco. | Não instalar Caddy nem habilitar serviços nesta fase de preparação. |
| F3E | Provar domínio api.frfinance.com.br, DNS A/AAAA/CNAME/CAA e VNIC, autorizações ACME/443 (80 apenas se necessário), firewall OCI e SO com ETag e reversão, ausência de portas 5433/8000/8443/2019 públicas. Propor allowlist temporária, limites por rota e custo. | Não alterar DNS, firewall, MX/apex, certificados ou IAM. |
| F3F | Build Android separado com VITE_API_URL=https://api.frfinance.com.br, origin Capacitor https://localhost, cleartext=false, perfil debug sem flags reais; verificar SHA, assinatura, SNI, certificado público e negativos físicos. | Não importar CA interna no aparelho, não usar URL IP/Termux como release, não distribuir a membros. |
| F3G | Revisão adversarial identidade/RLS com três logins e Bearer Master, CORS, antiabuso, sessão/revogação, papéis, isolamento tenant, gates SQL/PSP; fixtures sintéticas autorizadas. | Health não demonstra autenticação nem concede escrita; não ampliar rotas enquanto gates pendentes. |
| F3H | Aceite independente, backup cifrado diário, WAL <=15 min, retenção 35 dias, cópia externa, RPO<=60min/RTO<=480min e ensaio trimestral, AT-01..50 e 20+7 gates, jurídico/PSP/LGPD, aceite humano. | Nenhuma liberação automática. |

## Artefatos e algoritmo

`backend/scripts/frfinance_m18_15_f3_review.py --review` valida cinco blobs dos templates/base existentes, lista gates abertos e termina NO-GO. `--oracle-readonly` é coletor a entregar por SSH estrito e hashes após CI e sync; não executar diretamente a partir de um checkout não verificado. Usa helpers R3/R4/R8, verifica identidade/host offline antes e depois, consulta somente propriedades systemctl show de quatro units conhecidas, imprime enums em vez de ExecStart/Environment/DSN/PII e mede espaço livre sem escrever. Unit inexistente/ausente, boot habilitado, restart e drop-ins são achados para decisão, não aprovação. Não altera permissões, não inicia PG, não consulta SQL, não cria VM/banco, não grava arquivos. Não repete hashes completos do backend/venv; o recibo R8D é histórico e deverá ser revalidado antes de aplicação. Não atesta DNS, serviço online, firewall efetivo externo, RLS ou backups novos. O modo review não acessa OCI.

Reconciliação de saída: exige marcadores completos do supervisor, rejects conflito/exit remoto não zero; exit de transporte não zero permanece revisão, não sucesso agregado. CLI nova usa sys.exit fora de except Exception; teste subprocesso prova 0/1, não modifica o transportador R8A histórico (arquivo original somente no operador; correção e teste ainda necessários antes de reutilizar). Não aceitar marcador isolado ou converter erro de transporte em PASS.

Os templates existentes permanecem byte a byte (inclusive o Restart=on-failure histórico, que não será instalado/ativado pelo F3). Não alterar app, roles, SQL, Caddyfile, runtime.env, PGDATA, M40840/M40930/M41180, domínio ou APK runtime. Testes positivos/negativos de pins, symlink, recibo, parser, estados, comandos somente leitura, redaction e códigos de saída em workflow específico existente. CI integral e sync source-only precedem execução de inventário. F3B–H dependem de decisões e evidências, não foram implementadas como autorização/aplicador.

PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; comunicações reais OFF; PRODUCTION=BLOCKED.

## F3A-R2 / F3B1 — 05/12/2026

Inventário operacional real F3A exit 0, estado offline preservado, units FastAPI/Caddy ausentes. F3B1 revisa custódia do M17A sem conexões SQL, não atesta atualidade/equivalência E6 nem autoriza cutover; detalhes em docs/FR_FINANCE_M18_15_F3B_BACKUP_REVIEW_NO_GO.md. Recuperação /32 manual autorizada apenas durante F3. Sem alteração SQL, serviço ou produção.
