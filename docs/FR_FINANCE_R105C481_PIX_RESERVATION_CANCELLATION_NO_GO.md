# FR Finance R105C481 — Pix IN: reserva, validação anterior e cancelamento

Fonte anterior: `e0f5ef7d34da7f7350e5d63342378bb8dafda699` (R105C480, CI integral observada 176/176). PR #2 continua Draft. Este pacote é source-only, sem autorização de produção.

- `r105c397_incoming_pix.py`: valida o pagador e o pedido canônico antes de reservar. A revisão é repetida imediatamente antes do POST sintético. Uma entrada determinística inválida não consome a reserva.
- `mp_orders_workflow.py`: deriva novamente o comando econômico antes do journal; não aceita ID, referência ou chave idempotente inventados. Cancelamento após NEW conserva a reserva, tenta marcar incerteza e propaga CancelledError; não reenvia POST. Falha nessa marcação não libera a reserva; EXISTS sem checkout continua bloqueado.
- `mp_orders_reservation.py`: aplica a mesma verificação antes de abrir conexão SQL do journal de staging.
- `test_r105c397_incoming_pix.py`: quatro novos testes de entrada inválida, comando adulterado, cancelamento em trânsito e falha do marcador. Execução local isolada: 14 testes sintéticos PASS (teste HTTP completo reservado à CI); sem PSP real nem banco.

Critérios de aceite: nenhum POST/reserva para entrada inválida; apenas um POST para cancelamento/replay; nenhuma reutilização de chave adulterada; preservar fronteiras de tenant, saldo, conciliação e não contabilizar QR como pagamento. A atomicidade durável permanece responsabilidade do journal existente, não do mock. Não constitui prova de recuperação após encerramento abrupto do processo nem de integração real.

Pagamento manual permanece preservado e deve ser validado junto ao Pix antes de distribuição; não houve alteração do caminho manual, ledger, migração, matriz 330/2310 ou regras de produto. Sem concessão de licença institucional. R105C480 egress/Caddy continuam review-only; faltam evidências reais de custódia, configuração binária, elegibilidade e ciclo, operação financeira e aceite do operador. M40740 MockTransport-only, M40840 NO-GO; PIX_REAL, PAGAMENTOS_REAIS, ATIVACAO_REAL OFF; PRODUCTION BLOCKED. Não sincronizar antes de CI integral no SHA publicado.
