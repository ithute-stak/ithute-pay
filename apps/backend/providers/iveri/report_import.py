"""Bounded offline SOAP report inspection. No extraction, transport or posting."""
import base64
import hashlib
import io
import re
import stat
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

MAX_XML = 8 * 1024 * 1024
MAX_ZIP = 2 * 1024 * 1024
MAX_SOAP = 3 * 1024 * 1024
NAMES = {"recon": "Recon.xml", "history": "TransactionHistory.xml"}
SOAP = {"http://schemas.xmlsoap.org/soap/envelope/", "http://www.w3.org/2003/05/soap-envelope"}


@dataclass(frozen=True)
class ReportInspection:
    kind: str
    fingerprint: str = field(repr=False)
    declared_count: int | None
    outcome: str = "unverified_report"
    posting_enabled: bool = False


def _parse(raw: bytes):
    text = raw.decode("utf-8-sig")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("XML declarations prohibited")
    return ET.fromstring(text)


def inspect_report(body: bytes, *, kind: str) -> ReportInspection:
    if kind not in NAMES or not isinstance(body, bytes) or not 0 < len(body) <= MAX_SOAP:
        raise ValueError("Unsupported report or size")
    try:
        root = _parse(body)
        namespace = root.tag.split("}")[0].removeprefix("{")
        if namespace not in SOAP or root.tag != "{" + namespace + "}Envelope":
            raise ValueError("Invalid SOAP envelope")
        bodies = root.findall("{" + namespace + "}Body")
        if len(bodies) != 1 or len(bodies[0]) != 1:
            raise ValueError("Ambiguous SOAP body")
        response = bodies[0][0]
        if response.tag != "{http://iveri.com/}DownloadFileResponse":
            raise ValueError("Unexpected SOAP response")
        nodes = response.findall("{http://iveri.com/}DownloadFileResult")
        if len(nodes) != 1 or len(nodes[0]) or not nodes[0].text:
            raise ValueError("Missing archive")
        archive = base64.b64decode(re.sub(r"[ \t\r\n]", "", nodes[0].text), validate=True)
        if not 0 < len(archive) <= MAX_ZIP:
            raise ValueError("Archive size exceeded")
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            members = z.infolist()
            if len(members) != 1:
                raise ValueError("Unexpected archive members")
            member = members[0]
            if (member.filename != NAMES[kind] or member.is_dir()
                    or stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1
                    or member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                    or not 0 < member.file_size <= MAX_XML):
                raise ValueError("Unsafe archive member")
            with z.open(member) as stream:
                raw = stream.read(MAX_XML + 1)
            if len(raw) != member.file_size or len(raw) > MAX_XML:
                raise ValueError("Invalid expanded size")
        report = _parse(raw)
        if report.tag != "V_XML" or report.get("Version") != "2.0" or report.get("Direction") != "Response":
            raise ValueError("Invalid report envelope")
        count = None
        if kind == "recon":
            if len(report) != 1 or report[0].tag != "ReconXML":
                raise ValueError("Unexpected reconciliation structure")
            value = report[0].get("Count", "")
            if not re.fullmatch(r"[0-9]{1,8}", value):
                raise ValueError("Invalid declared count")
            count = int(value)
            if count == 0 and len(report[0]):
                raise ValueError("Empty report count conflicts with content")
        return ReportInspection(kind, hashlib.sha256(raw).hexdigest(), count)
    except (ET.ParseError, zipfile.BadZipFile, RuntimeError, OSError, EOFError, UnicodeError, ValueError):
        raise ValueError("Invalid or unsupported report archive") from None


def fixed_report_rehearsal() -> dict:
    """Run only server-generated fixtures; no external input, rows or evidence."""
    empty = b'<V_XML Version="2.0" Direction="Response"><ReconXML Count="0"/></V_XML>'
    # This is deliberately not a claim about the bank's nonempty row schema.
    unknown = empty.replace(b'Count="0"/>', b'Count="1"><UnknownFixture/></ReconXML>')
    conflicting = empty.replace(b'Count="0"/>', b'Count="0"><UnknownFixture/></ReconXML>')

    def envelope(raw, name="Recon.xml", extra=False):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name, raw)
            if extra:
                archive.writestr("extra.xml", raw)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
                '<soap:Body><DownloadFileResponse xmlns="http://iveri.com/">'
                f'<DownloadFileResult>{encoded}</DownloadFileResult></DownloadFileResponse>'
                '</soap:Body></soap:Envelope>').encode("ascii")

    checks = {}
    for key, raw, count in (("empty_envelope", empty, 0), ("unknown_rows", unknown, 1)):
        result = inspect_report(envelope(raw), kind="recon")
        if (result.declared_count != count or result.outcome != "unverified_report"
                or result.posting_enabled is not False or result.kind != "recon"):
            raise ValueError("Report rehearsal invariant violated")
        checks[key] = "unverified_only"

    for key, body in (
        ("count_conflict", envelope(conflicting)),
        ("wrong_filename", envelope(empty, name="TransactionHistory.xml")),
        ("path_traversal", envelope(empty, name="../Recon.xml")),
        ("extra_member", envelope(empty, extra=True)),
        ("xml_declaration", envelope(b'<!DOCTYPE x>' + empty)),
        ("wrong_direction", envelope(empty.replace(b'Response', b'Request'))),
    ):
        try:
            inspect_report(body, kind="recon")
        except ValueError:
            checks[key] = "rejected"
        else:
            raise ValueError("Report rehearsal invariant violated")

    return {"schema_version": 1, "environment": "sandbox", "source": "fixed_archive_fixtures",
            "checks": checks, "native_schema_verified": False, "bank_authenticated": False,
            "rows_extracted": False, "settlement_verified": False, "persisted": False,
            "network_requested": False, "posting_enabled": False, "live_enabled": False,
            "blockers": ["nedbank_report_schema", "authenticated_redacted_sample",
                         "bank_approved_settlement_mapping"]}
