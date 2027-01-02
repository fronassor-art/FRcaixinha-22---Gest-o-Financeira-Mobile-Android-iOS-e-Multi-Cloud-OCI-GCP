# FR Finance R105C67 — pacote de segurança para revisão e CI

**Estado:** APROVADO_PARA_CI=SIM, exclusivamente como candidato source-only para revisão independente R105C67. APROVADO_PARA_EXECUÇÃO=NAO. PUBLICAÇÃO_GITHUB=AGUARDA_REVISÃO_INDEPENDENTE_E_DECISÃO_DO_PROPRIETÁRIO. Nenhuma chamada externa, Order, implantação, migração, reinício, commit ou push foi realizada.

O parecer R105C66 não estava presente como arquivo no workspace. Os requisitos enumerados pelo proprietário em R105C67 foram aplicados e testados. O runbook R105C65 original e os recibos anteriores permanecem locais e intactos. Este documento é sanitizado para possível publicação; o complemento operacional local não integra o pacote GitHub. Não foram alterados o Caderno Mestre nem o Contrato Técnico Mestre.

## Correções direcionadas

1. **Ambiente e recebedor.** `live_mode` ausente é estruturalmente aceito, sem servir como prova de sandbox. Quando presente, somente o booleano `false` passa; `null`, `true`, números, strings, listas e objetos são recusados. O executor operacional lê uma configuração privada e compara o hash do ID do recebedor com o valor aprovado pelo proprietário. A aplicação esperada continua fixada no módulo; respostas Orders precisam corresponder à conta e aplicação configuradas. O token continua exclusivamente no OCI Vault e apenas em memória durante uso autorizado.
2. **Configuração e transporte.** O executor deixou de depender de um arquivo interpretado pelo shell. O parser aceita exatamente seis chaves `KEY=VALUE` em ASCII, sem duplicatas, chaves desconhecidas, quoting, substituição de shell ou valores inválidos; exige arquivo e diretório de propriedade e permissões restritas. Nenhum conteúdo de configuração ou segredo aparece no resultado. Um transporte injetado em testes precisa ser exatamente `httpx.MockTransport`; a chamada real de leitura continua desabilitada operacionalmente nesta etapa.
3. **Journal.** O diretório exige propriedade do processo e modo `0700`; journal e lock exigem arquivo regular, único link, mesmo proprietário e `0600`. A leitura valida esquema fechado, sequência, referência, cadeia de hashes e transições. Arquivo vazio, parcial, symlink ou permissões divergentes bloqueiam. A escrita trata retornos curtos, sincroniza arquivo e diretório, e deixa falhas parciais em estado bloqueado. A cadeia de SHA-256 **detecta corrupção acidental**, mas não autentica contra alguém que possa reescrever deliberadamente todo o arquivo; não foi criada chave ou recurso de custódia novo.
4. **Resultado incerto.** A tentativa fica impedida de novo POST. Um plano local somente leitura exige a referência sintética exata e intervalo ISO de até 31 dias, inspeciona o journal sem criar lock e indica consulta autenticada ao provedor por referência/período. O endpoint concreto e a resposta financeira ainda dependem de revisão operacional; o plano não executa GET nem autoriza débito, crédito ou reenvio.
5. **Isolamento do perfil APRO.** O construtor Orders compartilhado permanece byte a byte igual ao HEAD. O campo APRO é adicionado apenas à tentativa sintética fixa no módulo isolado. A guarda de rede M40740 permanece fechada.

## Arquivos candidatos exatos para revisão independente

