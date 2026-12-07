"""Exact-byte, command-scoped sandbox execution boundary.

This module deliberately cannot transmit financial commands over a real transport.
Digest wire-header formatting still requires acquirer confirmation. A fixture
response is not authorization to post, settle, retry or execute a real payment.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import re
from uuid import UUID

import httpx

from .authentication import DigestCredentials
from .cards import CardToken, build_tokenized_cit, classify_debit
from .contracts import (NEDBANK_PORTAL, TRANSACTION_PATH, MAX_RESPONSE, digest_token,
                        decode_response, unique_json_fields)
from .refunds import OriginalFixture, plan_refund, plan_authorisation_reversal, plan_void


@dataclass(frozen=True)
class PreparedCommand:
    command: str
    timestamp: str
    endpoint: str
    body: bytes = field(repr=False)
    digest: str = field(repr=False)
    body_sha256: str = field(repr=False)
    dispatch_enabled: bool = False


@dataclass(frozen=True)
class CommandEvidence:
    command: str
    outcome: str
    result_code: str | None = None
    source: str = "offline_fixture"
    retry_authorized: bool = False
    payment_verified: bool = False
    provider_certified: bool = False
    execution_authorized: bool = False
    posting_enabled: bool = False


def _request(credentials, command, *, token=None, original=None, merchant_id=None,
             amount=None, provider_cost=None, reference=None, trace=None):
    if type(credentials) is not DigestCredentials:
        raise ValueError("Validated sandbox credentials required")
    cfg=credentials.config
    if cfg.live_enabled is not False or cfg.portal!=NEDBANK_PORTAL:
        raise ValueError("Test-only gateway")
    if command in ("Debit","Credit"):
        if (not isinstance(amount,Decimal) or not amount.is_finite()
                or not Decimal("0")<amount<=Decimal("1000")):
            raise ValueError("Fixture principal outside local bounds")
        if any(not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",x)
               for x in (reference,trace)) or reference==trace:
            raise ValueError("Independent opaque reference and trace required")
    if command=="Debit":
        if type(token) is not CardToken or original is not None:
            raise ValueError("Synthetic token required")
        return build_tokenized_cit(cfg,token,amount=amount,currency="LSL",reference=reference,trace=trace)
    if type(original) is not OriginalFixture or token is not None:
        raise ValueError("Linked original fixture required")
    if command=="Credit":
        return plan_refund(cfg,original,merchant_id=merchant_id,amount=amount,
            provider_cost=provider_cost,reference=reference,trace=trace).request
    if command=="AuthorisationReversal":
        return plan_authorisation_reversal(cfg,original,merchant_id=merchant_id).request
    if command=="Void":
        return plan_void(cfg,original,merchant_id=merchant_id).request
    raise ValueError("Unsupported financial command")


def prepare_command(credentials, command, *, now, **terms):
    if not isinstance(now,datetime) or now.utcoffset() is None or now.timestamp()<0:
        raise ValueError("Timezone-aware timestamp required")
    request=_request(credentials,command,**terms)
    body=json.dumps(request,separators=(",",":"),ensure_ascii=True).encode("ascii")
    stamp=str(int(now.timestamp()))
    return PreparedCommand(command,stamp,NEDBANK_PORTAL+TRANSACTION_PATH,body,
        digest_token(credentials.secret,stamp,TRANSACTION_PATH,"",body),hashlib.sha256(body).hexdigest())


def _validated(credentials, prepared, now, terms):
    if (type(prepared) is not PreparedCommand or prepared.dispatch_enabled is not False
            or prepared.endpoint!=NEDBANK_PORTAL+TRANSACTION_PATH
            or not isinstance(now,datetime) or now.utcoffset() is None
            or not isinstance(prepared.timestamp,str) or not re.fullmatch(r"[0-9]{1,12}",prepared.timestamp)
            or type(prepared.body) is not bytes or len(prepared.body)>8192
            or not isinstance(prepared.digest,str) or not isinstance(prepared.body_sha256,str)):
        raise ValueError("Invalid command packet")
    age=now.timestamp()-int(prepared.timestamp)
    if not -5<=age<=60:
        raise ValueError("Stale command packet")
    expected=prepare_command(credentials,prepared.command,
        now=datetime.fromtimestamp(int(prepared.timestamp),tz=timezone.utc),**terms)
    if not all((hmac.compare_digest(prepared.body,expected.body),
                hmac.compare_digest(prepared.digest,expected.digest),
                hmac.compare_digest(prepared.body_sha256,expected.body_sha256))):
        raise ValueError("Command packet integrity mismatch")
    return json.loads(prepared.body,object_pairs_hook=unique_json_fields)


def _classify(request,response):
    sent=request["Transaction"]
    command=sent["Command"]
    if command=="Debit":
        evidence=classify_debit(request,response)
        return CommandEvidence(command,evidence.outcome,evidence.result_code)
    try:
        got=response["Transaction"]
        if (response["Version"]!="2.0" or response["Direction"]!="Response"
                or got["Command"]!=command or got["Mode"].lower()!="test"
                or UUID(got["ApplicationID"])!=UUID(sent["ApplicationID"])
                or not UUID(got["RequestID"]).int):
            return CommandEvidence(command,"correlation_mismatch")
        # Exact correlation to the linked original; no unverified generic approval.
        if command=="Credit":
            for key in ("Amount","MerchantReference","MerchantTrace"):
                if got[key]!=sent[key]:
                    return CommandEvidence(command,"correlation_mismatch")
            if got["Currency"]!="LSL" or UUID(got["TransactionIndex"])!=UUID(sent["TransactionIndex"]):
                return CommandEvidence(command,"correlation_mismatch")
        elif command=="AuthorisationReversal":
            if UUID(got["TransactionIndex"])!=UUID(sent["TransactionIndex"]):
                return CommandEvidence(command,"correlation_mismatch")
        elif command=="Void":
            if UUID(got["OriginalRequestID"])!=UUID(sent["OriginalRequestID"]):
                return CommandEvidence(command,"correlation_mismatch")
        result=got["Result"]
        code,status=result["Code"],result["Status"]
        if not isinstance(code,str) or not re.fullmatch(r"[0-9]{1,3}",code) or status not in ("-1","0","1"):
            return CommandEvidence(command,"unknown")
        return CommandEvidence(command,"reported_approved" if status==code=="0" else "review_required",code)
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return CommandEvidence(command,"unknown")


def execute_fixture(credentials, prepared, *, now, transport, **terms):
    """Single mock invocation; all uncertain and negative results require review."""
    if type(transport) is not httpx.MockTransport:
        raise ValueError("Only mock financial transport permitted")
    request=_validated(credentials,prepared,now,terms)
    try:
        with httpx.Client(transport=transport,trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(5)) as client:
            with client.stream("POST",prepared.endpoint,content=prepared.body,
                    headers={"Content-Type":"application/json","Accept":"application/json",
                             "Accept-Encoding":"identity"}) as response:
                if response.status_code!=200 or response.headers.get("content-encoding","identity").lower()!="identity":
                    return CommandEvidence(prepared.command,"unknown")
                raw=bytearray()
                for chunk in response.iter_bytes():
                    if len(raw)+len(chunk)>MAX_RESPONSE:
                        return CommandEvidence(prepared.command,"unknown")
                    raw.extend(chunk)
        payload=decode_response(raw,operation="Transaction")
        return _classify(request,payload)
    except (httpx.HTTPError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return CommandEvidence(prepared.command,"unknown")
