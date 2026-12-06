import base64
import io
import zipfile
import pytest

from providers.iveri.report_import import inspect_report, MAX_XML

XML = b'<V_XML Version="2.0" Direction="Response"><ReconXML Count="0" /></V_XML>'


def soap(raw=XML, name="Recon.xml", extra=False):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, raw)
        if extra:
            z.writestr("extra.xml", raw)
    encoded = base64.b64encode(buffer.getvalue()).decode()
    return (f'<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
            f'<soap:Body><DownloadFileResponse xmlns="http://iveri.com/">'
            f'<DownloadFileResult>{encoded}</DownloadFileResult></DownloadFileResponse>'
            f'</soap:Body></soap:Envelope>').encode()


def test_empty_recon_documented_shape():
    result = inspect_report(soap(), kind="recon")
    assert result.declared_count == 0
    assert result.outcome == "unverified_report"
    assert not result.posting_enabled
    assert len(result.fingerprint) == 64


@pytest.mark.parametrize("name", ["../Recon.xml", "/Recon.xml", "other.xml", "folder/Recon.xml"])
def test_unsafe_member(name):
    with pytest.raises(ValueError):
        inspect_report(soap(name=name), kind="recon")


def test_multiple_members():
    with pytest.raises(ValueError):
        inspect_report(soap(extra=True), kind="recon")


@pytest.mark.parametrize("raw", [b'<!DOCTYPE x>' + XML, b'invalid', XML.replace(b'Count="0"', b'Count="-1"'),
                                  XML.replace(b'Direction="Response"', b'Direction="Request"')])
def test_invalid_xml(raw):
    with pytest.raises(ValueError):
        inspect_report(soap(raw), kind="recon")


def test_expanded_limit():
    with pytest.raises(ValueError):
        inspect_report(soap(b'x' * (MAX_XML + 1)), kind="recon")


def test_history_envelope_only():
    result = inspect_report(soap(b'<V_XML Version="2.0" Direction="Response"/>',
                                 name="TransactionHistory.xml"), kind="history")
    assert result.declared_count is None
    assert not result.posting_enabled


def test_fixed_report_rehearsal_never_promotes_archive_to_evidence():
    from providers.iveri.report_import import fixed_report_rehearsal
    r = fixed_report_rehearsal()
    assert r["checks"] == {
        "empty_envelope": "unverified_only", "unknown_rows": "unverified_only",
        "count_conflict": "rejected", "wrong_filename": "rejected",
        "path_traversal": "rejected", "extra_member": "rejected",
        "xml_declaration": "rejected", "wrong_direction": "rejected",
    }
    assert r["source"] == "fixed_archive_fixtures"
    for key in ("native_schema_verified", "bank_authenticated", "rows_extracted",
                "settlement_verified", "persisted", "network_requested", "posting_enabled", "live_enabled"):
        assert r[key] is False
    assert r["blockers"] == ["nedbank_report_schema", "authenticated_redacted_sample",
                             "bank_approved_settlement_mapping"]


def test_fixed_report_rehearsal_fails_closed_if_inspector_regresses(monkeypatch):
    from providers.iveri import report_import
    monkeypatch.setattr(report_import, "inspect_report", lambda *a, **kw:
        report_import.ReportInspection("recon", "unused", 0, posting_enabled=True))
    with pytest.raises(ValueError, match="invariant"):
        report_import.fixed_report_rehearsal()


def test_recon_request_has_two_well_formed_xml_layers_and_fixed_test_scope():
    from xml.etree import ElementTree as ET
    from providers.iveri.report_request import prepare_recon_request, SOAP12, IVERI
    values=dict(certificate_id="11111111-1111-4111-8111-111111111111",
                user_group="00001", username="fixture<&", password="test&<>",
                acquirer="Nedbank", merchant_usn="0012345", cycle="00001")
    wire=prepare_recon_request(**values)
    outer=ET.fromstring(wire)
    assert outer.tag==f"{{{SOAP12}}}Envelope"
    inner=ET.fromstring(outer.find(f"{{{SOAP12}}}Body/{{{IVERI}}}DownloadFile/{{{IVERI}}}fileServiceCommand").text)
    assert inner.attrib=={"Command":"RECON"}
    assert {e.tag:e.text for e in inner}=={
        "Gateway":"Nedbank","CertificateID":"{11111111-1111-4111-8111-111111111111}",
        "UserGroup":"00001","UserName":"fixture<&","Password":"test&<>","FileName":"Recon.zip",
        "AcquirerCycle":"00001","Mode":"Test","Acquirer":"Nedbank","MerchantUsn":"0012345","FileFormat":"XML"}
    for key,value in (("cycle","123"),("user_group","abc"),("merchant_usn","1"),
                      ("acquirer","evil.example"),("username","\n"),("password","x\x00"),
                      ("certificate_id","00000000-0000-0000-0000-000000000000")):
        with pytest.raises(ValueError):
            prepare_recon_request(**{**values,key:value})
    with pytest.raises(TypeError):
        prepare_recon_request(**values,mode="Live")
