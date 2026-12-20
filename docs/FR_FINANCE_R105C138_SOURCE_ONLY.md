# FR Finance R105C138 — pacote candidato source-only

Base: `bda32a219ba746a8fbfdf134c1bb19cef33621f2` na branch
`atualizacao-ai-studio-9b46a63187`. Este arquivo não autoriza publicação,
migração, implantação, assinatura ou movimentação financeira.

## Entrega implementada

- A simulação de empréstimos existente recebe os parâmetros da política e do
  ciclo pelo token autenticado e por função SQL candidata `SECURITY DEFINER`.
- Com `FRFINANCE_MEMBER_READ_CONTRACTS=1`, somente o executor V2.3 existente
  realiza a consulta em transação `READ ONLY`, com identidade de conexão,
  catálogo, funções, dependências, ACL, RLS e `FORCE RLS` atestados.
- O perfil anterior de 49 funções e 15 comandos permanece aceito. O perfil
  sucessor exige exatamente a 50ª definição e a relação `policies` protegida.
- A rota mantém o algoritmo Price, rejeita escopo cruzado e não grava
  empréstimos, ledger, saldo ou cobranças. A tela existente já utiliza a rota.
- O candidato SQL R105C138 substitui a proposta R105C123 para esta consulta.
  A proposta R105C123 é preservada como histórico e não deve ser aplicada
  junto com o sucessor.

## Evidência disponível

- Testes offline focados: 80 aprovados. Testes de wiring e isolamento: 4
  aprovados e 23 ignorados por exigirem fixture próprio.
- PostgreSQL 18 descartável: migrações históricas de fixture, perfil V2.3,
  candidato R105C138, revogação R105C100, reversão R105C102 e reaplicação
  executados localmente. Atestação do perfil sucessor aprovada.
- No mesmo banco descartável, a rota FastAPI respondeu HTTP 200 para membro
  autenticado com ciclo explícito e implícito; houve rejeição de outra
  caixinha, token inválido, sessão revogada e acesso direto a `policies`.
- O novo passo do workflow foi preparado, mas não executado em CI GitHub nem
  publicado. A aprovação anterior de M42800/M42915 e CI 7/7 pertence apenas
  ao SHA base.
- O harness PG18 integral local chegou a M42915 com a atestação e as 15
  leituras aprovadas, mas parou em M41440 (ponte TypeScript do formulário
  móvel). Portanto não há PASS local do percurso integral para este pacote.

## Condições ainda impeditivas

- R105C102_CONSUMER_CUTOVER_PENDING permanece. A revogação das ACLs legadas
  afeta outras rotas ativas de leitura e escrita. Elas exigem fronteiras
  próprias com provas de autorização antes do corte Oracle.
- R105C138 falha deliberadamente no ramo Oracle. A remoção desse bloqueio
  exige mapeamento concluído dos consumidores de `policies`, equivalência do
  catálogo Oracle, testes de todos os três perfis e autorização operacional.
- A atestação operacional do novo contrato e a função SQL ainda não foram
  instaladas na Oracle. O flag do contrato permanece desligado lá.
- O APK unsigned da base não inclui este pacote e não deve ser assinado como
  versão final da integração.

## Ordem candidata para um corte futuro

1. Publicar e aprovar este pacote e todas as substituições necessárias dos
   consumidores ativos, com PG18 descartável, CI Push e PR integral.
2. Conferir catálogo/ACL autoritativos e produzir backup cifrado, testando
   restauração fora do banco autoritativo sob autorização específica.
3. Em janela coordenada, aplicar a autenticação de leitura R105C129 e os
   contratos sucessores aprovados; verificar o catálogo antes da revogação.
4. Aplicar R105C100 somente após todos os consumidores legítimos passarem
   sem ACL direta; usar R105C102 apenas como reversão comprovada.
5. Implantar o backend do mesmo SHA, atestar 49/50 funções conforme o estado,
   testar três perfis e manter as operações financeiras reais desligadas.
6. Gerar unsigned do SHA final, assinar com a chave comercial existente e
   homologar atualização do release instalado sem desinstalação.

**Decisão neste checkpoint:** NO-GO para migração Oracle, implantação e
distribuição. `PIX_REAL=OFF`, `PAGAMENTOS_REAIS=OFF`, `ATIVACAO_REAL=OFF`,
`PRODUCTION=BLOCKED`.
