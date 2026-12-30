# R105C360 — preparação offline de caixinha fictícia (NO-GO)

Predecessor: `206cb2f19cda7215a21ff262d337182782bcd7ef`.
Evidência do operador: R105C356-C.3, R105C357 e R105C358. Uma única caixinha
existente, explicitamente declarada oficial; zero contribuições preliminarmente
elegíveis; 24 EXECUTE, 14 políticas e 40 ACL de coluna aprovados no catálogo;
perfil SUCCESSOR; autorização financeira ausente. Não repetir o corte.

## Limite de autorização
Source-only. Não há cliente PostgreSQL, conexão de rede, DML, instalação de
permit, chamada à API, geração de credenciais, migração, deploy ou reinício
neste preparador. O comando inventory-sql emite texto SELECT/ROLLBACK, sem
executá-lo. O JSON de review não é uma autorização nem evidência assinada.
Nenhum registro deve ser criado antes de aprovação específica.

## Proposta a revisar
Na mesma infraestrutura e no único banco autoritativo, em futuro passo
separado, usar tenant novo com identidades sintéticas distintas de Admin e
Membro, nunca copiar dados, contratos, credenciais ou saldos da caixinha oficial.
A etiqueta visual deve ser HOMOLOGAÇÃO FICTÍCIA — SEM DINHEIRO REAL.
UUIDs v4 propostos são apenas identificadores de reserva no plano, não
registros; não forçar IDs em APIs que os geram. O procedimento de provisionamento
ainda precisa ser desenvolvido/revisado, inclusive cadastro e vínculo, licença,
documentos próprios e aceite, ciclo, admissão, cotas e contribuições.
O ID efetivo de ciclo/contribuição deve ser resolvido pelo fluxo autorizado
e conferido contra o tenant fictício. Nenhum ID oficial pode ser usado.

Calendário sintético: primeiro e último vencimentos em 10/jan e 10/dez do
ano escolhido (2027 a 2099), encerramento 20/dez. Uma cota de R$150,
15%/85%, 90 dias/três competências, modo MANUAL; proposta de recibo fictício
R$1,00 em DINHEIRO (sem transferência real). Compatibilidade do valor e das
datas precisa ser verificada contra o caminho de produto antes do teste.
Não altera datas ou percentuais da caixinha oficial.

## Procedimento local, depois de CI integral e sincronização autorizada
Em Termux nativo, com arquivo privado fora do Git e umask 077, o operador
informa o UUID oficial **confirmado** e não envia UUIDs, arquivos de inventário,
senhas ou hashes privados ao chat. Não executar agora.

    umask 077
    python -B backend/scripts/frfinance_r105c360_fixture_plan.py new --official "$OFFICIAL_UUID" --year 2027 > draft.json
    python -B backend/scripts/frfinance_r105c360_fixture_plan.py inventory-sql --draft draft.json > inventory.sql

Somente após autorização específica, executar o texto inventário via psql
-X -w -qAt com ON_ERROR_STOP, sessão Unix local da VM atestada, banco/role/porta
e PG18 esperados. Não é uma migração. Guard de identidade, transação
REPEATABLE READ READ ONLY, timeouts, rollback e hashes de linhas ordenados
com agregação por tabela. A consulta não retorna registros brutos. Se a
estrutura da Oracle divergir, falhar e revisar o SQL; nunca contornar.

    python -B backend/scripts/frfinance_r105c360_fixture_plan.py review --draft draft.json --inventory inventory.json > review.json

Exige 1 tenant, identificação oficial única, ausência do fictício, zero
colisões nos IDs consultados, 24 EXECUTE exatos, snapshot atrelado ao SHA256
do draft e fingerprints completas do escopo listado. Revisão offline não
prova procedência/autenticidade do JSON, não impede corrida após a coleta,
não reserva UUIDs no banco e não é autorização de escrita.
Comparação opcional de dois mapas official_fingerprints (mesmo escopo e
mesma serialização PG) por compare-official --before before.json --after after.json.
Os hashes cobrem 14 tabelas de núcleo e identidades vinculadas; não provam
integridade de todo o banco, nem abrangem todas as tabelas de contratos,
sessões, licenças, reservas ou configurações. Qualquer alteração detectada
bloqueia o avanço; revisão deve distinguir mudança legítima concorrente de
efeito do teste, sem restaurar/sobrescrever dados oficiais.

## Portões da próxima fase (nenhum autorizado por este commit)
1. Ensaiar SQL de inventário em PG18 descartável, verificar schema real
   somente sob autorização e aprovar plano local + backup restaurável e
   conjunto de dados protegido completo por dependências.
2. Elaborar candidato de provisionamento específico, revisar constraints,
   RLS, licença, contratos, idempotência, ausência de comunicações e
   separação de identidades. fr_v23_cycle/admit e demais funções de
   provisionamento não estão no EXECUTE de 24. R105C357 confirmou 503 para
   criação de ciclo. Não abrir ACL, usar superusuário para DML, reutilizar
   seed aposentado ou remover guard de frcaixinha_ci.
3. Autorização explícita separada de eventual criação de fixture.
   Precondições na mesma operação, transação de escopo restrito, recusa de
   reutilização, concorrência e rollback; se impossível via caminho revisado,
   continuar BLOCKED. Nenhuma ação na oficial.
4. Verificar isolamento em ambos os sentidos com tenants reais distintos,
   negação de leitor anônimo/revogado e escopo de membro/admin.
5. Só com nova autorização, permit temporário exclusivamente para tenant
   fictício; testar registro, confirmação, contestação, reversão, replay,
   concorrência, lançamentos balanceados e rejeição cruzada. Revogar permit;
   preservar trilha de teste (não apagar ledger); verificar fingerprints,
   saldo, sessões e demais escopos protegidos. Sem PIX, PSP ou dinheiro real.

Matriz 330/2310: nenhum requisito promovido a aceite por este pacote.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.
