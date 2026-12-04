"""Cookie-authenticated quotation statements, never invoices or revenue."""
from datetime import date
from decimal import Decimal
from uuid import UUID
from typing import Literal
import csv
import io
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session
from database.models import User
from database.session import get_db
from core.access_control import get_current_active_user
from routers.tenant_portal import _financial_reporting_access
from routers.merchant_network_admin import _network_admin
from routers.iveri_settlements import ensure_scope
from providers.iveri.commission_reporting import commission_statement

router=APIRouter(tags=["iVeri quotation reports"])
PATH="/merchants/{merchant_id}/applications/{application_id}/iveri/commission-statement"


def statement_csv(report):
    output=io.StringIO(newline="")
    writer=csv.writer(output)
    writer.writerow(["OFFLINE QUOTATION PREVIEW - NOT AN INVOICE"])
    writer.writerow(["Quotation creation dates",report["starts_on"],report["ends_on"],"Africa/Maseru"])
    writer.writerow(["Currency","LSL","State basis","current"])
    writer.writerow(["Billable amount","0.00","Recognized revenue","0.00","Posting enabled","false"])
    writer.writerow(["Operation","Source ID","Quoted on","Current state","Principal LSL","Quoted provider cost LSL","Quoted commission LSL","Billable"])
    def money(minor):
        return format(Decimal(minor)/100,".2f")
    for row in report["lines"]:
        # UUID parsing prevents arbitrary spreadsheet formula strings in identifiers.
        writer.writerow([row["operation"],str(UUID(row["source_id"])),row["quoted_on"],row["state"],
            money(row["principal_minor"]),money(row["provider_cost_minor"]),money(row["commission_minor"]),"false"])
    return output.getvalue()


def statement_response(db,merchant_id,application_id,starts_on,ends_on,output):
    ensure_scope(db,merchant_id,application_id)
    try:
        report=commission_statement(db,merchant_id=merchant_id,application_id=application_id,
            starts_on=starts_on,ends_on=ends_on)
        if output=="csv":
            return Response(statement_csv(report),media_type="text/csv",
                headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
                    "Content-Disposition":'attachment; filename="iveri-quotation-preview.csv"'})
        return JSONResponse(report,headers={"Cache-Control":"no-store"})
    except (ValueError,OverflowError):
        raise HTTPException(422,"Invalid period or inconsistent quotation history") from None


@router.get("/tenant-portal"+PATH)
def merchant_statement(merchant_id: UUID,application_id: UUID,starts_on: date,ends_on: date,
                       output: Literal["json","csv"]=Query("json"),
                       db: Session=Depends(get_db),user: User=Depends(get_current_active_user)):
    mid,aid=str(merchant_id),str(application_id)
    _financial_reporting_access(db,user,mid)
    return statement_response(db,mid,aid,starts_on,ends_on,output)


@router.get("/admin"+PATH)
def admin_statement(merchant_id: UUID,application_id: UUID,starts_on: date,ends_on: date,
                    output: Literal["json","csv"]=Query("json"),
                    db: Session=Depends(get_db),user: User=Depends(_network_admin)):
    return statement_response(db,str(merchant_id),str(application_id),starts_on,ends_on,output)
