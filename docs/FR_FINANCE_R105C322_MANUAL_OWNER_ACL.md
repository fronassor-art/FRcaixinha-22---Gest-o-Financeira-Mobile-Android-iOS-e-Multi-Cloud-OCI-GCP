# R105C322 — preparação da fonte SQL operacional de ACL manual (NO-GO)

Base R105C321: `3121a9856cc402e2552c30812996a2c5d1b92ee2`, 169/169 workflows, CI push e PR 7/7, marcadores R105C319 e R105C320 PASS, Termux sincronizado, Oracle não alterada. CTM/Caderno V2.3 §§6.3, 7.1/7.2/7.5, matriz CP26-0272: não alterar aceite independente.

## Entrega e procedimento de duas fases

O guard M40600 instalado rejeita SQL novo sem revisão anterior por blob/SHA. Não remover esse controle. Este commit preparatório contém o renderizador offline dos bytes efetivos propostos, o manifesto fixo (SHA-256 e Git blob por artefato), a admissão de fonte **somente** para o par integral ausente no predecessor e o registro M42540 CANDIDATE_ONLY de ambos. O manifesto deve existir no predecessor sincronizado, ser idêntico no alvo e ter digest fixo no guard. O par futuro deve coincidir exatamente em path, SHA-256 e blob. Nenhuma autorização para aplicar SQL é concedida. Após aprovação integral da CI e sync deste commit, publicar apenas os dois arquivos .sql efetivos e conferir CI e inventário novamente. Não criar arquivos .sql diretamente no Termux nesta fase.

- `backend/scripts/frfinance_r105c322_manual_acl_artifacts.py` — renderiza os bytes do candidato forward e rollback com COMMIT, sem conexão DB ou execução. Os previews R105C319 ainda terminam em ROLLBACK.
- `docs/FR_FINANCE_R105C322_SOURCE_PAIR.json` — hashes exatos e classificação.
- Os candidatos limitam a operação às ACLs e políticas do definer manual já ensaiadas. Nenhum GRANT EXECUTE ao app, alteração de função, dados ou role, Pix, SaaS, novo serviço ou ambiente.
- Identidade e cinco hashes do R105C316; conjunto de 22 EXECUTE de leitura esperado pelo predecessor R105C297; ausência de direito ao helper legado; colunas exatas, grantor e grant option; RLS forçado; locks explícitos das seis relações alteradas; verificação antes e depois.
- A inversa exige o mesmo estado de chegada e compara integralmente os predicados canônicos: cria políticas de verificação de nome distinto dentro da mesma transação, compara as expressões analisadas em OIDs idênticos e remove essas políticas antes de remover as originais. Não apaga ou altera história contábil. Falha aborta a transação.
- CI reproduz os passos de comparação no PG18 descartável existente e testa alteração indevida de uma expressão de política com o mesmo nome. Marcador esperado: R105C322_CANONICAL_POLICY_DRIFT_DENIED=PASS. A prova de identidade/catálogo Oracle dos blocos operacionais não é substituída por esse teste; o conjunto exato de 22 EXECUTE é uma expectativa de corte, não uma nova observação do catálogo vivo.

A comparação de expressão não pressupõe que políticas legadas tenham sido removidas. As políticas permissiva incondicional exclusiva ao definer e restritiva de escopo são inseparáveis na mesma transação; nenhuma permissão de execução ao helper legado.

## Gates obrigatórios antes de autorizar aplicação

1. Comparar catálogo autoritativo inteiro e dependências do definer, roles, RLS, ACLs, expressões, funções e triggers; preservar consultas do piloto e revisar adversarialmente o perfil de escrita.
2. Atestar backup criptografado recente e restauração independente, janela e plano operacional, hashes exatos e reversão; autorização específica separada.
3. O candidato owner-only NÃO habilita API de baixas; a fronteira de execução independente e o perfil de atestação das leituras ainda precisam de revisão. M40840/M40930 permanecem NO-GO; real flags OFF.
4. Validação em aparelho, APK release e aceites legais/documentais e de provedor permanecem pendentes. Sem baixa real ou lançamento de ciclo nesta rodada.

Não executar o conteúdo do renderizador na VM. Este pacote registra apenas código e revisão de integridade; não é implantação.
