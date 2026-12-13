"""Local company binding checks. No provider connectivity or financial execution."""
from datetime import datetime, timezone

from sqlalchemy import select

from database.models.lending_company import LendingCompanyBinding
from database.models.merchant import Merchant
from database.models.tenancy import TenantMerchantContract


def utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def find_binding(db, application_id, *, lock=False):
    query = select(LendingCompanyBinding).where(LendingCompanyBinding.application_id == application_id)
    return db.scalar(query.with_for_update() if lock else query)


def get_contract(db, merchant_id, *, lock=False):
    query = select(TenantMerchantContract).where(TenantMerchantContract.tenant_merchant_id == merchant_id)
    return db.scalar(query.with_for_update() if lock else query)


def contract_eligible(db, contract, merchant_id, *, now=None):
    now = now or datetime.now(timezone.utc)
    if (contract is None or contract.tenant_merchant_id != merchant_id
            or contract.custody_mode != "own_shortcode"
            or contract.status != "approved" or contract.kyc_status != "verified"
            or (contract.effective_at is not None and utc(contract.effective_at) > now)
            or (contract.expires_at is not None and utc(contract.expires_at) <= now)):
        return False
    master = db.get(Merchant, contract.master_merchant_id)
    return bool(master and master.status == "active" and master.id != merchant_id)


def binding_matches(binding, application, contract):
    return bool(binding and contract and binding.application_id == application.id
                and binding.merchant_id == application.merchant_id
                and binding.contract_id == contract.id
                and binding.environment == application.environment == "test")


def binding_active(db, binding, application, contract):
    return bool(binding_matches(binding, application, contract)
                and binding.status == "active" and binding.activated_at is not None
                and binding.activated_by and application.status == "active"
                and contract_eligible(db, contract, application.merchant_id))


def binding_payload(binding):
    """Only opaque identity and rehearsal state; never provider credentials."""
    return {
        "id": binding.id,
        "platform": binding.platform,
        "external_company_id": binding.external_company_id,
        "merchant_id": binding.merchant_id,
        "application_id": binding.application_id,
        "environment": binding.environment,
        "status": binding.status,
        "activated_at": utc(binding.activated_at).isoformat() if binding.activated_at else None,
        "execution_authorized": False,
        "live_enabled": False,
    }


def active_credential_management(db, application):
    binding = find_binding(db, application.id)
    if binding is None:
        return False
    contract = get_contract(db, application.merchant_id)
    return binding_active(db, binding, application, contract)
