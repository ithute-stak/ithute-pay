"""Browser laboratory shell. No credentials or merchant data embedded."""
import json
from routers.iveri_studio import STUDIO, STUDIO_JS
from fastapi import APIRouter, Depends, Request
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
               IVeriEnvironmentProfile.state == "staged", Application.environment == "test", Merchant.status == "active")
        .order_by(Merchant.name, Application.name).limit(100)).all()
    return JSONResponse({"profiles": [{"merchant_id": str(m.id), "application_id": str(a.id),
        "merchant": m.name, "application": a.name, "version": p.version}
        for p, a, m in rows]}, headers={"Cache-Control": "no-store"})

@router.get("/iveri-test", include_in_schema=False)
def laboratory():
    page = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IthutePay | iVeri Laboratory</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6fa;color:#17263d;font:14px/1.55 system-ui,sans-serif}header{background:#101e32;color:#fff;padding:20px 32px;display:flex;align-items:center;justify-content:space-between}h1,h2,h3,p{margin:0 0 10px}h1{font-size:22px;letter-spacing:-.6px}h2{font-size:19px}h3{font-size:13px}small,.muted{color:#64748b}header small{color:#b7c6da}.pill{background:#164e43;color:#b7f7db;padding:6px 14px;border-radius:30px;font-size:12px}main{display:grid;grid-template-columns:minmax(0,3fr) minmax(340px,2fr);gap:24px;padding:24px 32px;max-width:1800px;margin:auto;align-items:start}section{background:white;border:1px solid #dce3ed;border-radius:16px;padding:24px;min-width:0;box-shadow:0 6px 24px #14243c08}label{display:block;font-weight:600;margin:14px 0 5px}input,select,textarea,button{font:inherit;width:100%;padding:10px 12px;border:1px solid #cbd5e1;border-radius:8px;background:white;color:inherit}input:focus,select:focus,textarea:focus{outline:2px solid #0d9488;outline-offset:1px}button{background:#087e8b;color:white;cursor:pointer;margin-top:10px;font-weight:600;border:0}button:disabled{opacity:.5;cursor:not-allowed}.secondary{background:#e8f1f4;color:#175564}.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:18px 0}.tabs button{width:auto;background:#eef2f7;color:#334155;font-size:12px;margin:0}.tabs button[aria-selected=true]{background:#13263e;color:white}pre{background:#101e32;color:#a7e7d5;padding:20px;border-radius:10px;white-space:pre-wrap;overflow-wrap:anywhere;min-height:340px;max-height:65vh;overflow:auto;font:13px/1.65 monospace}textarea{font-family:monospace;min-height:150px}details{border:1px solid #dce3ed;border-radius:10px;padding:12px;margin:14px 0}summary{cursor:pointer;font-weight:600}.field{border-bottom:1px solid #edf1f5;padding:10px 0}.field label{margin:0 0 4px}.field input[type=checkbox]{width:auto;margin-right:8px;accent-color:#087e8b}.hint{font-size:12px;color:#52647a;margin:5px 0}.notice{background:#eff7f8;border-radius:10px;padding:12px;margin:12px 0}a{color:#087e8b}#status{padding:12px 0;color:#075e68;font-weight:600}[hidden]{display:none!important}@media(max-width:850px){main{grid-template-columns:1fr;padding:16px}header{padding:18px}section{padding:16px}}
