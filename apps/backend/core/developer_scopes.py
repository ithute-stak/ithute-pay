"""Shared developer API scope and route identifiers."""
LENDING_MPESA_REQUEST_SCOPE = "payments:lending:mpesa:requests:test"
LENDING_MPESA_SCOPE = "payments:lending:mpesa:test"
RECOVERY_SCOPE = "payments:recovery:read"
RECOVERY_PATH = "/api/v1/developer/payment-recovery"

# Shared by staged key issuance, activation review and runtime authorization.
LENDING_READ_SCOPES = frozenset({"events:read", "webhooks:read"})
LENDING_EXCLUSIVE_SCOPES = frozenset({
    "payments:capabilities:read", "payments:collections:test", "payments:customers:test",
    "payments:batches:test", "payments:refunds:test", "payments:requests:test",
    "payments:pos:test", "payments:settlements:test", "payments:disbursements:test",
    "payments:disbursements:submit:test", RECOVERY_SCOPE, LENDING_MPESA_SCOPE, LENDING_MPESA_REQUEST_SCOPE,
})
SAFE_TEST_SCOPES = LENDING_READ_SCOPES | LENDING_EXCLUSIVE_SCOPES


def safe_test_scopes(scopes):
    return bool(scopes) and (
        scopes.issubset(LENDING_READ_SCOPES)
        or (len(scopes) == 1 and scopes.issubset(LENDING_EXCLUSIVE_SCOPES))
    )
