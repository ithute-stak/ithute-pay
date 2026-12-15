"""Browser laboratory shell. No credentials or merchant data embedded."""
import json
from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from routers.iveri_lab_registry import OPERATIONS

router = APIRouter()

@router.get("/iveri-test", include_in_schema=False)
def laboratory():
    page = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>IthutePay | iVeri Laboratory</title>
<style> *{box-sizing:border-box}body{margin:0;background:#eef3f8;color:#15263b;font:15px system-ui}header{background:#10283d;color:white;padding:24px}main{display:grid;grid-template-columns:3fr 2fr;gap:20px;padding:24px}section{background:white;border:1px solid #d7e0ea;border-radius:14px;padding:20px;min-width:0}label{display:block;margin:14px 0 5px}input,select,textarea,button{font:inherit;width:100%;padding:10px;border:1px solid #bdcbd8;border-radius:8px}button{background:#087e8b;color:white;cursor:pointer;margin-top:12px}pre{background:#10283d;color:#bce4ff;padding:16px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere;min-height:120px}textarea{font-family:monospace;min-height:240px}@media(max-width:800px){main{grid-template-columns:1fr}}</style>
<header><h1>iVeri API Laboratory</h1>Sandbox only · Existing administrator authorization required</header><main><section><h2>Execution evidence</h2><p>Internal API request and response, not raw gateway wire data.</p><h3>Request</h3><pre id="request">No test executed</pre><h3>Response</h3><pre id="response">Awaiting execution</pre><button id="export">Export session JSON</button></section><section><h2>Test arguments</h2><label for="merchant">Internal merchant ID</label><input id="merchant" autocomplete="off"><label for="application">Internal application ID</label><input id="application" autocomplete="off"><label for="token">Administrator access token (memory only)</label><input id="token" type="password" autocomplete="off"><label for="operation">Operation</label><select id="operation"></select><p id="kind"></p><label for="args">Arguments (JSON)</label><textarea id="args"></textarea><button id="run">Run selected test</button><p id="status" role="status"></p></section></main>
<script>
const operations=__OPERATIONS__;
const $=id=>document.getElementById(id), history=[];
operations.forEach((op,i)=>{const el=document.createElement('option');el.value=i;el.textContent=op.name;$('operation').append(el)});
function select(){const op=operations[Number($('operation').value)];$('args').value=JSON.stringify(op.arguments,null,2);$('kind').textContent=op.kind==='gateway'?'Gateway test — explicit confirmation required':'Offline rehearsal';}
$('operation').onchange=select;select();
$('run').onclick=async()=>{const op=operations[Number($('operation').value)];let args;try{args=JSON.parse($('args').value)}catch{ $('status').textContent='Invalid JSON';return;}
if(!/^[a-f0-9-]{36}$/i.test($('merchant').value)||!/^[a-f0-9-]{36}$/i.test($('application').value)||!$('token').value){$('status').textContent='Internal IDs and administrator token required';return;}
if(op.kind==='gateway'&&!confirm('Execute this approved sandbox gateway test?'))return;
const path='/api/v1/admin/iveri/merchants/'+$('merchant').value+'/applications/'+$('application').value+'/environment-profiles/sandbox/'+op.path;
const evidence={operation:op.name,kind:op.kind,started_at:new Date().toISOString(),path,arguments:args};$('request').textContent=JSON.stringify(evidence,null,2);$('run').disabled=true;
try{const t=performance.now();const res=await fetch(path,{method:'POST',credentials:'omit',headers:{'Authorization':'Bearer '+$('token').value,'Content-Type':'application/json'},body:JSON.stringify(args)});evidence.http_status=res.status;evidence.duration_ms=Math.round(performance.now()-t);try{evidence.response=await res.json()}catch{evidence.response={detail:'Non-JSON internal response'}}$('response').textContent=JSON.stringify(evidence,null,2);$('status').textContent='Internal HTTP '+res.status;}catch{$('status').textContent='Network error';evidence.error='Network error';$('response').textContent=JSON.stringify(evidence,null,2);}finally{history.push(evidence);$('run').disabled=false;}};
$('export').onclick=()=>{const blob=new Blob([JSON.stringify(history,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='iveri-test-session.json';a.click();URL.revokeObjectURL(url)};
</script></html>"""
    return HTMLResponse(page.replace("__OPERATIONS__", json.dumps(OPERATIONS)), headers={"Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'","Referrer-Policy":"no-referrer"})
