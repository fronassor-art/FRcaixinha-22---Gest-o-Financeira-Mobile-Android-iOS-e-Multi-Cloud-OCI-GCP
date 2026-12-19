"""M42851: catalog-informed, source-only compatibility review.

Preserve the historical M42820 report and non-executable envelope.
The supplied operator evidence is not a live catalog attestation.
No database connector, migration output, release or execution path.
"""
from hashlib import sha256
import json
from . import frfinance_m42820_original_schema_review as base

CATALOG_HEAD = "34b40bf8a6c8ccdf2df9049f8e72224cea1c01ef"
CATALOG_DRAFT_SHA = "381b66fe1fd598a80fa7cab058d3a0aea825a82b83857e78a13561bd5e3f9a44"
OBSERVED = {
    "server_version_num": 180006,
    "v23_tables": 0,
    "v23_functions": 0,
    "sql112": "STRUCTURE_PRESENT_NOT_PROVENANCE",
    "sql113": "STRUCTURE_PRESENT_NOT_PROVENANCE",
    "cycle_composite": "cycles_id_tenant_uq",
    "cycle_year": "uq_tenant_cycle_year",
    "competence": "uq_membership_competence",
    "saas_initial": "saas_subscription_preparation_tenant_id_admin_user_id_contr_key",
    "owner_superuser": True,
}
# Review text, not an installation script. The original hard stop remains.
LEGACY_CYCLE_SEQUENCE = """ALTER TABLE public.cycles DROP CONSTRAINT uq_tenant_cycle_year;
ALTER TABLE public.contributions DROP CONSTRAINT uq_membership_competence;
ALTER TABLE public.contributions ADD UNIQUE(tenant_id,cycle_id,membership_id,competence);
ALTER TABLE public.cycles ADD UNIQUE(id,tenant_id);
ALTER TABLE public.contributions ADD UNIQUE(id,tenant_id,cycle_id);"""
REVIEW_CYCLE_SEQUENCE = """-- M42851: reuse the already validated cycles_id_tenant_uq.
-- Preserve the existing FK target and add replacement keys before removing
-- legacy uniqueness. All legacy writers must be cut over before execution.
ALTER TABLE public.contributions ADD UNIQUE(tenant_id,cycle_id,membership_id,competence);
ALTER TABLE public.contributions ADD UNIQUE(id,tenant_id,cycle_id);
ALTER TABLE public.contributions DROP CONSTRAINT uq_membership_competence;
ALTER TABLE public.cycles DROP CONSTRAINT uq_tenant_cycle_year;"""
LEGACY_SAAS_SEQUENCE = """ EXECUTE format('ALTER TABLE public.saas_subscription_preparations DROP CONSTRAINT %I',k);
END $$;
ALTER TABLE public.saas_subscription_preparations ADD COLUMN renewal_request_id uuid UNIQUE;
CREATE UNIQUE INDEX fr_v23_initial_preparation_unique ON public.saas_subscription_preparations
 (tenant_id,admin_user_id,contract_acceptance_id) WHERE renewal_request_id IS NULL;"""
REVIEW_SAAS_SEQUENCE = """ IF k <> 'saas_subscription_preparation_tenant_id_admin_user_id_contr_key'
 THEN RAISE EXCEPTION 'M42851_CATALOG_DRIFT'; END IF;
END $$;
ALTER TABLE public.saas_subscription_preparations ADD COLUMN renewal_request_id uuid UNIQUE;
CREATE UNIQUE INDEX fr_v23_initial_preparation_unique ON public.saas_subscription_preparations
 (tenant_id,admin_user_id,contract_acceptance_id) WHERE renewal_request_id IS NULL;
ALTER TABLE public.saas_subscription_preparations
 DROP CONSTRAINT saas_subscription_preparation_tenant_id_admin_user_id_contr_key;"""


def compatibility_review(raw):
    draft = base.build_draft(raw)
    if sha256(draft.encode()).hexdigest() != CATALOG_DRAFT_SHA:
        raise base.DraftDenied("M42851_CATALOG_BASE_CHANGED")
    for old, new in ((LEGACY_CYCLE_SEQUENCE, REVIEW_CYCLE_SEQUENCE),
                     (LEGACY_SAAS_SEQUENCE, REVIEW_SAAS_SEQUENCE)):
        if draft.count(old) != 1:
            raise base.DraftDenied("M42851_SOURCE_ANCHOR_CHANGED")
        draft = draft.replace(old, new)
    # Retain all release barriers and the historical annual-price condition.
    if ("M42820_REVIEW_ONLY_NOT_AUTHORIZED" not in draft.split("CREATE TABLE", 1)[0]
            or not draft.endswith("ROLLBACK;\n")
            or "COMMIT;" in draft or "GRANT EXECUTE" in draft):
        raise base.DraftDenied("M42851_REVIEW_ENVELOPE")
    return draft


def report(raw):
    draft = compatibility_review(raw)
    return {
        "catalog_evidence": "OPERATOR_M42850_METADATA_ONLY",
        "catalog_head": CATALOG_HEAD,
        "observed": dict(OBSERVED),
        "review_sha256": sha256(draft.encode()).hexdigest(),
        "preserved_cycle_composite_key": True,
        "replacement_keys_before_removal": True,
        "annual_price_reapplication": False,
        "historical_m42820_sha256": CATALOG_DRAFT_SHA,
        "tables": 20,
        "functions": 49,
        "remaining": [
            "legacy_writer_cutover",
            "application_data_compatibility_counts_not_authorized",
            "security_definer_superuser_owner_review",
            "production_license_evidence_not_ci_audit",
            "original_catalog_recheck_and_recovery",
            "independent_approval_and_specific_migration_authorization",
        ],
        "status": "REVIEW_ONLY_NOT_APPLICABLE",
        "migration_authorized": False,
        "production": "BLOCKED",
    }


if __name__ == "__main__":
    print(json.dumps(report((base.ROOT / base.SOURCE).read_bytes()), sort_keys=True))
