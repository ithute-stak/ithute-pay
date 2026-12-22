"""Browser-only rehearsals and read-only access to existing certification evidence."""

STUDIO = r"""
<style>
.labnav{display:flex;gap:8px;padding:14px 32px 0;flex-wrap:wrap;max-width:1800px;margin:auto}
.labnav button{width:auto;margin:0;background:#e1eaf4;color:#304961}
.labnav [aria-pressed=true]{background:#075d64;color:white}
#studio{grid-template-columns:minmax(0,3fr) minmax(300px,2fr)}
@media(min-width:851px){#studio section:first-child{grid-column:2;grid-row:1}#studio section:last-child{grid-column:1;grid-row:1}}
#studio pre{min-height:12em}
#studio .pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
#studio .tag{font-size:11px;color:#086560;letter-spacing:.1em;font-weight:750}
#studio .alert,#diagnosis.alert{background:#fff1dc;color:#773c0b}
#ledger{white-space:pre-wrap;overflow-wrap:anywhere}
@media(max-width:850px){#studio{grid-template-columns:1fr}.labnav{padding:12px 16px 0}}
@media(max-width:480px){#studio .pair{grid-template-columns:1fr;gap:0}}
</style>
<nav class="labnav" aria-label="Lab workspace">
<button id="consoleTab" aria-pressed="true">Sandbox console</button>
<button id="studioTab" aria-pressed="false">Scenario builder</button>
</nav>
<main id="studio" hidden>
<section>
<div class="tag">OFFLINE · SIMULATOR ONLY</div>
<h2>Build a debit scenario</h2>
<p>Changes stay in this browser. Gateway controls and saved credentials are separate.</p>
<label for="fixture">Simulator card and expected result</label>
<select id="fixture"></select>
<div class="pair">
<div><label for="method">Debit type</label><select id="method"><option value="pan">Direct card</option><option value="token">Tokenized CIT</option></select></div>
<div><label for="authMode">Authentication</label><select id="authMode"><option>Legacy</option><option>Digest</option></select></div>
<div><label for="minor">Amount in cents</label><input type="number" min="1" max="9999999999" id="minor" value="100"></div>
<div><label for="ccy">Currency</label><select id="ccy"><option>LSL</option><option>ZAR</option></select></div>
<div><label for="exp">Expiry (MMYY)</label><input id="exp" maxlength="4" inputmode="numeric"></div>
<div><label for="ref">Merchant reference</label><input id="ref" maxlength="64" value="DEMO-001"></div>
</div>
<label for="trace">Merchant trace</label><input id="trace" maxlength="64" value="TRACE-001">
<p class="hint">Use synthetic references only. Never enter payment details or secrets.</p>
<button id="simulate">Run offline scenario</button>
<button id="challenge" hidden>Simulate challenge completion</button>
<button id="resetDemo" class="secondary">Reset example</button>
</section>
<section>
<div class="tag">REQUEST PREVIEW</div><h2 id="summary">Test debit</h2>
<div class="notice" id="demoResult" role="status"></div>
<p id="protocol"></p><pre id="packet"></pre>
<p class="hint">Masked teaching example. No token, signed headers, 3DS proof or payment is generated. Use the sandbox console for configured operations.</p>
<a href="https://www.iveri.com/knowsystem/test-phase-7" target="_blank" rel="noopener noreferrer">Official simulator scenarios ↗</a>
</section></main>
"""
STUDIO_JS = r"""
const cards=[
 ['Non-3DS','4242','Expected approval','approved'],
 ['Non-3DS','2121','Variable decline','decline'],
 ['Non-3DS','5454','Timeout','timeout']
];
for(const [provider,pairs] of [
 ['Bankserv',['7386/9697','7845/8971','9018/5934']],
 ['CyberSource',['1005/1005','1013/1013','1096/1096']]
]){
 pairs.forEach((pair,i)=>pair.split('/').forEach((suffix,j)=>cards.push([
 provider+' '+(j?'Mastercard':'Visa'),suffix,
 ['Frictionless','Authentication failed','Challenge'][i],
 ['frictionless','failed','challenge'][i]])));
}
cards.forEach(([name,last,label],i)=>$('fixture').add(new Option(name+' ••'+last+' · '+label,i)));
function switchLab(builder){
 $('studio').hidden=!builder;
 $('consoleMain').hidden=builder;
 $('consoleTab').setAttribute('aria-pressed',String(!builder));
 $('studioTab').setAttribute('aria-pressed',String(builder));
}
$('consoleTab').onclick=()=>switchLab(false);
$('studioTab').onclick=()=>switchLab(true);
function exampleExpiry(){
 const now=new Date();
 $('exp').value=($('fixture').selectedIndex>=9?'01':'09')+String(now.getUTCFullYear()+3).slice(-2);
}
function preview(run=false,completed=false){
 const [provider,last,label,scenario]=cards[$('fixture').selectedIndex];
 const token=$('method').value==='token', digest=$('authMode').value==='Digest';
 const exp=$('exp').value, cents=$('minor').value, now=new Date();
 const result=$('demoResult'), threeDS=$('fixture').selectedIndex>=3;
 $('challenge').hidden=true;
 $('packet').textContent='';
 $('protocol').textContent='';
 $('summary').textContent='Test debit';
 result.className='notice alert';
 if(!/^[1-9][0-9]{0,9}$/.test(cents))return result.textContent='Use a positive whole number of cents up to 9999999999.';
 if(![$('ref'),$('trace')].every(el=>/^[A-Za-z0-9_.-]{1,64}$/.test(el.value)))
   return result.textContent='Use 1–64 letters, digits, dots, underscores or hyphens for both identifiers.';
 const months=(2000+Number(exp.slice(2))-now.getUTCFullYear())*12+Number(exp.slice(0,2))-now.getUTCMonth()-1;
 if(!/^(0[1-9]|1[012])[0-9]{2}$/.test(exp)||months<0||months>120)return result.textContent='Use MMYY within the next ten years, including this month.';
 if(provider.startsWith('CyberSource')&&exp!=='01'+String(now.getUTCFullYear()+3).slice(-2))return result.textContent='CyberSource examples require January three years from this year.';
 if(threeDS&&token)return result.textContent='The tokenized CIT example supports non-3DS only. Select a direct card to rehearse 3DS.';
 const tx={ApplicationID:'[test application]',Command:'Debit',Mode:'Test',Amount:cents,Currency:$('ccy').value,
 MerchantReference:$('ref').value,MerchantTrace:$('trace').value,ExpiryDate:exp,PAN:'•••• '+last};
 if(token)Object.assign(tx,{PANFormat:'TransactionIndex',TransactionIndex:'[synthetic token]',CardHolderPresence:'CIT,COF,SecureChannel',ElectronicCommerceIndicator:'SecureChannel'});
 $('summary').textContent=tx.Currency+' '+(Number(cents)/100).toFixed(2)+' · '+label;
 $('protocol').textContent=(digest?'Digest requires provider activation and server-generated authentication headers. Use Authentication rehearsal with a configured Digest profile.':'Legacy uses a certificate ID in the request body.')+
 (threeDS?' Complete 3DS through the configured provider before a debit. This preview omits issuer proof.':'');
 const packet={headers:digest?{AuthenticationKey:'[server only]',AuthenticationToken:'[server only]'}:{},
 body:{Version:'2.0',CertificateID:'[certificate]',ProductType:'Enterprise',ProductVersion:'WebAPI',Direction:'Request',Transaction:tx}};
 $('packet').textContent=JSON.stringify(packet,null,2);
 result.className='notice';
 if(!run)return result.textContent='Ready for offline rehearsal. No request will be sent.';
 $('challenge').hidden=scenario!=='challenge'||completed;
 result.textContent='Simulation only · '+({
 approved:'Expected result 0. No funds moved.',decline:'Possible responses 3, 4 or 5. Stop collection.',
 timeout:'Timeout (9). Reconcile the original reference before any retry.',
 frictionless:'Frictionless authentication passed. Debit approval remains separate.',
 failed:'Authentication failed. Stop before submitting a debit.',
 challenge:completed?'Challenge completed. Debit approval remains separate.':'Waiting for simulated issuer challenge.'
 })[scenario];
}
$('studio').oninput=e=>{if(e.target.id==='fixture')exampleExpiry();preview()};
$('simulate').onclick=()=>preview(true);
$('challenge').onclick=()=>preview(true,true);
$('resetDemo').onclick=()=>{
 for(const id of ['fixture','method','ccy','authMode'])$(id).selectedIndex=0;
 for(const id of ['minor','ref','trace'])$(id).value=$(id).defaultValue;
 exampleExpiry();preview();
};
exampleExpiry();preview();

function explain(record){
 const wire=record?.gateway_evidence;
 const diag=wire?.diagnostic;
 const response=wire?.response;
 const result=response?.Transaction?.Result||response?.Enquiry?.TransactionStatus?.Result||response?.Enquiry?.Result;
 const code=String(record?.provider_code??diag?.Code??result?.Code??'');
 const fields=Object.keys(diag?.field_mismatches||{}).filter(k=>['MerchantTrace','Amount','Currency'].includes(k));
 const messages={'255':'General gateway exception. Request a provider trace.','9':'Timeout. Check the original reference.','14':'Invalid card number. Check the simulator profile.','4':'Denied by the simulator.','3':'Card blocked. Stop collection.','5':'Contact the provider.'};
 const parts=[record?.outcome||'No gateway decision'];
 if(code&&/^[0-9]{1,3}$/.test(code))parts.push('Code '+code+' · '+(messages[code]||'Inspect the correlated result.'));
 if(fields.length)parts.push('Check '+fields.join(', '));
 if(record?.comparison)parts.push(record.comparison);
 if(record?.outcome==='correlation_mismatch'||fields.length)parts.push('Unmatched evidence. Do not retry.');
 return parts.join(' · ');
}
let ledgerVersion=0;
function clearLedger(){
 ledgerVersion++;
 $('ledger').textContent='Load a sandbox application to review saved results.';
 $('review').disabled=!authenticated;
}
for(const id of ['profile','application','merchant','load'])$(id).addEventListener(id==='load'?'click':'input',clearLedger);
$('review').onclick=async()=>{
 if(!authenticated)return;
 const mid=$('merchant').value,aid=$('application').value;
 const p=profiles[Number($('profile').value)];
 if(!$('profile').value||!p||p.merchant_id!==mid||p.application_id!==aid){
   clearLedger();return;
 }
 const stamp=++ledgerVersion;
 $('review').disabled=true;
 $('ledger').textContent='Reading audit records…';
 try{
   const base='/api/v1/admin/iveri/merchants/'+encodeURIComponent(mid)+'/applications/'+encodeURIComponent(aid)+'/environment-profiles/sandbox/debit-certification-test';
   const [debit,status]=await Promise.all(['','/status'].map(async suffix=>{
     const r=await fetch(base+suffix,{credentials:'same-origin',cache:'no-store'});
     if(!r.ok){if(r.status===401||r.status===403)sessionState(false);throw Error();}
     return r.json();
   }));
   if(stamp!==ledgerVersion||!authenticated)return;
   if(debit.environment!=='sandbox'||status.environment!=='sandbox')throw Error();
   const a=debit.attempt;
   if(!a){$('ledger').textContent='No recorded debit for this application.';return;}
   if(!a.audit_id||!a.reference||!a.trace||!Number.isInteger(a.profile_version))throw Error();
   const linked=status.observations.filter(x=>x.debit_audit_id===a.audit_id&&x.reference===a.reference&&x.trace===a.trace&&x.profile_version===a.profile_version);
   const lines=['Reference · '+a.reference,'Debit · '+explain(a)];
   for(const x of linked)lines.push((x.observed_at||'Observation')+' · '+explain(x));
   if(!linked.length)lines.push('No matching status observation.');
   lines.push('Review only. No settlement, posting or retry authorised.');
   $('ledger').textContent=lines.join(String.fromCharCode(10,10));
 }catch{if(stamp===ledgerVersion)$('ledger').textContent='Unable to read audit records. Check the session and application.';}
 finally{if(stamp===ledgerVersion)$('review').disabled=!authenticated;}
};
"""
