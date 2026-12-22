"""Allowlisted laboratory operations; existing admin routes enforce execution policy."""
OPERATIONS = [
    {"name":"Gateway connectivity","path":"transport-probe","kind":"gateway","arguments":{"confirm_transport_only":True}},
    {"name":"Authentication rehearsal","path":"authentication-rehearsal","kind":"offline","arguments":{"expected_version":1,"confirm_offline_only":True}},
    {"name":"Synthetic transaction suite","path":"transaction-suite","kind":"offline","arguments":{"confirm_synthetic_only":True}},
    {"name":"Transaction status enquiry","path":"gateway-enquiry","kind":"gateway","arguments":{"expected_version":1,"reference":"","confirm_acquirer_test_application":False,"confirm_legacy_authentication":False,"confirm_readonly_only":False}},
    {"name":"PANToken","path":"tokenization-test","kind":"gateway","arguments":{"expected_version":1,"expiry":"","confirm_acquirer_test_application":False,"confirm_legacy_authentication":False,"confirm_acquirer_test_instrument":False,"retain_test_token":False}},
    {"name":"Debit certification (M1 test only)","path":"debit-certification-test","kind":"gateway","arguments":{"expected_version":1,"expiry":"","confirm_test_application":False,"confirm_legacy_authentication":False,"confirm_test_instrument":False,"confirm_lsl_test_debit":False}},
    {"name":"Debit certification status","path":"debit-certification-test/status","kind":"gateway","arguments":{"expected_version":1,"debit_audit_id":"","confirm_test_application":False,"confirm_legacy_authentication":False,"confirm_readonly_only":False}},
    {"name":"RECON XML preparation","path":"report-request-rehearsal","kind":"offline","arguments":{"expected_version":1,"acquirer_cycle":""}},
    {"name":"3DS enrollment (browser handoff)", "path":"3ds-enrollment", "kind":"gateway",
     "arguments":{"expected_version":1,"mpi":"bankserv","scenario":"frictionless",
                  "confirm_test_application":False,"confirm_mpi":False,"confirm_test_instrument":False}},
    {"name":"Tokenized debit (M1 non-3DS test)", "path":"token-debit-test", "kind":"gateway",
     "arguments":{"expected_version":1,"token_id":"","token_version":0,"confirm_non_3ds_cit":False,
                  "confirm_test_application":False,"confirm_legacy_authentication":False,
                  "confirm_test_instrument":False,"confirm_lsl_test_debit":False}},
]
