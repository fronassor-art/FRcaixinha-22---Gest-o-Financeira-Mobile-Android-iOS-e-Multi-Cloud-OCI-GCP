import os
from typing import Any
import asyncpg
CONTRACT_NAME="public.fr_v23_member_loan_simulation_inputs"
CONTRACT_SQL="SELECT cycle_id,start_date,end_date,monthly_interest_rate,max_installments FROM public.fr_v23_member_loan_simulation_inputs($1::uuid,$2::uuid)"
def member_read_contracts_enabled(): return os.getenv("FRFINANCE_MEMBER_READ_CONTRACTS","0")=="1"
async def fetch_member_loan_inputs(conn: Any, tenant_id, cycle_id):
 try: return await conn.fetchrow(CONTRACT_SQL,tenant_id,cycle_id)
 except asyncpg.UndefinedFunctionError as exc: raise RuntimeError("MEMBER_READ_CONTRACT_NOT_INSTALLED") from exc
 except asyncpg.InsufficientPrivilegeError as exc: raise RuntimeError("MEMBER_READ_CONTRACT_NOT_AUTHORIZED") from exc
