/**
 * FR Finance — Serviço Central de API Financeira
 * Integra o frontend diretamente aos endpoints oficiais FastAPI + PostgreSQL.
 *
 * REGRA INVIOLÁVEL:
 * Se o backend FastAPI/PostgreSQL não estiver disponível (HTTP 503 / Network Error),
 * a operação financeira DEVE falhar de forma explícita e auditável.
 * É expressamente PROIBIDO gravar silenciosamente operações financeiras em localStorage!
 */

import { authService, getApiBaseUrl, AuthSessionSnapshot } from './authService';
import {parseMasterExclusiveCashbox,parseTenantAdminExclusiveCashbox,
 type MasterExclusiveCashbox,type TenantAdminExclusiveCashbox} from './exclusiveCashboxBoundary';
import {parseExclusiveCashboxHistory,type ExclusiveCashboxHistory} from './exclusiveCashboxHistoryBoundary';
import {parseProviderPixCheckout, ProviderPixCheckout, parseFinancialReceipt, FinancialReceipt} from './pixAutomationBoundary';
import { parseMasterTenantRegistry, registryQuery, MasterRegistryPage, RegistryStatus } from './masterRegistry';
import { parseMasterAdminRegistry, adminRegistryQuery, MasterAdminRegistryPage } from './masterAdminRegistry';
import {parseMasterSaasPortfolio, MasterSaasPortfolio, SaasStatusFilter} from './masterSaasPortfolio';
import {
  MasterOnboardingCapabilities, MasterOnboardingPreflight,
  parseOnboardingCapabilities, parseOnboardingPreflight,
} from './masterOnboarding';
import {
  WorkflowContract, WorkflowPreview, WorkflowPreviewRequest,
  parseWorkflowContract, parseWorkflowPreview, validateWorkflowPreviewRequest,
} from './masterWorkflow';
import {MasterPermissionMatrix, parseMasterPermissionMatrix} from './masterPermissionMatrix';
import {
  TenantDashboard, TenantMembersPage, assertTenantReadScope,
  parseTenantDashboard, parseTenantMembers,
} from './tenantReadBoundary';
import {DisplayLoan, parseTenantLoans} from './loanReadBoundary';
import {LoanSimulation, parseLoanSimulation, validateSimulationRequest} from './loanSimulationBoundary';
import {DisplayContribution, normalizeContributions, V23DisplayContribution, normalizeV23Contributions} from './contributionsData';
import {CycleContributionPolicy,parseCycleContributionPolicy,CyclePriceChangeResult,parseCyclePriceChange} from './cyclePriceBoundary';
import {LegacyContributionReview,parseLegacyContributionReview} from './legacyContributionReviewBoundary';
import {CycleOpeningPreview,parseCycleOpeningPreview,CycleOpeningReceipt,parseCycleOpeningReceipt} from './cycleOpeningBoundary';
import {MemberAnnualPreview, parseMemberAnnualPreview} from './memberAnnualPreview';
import {MemberCycleRiskPreview,parseMemberCycleRiskPreview} from './memberCycleRiskBoundary';
import {MemberObligationsPreview,parseMemberObligations} from './memberObligationsBoundary';
import {FinancialIntegrityPreview,parseFinancialIntegrityPreview} from './financialIntegrityBoundary';
import {
  LifecycleQueue, LifecycleItem, LifecycleCapabilities, LifecycleClosingGates,
  parseLifecycleQueue, parseLifecycleItem, parseLifecycleCapabilities,
  parseLifecycleClosingGates,
} from './memberLifecycleBoundary';
import {
  ReviewCapabilities, ReviewEvent, ReviewTimeline, ReviewKind,
  parseReviewCapabilities, parseReviewEvent, parseReviewTimeline,
} from './memberReviewBoundary';
import {LedgerIntegrityPreview, parseLedgerIntegrityPreview} from './ledgerIntegrityPreview';
import {LedgerAccountJournalPage, parseLedgerAccountJournalPage} from './ledgerAccountJournalBoundary';
import {LedgerAccountDirectory,parseLedgerAccountDirectory} from './ledgerAccountDirectoryBoundary';
import {LedgerKeysetPage,parseLedgerKeysetPage} from './ledgerKeysetBoundary';
import {DisplayLedgerAccount,DisplayLedgerTransaction,parseLedgerAccounts,parseLedgerTransactions} from './ledgerDetailBoundary';
import {ApiResponseIntegrityError, parseApiErrorEnvelope} from './apiResponsePolicy';
import {LaunchReadiness, parseLaunchReadiness} from './launchReadiness';
import {
  ContractCatalog, ContractDigestPreview, CanonicalContractBody, InvitationPreparerRole,
  targetForPreparer, validateReviewInput,
  parseContractCatalog, parseContractDigestPreview, parseCanonicalContractBody,
} from './invitationContractReview';

export class FinancialBackendUnavailableError extends Error {
  public code: string;
  public detail?: string;

  constructor(message: string, code: string = 'FASTAPI_BACKEND_UNAVAILABLE', detail?: string) {
    super(message);
    this.name = 'FinancialBackendUnavailableError';
    this.code = code;
    this.detail = detail;
  }
}

/** Status explícito do HTTP, sem transformar erros em permissões.
 * Mensagens provêm do parser que elimina conteúdo suspeito.
 */
export class FinancialApiHttpError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = 'FinancialApiHttpError';
  }
}

export class SessionBoundaryError extends Error {
  constructor(
    message: string,
    public readonly code: 'SESSION_REQUIRED' | 'SESSION_CHANGED_DURING_REQUEST'
  ) {
    super(message);
    this.name = 'SessionBoundaryError';
  }
}

