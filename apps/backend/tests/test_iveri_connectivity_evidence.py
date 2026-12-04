import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from providers.iveri.connectivity_evidence import assess_connectivity_evidence, FLAGS

RECORD=Path(__file__).resolve().parents[3]/"docs/certification/iveri-connectivity-2026-12-04.json"
TODAY=date(2026,12,4)


def record():
    return json.loads(RECORD.read_text(encoding="utf-8"))


def test_actual_operator_record_is_transport_only():
    result=assess_connectivity_evidence(record(),today=TODAY)
    assert result["both_origins_reported"] is True
    assert result["independently_verified"] is False
    assert result["age_days"]==0
    assert all(result[key] is False for key in FLAGS)


@pytest.mark.parametrize("key",sorted(FLAGS))
def test_no_transport_to_certification_escalation(key):
    value=record()
    value[key]=True
    with pytest.raises(ValueError):
        assess_connectivity_evidence(value,today=TODAY)


def test_duplicate_origin_or_future_date_rejected():
    value=record()
    value["observations"].append(deepcopy(value["observations"][0]))
    with pytest.raises(ValueError):
        assess_connectivity_evidence(value,today=TODAY)
    with pytest.raises(ValueError):
        assess_connectivity_evidence(record(),today=date(2026,12,3))


def test_partial_evidence_does_not_claim_both_origins():
    value=record()
    value["observations"]=value["observations"][:1]
    assert assess_connectivity_evidence(value,today=TODAY)["both_origins_reported"] is False


@pytest.mark.parametrize("key,value",[("method","POST"),("http_status",True),("http_status",0),
    ("observed_at","2026-12-04T08:01:01"),("observed_at","2026-12-05T08:01:01Z")])
def test_malformed_observation(key,value):
    data=record()
    data["observations"][0][key]=value
    with pytest.raises(ValueError):
        assess_connectivity_evidence(data,today=TODAY)
