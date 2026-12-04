"""Offline certification harness. Never sends a request over the network.

One simulated Debit followed by one read-only TransactionStatus enquiry.
A reported approval is not payment proof, settlement, or posting authority.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import json
import re
import httpx
from .authentication import DigestCredentials
from .config import IVeriTestConfig
from .cards import CardToken, build_tokenized_cit, classify_debit
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH
from .status_verification import rehearse_status, MAX_RESPONSE, _unique

MAX_REHEARSAL_MINOR=100000


@dataclass(frozen=True)
class RehearsalResult:
    debit_outcome: str
    status_outcome: str
    outcome: str
    source: str="offline_fixture"
    retry_authorized: bool=False
    provider_certified: bool=False
    execution_authorized: bool=False
    posting_enabled: bool=False


def _debit_once(request, transport):
    from .cards import CardEvidence
    if type(transport) is not httpx.MockTransport:
        raise ValueError("Only offline mock transport is permitted")
    # Freeze canonical bytes before invoking any transport.
    body=json.dumps(request,separators=(",",":"),ensure_ascii=True).encode("ascii")
    try:
        with httpx.Client(transport=transport,trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(5)) as client:
            with client.stream("POST",NEDBANK_PORTAL+TRANSACTION_PATH,content=body,
                headers={"Content-Type":"application/json","Accept":"application/json","Accept-Encoding":"identity"}) as response:
                if response.status_code!=200 or response.headers.get("content-encoding","identity").lower()!="identity":
                    return CardEvidence("unknown")
                buffer=bytearray()
                for chunk in response.iter_bytes():
                    if len(buffer)+len(chunk)>MAX_RESPONSE:
                        return CardEvidence("unknown")
                    buffer.extend(chunk)
        payload=json.loads(buffer.decode("utf-8"),object_pairs_hook=_unique)
        return classify_debit(request,payload)
    except (httpx.HTTPError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return CardEvidence("unknown")


def rehearse_tokenized_debit(credentials, token, *, amount, reference, trace, now,
                             debit_transport, status_transport):
    if type(debit_transport) is not httpx.MockTransport or type(status_transport) is not httpx.MockTransport:
        raise ValueError("Only offline mock transports are permitted")
    if type(credentials) is not DigestCredentials or type(credentials.config) is not IVeriTestConfig:
        raise ValueError("Test credentials required")
    if type(token) is not CardToken or credentials.config.live_enabled is not False or credentials.config.portal!=NEDBANK_PORTAL:
        raise ValueError("Test token and approved portal required")
    if (not isinstance(now,datetime) or now.utcoffset() is None or now.timestamp()<0):
        raise ValueError("Timezone-aware test timestamp required")
    if (not isinstance(amount,Decimal) or not amount.is_finite()
            or not Decimal("0")<amount<=Decimal(MAX_REHEARSAL_MINOR)/100):
        raise ValueError("Rehearsal amount outside local limit")
    if any(not isinstance(v,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",v) for v in (reference,trace)):
        raise ValueError("Invalid rehearsal reference")
    if reference==trace:
        raise ValueError("Independent trace required")
    request=build_tokenized_cit(credentials.config,token,amount=amount,currency="LSL",reference=reference,trace=trace)
    debit=_debit_once(request,debit_transport)
    # An ambiguous or negative Debit never causes another Debit.
    status=rehearse_status(credentials,reference=reference,trace=trace,amount=amount,
        now=now,transport=status_transport,expected_request_id=debit.request_id)
    if debit.outcome=="reported_approved" and status.outcome=="unverified_reported_approval":
        outcome="consistent_fixture_approval"
    elif debit.outcome=="unknown" and status.outcome=="unverified_reported_approval":
        outcome="ambiguous_debit_status_review"
    else:
        outcome="review_required"
    return RehearsalResult(debit.outcome,status.outcome,outcome)
