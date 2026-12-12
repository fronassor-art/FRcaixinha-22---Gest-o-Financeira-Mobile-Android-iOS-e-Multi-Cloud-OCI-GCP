# R105B51 — corpo executável e montagem privada verificável

Frente 18 da matriz M39100; issue #5 aberta. Nenhum requisito ou etapa promovido.
R105B50: proposta de confiança confirmada pelo operador; confiança ativa anterior preservada. Sem autorização de abertura.
O template contém o corpo integral do candidato, mas não a configuração privada nem os 25 componentes históricos vinculados a ela. Sem configuração, falha antes de carregar qualquer executor.
A montagem exige hashes exatos do template e do candidato anterior, recompõe byte a byte e permite alterar exclusivamente SOURCE_HEAD, após verificação independente da CI e SHA pelo operador. Nenhuma aprovação é gerada. Não há escrita em arquivos, SSH, OCI ou banco no montador.
A CI específica usa exclusivamente dados sintéticos. Ela não atesta os 25 componentes privados, o runtime ou a recuperação real. Os componentes privados continuam sujeitos a verificação local exata e testes da montagem concreta.
A revinculação da confiança deverá apontar para o SHA da montagem final, sem sobrescrever a versão anterior, e só depois de CI integral, sincronização e validação da composição.
PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF; PRODUCTION=BLOCKED. Nenhuma alteração SQL, rede, APK ou serviço.
