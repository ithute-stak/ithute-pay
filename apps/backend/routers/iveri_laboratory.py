"""Browser laboratory shell. No credentials or merchant data embedded."""
import json
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session
from database.session import get_db
from database.models import Application, Merchant
from database.models.iveri import IVeriEnvironmentProfile
from routers.merchant_network_admin import _network_admin
from fastapi.responses import HTMLResponse, JSONResponse
from routers.iveri_lab_registry import OPERATIONS

router = APIRouter()

@router.get("/iveri-test/profiles", include_in_schema=False)
def laboratory_profiles(db: Session = Depends(get_db), user=Depends(_network_admin)):
    rows = db.execute(select(IVeriEnvironmentProfile, Application, Merchant)
        .join(Application, Application.id == IVeriEnvironmentProfile.application_id)
        .join(Merchant, Merchant.id == Application.merchant_id)
        .where(IVeriEnvironmentProfile.environment == "sandbox",
               IVeriEnvironmentProfile.state == "staged", Application.environment == "test")
        .order_by(Merchant.name, Application.name).limit(100)).all()
    return JSONResponse({"profiles": [{"merchant_id": str(m.id), "application_id": str(a.id),
        "merchant": m.name, "application": a.name, "version": p.version}
        for p, a, m in rows]}, headers={"Cache-Control": "no-store"})

@router.get("/iveri-test", include_in_schema=False)
def laboratory():
    page = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IthutePay | iVeri Laboratory</title>
