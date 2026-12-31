# R105C386 — candidato de vínculo e identidade operacional, source-only

Base b9b17d40662e3f7886ae341ef3cc75c7e8e42701, PR #2 Draft, issue #5 NO-GO.
Predecessor R105C385 comprovado pelo operador: segredo comercial CURRENT
no OCI Vault, identidade brasileira e SHA-256 da conta oficial coincidentes,
cifragem sintética e comercial com roundtrip, ciphertext root:root 0600
preparado em /etc/frfinance-credentials. Não recuperar novamente o token.
R105C384-A: systemd 255, zero LoadCredential e LoadCredentialEncrypted
via D-Bus tipado; a representação textual anterior causou falso bloqueio.

## Escopo técnico

- O módulo existente de custódia aceita somente dois nomes fixos de
  credencial unit-scoped; mantém o leitor e as condições anteriores.
- A rota POST interna exata /internal/frfinance/r105c386/identity está
  desligada por padrão; não faz parte da API pública nem do OpenAPI.
  A função central pilot_request_allowed controla também essa rota não financeira;
  exige staging, perfil de consultas íntegro e enable explícito. O middleware
  permanece com uma única fronteira antes de call_next. Todas as demais
  decisões e gates financeiros continuam intactos.
- Requer flags financeiras OFF, UID não-root, diretório systemd exato,
  origem 127.0.0.1, Host 127.0.0.1:8000, sem encaminhamento, query ou corpo,
  permit separado com prazo máximo de 600 segundos, fingerprint, UUID
  oficial e hash de desafio aleatório. Um único uso por processo antes de
  qualquer saída. Sem retry automático. Esta proteção em memória não
  é persistente: exigir um worker e manter permit curto; após reinício
  não reutilizar permit. Revogar removendo enable/permit no próximo corte.
- O permit deve ser emitido pelo operador root a partir da referência
  oficial R105C365 validada e fingerprint R105C381/385, nunca de payload
  do cliente. Não criar binding M3100, OAuth consent ou ProviderCredentials.
  O resultado é apenas identity_verified e financial_authorization=false.
- R105C390-A comprovou Caddy DynamicUser=yes (UID observado 62200, não
  fixar esse número), FastAPI UID 997/GID 987. Socket Unix fixo em
  diretório criado pelo systemd para Caddy. Após start, operador root
  verifica UID/PID/cgroup e atribui apenas o grupo exclusivo do FastAPI
  ao diretório 0750 e socket 0660, mantendo owner Caddy. O cliente exige
  mesmo owner dinâmico, grupo e modos exatos, ausência de ACL adicional,
  SO_PEERCRED não-root distinto do FastAPI e cgroup v2 exato
  0::/system.slice/caddy.service, com revalidação dos inodes após connect.
  Recriação/restart sem nova atestação operacional falha fechada.
  Sem fallback TCP/DNS/proxy no FastAPI. O Caddy existente é o único
  candidato para a chamada HTTPS externa; não abrir nova porta IP.
- Caddy recebe exclusivamente GET /users/me com Host interno fixo,
  expressão de URI exata, rewrite fixo e upstream api.mercadolibre.com:443
  com TLS/SNI/CA padrão, sem skip_verify. Respostas não são seguidas
  como redirects pelo cliente. Sem logs de acesso do servidor privado.
  Acesso a identidade não implica recebimento/Pix/Orders.
- O gerador do Caddy prepara original, candidato, gate original e
  candidato, manifestos em backup root-only independente do runtime.
  Exige hashes R105C379-B.3; única alteração semântica é um servidor
  privado, gate substitui exclusivamente o hash. Não instala, não inicia.
  R105C389 comprovou caddy validate do candidato existente; execução
  do listener e testes negativos ainda exigem atestação antes de qualquer credencial
  comercial transitar pelo Caddy.

## Sequência posterior (autorizações separadas)

1. Verificar HEAD/CI integral, source sync M40600/M40941; manifesto de
   fontes da Oracle (o runtime não é o HEAD source-only), arquivos
   aprovados e correspondência dos hashes. Validar UID/GID/PID do
   FastAPI e Caddy: preservar DynamicUser=yes, sem elevar privilégios;
   nenhuma conta/processo não autorizado pode usar o grupo primário do FastAPI.
   Se não for o caso, parar, não ampliar grupo, IAM nem firewall.
2. Confirmar configuração existente, flags e gate, arquivo cifrado
   preparado, D-Bus LoadCredential/LoadCredentialEncrypted sem colisão,
   PID/health PG/API/Caddy e APK público. Gerar candidato no backup
   /var/backups/frfinance-r105c386-prepared, validar binário Caddy, guardar
   hashes e metadata de origem de cada arquivo, drop-in e diretório.
   Não imprimir ciphertext descriptografado, token, permit ou IDs.
