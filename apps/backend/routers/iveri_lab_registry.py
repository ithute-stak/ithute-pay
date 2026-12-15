"""Allowlisted laboratory operations; existing admin routes enforce execution policy."""
OPERATIONS = [
    {"name":"Gateway connectivity","path":"transport-probe","kind":"gateway","arguments":{"confirm_transport_only":True}},
    {"name":"Authentication rehearsal","path":"authentication-rehearsal","kind":"offline","arguments":{"expected_version":1,"confirm_offline_only":True}},
    {"name":"Synthetic transaction suite","path":"transaction-suite","kind":"offline","arguments":{"confirm_synthetic_only":True}},
    {"name":"Transaction status enquiry","path":"gateway-enquiry","kind":"gateway","arguments":{"expected_version":1,"reference":"","confirm_acquirer_test_application":False,"confirm_legacy_authentication":False,"confirm_readonly_only":False}},
    {"name":"PANToken","path":"tokenization-test","kind":"gateway","arguments":{"expected_version":1,"expiry":"","confirm_acquirer_test_application":False,"confirm_legacy_authentication":False,"confirm_acquirer_test_instrument":False,"retain_test_token":False}},
]
