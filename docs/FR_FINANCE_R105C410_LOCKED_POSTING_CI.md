# R105C410 — Ensaio de escrituração sob lock, somente CI

Base 6754e58e3235d0fdcf19931e8161e6351c131ed1, CP26-0007/0009/0069/0077; Caderno/Contrato V2.3 §§6.2, 7.2, 8.6. Sem alterar IDs nem aceite dos 330 requisitos.
- Revalidar reserva, saldo, retenção, evidência/recibo existentes, conta do tenant, GET e extrato; resolver contas canônicas SQL003, imputar parcelas pelos componentes bloqueados.
- Exercício PG18 descartável: usando fixture M5800, lock de obrigação com concorrente negado, falha intermediária e savepoint, ledger balanceado, evidência, recibo, baixa de contribuição, readback, unicidade e rollback integral.
- O ensaio usa a identidade privilegiada **somente do CI descartável**. Não é modelo de privilégios para runtime; worker existente permanece sem INSERT direto, atomic_post_once bloqueado. Nenhuma autorização financeira, nenhuma escrita operacional ou migração.
- Tarifa não zero é bloqueada na especificação de postagem porque SQL003 não designa uma conta de despesa PSP. Não presumir conta ou reclassificar tarifa. Imputação de parcela é ensaio de cálculo, não escrita de parcela no banco nesta rodada.
- Pendentes: autorização/conta de tarifa, atestação de extrato e GET real, mecanismo restrito, prova de transação idempotente com commit e RLS de menor privilégio, conciliação/reversões e aprovação operacional.
