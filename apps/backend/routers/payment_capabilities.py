"""Provider-neutral discovery, without widening tenant execution permissions."""
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session
from core.access_control import MerchantContext, merchant_context
from database.session import get_db
from services.payment_capabilities import payment_capabilities

router = APIRouter(prefix="/payments",tags=["Payment capabilities"])


@router.get("/capabilities")
def capabilities(response: Response, currency: str = Query(default="LSL",pattern=r"^[A-Z]{3}$"),
                 db: Session = Depends(get_db),ctx: MerchantContext = Depends(merchant_context)):
    scopes = set(ctx.api_key.scopes or [])
    if (scopes != {"payments:capabilities:read"} or ctx.application.environment != "test"
            or not ctx.api_key.prefix.startswith("ipb_test_")):
        raise HTTPException(403,"Explicit capability discovery scope required")
    response.headers["Cache-Control"] = "no-store"
    return payment_capabilities(db,currency=currency,environment=ctx.application.environment,
                                merchant_id=ctx.merchant.id,application_id=ctx.application.id)
