import os
from typing import Any
import asyncpg
CONTRACT_NAME="public.fr_v23_member_loan_simulation_inputs"
CONTRACT_SQL="SELECT cycle_id,start_date,end_date,monthly_interest_rate,max_installments FROM public.fr_v23_member_loan_simulation_inputs($1::text,$2::uuid,$3::uuid)"
def member_read_contracts_enabled(): return os.getenv("FRFINANCE_MEMBER_READ_CONTRACTS","0")=="1"
async def fetch_member_loan_inputs(conn: Any, token, tenant_id, cycle_id):
 if type(token) is not str or not 32 <= len(token) <= 512:
  raise RuntimeError("MEMBER_READ_TOKEN_INVALID")
 try: return await conn.fetchrow(CONTRACT_SQL,token,tenant_id,cycle_id)
 except asyncpg.UndefinedFunctionError as exc: raise RuntimeError("MEMBER_READ_CONTRACT_NOT_INSTALLED") from exc
 except asyncpg.InsufficientPrivilegeError as exc: raise PermissionError("MEMBER_READ_AUTHORIZATION_DENIED") from exc
