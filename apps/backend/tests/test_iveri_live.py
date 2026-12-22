from types import SimpleNamespace
from uuid import uuid4

import unittest

from routers.iveri_live import render_card


def test_production_card_is_minimal():
    merchant = SimpleNamespace(id=str(uuid4()), name="<script>bad()</script>")
    app = SimpleNamespace(id=str(uuid4()), name="Live")
    summary = dict(environment="production", version=1, local_checks={"staged_profile":"pass"},
                   certificate_id="private-value", reporting="private-value", authentication_verified=True)
    card = render_card(merchant, app, summary)
    assert "private-value" not in card and "<script>" not in card
    assert "Passed" in card and "Blocked" in card
    assert "remain unverified" in card
    assert "/environment-profiles/production/transport-probe" in card
    assert card.count("<button") == 1
    with unittest.TestCase().assertRaises(ValueError):
        render_card(merchant, app, dict(summary, environment="sandbox"))
