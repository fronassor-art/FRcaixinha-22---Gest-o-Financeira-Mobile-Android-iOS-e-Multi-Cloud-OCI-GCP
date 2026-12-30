# R105C382-C — custódia isolada e comunicação mínima (source-only)

Data: 30/12/2026. Base e0c14418f054ce187d59d1a61947e36f095c413b.
PR #2 Draft; issue #5 permanece NO-GO. Matriz de 330 IDs / 2310 etapas preservada.
Autorização: preparação, sem IAM adicional, alteração de firewall, reinício,
DML, migração ou pagamento real.

## Evidência predecessora — não repetir
- R105C379-B.3: APK Release 4000403 publicado; API, FastAPI e PG preservados.
- R105C381: identidade do titular MP Brasil constatada por GET sem movimentação.
- R105C382-A: segredo distinto da caixinha oficial já ativo e recuperado
  com integridade no OCI Vault pelo operador. O segredo TEST está preservado.
- R105C382-B.2: Dynamic Group exclusivo da VM, IAM anterior preservado;
  o usuário ocarun obteve HTTP 200 no IMDSv2. Não ampliar acesso de instance
  principal ao segredo comercial. FastAPI possui IPAddressDeny global com
  IPAddressAllow apenas loopback. Nenhuma permissão adicional foi concedida.
- R105C357/358/365: consultas isoladas, fronteira financeira bloqueada e
  referência da caixinha oficial protegida. Não criar tenant, conta ou ciclo.

## Código e limites
- backend/app/r105c382_systemd_mp.py: candidato que exige flags OFF, caminho
  de credencial fixo do serviço, UID não-root, arquivos com permissões
  restritas, ausência de symlink e hardlink, JSON estrito e vínculo
  tenant/conta/finalidade confirmado pelo contrato M3100 e registro segregado.
  Não há fallback de token em variável, banco ou credencial de teste.
  Nenhuma rota importa este módulo. Nenhum carregamento automático.
- A verificação de identidade constrói exclusivamente GET HTTPS
  api.mercadolibre.com/users/me com MockTransport exato e handler confiável de
  teste; valida conta e site MLB, rejeita redirecionamento, erro, duplicidade
  JSON e corpo grande. Não existe transporte real aprovado nesta etapa.
- O token em memória não deve ser serializado nem passado a logs,
  dataclasses.asdict, debugging ou dumps. Repr oculto não é proteção
  contra leitura de memória. A validação de binding é uma condição
  necessária, não prova da completude do registro nem do OAuth.
- A credencial de dashboard verificada NÃO substitui consentimento OAuth
  por administrador, vinculação autoritativa, autorização regulada,
  capacidade de entrada/saída, revogação e reconciliação.
- Não modifica mp_pix_execution, mp_orders_api, M40740, M40840, M40930,
  ACLs, GUC ou RLS. Não emitir ProviderCredentials habilitadas.
- backend/scripts/frfinance_r105c382_credential_preflight.py: somente leitura,
  host/UID/PID/flags/configuração de rede, disponibilidade de systemd-creds.
  Não lê o conteúdo de segredo, não escreve host, não chama PSP ou PG.
  Uma ausência/incompatibilidade falha fechada.
- backend/tests/test_r105c382_systemd_mp.py: dez testes sintéticos (com
  múltiplos subcasos); sem credencial real. Workflow específico em CI.

## Candidato de custódia para uma operação posteriormente autorizada
Oracle Vault é a fonte oficial. Não conceder leitura à identidade ampla da VM.
A entrega parte do cliente OCI já autenticado do operador. O operador
recupera somente a versão aprovada do segredo existente, no processo
local, sem saída no terminal, sem shell expansion, histórico, argv,
variável de ambiente com token ou arquivo plaintext. Confirmar conta exata
com o método de fingerprint original R105C381 e caixinha oficial a partir
da referência R105C365 atualizada e atestada. Não copiar IDs reais de tenant,
conta ou token para Git.

Envelope JSON de versão 1 (schema, sem valores reais): version: 1;
purpose: TENANT_FINANCIAL; tenant_id: UUID canônico; provider_account_id:
string numérica; access_token: token de produção. Não inferir consentimento
do formato. Usar somente a conta autorizada e a versão confirmada.

