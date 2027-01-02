# FR Finance R105C485 — fronteira de socket e custódia Orders

Base `594d38122f12e8970b51febce79d11ab011d6fde`: 175/175 workflows PASS; gerais push 53236300890 e PR 53236306655 7/7 (inclui APK debug), Pix 53236300901 e 53236309067 PASS. Termux último retorno real R105C482 `9910730d3381fa6ff529db6ca18737d4e41663bf`; R105C483-B validou candidato Caddy com SHA-256 `42045e1fc90c8f95ae0ffc64899e7ed637d03686f34c6655835886e79323980f`, sem instalação. PR #2 Draft, issue #5 NO-GO.

## Código e evidência
- `r105c485_orders_custody_review.py`: atestador executável de socket fixo, exclusivamente na futura invocação staging do serviço dedicado, flags OFF e UID não-root. Lstat sem symlink, owner Caddy dinâmico, grupo do serviço, modos 0750/0660 e ausência de ACL adicional. Conexão AF_UNIX, SO_PEERCRED, cgroup exato reutilizado de R105C386 e rechecagem do inode; fecha o descritor sem escrever dados. Resultado redigido. Sem rota montada.
- Revisão separada de PreparedCredential em memória já custodiada: tenant oficial, conta, fingerprint independente, vínculo administrativo ativo com consentimento e proprietário verificado, exclusividade de registro M3100, comando econômico canônico e ambiente PRODUCAO do vínculo. Não carrega o segredo nem emite ProviderCredentials, não autoriza transmissão e não demonstra completude de registro/sessão. A revisão pode usar metadados PROD com flags reais OFF; nenhuma chamada PSP.
- 7 testes locais sintéticos PASS, incluindo escopo cruzado, vínculo revogado, fingerprint divergente, flags, peer incorreto, inode trocado, ACL/symlink, falha antes de connect e fechamento sem send. Integrados ao workflow existente R105C397. A prova kernel/host ainda é pendente: mocks são testes de código, não SO_PEERCRED operacional.

## Limite e próximo corte
Não substituir a prova da identidade pelo resultado desta revisão. A conexão de uma futura requisição deve repetir o peer check no próprio descritor antes de escrever, com custódia e autorização financeira separadas. O socket Orders não foi instalado. O candidato Caddy/gate R105C483 precisa de plano de backup/rollback, grupo exclusivo e autorização específica para modificar as unidades existentes/reiniciar Caddy; nenhuma autorização financeira decorre disso. Validar fronteira manual/Pix e os gates de licença, ciclo, adesão e reserva antes de disponibilizar ambos.

M4100/M4600/M5100/M5200/M6000, CP26-0007/0009/0069/0077, AT-11/28. 330/2310 intactos. Sem mudança SQL, Oracle, Termux, runtime, credencial real, PSP ou novo APK release. M40740/M40840 e flags OFF, produção BLOCKED.
