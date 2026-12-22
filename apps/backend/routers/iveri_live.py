"""Administrator-only iVeri production diagnostics. No card or credential input."""
from html import escape
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import Application, Merchant
from database.models.iveri import IVeriEnvironmentProfile
from database.session import get_db
from providers.iveri.environment_profiles import summary
from providers.iveri.live_authorization import local_controls
from routers.merchant_network_admin import _network_admin

router = APIRouter()

LABELS = {
    "dedicated_encryption_key": "Local encryption key",
    "staged_profile": "Production profile saved",
    "scope_bound_envelope": "Merchant and application match",
    "credential_format": "Credential format",
    "live_identity": "Independent live ID and Legacy certificate match",
    "collection_policy": "LSL collection scope and limit",
    "requested_products": "Products requested",
    "callback_registration": "Callback URL saved",
    "three_ds_return_registration": "3DS return URL saved",
    "reporting_configuration": "Reporting settings",
    "transaction_limit": "Transaction limit",
}


def render_card(merchant, application, assessment):
    if assessment["environment"] != "production":
        raise ValueError("Production only")
    path = (f"/api/v1/admin/iveri/merchants/{UUID(str(merchant.id))}"
            f"/applications/{UUID(str(application.id))}/environment-profiles/production/transport-probe")
    checks = []
    for key, label in LABELS.items():
        state = assessment["local_checks"].get(key)
        status = {"pass": "Passed", "not_configured": "Not set"}.get(state, "Blocked")
        checks.append(f'<li>{label}<strong class="{"good" if status == "Passed" else "wait"}">{status}</strong></li>')
    return f"""<article>
<h2>{escape(merchant.name)} / {escape(application.name)}</h2>
<p>Local configuration · version {int(assessment['version'])}</p>
<ul>{''.join(checks)}</ul>
<h3>Bank verification</h3>
<p>Merchant activation, 3DS policy and live authentication remain unverified here.
A local check cannot certify an account.</p>
<button type="button" data-path="{path}">Check shared gateway connectivity</button>
<p role="status">Sends a HEAD request without credentials or card data. Logged once per available attempt.</p>
</article>"""


@router.get("/iveri-live", include_in_schema=False)
def readiness(db: Session = Depends(get_db), user=Depends(_network_admin)):
    p = IVeriEnvironmentProfile
    rows = db.execute(select(p, Application, Merchant)
        .join(Application, Application.id == p.application_id)
        .join(Merchant, Merchant.id == Application.merchant_id)
        .where(p.environment == "production", p.state == "staged",
               Application.environment == "live", Application.status == "active",
               Merchant.status == "active")
        .order_by(Merchant.name, Application.name)).all()
    def card(row, app, merchant):
        assessment = summary(row, "production", str(merchant.id))
        assessment["local_checks"].update(local_controls(row, merchant.id, app.id))
        return render_card(merchant, app, assessment)

    cards = "".join(card(row, a, m) for row, a, m in rows)
    return HTMLResponse(PAGE.replace("__CARDS__", cards or "<p>No staged production profiles.</p>"),
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
                 "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                 "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
                 "frame-ancestors 'none'; form-action 'none'"})


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>iPay · iVeri production readiness</title>
<style>
body{margin:0;background:#f4f6fa;color:#17263d;font:15px/1.55 system-ui}
main{max-width:760px;margin:auto;padding:24px 16px}
h1,h2,h3{line-height:1.2}h2{font-size:19px;overflow-wrap:anywhere}
header,article{padding:22px;margin:16px 0;border:1px solid #dde5ed;background:white;border-radius:16px}
header{background:#101e32;color:white}small{color:#ffdb99;font-weight:700;letter-spacing:.08em}
ul{padding:0}li{display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid #edf1f5;padding:9px 0}
strong{white-space:nowrap}.good,a{color:#096459}.wait{color:#854100}
button{padding:12px;color:white;background:#075d64;cursor:pointer;border:none;border-radius:8px;font:inherit}
button:disabled{opacity:.55}article p{color:#465971}
</style>
<main><a href="/iveri-test">← Sandbox laboratory</a>
<header><small>iPAY / PRODUCTION · DIAGNOSTICS ONLY</small>
<h1>iVeri production readiness</h1>
No payments, tokenization or account activation can be initiated here.</header>
__CARDS__</main>
<script>
for(const button of document.querySelectorAll('button[data-path]')){
 button.onclick=async()=>{
  const out=button.nextElementSibling;
  button.disabled=true;
  out.textContent='Checking connectivity…';
  try{
   const csrf=decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('ipb_csrf='))?.slice(9)||'');
   if(!csrf){out.textContent='Sign in again through the sandbox laboratory.';return;}
   const response=await fetch(button.dataset.path,{method:'POST',credentials:'same-origin',redirect:'error',
     headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
     body:JSON.stringify({confirm_transport_only:true})});
   if(response.status===429){out.textContent='Please wait one minute before another check.';return;}
   if(!response.ok)throw Error();
   const data=await response.json();
   if(data.environment!=='production'||data.method!=='HEAD'||data.shared_gateway!==true)throw Error();
   out.textContent=data.transport_reachable===true&&Number.isInteger(data.http_status)
    ?'HTTPS reached the shared gateway (HTTP '+data.http_status+'). Authentication and payment permissions remain unverified.'
    :'Gateway connectivity was not confirmed.';
  }catch{out.textContent='Check failed. Verify your administrator session and try again.';}
  finally{button.disabled=false;}
 };
}
</script></html>"""
