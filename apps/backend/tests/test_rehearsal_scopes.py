from routers.tenant_credentials import _safe_scopes


def test_exclusive_rehearsal_scopes():
    scopes=["payments:capabilities:read","payments:collections:test",
            "payments:customers:test","payments:batches:test","payments:refunds:test","payments:requests:test","payments:pos:test","payments:settlements:test","payments:lending:mpesa:test","payments:lending:mpesa:requests:test"]
    for scope in scopes:
        assert _safe_scopes({scope})
        assert not _safe_scopes({scope,"*"})
        assert not _safe_scopes({scope,"events:read"})
        for other in scopes:
            if other!=scope:
                assert not _safe_scopes({scope,other})
    assert _safe_scopes({"events:read","webhooks:read"})
    assert not _safe_scopes(set())
