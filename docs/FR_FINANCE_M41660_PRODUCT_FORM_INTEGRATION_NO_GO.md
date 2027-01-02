# M41660 — Integração Android/HTTP/PG18 de recebimento manual (NO-GO)

Base 78fd506d4971451595038ab547b9e6db1a71c8e3; branch autorizada, PR #2 Draft. CP26-0162/0168, RET-09/10/13, TEC-06/09/12. Matriz 330 IDs/2310 etapas preservada.

- API V2.3: Cache-Control no-store em respostas e falhas; erros de validação não refletem referências de evidência. Timeout/conexão incerta retorna 503 sem reenvio; JSON de leitura ausente/malformado não é sucesso. Nenhuma alteração de autorização.
- O teste PG18 canônico existente usa a mesma preparação TypeScript da interface Android, alimentada por workspace e opções HTTP reais no fixture, para registro e confirmação de recibo. Preserva testes anteriores de concorrência, repetição, escopo, contestação, compensação e ledger. Ponte subprocess exclusivamente CI, sem rede ou credenciais no payload. Testes de redaction, no-store e falha de transporte.
- Sem executor operacional novo, sem habilitar POST Android, sem migração original, sem mudança de regras do produto, sem acesso ao banco/VM, sem restart/reload. CI exata e APK ainda a verificar. Custódia SQL M40570/M40730, integração staging, contratos e provedor permanecem pendentes. Não promover a matriz.

PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; M40840=NO_GO; M40930=HTTP503; PRODUCTION=BLOCKED.
