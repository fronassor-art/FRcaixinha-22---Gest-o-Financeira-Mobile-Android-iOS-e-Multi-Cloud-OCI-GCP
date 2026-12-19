# FR Finance M42539 — núcleo compartilhado de aprovação administrativa (NO-GO)

Base fdfcd691250d274f63df8886fca5863de8c08d73, CP26-0255/0256, CP26-0061/0063, CTM 13.1 e requisito de aprovação independente para administrador. Issue #5 aberta.

A implementação M42240 que estava dentro do executor descartável passa a usar o módulo backend/app/m42539_master_approval_core.py. Preserva o formato canônico assinado, domínios Master/revisor, distinção de três identidades, contexto exato da solicitação, sessão, tenant, documento, revisão e desafio, senha Argon2id e posse de chave Ed25519. O núcleo verifica o contexto bloqueado fornecido pelo executor, não abre conexão e não aprova operação. O executor existente mantém o lock de identidades, verificação de propriedade das chaves, CAS, auditoria na mesma transação e rechecagem de expiração antes do commit. O orçamento persistente M42250 permanece separado e obrigatório nos wrappers que o utilizam.

Novos testes negativos de tipos estritos (inclusive bool), evidência truncada, digest ausente, mesma chave e verificador de senha não booleano, além de limite exato de expiração. Testes antigos de replay, concorrência, revogação, senha, isolamento e rollback continuam. Sem alteração SQL. CI M40700 deve executar M42240 e cadeia posterior no SHA exato.

Não confundir extração do núcleo com integração de MFA operacional: executor de persistência segue descartável, parâmetros de janela/Argon2id seguem experimentais, não há cadastro de autenticadores real nem confiança externa comprovada, nenhuma rota é aberta e não há alteração de M40840/M40930. Próximo: contrato de executor mínimo, revisão e implantação autorizada; não promover matriz 330/2310 nem liberar contas reais. PRODUCTION=BLOCKED.
