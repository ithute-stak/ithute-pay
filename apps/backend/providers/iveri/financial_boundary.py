"""iVeri remains non-posting until certified production evidence is implemented.

No setting, request flag or fixture can override these guards.
"""
import re


def is_iveri(value):
    return isinstance(value,str) and value.strip().casefold()=="iveri"


def reject_iveri_financial_effect(provider):
    if is_iveri(provider):
        raise ValueError("iVeri financial posting is disabled pending certified evidence")


def reject_iveri_journal_namespace(source_type, reference):
    # Prepared previews use the reserved iVeri namespace. They must never
    # be submitted to the generic ledger posting function.
    for value in (source_type, reference):
        if isinstance(value,str) and re.match(r"^iveri(?:$|[^a-z0-9])",value.strip().casefold()):
            raise ValueError("iVeri financial posting is disabled pending certified evidence")
