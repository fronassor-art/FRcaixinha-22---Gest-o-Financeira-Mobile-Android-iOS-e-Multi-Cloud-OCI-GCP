/** Prazo total da revalidação: inclui resposta HTTP e leitura do corpo.
 * Não emite sessão, não repete a requisição e não confirma acesso offline.
 */
export const SESSION_VERIFICATION_TIMEOUT_MS = 10000;

export async function verifySessionWithinDeadline<T>(
  work: (signal: AbortSignal) => Promise<T>,
  timeoutMs = SESSION_VERIFICATION_TIMEOUT_MS,
): Promise<T> {
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs <= 0 || timeoutMs > SESSION_VERIFICATION_TIMEOUT_MS) {
    throw new Error('Prazo de verificação inválido.');
  }
  const controller = new AbortController();
  const started = performance.now();
  const wallStarted = Date.now();
  const expired = new Error('Verificação da sessão excedeu o prazo.');
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        reject(expired);
        controller.abort();
      }, timeoutMs);
    });
    const value = await Promise.race([deadline, work(controller.signal)]);
    // A suspensão do WebView pode atrasar o disparo do timer.
    if (performance.now() - started >= timeoutMs || Date.now() - wallStarted >= timeoutMs) {
      throw expired;
    }
    return value;
  } catch (error) {
    controller.abort();
    throw error;
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}