</style>
<header><div><small>iPay / DEVELOPER CONSOLE</small><h1>iVeri API Laboratory</h1><small>Test, inspect and export gateway evidence</small></div><span class="pill">SANDBOX ONLY</span></header>__STUDIO__<main id="consoleMain"><section><h2>Execution evidence</h2><div class="notice" id="diagnosis" role="status">Select an execution to inspect the gateway result.</div><details><summary>Reconcile saved debit</summary><p>Reads iPay records only. No gateway call.</p><button id="review" disabled>Read saved results</button><div class="notice" id="ledger" role="status"></div></details><p>Internal API request and response, not raw gateway wire data.</p><label for="history">Execution history</label><select id="history"><option value="">No executions yet</option></select><div class="tabs" role="tablist" id="tabs"></div><div id="panel-request"><h3>Internal API request</h3><pre id="request">No test executed</pre></div><div id="panel-response"><h3>Internal API response</h3><pre id="response">Awaiting execution</pre></div><div id="panel-wireRequest"><h3>Gateway request (allowlisted)</h3><pre id="wireRequest">Not captured</pre><button id="copyRequest">Copy gateway request</button></div><div id="panel-wireResponse"><h3>Gateway response (allowlisted)</h3><pre id="wireResponse">Not captured</pre><button id="copyResponse">Copy gateway response</button></div><div class="notice">HTTP 200 indicates transport success, not payment approval. Inspect gateway Result.Status and Result.Code. Missing evidence means no safe gateway body was captured.</div><button class="secondary" id="export">Export session JSON</button></section><section><h2>Test arguments</h2><details><summary>Advanced internal identifiers</summary><p class="hint">These are IthutePay UUIDs, not Nedbank Application IDs. Loading a sandbox profile fills both automatically.</p><label for="merchant">Internal merchant ID</label><input id="merchant" autocomplete="off"><label for="application">Internal application ID</label><input id="application" autocomplete="off"></details><div class="notice"><p id="sessionStatus">Checking administrator session…</p><form id="signin"><label for="email">Administrator email</label><input id="email" type="email" autocomplete="username" required><label for="password">Password</label><input id="password" type="password" autocomplete="current-password" required><button id="loginButton" type="submit">Sign in</button></form><button id="logout" class="secondary" hidden>Sign out</button></div><button class="secondary" id="load">Load configured sandbox applications</button><label for="profile">Sandbox application</label><select id="profile"><option value="">Load applications first</option></select><label for="operation">Operation</label><select id="operation"></select><p id="kind"></p><div class="notice" id="operationHelp"></div><div id="retained" hidden><button class="secondary" id="readTokens">List retained simulator tokens</button><select aria-label="Retained simulator token" id="tokenList"></select></div><div id="fields"></div><details><summary>Advanced JSON arguments</summary><p class="hint">Generated from the fields above. You may edit JSON directly; the form refreshes when valid JSON is entered.</p><textarea id="args"></textarea></details><button id="run">Run selected test</button><button id="sequence">Run readiness sequence</button><p>Readiness sequence: connectivity, offline authentication, synthetic suite. Financial and token tests remain individually confirmed.</p><p id="status" role="status"></p></section></main>
<script>
const operations=__OPERATIONS__;
const $=id=>document.getElementById(id), history=[];
let profiles=[], version=1, authenticated=false;
function csrf(){return decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('ipb_csrf='))?.slice(9)||'');}
function sessionState(ok){authenticated=ok;clearLedger();$('signin').hidden=ok;$('logout').hidden=!ok;$('sessionStatus').textContent=ok?'Administrator session active':'Sign in as a platform administrator';for(const id of ['load','run','sequence'])$(id).disabled=!ok;}

