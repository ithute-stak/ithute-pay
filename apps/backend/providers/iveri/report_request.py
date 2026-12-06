"""Offline preparation of the documented Nedbank reconciliation download request.

No HTTP client, network operation, credential logging, or financial authority.
The Enterprise Developer Guide describes a SOAP 1.2 DownloadFile operation
with an escaped inner File command. This is request-shape preparation only;
the account-specific reporting permission and response schema are unverified.
"""
import re
from uuid import UUID
from xml.etree import ElementTree as ET

SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
IVERI = "http://iveri.com/"
RECON_PATH = "/iVeriWebService/Service.asmx"
CONTENT_TYPE = "application/soap+xml; charset=utf-8"


def _digits(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Invalid reporting identifier")
    return value


def _credential(value, maximum):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or not value.isascii() or not value.isprintable() or not value.strip()):
        raise ValueError("Invalid reporting credential format")
    return value


def prepare_recon_request(*, certificate_id, user_group, username, password,
                          acquirer, merchant_usn, cycle):
    """Serialize a Test-only command. Never return these bytes to a browser."""
    try:
        cert = UUID(str(certificate_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid certificate identifier") from None
    if not cert.int:
        raise ValueError("Invalid certificate identifier")
    fields = {
        "Gateway": "Nedbank",
        "CertificateID": "{" + str(cert).upper() + "}",
        "UserGroup": _digits(user_group, r"[0-9]{1,10}"),
        "UserName": _credential(username, 16),
        "Password": _credential(password, 32),
        "FileName": "Recon.zip",
        "AcquirerCycle": _digits(cycle, r"[0-9]{5,8}"),
        "Mode": "Test",
        "Acquirer": _digits(acquirer, r"[A-Za-z0-9]{3,32}"),
        "MerchantUsn": _digits(merchant_usn, r"[0-9]{5,20}"),
        "FileFormat": "XML",
    }
    inner = ET.Element("File", {"Command": "RECON"})
    for name, value in fields.items():
        ET.SubElement(inner, name).text = value
    root = ET.Element(f"{{{SOAP12}}}Envelope")
    ET.SubElement(root, f"{{{SOAP12}}}Header")
    body = ET.SubElement(root, f"{{{SOAP12}}}Body")
    download = ET.SubElement(body, f"{{{IVERI}}}DownloadFile")
    ET.SubElement(download, f"{{{IVERI}}}fileServiceCommand").text = ET.tostring(inner, encoding="unicode")
    wire = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    # Independent parse of both XML layers verifies escaping and exact scope.
    parsed = ET.fromstring(wire)
    node = parsed.find(f"{{{SOAP12}}}Body/{{{IVERI}}}DownloadFile/{{{IVERI}}}fileServiceCommand")
    command = ET.fromstring(node.text) if node is not None and node.text else None
    if (command is None or command.tag != "File" or command.attrib != {"Command":"RECON"}
            or len(command) != len(fields) or {child.tag: child.text for child in command} != fields):
        raise ValueError("Reporting request validation failed")
    return wire
