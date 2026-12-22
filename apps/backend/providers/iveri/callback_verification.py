"""Opt-in signed sandbox returns. No payment authority.

The flat RS256 contract must be confirmed by the acquirer before activation.
The key is a pinned callback public key, never a merchant Certificate ID.
"""
from datetime import timezone, timedelta
import json

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.exceptions import UnsupportedAlgorithm

from .three_ds import inspect_untrusted_result

REQUIRED = ("ApplicationID", "MerchantReference", "Amount", "Currency", "ResultCode")
EVIDENCE = ("ElectronicCommerceIndicator", "ThreeDSecure_TransactionStatus",
            "ThreeDSecure_PAResStatus", "ThreeDSecure_DSTransID", "ThreeDSecure_ProtocolVersion",
            "CardHolderAuthenticationData", "CardHolderAuthenticationID", "ThreeDSecure_RequestID",
            "ThreeDSecure_ServerTransID", "ThreeDSecure_AuthenticationType", "ThreeDSecure_VEResEnrolled")


def trust(settings):
    issuer = settings.IVERI_SANDBOX_JWT_ISSUER.strip()
    audience = settings.IVERI_SANDBOX_JWT_AUDIENCE.strip()
    if not issuer or not audience or not settings.IVERI_SANDBOX_JWT_CONTRACT_CONFIRMED:
        raise ValueError("Callback contract unavailable")
    try:
        key = serialization.load_pem_public_key(settings.IVERI_SANDBOX_JWT_PUBLIC_KEY.encode("ascii"))
    except (TypeError, ValueError, UnsupportedAlgorithm):
        raise ValueError("Callback key unavailable") from None
    if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
        raise ValueError("Invalid callback key")
    return key, issuer, audience


def _unique(pairs):
    if len({name.casefold() for name, _ in pairs}) != len(pairs):
        raise ValueError("Ambiguous JWT")
    return dict(pairs)


def verify(form, fields, settings, created):
    key, issuer, audience = trust(settings)
    token = fields.get("JWT")
    if not isinstance(token, str) or not token.isascii() or not 0 < len(token) <= 16384:
        raise ValueError("Missing signed return")
    try:
        header = jwt.get_unverified_header(token)
        if set(header) - {"alg", "typ", "kid"} or header.get("typ", "JWT") != "JWT":
            raise ValueError()
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=issuer,
                            options={"require": ["iat", "exp", "aud", "iss", *REQUIRED],
                                     "strict_aud": True})
        for part in token.split(".")[:2]:
            json.loads(jwt.utils.base64url_decode(part.encode("ascii")), object_pairs_hook=_unique)
        if (type(claims["iat"]) is not int or type(claims["exp"]) is not int
                or claims["iat"] < int(created.timestamp())
                or not 0 < claims["exp"] - claims["iat"] <= 600):
            raise ValueError()
        for name in (*REQUIRED, *EVIDENCE):
            if name in claims or name in fields:
                if not isinstance(claims.get(name), str) or fields.get(name) != claims[name]:
                    raise ValueError()
        if any(claims[name] != form.fields[name] for name in REQUIRED[:-1]):
            raise ValueError()
        statuses = [claims[k] for k in ("ThreeDSecure_TransactionStatus", "ThreeDSecure_PAResStatus")
                    if k in claims]
        if not statuses or len(set(statuses)) != 1:
            raise ValueError()
        if statuses[0] != "Y" or claims["ResultCode"] != "0":
            return {"outcome": "not_authenticated", "signature_verified": True,
                    "authentication_verified": False, "debit_authorized": False}
        if inspect_untrusted_result(form, claims).outcome != "unverified_shape":
            raise ValueError()
    except (jwt.PyJWTError, TypeError, OverflowError, ValueError, RecursionError, KeyError):
        raise ValueError("Invalid signed return") from None
    return {"outcome": "sandbox_authenticated", "signature_verified": True,
            "authentication_verified": True, "debit_authorized": False}


def issued_at(audit, now, mpi):
    created = audit.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    meta = audit.metadata_json
    if (meta["outcome"] != "issued" or meta["environment"] != "sandbox"
            or meta["mpi"] != mpi or not timedelta(0) <= now-created < timedelta(minutes=10)):
        raise ValueError("Expired or consumed enrollment")
    return created