3. Somente com autorização de implantação: preservar backup dos
   originais/candidatos, conferir ausência do diretório e socket. Preparar
   drop-in da unit Caddy existente com RuntimeDirectory=frfinance-mp-identity
   e RuntimeDirectoryMode=0750, mantendo DynamicUser=yes e ProtectSystem=strict.
   Não adicionar grupo suplementar, serviço ou porta. Instalar apenas arquivos Python
   aprovados e candidato Caddy/gate, e drop-in da unit existente. O
   candidato de drop-in deve incluir LoadCredentialEncrypted para
   frfinance-mp-official-tenant-v1:/etc/frfinance-credentials/frfinance-mp-official-tenant-v1.cred,
   LoadCredential para frfinance-mp-identity-permit-v1 a partir de arquivo
   root-only e Environment=FRFINANCE_R105C386_IDENTITY_ONLY=1.
   Proteger dumps (LimitCORE=0), manter todas as restrições anteriores,
   nenhum acesso generalizado ao IMDS, nenhuma permissão IAM nova.
   Gerar desafio aleatório somente no processo operador, armazenar no
   permit apenas SHA-256 do desafio e o vínculo aprovado, sem expor
   argv/environment/log. Permit version=1, purpose=OFFICIAL_TENANT_IDENTITY_ONLY,
   official_tenant_id, account_fingerprint, nonce_sha256, issued_at,
   expires_at; máximo 600s. Não reutilizar após reinício.
4. Ordem de inicialização: parar/iniciar apenas serviços autorizados;
   PG PID preservado. FastAPI local HTTP200 antes do Caddy, Caddy gate
   preservado, Caddy start após readiness local. Com Caddy ativo, verificar UID dinâmico,
   cgroup e listener, então root atribui grupo do FastAPI aos dois paths
   exatos com owner preservado e modos 0750/0660; não seguir symlinks.
   Conferir novamente PID, inode, ACL e acesso pelo mount namespace do FastAPI.
   Confirmar external health,
   APK hash e rotas públicas existentes. Confirmar listener Unix pelo PID
   do Caddy, ACLs de arquivos/ancestrais, socket owner/group/mode e
   visibilidade sob o mount namespace do FastAPI. Provar que não existe
   listener TCP adicional. Testar outras UIDs, GET/POST/CONNECT malformados,
   host/path/query não admitidos, rota interna pública negada, logs sem
   challenge/token. Usar material sintético para prova de custódia/log.
   Verificar ausência de debug/log_credentials, respostas/headers sensíveis
   em logs. Não relaxar as proteções se a sintaxe/ownership não servir.
5. Somente depois dessas provas e autorização explícita de consulta:
   chamar o POST local com desafio em memória, uma vez, sem corpo,
   Host 127.0.0.1:8000, sem proxy/redirecionamento. Confirmar identidade
   via GET no Caddy. Não imprimir dados de provedor. Encerrar autorização
   efêmera, preservar ciphertext e revogar permit conforme corte aprovado.
6. Rollback: restaurar bytes/meta dos originais e hash do gate, remover
   somente arquivos/paths novos identificados no manifesto; nunca remover
   ciphertext R105C385 ou chave de host. Restaurar drop-in/config anterior,
   daemon-reload apenas autorizado, iniciar API primeiro até 200, Caddy
   depois, verificar PIDs, health/HTTPS/auth/base APK. Se rollback falhar,
   bloquear release, não repetir nem ativar flags.

Limites: testes locais com respostas simuladas e metadados sintéticos,
não ensaio Caddy real, não prova de OAuth, de capacidade regulada ou de
segregação autoritativa completa. CM-23, CTM-09, CTM-23 e MP_CONNECT:
código/segurança candidatos, requisitos e sete etapas permanecem abertas.
Matriz 330/2310 e gates M40840/M40930 inalterados. Sem SQL, entitlement,
APK release novo, OCI/IAM, Caddy/FastAPI restart ou pagamento real.

R105C390-A: nenhum arquivo de backup FastAPI foi criado na tentativa
anterior, que parou na hipótese incorreta de peer root. Este ajuste é
source-only; não repete geração do Caddy nem custódia R105C385. A
visibilidade de /proc/PID/cgroup, RuntimeDirectory e permissões reais
após start não foi ensaiada na VM; se falhar, rollback, sem fallback.

## R105C394 — ACL unit-scoped comprovada em R105C393-D

R105C393-D observou diretório root:root 0550, arquivos root:root 0440,
montagem somente leitura e ACL POSIX v2 com owner r-x/r--, única entrada
nomeada para UID efetivo FastAPI (997 observado), group_obj=0, máscara
r-x/r-- e other=0. Nenhum conteúdo da credencial foi lido; consulta não
executada; rollback PASS, PG PID e APK preservados. O leitor mantém a
política owner-only anterior e aceita a forma ACL exclusivamente no
path fixo da unit, com UID efetivo não-root, owner/group root, ACL binária
exata, sem ACL default, montagem read-only, tipo/link e tamanho válidos.
Os bits de grupo representam a máscara ACL, não permissão do grupo.
Não alterar chmod, chown ou ACL dos arquivos de credencial do systemd.
Revalidar metadados e ACL antes/depois de leitura por descritor. O
candidato Caddy e seus dois drop-ins preparados não mudam; o roteiro
operacional deve validar o perfil ACL real e negar leitura por outros
UIDs antes do único GET de identidade. Nenhuma autorização financeira.
