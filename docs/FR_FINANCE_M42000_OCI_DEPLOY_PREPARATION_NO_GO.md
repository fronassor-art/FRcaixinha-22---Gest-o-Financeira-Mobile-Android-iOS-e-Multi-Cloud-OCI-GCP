# FR Finance M42000 — OCI: preparação de implantação, etapa A (NO-GO)

Base 043a69cb91b7480431c95bb50b92b60160b625c0; M41920 146/146 workflows, CI geral 7/7 e Termux source-only confirmado pelo operador. PR #2 Draft. Caderno Mestre/Contrato Técnico V2.3 de 26/11/2026; seção 13.1, 13.4–13.6, CP26-0022 (CM-22), CP26-0076 (CTM-22); preservar 330 IDs/2310 etapas. Issue #5 aberta. Nenhum aceite independente promovido.

## Correções implementadas

- Reutiliza M37330 e os três templates existentes. Validação anterior por substrings aceitava diretivas adicionais, por exemplo nova seção Service com User=root ou ExecStartPre, ou outro site Caddy. Agora exige SHA-256 fixo dos bytes revisados e rejeita symlink nos diretórios intermediários. Alterações de template exigem revisão explícita do pin, não recalcular automaticamente. Não é proteção contra alteração conjunta de código e template, TOCTOU ou drop-ins instalados: assinatura/proveniência e inspeção do serviço efetivo continuam obrigatórias.
- Caddy passa de /api/* para matcher de /api/health exato e /api/v1/*, com 404 fora da superfície proposta. Diagnósticos /api/health/runtime, /api/health/checkpoint, /api/health/features/* e /api/health/ready não ficam no matcher público. Liveness não atesta banco, SHA ou disponibilidade financeira. Configuração ainda inerte; validar Caddy adapt/validate e testes HTTPS reais antes de qualquer exposição, inclusive caminhos normalizados e endpoints autenticados.
- A suíte já chamada pela CI geral test_m37323_m37330_oci_bootstrap_plan_ci.py recebe regressões adversariais, casos positivos e symlinks intermediários. Sem mudança em runtime app, SQL, IAM ou autorização. Resultado CI somente após execução no novo SHA.

## Ordem de evidência para o operador (não executar implantação por este documento)

| Fase | Evidência necessária | Decisão |
|---|---|---|
| Inventário | VM única RUNNING, shape/ARM64, imagem Ubuntu 24.04, volumes/custo, VCN/subnet e VNIC/NSG existentes, região São Paulo | Operador comprova; compra separada |
| Host | SSH restrito, atualizações, usuário não privilegiado, configuração efetiva systemd, sem drop-in não revisado, 8000/5432/5433 não expostos | Autorizar separadamente |
| Identidade | SHA de fonte e artefato, PID e identidade efetiva, credenciais e IAM mínimo, cofre e rotação; nenhum segredo em Git/log | Revisão independente |
| Banco | Plano de transição do banco original, PG18, paridade schema/hash, role/ACL/RLS, TLS verify-full quando remoto, backup e restauração comprovada, autorização específica de migração | Não criar banco/role paralelo por este pacote |
| Rede | DNS de subdomínio aprovado, TLS válido, firewall OCI e host, prova de que diagnóstico interno retorna 404 externamente, autenticação e rate limit | Nenhuma publicação agora |
| Continuidade | Backup diário cifrado, WAL até 15 min quando suportado, cópia externa isolada, retenção 35 dias, RPO <=1h/RTO <=8h; ensaio de restore e reconciliação; rollback do código/configuração sem reset destrutivo | Teste independente; custo autorizado |
| Mobile | APK debug de homologação e depois release assinado; URL staging HTTPS aprovada, sem HTTP/cleartext, testes físicos dos três papéis e falha fechada | M42100 após staging |
| Produção | Issue #5, M40840/M40930, gates técnicos e externos, AT-01–50, PSP, LGPD/jurídico, aprovação humana | BLOCKED |

Observer existente run 46177422580, job 141079174450: 28/11/2026 18:44:26Z, VM_FOUND=NO; não é inventário atual ilimitado nem autorização para provisionar. Nenhuma nova automação. Templates são propostas, não instruções de instalação. Não ativar Pix, pagamentos, usuários, push, e-mail, WhatsApp ou SMS. Banco original, serviços, flags e PR preservados. Próxima etapa após CI integral: source-only M40600/M40941, depois inventário OCI autorizado e decisão de implantação, sem confundir disponibilidade com homologação.