<style> *{box-sizing:border-box}body{margin:0;background:#eef3f8;color:#15263b;font:15px system-ui}header{background:#10283d;color:white;padding:24px}main{display:grid;grid-template-columns:3fr 2fr;gap:20px;padding:24px}section{background:white;border:1px solid #d7e0ea;border-radius:14px;padding:20px;min-width:0}label{display:block;margin:14px 0 5px}input,select,textarea,button{font:inherit;width:100%;padding:10px;border:1px solid #bdcbd8;border-radius:8px}button{background:#087e8b;color:white;cursor:pointer;margin-top:12px}pre{background:#10283d;color:#bce4ff;padding:16px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere;min-height:120px}textarea{font-family:monospace;min-height:240px}@media(max-width:800px){main{grid-template-columns:1fr}}</style>
<header><h1>iVeri API Laboratory</h1>Sandbox only · Existing administrator authorization required</header><main><section><h2>Execution evidence</h2><p>Internal API request and response, not raw gateway wire data.</p><label for="history">Execution history</label><select id="history"><option value="">No executions yet</option></select><h3>Internal API request</h3><pre id="request">No test executed</pre><h3>Internal API response</h3><pre id="response">Awaiting execution</pre><h3>Gateway request (allowlisted)</h3><pre id="wireRequest">Not captured</pre><button id="copyRequest">Copy gateway request</button><h3>Gateway response (allowlisted)</h3><pre id="wireResponse">Not captured</pre><button id="copyResponse">Copy gateway response</button><button id="export">Export session JSON</button></section><section><h2>Test arguments</h2><label for="merchant">Internal merchant ID</label><input id="merchant" autocomplete="off"><label for="application">Internal application ID</label><input id="application" autocomplete="off"><label for="token">Administrator access token (memory only)</label><input id="token" type="password" autocomplete="off"><button id="load">Load configured sandbox applications</button><label for="profile">Sandbox application</label><select id="profile"><option value="">Load applications first</option></select><label for="operation">Operation</label><select id="operation"></select><p id="kind"></p><label for="args">Arguments (JSON)</label><textarea id="args"></textarea><button id="run">Run selected test</button><button id="sequence">Run readiness sequence</button><p>Readiness sequence: connectivity, offline authentication, synthetic suite. Financial and token tests remain individually confirmed.</p><p id="status" role="status"></p></section></main>
<script>
const operations=__OPERATIONS__;
const $=id=>document.getElementById(id), history=[];
let profiles=[], version=1;
operations.forEach((op,i)=>{const el=document.createElement('option');el.value=i;el.textContent=op.name;$('operation').append(el)});
function select(){const op=operations[Number($('operation').value)];$('args').value=JSON.stringify({...op.arguments,...('expected_version' in op.arguments?{expected_version:version}:{})},null,2);$('kind').textContent=op.kind==='gateway'?'Gateway test — explicit confirmation required':'Offline rehearsal';}
$('operation').onchange=select;select();
$('profile').onchange=()=>{const p=profiles[Number($('profile').value)];if(!p||$('profile').value==='')return;$('merchant').value=p.merchant_id;$('application').value=p.application_id;version=p.version;select();};
$('load').onclick=async()=>{if(!$('token').value){$('status').textContent='Administrator token required';return;}try{const r=await fetch('/iveri-test/profiles',{credentials:'omit',headers:{Authorization:'Bearer '+$('token').value}});if(!r.ok)throw Error('HTTP '+r.status);profiles=(await r.json()).profiles;$('profile').replaceChildren();const placeholder=document.createElement('option');placeholder.value='';placeholder.textContent='Select sandbox application';$('profile').append(placeholder);profiles.forEach((p,i)=>{const o=document.createElement('option');o.value=i;o.textContent=p.merchant+' / '+p.application+' (v'+p.version+')';$('profile').append(o)});if(profiles.length===1){$('profile').value='0';$('profile').onchange();}$('status').textContent=profiles.length+' sandbox applications loaded';}catch(e){$('status').textContent='Unable to load profiles';}};
async function runSelected(sequence=false){const op=operations[Number($('operation').value)];let args;try{args=JSON.parse($('args').value)}catch{ $('status').textContent='Invalid JSON';return;}
if(!/^[a-f0-9-]{36}$/i.test($('merchant').value)||!/^[a-f0-9-]{36}$/i.test($('application').value)||!$('token').value){$('status').textContent='Internal IDs and administrator token required';return;}
if(!args||typeof args!=='object'||Array.isArray(args)||Object.keys(args).some(k=>!Object.hasOwn(op.arguments,k))){$('status').textContent='Only documented test arguments are permitted';return;}
if(op.kind==='gateway'&&!sequence&&!confirm('Execute this approved sandbox gateway test?'))return;
const path='/api/v1/admin/iveri/merchants/'+$('merchant').value+'/applications/'+$('application').value+'/environment-profiles/sandbox/'+op.path;
const evidence={operation:op.name,kind:op.kind,started_at:new Date().toISOString(),path,arguments:args};$('request').textContent=JSON.stringify(evidence,null,2);$('run').disabled=true;
try{const t=performance.now();const res=await fetch(path,{method:'POST',credentials:'omit',headers:{'Authorization':'Bearer '+$('token').value,'Content-Type':'application/json'},body:JSON.stringify(args)});evidence.http_status=res.status;evidence.duration_ms=Math.round(performance.now()-t);try{evidence.response=await res.json()}catch{evidence.response={detail:'Non-JSON internal response'}}$('response').textContent=JSON.stringify(evidence,null,2);$('status').textContent='Internal HTTP '+res.status;}catch{$('status').textContent='Network error';evidence.error='Network error';$('response').textContent=JSON.stringify(evidence,null,2);}finally{history.push(evidence);const item=document.createElement('option');item.value=String(history.length-1);item.textContent=evidence.started_at+' — '+evidence.operation+' — '+(evidence.http_status??'network error');$('history').append(item);$('history').value=item.value;showEvidence(evidence);$('run').disabled=false;}return evidence;}
$('run').onclick=()=>runSelected();
$('sequence').onclick=async()=>{if(!confirm('Run connectivity and offline readiness checks? No debit or token request will be sent.'))return;const controls=['sequence','load','profile','operation','merchant','application','token','args'];controls.forEach(id=>$(id).disabled=true);try{for(const path of ['transport-probe','authentication-rehearsal','transaction-suite']){const i=operations.findIndex(op=>op.path===path);if(i<0)break;$('operation').value=String(i);select();const evidence=await runSelected(true);if(!evidence||evidence.error||evidence.http_status<200||evidence.http_status>=300||evidence.response?.outcome==='transport_unavailable'){ $('status').textContent='Sequence stopped at '+operations[i].name;return;}}$('status').textContent='Readiness sequence completed; review individual evidence before gateway certification.';}finally{controls.forEach(id=>$(id).disabled=false);}};
function showEvidence(e){$('request').textContent=JSON.stringify({operation:e.operation,path:e.path,arguments:e.arguments,started_at:e.started_at},null,2);$('response').textContent=JSON.stringify({http_status:e.http_status,duration_ms:e.duration_ms,response:e.response,error:e.error},null,2);const wire=e.response?.gateway_evidence;$('wireRequest').textContent=wire?.request?JSON.stringify(wire.request,null,2):'Not captured';$('wireResponse').textContent=wire?.response?JSON.stringify(wire.response,null,2):wire?JSON.stringify(wire,null,2):'Not captured';}
$('history').onchange=()=>{if($('history').value!=='')showEvidence(history[Number($('history').value)]);};
for(const [button,panel] of [['copyRequest','wireRequest'],['copyResponse','wireResponse']]){$(button).onclick=async()=>{try{await navigator.clipboard.writeText($(panel).textContent);$('status').textContent='Copied selected evidence';}catch{$('status').textContent='Clipboard unavailable; select the text manually';}};}
$('export').onclick=()=>{const blob=new Blob([JSON.stringify(history,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='iveri-test-session.json';a.click();URL.revokeObjectURL(url)};
</script></html>"""
    return HTMLResponse(page.replace("__OPERATIONS__", json.dumps(OPERATIONS)), headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'","Referrer-Policy":"no-referrer"})
