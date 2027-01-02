# FR Finance M42040 — perímetro OCI e DNS/TLS (NO-GO)

Base 2160a4c9258cfe65d339d77ae384ef61470fd4ea; M42030 CI 146/146, geral 7/7 e M40600/M40941 confirmados pelo operador. Caderno Mestre e Contrato Técnico Mestre V2.3, 13.1/13.6, CP26-0022/0076/0264/0274; issue #5. Preservar 330 IDs e 2310 etapas.

## Correções
M28200 agora exige que todos os IPs DNS distintos e aceitos apresentem TLS válido para o hostname; não há sucesso parcial nem fallback após falha. Valida família, socket TCP, porta, formato, scope e flow IPv6; rejeita endereços não globais, especiais, IPv4 mapeado, 6to4, Teredo e prefixos NAT64 conhecidos antes da primeira conexão. Não realiza HTTP. A política conservadora pode bloquear arquiteturas de tradução legítimas até revisão. Não prova ausência de outras traduções definidas pela rede, identidade OCI ou autenticidade de DNS.

M37312-M37316 passa a sinalizar candidato de exposição PostgreSQL (5432/5433) inclusive por CIDR externo estreito, não apenas /0. RFC1918/ULA ficam fora deste indicador, sem presumir isolamento. Origem inválida ou tipo não revisado bloqueia a inspeção. Indicadores 80/443/22 preservam o escopo de internet integral anterior. NSG, Security List, host firewall, DNS, TLS e IP efetivo exigem correlação independente; nenhuma regra é alterada.

## Rastreabilidade
CP26-0022/0076/0264/0274 -> public_https_attestation.py e oci_existing_network_audit.py -> suítes M28200 e M37312-M37316 -> SHA/run -> prova independente VM/firewall/DNS/TLS -> aceite humano. Testes sintéticos positivos e negativos incluem múltiplos IPs, falha parcial, registros inconsistentes, endereços traduzidos, CIDRs externos restritos e privados. Sem execução real de rede, SQL, IAM, deploy ou reinício nesta entrega. Issue #5, M40840, M40930 e PRODUCTION=BLOCKED preservados. PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL/comunicações reais OFF.
