"""Explicit test credentials only; no environment loading or live activation."""
from dataclasses import dataclass, field
from uuid import UUID

from .contracts import NEDBANK_PORTAL


@dataclass(frozen=True)
class IVeriTestConfig:
    certificate_id: str = field(repr=False)
    test_application_id: str = field(repr=False)
    portal: str = NEDBANK_PORTAL
    live_enabled: bool = False

    def __post_init__(self):
        if self.live_enabled is not False:
            raise ValueError("Live iVeri is disabled")
        if self.portal != NEDBANK_PORTAL:
            raise ValueError("Unapproved acquiring portal")
        for value in (self.certificate_id, self.test_application_id):
            if UUID(value).int == 0:
                raise ValueError("Nonzero identifier required")
