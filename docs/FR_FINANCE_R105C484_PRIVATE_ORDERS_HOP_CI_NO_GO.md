# FR Finance R105C484 — composição do salto privado Orders (CI)

Base `9910730d3381fa6ff529db6ca18737d4e41663bf`, Termux R105C482 sincronizado e M40941 PASS SOURCE ONLY NO-GO. CI base 175/175, gerais 53231804819 e 53231809859 7/7, Pix 53231804713 e 53231811619 PASS. PR #2 Draft.

## Evidência operacional do operador R105C483-B
SSH com arquivo de confiança existente `/root/.ssh/frfinance_oci_known_hosts`; identidade VM e hashes de fontes PASS.
Config SHA-256 `9a41b8aaa184751e07eb043f7b0513e043f9e7eb01d3a7c5718ebe81513ffef6`, gate `fb8b95b40cb32872db631909ac09b568318b172c3172eb892c7f507cade79531`; identidade CONFIG_VERIFIED; candidato Orders `42045e1fc90c8f95ae0ffc64899e7ed637d03686f34c6655835886e79323980f`. Caddy validate do servidor privado isolado sem rede: exit 0. Config ativa inalterada; sem deploy, PSP, DML ou reinício. Não constitui prova do roteamento em funcionamento ou da custódia do socket Orders.

## Desenvolvimento
- `r105c484_private_orders_hop.py`: projeção exclusiva de pedido canônico revisado ao host interno fixo do candidato Caddy; corpo, referência, valor e idempotência preservados. Cabeçalhos explícitos; sem destino variável, redirect ou fallback. MockTransport exato, credencial sintética fixa, CI isolado e flags OFF; rejeita credencial comercial, outros ambientes, transporte real, cabeçalhos de resposta ambíguos. Reutiliza parser existente; não abre socket.
- `r105c397_incoming_pix.py`: modo privado opcional somente na composição CI, usando a reserva anterior ao POST, replay existente, GET identificado e plano de conciliação independente; nenhum router real instalado. M40740 e M40840 preservados.
- `test_r105c397_incoming_pix.py`: quatro cenários adicionais (checkout/replay/GET, timeout, escopo/credencial/transporte, redirect). 18 testes locais em memória PASS; teste HTTP completo e suites PG18/APK dependem da CI no SHA publicado. Não é teste com PSP ou Postgres autoritativo.

Rastreabilidade M4100/M4600/M5100/M5200/M6000, CP26-0007/0009/0069/0077, AT-11/28. Próxima etapa exigida: cliente Unix com identidade de peer/inode e custódia de credencial aprovada, atestação de autorização do PSP e concorrência com manual, integração durable e conciliação independente, licença/ciclo/adesão e plano de corte com backup/rollback e aceite. Não confundir validação binária e simulação com liberação. Manual preservado; entrega conjunta. Sem delta SQL, mudança Oracle, emissão de licença, ciclo, restart ou novo APK release. Produção BLOCKED, flags OFF.
