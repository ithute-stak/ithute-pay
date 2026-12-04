"""Internal fixture registration, never hardware authentication or payment dispatch."""
import re
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from database.models import CardPOSTerminal, CardPOSSale
from providers.iveri.pricing import quote
from .collection_drafts import _scope
from .payment_tokens import _revision


def _identifier(value,limit=64):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,%d}"%limit,value):
        raise ValueError("Invalid POS identifier")


def register_terminal_fixture(db, *, merchant_id, application_id, device_make, device_model, device_serial, terminal_code):
    for value in (device_make,device_model,device_serial):
        _identifier(value)
    _identifier(terminal_code,8)
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    revision,_=_revision(db,merchant_id,application_id)
    terms=dict(application_id=application_id,device_make=device_make.upper(),
        device_model=device_model,device_serial=device_serial.upper(),
        terminal_code=terminal_code.upper(),credential_revision=revision)
    lookup=select(CardPOSTerminal).where(CardPOSTerminal.device_make==terms["device_make"],
        CardPOSTerminal.device_serial==terms["device_serial"])
    row=db.scalar(lookup)
    if row is None:
        try:
            with db.begin_nested():
                row=CardPOSTerminal(**terms);db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Terminal identity conflict") from None
    if row.state!="fixture" or any(getattr(row,k)!=v for k,v in terms.items()):
        raise ValueError("Terminal unavailable or conflicting")
    return row


def _owned(db,merchant_id,application_id,terminal_id):
    row=db.scalar(select(CardPOSTerminal).where(CardPOSTerminal.id==terminal_id,
        CardPOSTerminal.application_id==application_id,
        CardPOSTerminal.application_id.in_(_scope(merchant_id,application_id))
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ValueError("Unavailable terminal")
    return row


def revoke_terminal(db, *, merchant_id, application_id, terminal_id, expected_version):
    row=_owned(db,merchant_id,application_id,terminal_id)
    if type(expected_version) is not int or row.version!=expected_version or row.state!="fixture":
        raise ValueError("Terminal version or state conflict")
    row.state="revoked";row.version+=1;db.flush()
    return row


def prepare_sale(db, *, merchant_id, application_id, terminal_id, key, reference, amount_minor):
    _identifier(key);_identifier(reference)
    if type(amount_minor) is not int or not 1<=amount_minor<=9999999999:
        raise ValueError("Invalid sale amount")
    if db.scalar(_scope(merchant_id,application_id)) is None:
        raise ValueError("Unavailable test application")
    revision,_=_revision(db,merchant_id,application_id)
    terminal=_owned(db,merchant_id,application_id,terminal_id)
    if terminal.state!="fixture" or terminal.credential_revision!=revision:
        raise ValueError("Terminal no longer eligible")
    lookup=select(CardPOSSale).where(CardPOSSale.terminal_id==terminal.id,CardPOSSale.idempotency_key==key)
    row=db.scalar(lookup)
    terms=dict(reference=reference,amount_minor=amount_minor,terminal_version=terminal.version,credential_revision=revision)
    if row is None:
        try:
            with db.begin_nested():
                row=CardPOSSale(terminal_id=terminal.id,idempotency_key=key,**terms)
                db.add(row);db.flush()
        except IntegrityError:
            row=db.scalar(lookup)
            if row is None:
                raise ValueError("Conflicting POS reference") from None
    if any(getattr(row,k)!=v for k,v in terms.items()):
        raise ValueError("Conflicting POS sale terms")
    return row


def preview_pos_fee(row, *, provider_cost_minor):
    if type(provider_cost_minor) is not int or not 0<=provider_cost_minor<=9999999999:
        raise ValueError("Invalid synthetic provider cost")
    fees=quote("pos",Decimal(row.amount_minor)/100,Decimal(provider_cost_minor)/100)
    return {"sale_id":row.id,"commission_minor":int(fees.commission*100),
            "provider_cost_minor":provider_cost_minor,"merchant_net_minor":int(fees.merchant_net*100),
            "pricing_source":"standard_offline_preview","device_certified":False,
            "dispatch_enabled":False,"posting_enabled":False,"execution_authorized":False}