function assertSessionNotChanged(snapshot: AuthSessionSnapshot): void {
  if (!authService.isSessionSnapshotCurrent(snapshot)) {
    throw new SessionBoundaryError(
      'O acesso mudou durante a consulta. Descarte o resultado anterior.',
      'SESSION_CHANGED_DURING_REQUEST'
    );
  }
}

class FinancialApiService {
  private async request<T>(path: string, options: RequestInit = {}): Promise<T> {
    const baseUrl = getApiBaseUrl();
    const url = `${baseUrl}${path}`;
    const snapshot = authService.captureSession();
    if (!snapshot.token) {
      throw new SessionBoundaryError(
        'Sessão ausente ou expirada. Entre novamente para consultar dados.',
        'SESSION_REQUIRED'
      );
    }
    const token = snapshot.token;

    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-FRcaixinha-Client': 'web-react-19',
      ...(options.headers as Record<string, string> || {}),
    };

    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    let response: Response;
    try {
      response = await fetch(url, {
        ...options,
        headers,
        redirect: 'error',
      });
    } catch (netErr: any) {
      assertSessionNotChanged(snapshot);
      throw new FinancialBackendUnavailableError(
        'Falha de Conexão com o Backend FastAPI. O servidor não pôde ser contatado.',
        'NETWORK_CONNECTION_FAILED',
        netErr?.message
      );
    }

    assertSessionNotChanged(snapshot);

    if (!response.ok) {
      // HTTP status define a política; texto externo nunca controla autorização.
      // 401 é tratado ANTES do corpo para evitar depender de JSON malformado.
      if (response.status === 401) {
        authService.invalidateSessionIfCurrent(snapshot);
        throw new SessionBoundaryError(
          'Sessão expirada ou revogada. Faça login novamente.',
          'SESSION_REQUIRED'
        );
      }
      let errorBody: unknown = null;
      try {
        errorBody = await response.json();
      } catch {
        // API/proxy pode responder HTML, texto ou body vazio.
      }
      assertSessionNotChanged(snapshot);
      const error = parseApiErrorEnvelope(errorBody);

      if (response.status === 503) {
        throw new FinancialBackendUnavailableError(
          error.message ||
            'Backend oficial FastAPI / PostgreSQL indisponível. Operação bloqueada com segurança.',
          error.code || 'FASTAPI_BACKEND_UNAVAILABLE',
          error.detail || 'Persistência transacional confirmada pelo PostgreSQL é obrigatória.'
        );
      }

      if (response.status === 403) {
        throw new FinancialApiHttpError(error.detail || error.message ||
          'Acesso negado pelas regras de governança ou segregação patrimonial.', 403);
      }

      throw new FinancialApiHttpError(error.detail || error.message ||
        `Erro na API (${response.status}). Operação não confirmada.`, response.status);
    }

