# R105C415 — Experimento transacional restrito, somente PG18 CI

Base d5de837604dcc786fb1842dbde7c3ed9da0e516a; CP26-0007/0009/0069/0077; Caderno/Contrato V2.3 §§6.2, 7.2, 8.6. Nenhum aceite dos 330 requisitos.
- Reusa M038/M5100 para reservar e obter checkout sintético. O plano M6000/R105C410 valida as três fontes sintéticas; o ACK compara todos os identificadores, hash do extrato, referência e centavos.
- Último teste da cadeia descartável: função experimental SECURITY DEFINER com escopo fixo de tenant sintético, ticket de uso único ligado a operação, locks, revalidação de reserva/obrigação, ausência de retenções, ledger em partidas dobradas, evidência, recibo e baixa. Readback antes do ACK; rollback restaura ticket e efeitos.
- Concorrência e resposta perdida: uma postagem e replay do mesmo recibo após commit, nenhuma nova linha. Testa rejeição de token/tenant/identidade e revoga EXECUTE ao final. O worker existente continua sem INSERT direto ou leitura de ticket. Não cria role. Linhas sintéticas comprometidas apenas no banco descartável criado pelo CI.
- DDL inline exclusivamente no teste, não é migração candidata nem artefato de implantação. Função de prova limitada a contribuição integral, sem tarifa, com proprietário postgres do CI e fonte PSP simulada; não prova owner mínimo de produção, outbox, reversão, tarifa/parcelas transacionais no executor nem prova autenticada real.
- M40840, atomic_post_once de runtime e flags reais permanecem bloqueados. Sem alteração no banco autoritativo, IAM, firewall, rede PSP, release ou reinício.
