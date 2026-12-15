import json
from providers.iveri.lab_evidence import project_gateway_result

def test_nested_status_projection():
    result = project_gateway_result({"Version":"2.0","Direction":"Response",
        "Enquiry":{"Command":"TransactionStatus","TransactionStatus":{"Result":{
            "Code":"255","Status":"-1","Description":"Certificate and Application rejected"}}}})
    assert result["Enquiry"]["TransactionStatus"]["Result"] == {
        "Code":"255","Status":"-1","DescriptionSignals":["certificate","application"]}

def test_sensitive_fields_never_exported():
    secret = "secret-fixture-value"
    result = project_gateway_result({"Transaction":{"PAN":secret,"CVV":secret,
        "Token":secret,"Digest":secret,"UnknownField":secret,"Result":{"Description":secret}}})
    assert secret not in json.dumps(result)
    assert result["Transaction"]["PAN"] == "[REDACTED]"
    assert "UnknownField" not in result["Transaction"]

def test_malformed_values_and_non_object():
    assert project_gateway_result([]) == {"format":"unrecognized"}
    assert project_gateway_result({"Result":{"Code":"not numeric","RequestID":"invalid"}}) == {"Result":{}}
