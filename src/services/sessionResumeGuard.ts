/** Revalidação da sessão após retomar app móvel/navegador.
 * Não emite credenciais, não guarda token e nunca concede autorização offline.
 */
import type {AuthenticatedUser,AuthSessionSnapshot} from './authService';

export interface ResumeAuthPort {
  captureSession(): AuthSessionSnapshot;
  checkCurrentUser(): Promise<AuthenticatedUser|null>;
  invalidateSessionIfCurrent(snapshot: AuthSessionSnapshot): boolean;
}
export interface ForegroundSessionGuard {
  revalidate(): Promise<void>;
  dispose(): void;
}
export function createForegroundSessionGuard(
  auth: ResumeAuthPort,
  onPending: (pending:boolean)=>void,
): ForegroundSessionGuard {
  let running: {snapshot: AuthSessionSnapshot; task: Promise<void>}|null = null;
  let disposed = false;
  const revalidate = ():Promise<void> => {
    if(disposed)return Promise.resolve();
    const snapshot = auth.captureSession();
    if(!snapshot.token)return Promise.resolve();
    if(running && running.snapshot.generation === snapshot.generation && running.snapshot.token === snapshot.token)
      return running.task;
    // Revalidar uma sessão nova mesmo que a consulta anterior ainda esteja pendente.
    // Só a tarefa mais recente pode retirar a barreira visual.
    onPending(true);
    const task=(async()=>{
      try{
        const confirmed = await auth.checkCurrentUser();
        if(!confirmed)auth.invalidateSessionIfCurrent(snapshot);
      }catch{
        auth.invalidateSessionIfCurrent(snapshot);
      }
    })();
    const completion=task.finally(()=>{
      if(running?.task!==completion)return;
      running=null;
      if(!disposed)onPending(false);
    });
    running={snapshot,task:completion};
    return completion;
  };
  return {revalidate,dispose:()=>{disposed=true;}};
}
