-- FR Finance R105C123
-- CANDIDATE_ONLY / DO_NOT_APPLY / OPERATIONAL_AUTHORIZATION_REQUIRED
-- Source-only contract for authenticated member loan simulation inputs.
-- It is SECURITY INVOKER: the caller's RLS, ACL and session identity remain
-- authoritative. This function is read-only.

CREATE OR REPLACE FUNCTION public.fr_v23_member_loan_simulation_inputs(
    p_tenant_id uuid,
    p_cycle_id uuid
)
RETURNS TABLE(
    cycle_id uuid,
    cycle_start_date date,
    cycle_end_date date,
    monthly_interest_rate numeric,
    max_installments integer
)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $function$
    SELECT c.id, c.start_date, c.end_date,
           p.monthly_interest_rate, p.max_installments
      FROM public.cycles AS c
      JOIN public.policies AS p
        ON p.tenant_id = c.tenant_id
       AND p.cycle_id = c.id
       AND p.status = 'ACTIVE'
     WHERE c.tenant_id = p_tenant_id
       AND c.id = p_cycle_id
       AND c.status = 'ABERTO'
     ORDER BY p.version DESC, p.id DESC
     LIMIT 1
$function$;

COMMENT ON FUNCTION public.fr_v23_member_loan_simulation_inputs(uuid,uuid)
IS 'R105C123 candidate-only read contract; do not apply without catalog, ACL, RLS and deployment authorization.';