| Arquivo | Impacto | SHA-256 |
|---|---|---|
| `backend/app/mp_sandbox_probe.py` | Perfil sintético, parser privado, journal e recuperação local | `827e633fba827567725a144f9389a9ac699cdf9b6bd1c476ba181b6b3f9c052d` |
| `backend/scripts/frfinance_r105c65_users_me_readonly.py` | Executor de identidade com autorização R105C67 e configuração privada | `e7155830436693f637b469ad8d8cc842b3b3968c5e55244913c4980fe1f31090` |
| `backend/tests/test_r105c62_mp_sandbox_probe.py` | Regressão da nomenclatura de fixture | `2aac7fb650d83119309646cdc3fe7557e8cc23b3f57fa15ac4c0b5ef0018c57d` |
| `backend/tests/test_r105c64_mp_sandbox_probe.py` | Perfil, journal, concorrência e bloqueios anteriores | `56dc10f9d5deabd31a226e295d2e294a7ed9d68c9d1e470b9247c1f2b7e887ab` |
| `backend/tests/test_r105c65_users_me_readonly.py` | Leitura simulada, resposta limitada e sem vazamento | `0eb583e9b37db45581a483968222c793613940301e230d5929dcc23f500b6e12` |
| `backend/tests/test_r105c67_security_ci.py` | Parser, owner pin, permissões, live_mode, transporte, falha de escrita, corrupção e recuperação | `0a156054df7c4ca20f684a78981861f77b8e5cfaf86569600631181c79f2144a` |
| Este checkpoint | Documento sanitizado de revisão | SHA-256 no recibo externo, sem hash autorreferente |

A revisão independente deve concentrar-se no delta R105C67: validação `live_mode`, parser/ownership/pin, proibição de transporte injetado não simulado, journal, recuperação e sanitização desta documentação. Os três arquivos de teste R105C62/R105C64/R105C65 não mudaram desde o checkpoint R105C65.

Todos os arquivos de código/teste acima são adições integrais ainda não rastreadas. O módulo compartilhado `mp_orders_api.py` tem diff vazio contra o HEAD. Os documentos operacionais R105C62/R105C64/R105C65 e executores antigos permanecem locais, fora desta lista de publicação.

## Verificação local e comandos source-only

Em `backend`:

```sh
python3 -m pytest -q tests/test_r105c62_mp_sandbox_probe.py tests/test_r105c64_mp_sandbox_probe.py tests/test_r105c65_users_me_readonly.py tests/test_r105c67_security_ci.py tests/test_m4100_orders_pix_ci.py tests/test_m3500_mp_pix_provider_ports_ci.py tests/test_m2800_oci_mp_connectors_ci.py
python3 -m scripts.frfinance_r105c65_users_me_readonly --plan
```

Na raiz do repositório:

```sh
git diff --check
git diff --exit-code HEAD -- backend/app/mp_orders_api.py
```

Resultado registrado: **176 passed**, cinco avisos preexistentes de depreciação Starlette/FastAPI; comando `--plan` apenas local; nenhum transporte externo usado. `git diff --check` do conteúdo rastreado e `git diff --no-index --check` dos novos arquivos não apontaram whitespace. Os checks existentes da PR pertencem ao HEAD anterior; os candidatos acima ainda não rodaram na CI do GitHub.

## C55 e três painéis: dependência concreta

A evidência já aprovada confirma Run Command como usuário limitado e SDK/segredo em uma leitura isolada; ela não comprova o usuário do worker FastAPI nem o contexto SQL autenticado. O próximo passo é obter leitura mínima de `User`/PID/UID do serviço por transporte Console já comprovado, sem repetir inventários. Em seguida, usar um **canal administrativo preexistente e autorizado** para executar C55 somente leitura, com sessão SQL cuja identidade, papel, emissor e custódia sejam atestados. O recibo deve cobrir grants, RLS/FORCE RLS, políticas, GUC autenticado e testes negativos entre contas e caixinhas. Se o canal administrativo existente não estiver disponível, uma alternativa de acesso mínimo exige proposta e autorização próprias; não se ampliam privilégios do usuário do Run Command.

Ações futuras com autorizações **distintas**: leitura operacional Console; uso de canal administrativo e consulta SQL C55; eventual novo canal IAM/rede caso indispensável; mudança de código SQL/ACL/RLS ou configuração; deploy/restart; GET externo de identidade; criação de uma única Order sandbox; qualquer ativação financeira real. Nenhuma dessas autorizações é inferida deste pacote. Painéis Master, Administrador e Membro e primeiro Pix real seguem NO-GO até evidência SQL e homologação física/financeira.

`PIX_REAL=OFF`; `PAGAMENTOS_REAIS=OFF`; `ATIVACAO_REAL=OFF`; `PRODUCTION=BLOCKED`.