const descriptions={
'3ds-enrollment':'Submit an official Visa simulator card to the configured 3DS processor. The browser will leave this page. No debit follows.',
'token-debit-test':'Single M1 non-3DS CIT using an encrypted sandbox fixture. Existing debit attempts block this operation.',
'transport-probe':'Checks HTTPS reachability only; does not authenticate or submit a payment.',
'authentication-rehearsal':'Validates saved authentication configuration offline. No gateway request.',
'transaction-suite':'Runs synthetic transaction scenarios locally. Not acquirer certification.',
'gateway-enquiry':'Queries an existing approved sandbox transaction by its merchant reference. Read-only.',
'tokenization-test':'Requests a token using the configured fixed approved test instrument. No live card data.',
'debit-certification-test':'Submits a fixed M1 (100 minor units) sandbox debit. Requires explicit authorization.',
'debit-certification-test/status':'Checks the outcome of a previous sandbox debit using its audit ID.',
'report-request-rehearsal':'Prepares reconciliation XML offline; does not transmit v_xml.'};
const hints={mpi:'Use the processor confirmed by iVeri.',scenario:'Visa simulator challenge, failure or frictionless.',token_id:'Internal fixture ID. Never enter a card number or TransactionIndex.',token_version:'Saved fixture version.',confirm_non_3ds_cit:'Provider has approved non-3DS tokenized CIT for this test profile.',confirm_mpi:'The selected 3DS provider is active for the test application.',expected_version:'Saved profile revision, populated on selection. Example: 1.',expiry:'Approved test card expiry in MMYY, four digits. Example: 1228 (illustrative only).',reference:'Existing sandbox merchant reference, 1–64 letters, digits, underscore, dot or hyphen. Example: TEST-001 (must exist).',debit_audit_id:'UUID from the previous debit certification response, not the gateway RequestID. Example: 12345678-1234-4234-8234-123456789abc (illustrative).',acquirer_cycle:'Acquirer-provided reporting cycle, 5–8 digits. Example: 12345 (illustrative).',retain_test_token:'Leave off unless authorized to retain the sandbox token.',confirm_transport_only:'Confirm this is a connectivity-only check.',confirm_offline_only:'Confirm no gateway request is intended.',confirm_synthetic_only:'Confirm synthetic fixtures only.',confirm_acquirer_test_application:'Confirm the selected application is acquirer-approved for testing.',confirm_test_application:'Confirm the selected application is approved for sandbox testing.',confirm_legacy_authentication:'Confirm legacy authentication is approved for this test.',confirm_readonly_only:'Confirm read-only enquiry only.',confirm_acquirer_test_instrument:'Confirm the fixed test instrument is approved by the acquirer.',confirm_test_instrument:'Confirm the fixed sandbox test instrument is approved.',confirm_lsl_test_debit:'Explicitly authorize the fixed M1 sandbox debit.'};
function renderFields(values){const op=operations[Number($('operation').value)];$('operationHelp').textContent=descriptions[op.path];$('fields').replaceChildren();for(const [key,initial] of Object.entries(op.arguments)){const wrap=document.createElement('div');wrap.className='field';const label=document.createElement('label');const input=document.createElement(['mpi','scenario'].includes(key)?'select':'input');if(input.tagName==='SELECT'){for(const v of (key==='mpi'?['bankserv','cybersource']:['frictionless','challenge','failure']))input.add(new Option(v,v));}input.id='arg-'+key;label.htmlFor=input.id;const value=values[key]??initial;if(input.tagName==='INPUT')input.type=typeof initial==='boolean'?'checkbox':typeof initial==='number'?'number':'text';if(input.type==='checkbox'){input.checked=value===true;label.append(input,document.createTextNode(key.replaceAll('_',' ')));wrap.append(label);}else{label.textContent=key.replaceAll('_',' ');input.value=String(value);wrap.append(label,input);}const hint=document.createElement('p');hint.className='hint';hint.textContent=hints[key]||'Use the approved test value.';wrap.append(hint);input.onchange=()=>{let current;try{current=JSON.parse($('args').value)}catch{current={...op.arguments}}current[key]=input.type==='checkbox'?input.checked:input.type==='number'?Number(input.value):input.value;$('args').value=JSON.stringify(current,null,2);};$('fields').append(wrap);}}
$('args').onchange=()=>{try{const v=JSON.parse($('args').value);if(v&&typeof v==='object'&&!Array.isArray(v))renderFields(v);}catch{}};
for(const [id,name] of [['wireResponse','Gateway response'],['wireRequest','Gateway request'],['response','Internal response'],['request','Internal request']]){const b=document.createElement('button');b.textContent=name;b.setAttribute('role','tab');b.onclick=()=>{for(const x of $('tabs').children)x.setAttribute('aria-selected',String(x===b));for(const k of ['wireResponse','wireRequest','response','request'])$('panel-'+k).hidden=k!==id;};$('tabs').append(b);} $('tabs').firstChild.click();