    let data: T;
    try {
      data = await response.json();
    } catch {
      assertSessionNotChanged(snapshot);
      throw new ApiResponseIntegrityError(
        'O servidor retornou uma resposta inválida. Nenhum dado foi confirmado.'
      );
    }
    assertSessionNotChanged(snapshot);
    return data;
  }

  // --- Consultas de painéis (somente dados autoritativos, sem seed) ---

  /** M39090: Master-only SaaS evidence; not a bank balance. */
  public async fetchMasterExclusiveCashbox():Promise<MasterExclusiveCashbox>{
    const user=authService.getUser();
    if(!user||user.role!=='MASTER'||user.tenantId)
      throw Error('Caixa Master: sessão de plataforma exigida.');
    const raw:unknown=await this.request('/api/v1/master/exclusive-cashbox',{cache:'no-store'});
    return parseMasterExclusiveCashbox(raw);
  }

  /** M39090: only the owner of this authenticated tenant can view status. */
  public async fetchTenantAdminExclusiveCashbox(tenantId:string):Promise<TenantAdminExclusiveCashbox>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(role!=='TENANT_ADMIN')
      throw Error('Caixa exclusivo exige administrador da caixinha.');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/admin-exclusive-cashbox',
      {cache:'no-store'}
    );
    return parseTenantAdminExclusiveCashbox(raw,tenantId);
  }

  /** M39910: only documentary SaaS events, never revenue/balance. */
  public async fetchMasterExclusiveCashboxHistory():Promise<ExclusiveCashboxHistory>{
    const user=authService.getUser();
    if(!user||user.role!=='MASTER'||user.tenantId)
      throw Error('Histórico Master: sessão de plataforma exigida.');
    const raw:unknown=await this.request(
      '/api/v1/master/exclusive-cashbox/history',{cache:'no-store'});
    return parseExclusiveCashboxHistory(raw,'MASTER');
  }

  /** M39910: ledger references are COLLECTIVE, not admin personal salary. */
  public async fetchTenantAdminExclusiveCashboxHistory(tenantId:string):Promise<ExclusiveCashboxHistory>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(role!=='TENANT_ADMIN')throw Error('Histórico exige administrador titular.');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/admin-exclusive-cashbox/history',
      {cache:'no-store'});
    return parseExclusiveCashboxHistory(raw,'TENANT_ADMIN',tenantId);
  }

  public async fetchMasterOverview(): Promise<{
    source: 'POSTGRESQL_RLS';
    total_tenants: number;
    tenants: Array<{ id: string; display_name: string; status: string; is_owner_box: boolean }>;
    has_more: boolean;
    saas_revenue_status: string;
    subscriptions_status: string;
  }> {
    return this.request('/api/v1/master/overview');
  }

  public async fetchMasterTenantRegistry(params: {
    search: string; status: RegistryStatus; page: number; pageSize?: number;
  }): Promise<MasterRegistryPage> {
    const raw: unknown = await this.request('/api/v1/master/tenant-registry?' + registryQuery(params));
    return parseMasterTenantRegistry(raw);
  }

  public async fetchMasterAdminRegistry(params: {
    search: string; page: number; pageSize?: number;
  }): Promise<MasterAdminRegistryPage> {
    const raw: unknown = await this.request('/api/v1/master/admin-registry?' + adminRegistryQuery(params));
    return parseMasterAdminRegistry(raw);
  }

  // M25300: preparação documental somente leitura, nunca assina ou envia convite.
  public async fetchInvitationContractCatalog(
    role: InvitationPreparerRole, tenantId: string,
  ): Promise<ContractCatalog> {
    validateReviewInput(role, tenantId);
    const target = targetForPreparer(role);
    const raw: unknown = await this.request('/api/v1/invitations/preflight/contract-catalog', {
      method: 'POST',
      body: JSON.stringify({target_role: target, tenant_id: tenantId}),
    });
    return parseContractCatalog(raw, target);
  }

  public async fetchCanonicalInvitationContract(
    role: InvitationPreparerRole, tenantId: string,
    documentId: string, expectedSha256: string,
  ): Promise<CanonicalContractBody> {
    validateReviewInput(role, tenantId, documentId);
    if (!/^[0-9a-f]{64}$/.test(expectedSha256)) {
      throw new Error('Hash documental inválido');
    }
    const target = targetForPreparer(role);
    const raw: unknown = await this.request('/api/v1/invitations/preflight/contract-content', {
      method: 'POST',
      body: JSON.stringify({
        target_role: target, tenant_id: tenantId,
        required_document_id: documentId,
      }),
    });
    return parseCanonicalContractBody(raw, documentId, expectedSha256);
  }

  public async verifyInvitationContractText(
    role: InvitationPreparerRole, tenantId: string,
    documentId: string, contractText: string,
  ): Promise<ContractDigestPreview> {
    validateReviewInput(role, tenantId, documentId, contractText);
    const target = targetForPreparer(role);
    const raw: unknown = await this.request('/api/v1/invitations/preflight/contract-text', {
      method: 'POST',
      body: JSON.stringify({
        target_role: target, tenant_id: tenantId,
        required_document_id: documentId, contract_text: contractText,
      }),
    });
    return parseContractDigestPreview(raw, target);
  }

  public async fetchMasterLaunchReadiness(): Promise<LaunchReadiness> {
    const raw: unknown = await this.request('/api/v1/master/launch-readiness');
    return parseLaunchReadiness(raw);
  }

  public async fetchMasterOnboardingCapabilities(): Promise<MasterOnboardingCapabilities> {
    const raw: unknown = await this.request('/api/v1/master/admin-onboarding/capabilities');
    return parseOnboardingCapabilities(raw);
  }

  public async simulateMasterOnboarding(params: {
    tenantId: string; candidateUserId?: string; purpose: string;
  }): Promise<MasterOnboardingPreflight> {
    const raw: unknown = await this.request('/api/v1/master/admin-onboarding/preflight', {
      method: 'POST',
      body: JSON.stringify({
        tenant_id: params.tenantId,
        target_role: 'TENANT_ADMIN',
        ...(params.candidateUserId ? { candidate_user_id: params.candidateUserId } : {}),
        purpose: params.purpose,
      }),
    });
    return parseOnboardingPreflight(raw);
  }

  public async fetchMasterPermissionMatrix(): Promise<MasterPermissionMatrix> {
    const raw: unknown = await this.request('/api/v1/master/admin-onboarding/permission-matrix');
    return parseMasterPermissionMatrix(raw);
  }

  public async fetchMasterWorkflowContract(): Promise<WorkflowContract> {
    const raw: unknown = await this.request('/api/v1/master/admin-onboarding/workflow-contract');
    return parseWorkflowContract(raw);
  }

  public async previewMasterWorkflowTransition(params: WorkflowPreviewRequest): Promise<WorkflowPreview> {
    validateWorkflowPreviewRequest(params);
    const raw: unknown = await this.request('/api/v1/master/admin-onboarding/transition-preview', {
      method: 'POST',
      body: JSON.stringify({
        current_state: params.currentState,
        proposed_state: params.proposedState,
        simulated_actor_role: params.actorRole,
        candidate_is_actor: params.candidateIsActor,
        email_verified: params.emailVerified,
        tenant_active: params.tenantActive,
        independent_approval: params.independentApproval,
        token_valid: params.tokenValid,
        expected_revision: params.expectedRevision,
        observed_revision: params.observedRevision,
        idempotency_key: params.idempotencyKey,
        previously_used_keys: params.previouslyUsedKeys,
      }),
    });
    return parseWorkflowPreview(raw);
  }

  private currentTenantReader() {
    const user = authService.getUser();
    if (!user) throw new SessionBoundaryError(
      'Sessão ausente ou expirada. Faça login novamente.',
      'SESSION_REQUIRED'
    );
    return user;
  }

  public async fetchTenantOverview(tenantId: string): Promise<TenantDashboard> {
    const role = assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown = await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/dashboard`);
    return parseTenantDashboard(raw, tenantId, role);
  }

  /** M38961: send a real authenticated member invitation intent to the
   * existing FastAPI. A queued receipt is NOT e-mail delivery or admission.
   */
  public async issueMemberInvitation(
    tenantId: string, recipientEmail: string, documentId: string,
  ): Promise<{ eventId: string; delivered: false }> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'MEMBERS');
    validateReviewInput('TENANT_ADMIN', tenantId, documentId);
    const email = recipientEmail.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || email.length > 254) {
      throw new Error('Informe o e-mail válido do convidado.');
    }
    const result: unknown = await this.request('/api/v1/invitations', {
      method: 'POST',
      body: JSON.stringify({
        target_email: email, target_role: 'TENANT_MEMBER',
        tenant_id: tenantId, required_document_id: documentId,
      }),
    });
    if (!result || typeof result !== 'object' || Array.isArray(result)) {
      throw new Error('Convite não foi confirmado pelo servidor.');
    }
    const r = result as Record<string, unknown>;
    const eventId = r.event_id;
    if (r.status !== 'QUEUED_FOR_DELIVERY' ||
        typeof eventId !== 'string' ||
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(eventId) ||
        r.email_sent !== false || r.recipient_verified !== false ||
        r.activation_authorized !== false || r.user_created !== false) {
      throw new Error('Convite ainda não foi registrado na fila segura.');
    }
    return { eventId, delivered: false };
  }

  public async fetchTenantMembers(tenantId: string): Promise<TenantMembersPage> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'MEMBERS');
    const raw: unknown = await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/members`);
    return parseTenantMembers(raw, tenantId);
  }


  /** Consulta read-only Master, valida contexto e esquema recebido. */
  public async fetchMasterSaasPortfolio(search: string,page: number,filter:SaasStatusFilter='TODOS'):Promise<MasterSaasPortfolio> {
    if(!Number.isSafeInteger(page)||page<1||page>1000)throw Error('Página inválida');
    if(!['TODOS','RASCUNHO_INATIVO','ATIVO','SUSPENSO','ENCERRADO'].includes(filter))
      throw Error('Filtro inválido');
    const cleaned=search.trim();
    if(cleaned.length>80)throw Error('Busca muito longa');
    const params=new URLSearchParams({search:cleaned,page:String(page),tenant_status:filter});
    const raw:unknown=await this.request('/api/v1/master/saas-portfolio?'+params.toString());
    return parseMasterSaasPortfolio(raw,filter,page);
  }

  // --- Catalogo e precos persistentes do Master (sem cobranca) ---

  public async fetchMasterLicenses(): Promise<{
    source: 'POSTGRESQL_RLS';
    billing_status: string;
    plans: Array<{
      tier: 'ESSENCIAL' | 'INTERMEDIARIO' | 'AMPLIADO';
      name: string;
      members_limit: number | null;
      quotas_limit: number | null;
      status: string;
      version_id: string | null;
      monthly_price: string | null;
      annual_price: string | null;
      updated_at: string | null;
    }>;
  }> {
    return this.request('/api/v1/master/licenses');
  }

  public async fetchMasterSubscriptionPreparations(): Promise<{
    source: 'POSTGRESQL_RLS';
    billing_status: string;
    total_returned: number;
    preparations: Array<{
      id: string; tenant_id: string; plan_tier: string; price_version_id: string;
      billing_period: string; status: string; created_at: string;
    }>;
  }> {
    return this.request('/api/v1/master/subscription-preparations');
  }

  public async fetchTenantLicensePreparation(tenantId: string): Promise<{
    source: 'POSTGRESQL_RLS';
    tenant_id: string;
    billing_status: string;
    preparations: Array<{
      id: string; plan_tier: string; price_version_id: string;
      billing_period: string; status: string; created_at: string;
    }>;
  }> {
    return this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/license-preparation`);
  }

  public async fetchMyContractAcceptances(tenantId: string): Promise<{
    source: 'POSTGRESQL_RLS';
    tenant_id: string;
    contracts: Array<{
      id: string; document_id: string; kind: string; version: string;
      sha256: string; source_reference: string; accepted_at: string;
    }>;
  }> {
    return this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/my-contracts`);
  }

  // Status documental/financeiro SaaS (nunca exibe ledger de tenants)
  public async fetchMasterSaasPaymentStatus(): Promise<{
    source: 'POSTGRESQL_RLS';
    payments: Array<{id:string;tenant_id:string;status:string;
      expected_amount_cents:number;currency:string;created_at:string}>;
    licenses: Array<{id:string;tenant_id:string;plan_tier:string;
      status:string;effective_status:string;valid_from:string;valid_until:string}>;
  }> {
    return this.request('/api/v1/master/saas-payment-status');
  }

  public async fetchTenantSaasPaymentStatus(tenantId: string): Promise<{
    source: 'POSTGRESQL_RLS'; tenant_id:string;
    payments: Array<{id:string;status:string;expected_amount_cents:number;
      currency:string;created_at:string}>;
    licenses: Array<{id:string;plan_tier:string;status:string;
      effective_status:string;valid_from:string;valid_until:string}>;
  }> {
    return this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/saas-payment-status`);
  }

  public async fetchMasterIntegrationReadiness(): Promise<{
    invitation_delivery: string;
    saas_platform_payment: string;
    environment: string;
  }> {
    return this.request('/api/v1/master/integration-readiness');
  }

  public async updateMasterLicensePrice(
    tier: 'ESSENCIAL' | 'INTERMEDIARIO',
    monthly_price: number,
    annual_price: number,
    expected_version_id: string,
    reason: string
  ): Promise<{ status: string; version_id: string; monthly_price: string;
    annual_price: string; billing_status: 'OFF_NO_PROVIDER_NO_CHARGE' }> {
    return this.request('/api/v1/master/license-prices', {
      method: 'POST',
      body: JSON.stringify({
        tier, monthly_price, annual_price, expected_version_id, reason,
      }),
    });
  }

  // --- Promoções SaaS M39067: apenas Master edita; não gera cobrança ---

  public async fetchMasterSaasPromotions(): Promise<{
    source: 'POSTGRESQL_RLS';
    scope: 'MASTER_SAAS_PROMOTIONS';
    delivery: string;
    billing: string;
    promotions: Array<{
      campaign_id: string; revision: number; plan_tier: 'ESSENCIAL'|'INTERMEDIARIO';
      billing_period: 'MONTHLY'|'ANNUAL'; base_price_version_id: string;
      promotional_price: string; audience: 'NEW_ADMIN_ONLY';
      title: string; benefit_description: string; starts_at: string; ends_at: string;
      state: 'DRAFT'|'PUBLISHED'|'CANCELED';
    }>;
  }> {
    return this.request('/api/v1/master/saas-promotions');
  }

  public async createMasterSaasPromotionDraft(payload: {
    plan_tier: 'ESSENCIAL'|'INTERMEDIARIO';
    billing_period: 'MONTHLY'|'ANNUAL';
    base_price_version_id: string;
    promotional_price: number; title: string; benefit_description: string;
    starts_at: string; ends_at: string; reason: string;
  }): Promise<{status: 'DRAFT_PERSISTED_NO_BILLING'}> {
    return this.request('/api/v1/master/saas-promotions/draft', {
      method: 'POST', body: JSON.stringify(payload),
    });
  }

  public async transitionMasterSaasPromotion(payload: {
    campaign_id: string; expected_revision: number;
    action: 'PUBLISH'|'CANCEL'; reason: string;
  }): Promise<{status: 'REVISION_PERSISTED_NO_BILLING'}> {
    return this.request('/api/v1/master/saas-promotions/transition', {
      method: 'POST', body: JSON.stringify(payload),
    });
  }

  public async fetchTenantSaasPromotions(tenantId: string): Promise<{
    source: 'POSTGRESQL_RLS'; scope: 'ELIGIBLE_NEW_TENANT_ADMIN_ONLY';
    tenant_id: string; billing: 'OFF_NO_PROVIDER_NO_CHARGE';
    offers: Array<{
      campaign_id: string;plan_tier:string;billing_period:'MONTHLY'|'ANNUAL';
      promotional_price:string;title:string;benefit_description:string;
      starts_at:string;ends_at:string;revision:number;base_price_version_id:string;
    }>;
  }> {
    return this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/saas-promotions`);
  }

  // --- Cotas e Contribuições ---

  public async fetchQuotas(tenantId: string) {
    return this.request<any[]>(`/api/v1/tenants/${tenantId}/quotas`);
  }

  // M20400: policy from verified PostgreSQL session, not a UI seed.
  public async fetchCycleContributionPolicy(tenantId:string):Promise<CycleContributionPolicy>{
    assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/cycle-contribution-price');
    return parseCycleContributionPolicy(raw,tenantId);
  }

  // M22500: admin-only read-only legacy amounts; no write or repricing.
  public async fetchLegacyContributionReview(
    tenantId:string,cycleId:string,
  ):Promise<LegacyContributionReview>{
    const user=this.currentTenantReader();
    if(user.role!=='TENANT_ADMIN'){
      throw new SessionBoundaryError('Revisão restrita ao administrador da caixinha.','SESSION_REQUIRED');
    }
    assertTenantReadScope(user,tenantId,'DASHBOARD');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycle-contribution-price/legacy-review/'+encodeURIComponent(cycleId));
    return parseLegacyContributionReview(raw,tenantId,cycleId);
  }

  public async changeCycleContributionPrice(
    tenantId:string,cycleId:string,amountCents:number,reason:string,
    idempotencyKey:string,
  ):Promise<CyclePriceChangeResult>{
    assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/cycle-contribution-price',
      {method:'POST',body:JSON.stringify({
        cycle_id:cycleId,amount_cents:amountCents,
        reason,idempotency_key:idempotencyKey,
      })});
    return parseCyclePriceChange(raw);
  }

  public async previewCycleOpening(tenantId:string,year:number,amountCents:number,reason:string):Promise<CycleOpeningPreview>{
    // Only TENANT_ADMIN may reach preview/opening endpoints, even before server RBAC.
    assertTenantReadScope(this.currentTenantReader(),tenantId,'MEMBERS');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/cycle-contribution-price/opening-preview',
      {method:'POST',body:JSON.stringify({year,amount_cents:amountCents,reason})});
    return parseCycleOpeningPreview(raw,tenantId);
  }

  public async openCycle(tenantId:string,year:number,amountCents:number,reason:string,idempotencyKey:string):Promise<CycleOpeningReceipt>{
    // Only TENANT_ADMIN may reach preview/opening endpoints, even before server RBAC.
    assertTenantReadScope(this.currentTenantReader(),tenantId,'MEMBERS');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/cycle-contribution-price/opening',
      {method:'POST',body:JSON.stringify({year,amount_cents:amountCents,reason,idempotency_key:idempotencyKey})});
    return parseCycleOpeningReceipt(raw,tenantId);
  }

  public async fetchV23Contributions(tenantId: string): Promise<V23DisplayContribution[]> {
    const user=this.currentTenantReader();
    assertTenantReadScope(user,tenantId,'DASHBOARD');
    if(user.role!=='TENANT_ADMIN'&&user.role!=='TENANT_MEMBER')
      throw new SessionBoundaryError('Consulta restrita a membros e administradores.','SESSION_REQUIRED');
    const raw:unknown=await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/contributions/v23`);
    return normalizeV23Contributions(raw,tenantId,user.id,user.role);
  }

  public async fetchContributions(tenantId: string): Promise<DisplayContribution[]> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown=await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/contributions`);
    return normalizeContributions(raw,tenantId);
  }

  public async payContribution(tenantId: string, contributionId: string, amount: number) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/contributions/${contributionId}/pay`, {
      method: 'POST',
      body: JSON.stringify({ amount }),
    });
  }

  // --- Pix automatizado e gerenciado pelo aplicativo (provider server-only) ---
  public async fetchPixAutomationCapabilities(tenantId: string): Promise<{
    pix_collection_enabled: boolean; pix_payout_enabled: boolean;
  }> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    return this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/capabilities`);
  }

  public async contributionPixQuote(tenantId: string, contributionId: string, cycleId?: string) {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    if (!cycleId) throw new Error('Selecione o ciclo da contribuição.');
    return this.request<unknown>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/contributions/${encodeURIComponent(contributionId)}/quote?cycle_id=${encodeURIComponent(cycleId)}`);
  }

  public async createContributionPix(tenantId: string, contributionId: string): Promise<ProviderPixCheckout> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown = await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/contributions/${encodeURIComponent(contributionId)}/pix`,
      {method:'POST'});
    return parseProviderPixCheckout(raw);
  }

  public async createLoanInstallmentPix(
    tenantId: string, loanId: string, installmentId: string
  ): Promise<ProviderPixCheckout> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown = await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/loans/${encodeURIComponent(loanId)}/installments/${encodeURIComponent(installmentId)}/pix`,
      {method:'POST'});
    return parseProviderPixCheckout(raw);
  }

  public async loanDisbursementPreview(tenantId: string, loanId: string) {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    return this.request<any>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/loans/${encodeURIComponent(loanId)}/disbursement-preview`);
  }

  public async authorizeLoanPixPayout(tenantId: string, loanId: string) {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    return this.request<any>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/loans/${encodeURIComponent(loanId)}/payout`,
      {method:'POST'});
  }

  public async getPixAutomationReceipt(
    tenantId: string, operationId: string
  ): Promise<FinancialReceipt> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown = await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/financial-automation/receipts/${encodeURIComponent(operationId)}`);
    return parseFinancialReceipt(raw, operationId);
  }

  // --- Empréstimos e Tabela Price ---

  public async simulateLoan(tenantId: string, payload: { principal: number; term_months: number;cycle_id?:string }): Promise<LoanSimulation> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const checked=validateSimulationRequest(payload);
    const raw:unknown=await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/loans/simulate`, {
      method: 'POST',
      body: JSON.stringify(checked),
    });
    return parseLoanSimulation(raw,checked);
  }

  public async fetchLoans(tenantId: string): Promise<DisplayLoan[]> {
    assertTenantReadScope(this.currentTenantReader(), tenantId, 'DASHBOARD');
    const raw: unknown = await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/loans`);
    return parseTenantLoans(raw, tenantId);
  }

  public async requestLoan(tenantId: string, payload: { principal: number; term_months: number; is_admin_loan?: boolean; justification?: string;cycle_id?:string }) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/loans/request`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  }

  public async approveLoan(tenantId: string, loanId: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/loans/${loanId}/approve`, {
      method: 'POST',
    });
  }

  public async disburseLoan(tenantId: string, loanId: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/loans/${loanId}/disburse`, {
      method: 'POST',
    });
  }

  public async repayLoan(tenantId: string, loanId: string, amount: number) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/loans/${loanId}/repay`, {
      method: 'POST',
      body: JSON.stringify({ amount }),
    });
  }

  public async settleLoanEarly(tenantId: string, loanId: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/loans/${loanId}/early-settlement`, {
      method: 'POST',
    });
  }

  /** Prévia registrada no PostgreSQL para o Membro, sem cálculo de lucro. */
  /** M531: consulta de risco registrada — não confirma Pix, nem bloqueia membro. */
  /** M601: auditoria cruzada exclusiva do admin, sem conciliação bancária. */
  /** M761: somente consulta de fila; não concede direitos ou pagamentos. */
  /** Capacidades do segundo estágio: contrato de revisão sem dinheiro real. */
  public async fetchReviewCapabilities(
    tenantId:string,year:number
  ):Promise<ReviewCapabilities>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(!Number.isSafeInteger(year)||year<2020||year>2100)
      throw Error('Ciclo inválido');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle/review-capabilities'
    );
    return parseReviewCapabilities(raw,tenantId,year,role);
  }

  /** Timeline segura de documentação; nunca infere fechamento ou rateio. */
  public async fetchMemberReviewTimeline(
    tenantId:string,year:number,requestId:string
  ):Promise<ReviewTimeline>{
    assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(!Number.isSafeInteger(year)||year<2020||year>2100||
       !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(requestId))
      throw Error('Solicitação inválida');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle/requests/'+
      encodeURIComponent(requestId)+'/review-events'
    );
    return parseReviewTimeline(raw,tenantId,requestId);
  }

  /** Escrita exclusiva sandbox por decisão de usuário e token da sessão. */
  public async submitMemberReviewEventSandbox(
    tenantId:string,year:number,requestId:string,
    kind:ReviewKind,idempotencyKey:string,evidenceReference:string
  ):Promise<ReviewEvent>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(!Number.isSafeInteger(year)||year<2020||year>2100||
       !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(requestId)||
       !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(idempotencyKey)||
       !/^[A-Za-z0-9._:-]{8,120}$/.test(evidenceReference))
       throw Error('Evidência ou identificador de idempotência inválido');
    if((kind==='MEMBER_CONTESTED'&&role!=='TENANT_MEMBER')||
       (kind!=='MEMBER_CONTESTED'&&role!=='TENANT_ADMIN')||
       ![
         'ADMIN_DOCUMENTS_REQUESTED','ADMIN_REVIEW_ACCEPTED_SANDBOX',
         'ADMIN_REVIEW_REJECTED_SANDBOX','MEMBER_CONTESTED'
       ].includes(kind))
       throw Error('Ação de revisão não autorizada para o perfil');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle/requests/'+
      encodeURIComponent(requestId)+'/review-events',
      {method:'POST',body:JSON.stringify({
        event_kind:kind,idempotency_key:idempotencyKey,
        evidence_reference:evidenceReference,
      })}
    );
    const response=parseReviewEvent(raw,tenantId,requestId);
    if(response.event_kind!==kind)
       throw Error('O banco retornou evento diferente do solicitado');
    return response;
  }

  /** Controles de fechamento: somente administrador, nenhuma liquidação. */
  public async fetchLifecycleClosingGates(
    tenantId:string,year:number
  ):Promise<LifecycleClosingGates>{
    const role=assertTenantReadScope(
      this.currentTenantReader(),tenantId,'DASHBOARD'
    );
    if(role!=='TENANT_ADMIN'||!Number.isSafeInteger(year)||
       year<2020||year>2100)
      throw Error('Auditoria de encerramento exclusiva do administrador');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle/closing-gates'
    );
    return parseLifecycleClosingGates(raw,tenantId,year);
  }

  /** Servidor anuncia a capacidade real, nunca presumir escrita da UI. */
  public async fetchMemberLifecycleCapabilities(
    tenantId:string,year:number
  ):Promise<LifecycleCapabilities>{
    const role=assertTenantReadScope(
      this.currentTenantReader(),tenantId,'DASHBOARD'
    );
    if(!Number.isSafeInteger(year)||year<2020||year>2100)
      throw Error('Exercício inválido');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle/capabilities'
    );
    return parseLifecycleCapabilities(raw,tenantId,year,role);
  }

  /** Solicitações de TESTE: não executam Pix, bloqueio ou encerramento. */
  public async submitMemberLifecycleSandbox(
    tenantId:string,year:number,
    kind:'VOLUNTARY_EXIT'|'DELINQUENCY_REVIEW',
    key:string,memberId?:string
  ):Promise<LifecycleItem>{
    const role=assertTenantReadScope(
      this.currentTenantReader(),tenantId,'DASHBOARD'
    );
    if(!Number.isSafeInteger(year)||year<2020||year>2100||
       !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(key))
       throw Error('Idempotência/exercício de homologação inválido');
    if((kind==='VOLUNTARY_EXIT'&&
         (role!=='TENANT_MEMBER'||memberId!==undefined))||
       (kind==='DELINQUENCY_REVIEW'&&
         (role!=='TENANT_ADMIN'||!memberId||
          !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(memberId))))
       throw Error('Pedido não autorizado para o perfil');
    const endpoint=kind==='VOLUNTARY_EXIT'
       ?'/me/voluntary-exit'
       :'/members/'+encodeURIComponent(memberId as string)+'/delinquency-review';
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle'+endpoint,
      {method:'POST',body:JSON.stringify({
        idempotency_key:key,policy_reference:'SANDBOX-MASTER-2027-NO-EFFECTS'
      })}
    );
    const item=parseLifecycleItem(raw,tenantId);
    if(item.request_kind!==kind||
       (memberId!==undefined&&item.membership_id!==memberId))
       throw Error('Pedido retornado com identidade ou tipo divergente');
    return item;
  }

  public async fetchMemberLifecycleQueue(
    tenantId:string,year:number
  ):Promise<LifecycleQueue>{
    const role=assertTenantReadScope(
      this.currentTenantReader(),tenantId,'DASHBOARD'
    );
    if(!Number.isSafeInteger(year)||year<2020||year>2100)
      throw Error('Exercício inválido');
    const endpoint=role==='TENANT_ADMIN'?'/admin-queue':'/me';
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-lifecycle'+endpoint
    );
    return parseLifecycleQueue(raw,tenantId,year,role);
  }

  public async fetchTenantFinancialIntegrityPreview(
    tenantId:string,year:number
  ):Promise<FinancialIntegrityPreview>{
    assertTenantReadScope(this.currentTenantReader(),tenantId,'MEMBERS');
    if(!Number.isSafeInteger(year)||year<2020||year>2100)
      throw Error('Ciclo inválido');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/financial-integrity/preview'
    );
    return parseFinancialIntegrityPreview(raw,tenantId,year);
  }

  /** M1401: cronograma cadastral, sem afirmar saldo bancário ou restituição. */
  public async fetchMemberObligationsPreview(
    tenantId:string,year:number,asOf:string,memberId?:string,cycleId?:string
  ):Promise<MemberObligationsPreview>{
    const role=assertTenantReadScope(
      this.currentTenantReader(),tenantId,'DASHBOARD'
    );
    if(!Number.isSafeInteger(year)||year<2020||year>2100||
       !/^\d{4}-\d{2}-\d{2}$/.test(asOf))
       throw Error('Exercício/data de obrigações inválidos');
    if(role==='TENANT_MEMBER'&&memberId!==undefined)
       throw Error('Membro não pode consultar outra associação');
    if(role==='TENANT_ADMIN'&&(!memberId||
       !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(memberId)))
       throw Error('Administrador deve selecionar membro deste tenant');
    if(cycleId!==undefined&&!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(cycleId))throw Error('Ciclo inválido');
    const path=role==='TENANT_MEMBER'?'/me':
       '/members/'+encodeURIComponent(memberId as string);
    const raw:unknown=await this.request(
       '/api/v1/tenants/'+encodeURIComponent(tenantId)+
       '/cycles/'+year+'/member-obligations'+path+
       '?as_of='+encodeURIComponent(asOf)+(cycleId?'&cycle_id='+encodeURIComponent(cycleId):'')
    );
    return parseMemberObligations(raw,tenantId,year,role,memberId,cycleId);
  }

  public async fetchMemberCycleRiskPreview(
    tenantId:string,year:number,asOf:string,memberId?:string
  ):Promise<MemberCycleRiskPreview>{
    const reader=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(!Number.isSafeInteger(year)||year<2020||year>2100||
      !/^\d{4}-\d{2}-\d{2}$/.test(asOf))
      throw Error('Ano/data inválidos para a prévia do ciclo');
    if(reader==='TENANT_MEMBER'&&memberId!==undefined)
      throw Error('Membro não pode selecionar outro vínculo');
    if(reader==='TENANT_ADMIN'&&(!memberId||
      !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(memberId)))
      throw Error('Administrador precisa selecionar um vínculo válido');
    const tail=reader==='TENANT_ADMIN'
      ?'/members/'+encodeURIComponent(memberId as string):'/me';
    const endpoint='/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/cycles/'+year+'/member-risk'+tail+'?as_of='+encodeURIComponent(asOf);
    const raw:unknown=await this.request(endpoint);
    return parseMemberCycleRiskPreview(raw,tenantId,year,reader,memberId);
  }

  public async fetchMemberAnnualPreview(tenantId:string,year=2027):Promise<MemberAnnualPreview>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(role!=='TENANT_MEMBER')throw new Error('Demonstrativo somente para Membro');
    if(!Number.isInteger(year)||year<2020||year>2100)throw Error('Ano inválido');
    const raw:unknown=await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/contributions/annual-preview/me?year=${year}`
    );
    return parseMemberAnnualPreview(raw,tenantId,year);
  }

  /** Prévia administrativa: somente consolidação de obrigações registradas. */
  public async fetchAdminAnnualPreview(tenantId:string,year=2027):Promise<MemberAnnualPreview>{
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(role!=='TENANT_ADMIN')throw Error('Prévia exclusiva do Administrador');
    if(!Number.isInteger(year)||year<2020||year>2100)throw Error('Ano inválido');
    const raw:unknown=await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/contributions/annual-preview/admin?year=${year}`
    );
    return parseMemberAnnualPreview(raw,tenantId,year);
  }

  // --- Livro-Razão Contábil — nunca para Master ou Membro ---

  private assertLedgerAdmin(tenantId:string):void {
    const role=assertTenantReadScope(this.currentTenantReader(),tenantId,'DASHBOARD');
    if(role!=='TENANT_ADMIN')throw Error('Livro-Razão somente para administrador da caixinha.');
  }

  public async fetchLedgerIntegrityPreview(tenantId:string):Promise<LedgerIntegrityPreview> {
    this.assertLedgerAdmin(tenantId);
    const raw:unknown=await this.request(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/ledger/integrity-preview`
    );
    return parseLedgerIntegrityPreview(raw,tenantId);
  }

  /** Diretório de contas sem saldos, inclusive com zero transações. */
  public async fetchLedgerAccountDirectory(tenantId:string):Promise<LedgerAccountDirectory> {
    this.assertLedgerAdmin(tenantId);
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+'/ledger/accounts/directory'
    );
    return parseLedgerAccountDirectory(raw,tenantId);
  }

  public async fetchLedgerAccounts(tenantId: string):Promise<DisplayLedgerAccount[]> {
    this.assertLedgerAdmin(tenantId);
    const raw:unknown=await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/ledger/accounts`);
    return parseLedgerAccounts(raw,tenantId);
  }

  public async fetchLedgerTransactions(tenantId: string):Promise<DisplayLedgerTransaction[]> {
    this.assertLedgerAdmin(tenantId);
    const raw:unknown=await this.request(`/api/v1/tenants/${encodeURIComponent(tenantId)}/ledger/transactions`);
    return parseLedgerTransactions(raw,tenantId);
  }

  /** Página por cursor: leitura parcial, nova autorizacao no backend a cada GET. */
  public async fetchLedgerAccountKeyset(
    tenantId:string,accountId:string,cursor:string|null,pageSize=25
  ):Promise<LedgerKeysetPage> {
    this.assertLedgerAdmin(tenantId);
    if(!Number.isSafeInteger(pageSize)||pageSize<1||pageSize>50||
       (cursor!==null&&!/^[A-Za-z0-9_-]{1,400}$/.test(cursor)))
      throw Error('Parâmetros do cursor contábil inválidos.');
    const params=new URLSearchParams({page_size:String(pageSize)});
    if(cursor!==null)params.set('cursor',cursor);
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/ledger/accounts/'+encodeURIComponent(accountId)+
      '/entries/keyset?'+params.toString()
    );
    return parseLedgerKeysetPage(raw,tenantId,accountId,pageSize);
  }

  /** Pagina de uma conta: read-only, nunca significa conciliacao. */
  public async fetchLedgerAccountJournal(
    tenantId:string,accountId:string,page:number,pageSize:number=25
  ):Promise<LedgerAccountJournalPage>{
    this.assertLedgerAdmin(tenantId);
    if(!Number.isSafeInteger(page)||page<1||page>1000||
       !Number.isSafeInteger(pageSize)||pageSize<1||pageSize>50)
      throw Error('Parâmetros de paginação inválidos.');
    const raw:unknown=await this.request(
      '/api/v1/tenants/'+encodeURIComponent(tenantId)+
      '/ledger/accounts/'+encodeURIComponent(accountId)+
      '/entries?page='+page+'&page_size='+pageSize
    );
    return parseLedgerAccountJournalPage(raw,tenantId,accountId,page,pageSize);
  }

  // --- Consentimento de Autoempréstimo de Admin ---

  public async fetchAdminConsentStatus(tenantId: string, loanId?: string) {
    const q = loanId ? `?loan_id=${loanId}` : '';
    return this.request<any>(`/api/v1/tenants/${tenantId}/admin-self-consent${q}`);
  }

  public async voteAdminConsent(tenantId: string, loanId: string, decision: 'FAVORAVEL' | 'CONTRARIO', justification?: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/admin-self-consent/vote?loan_id=${loanId}`, {
      method: 'POST',
      body: JSON.stringify({ decision, justification }),
    });
  }

  // --- Fechamento Anual de Ciclo ---

  public async closeCycle(tenantId: string, cycleId: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/closings`, {
      method: 'POST',
      body: JSON.stringify({ cycle_id: cycleId }),
    });
  }

  public async fetchCycleClosing(tenantId: string, cycleId: string) {
    return this.request<any>(`/api/v1/tenants/${tenantId}/closings/${cycleId}`);
  }

  // --- Auditoria ---

  public async fetchAuditEvents(tenantId: string) {
    return this.request<any[]>(`/api/v1/tenants/${tenantId}/audit-events`);
  }
}

export const financialApi = new FinancialApiService();