Na etapa posterior, transferir envelope por stdin sobre SSH já fixado
(strict host key), raiz de custódia no host com proprietário root:root
e modo 0700. Candidato root-only para cifragem:

```text
systemd-creds encrypt --with-key=host --name=frfinance-mp-official-tenant-v1 - <DESTINO_TEMPORARIO_PROTEGIDO>
```

Não executar aqui. A primeira cifragem host-key pode inicializar a chave local
/var/lib/systemd/credential.secret; essa escrita também requer autorização.
Validar no próprio host suporte, host key, segurança de
diretórios/arquivos, compatibilidade de versão, fluxo stdin sem pseudo-TTY,
trace/log/dump e leitura comparativa via pipe em memória com segredo sintético
antes do comercial. Não gravar chave do host em backup junto ao ciphertext
sem proteção independente. Verificar ausência de conteúdo visível em proc,
journald e saída. Cifrar primeiro em destino temporário privado e publicar
atomicamente sem substituição de arquivo existente; persistir apenas
ciphertext 0600 root:root. Sem instalar drop-in nesta etapa.

Candidato de drop-in, **não instalado**:
```ini
[Service]
LoadCredentialEncrypted=frfinance-mp-official-tenant-v1:/etc/frfinance-credentials/frfinance-mp-official-tenant-v1.cred
```

Após autorização distinta: validar que a unit obtém o diretório de
credencial esperado, que root e o UID dedicado são os únicos capazes de
ler o material, que outro processo com o mesmo UID não constitui fronteira
isolada e que o restante da política de serviço foi preservado. Testar
primeiro com material sintético. Não relaxar permissões para adaptar o
leitor. A cifragem com chave do host protege a custódia em repouso sob a
confiança do host; não protege contra root comprometido ou serviço
autorizado comprometido. A chave local e o ciphertext juntos requerem
proteção. O serviço atualmente não tem a credencial instalada.

Rotação/revogação: versionar referência Vault e segredo cifrado por operação
autorizada; conferir identidade/consentimento e deixar arquivo anterior
protegido para rollback limitado, nunca restaurar token revogado. Backup
protegido de configuração e manifestos; caso falhe, remover somente
artefatos novos da operação e restaurar estado anterior, sob autorização.
Não confundir instalação de credencial com liberação de Pix. Reinício do
FastAPI e eventual recuperação ordenada do Caddy ficam fora do escopo.

## Comunicação restrita — candidato, não implantado
Manter IPAddressAllow/IPAddressDeny loopback como existente. Não liberar IP global,
IMDS nem alterar o firewall. Próxima revisão: aproveitar o Caddy existente
como caminho local privado (preferência: socket Unix com ACL e comprovação
de UID, sem novo daemon) após verificar suporte e configuração atual.
A primeira capacidade será somente GET /users/me, com upstream HTTPS
api.mercadolibre.com:443 fixo, host/SNI fixos, TLS e CA verificados,
sem redirecionamentos, sem seleção de URL/host por cliente, sem
encaminhamento arbitrário de método/caminho/query. Cabeçalhos mínimos,
token somente transitório no canal privado, sem access log/body/header
sensível. Sem listener público ou proxy genérico. Teste de isolamento
contra outro UID, requisições POST/CONNECT, host/path alternativo, redirects,
resposta excessiva e falha TLS. Uma allowlist de domínio em código, sozinha,
não é isolamento de rede. Não presumir que Caddy ou o host têm suporte
ao socket/ACL necessários antes do preflight operacional. Se a fronteira
não for viável com o serviço existente, retornar a decisão ao operador.
Nenhuma alteração de config/gate Caddy no pacote.

Somente depois de identidade real autorizada e controles independentes:
adicionar rotas internas exatas de Orders, webhook de entrada assinado,
consulta autoritativa, escopo financeiro persistente, idempotência,
validação da obrigação, conciliação e evidência de ledger. Pix saída
é capacidade distinta. Não liberar pagamentos por mudança de flags.

## Rastreabilidade sem promover aceite
CTM-09 (segredos/logs), CTM-23 e CM-23 (Connect/Orders), MP_CONNECT
(prova externa): módulo candidato + testes sintéticos, documentação e
preflight. Nenhum gate externo, cenário E2E ou requisito integral aceito.
CI deste SHA será verificada antes do source sync. Delta SQL zero;
APK Release existente não alterado. Runtime não implantado.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
