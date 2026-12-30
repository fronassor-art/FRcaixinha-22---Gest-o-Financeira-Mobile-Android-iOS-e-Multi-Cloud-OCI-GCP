# R105C366 — preflight de provisionamento fictício, source-only NO-GO

Predecessor dd69af19ab25244462334bcbe9c808131fa36be4. Operador confirmou
R105C364=READ_ONLY_INVENTORY_PASS e R105C365=OFFICIAL_BASELINE_PASS, 14
fingerprints, 24 EXECUTE, um tenant, zero colisões. Baseline local privada.
Não criar registros na Oracle; nenhuma alteração de runtime ou permissão.

A ferramenta verifica o bundle R105C365 (quatro JSONs e SHA256SUMS),
propriedade/permissões, links, tamanho, conjunto de arquivos, hashes,
manifesto e review recomputado. Não imprime identificadores, hashes ou
registros. Com um inventário recém-coletado, exige o mesmo draft, catálogo
EXECUTE, contagens, zero colisão e todos os fingerprints iguais. Sem
inventário recente, output explicitamente NOT_ATTESTED. A revisão offline
não autentica a procedência do arquivo, não reserva IDs, não prova
ausência de alterações concorrentes e não substitui backup/restauração.

Após CI integral e sincronização, validar somente arquivos existentes:

    python -B backend/scripts/frfinance_r105c366_provisioning_preflight.py       --baseline "$HOME/.local/share/fr-finance/dev-backups/R105C365_OFFICIAL_BASELINE"

O parâmetro --fresh-inventory exige captura autorizada imediatamente antes
de eventual provisionamento. Não é conexão nem autorização.

## Reaproveitamento de produto e bloqueios reais
- backend/app/routers/onboarding_v23.py expõe INVITE_ADMIN, REGISTER_ADMIN,
  ACCEPT_B, INVITE_MEMBER, REGISTER_MEMBER e checkout (contratação).
- backend/app/v23_onboarding_execution.py require_onboarding_executor retorna
  503 incondicionalmente. Não trocar por fixture nem liberar via ambiente.
- backend/tests/m41420_onboarding_http_ci.py e os módulos
  admin_license_onboarding_ci/cycle_identity_registration_ci são
  executores descartáveis, não autorização para Oracle.
- backend/app/aistudio_onboarding.py tem identidade local histórica Termux
  ou CI. Não adaptar guard nem usar caminho legado para Oracle.
- O cadastro e aceites precisam de provas e documentos específicos do
  tenant fictício; nenhum dado pessoal, credencial ou documento oficial reutilizado.
- Licença de teste sem pagamento: não há caminho aprovado. Não forjar
  aprovação de PSP, pagamento, licença ou comprovante. Checkout excluído
  do candidato até decisão do caminho de homologação separado.
- CYCLE e ADMIT não integram 24 EXECUTE autorizados. Requerem executor e
  candidato de privilégio mínimo, isolamento, contrato, rollback e decisão
  específica. Não abrir ACL nem usar superusuário como executor de produto.
- IDs do draft são propostas. Se os fluxos gerarem IDs distintos, vincular
  por recibos e leitura de escopo do tenant, não sobrescrever oficial.

Sequência candidata revisável: convite Admin / registro Admin / licença
fictícia aprovada sem pagamento / aceite B / ciclo / convite Membro /
registro Membro e consentimento / admissão. Ainda não há executor
transacional autoritativo nem autorização de criação. Testes de concorrência,
idempotência de escrita, recibos e rollback de provisionamento permanecem
pendentes; não são provados pela comparação offline. Próximo pacote deve
resolver a licença fictícia e o executor restrito no PG18 descartável, com
provas completas de escopo, rollback e nenhuma comunicação externa, antes
da revisão do corte. Matriz 330/2310 sem promoção.

PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
