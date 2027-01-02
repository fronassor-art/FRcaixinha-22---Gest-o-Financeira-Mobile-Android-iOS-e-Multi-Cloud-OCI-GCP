# FR Finance M42540 — preparação de schema e APK release (NO-GO)

Base 03edd35e7929043f1a5a1843dab6d4f9de204a72, M42539 Termux confirmado; CM/CTM V2.3, CP26-0066 e 13.4, 15.2; issue #5. Não promover matriz 330/2310. O APK não migra o servidor.

## Inventário verificável

O novo planejador usa o catálogo M19200 e a árvore Git do SHA exato, registra SHA-256 de cada SQL, classifica sem autorizar aplicação, e produz digest determinístico do plano. Não lê banco, não gera SQL de execução, não altera arquivos e não gera release. No Termux exige M40800: diretório, ambiente nativo, branch/remoto, HEAD e árvore rastreada limpa. Saída sem credenciais. CI cobre inventário integral, hashes, identidade, classificações, adulteração, symlink e SHA inválido. Gatilhos existentes M40800 e CI geral estendidos.

## Ordem e condições

- Baseline 001–027 e histórico 031, 110, 111: reatestar, nunca reaplicar automaticamente. 110/111 registrados pelo operador, ainda sem nova inspeção nesta rodada.
- 18 candidatos local_migrations 028–030, 034–048: verificar catálogo/versão, dependências, RLS/ACL, histórico e aplicabilidade; presença de arquivo não significa pendência de aplicação.
- SQL112/113: consultar M40540 e M39068 somente após autorização de inspeção local. Se ambos presentes, não repetir; verificar proveniência e ACL. Se par ausente, revisar candidato conjunto em uma transação. Se parcial ou divergente, parar e reconciliar. M39067 histórico não é autorização; seu backup/listagem não demonstra restauração. SQL113 usa GUC e grants por coluna; M40570/M40870/M40900 demonstram risco. Não aplicar a versão insegura, nem revogação experimental. Resolver fronteira SQL/custódia e revisar a substituição primeiro.
- 65 fontes proibidas no Termux (CI/staging e migrations 028–030 de CI). 35 exigem revisão de equivalente local conforme catálogo; não copiar automaticamente.
- Antes de qualquer mudança: backup criptografado, restauração independente em ambiente expressamente autorizado, verificação de hash/catálogo, plano de impacto/rollback revisado, autorização específica, SQL aprovado e transação com validação antes de commit. Sem rollback destrutivo nem reinstalação de base; resultado ambíguo requer inspeção sem repetição.
- OCI: preservar banco autoritativo e preparar transição única, não aplicar SQL guardado para PGDATA Termux na VM; paridade e adaptação revisadas separadamente. APK debug não é release. M21700 exige URL HTTPS real homologada, identidade comercial aprovada, chave release dedicada, assinatura e testes físicos; M42100 vincula evidência ao SHA/artefato. Não criar chave ou publicar agora.

Este pacote é inventário e planejamento, não finalização do SQL ou da aplicação. O manifesto não comprova situação local, não substitui teste de restore e não libera gates. PIX_REAL=OFF, PAGAMENTOS_REAIS=OFF, ATIVACAO_REAL=OFF, PRODUCTION=BLOCKED. M40840/M40930 intactos.
