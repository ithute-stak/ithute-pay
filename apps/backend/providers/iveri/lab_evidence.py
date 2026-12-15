"""Safe diagnostic projection, not a verbatim gateway response."""
import re
from uuid import UUID

def project_gateway_result(payload):
    if not isinstance(payload, dict):
        return {"format": "unrecognized"}
    evidence = {}
    for key, allowed in (("Version", ("2.0",)), ("Direction", ("Request", "Response"))):
        if payload.get(key) in allowed:
            evidence[key] = payload[key]
    def result_fields(value):
        if not isinstance(value, dict):
            return {}
        out = {}
        for key in ("Code", "Status"):
            v = value.get(key)
            if isinstance(v, str) and re.fullmatch(r"-?[0-9]{1,4}", v):
                out[key] = v
        v = value.get("RequestID")
        if isinstance(v, str) and len(v) <= 38:
            try:
                out["RequestID"] = str(UUID(v))
            except ValueError:
                pass
        description = value.get("Description")
        if isinstance(description, str):
            out["DescriptionSignals"] = [word for word in ("certificate", "application", "authentication", "permission", "expiry", "invalid", "test") if word in description.lower()]
        return out
    if "Result" in payload:
        evidence["Result"] = result_fields(payload["Result"])
    for key in ("Enquiry", "Transaction"):
        if isinstance(payload.get(key), dict):
            evidence[key] = {"Result": result_fields(payload[key].get("Result"))}
    return evidence
