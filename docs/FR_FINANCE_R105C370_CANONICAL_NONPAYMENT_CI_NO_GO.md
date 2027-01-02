# R105C370 — integração do rascunho canônico com revisão não paga (NO-GO)

Predecessor 7a5a35c0fbc125dd249a2054ac90bbd6bb720c7f sincronizado:
R105C369=SOURCE_SYNC_PASS. Nenhuma conexão com Oracle.

R105C368 provou atomicidade e disputa no modelo sintético reduzido. Este
pacote conecta uma autorização de revisão temporária ao tenant em rascunho
criado pela API original na suíte M41410/M42800 do PG18 descartável, depois
do cadastro e aceite A e antes do checkout sintético preexistente.
Usa os UUIDs efetivamente retornados pela API (não força os do draft).
Consulta o convite consumido, binding, administrador, vínculo ativo,
documento, aceite, revisor e tenant protegido, ausência de outra
associação e de preparação/pagamento/entitlement. Não cria credenciais
adicionais, não envia comunicações, não cria pagamento/entitlement
comercial concorrente. A etapa é executada para os dois casos existentes
(mensal e anual), sem alterar os testes de checkout que já existiam.

O grant é apenas em tabela temporária, em transação revertida, SECURITY
INVOKER e sem EXECUTE pela aplicação. Recusa escopo cruzado, pedido
divergente, falta de permit, expiração/revogação; replay idêntico retorna
o mesmo estado. Compara 14 hashes de outro tenant sintético e perfil de
EXECUTE antes/depois, além de contagens SaaS/PIX/ciclo/contribuição/ledger
do rascunho. Verifica que a licença comercial real e a atualização para
ATIVO continuam explicitamente negadas apesar da autorização de revisão.
Rollback dos objetos temporários antes do checkout existente.

Limites: não é licença operacional, nem concede capacidade de ciclo ou
admissão. O tenant permanece RASCUNHO_INATIVO, a função fr_v23_license
não é modificada e a contratação real segue 503. O registro temporário
não é trilha persistente nem autorização. Não se pretende tratar
pagamento fictício como pagamento comercial. A concorrência de registro
é a suíte canônica anterior; a concorrência do grant foi demonstrada no
R105C368 reduzido, não nesta sessão temporária única. O caminho futuro
precisa de decisão explícita sobre autorização dedicada de homologação
no produto, segregada do pagamento, e revisão de todos os consumidores
de licença, gates de ativação/ciclo/admissão, privilégios, identidade,
backup e rollback. Nenhum requisito da matriz 330/2310 promovido.

Nenhum SQL de migração adicionado, nenhuma alteração de runtime, flags
PIX_REAL/PAGAMENTOS_REAIS/ATIVACAO_REAL OFF e PRODUCTION=BLOCKED.
