# M42851 — compatibilidade baseada no catálogo autoritativo M42850

Evidência do operador em 02/12/2026, HEAD 34b40bf8a6c8ccdf2df9049f8e72224cea1c01ef. Consulta M42850 READ ONLY, rollback, sem linhas de aplicação, escritas, ACL ou serviços. PostgreSQL 18.6 (180006), 27/27 relações verificadas presentes; 26 RLS FORCE, credentials sem RLS com acesso a password_hash apenas pelo verificador entre três logins técnicos. SQL112/113 estrutura presente, não proveniência. V2.3 0 tabelas/0 funções. Owner superuser/BYPASSRLS; os três logins técnicos não têm essas capacidades.

## Alterações de código
A revisão offline M42851 deriva a minuta M42820 exata, preserva hash histórico e hard stop. Reutiliza cycles_id_tenant_uq (já existente e referenciada por contributions_cycle_tenant_fk) em vez de duplicar índice. Ordena novas chaves de competência antes da retirada das antigas; ordena índice parcial de preparação inicial antes de remover a unicidade antiga; confirma o nome de constraint observado. Preserva annual_price e checks existentes. Nenhuma migração executável ou concessão de privilégios. Teste no arquivo já executado na CI original, sem novo ambiente.

## Bloqueios para uma instalação real
- A leitura de catálogo não comprovou inexistência de dados ou colisões. Contagens de compatibilidade em relações de negócio exigem autorização separada; nunca compartilhar identificadores, valores ou registros.
- Owner é superuser. Não instalar SECURITY DEFINER do candidato sob essa autoridade por simples cópia. Rever ownership, grants e RLS FORCE, funções internas, custódia independente, sem novos papéis sem decisão.
- O candidato conserva licença exclusivamente sintética (live_mode=false, ações CI_UPGRADE_*). Não promover pagamentos de teste a prova comercial; resolver a fronteira de evidência antes de liberar.
- Escritores legados de abertura anual e cota mínima, competências, ledger e preparação SaaS precisam de cutover ou compatibilidade antes de retirar restrições. Preservar uq_tenant_account e ledger_business_reference_uq; colisão de código de conta abreviado deve falhar, nunca reutilizar conta alheia.
- M42850 tentativa anterior de publicação da revogação não concluída; não considerar executor instalado. As 25 operações de onboarding continuam sujeitas à fronteira negada.
- Exigir revisão de dados, backup comprovadamente restaurável, rollback, SQL local revisado com hash, autorização específica e aceite independente. Sem produção.

Rastreabilidade: CM/CTM V2.3, CP26-0062/0068/0099 (histórico, adendo prospectivo)/0151/0162, issue #5. Nenhuma mudança de regra financeira ou contrato aceito. Flags reais OFF.


## Retificação de escopo M42862 — 02/12/2026

Por decisão expressa do proprietário, os dois documentos mestres V2.3 (adendo M42862) esclarecem que o aceite por terceiro **não é condição de continuidade da engenharia interna**. A expressão “aceite independente” acima continua válida no âmbito da homologação de produção e das operações sensíveis onde aplicável, e não impede a migração aditiva de desenvolvimento M42860 de hash 87b1b3ae0d19d6391933cfaa03ee81d2f15f44ee28894def82ca20a2bc61bee6, especificamente autorizada pelo proprietário. Permanecem revisão técnica, backup restaurável, plano de rollback, validação de identidade, compatibilidade, execução transacional, pós-validação, ausência de funções/grants de runtime e flags reais OFF. A minuta integral M42820 permanece não executável. Não registrar aceite independente como PASS, nem liberar produção. O histórico acima não foi apagado.
