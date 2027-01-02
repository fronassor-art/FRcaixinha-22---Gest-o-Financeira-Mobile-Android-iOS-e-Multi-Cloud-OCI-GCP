# R105C102 — consumidores SQL por análise estática

Escopo: literais SQL em backend/app. Referências geradas dinamicamente exigem revisão manual. write inclui qualquer literal com DML. Esta lista não comprova autorização em runtime.

| Módulo | Relações e acesso |
|---|---|
| backend/app/account_governance_ci.py | contract_acceptances (read/write), contract_documents (read/write), memberships (read/write), tenants (read/write), users (read/write) |
| backend/app/account_lifecycle.py | contract_acceptances (read/write), contract_documents (read), memberships (read/write), tenants (read), users (read/write) |
| backend/app/admin_license_onboarding_ci.py | contract_acceptances (read/write), contract_documents (read/write), memberships (read/write), tenants (read/write), users (read/write) |
| backend/app/administrator_reauthentication_ci.py | contract_acceptances (read), contract_documents (read), memberships (read), tenants (read), users (read) |
| backend/app/aistudio_onboarding.py | memberships (write), tenants (read/write), users (read/write) |
| backend/app/canonical_contract_store.py | contract_documents (read), tenants (read) |
| backend/app/contract_text_integrity.py | contract_documents (read), tenants (read) |
| backend/app/cycle_identity_registration_ci.py | contract_acceptances (read), contract_documents (read), cycles (read), memberships (read), tenants (read), users (read) |
| backend/app/dependencies.py | users (read) |
| backend/app/dev_legacy_amount_audit.py | contributions (read), ledger_transactions (read), loans (read) |
| backend/app/dev_legacy_cycle_scope_readonly.py | contributions (read), cycles (read), loans (read), tenants (read) |
| backend/app/dev_legacy_dependency_readonly.py | contributions (read), ledger_transactions (read), loans (read) |
| backend/app/dev_m37443_post_reset.py | contributions (read), cycles (read), ledger_entries (read), ledger_transactions (read), loans (read), memberships (read), tenants (read), users (read) |
| backend/app/dev_m37444_cycle_readiness.py | contributions (read), cycles (read), ledger_entries (read), ledger_transactions (read), loans (read), memberships (read), tenants (read), users (read) |
| backend/app/dev_m37450_license_inventory.py | contributions (read), cycles (read), ledger_transactions (read), memberships (read), tenants (read) |
| backend/app/invitation_preflight.py | contract_documents (read), tenants (read) |
| backend/app/invite_registration_ci.py | contract_acceptances (write), contract_documents (read), memberships (read/write), tenants (read), users (read/write) |
| backend/app/m42710_cycle_consent_transaction_candidate.py | cycles (read), loans (read), memberships (read), tenants (read), users (read) |
| backend/app/onboarding_readback_ci.py | contract_acceptances (read), contract_documents (read), tenants (read) |
| backend/app/preliminary_onboarding_ci.py | contract_acceptances (read), contract_documents (read), memberships (read), tenants (read), users (read) |
| backend/app/provisioning.py | memberships (write), tenants (write), users (read/write) |
| backend/app/routers/auth.py | users (read) |
| backend/app/routers/closings.py | memberships (read), users (read) |
| backend/app/routers/contributions.py | contributions (read), memberships (read), users (read) |
| backend/app/routers/cycle_contribution_price.py | contributions (read), cycles (read), memberships (read), tenants (read) |
| backend/app/routers/exclusive_cashbox_review_gaps.py | tenants (read) |
| backend/app/routers/exclusive_cashboxes.py | ledger_transactions (read), tenants (read) |
| backend/app/routers/financial_integrity_previews.py | contributions (read), cycles (read), ledger_accounts (read), ledger_entries (read), ledger_transactions (read), memberships (read) |
| backend/app/routers/ledger.py | ledger_accounts (read), ledger_entries (read), ledger_transactions (read) |
| backend/app/routers/loans.py | cycles (read), ledger_accounts (read/write), ledger_entries (write), ledger_transactions (write), loans (read/write), memberships (read), tenants (read), users (read) |
| backend/app/routers/master.py | tenants (read) |
| backend/app/routers/member_cycle_previews.py | contributions (read), cycles (read), memberships (read), tenants (read) |
| backend/app/routers/member_lifecycle_reviews.py | member_lifecycle_requests (read) |
| backend/app/routers/member_lifecycle_sandbox.py | contributions (read), cycles (read), loans (read), member_lifecycle_requests (read), memberships (read) |
| backend/app/routers/member_obligations.py | contributions (read), cycles (read), loans (read), memberships (read) |
| backend/app/routers/pix_automation.py | contributions (read), loans (read), memberships (read) |
| backend/app/routers/sandbox_evidence_ci.py | memberships (read) |
| backend/app/routers/special_credit.py | cycles (read/write), memberships (read/write), tenants (read), users (read) |
| backend/app/routers/tenants.py | contract_acceptances (read), contract_documents (read), contributions (read), loans (read), memberships (read), users (read) |
| backend/app/saas_billing_ci.py | memberships (read), tenants (read), users (read) |
| backend/app/saas_disposable_checkout_readback_ci.py | contract_acceptances (read), contract_documents (read), ledger_entries (read), memberships (read), tenants (read), users (read) |
| backend/app/saas_member_admission_readiness.py | contract_documents (read), memberships (read), tenants (read) |
| backend/app/saas_persisted_license_preflight.py | tenants (read) |
| backend/app/saas_post_commit_audit_ci.py | contract_documents (read), memberships (read), tenants (read), users (read) |
| backend/app/saas_renewal_readback_ci.py | contract_acceptances (read) |
| backend/app/saas_renewal_v23_ci.py | contract_acceptances (read), contract_documents (read) |
| backend/app/saas_server_context_readback_ci.py | contract_documents (read), memberships (read), tenants (read), users (read) |
| backend/app/saas_token_scoped_offer_readback_ci.py | contract_documents (read), memberships (read), tenants (read), users (read) |

Módulos com referências: 48.