operations.forEach((op,i)=>{const el=document.createElement('option');el.value=i;el.textContent=op.name;$('operation').append(el)});
function select(){const op=operations[Number($('operation').value)];$('retained').hidden=op.path!=='token-debit-test';$('tokenList').replaceChildren();$('args').value=JSON.stringify({...op.arguments,...('expected_version' in op.arguments?{expected_version:version}:{})},null,2);$('kind').textContent=op.kind==='gateway'?'Gateway test — explicit confirmation required':'Offline rehearsal';renderFields(JSON.parse($('args').value));}
$('operation').onchange=select;select();
$('profile').onchange=()=>{const p=profiles[Number($('profile').value)];if(!p||$('profile').value==='')return;$('merchant').value=p.merchant_id;$('application').value=p.application_id;version=p.version;select();};
$('load').onclick=async()=>{if(!authenticated){$('status').textContent='Administrator sign-in required';return;}try{const r=await fetch('/iveri-test/profiles',{credentials:'same-origin'});if(!r.ok){if(r.status===401||r.status===403)sessionState(false);throw Error('HTTP '+r.status);}profiles=(await r.json()).profiles;$('profile').replaceChildren();const placeholder=document.createElement('option');placeholder.value='';placeholder.textContent='Select sandbox application';$('profile').append(placeholder);profiles.forEach((p,i)=>{const o=document.createElement('option');o.value=i;o.textContent=p.merchant+' / '+p.application+' (v'+p.version+')';$('profile').append(o)});if(profiles.length===1){$('profile').value='0';$('profile').onchange();}$('status').textContent=profiles.length+' sandbox applications loaded';}catch(e){$('status').textContent='Unable to load profiles';}};
$('readTokens').onclick=async()=>{
 const profile=profiles[Number($('profile').value)];
 if(!authenticated||!$('profile').value||profile?.merchant_id!==$('merchant').value||profile?.application_id!==$('application').value){
   $('status').textContent='Select a configured sandbox profile first.';return;
 }
 const list=$('tokenList');
 list.replaceChildren();
 try{
   const r=await fetch('/api/v1/admin/iveri/merchants/'+profile.merchant_id+'/applications/'+profile.application_id+'/environment-profiles/sandbox/sandbox-tokens',{cache:'no-store',credentials:'same-origin'});
   if(r.status===401||r.status===403)sessionState(false);
   if(!r.ok)throw Error();
   const data=await r.json();
   if(!authenticated||profile!==profiles[Number($('profile').value)]||$('retained').hidden)return;
   list.add(new Option(data.tokens.length?'Select a retained fixture':'No retained fixtures',''));
   data.tokens.forEach((x,i)=>list.add(new Option('Fixture …'+x.id.slice(-8)+' · v'+x.version,String(i))));
   list.onchange=()=>{
     const t=data.tokens[list.value];
     selectToken(t?.id||'',t?.version||0);
   };
 }catch{$('status').textContent='Unable to read sandbox fixtures.';}
};
function selectToken(id,revision){
 const op=operations[Number($('operation').value)];
 if(op.path!=='token-debit-test')return;
 const values={...op.arguments,expected_version:version,token_id:id,token_version:revision};
 $('args').value=JSON.stringify(values,null,2);renderFields(values);
}
function handoff(enrollment){
 const endpoint='https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial';
 const fields=enrollment?.fields;
 if(enrollment?.endpoint!==endpoint||fields?.ReturnUrl!=='https://api.pay.ithute.co.ls/iveri-test/3ds-return'||fields?.Amount!=='100'||fields?.Currency!=='LSL')throw Error();
 const form=document.createElement('form');
 form.method='post';form.action=endpoint;
 for(const name of ['ApplicationID','MerchantReference','Currency','Amount','ReturnUrl','PAN','ExpiryDate']){
   if(typeof fields[name]!=='string'||!fields[name])throw Error();
   const input=document.createElement('input');
   input.type='hidden';input.name=name;input.value=fields[name];form.append(input);
 }
 document.body.append(form);form.submit();setTimeout(()=>form.remove(),1000);
}
async function runSelected(sequence=false){const op=operations[Number($('operation').value)];let args;try{args=JSON.parse($('args').value)}catch{ $('status').textContent='Invalid JSON';return;}
if(!/^[a-f0-9-]{36}$/i.test($('merchant').value)||!/^[a-f0-9-]{36}$/i.test($('application').value)||!authenticated){$('status').textContent='Internal IDs and administrator session required';return;}
if(!args||typeof args!=='object'||Array.isArray(args)||Object.keys(args).some(k=>!Object.hasOwn(op.arguments,k))){$('status').textContent='Only documented test arguments are permitted';return;}
if(op.kind==='gateway'&&!sequence&&!confirm(op.name+' — execute this approved sandbox gateway test?'))return;
const path='/api/v1/admin/iveri/merchants/'+$('merchant').value+'/applications/'+$('application').value+'/environment-profiles/sandbox/'+op.path;
const evidence={operation:op.name,kind:op.kind,started_at:new Date().toISOString(),path,arguments:args};$('request').textContent=JSON.stringify(evidence,null,2);$('run').disabled=true;
try{const t=performance.now();const res=await fetch(path,{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':csrf(),'Content-Type':'application/json'},body:JSON.stringify(args)});evidence.http_status=res.status;if(res.status===401||res.status===403)sessionState(false);evidence.duration_ms=Math.round(performance.now()-t);try{const payload=await res.json();if(op.path==='3ds-enrollment'&&res.ok){handoff(payload);evidence.response={outcome:'browser_handoff',authentication_verified:false};}else{evidence.response=payload;}}catch{evidence.response={detail:'Invalid response or blocked handoff'}}$('response').textContent=JSON.stringify(evidence,null,2);$('status').textContent='Internal HTTP '+res.status;}catch{$('status').textContent='Network error';evidence.error='Network error';$('response').textContent=JSON.stringify(evidence,null,2);}finally{history.push(evidence);const item=document.createElement('option');item.value=String(history.length-1);item.textContent=evidence.started_at+' — '+evidence.operation+' — '+(evidence.http_status??'network error');$('history').append(item);$('history').value=item.value;showEvidence(evidence);$('run').disabled=sequence||!authenticated;}return evidence;}
$('run').onclick=()=>runSelected();
$('sequence').onclick=async()=>{if(!confirm('Run connectivity and offline readiness checks? No debit or token request will be sent.'))return;const controls=['run','sequence','load','profile','operation','merchant','application','args'];controls.forEach(id=>$(id).disabled=true);try{for(const path of ['transport-probe','authentication-rehearsal','transaction-suite']){const i=operations.findIndex(op=>op.path===path);if(i<0)break;$('operation').value=String(i);select();const evidence=await runSelected(true);if(!evidence||evidence.error||evidence.http_status<200||evidence.http_status>=300||evidence.response?.outcome==='transport_unavailable'){ $('status').textContent='Sequence stopped at '+operations[i].name;return;}}$('status').textContent='Readiness sequence completed; review individual evidence before gateway certification.';}finally{controls.forEach(id=>$(id).disabled=false);if(!authenticated)sessionState(false);}};
function showEvidence(e){$('diagnosis').textContent=explain(e.response);$('request').textContent=JSON.stringify({operation:e.operation,path:e.path,arguments:e.arguments,started_at:e.started_at},null,2);$('response').textContent=JSON.stringify({http_status:e.http_status,duration_ms:e.duration_ms,response:e.response,error:e.error},null,2);const wire=e.response?.gateway_evidence;$('wireRequest').textContent=wire?.request?JSON.stringify(wire.request,null,2):'Not captured';$('wireResponse').textContent=wire?.response?JSON.stringify(wire.response,null,2):wire?JSON.stringify(wire,null,2):'Not captured';}
$('history').onchange=()=>{if($('history').value!=='')showEvidence(history[Number($('history').value)]);};
for(const [button,panel] of [['copyRequest','wireRequest'],['copyResponse','wireResponse']]){$(button).onclick=async()=>{try{await navigator.clipboard.writeText($(panel).textContent);$('status').textContent='Copied selected evidence';}catch{$('status').textContent='Clipboard unavailable; select the text manually';}};}
$('export').onclick=()=>{const blob=new Blob([JSON.stringify(history,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='iveri-test-session.json';a.click();URL.revokeObjectURL(url)};
$('logout').onclick=async()=>{try{const r=await fetch('/api/v1/auth/logout',{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':csrf()}});if(!r.ok)throw Error();location.reload();}catch{$('status').textContent='Sign out failed; retry.';}};
async function checkSession(){sessionState(false);try{const r=await fetch('/api/v1/auth/me',{credentials:'same-origin'});if(!r.ok)return;const u=await r.json();if(!['platform_admin','platform_super_admin'].includes(u.role))return;sessionState(true);await $('load').onclick();}catch{$('status').textContent='Unable to verify session';}}
$('signin').onsubmit=async e=>{e.preventDefault();$('loginButton').disabled=true;try{const r=await fetch('/api/v1/auth/login',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf()},body:JSON.stringify({email:$('email').value,password:$('password').value})});if(!r.ok){$('status').textContent=r.status===401?'Invalid email or password':'Sign-in failed (HTTP '+r.status+')';return;}await checkSession();if(!authenticated)$('status').textContent='Platform administrator access required';}catch{$('status').textContent='Unable to sign in';}finally{$('password').value='';$('loginButton').disabled=false;}};
__STUDIO_JS__
checkSession();
</script></html>"""
    return HTMLResponse(page.replace("__OPERATIONS__", json.dumps(OPERATIONS)).replace("__STUDIO__", STUDIO).replace("__STUDIO_JS__", STUDIO_JS), headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial","Referrer-Policy":"no-referrer"})


@router.post("/iveri-test/3ds-return", include_in_schema=False)
async def receive_3ds(request: Request, db: Session = Depends(get_db)):
    """One short-lived, unverified observation. No login or payment authority."""
    from datetime import datetime, timezone, timedelta
    from database.config.config import settings
    from database.models import AuditLog
    from providers.iveri import environment_profiles as profiles
    from providers.iveri.config import IVeriTestConfig
    from providers.iveri.credential_binding import credential_revision
    from providers.iveri.sandbox_enrollment import parse_return, start, observe
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
               "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"}
    if (settings.IVERI_SANDBOX_3DS_ENABLED is not True or
            request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded"):
        return HTMLResponse("Unavailable", 404, headers=headers)
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 32768:
                raise ValueError()
            body.extend(chunk)
        key, fields = parse_return(bytes(body))
        audit = db.scalar(select(AuditLog).where(AuditLog.id == key,
            AuditLog.action == "iveri.sandbox.3ds").with_for_update())
        if audit is None:
            raise ValueError()
        meta = audit.metadata_json
        now = datetime.now(timezone.utc)
        created = audit.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (meta["outcome"] != "issued" or meta["environment"] != "sandbox"
                or meta["mpi"] != settings.IVERI_SANDBOX_3DS_MPI
                or not timedelta(0) <= now-created < timedelta(minutes=10)):
            raise ValueError()
        row = profiles.scope(db, audit.merchant_id, audit.resource_id, "sandbox")
        if (row is None or row.state != "staged" or row.version != meta["version"]
                or credential_revision(row.ciphertext) != meta["revision"]):
            raise ValueError()
        profile = profiles._decode(row, audit.merchant_id)
        config = IVeriTestConfig(str(profile.certificate_id), str(profile.provider_application_id))
        form = start(config, mpi=meta["mpi"], scenario=meta["scenario"], audit_id=key, today=created.date())
        result = observe(form, fields)
        audit.metadata_json = {**meta, **result, "observed_at": now.isoformat()}
        db.commit()
    except (ValueError, LookupError, TypeError, AttributeError):
        db.rollback()
        return HTMLResponse("Invalid, expired or already used simulator response.", 400, headers=headers)
    label = ("Full authentication fields received" if result["outcome"] == "unverified_shape"
             else "Authentication incomplete")
    return HTMLResponse("<h1>" + label + "</h1><p>Unverified simulator return. No debit sent.</p>"
                        '<a href="/iveri-test">Return to iPay lab</a>', headers=headers)
