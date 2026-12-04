"""Run from apps/backend: python -m scripts.iveri_connectivity_probe --help."""
import argparse
from dataclasses import asdict
from getpass import getpass
import json
from providers.iveri.config import IVeriTestConfig
from providers.iveri.connectivity_probe import tls_probe, legacy_test_enquiry


def main():
    parser=argparse.ArgumentParser(description="Read-only iVeri connectivity diagnostic")
    parser.add_argument("--tls",action="store_true",help="Unauthenticated HTTPS HEAD probe")
    parser.add_argument("--legacy-test-enquiry",action="store_true",help="Explicit operator-only status enquiry")
    args=parser.parse_args()
    if args.tls==args.legacy_test_enquiry:
        parser.error("Choose exactly one diagnostic")
    if args.tls:
        result=tls_probe()
    else:
        if input("Confirm acquirer-approved TEST application and LEGACY authentication (type TEST LEGACY): ")!="TEST LEGACY":
            parser.error("Confirmation required")
        try:
            config=IVeriTestConfig(getpass("Test certificate ID: "),getpass("Test application ID: "))
            reference=getpass("Known test transaction reference: ")
            result=legacy_test_enquiry(config,reference=reference,operator_confirmed_test=True,legacy_confirmed=True)
        except (ValueError,TypeError):
            parser.error("Invalid test configuration or reference")
    print(json.dumps(asdict(result),sort_keys=True))
    return 0 if result.outcome in {"https_reachable","correlated_test_response"} else 1


if __name__=="__main__":
    raise SystemExit(main())
