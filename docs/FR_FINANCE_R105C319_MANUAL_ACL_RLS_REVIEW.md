# R105C319 — candidato de ACL/RLS para recebimento manual (revisão, NO-GO)

Predecessor: `d8df9c322dc21d212694095f8d956b75644b89e8`; R105C318 confirmou Termux source-only, com 169/169 workflows; push/PR principais 7/7, marcador R105C317_MANUAL_ONLY_NARROW_ACL_ROLLBACK=PASS. R105C316 examinou as 14 relações, cinco hashes e oito triggers no PG18 autoritativo, sem mutação. O contrato V2.3 §§6.3, 7.1, 7.2, 7.5, RET-11/12 e a matriz CP26-0272 continuam vigentes e sem aceite independente.

## Entrega

`backend/scripts/frfinance_r105c319_manual_acl_candidate.py` produz os dois textos SQL de revisão a partir de uma mesma fonte, com identidade e hashes do predecessor, inspeção de RLS forçado, ausência de DML direto do app, custódia do definer e verificação de perfil de colunas e políticas. Ambas as saídas encerram em **ROLLBACK**, sem opção de aplicar, sem conexão ao banco e sem GRANT EXECUTE ao app. Não são migrações registradas nem devem ser executadas na Oracle nesta rodada. Os arquivos SQL operacionais serão publicados separadamente após a revisão independente do catálogo completo e das expressões de políticas, e exigirão hash, plano de rollback e autorização.

```sh
python -B backend/scripts/frfinance_r105c319_manual_acl_candidate.py forward-review
python -B backend/scripts/frfinance_r105c319_manual_acl_candidate.py rollback-review
```

As 21 instruções de cada direção compreendem sete conjuntos de grants por coluna e 14 políticas específicas do definer (permissiva + restritiva). A restritiva impede ampliar esse papel por políticas legadas permissivas. O escopo das linhas é limitado a ciclo aberto manual/híbrido e relacionamentos entre obrigação, recibo, lançamento e conta contábil; a verificação de identidade e autorização continua nas funções SECURITY DEFINER atestadas, não em GUC ou no predicado por si só. A conta contábil manual não representa confirmação bancária. Nenhuma alteração de tabelas, funções, dados, roles, permissões do app, políticas existentes ou flags faz parte do candidato. O rollback só retira os grants/políticas novos, não apaga recibos nem partidas.

## Evidência CI

O ensaio R105C317 no M41320 passa a usar as mesmas instruções DDL com nome fixo do definer CI, no PG18 descartável já existente. Dentro de transação revertida, elimina os grants amplos e políticas exclusivas de escrita do definer da fixture nos alvos, preservando SELECT e bloqueios de identidade. Verifica o predicado restritivo por tentativa sob o definer de inserir conta de ciclo de tenant divergente, depois usa o app sintético com as três EXECUTE temporárias (não incluídas na saída Oracle) para negar DML direto e token/tenant/perfil inválidos, exercitar registro idempotente, confirmação, leitura, contestação e estorno. Aplica a inversa DDL, verifica ausência de privilégios/políticas novos e preservação dos três eventos, então reverte a transação e compara ACLs, políticas e valores anteriores. Marcador esperado: R105C319_MANUAL_ACL_RLS_INVERSE=PASS. O teste não executa o bloco de preflight Oracle, não usa login de produção e não homologa reconciliação de banco.

## Bloqueios restantes

- Revisão completa das ACL/roles/políticas e funções e de suas dependências; não presumir exatidão do catálogo a partir dos cinco hashes. O gerador verifica a forma das políticas novas, não atesta a expressão de políticas já instaladas; para o rollback operacional exigir comparação integral de catálogo / expressões e hashes exatos após o ensaio.
- Avaliar as condições do ciclo e do modo inclusive contestação/reversão depois de transições, concorrência/adversarial com sessão real descartável sob o perfil candidato; sem liberar execução genérica ao app.
- Preparar migrações efetivas transacionais e rollback, separadas do sync de fontes; preservar o conjunto exato de EXECUTE das leituras e modificar o runtime somente após comprovação de fronteira de escrita independente. Não contornar M40840/M40930. Autorização específica, backup restaurável e aceite jurídico/documental continuam indispensáveis.
- Não confundir CI, código sincronizado, artefato debug, runtime atestado e aplicação instalada. Pix real, pagamento e ativação real OFF; produção BLOCKED; nenhuma mudança nos 330 IDs/2310 etapas.

## R105C320 — correção após CI real

No SHA 9aa19ff05ef56a4b937456ef94c61cb949c3fc0b os dois workflows principais (52430789053 e 52430800362) chegaram ao registro válido e falharam com `permission denied for function rls_user_active_tenants`, na seleção com FOR UPDATE de contributions. Os 167 workflows restantes passaram. A política pública legada é permissiva e depende de helper de identidade legado cujo EXECUTE não é concedido ao definer V2.3. Não conceder esse EXECUTE, nem alterar a política pública legada. O par candidato usa permissiva incondicional exclusiva ao definer e restritiva com o predicado integral de escopo (OR permissivas, AND restritivas), tal como o padrão existente de SELECT/lock do definer. As duas políticas são criadas na mesma transação e retiradas pela inversa. O teste exige que o helper permaneça sem EXECUTE e que a tentativa de INSERT com tenant divergente produza erro especificamente de row-level security, não mero erro de ACL. O registro válido deve funcionar; confirmar, contestar, reverter e checar rollback continuam obrigatórios. Marcador adicional esperado: R105C320_LEGACY_HELPER_DENIED_AND_SCOPE_ENFORCED=PASS. Nenhuma alteração de autorização real.
