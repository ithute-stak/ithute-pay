"""Validate operator-reported transport evidence; never authorize processing."""
from datetime import date, datetime, timezone
from .contracts import NEDBANK_PORTAL, TRANSACTION_PATH

FLAGS={"authentication_verified","transaction_verified","execution_authorized","posting_enabled","live_enabled"}
FIELDS={"schema_version","provider","endpoint","observed_on","source","observations"}|FLAGS
ORIGINS={"server_host","ithutepay_container"}


def assess_connectivity_evidence(record, *, today):
    if (type(today) is not date or type(record) is not dict or set(record)!=FIELDS
            or type(record["schema_version"]) is not int or record["schema_version"]!=1
            or record["provider"]!="iveri" or record["endpoint"]!=NEDBANK_PORTAL+TRANSACTION_PATH
            or record["source"]!="operator_reported_terminal_output"
            or any(record[k] is not False for k in FLAGS)):
        raise ValueError("Invalid transport evidence")
    try:
        observed=date.fromisoformat(record["observed_on"])
        if observed.isoformat()!=record["observed_on"] or observed>today:
            raise ValueError("Invalid evidence date")
    except (TypeError,ValueError):
        raise ValueError("Invalid evidence date") from None
    rows=record["observations"]
    if type(rows) is not list or not 1<=len(rows)<=2:
        raise ValueError("Invalid observations")
    origins=set()
    for row in rows:
        if (type(row) is not dict or set(row)!={"origin","method","http_status","observed_at"}
                or type(row["origin"]) is not str or row["origin"] not in ORIGINS
                or row["origin"] in origins or row["method"]!="HEAD"
                or type(row["http_status"]) is not int or not 200<=row["http_status"]<=599):
            raise ValueError("Invalid transport observation")
        stamp=row["observed_at"]
        if stamp is not None:
            try:
                instant=datetime.fromisoformat(stamp)
                if instant.utcoffset() is None or instant.astimezone(timezone.utc).date()!=observed:
                    raise ValueError("Invalid observation timestamp")
            except (TypeError,ValueError):
                raise ValueError("Invalid observation timestamp") from None
        origins.add(row["origin"])
    return {"evidence_status":"operator_reported", "observed_on":observed.isoformat(),
            "reported_origins":sorted(origins),"both_origins_reported":origins==ORIGINS,
            "age_days":(today-observed).days,"independently_verified":False,
            **{k:False for k in FLAGS}}
