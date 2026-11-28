# FR Finance M42020 — correlação de identidade do processo OCI (NO-GO)

Base 22a45176bd53152d8b7a2e12586df0fc198d2de1; M42010 146/146, geral 7/7, M40600/M40941 confirmados pelo operador. Caderno Mestre e Contrato Técnico V2.3, 13.1/13.6 e CP26-0022/0076/0274; issue #5. Preservar os 330 IDs/2310 etapas.

O módulo oci_staging_process_evidence.py correlaciona duas observações normalizadas com referência separada do host, boot, release, intérprete e unidade M42010. Exige PID igual ao MainPID e ExecStart, start_ticks estável, UID/GID não privilegiados, grupos restritos, cgroup/cwd/argv, NoNewPrivs, capacidades efetiva/permitida/ambiente zero e exatamente um listener TCP do processo em 127.0.0.1:8000 com PID, inode e namespace consistentes. Detecta divergências e não executa comandos ou aprova implantação.

A referência deve vir de revisão independente, não de copiar a observação. Caminho Python/cgroup/argv conservadores serão validados na VM Ubuntu 24.04 ARM64. Não coletar ambiente nem segredos. O contrato não autentica o coletor, não prova integridade dos módulos carregados, não exclui mudança entre amostras, não cobre todos os sockets do host e não comprova isolamento de namespace. Valores forjados podem ser consistentes. Exigir custódia, propriedade e integridade dos arquivos, firewall, Vault/IAM, flags, TLS, PostgreSQL/RLS, backup/restore e evidência independente. Nenhum start/reload por este documento.

CP26-0022/0076/0274 -> módulo -> suíte existente test_m37323_m37330_oci_bootstrap_plan_ci.py -> SHA/run -> evidência da VM -> aceite humano. Sem delta SQL, API financeira, Android, infraestrutura ou permissões. M40840/M40930 e issue #5 preservados; PIX_REAL, PAGAMENTOS_REAIS, ATIVACAO_REAL e comunicações reais OFF; PRODUCTION=BLOCKED.
