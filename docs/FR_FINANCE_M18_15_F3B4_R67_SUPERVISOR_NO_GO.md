# R67 — supervisor privado E6 (NO-GO)
Base 30d35926625760af6bdbfc9abe3b4f1065b32eee, R66 CI 161/161, run 47906612216.
CP26-0215, CP26-0265, CP26-0022, CP26-0076: sem aceite operacional.
Novo supervisor com desafio gerado no host, identidade age efêmera removida
antes da restauração, validação de custódia, único lock existente, três frames
em pipe privado com limite agregado histórico MAX_CIPHER (sem arquivo claro),
digest independente no limite pai/worker, PID1 e namespaces net/mnt/pid.
Reutiliza R5 baseline/preservation e overlay.namespace sem alterar blobs
históricos. Os dois marcadores históricos são internos; exige terceiro
marcador R67 e saída zero; resultado interno só após desmontagem, remoção
do workspace, preservação e ausência de PG no host. Não emite recibo R58.
Se qualquer montagem permanece, não remove a árvore. Falha sem retry.
CI: testes do protocolo interno e callbacks de preservação/cleanup; R63
PG18 e R66 age real continuam obrigatórios. Não equivale a ensaio na VM.
Pendentes: outer delivery com hashes de todos os blobs e SSH autenticado,
preflight de frescor e custódia nativa, recibo distinto e integração R59,
aprovação específica e evidência do operador. Nenhuma operação OCI/PG aqui.
PRODUCTION=BLOCKED; PIX_REAL=OFF; PAGAMENTOS_REAIS=OFF; ATIVACAO_REAL=OFF.

## Correção após prova operacional R68
Oferta verificada e três cifrados enviados; R67_WORKER_EXIT impede recibo.
O pai R67 descartava o motivo do worker em qualquer saída não zero.
Preservar apenas frame estrito de fase e código sanitizado, sem stderr/SQL.
Ausência de frame, frame inválido e saída zero com marcadores incorretos continuam
falhas. Sucesso exige exatamente os três marcadores originais e preservação.
Testes incluem subprocesso real -I -B -S, códigos de fase e falhas de framing.
Causa interna específica na VM ainda não atestada; nenhuma promoção ou retry.
