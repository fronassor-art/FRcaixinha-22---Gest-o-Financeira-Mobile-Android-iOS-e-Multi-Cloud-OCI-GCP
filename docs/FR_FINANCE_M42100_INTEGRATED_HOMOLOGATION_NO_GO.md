# M42100 — homologação integrada: catálogo e fronteira de evidências

Base fe89cfa0adb119c35322b99600b1794c3c79938f, M42060 CI 146/146, principal 7/7, run 46191948182, APK debug 4000050 assinado; operador M40600/M40941 PASS_SOURCE_ONLY_NO_GO. Runtime não atestado/recarregado; teste físico pendente. Issue #5 aberta. Contrato e Caderno V2.3 prevalecem; matriz CP26 preservada.

## Implementação
- Catálogo extrai AT-01–50 do Contrato V2.3 sem alterar a matriz histórica; vincula CP26-0281–0330 e seus 350 IDs de etapas existentes. Sete linhas de tabela originalmente quebradas são lidas com a continuação, sem corrigir o contrato. AT-05/13/35/44 exigem revisão explícita de aplicabilidade entre política por tenant e regra vigente 15%/85%; não executar mudança percentual por esse roteiro.
- Validador offline de candidatos exige SHA fonte/runtime declarado, hash APK, versão, certificado debug conhecido, hash do contrato, ambiente, dados fictícios e sete flags OFF. Rejeita campos extras, IDs repetidos, hashes vazios/reutilizados, resultado inventado, versões divergentes e AT PASS local. Referências hash não comprovam conteúdo, assinatura, identidade do revisor, ambiente ou execução; nenhum resultado promove aceite.
- CLI catálogo ou candidato via stdin limitado a 128 KiB; não aceita caminho de evidências, não escreve nem consulta serviços. Guardar evidências brutas somente em custódia autorizada, sem CPF, senhas, tokens, chaves, dados bancários ou screenshots pessoais no GitHub/chat.
- 9 verificações físicas complementares (atualização, teclado/logo/logout, segregação, tenants, biometria, foto, sessão, TLS, push desligado). São referências auxiliares, não novos IDs na matriz. Não executar teste que exija runtime, DB, alteração de conta ou provedor sem autorização específica.

## Execução source-only
`python -B backend/scripts/frfinance_m42100_homologation_readonly.py catalog` (após CI e sync) imprime o roteiro oficial e o hash contratual. Modo candidate requer os três parâmetros esperados de fonte/APK/versão obtidos de CI, e dados redigidos no stdin. Não inferir que SHA runtime é igual ao Git; só preencher quando a prova operacional existir. Formato definido em validate_candidate; PASS_REPORTED não é PASS operacional. Não criar um relatório falso para preencher lacunas. 

## Rastreabilidade
CP26-0281–0330 -> módulo, CLI, testes M42100, workflow M39100 -> SHA/run -> evidência E2E e aceite individual (pendentes). CP26-0076 -> 9 provas físicas auxiliares -> versão e assinatura CI -> aparelho/TLS/runtime (pendentes). 330/2310 inalterados. Sem banco, SQL, restart, deploy, mudança de flags ou produção. Nenhuma aceitação externa comprovada.
