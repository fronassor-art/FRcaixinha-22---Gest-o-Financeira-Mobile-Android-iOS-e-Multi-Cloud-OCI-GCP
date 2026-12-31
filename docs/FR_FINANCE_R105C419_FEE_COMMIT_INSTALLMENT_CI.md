# R105C419 — tarifa conciliada e parcela integral (CI-only)

Base caa5aa229444406598edc3f5d74acaaeb34c3464. CP26-0007/0009/0069/0077; Caderno/Contrato V2.3 §§6.2, 7.2, 8.6. Não promove aceites da matriz.

- R105C415/417 mantêm ensaio de contribuição integral sem tarifa e acrescentam caso isolado de tarifa sintética de R$3 sobre R$150: caixa R$147, despesa R$3, capital R$150. Ticket privado contém conta de despesa explícita e digest sintético; função revisa tipo, tenant, código, UUID e digest. Testa divergência de política, concorrência, rollback, replay e leitura independente após revogar escritor. Compara linhas reais contra plano; comprovante CI expõe bruto/tarifa/líquido e rejeita divergência.
- R105C410/413 passa a exercitar parcela de R$150 tanto com R$100 parcial (R$20 juros/R$80 principal) como integral (R$20/R$130). No segundo cenário, outra parcela permanece pendente e empréstimo não é dado como quitado; o ensaio usa admin descartável e rollback obrigatório, não amplia a permissão do worker.
- DDL inline apenas em testes descartáveis; conta EXPENSE e política são sintéticas, não autorizam tarifa, alteração de plano de contas ou desembolso em produção. Continua pendente executor restrito de parcelas, política comercial real e autenticação independente do PSP. Nenhuma migração, acesso ao banco oficial, chamadas PSP, implantação ou APK release. M40840 NO-GO preservado.
