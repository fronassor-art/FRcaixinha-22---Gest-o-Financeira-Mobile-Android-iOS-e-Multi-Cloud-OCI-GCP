# R105C413 — Tarifa externa e parcela parcial, somente CI

Base 07ce5d4948eef91c8d8588eaedf6cc484147c42d. Caderno/Contrato V2.3 §§3.2-B, 6.2, 7.2, 8.6, 10.1; CP26-0007/0009/0069/0077. Sem novo aceite dos 330 requisitos.
- A especificação de postagem só resolve tarifa comprovada por extrato independente com vínculo sintético explícito: tenant, conta PSP, versão de termos, UUID de conta de despesa e digest de política. Recusa conta ausente, outro tenant, receita/capital, conta inexistente e vínculo divergente.
- No PG18 descartável, exercício de contribuição de 150,00 com 3,00 de tarifa sintética, 147,00 caixa líquido, 3,00 despesa e 150,00 capital. Testa também tarifa zero. Conta EXPENSE criada exclusivamente dentro da transação de teste e revertida.
- Parcela sintética de 150,00 recebe 100,00, com 20,00 juros e 80,00 principal; saldo de 50,00 e estado PARCIAL sem quitar empréstimo. Ensaio de ledger, recibo, evidência, histórico de pagamento e parcela no schema existente; rollback obrigatório. Fixture de empréstimo/reserva criada pelo administrador descartável; não é fluxo real de desembolso ou autorização do worker.
- Tarifa PSP externa não é cobrança da plataforma, não muda percentual 15/85 nem reduz capital bruto. Política comercial verdadeira, conta de despesa autoritativa, persistência do vínculo/digest, executor de menor privilégio e autorização operacional continuam pendentes.
- Sem mudança SQL, envio ao PSP, criação de conta real, implantação ou autorização financeira. M40840 permanece bloqueado.
