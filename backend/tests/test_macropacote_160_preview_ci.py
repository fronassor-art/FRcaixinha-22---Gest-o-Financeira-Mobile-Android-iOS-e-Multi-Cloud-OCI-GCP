"""Macropacote 160: annual previews stay on V2.3 read-only contract."""
import json
from fastapi.testclient import TestClient
from app.main import app
from app.dependencies import AuthenticatedSession,get_current_session
from app.routers.product_v23 import read_only_transaction
TA='123e4567-e89b-42d3-a456-426614174000'
TB='223e4567-e89b-42d3-a456-426614174001'
USER='323e4567-e89b-42d3-a456-426614174002'
CYCLE='423e4567-e89b-42d3-a456-426614174003'
MEMBER='623e4567-e89b-42d3-a456-426614174004'
class DB:
    def __init__(self,role,user,invalid=None): self.calls=[]; self.role,self.user,self.invalid=role,user,invalid
    async def fetchrow(self,sql,*params):
        self.calls.append((sql,params)); _,tenant=params[:2]; offset=params[-1]
        if 'fr_v23_cycle_directory' in sql:
            payload={'tenant_id':str(tenant),'user_id':self.user,'role':self.role,'offset':offset,'has_more':False,'items':[{'cycle_id':CYCLE}]}
        else:
            rows=[{'contribution_id':f'523e4567-e89b-42d3-a456-{i:012x}','membership_id':MEMBER,'competence':f'2027-{i:02d}','due_date':f'2027-{i:02d}-10','due_cents':15000,'paid_cents':0,'payment_status':'PENDENTE','pending_manual_cents':0} for i in range(1,13)]
            if self.invalid=='overpaid': rows[0].update(paid_cents=15001,payment_status='QUITADA')
            elif self.invalid=='bad_competence': rows[0]['competence']='not-a-date'
            elif self.invalid=='duplicate': rows[1]['contribution_id']=rows[0]['contribution_id']
            if self.role=='TENANT_ADMIN':
                summary={'cycle_id':CYCLE,'obligation_cents':180000,'paid_cents':0,'manual_pending_cents':0,'contested_receipts':0,'bank_reconciled':False,'manual_documented_cents':0,'member_capital_documented_cents':0}
                reserves={'documented_cents':0,'contested_cents':0,'reserved_cents':0,'unreserved_documented_cents':0,'reserve_deficit_cents':0,'bank_available_cents':0,'bank_reconciled':False,'payout_authorized':False}; member=None
            else:
                summary={'cycle_id':CYCLE,'membership_id':MEMBER,'obligation_cents':180000,'paid_cents':0,'manual_pending_cents':0,'contested_receipts':0,'bank_reconciled':False}; reserves=None; member=MEMBER
            payload={'tenant_id':str(tenant),'user_id':self.user,'role':self.role,'cycle_id':CYCLE,'membership_id':member,'offset':offset,'has_more':False,'items':rows,'summary':summary,'reserves':reserves}
        return {'payload':json.dumps(payload)}
def go(role,session_tenant,endpoint,invalid=None,token='x'*40):
    db=DB(role,USER,invalid); master=role=='MASTER'
    app.dependency_overrides[get_current_session]=lambda:AuthenticatedSession(USER,role,session_tenant,'ci@example.invalid','CI',master)
    app.dependency_overrides[read_only_transaction]=lambda:db
    try:
        with TestClient(app) as client:
            response=client.get(f'/api/v1/tenants/{TA}/contributions/annual-preview/{endpoint}?year=2027',headers={'Authorization':'Bearer '+token})
    finally: app.dependency_overrides.clear()
    return response,db
def test_authorized_member_and_admin_read_only_previews_use_v23():
    for role,endpoint in [('TENANT_MEMBER','me'),('TENANT_ADMIN','admin')]:
        response,db=go(role,TA,endpoint)
        assert response.status_code==200,response.text
        data=response.json(); assert data['remaining_due']=='1800.00' and data['profit_amount'] is None
        assert data['result_status']=='PREVIA_NAO_E_LIQUIDACAO' and len(db.calls)==2
        assert all(str(params[1])==TA and sql.startswith('SELECT public.fr_v23_') for sql,params in db.calls)
def test_forbidden_roles_and_cross_tenant_never_query_v23():
    for role,tenant,endpoint in [('MASTER',None,'me'),('MASTER',None,'admin'),('TENANT_ADMIN',TB,'admin'),('TENANT_MEMBER',TB,'me'),('TENANT_MEMBER',TA,'admin'),('TENANT_ADMIN',TA,'me')]:
        response,db=go(role,tenant,endpoint); assert response.status_code==403,(role,tenant,endpoint,response.text); assert not db.calls
def test_invalid_v23_workspace_fails_closed_without_legacy_sql():
    for invalid in ('overpaid','bad_competence','duplicate'):
        response,db=go('TENANT_MEMBER',TA,'me',invalid)
        assert response.status_code==503,(invalid,response.text)
        assert len(db.calls)==2 and all(sql.startswith('SELECT public.fr_v23_') for sql,_ in db.calls)
def test_missing_bearer_fails_closed():
    response,db=go('TENANT_MEMBER',TA,'me',token=''); assert response.status_code in (401,403); assert not db.calls
