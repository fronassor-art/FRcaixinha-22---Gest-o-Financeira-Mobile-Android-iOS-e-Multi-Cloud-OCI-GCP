"""Exact SQL calls of the original V2.3 router (not a database grant)."""
from types import MappingProxyType

# Statements are server-owned, not request-provided SQL. Keep the literal
# allowlist independent of router code; CI compares both directions.
PRODUCT_SQL = MappingProxyType({
    "SELECT public.fr_v23_preview($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) AS policy_hash": 13,
    "SELECT * FROM public.fr_v23_read_policy($1,$2,$3)": 3,
    "SELECT public.fr_v23_accept_policy($1,$2,$3,$4,$5,$6) AS consent_id": 6,
    "SELECT public.fr_v23_cycle($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14) AS cycle_id": 14,
    "SELECT public.fr_v23_admit($1,$2,$3,$4,$5,$6) AS obligations": 6,
    "SELECT public.fr_v23_record($1,$2,$3,$4,$5,$6,$7,$8,$9) AS receipt_id": 9,
    "SELECT public.fr_v23_review($1,$2,$3,$4,$5,$6,$7) AS state": 7,
    "SELECT * FROM public.fr_v23_receipt($1,$2,$3)": 3,
    "SELECT * FROM public.fr_v23_cycle_summary($1,$2,$3)": 3,
    "SELECT * FROM public.fr_v23_member_summary($1,$2,$3)": 3,
    "SELECT public.fr_v23_contribution_position($1,$2,$3,$4,$5)::text AS payload": 5,
    "SELECT public.fr_v23_capital_days_scenario($1,$2,$3,$4,$5)::text AS payload": 5,
    "SELECT public.fr_v23_exit_request($1,$2,$3,$4,$5,$6) AS request_id": 6,
    "SELECT public.fr_v23_reconciliation_position($1,$2,$3,$4)::text AS payload": 4,
    "SELECT public.fr_v23_exit_position($1,$2,$3,$4)::text AS payload": 4,
    "SELECT public.fr_v23_closing_basis($1,$2,$3,$4)::text AS payload": 4,
    "SELECT public.fr_v23_expense_event($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) AS event_id": 10,
    "SELECT public.fr_v23_expense_summary($1,$2,$3)::text AS payload": 3,
    "SELECT * FROM public.fr_v23_reserves($1,$2,$3)": 3,
    "SELECT public.fr_v23_dashboard($1,$2)::text AS payload": 2,
    "SELECT public.fr_v23_quota_directory($1,$2)::text AS payload": 2,
    "SELECT public.fr_v23_own_contracts($1,$2)::text AS payload": 2,
    "SELECT public.fr_v23_reserve_event($1,$2,$3,$4,$5,$6,$7,$8) AS event_id": 8,
    "SELECT public.fr_v23_cycle_directory($1,$2,$3)::text AS payload": 3,
    "SELECT public.fr_v23_workspace($1,$2,$3,$4)::text AS payload": 4,
    "SELECT public.fr_v23_form_options($1,$2,NULL::uuid,'DOCUMENT',$3)::text AS payload": 3,
    "SELECT public.fr_v23_form_options($1,$2,$3,$4,$5)::text AS payload": 5,
    "SELECT public.fr_v23_invite($1,$2,$3,$4,$5,$6,$7) AS invitation_id": 7,
    "SELECT public.fr_v23_revoke_invite($1,$2,$3,$4) AS state": 4,
})
