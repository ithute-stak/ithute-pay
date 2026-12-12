"use client";

import { useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { PendingCertificateForm } from "./pending-certificate";
import { PageHeader } from "@/components/dashboard/page-header";
import { useAdminMerchantsQuery, useAdminApplicationsQuery } from "@/store/gateway-api";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";
const field = "mt-1 h-11 w-full rounded-xl border border-border bg-background px-3 text-sm";
const button = "rounded-lg border border-border bg-card px-4 py-2.5 text-sm font-semibold transition hover:bg-muted disabled:opacity-50 disabled:cursor-not-allowed";
const primaryButton = "rounded-lg bg-primary text-primary-foreground px-4 py-2.5 text-sm font-semibold transition hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed";
const products = ["collections","recurring","batch","refunds","payment_links","pos"] as const;
type Environment = "sandbox" | "production";
type SandboxMandate = {id:string;token_id:string;reference:string;maximum_minor:number;currency:"LSL";
  frequency:"once"|"monthly";starts_on:string;ends_on:string;state:"sandbox_test"|"revoked";version:number;
  consent_verified:false;provider_certified:false;payment_enabled:false;dispatch_enabled:false;posting_enabled:false};
function validMandate(value:unknown):value is SandboxMandate{
  if(!value||typeof value!=="object")return false;
  const m=value as SandboxMandate;
  const guid=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  return typeof m.id==="string"&&guid.test(m.id)&&typeof m.token_id==="string"&&guid.test(m.token_id)&&
    typeof m.reference==="string"&&/^[A-Za-z0-9_.-]{1,64}$/.test(m.reference)&&
    Number.isSafeInteger(m.maximum_minor)&&m.maximum_minor>0&&m.maximum_minor<=100000&&m.currency==="LSL"&&
    ["once","monthly"].includes(m.frequency)&&/^\d{4}-\d{2}-\d{2}$/.test(m.starts_on)&&/^\d{4}-\d{2}-\d{2}$/.test(m.ends_on)&&
    ["sandbox_test","revoked"].includes(m.state)&&Number.isSafeInteger(m.version)&&m.version>=0&&
    [m.consent_verified,m.provider_certified,m.payment_enabled,m.dispatch_enabled,m.posting_enabled].every(x=>x===false);
}
type SandboxInstallment={id:string;mandate_id:string;period:string;due_on:string;amount_minor:number;currency:"LSL";state:"sandbox_planned"|"sandbox_held"|"sandbox_cancel";version:number;mandate_version:number;consent_verified:false;balance_verified:false;execution_authorized:false;dispatch_enabled:false;posting_enabled:false;retry_authorized:false};
function validInstallment(value:unknown,mandateId:string):value is SandboxInstallment{
  if(!value||typeof value!=="object")return false;
  const i=value as SandboxInstallment;
  return typeof i.id==="string"&&/^[0-9a-f-]{36}$/.test(i.id)&&i.mandate_id===mandateId&&
    typeof i.period==="string"&&/^(once|[0-9]{4}-[0-9]{2})$/.test(i.period)&&
    typeof i.due_on==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(i.due_on)&&
    Number.isSafeInteger(i.amount_minor)&&i.amount_minor>0&&i.amount_minor<=100000&&i.currency==="LSL"&&
    ["sandbox_planned","sandbox_held","sandbox_cancel"].includes(i.state)&&
    Number.isSafeInteger(i.version)&&i.version>=0&&Number.isSafeInteger(i.mandate_version)&&i.mandate_version>=0&&
    [i.consent_verified,i.balance_verified,i.execution_authorized,i.dispatch_enabled,i.posting_enabled,i.retry_authorized].every(v=>v===false);
}
type RepaymentPreview=SandboxInstallment & {
  outcome:"nothing_due"|"mandate_limit_reached"|"amount_change_requires_permission"|"amount_prepared";
  source:"hypothetical_lender_amount";requested_minor:number;outstanding_minor:number;effective_limit_minor:number;
  proposed_minor:number;hypothetical_remaining_minor:number;assumed_partial_permission:boolean;
  debt_verified:false;partial_permission_verified:false;reservation_created:false;
};
function validRepaymentPreview(value:unknown,m:SandboxMandate,i:SandboxInstallment,debt:number,requested:number,partial:boolean):value is RepaymentPreview{
  if(!validInstallment(value,m.id))return false;
  const d=value as RepaymentPreview;
  if(d.id!==i.id||d.version!==i.version||d.mandate_version!==m.version||d.state!=="sandbox_planned"||
    d.due_on!==i.due_on||d.period!==i.period||d.amount_minor!==i.amount_minor||
    d.source!=="hypothetical_lender_amount"||d.outstanding_minor!==debt||d.requested_minor!==requested||
    d.assumed_partial_permission!==partial||d.debt_verified!==false||d.partial_permission_verified!==false||
    d.reservation_created!==false||!Number.isSafeInteger(d.effective_limit_minor)||
    d.effective_limit_minor<i.amount_minor||d.effective_limit_minor>m.maximum_minor)return false;
  const cap=Math.min(debt,requested,i.amount_minor,d.effective_limit_minor);
  const outcome=debt===0?"nothing_due":cap<requested&&!partial?"amount_change_requires_permission":"amount_prepared";
  const proposed=outcome==="amount_prepared"?cap:0;
  return d.outcome===outcome&&d.proposed_minor===proposed&&d.hypothetical_remaining_minor===debt-proposed;
}
type DebitAttempt={schema_version:1;source:"fixed_instrument_certification_test";environment:"sandbox";
  audit_id:string;profile_version:number;reference:string;trace:string;amount_minor:100;currency:"LSL";
  outcome:"started"|"reported_test_approval"|"review_required"|"http_review_required"|"response_review_required"|"transport_unavailable";
  http_status:number|null;provider_code:string|null;observed_at:string|null;
  payment_verified:false;provider_certified:false;execution_authorized:false;retry_authorized:false;posting_enabled:false;live_enabled:false};
type DebitStatus={environment:"sandbox";enabled:boolean;attempt:DebitAttempt|null;retry_authorized:false;posting_enabled:false;live_enabled:false};
function validDebitAttempt(value:unknown):value is DebitAttempt{
  if(!value||typeof value!=="object")return false;
  const d=value as DebitAttempt;
  return d.schema_version===1&&d.source==="fixed_instrument_certification_test"&&d.environment==="sandbox"&&
    typeof d.audit_id==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(d.audit_id)&&
    Number.isSafeInteger(d.profile_version)&&d.profile_version>0&&
    typeof d.reference==="string"&&/^cert-debit-[0-9a-f]{32}$/.test(d.reference)&&
    typeof d.trace==="string"&&/^cert-trace-[0-9a-f]{32}$/.test(d.trace)&&
    d.amount_minor===100&&d.currency==="LSL"&&
    ["started","reported_test_approval","review_required","http_review_required","response_review_required","transport_unavailable"].includes(d.outcome)&&
    (d.http_status===null||(Number.isInteger(d.http_status)&&d.http_status>=200&&d.http_status<=599))&&
    (d.provider_code===null||(typeof d.provider_code==="string"&&/^[0-9]{1,3}$/.test(d.provider_code)))&&
    (d.outcome==="started"?(d.observed_at===null&&d.http_status===null&&d.provider_code===null):
      typeof d.observed_at==="string"&&Number.isFinite(Date.parse(d.observed_at)))&&
    (d.outcome!=="reported_test_approval"||(d.http_status===200&&d.provider_code==="0"))&&
    [d.payment_verified,d.provider_certified,d.execution_authorized,d.retry_authorized,d.posting_enabled,d.live_enabled].every(v=>v===false);
}
function validDebitStatus(value:unknown):value is DebitStatus{
  if(!value||typeof value!=="object")return false;
  const d=value as DebitStatus;
  return d.environment==="sandbox"&&typeof d.enabled==="boolean"&&
    (d.attempt===null||validDebitAttempt(d.attempt))&&
    [d.retry_authorized,d.posting_enabled,d.live_enabled].every(v=>v===false);
}
const accountingAccounts=["gateway_fee_receivable","gateway_fee_revenue","synthetic_fee_cash"] as const;
type AccountingAccount=typeof accountingAccounts[number];
type AccountingLine={account:AccountingAccount;debit_minor:number;credit_minor:number};
type AccountingJournal={reference:string;event_id:string;collection_id:string;kind:string;lines:AccountingLine[]};
type AccountingReport={schema_version:1;source:"offline_accounting_fixture";currency:"LSL";mode:"provider_direct";
  event_count:number;journal_count:number;journals:AccountingJournal[];
  trial_balance:Record<AccountingAccount,{debit_minor:number;credit_minor:number}>;
  total_debit_minor:number;total_credit_minor:number;fee_receivable_minor:number;
  hypothetical_fee_revenue_minor:number;synthetic_fee_cash_minor:number;
  actual_recognized_revenue_minor:0;merchant_balance_effect_minor:0;
  provider_certified:false;payment_verified:false;settlement_verified:false;
  execution_authorized:false;posting_enabled:false;live_enabled:false;evidence_sha256:string};
function validAccountingReport(value:unknown,collectionCount?:number):value is AccountingReport{
  if(!value||typeof value!=="object")return false;
  const r=value as AccountingReport;
  const validMinor=(v:unknown):v is number=>typeof v==="number"&&Number.isSafeInteger(v)&&v>=0&&v<=99999999999999;
  const validId=(v:unknown):v is string=>typeof v==="string"&&/^synthetic-[a-z0-9-]{1,48}$/.test(v);
  if(r.schema_version!==1||r.source!=="offline_accounting_fixture"||r.currency!=="LSL"||r.mode!=="provider_direct"||
    r.event_count!==(collectionCount??5)||!Number.isSafeInteger(r.journal_count)||r.journal_count<0||r.journal_count>(collectionCount??5)||
    (collectionCount===undefined&&r.journal_count!==5)||!Array.isArray(r.journals)||r.journals.length!==r.journal_count||
    !r.trial_balance||typeof r.trial_balance!=="object"||Object.keys(r.trial_balance).length!==accountingAccounts.length||
    r.actual_recognized_revenue_minor!==0||r.merchant_balance_effect_minor!==0||
    ![r.provider_certified,r.payment_verified,r.settlement_verified,r.execution_authorized,r.posting_enabled,r.live_enabled].every(x=>x===false)||
    typeof r.evidence_sha256!=="string"||!/^[0-9a-f]{64}$/.test(r.evidence_sha256)||
    ![r.total_debit_minor,r.total_credit_minor,r.fee_receivable_minor,r.hypothetical_fee_revenue_minor,r.synthetic_fee_cash_minor].every(validMinor))return false;
  const totals:AccountingReport["trial_balance"]={gateway_fee_receivable:{debit_minor:0,credit_minor:0},
    gateway_fee_revenue:{debit_minor:0,credit_minor:0},synthetic_fee_cash:{debit_minor:0,credit_minor:0}};
  const events=new Set<string>();
  for(const j of r.journals){
    if(!j||!validId(j.event_id)||!validId(j.collection_id)||j.reference!=="iveri:synthetic:"+j.event_id||
      events.has(j.event_id)||(collectionCount!==undefined&&j.kind!=="collection")||!["collection","refund","fee_receipt","void_with_fee_waiver"].includes(j.kind)||
      !Array.isArray(j.lines)||j.lines.length!==2)return false;
    events.add(j.event_id);
    let debits=0,credits=0;
    const accounts=new Set<AccountingAccount>();
    for(const l of j.lines){
      if(!l||!accountingAccounts.includes(l.account)||accounts.has(l.account)||!validMinor(l.debit_minor)||!validMinor(l.credit_minor)||
        (l.debit_minor>0)===(l.credit_minor>0))return false;
      accounts.add(l.account);
      totals[l.account].debit_minor+=l.debit_minor;totals[l.account].credit_minor+=l.credit_minor;
      debits+=l.debit_minor;credits+=l.credit_minor;
    }
    if(debits!==credits||debits<=0)return false;
    const debit=j.lines.find(l=>l.debit_minor>0)?.account;
    const credit=j.lines.find(l=>l.credit_minor>0)?.account;
    const expected=j.kind==="fee_receipt"?["synthetic_fee_cash","gateway_fee_receivable"]:
      j.kind==="void_with_fee_waiver"?["gateway_fee_revenue","gateway_fee_receivable"]:["gateway_fee_receivable","gateway_fee_revenue"];
    if(debit!==expected[0]||credit!==expected[1])return false;
  }
  const debit=accountingAccounts.reduce((sum,a)=>sum+totals[a].debit_minor,0);
  const credit=accountingAccounts.reduce((sum,a)=>sum+totals[a].credit_minor,0);
  return accountingAccounts.every(a=>r.trial_balance[a]?.debit_minor===totals[a].debit_minor&&r.trial_balance[a]?.credit_minor===totals[a].credit_minor)&&
    debit===credit&&debit===r.total_debit_minor&&credit===r.total_credit_minor&&
    totals.gateway_fee_receivable.debit_minor-totals.gateway_fee_receivable.credit_minor===r.fee_receivable_minor&&
    totals.gateway_fee_revenue.credit_minor-totals.gateway_fee_revenue.debit_minor===r.hypothetical_fee_revenue_minor&&
    totals.synthetic_fee_cash.debit_minor-totals.synthetic_fee_cash.credit_minor===r.synthetic_fee_cash_minor&&
    r.fee_receivable_minor+r.synthetic_fee_cash_minor===r.hypothetical_fee_revenue_minor;
}
const accountingMoney=(minor:number)=>"M"+(minor/100).toLocaleString("en-LS",{minimumFractionDigits:2,maximumFractionDigits:2});
const accountingLabels:Record<AccountingAccount,string>={gateway_fee_receivable:"Gateway fee receivable",gateway_fee_revenue:"Hypothetical gateway fee revenue",synthetic_fee_cash:"Synthetic fee cash"};
type StatusObservation=Omit<DebitAttempt,"source"|"outcome">&{
  source:"certification_status_enquiry";debit_audit_id:string;
  outcome:DebitAttempt["outcome"]|"correlation_mismatch";
  comparison:"review_required"|"consistent_reported_outcome"|"conflicting_reported_outcome"|"previous_outcome_uncertain"
};
type CertificationHistory={environment:"sandbox";enabled:boolean;observations:StatusObservation[];retry_authorized:false;posting_enabled:false;live_enabled:false};
function validStatusObservation(value:unknown,original:DebitAttempt):value is StatusObservation{
  if(!value||typeof value!=="object")return false;
  const d=value as StatusObservation;
  if(d.source!=="certification_status_enquiry"||d.debit_audit_id!==original.audit_id||
    d.audit_id===original.audit_id||d.profile_version!==original.profile_version||
    d.reference!==original.reference||d.trace!==original.trace||
    !validDebitAttempt({...d,source:"fixed_instrument_certification_test",
      outcome:d.outcome==="correlation_mismatch"?"response_review_required":d.outcome}))return false;
  if(d.outcome==="reported_test_approval"||d.outcome==="review_required"){
    return d.http_status===200&&d.provider_code!==null&&
      ["consistent_reported_outcome","conflicting_reported_outcome","previous_outcome_uncertain"].includes(d.comparison);
  }
  return d.comparison==="review_required";
}
function validCertificationHistory(value:unknown,original:DebitAttempt):value is CertificationHistory{
  if(!value||typeof value!=="object")return false;
  const d=value as CertificationHistory;
  return d.environment==="sandbox"&&typeof d.enabled==="boolean"&&
    Array.isArray(d.observations)&&d.observations.length<=3&&
    d.observations.every(o=>validStatusObservation(o,original))&&
    new Set(d.observations.map(o=>o.audit_id)).size===d.observations.length&&
    [d.retry_authorized,d.posting_enabled,d.live_enabled].every(v=>v===false);
}
const statusConfirmations=[
  {key:"confirm_test_application",label:"Bank approved the original Test application"},
  {key:"confirm_legacy_authentication",label:"Bank approved legacy authentication for this enquiry"},
  {key:"confirm_readonly_only",label:"Bank approved a read-only status enquiry only"}
] as const;
const emptyStatusConfirmations={confirm_test_application:false,confirm_legacy_authentication:false,confirm_readonly_only:false};
const comparisonLabels={review_required:"Manual review required",consistent_reported_outcome:"Consistent reported outcome",
  conflicting_reported_outcome:"Conflicting reported outcome",previous_outcome_uncertain:"Original outcome uncertain"};
const debitConfirmations=[
  {key:"confirm_test_application",label:"Nedbank approved this Test application"},
  {key:"confirm_legacy_authentication",label:"Nedbank approved legacy certificate authentication"},
  {key:"confirm_test_instrument",label:"Nedbank approved the fixed synthetic test instrument and expiry"},
  {key:"confirm_lsl_test_debit",label:"Nedbank approved a M1.00 LSL Test Debit"}
] as const;
const emptyDebitConfirmations={confirm_test_application:false,confirm_legacy_authentication:false,confirm_test_instrument:false,confirm_lsl_test_debit:false};
const emptyMandate={token_id:"",reference:"",maximum_minor:"",starts_on:"",ends_on:"",frequency:"once" as "once"|"monthly"};
type Summary = {
  assessment_schema: 1; activation_decision: "no_go"; sandbox_tokenization_enabled?: boolean;
  authentication_verified: false; network_verified: false;
  local_checks: Record<string,"pass"|"blocked"|"not_configured">;
  external_checks: Record<string,"unverified">;
  environment: Environment; provider_mode: "Test" | "Live"; gateway: string;
  version: number; state: "not_configured" | "certificate_pending" | "staged" | "revoked"; configuration_valid: boolean;
  authentication: "legacy" | "digest" | null; currency: "LSL" | "ZAR" | null;
  products: string[]; reporting_configured: boolean; callback_configured: boolean;
  three_ds_return_configured: boolean; limit_configured: boolean;
  provider_certified: false; dispatch_enabled: false; posting_enabled: false; live_enabled: false;
};
function csrf() {
  const cookie = document.cookie.split(";").map(x=>x.trim()).find(x=>x.startsWith("ipb_csrf="));
  return cookie ? decodeURIComponent(cookie.slice(9)) : "";
}
const localNames = ["dedicated_encryption_key","staged_profile","scope_bound_envelope","credential_format","requested_products","callback_registration","three_ds_return_registration","reporting_configuration","transaction_limit"];
const externalNames = ["gateway_https_transport","provider_credential_authentication","environment_assignment","currency_and_product_permissions","callback_authentication","three_ds_policy","reporting_access","acquirer_certification","production_release_approval"];
function checkMap(value: unknown, names: string[], states: string[]): boolean {
  return !!value && typeof value === "object" && !Array.isArray(value) &&
    Object.keys(value).length === names.length &&
    names.every(name=>Object.hasOwn(value,name) && states.includes((value as Record<string,string>)[name]));
}
function validSummary(value: Summary, environment: Environment): boolean {
  return !!value && value.assessment_schema === 1 && value.activation_decision === "no_go" &&
    (value.sandbox_tokenization_enabled===undefined||typeof value.sandbox_tokenization_enabled==="boolean") &&
    value.authentication_verified === false && value.network_verified === false &&
    checkMap(value.local_checks,localNames,["pass","blocked","not_configured"]) &&
    checkMap(value.external_checks,externalNames,["unverified"]) &&
    value.environment === environment &&
    value.provider_mode === (environment === "sandbox" ? "Test" : "Live") &&
    value.gateway === "https://portal.nedsecure.co.za" && Number.isSafeInteger(value.version) && value.version >= 0 &&
    (["not_configured","staged","revoked"].includes(value.state) ||
      (value.state==="certificate_pending" && environment==="sandbox" && value.version>0 &&
        !value.configuration_valid && value.authentication===null && !value.reporting_configured &&
        value.local_checks.credential_format==="blocked" && value.local_checks.staged_profile==="blocked")) &&
    typeof value.configuration_valid === "boolean" &&
    [null,"legacy","digest"].includes(value.authentication) &&
    [null,"LSL","ZAR"].includes(value.currency) &&
    Array.isArray(value.products) && value.products.every(p=>products.some(x=>x===p)) &&
    [value.reporting_configured,value.callback_configured,value.three_ds_return_configured,value.limit_configured].every(v=>typeof v==="boolean") &&
    value.provider_certified === false && value.dispatch_enabled === false &&
    value.posting_enabled === false && value.live_enabled === false;
}
type TransportResult = {schema_version:1; environment:Environment; shared_gateway:true; endpoint:string; method:"HEAD";
  outcome:"https_reachable"|"transport_unavailable"; http_status:number|null; observed_at:string; audit_id:string;
  transport_reachable:boolean; authentication_verified:false; provider_certified:false; execution_authorized:false;
  dispatch_enabled:false; posting_enabled:false; live_enabled:false};
function validTransport(value:TransportResult,environment:Environment){
  return !!value && value.schema_version===1 && value.environment===environment && value.shared_gateway===true &&
    value.endpoint==="https://portal.nedsecure.co.za/api/transactions" && value.method==="HEAD" &&
    typeof value.observed_at==="string" && Number.isFinite(Date.parse(value.observed_at)) && typeof value.audit_id==="string" &&
    ((value.outcome==="https_reachable" && value.transport_reachable===true && typeof value.http_status==="number" &&
      Number.isInteger(value.http_status) && value.http_status>=200 && value.http_status<=599) ||
      (value.outcome==="transport_unavailable" && value.transport_reachable===false && value.http_status===null)) &&
    value.authentication_verified===false && value.provider_certified===false && value.execution_authorized===false &&
    value.dispatch_enabled===false && value.posting_enabled===false && value.live_enabled===false;
}
type RehearsalResult = {schema_version:1; environment:"sandbox"; profile_version:number;
  authentication:"digest"|"legacy"; command:"TransactionStatus"; mode:"Test";
  credential_format:"passed_locally"; enquiry_preparation:"passed_locally"; digest_signing:"passed_locally"|"not_applicable";
  outcome:"offline_rehearsal_passed"; provider_authentication:"unverified"; network_request_sent:false;
  authentication_verified:false; provider_certified:false; execution_authorized:false; dispatch_enabled:false;
  posting_enabled:false; live_enabled:false; observed_at:string; audit_id:string};
function validRehearsal(value:RehearsalResult,profile:Summary){
  return !!value && value.schema_version===1 && value.environment==="sandbox" &&
    value.profile_version===profile.version && value.authentication===profile.authentication &&
    value.command==="TransactionStatus" && value.mode==="Test" &&
    value.credential_format==="passed_locally" && value.enquiry_preparation==="passed_locally" &&
    value.digest_signing===(value.authentication==="digest"?"passed_locally":"not_applicable") &&
    value.outcome==="offline_rehearsal_passed" && value.provider_authentication==="unverified" &&
    value.network_request_sent===false && value.authentication_verified===false && value.provider_certified===false &&
    value.execution_authorized===false && value.dispatch_enabled===false && value.posting_enabled===false &&
    value.live_enabled===false && typeof value.observed_at==="string" && Number.isFinite(Date.parse(value.observed_at)) &&
    typeof value.audit_id==="string";
}
const suiteScenarios=["debit_approved","debit_declined","debit_timeout","status_mismatch","authorisation_envelope","refund_plan","excess_refund_block","authorisation_reversal_plan","void_plan","recurring_plan","revoked_mandate_block"];
type SuiteRow={scenario:string;observed:string;expected:string;passed:boolean};
type SuiteSafety={source:"offline_fixture";environment:"sandbox";network_request_sent:false;provider_certified:false;execution_authorized:false;dispatch_enabled:false;posting_enabled:false;live_enabled:false};
type SuiteHistoryRow={audit_id:string;observed_at:string;passed:number;total:number;suite_version:1};
type SuiteReport=SuiteSafety & SuiteHistoryRow & {currency:"LSL";fixture_amount_minor:2000;results:SuiteRow[]};
function safeSuite(value:SuiteSafety){
  return !!value&&value.source==="offline_fixture"&&value.environment==="sandbox"&&value.network_request_sent===false&&
    value.provider_certified===false&&value.execution_authorized===false&&value.dispatch_enabled===false&&value.posting_enabled===false&&value.live_enabled===false;
}
function validHistoryRow(row:SuiteHistoryRow){
  return !!row&&row.suite_version===1&&row.total===suiteScenarios.length&&Number.isInteger(row.passed)&&row.passed>=0&&row.passed<=row.total&&
    typeof row.audit_id==="string"&&typeof row.observed_at==="string"&&Number.isFinite(Date.parse(row.observed_at));
}
function validSuite(report:SuiteReport){
  return safeSuite(report)&&validHistoryRow(report)&&report.currency==="LSL"&&report.fixture_amount_minor===2000&&
    Array.isArray(report.results)&&report.results.length===suiteScenarios.length&&
    report.results.every((r,i)=>!!r&&r.scenario===suiteScenarios[i]&&typeof r.expected==="string"&&typeof r.observed==="string"&&
      typeof r.passed==="boolean"&&r.passed===(r.expected===r.observed))&&report.results.filter(r=>r.passed).length===report.passed;
}
type SettlementModel="provider_direct"|"payfac_custody";
type CustodyLine={account:string;debit_minor:number;credit_minor:number};
type CustodyAccounting={gross_minor:number;provider_cost_minor:number;hypothetical_commission_minor:number;merchant_payable_minor:number;synthetic_payout_minor:number;outstanding_merchant_payable_minor:number;synthetic_custody_cash_minor:number;hypothetical_retained_commission_minor:number;actual_recognized_revenue_minor:number;merchant_balance_effect_minor:number;actual_payout_minor:number;journal_count:number;journals:{reference:string;kind:string;lines:CustodyLine[]}[];trial_balance:Record<string,{debit_minor:number;credit_minor:number}>;total_debit_minor:number;total_credit_minor:number};
type CustodyPreview={schema_version:1;source:string;mode:string;currency:string;pricing:string;outcome:string;status:string;reasons:string[];blockers:string[];evidence_sha256:string;provider_net_minor:number;bank_total_minor:number;bank_difference_minor:number;bank_authenticated:boolean;settlement_verified:boolean;posting_enabled:boolean;execution_authorized:boolean;payout_authorized:boolean;persisted:boolean;live_enabled:boolean;accounting:CustodyAccounting|null};
function custodyPayoutRows(raw:string){
  const seen=new Set<string>();
  const rows=raw.trim()?raw.trim().split(/\r?\n/):[];
  if(rows.length>1000)throw Error("Too many payouts");
  return rows.map(line=>{const [reference,amount,...extra]=line.split(",");
    if(extra.length||!/^[A-Za-z0-9_.-]{1,64}$/.test(reference)||seen.has(reference)||!/^[1-9]\d{0,9}$/.test(amount))throw Error("Invalid payout fixture");
    seen.add(reference);return {reference,amount_minor:Number(amount)};
  });
}
function validCustodyPreview(value:unknown,expected:ReturnType<typeof settlementRows>,reported:ReturnType<typeof settlementRows>,payouts:ReturnType<typeof custodyPayoutRows>):value is CustodyPreview{
  if(!value||typeof value!=="object")return false;
  const r=value as CustodyPreview;
  const nonnegative=(n:unknown)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
  const base=[...postingBlockers,"approved_payfac_custody_required"];
  if(r.schema_version!==1||r.source!=="offline_custody_fixture"||r.mode!=="payfac_custody"||r.currency!=="LSL"||r.pricing!=="default_card_collection_fixture"||
    ![r.bank_authenticated,r.settlement_verified,r.posting_enabled,r.execution_authorized,r.payout_authorized,r.persisted,r.live_enabled].every(v=>v===false)||
    !/^[0-9a-f]{64}$/.test(r.evidence_sha256)||!Array.isArray(r.blockers)||new Set(r.blockers).size!==r.blockers.length||!base.every(b=>r.blockers.includes(b))||
    !Array.isArray(r.reasons)||!r.reasons.every(b=>settlementReasons.some(v=>v===b))||new Set(r.reasons).size!==r.reasons.length||
    !nonnegative(r.bank_total_minor)||r.provider_net_minor!==reported.reduce((n,x)=>n+x.gross_minor-x.provider_cost_minor,0)||r.bank_difference_minor!==r.bank_total_minor-r.provider_net_minor)return false;
  const same=expected.length===reported.length&&expected.every(x=>reported.some(y=>x.recon_reference===y.recon_reference&&x.gross_minor===y.gross_minor&&x.provider_cost_minor===y.provider_cost_minor));
  if(r.reasons.includes("missing_collection_evidence")!==(!expected.length||!reported.length)||r.reasons.includes("bank_net_mismatch")!==(r.bank_difference_minor!==0))return false;
  const impossible=expected.some(x=>x.provider_cost_minor+Math.floor((x.gross_minor+50)/100)>x.gross_minor);
  if(r.status==="blocked")return r.accounting===null&&r.blockers.length===base.length+1&&((r.outcome==="review_required"&&r.reasons.length>0&&r.blockers.includes("settlement_discrepancy"))||(r.outcome==="matched_fixture"&&r.reasons.length===0&&same&&impossible&&r.blockers.includes("accounting_preview_unavailable")));
  if(r.status!=="preview_available"||r.outcome!=="matched_fixture"||r.reasons.length||!same||!expected.length||impossible||r.bank_difference_minor!==0||r.blockers.length!==base.length||!r.accounting)return false;
  const a=r.accounting,gross=expected.reduce((n,x)=>n+x.gross_minor,0),cost=expected.reduce((n,x)=>n+x.provider_cost_minor,0),fee=expected.reduce((n,x)=>n+Math.floor((x.gross_minor+50)/100),0),paid=payouts.reduce((n,x)=>n+x.amount_minor,0),payable=gross-cost-fee;
  if(paid>payable||a.gross_minor!==gross||a.provider_cost_minor!==cost||a.hypothetical_commission_minor!==fee||a.hypothetical_retained_commission_minor!==fee||a.merchant_payable_minor!==payable||a.synthetic_payout_minor!==paid||a.outstanding_merchant_payable_minor!==payable-paid||a.synthetic_custody_cash_minor!==gross-cost-paid||
    ![a.actual_recognized_revenue_minor,a.merchant_balance_effect_minor,a.actual_payout_minor].every(n=>n===0)||!Array.isArray(a.journals)||a.journal_count!==a.journals.length||!a.trial_balance)return false;
  const accounts=["provider_clearing","merchant_payable","gateway_fee_revenue","synthetic_custody_cash"];
  const totals:Record<string,{debit_minor:number;credit_minor:number}>=Object.fromEntries(accounts.map(k=>[k,{debit_minor:0,credit_minor:0}]));
  const refs=new Set<string>();
  for(const j of a.journals){
    if(!j||!/^[a-z]+:custody:[0-9a-f]{40}$/.test(j.reference)||refs.has(j.reference)||!["collection","bank_receipt","merchant_payout"].includes(j.kind)||!Array.isArray(j.lines)||!j.lines.length)return false;
    refs.add(j.reference);let d=0,c=0;
    for(const l of j.lines){if(!l||!accounts.includes(l.account)||!nonnegative(l.debit_minor)||!nonnegative(l.credit_minor)||(!l.debit_minor===!l.credit_minor))return false;
      d+=l.debit_minor;c+=l.credit_minor;totals[l.account].debit_minor+=l.debit_minor;totals[l.account].credit_minor+=l.credit_minor;}
    if(d!==c)return false;
  }
  if(Object.keys(a.trial_balance).length!==accounts.length||!accounts.every(k=>a.trial_balance[k]?.debit_minor===totals[k].debit_minor&&a.trial_balance[k]?.credit_minor===totals[k].credit_minor))return false;
  const d=gross-cost+gross-cost+paid;
  return a.total_debit_minor===d&&a.total_credit_minor===d&&Object.values(totals).reduce((n,x)=>n+x.debit_minor,0)===d&&Object.values(totals).reduce((n,x)=>n+x.credit_minor,0)===d&&
    totals.provider_clearing.debit_minor===gross-cost&&totals.provider_clearing.credit_minor===gross-cost&&totals.merchant_payable.debit_minor===paid&&totals.merchant_payable.credit_minor===payable&&totals.gateway_fee_revenue.debit_minor===0&&totals.gateway_fee_revenue.credit_minor===fee&&totals.synthetic_custody_cash.debit_minor===gross-cost&&totals.synthetic_custody_cash.credit_minor===paid;
}

type SettlementInput={acquirer:string;merchant_usn:string;cycle:string;expected:string;reported:string;bank_csv:string};
const emptySettlement: SettlementInput={acquirer:"",merchant_usn:"",cycle:"",expected:"",reported:"",bank_csv:""};
const sampleSettlement: SettlementInput={acquirer:"Nedbank-fixture",merchant_usn:"000001",cycle:"00001",
  expected:"00000001,200000,3000",reported:"00000001,200000,3000",
  bank_csv:"acquirer,merchant_usn,cycle,deposit_reference,amount_minor,currency\nNedbank-fixture,000001,00001,fixture-1,197000,LSL\n"};
function settlementRows(raw:string){
  if(raw.length>100000)throw Error("Fixture too large");
  const lines=raw.trim()?raw.trim().split(/\r?\n/):[];
  if(lines.length>1000)throw Error("Too many rows");
  const seen=new Set<string>();
  return lines.map(line=>{
    const [ref,gross,cost,...extra]=line.split(",");
    if(extra.length||!/^\d{8}$/.test(ref)||seen.has(ref)||!(/^[1-9]\d{0,9}$/.test(gross))||!(/^(0|[1-9]\d{0,9})$/.test(cost))||Number(cost)>Number(gross))throw Error("Invalid fixture row");
    seen.add(ref);
    return {recon_reference:ref,gross_minor:Number(gross),provider_cost_minor:Number(cost)};
  });
}
const settlementReasons=["missing_collection_evidence","transaction_discrepancy","missing_bank_evidence","bank_net_mismatch"] as const;
const postingBlockers=["nedbank_certification_required","independent_transaction_evidence_required","authenticated_bank_settlement_required","approved_merchant_agreement_required","production_activation_required"] as const;
type PostingRehearsal={schema_version:1;source:"offline_posting_rehearsal";currency:"LSL";pricing:"default_card_collection_fixture";
  evidence_sha256:string;status:"blocked"|"preview_available";blockers:string[];accounting:AccountingReport|null;
  posting_enabled:false;execution_authorized:false;settlement_verified:false;persisted:false};
function validPostingRehearsal(value:unknown,matched:boolean,expected:{gross_minor:number;provider_cost_minor:number}[]):value is PostingRehearsal{
  if(!value||typeof value!=="object")return false;
  const p=value as PostingRehearsal;
  if(p.schema_version!==1||p.source!=="offline_posting_rehearsal"||p.currency!=="LSL"||p.pricing!=="default_card_collection_fixture"||
    ![p.posting_enabled,p.execution_authorized,p.settlement_verified,p.persisted].every(v=>v===false)||
    typeof p.evidence_sha256!=="string"||!/^[0-9a-f]{64}$/.test(p.evidence_sha256)||!Array.isArray(p.blockers)||
    !postingBlockers.every(b=>p.blockers.includes(b))||new Set(p.blockers).size!==p.blockers.length)return false;
  if(!matched)return p.status==="blocked"&&p.accounting===null&&p.blockers.length===6&&p.blockers.includes("settlement_discrepancy");
  const fees=expected.map(row=>Math.floor((row.gross_minor+50)/100));
  if(expected.some((row,i)=>row.provider_cost_minor+fees[i]>row.gross_minor))return p.status==="blocked"&&p.accounting===null&&p.blockers.length===6&&p.blockers.includes("accounting_preview_unavailable");
  if(p.status!=="preview_available"||p.blockers.length!==5||!validAccountingReport(p.accounting,expected.length))return false;
  const a=p.accounting;
  return a.synthetic_fee_cash_minor===0&&a.fee_receivable_minor===fees.reduce((sum,n)=>sum+n,0)&&
    JSON.stringify(a.journals.map(j=>j.lines.reduce((sum,l)=>sum+l.debit_minor,0)).sort((a,b)=>a-b))===JSON.stringify(fees.filter(n=>n>0).sort((a,b)=>a-b));
}

type SettlementPreview={posting_rehearsal:PostingRehearsal;schema_version:1;format:"internal_normalized_csv";source:"offline_fixture";currency:"LSL";
  outcome:"matched_fixture"|"review_required";reasons:string[];transaction_discrepancies:number;deposit_count:number;
  expected_provider_net_minor:number;reported_provider_net_minor:number;bank_total_minor:number;
  bank_difference_minor:number;transaction_net_difference_minor:number;evidence_sha256:string;
  commission_billed_separately:true;bank_authenticated:false;persisted:false;settlement_verified:false;posting_enabled:false;execution_authorized:false};
function validSettlementPreview(value:unknown):value is SettlementPreview{
  if(!value||typeof value!=="object")return false;
  const r=value as SettlementPreview;
  const nonnegative=(n:unknown,max=9999999999000)=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0&&n<=max;
  return r.schema_version===1&&r.format==="internal_normalized_csv"&&r.source==="offline_fixture"&&r.currency==="LSL"&&
    r.commission_billed_separately===true&&[r.bank_authenticated,r.persisted,r.settlement_verified,r.posting_enabled,r.execution_authorized].every(v=>v===false)&&
    typeof r.evidence_sha256==="string"&&/^[0-9a-f]{64}$/.test(r.evidence_sha256)&&
    nonnegative(r.deposit_count,1000)&&nonnegative(r.transaction_discrepancies,2000)&&
    [r.expected_provider_net_minor,r.reported_provider_net_minor,r.bank_total_minor].every(n=>nonnegative(n))&&
    Number.isSafeInteger(r.bank_difference_minor)&&r.bank_difference_minor===r.bank_total_minor-r.reported_provider_net_minor&&
    Number.isSafeInteger(r.transaction_net_difference_minor)&&r.transaction_net_difference_minor===r.reported_provider_net_minor-r.expected_provider_net_minor&&
    Array.isArray(r.reasons)&&new Set(r.reasons).size===r.reasons.length&&r.reasons.every(v=>settlementReasons.some(reason=>reason===v))&&
    r.reasons.includes("missing_bank_evidence")===(r.deposit_count===0)&&
    r.reasons.includes("transaction_discrepancy")===(r.transaction_discrepancies>0)&&
    r.reasons.includes("bank_net_mismatch")===(r.bank_difference_minor!==0)&&
    r.outcome===(r.reasons.length?"review_required":"matched_fixture");
}

const certificationChecks=["offline_transaction_suite","gateway_enquiry","tokenization","debit_attempt","status_observations"] as const;
const certificationBlockers=["bank_approved_test_instrument_and_application","nedbank_sandbox_certification","native_authenticated_settlement_report","approved_merchant_commercial_terms","certified_financial_posting","production_activation_approval"] as const;
const certificationStates={not_recorded:"Not recorded",offline_only:"Offline checks only",reported_only:"Reported result only",stale_or_unbound:"Stale or unbound evidence",review_required:"Review required",merchant_attempt_reserved:"Merchant attempt already reserved"} as const;
type ReadinessInventory={schema_version:1;environment:"sandbox";source:"internal_evidence_inventory";profile_version:number;profile_valid:boolean;
  checks:Record<typeof certificationChecks[number],keyof typeof certificationStates>;merchant_debit_attempt_reserved:boolean;
  network_switches:Record<"readonly"|"tokenization"|"debit_test",boolean>;external_blockers:string[];release_decision:"no_go";
  provider_certified:false;payment_verified:false;settlement_verified:false;retry_authorized:false;execution_authorized:false;dispatch_enabled:false;posting_enabled:false;live_enabled:false};
function validReadinessInventory(value:unknown):value is ReadinessInventory{
  if(!value||typeof value!=="object")return false;
  const r=value as ReadinessInventory;
  return r.schema_version===1&&r.environment==="sandbox"&&r.source==="internal_evidence_inventory"&&r.release_decision==="no_go"&&
    Number.isSafeInteger(r.profile_version)&&r.profile_version>=0&&typeof r.profile_valid==="boolean"&&typeof r.merchant_debit_attempt_reserved==="boolean"&&
    !!r.checks&&Object.keys(r.checks).length===certificationChecks.length&&certificationChecks.every(k=>Object.prototype.hasOwnProperty.call(certificationStates,r.checks[k]))&&
    r.merchant_debit_attempt_reserved===(r.checks.debit_attempt!=="not_recorded")&&
    !!r.network_switches&&Object.keys(r.network_switches).length===3&&["readonly","tokenization","debit_test"].every(k=>typeof r.network_switches[k as keyof ReadinessInventory["network_switches"]]==="boolean")&&
    Array.isArray(r.external_blockers)&&r.external_blockers.length===certificationBlockers.length&&certificationBlockers.every(k=>r.external_blockers.includes(k))&&
    [r.provider_certified,r.payment_verified,r.settlement_verified,r.retry_authorized,r.execution_authorized,r.dispatch_enabled,r.posting_enabled,r.live_enabled].every(v=>v===false);
}
const reportChecks={empty_envelope:"unverified_only",unknown_rows:"unverified_only",count_conflict:"rejected",wrong_filename:"rejected",path_traversal:"rejected",extra_member:"rejected",xml_declaration:"rejected",wrong_direction:"rejected"} as const;
const reportBlockers=["nedbank_report_schema","authenticated_redacted_sample","bank_approved_settlement_mapping"] as const;
type ReportRehearsal={schema_version:1;environment:"sandbox";source:"fixed_archive_fixtures";checks:typeof reportChecks;blockers:string[];
  native_schema_verified:false;bank_authenticated:false;rows_extracted:false;settlement_verified:false;persisted:false;network_requested:false;posting_enabled:false;live_enabled:false};
function validReportRehearsal(value:unknown):value is ReportRehearsal{
  if(!value||typeof value!=="object")return false;
  const r=value as ReportRehearsal;
  return r.schema_version===1&&r.environment==="sandbox"&&r.source==="fixed_archive_fixtures"&&
    !!r.checks&&Object.keys(r.checks).length===Object.keys(reportChecks).length&&Object.entries(reportChecks).every(([k,v])=>r.checks[k as keyof typeof reportChecks]===v)&&
    Array.isArray(r.blockers)&&r.blockers.length===reportBlockers.length&&reportBlockers.every(k=>r.blockers.includes(k))&&
    [r.native_schema_verified,r.bank_authenticated,r.rows_extracted,r.settlement_verified,r.persisted,r.network_requested,r.posting_enabled,r.live_enabled].every(v=>v===false);
}
type ReportRequestRehearsal={schema_version:1;environment:"sandbox";profile_version:number;source:"local_request_preparation";command:"RECON";mode:"Test";format:"XML";request_prepared:true;bank_authenticated:false;network_requested:false;settlement_verified:false;persisted:false;posting_enabled:false;live_enabled:false};
function validReportRequest(value:unknown,version:number):value is ReportRequestRehearsal{
  if(!value||typeof value!=="object")return false;
  const r=value as ReportRequestRehearsal;
  return r.schema_version===1&&r.environment==="sandbox"&&r.profile_version===version&&r.source==="local_request_preparation"&&r.command==="RECON"&&r.mode==="Test"&&r.format==="XML"&&r.request_prepared===true&&
    [r.bank_authenticated,r.network_requested,r.settlement_verified,r.persisted,r.posting_enabled,r.live_enabled].every(v=>v===false);
}
type SectionTab="credentials"|"diagnostics"|"tests"|"settlement"|"readiness";
function Tabs<T extends string>({id,label,items,value,onChange,disabled=false}:{id:string;label:string;items:readonly {id:T;label:string}[];value:T;onChange:(value:T)=>void;disabled?:boolean}){
  return <div role="tablist" aria-label={label} className="flex flex-wrap gap-1 rounded-xl border border-border bg-muted/40 p-1.5">
    {items.map((item,index)=><button key={item.id} type="button" role="tab" id={id+"-tab-"+item.id}
      aria-selected={value===item.id} aria-controls={id+"-panel-"+item.id} tabIndex={value===item.id?0:-1}
      disabled={disabled} onClick={()=>onChange(item.id)}
      onKeyDown={event=>{
        const next=event.key==="ArrowRight"?(index+1)%items.length:event.key==="ArrowLeft"?(index+items.length-1)%items.length:event.key==="Home"?0:event.key==="End"?items.length-1:-1;
        if(next<0)return;
        event.preventDefault();
        onChange(items[next].id);
        (event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]'))?.[next]?.focus();
      }}
      className={"min-h-10 flex-1 whitespace-nowrap rounded-lg px-3 py-2 text-sm font-semibold transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-60 "+(value===item.id?"bg-primary text-primary-foreground shadow-sm":"text-muted-foreground hover:bg-card hover:text-foreground")}>{item.label}</button>)}
  </div>;
}
const sectionTabs:readonly {id:SectionTab;label:string}[]=[
  {id:"credentials",label:"Credentials & settings"},{id:"diagnostics",label:"Gateway diagnostics"},
  {id:"tests",label:"Transaction tests"},{id:"settlement",label:"Settlement reconciliation"},{id:"readiness",label:"Readiness & validation"}
];
function EnvironmentPanel({ environment,onBusyChange }: { environment: Environment;onBusyChange:(value:boolean)=>void }) {
  const [section,setSection]=useState<SectionTab>("credentials");
  const tabs=environment==="sandbox"?sectionTabs:sectionTabs.filter(t=>t.id!=="tests"&&t.id!=="settlement");
  const tabId="iveri-"+environment;
  const [merchant,setMerchant] = useState("");
  const [application,setApplication] = useState("");
  const [summary,setSummary] = useState<Summary|null>(null);
  const [enteringIds,setEnteringIds] = useState(false);
  const pending = environment==="sandbox" && summary?.state==="certificate_pending";
  const [readinessInventory,setReadinessInventory]=useState<ReadinessInventory|null>(null);
  const [transport,setTransport] = useState<TransportResult|null>(null);
  const [rehearsal,setRehearsal] = useState<RehearsalResult|null>(null);
  const [gatewayReference,setGatewayReference] = useState("");
  const [gatewayEvidence,setGatewayEvidence] = useState<{outcome:string;http_status:number|null;audit_id:string}|null>(null);
  const [accountingReport,setAccountingReport]=useState<AccountingReport|null>(null);
  const [settlementInput,setSettlementInput]=useState<SettlementInput>(emptySettlement);
  const [settlementPreview,setSettlementPreview]=useState<SettlementPreview|null>(null);
  const [reportRehearsal,setReportRehearsal]=useState<ReportRehearsal|null>(null);
  const [reportCycle,setReportCycle]=useState("");
  const [reportRequest,setReportRequest]=useState<ReportRequestRehearsal|null>(null);
  const [settlementModel,setSettlementModel]=useState<SettlementModel>("provider_direct");
  const [custodyPreview,setCustodyPreview]=useState<CustodyPreview|null>(null);
  const [payoutRows,setPayoutRows]=useState("");
  function resetSettlement(){setSettlementInput(emptySettlement);setSettlementPreview(null);setCustodyPreview(null);setSettlementModel("provider_direct");setPayoutRows("");}
  function editSettlement(key:keyof SettlementInput,value:string){setSettlementInput(old=>({...old,[key]:value}));setSettlementPreview(null);setCustodyPreview(null);setMessage("");}
  const [debitStatus,setDebitStatus]=useState<DebitStatus|null>(null);
  const [debitExpiry,setDebitExpiry]=useState("");
  const [debitConfirmed,setDebitConfirmed]=useState(emptyDebitConfirmations);
  const [certificationHistory,setCertificationHistory]=useState<CertificationHistory|null>(null);
  const [statusConfirmed,setStatusConfirmed]=useState(emptyStatusConfirmations);
  const [statusReloadRequired,setStatusReloadRequired]=useState(true);
  function resetStatusHistory(){setCertificationHistory(null);setStatusConfirmed(emptyStatusConfirmations);setStatusReloadRequired(true);}
  function resetDebit(){resetStatusHistory();setDebitStatus(null);setDebitExpiry("");setDebitConfirmed(emptyDebitConfirmations);}
  const [tokenExpiry,setTokenExpiry] = useState("");
  const [retainToken,setRetainToken] = useState(false);
  const [mandates,setMandates]=useState<SandboxMandate[]|null>(null);
  const [mandateToday,setMandateToday]=useState("");
  const [mandateForm,setMandateForm]=useState(emptyMandate);
  const [assessmentAmount,setAssessmentAmount]=useState("");
  const [mandateAssessment,setMandateAssessment]=useState<{id:string;amount_minor:number;due_on:string}|null>(null);
  const [scheduleAmount,setScheduleAmount]=useState("");
  const [schedule,setSchedule]=useState<{mandate_id:string;today:string;items:SandboxInstallment[]}|null>(null);
  const [previewDebt,setPreviewDebt]=useState("");
  const [previewRequested,setPreviewRequested]=useState("");
  const [previewPartial,setPreviewPartial]=useState(false);
  const [repaymentPreview,setRepaymentPreview]=useState<RepaymentPreview|null>(null);
  function resetPreview(){setRepaymentPreview(null);setPreviewDebt("");setPreviewRequested("");setPreviewPartial(false);}
  function resetSchedule(){setSchedule(null);setScheduleAmount("");resetPreview();}
  function resetMandates(){resetSchedule();setMandates(null);setMandateToday("");setMandateForm(emptyMandate);setAssessmentAmount("");setMandateAssessment(null);}
  const [storedTokens,setStoredTokens] = useState<{id:string;state:"sandbox_test";version:number;payment_enabled:false}[]|null>(null);
  const [tokenEvidence,setTokenEvidence] = useState<{outcome:string;http_status:number|null;provider_code:string|null;audit_id:string;observed_at:string;token_retained:boolean;retention_status:string}|null>(null);
  const [suite,setSuite] = useState<SuiteReport|null>(null);
  const [history,setHistory] = useState<SuiteHistoryRow[]|null>(null);
  const [busy,setLocalBusy] = useState(false);
  function setBusy(value:boolean){if(value){setReadinessInventory(null);setReportRehearsal(null);setReportRequest(null);}setLocalBusy(value);onBusyChange(value);}
  const [message,setMessage] = useState("");
  const [authentication,setAuthentication] = useState<"legacy"|"digest">("digest");
  const [reporting,setReporting] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const inFlight = useRef(false);
  const merchantsQuery=useAdminMerchantsQuery(undefined,{refetchOnMountOrArgChange:true});
  const applicationsQuery=useAdminApplicationsQuery(undefined,{refetchOnMountOrArgChange:true});
  type ScopeOption={id:string;name:string;status:string;merchant_id?:string;environment?:string};
  function validOption(x:unknown):x is ScopeOption {
    if (!x||typeof x!=="object") return false;
    const row=x as Record<string,unknown>;
    return typeof row.id==="string"&&row.id.length>0&&typeof row.name==="string"&&row.status==="active";
  }
  const scopeLoading=merchantsQuery.isFetching||applicationsQuery.isFetching;
  const scopeError=merchantsQuery.isError||applicationsQuery.isError||
    (!scopeLoading&&(!Array.isArray(merchantsQuery.data)||!Array.isArray(applicationsQuery.data)));
  const merchants:ScopeOption[]=Array.isArray(merchantsQuery.data)?merchantsQuery.data.filter(validOption):[];
  const applications:ScopeOption[]=Array.isArray(applicationsQuery.data)?applicationsQuery.data.filter(validOption)
    .filter(a=>a.merchant_id===merchant&&a.environment===(environment==="sandbox"?"test":"live")):[];
  const scoped = !scopeLoading&&!scopeError&&merchants.some(m=>m.id===merchant)&&applications.some(a=>a.id===application);
  function clearForm(savedAuthentication: Summary["authentication"] = null) {
    setEnteringIds(false);
    form.current?.reset();
    setAuthentication(savedAuthentication??"digest");
    setReporting(false);
  }
  function clearScope() {
    setReadinessInventory(null); setReportRehearsal(null); setReportCycle(""); setReportRequest(null); resetSettlement(); setAccountingReport(null); resetDebit(); setTokenExpiry(""); setRetainToken(false); setStoredTokens(null); resetMandates(); setTokenEvidence(null); setGatewayReference(""); setGatewayEvidence(null); setSummary(null); setTransport(null); setRehearsal(null); setSuite(null); setHistory(null); setMessage(""); clearForm();
  }
  async function run(action: "load" | "save" | "draft" | "revoke", values?: FormData) {
    if(action==="draft" && (environment!=="sandbox" || !values || !summary ||
        !["not_configured","revoked"].includes(summary.state))) return;
    if (!scoped || inFlight.current || (action !== "load" && !summary)) return;
    inFlight.current=true; setBusy(true); resetSettlement(); setAccountingReport(null); resetDebit(); setMessage(""); setRehearsal(null); setGatewayReference(""); setGatewayEvidence(null); setTokenExpiry(""); setRetainToken(false); setStoredTokens(null); resetMandates(); setTokenEvidence(null);
    const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
      "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/"+environment;
    let savedAuthentication: Summary["authentication"] = null;
    try {
      let body: string | undefined;
      if(action==="draft" && values && summary){
        body=JSON.stringify({
          expected_version:summary.version,
          test_application_id:String(values.get("testApplication")??"").trim(),
          user_group:String(values.get("testUserGroup")??"").trim(),
          confirm_test_application:values.get("confirmedTest")==="on"
        });
      } else if(action==="save" && values && summary){
        const get=(key:string)=>String(values.get(key)??"");
        body=JSON.stringify({
          expected_version:summary.version,
          certificate_id:get("certificate").trim(),
          ...(pending ? {use_saved_test_ids:true} : {provider_application_id:get("providerApplication").trim()}),
          authentication,
          digest_secret:authentication==="digest"?get("digest"):null,
          currency:get("currency"),
          products:values.getAll("product"),
          callback_url:get("callback").trim()||null,
          three_ds_return_url:get("returnUrl").trim()||null,
          max_amount_minor:get("limit")?Number(get("limit")):null,
          reporting:reporting?{
            ...(pending ? {} : {user_group:get("userGroup").trim()}), username:get("username"),
            password:get("password"), acquirer:get("acquirer").trim(),
            merchant_usn:get("merchantUsn").trim()
          }:null
        });
      } else if(action==="revoke" && summary) {
        body=JSON.stringify({expected_version:summary.version});
      }
      const response=await fetch(url+(action==="revoke"?"/revoke":""),{
        method:action==="load"?"GET":action==="revoke"?"POST":"PUT",
        credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body
      });
      if(!response.ok) {
        setMessage(response.status===409?"Configuration conflict or encryption unavailable. Reload status before retrying.":response.status===422?"Invalid configuration. Verify the bank-issued values and format.":"Unable to complete operation. Check application scope and administrator permissions.");
        setSummary(null); return;
      }
      const data:Summary=await response.json();
      if(!validSummary(data,environment)){setSummary(null);setMessage("Unexpected configuration status. No activation is permitted.");return;}
      setSummary(data);
      savedAuthentication=data.authentication;
      setMessage(action==="draft"?"Test IDs encrypted and saved.":action==="save"?"Encrypted profile staged. No transactions authorized.":action==="revoke"?"Stored credentials removed.":"Configuration status loaded.");
    } catch {
      setSummary(null);setMessage("Configuration request failed. Reload status before retrying.");
    } finally {
      clearForm(savedAuthentication);setBusy(false);inFlight.current=false;
    }
  }
  const debitReady=environment==="sandbox"&&scoped&&summary?.configuration_valid===true&&summary.state==="staged"&&
    summary.authentication==="legacy"&&summary.currency==="LSL"&&summary.products.includes("collections")&&
    summary.limit_configured&&debitStatus?.enabled===true&&debitStatus.attempt===null;
  async function manageDebitCertification(action:"load"|"run"){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    if(action==="run"&&(!debitReady||!summary||!/^(0[1-9]|1[0-2])[0-9]{2}$/.test(debitExpiry)||
      !debitConfirmations.every(c=>debitConfirmed[c.key]===true)))return;
    if(action==="run"&&!window.confirm("Submit exactly one M1.00 Test Debit using the fixed Nedbank-approved synthetic instrument? This is a real sandbox network request. No retries, live payment or ledger posting are permitted."))return;
    const expectedVersion=summary?.version;
    inFlight.current=true;setBusy(true);setMessage("");resetStatusHistory();setDebitStatus(null);
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/debit-certification-test";
      const response=await fetch(url,{method:action==="load"?"GET":"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:action==="run"?JSON.stringify({expected_version:expectedVersion,expiry:debitExpiry,...debitConfirmed}):undefined});
      if(!response.ok)throw new Error("Unavailable");
      const d:unknown=await response.json();
      if(action==="load"){
        if(!validDebitStatus(d))throw new Error("Invalid certification status");
        setDebitStatus(d);
        setMessage("Certification attempt status loaded. No transaction submitted.");
      }else{
        if(!validDebitAttempt(d)||d.profile_version!==expectedVersion||d.outcome==="started")throw new Error("Invalid certification evidence");
        setDebitStatus({environment:"sandbox",enabled:false,attempt:d,retry_authorized:false,posting_enabled:false,live_enabled:false});
        setMessage("Test Debit outcome recorded. Review and reconcile this attempt; no payment verified.");
      }
    }catch{setMessage("Certification status or outcome unavailable. Reload attempt history before proceeding. Never replay an uncertain debit.");}
    finally{setDebitExpiry("");setDebitConfirmed(emptyDebitConfirmations);setBusy(false);inFlight.current=false;}
  }
  const originalDebit=debitStatus?.attempt;
  const canObserveStatus=environment==="sandbox"&&scoped&&!!originalDebit&&
    summary?.configuration_valid===true&&summary.state==="staged"&&summary.authentication==="legacy"&&summary.currency==="LSL"&&
    summary.version===originalDebit.profile_version&&certificationHistory?.enabled===true&&!statusReloadRequired&&
    certificationHistory.observations.length<3&&!certificationHistory.observations.some(o=>o.outcome==="started");
  async function manageCertificationHistory(action:"load"|"observe"){
    if(environment!=="sandbox"||!scoped||!originalDebit||inFlight.current)return;
    if(action==="observe"&&(!canObserveStatus||!summary||!certificationHistory||
      !statusConfirmations.every(c=>statusConfirmed[c.key])))return;
    if(action==="observe"&&!window.confirm("Send one bank-approved, read-only TransactionStatus enquiry for the recorded Test Debit? No new debit, retry or financial posting will be made."))return;
    const original=originalDebit;
    const previous=certificationHistory;
    inFlight.current=true;setBusy(true);setMessage("");setStatusReloadRequired(true);setCertificationHistory(null);
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/debit-certification-test/status";
      const response=await fetch(url,{method:action==="load"?"GET":"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:action==="observe"?JSON.stringify({expected_version:summary?.version,debit_audit_id:original.audit_id,...statusConfirmed}):undefined});
      if(!response.ok)throw new Error("Unavailable");
      const d:unknown=await response.json();
      if(action==="load"){
        if(!validCertificationHistory(d,original))throw new Error("Invalid status history");
        setCertificationHistory(d);setStatusReloadRequired(false);
        setMessage("Status observation history loaded. No bank request sent.");
      }else{
        if(!previous||!validStatusObservation(d,original)||d.outcome==="started"||
          previous.observations.some(o=>o.audit_id===d.audit_id))throw new Error("Invalid status observation");
        setCertificationHistory({...previous,observations:[d,...previous.observations]});
        setMessage("Read-only status evidence recorded. Reload history before any further enquiry. No payment verified.");
      }
    }catch{setMessage("Status history or observation unavailable. Reload history and review the original attempt. No debit replay is permitted.");}
    finally{setStatusConfirmed(emptyStatusConfirmations);setBusy(false);inFlight.current=false;}
  }
  async function previewSettlement(){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setSettlementPreview(null);setCustodyPreview(null);setMessage("");
    try{
      const {acquirer,merchant_usn,cycle,bank_csv}=settlementInput;
      if(!/^[A-Za-z0-9_.-]{1,32}$/.test(acquirer)||!/^\d{5,20}$/.test(merchant_usn)||!/^\d{5,8}$/.test(cycle)||!bank_csv||new TextEncoder().encode(bank_csv).length>256000)throw Error("Invalid scope");
      const expected=settlementRows(settlementInput.expected),reported=settlementRows(settlementInput.reported);
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+"/settlement-cases/"+(settlementModel==="provider_direct"?"csv-preview":"custody-preview");
      const payouts=settlementModel==="payfac_custody"?custodyPayoutRows(payoutRows):[];
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({acquirer,merchant_usn,cycle,bank_csv,expected,reported,...(settlementModel==="payfac_custody"?{settlement_model:settlementModel,payouts}:{})})});
      if(!response.ok)throw Error("Preview unavailable");
      const data:unknown=await response.json();
      if(settlementModel==="payfac_custody"){if(!validCustodyPreview(data,expected,reported,payouts))throw Error("Invalid custody preview");setCustodyPreview(data);return;}
      if(!validSettlementPreview(data)||data.expected_provider_net_minor!==expected.reduce((n,r)=>n+r.gross_minor-r.provider_cost_minor,0)||
        data.reported_provider_net_minor!==reported.reduce((n,r)=>n+r.gross_minor-r.provider_cost_minor,0)||
        data.reasons.includes("missing_collection_evidence")!==(!expected.length||!reported.length)||
        !validPostingRehearsal(data.posting_rehearsal,data.outcome==="matched_fixture",expected))throw Error("Invalid preview");
      setSettlementPreview(data);
    }catch{setMessage("Settlement preview unavailable or invalid. Check synthetic inputs and scope. No settlement evidence displayed.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function prepareReportRequest(){
    if(environment!=="sandbox"||!scoped||inFlight.current||!summary?.configuration_valid||!summary.reporting_configured||!/^\d{5,8}$/.test(reportCycle))return;
    const version=summary.version;
    inFlight.current=true;setBusy(true);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/report-request-rehearsal";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({expected_version:version,acquirer_cycle:reportCycle})});
      if(!response.ok)throw Error("Unavailable");
      const data:unknown=await response.json();
      if(!validReportRequest(data,version))throw Error("Invalid rehearsal");
      setReportRequest(data);
    }catch{setMessage("Report request preparation unavailable or inconsistent. Reload the encrypted profile and check reporting settings.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function runReportRehearsal(){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/report-rehearsal";
      const response=await fetch(url,{method:"GET",credentials:"include",cache:"no-store"});
      if(!response.ok)throw Error("Unavailable");
      const data:unknown=await response.json();
      if(!validReportRehearsal(data))throw Error("Invalid rehearsal");
      setReportRehearsal(data);
    }catch{setMessage("Archive rehearsal unavailable or inconsistent. No report evidence displayed.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function loadCertificationInventory(){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/certification-readiness";
      const response=await fetch(url,{method:"GET",credentials:"include",cache:"no-store"});
      if(!response.ok)throw Error("Unavailable");
      const report:unknown=await response.json();
      if(!validReadinessInventory(report)||(summary&&(report.profile_version!==summary.version||report.profile_valid!==summary.configuration_valid)))throw Error("Invalid inventory");
      setReadinessInventory(report);
    }catch{setMessage("Certification inventory unavailable or inconsistent. Reload profile status; no certification is displayed.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function loadAccountingRehearsal(){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setAccountingReport(null);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/accounting-rehearsal";
      const response=await fetch(url,{method:"GET",credentials:"include",cache:"no-store"});
      if(!response.ok)throw new Error("Unavailable");
      const report:unknown=await response.json();
      if(!validAccountingReport(report))throw new Error("Invalid accounting report");
      setAccountingReport(report);
      setMessage("Synthetic accounting rehearsal loaded. No payment, posting or balance change.");
    }catch{setMessage("Accounting rehearsal unavailable or inconsistent. No financial evidence displayed.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function testTokenization(){
    if(environment!=="sandbox"||!summary?.configuration_valid||summary.state!=="staged"||
       summary.authentication!=="legacy"||summary.sandbox_tokenization_enabled!==true||!scoped||
       inFlight.current||!/^(0[1-9]|1[0-2])[0-9]{2}$/.test(tokenExpiry))return;
    if(!window.confirm("Confirm Nedbank has approved this test application, legacy authentication and the fixed documented test instrument with this expiry. Request one sandbox PANToken? No customer card or financial transaction will be submitted."+ (retainToken?" Retain a successful test token in the encrypted, non-executable test vault?":" Discard the returned token?")))return;
    inFlight.current=true;setBusy(true);setTokenEvidence(null);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/tokenization-test";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({expected_version:summary.version,expiry:tokenExpiry,
          confirm_acquirer_test_application:true,confirm_legacy_authentication:true,confirm_acquirer_test_instrument:true,retain_test_token:retainToken})});
      if(!response.ok){setMessage(response.status===429?"Tokenization cooldown. Review the previous attempt before retrying.":"Sandbox tokenization rejected. Check the server gate, current profile and bank approval.");return;}
      const d=await response.json();
      if(!d||d.schema_version!==1||d.source!=="sandbox_tokenization_test"||d.environment!=="sandbox"||
          d.profile_version!==summary.version||d.command!=="PANToken"||d.authentication!=="legacy"||
          !["reported_test_token","review_required","uncorrelated_gateway_error","correlation_mismatch","http_review_required","response_review_required","transport_unavailable"].includes(d.outcome)||
          d.token_reported!==(d.outcome==="reported_test_token")||(d.token_reported&&d.http_status!==200)||
          !(d.http_status===null||(Number.isInteger(d.http_status)&&d.http_status>=200&&d.http_status<=599))||
          !(d.provider_code===undefined||d.provider_code===null||(typeof d.provider_code==="string"&&/^[0-9]{1,4}$/.test(d.provider_code)&&d.http_status===200&&["reported_test_token","review_required","uncorrelated_gateway_error"].includes(d.outcome)))||
          (d.outcome==="uncorrelated_gateway_error"&&(!d.provider_code||/^0+$/.test(d.provider_code)))||
          (d.outcome==="reported_test_token"&&d.provider_code!==undefined&&d.provider_code!=="0")||
          typeof d.token_retained!=="boolean"||!["not_requested","not_reported","retained","review_required"].includes(d.retention_status)||
          d.token_retained!==(d.retention_status==="retained")||(d.token_retained&&(!retainToken||!d.token_reported||typeof d.retained_token_id!=="string"))||(!d.token_retained&&d.retained_token_id!==null)||
          !["authentication_verified","provider_certified","payment_authorized","execution_authorized","dispatch_enabled","posting_enabled","live_enabled"].every(k=>d[k]===false)||
          typeof d.audit_id!=="string"||typeof d.observed_at!=="string"||!Number.isFinite(Date.parse(d.observed_at))){
        setMessage("Unexpected tokenization evidence. Review the audit record before retrying.");return;
      }
      setTokenEvidence({outcome:d.outcome,http_status:d.http_status,provider_code:d.provider_code??null,audit_id:d.audit_id,observed_at:d.observed_at,token_retained:d.token_retained,retention_status:d.retention_status});
      setStoredTokens(null);
      setMessage(d.token_retained?"Encrypted sandbox test token retained. No payment authorized.":d.retention_status==="review_required"?"Token retention requires review. No token retained by this attempt.":"Sandbox tokenization evidence recorded. No token retained or payment authorized.");
    }catch{setMessage("Tokenization outcome unavailable. Review the audit record before retrying.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function manageStoredTokens(token?:{id:string;version:number}){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    if(token&&!window.confirm("Revoke this local sandbox token and erase its encrypted payload? This does not revoke anything at the bank."))return;
    inFlight.current=true;setBusy(true);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/sandbox-tokens";
      if(token){
        const revoked=await fetch(url+"/"+encodeURIComponent(token.id)+"/revoke",{method:"POST",credentials:"include",cache:"no-store",
          headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:JSON.stringify({expected_version:token.version})});
        if(!revoked.ok)throw new Error("Revocation rejected");
        const d=await revoked.json();
        if(d.id!==token.id||d.state!=="revoked"||d.version!==token.version+1||d.payment_enabled!==false)throw new Error("Unexpected revocation result");
        setTokenEvidence(null);resetMandates();
      }
      const response=await fetch(url,{credentials:"include",cache:"no-store"});
      if(!response.ok)throw new Error("List rejected");
      const d=await response.json();
      if(d.environment!=="sandbox"||d.payment_enabled!==false||d.dispatch_enabled!==false||
         !Array.isArray(d.tokens)||d.tokens.length>100||!d.tokens.every((t:unknown)=>{
           if(!t||typeof t!=="object")return false;
           const row=t as Record<string,unknown>;
           return typeof row.id==="string"&&row.state==="sandbox_test"&&typeof row.version==="number"&&Number.isSafeInteger(row.version)&&row.version>=0&&row.payment_enabled===false;
         }))throw new Error("Unexpected list");
      setStoredTokens(d.tokens.map((t:{id:string;state:"sandbox_test";version:number;payment_enabled:false})=>({id:t.id,state:t.state,version:t.version,payment_enabled:false})));
      setMessage(token?"Local sandbox token revoked. No provider-side revocation performed.":"Retained sandbox token metadata loaded.");
    }catch{setStoredTokens(null);setMessage("Sandbox token operation could not be verified. Reload stored tokens before retrying.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function manageMandates(action:"load"|"create"|"assess"|"revoke",mandate?:SandboxMandate){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    const current=storedTokens?.find(t=>t.id===mandateForm.token_id);
    const maximum=Number(mandateForm.maximum_minor);
    const assessment=Number(assessmentAmount);
    if(action==="create"&&(!current||!summary?.configuration_valid||summary.state!=="staged"||
      summary.authentication!=="legacy"||summary.currency!=="LSL"||!summary.products.includes("recurring")||
      !summary.limit_configured||!Number.isSafeInteger(maximum)||maximum<1||maximum>100000||
      !/^[A-Za-z0-9_.-]{1,64}$/.test(mandateForm.reference)||!mandateForm.starts_on||!mandateForm.ends_on))return;
    if(action==="assess"&&(!mandate||!summary?.configuration_valid||!mandateToday||
      !Number.isSafeInteger(assessment)||assessment<1||assessment>mandate.maximum_minor))return;
    if(action==="revoke"&&(!mandate||!window.confirm("Revoke this local test mandate draft? No bank instruction will be submitted.")))return;
    if(action==="create"&&!window.confirm("Create a synthetic local test mandate? This is not cardholder consent and cannot authorize a payment."))return;
    inFlight.current=true;setBusy(true);setMessage("");setMandateAssessment(null);resetSchedule();
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+
        "/applications/"+encodeURIComponent(application)+"/environment-profiles/sandbox/sandbox-mandates";
      if(action!=="load"){
        const target=action==="create"?url:url+"/"+encodeURIComponent(mandate!.id)+"/"+action;
        const payload=action==="create"?{...mandateForm,maximum_minor:maximum,
          expected_profile_version:summary!.version,expected_token_version:current!.version,confirm_synthetic_only:true}:
          action==="assess"?{expected_profile_version:summary!.version,expected_mandate_version:mandate!.version,
            amount_minor:assessment,due_on:mandateToday}:{expected_version:mandate!.version};
        const response=await fetch(target,{method:"POST",credentials:"include",cache:"no-store",
          headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:JSON.stringify(payload)});
        if(!response.ok)throw new Error("Mandate operation rejected");
        const d=await response.json();
        if(!validMandate(d))throw new Error("Unexpected mandate");
        if(action==="create"&&(d.state!=="sandbox_test"||d.token_id!==current!.id||d.reference!==mandateForm.reference||
          d.maximum_minor!==maximum||d.starts_on!==mandateForm.starts_on||d.ends_on!==mandateForm.ends_on||d.frequency!==mandateForm.frequency))throw new Error("Unexpected draft");
        if(action==="revoke"&&(d.state!=="revoked"||d.id!==mandate!.id||d.version!==mandate!.version+1))throw new Error("Unexpected revocation");
        if(action==="assess"){
          const evidence=d as SandboxMandate & {local_terms_match:boolean;schedule_verified:boolean;execution_authorized:boolean;retry_authorized:boolean;balance_verified:boolean;amount_minor:number;due_on:string};
          if(evidence.id!==mandate!.id||evidence.version!==mandate!.version||evidence.state!=="sandbox_test"||
            evidence.amount_minor!==assessment||evidence.due_on!==mandateToday||evidence.local_terms_match!==true||
            ![evidence.schedule_verified,evidence.execution_authorized,evidence.retry_authorized,evidence.balance_verified].every(x=>x===false))
              throw new Error("Unexpected assessment");
          setMandateAssessment({id:evidence.id,amount_minor:assessment,due_on:mandateToday});
          setMessage("Local test terms match. Consent, balance and execution remain unverified.");
          return;
        }
        if(action==="create")setMandateForm(emptyMandate);
      }
      const response=await fetch(url,{credentials:"include",cache:"no-store"});
      if(!response.ok)throw new Error("Mandate list rejected");
      const d=await response.json();
      if(d.environment!=="sandbox"||d.consent_verified!==false||d.payment_enabled!==false||
        typeof d.today!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(d.today)||
        !Array.isArray(d.mandates)||d.mandates.length>100||!d.mandates.every((m:unknown)=>validMandate(m)&&m.state==="sandbox_test"))
        throw new Error("Unexpected mandate list");
      setMandates(d.mandates);setMandateToday(d.today);
      setMessage(action==="create"?"Synthetic mandate draft saved. No payment authorized.":action==="revoke"?"Local mandate draft revoked.":"Local mandate metadata loaded.");
    }catch{setMandates(null);setMandateToday("");setMessage("Mandate operation blocked or unverified. Reload drafts and review token and profile state before retrying.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function manageSchedule(action:"load"|"generate"|"hold"|"cancel",mandate:SandboxMandate,item?:SandboxInstallment){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    const amount=Number(scheduleAmount);
    if(action==="generate"&&(!summary?.configuration_valid||!Number.isSafeInteger(amount)||amount<1||amount>mandate.maximum_minor))return;
    if(action==="hold"&&(!item||!summary?.configuration_valid||item.state!=="sandbox_planned"||item.due_on!==schedule?.today||item.mandate_version!==mandate.version))return;
    if(action==="cancel"&&(!item||item.state==="sandbox_cancel"))return;
    if(action!=="load"&&!window.confirm(action==="generate"?"Generate local synthetic installments only?":action==="hold"?"Record a local hold only? No funds will be reserved or collected.":"Cancel this local installment permanently? No bank instruction will be sent."))return;
    inFlight.current=true;setBusy(true);setMessage("");setMandateAssessment(null);resetPreview();
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+
        "/environment-profiles/sandbox/sandbox-mandates/"+encodeURIComponent(mandate.id)+"/installments";
      if(action!=="load"){
        const target=action==="generate"?url:url+"/"+encodeURIComponent(item!.id)+"/"+action;
        const data=action==="generate"?{expected_profile_version:summary!.version,expected_mandate_version:mandate.version,amount_minor:amount,confirm_synthetic_only:true}:
          action==="hold"?{expected_profile_version:summary!.version,expected_mandate_version:mandate.version,expected_version:item!.version,confirm_local_hold_only:true}:{expected_version:item!.version};
        const response=await fetch(target,{method:"POST",credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:JSON.stringify(data)});
        if(!response.ok)throw new Error("Operation rejected");
        const d=await response.json();
        if(action==="generate"){
          if(d.environment!=="sandbox"||d.mandate_id!==mandate.id||d.mandate_state!=="sandbox_test"||
            d.execution_authorized!==false||d.dispatch_enabled!==false||d.posting_enabled!==false||
            !Array.isArray(d.installments)||d.installments.length<1||d.installments.length>13||
            !d.installments.every((i:unknown)=>validInstallment(i,mandate.id)&&i.amount_minor===amount&&i.mandate_version===mandate.version))
              throw new Error("Unexpected schedule");
        }else if(!validInstallment(d,mandate.id)||d.id!==item!.id||d.version!==item!.version+1||
          d.state!==(action==="hold"?"sandbox_held":"sandbox_cancel")||d.amount_minor!==item!.amount_minor||d.due_on!==item!.due_on)
            throw new Error("Unexpected installment");
      }
      const response=await fetch(url,{credentials:"include",cache:"no-store"});
      if(!response.ok)throw new Error("Schedule unavailable");
      const d=await response.json();
      if(d.environment!=="sandbox"||d.mandate_id!==mandate.id||!["sandbox_test","revoked"].includes(d.mandate_state)||
        typeof d.today!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(d.today)||
        d.execution_authorized!==false||d.dispatch_enabled!==false||d.posting_enabled!==false||
        !Array.isArray(d.installments)||d.installments.length>13||!d.installments.every((i:unknown)=>validInstallment(i,mandate.id)))
          throw new Error("Unexpected schedule list");
      setSchedule({mandate_id:mandate.id,today:d.today,items:d.installments});
      setMessage(action==="hold"?"Local hold recorded. No funds reserved.":action==="cancel"?"Local installment cancelled.":action==="generate"?"Local test schedule generated. No payment authorized.":"Local installments loaded.");
    }catch{setSchedule(null);setMessage("Schedule operation blocked or unverified. Reload installments before retrying.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function previewRepayment(m:SandboxMandate,i:SandboxInstallment){
    const debt=Number(previewDebt),requested=Number(previewRequested);
    if(environment!=="sandbox"||!scoped||inFlight.current||!summary?.configuration_valid||
      schedule?.mandate_id!==m.id||i.state!=="sandbox_planned"||i.due_on!==schedule.today||
      i.mandate_version!==m.version||!/^\d+$/.test(previewDebt)||!/^\d+$/.test(previewRequested)||
      !Number.isSafeInteger(debt)||debt<0||debt>9999999999||
      !Number.isSafeInteger(requested)||requested<1||requested>100000)return;
    if(!window.confirm("Calculate from hypothetical lender-side amounts only? No bank balance or cardholder permission is verified."))return;
    inFlight.current=true;setBusy(true);setMessage("");setRepaymentPreview(null);setMandateAssessment(null);
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant)+"/applications/"+encodeURIComponent(application)+
        "/environment-profiles/sandbox/sandbox-mandates/"+encodeURIComponent(m.id)+"/installments/"+encodeURIComponent(i.id)+"/repayment-preview";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({expected_profile_version:summary.version,expected_mandate_version:m.version,expected_version:i.version,
          outstanding_minor:debt,requested_minor:requested,assume_partial_permission:previewPartial,confirm_synthetic_only:true})});
      if(!response.ok)throw new Error("Preview rejected");
      const d:unknown=await response.json();
      if(!validRepaymentPreview(d,m,i,debt,requested,previewPartial))throw new Error("Unexpected repayment preview");
      setRepaymentPreview(d);
      setMessage("Hypothetical calculation only. No payment, reservation or verified debt update.");
    }catch{setRepaymentPreview(null);setMessage("Repayment preview blocked or unverified. Reload installments before retrying.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function testTransport(){
    if(!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setTransport(null);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
        "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/"+environment+"/transport-probe";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:JSON.stringify({confirm_transport_only:true})});
      if(!response.ok){setMessage(response.status===429?"Gateway probe cooldown. Retry after one minute.":"Transport probe rejected. Check application scope and administrator access.");return;}
      const data:TransportResult=await response.json();
      if(!validTransport(data,environment)){setMessage("Invalid diagnostic response.");return;}
      setTransport(data);setMessage("Gateway transport diagnostic completed. Credentials and payment permissions are unverified.");
    }catch{setMessage("Unable to complete transport diagnostic.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function rehearseAuthentication(){
    if(environment!=="sandbox"||!summary?.configuration_valid||summary.state!=="staged"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setRehearsal(null);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
        "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/sandbox/authentication-rehearsal";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({expected_version:summary.version,confirm_offline_only:true})});
      if(!response.ok){setSummary(null);setMessage("Offline rehearsal rejected. Reload the current sandbox profile.");return;}
      const data:RehearsalResult=await response.json();
      if(!validRehearsal(data,summary)){setSummary(null);setMessage("Unexpected rehearsal response.");return;}
      setRehearsal(data);setMessage("Offline rehearsal passed. Nedbank authentication remains unverified.");
    }catch{setSummary(null);setMessage("Authentication rehearsal unavailable. Reload profile status.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  async function gatewayEnquiry(){
    if(environment!=="sandbox"||!summary?.configuration_valid||summary.state!=="staged"||
       summary.authentication!=="legacy"||!scoped||inFlight.current||!/^[A-Za-z0-9_.-]{1,64}$/.test(gatewayReference))return;
    if(!window.confirm("Confirm Nedbank has approved this Test application, legacy authentication and the supplied test transaction reference. Send a single read-only status enquiry? No payment will be executed."))return;
    inFlight.current=true;setBusy(true);setGatewayEvidence(null);setMessage("");
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
        "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/sandbox/gateway-enquiry";
      const response=await fetch(url,{method:"POST",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:JSON.stringify({expected_version:summary.version,reference:gatewayReference,
          confirm_acquirer_test_application:true,confirm_legacy_authentication:true,confirm_readonly_only:true})});
      if(!response.ok){setMessage(response.status===429?"Gateway enquiry cooldown.":"Gateway enquiry rejected. Verify administrator opt-in and current legacy sandbox configuration.");return;}
      const data=await response.json();
      if(!data||data.schema_version!==1||data.source!=="sandbox_readonly_gateway_enquiry"||data.environment!=="sandbox"||
         data.profile_version!==summary.version||data.authentication!=="legacy"||data.command!=="TransactionStatus"||
         !["correlated_test_response","http_review_required","response_review_required","transport_unavailable"].includes(data.outcome)||
         data.correlated_response!==(data.outcome==="correlated_test_response")||
         (data.http_status!==null&&(!Number.isInteger(data.http_status)||data.http_status<200||data.http_status>599))||
         (data.correlated_response&&data.http_status!==200)||typeof data.audit_id!=="string"||
         [data.authentication_verified,data.provider_certified,data.payment_verified,data.execution_authorized,
          data.dispatch_enabled,data.posting_enabled,data.live_enabled].some(v=>v!==false)){
        setMessage("Unexpected gateway evidence. No authorization inferred.");return;
      }
      setGatewayEvidence({outcome:data.outcome,http_status:data.http_status,audit_id:data.audit_id});
    }catch{setMessage("Gateway enquiry outcome unavailable. Do not infer payment success.");}
    finally{setGatewayReference("");setBusy(false);inFlight.current=false;}
  }
  async function runSuite(action:"run"|"history"){
    if(environment!=="sandbox"||!scoped||inFlight.current)return;
    inFlight.current=true;setBusy(true);setMessage("");
    if(action==="run")setSuite(null);
    setHistory(null);
    try{
      const url=API+"/admin/iveri/merchants/"+encodeURIComponent(merchant.trim())+
        "/applications/"+encodeURIComponent(application.trim())+"/environment-profiles/sandbox/transaction-suite";
      const response=await fetch(url,{method:action==="run"?"POST":"GET",credentials:"include",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},
        body:action==="run"?JSON.stringify({confirm_synthetic_only:true}):undefined});
      if(!response.ok){setMessage("Synthetic suite operation rejected. Verify active test application and administrator access.");return;}
      if(action==="run"){
        const report:SuiteReport=await response.json();
        if(!validSuite(report)){setMessage("Unexpected synthetic suite response.");return;}
        setSuite(report);setMessage("Synthetic transaction suite completed. No provider transaction occurred.");
      }else{
        const data:SuiteSafety & {history:SuiteHistoryRow[]}=await response.json();
        if(!safeSuite(data)||!Array.isArray(data.history)||data.history.length>20||!data.history.every(validHistoryRow)){
          setMessage("Unexpected synthetic suite history.");return;
        }
        setHistory(data.history);
      }
    }catch{setMessage("Synthetic suite operation unavailable.");}
    finally{setBusy(false);inFlight.current=false;}
  }
  function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!summary)return;
    if((summary.state==="staged" || environment==="production")&&!window.confirm(environment==="production"?"Store or replace the entire inactive production profile? Omitted optional settings will be cleared. This does not enable payments.":"Replace this entire staged profile? Re-enter all required credentials; omitted optional settings will be cleared."))return;
    void run("save",new FormData(event.currentTarget));
  }
  return <section aria-label={environment==="sandbox"?"Sandbox configuration":"Production configuration"} className="rounded-2xl border border-border bg-card p-5 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-lg font-semibold">{environment==="sandbox"?"Sandbox / Test":"Production / Live"}</h2>
      <span className="rounded-lg border border-border px-3 py-1 text-xs font-semibold">Dispatch locked</span>
    </div>
    <div className="grid gap-3 md:grid-cols-2">
      <label className="text-sm font-medium">Merchant<select aria-label="Merchant" className={field} value={merchant} disabled={busy||scopeLoading||scopeError} onChange={e=>{setMerchant(e.target.value);setApplication("");clearScope();}}>
        <option value="">Choose active merchant</option>
        {merchants.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
      </select></label>
      <label className="text-sm font-medium">Internal {environment==="sandbox"?"test":"live"} application<select aria-label={environment==="sandbox"?"Internal test application":"Internal live application"} className={field} value={application} disabled={busy||scopeLoading||scopeError||!merchant} onChange={e=>{setApplication(e.target.value);clearScope();}}>
        <option value="">Choose {environment==="sandbox"?"test":"live"} application</option>
        {applications.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
      </select></label>
    </div>
    {scopeLoading&&<p role="status" className="text-sm">Loading authorized merchant and application choices.</p>}
    {scopeError&&<p role="alert" className="text-sm">Unable to load application choices. Check administrator access or reload this page.</p>}
    {!scopeLoading&&!scopeError&&!merchants.length&&<p className="text-sm">No active merchant. <Link href="/dashboard/merchants" className="underline">Register a merchant</Link>.</p>}
    {!scopeLoading&&!scopeError&&merchant&&applications.length===0&&<p className="rounded-xl border border-border p-3 text-sm">No active {environment==="sandbox"?"test":"live"} application for this merchant. <Link href="/dashboard/applications" className="underline">Create an internal application</Link> with the matching environment, then return here. This does not activate payments or create an API key.</p>}
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" className={primaryButton} disabled={!scoped||busy} onClick={()=>void run("load")}>Load profile status</button>
      <span className="text-sm text-muted-foreground">{summary&&scoped?"Profile: "+summary.state.replaceAll("_"," ")+" · Version "+summary.version:"Select and load a profile to configure credentials."}</span>
    </div>
    {message&&<p role="status" className="text-sm">{message}</p>}

    <Tabs id={tabId} label="Configuration sections" items={tabs} value={section} onChange={setSection} disabled={busy}/>
    <div role="tabpanel" id={tabId+"-panel-credentials"} aria-labelledby={tabId+"-tab-credentials"} hidden={section!=="credentials"}>
      <div className="space-y-4">
      {(!summary||!scoped)&&<p className="rounded-xl border border-dashed border-border p-5 text-sm text-muted-foreground">Select an active merchant and application, then load profile status to view or configure credentials.</p>}
      {summary&&scoped&&<>
      {environment==="sandbox" && (summary.state==="not_configured" || summary.state==="revoked") && (
        enteringIds ? <PendingCertificateForm busy={busy} encryptionReady={summary.local_checks.dedicated_encryption_key==="pass"}
          onSubmit={data=>void run("draft",data)} onCancel={clearForm}/> :
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-muted/40 p-4">
            <div>
              <h3 className="text-sm font-semibold">Waiting for your certificate?</h3>
              <p className="text-sm text-muted-foreground">Start with your Test Application ID and User Group Number.</p>
            </div>
            <button type="button" disabled={busy} className={button} onClick={()=>{clearForm();setEnteringIds(true);}}>Save test IDs first</button>
          </div>
      )}
      {summary.state==="staged" && <section aria-label="Saved profile authentication" className="space-y-2 rounded-xl border border-border bg-muted/40 p-4 text-sm">
        <h3 className="font-semibold">Saved authentication: {summary.authentication==="legacy"?"Legacy":summary.authentication==="digest"?"Digest":"Unavailable"}</h3>
        <p>Profile version {summary.version} · {summary.currency??"Currency unavailable"} · {summary.configuration_valid?"Locally validated":"Local validation incomplete"} · Bank authentication unverified</p>
        <p className="text-muted-foreground">This is the stored profile, not the replacement form below. Credentials are intentionally hidden. Loading status does not change credentials or contact Nedbank.</p>
      </section>}
      {pending && <section className="space-y-2 rounded-xl border border-border bg-muted/40 p-4 text-sm">
        <h3 className="font-semibold">Waiting for certificate</h3>
        <p>Your Test Application ID and User Group Number are encrypted. Bank authentication is unavailable.</p>
        <p className="text-muted-foreground">You can run the synthetic suite in Transaction tests now. Once the test certificate is active, complete the form below.</p>
        <button type="button" disabled={busy} className={button} onClick={()=>{
          if(window.confirm("Erase both saved sandbox identifiers?")) void run("revoke");
        }}>Discard test IDs</button>
      </section>}
      {!enteringIds && <form ref={form} onSubmit={submit} autoComplete="off" className="rounded-xl border border-border p-4 md:p-5 space-y-4">
        <fieldset disabled={busy} className="space-y-4">
          <h3 className="text-base font-semibold">Bank-issued credentials</h3>
          <p className="text-sm text-muted-foreground">{pending
            ? "The saved Test Application ID will be used. Enable reporting below to include the saved user group. Otherwise the group is erased when you complete this profile."
            : "Full replacement only. Stored credentials are never returned. Enter all bank-issued values for this environment."}</p>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="text-sm font-medium">Certificate ID<input name="certificate" type="password" className={field} required maxLength={38} autoComplete="off"/></label>
            {!pending && <label className="text-sm font-medium">iVeri application ID<input name="providerApplication" type="password" className={field} required maxLength={36} autoComplete="off"/></label>}
            <label className="text-sm font-medium">Authentication for replacement<select aria-label="Authentication" className={field} value={authentication} onChange={e=>setAuthentication(e.target.value as "legacy"|"digest")}><option value="digest">Digest</option><option value="legacy">Legacy (only if approved)</option></select></label>
            <label className="text-sm font-medium">Currency<select className={field} name="currency" defaultValue="LSL"><option value="LSL">LSL</option><option value="ZAR">ZAR</option></select></label>
            <p className="text-xs text-muted-foreground md:col-span-2">{authentication==="legacy"?"Legacy: no digest secret is sent. Use only with Nedbank approval.":"Digest: requires the bank-issued authentication secret; currently supported by the offline rehearsal only. Do not use a BackOffice password."}</p>
            {summary.authentication!==null&&summary.authentication!==authentication&&<p role="alert" className="text-sm font-medium md:col-span-2">The replacement authentication differs from the saved profile. This is an unsaved choice. Confirm the method with Nedbank before replacing credentials.</p>}
            {authentication==="digest"&&<label className="text-sm font-medium md:col-span-2">Digest secret<input name="digest" type="password" className={field} required maxLength={512} autoComplete="new-password"/></label>}
            <label className="text-sm font-medium">Callback registration URL<input type="url" name="callback" className={field} placeholder="https://..." maxLength={512}/></label>
            <label className="text-sm font-medium">3D Secure return URL<input type="url" name="returnUrl" className={field} placeholder="https://..." maxLength={512}/></label>
            <label className="text-sm font-medium">Maximum transaction amount (minor units)<input name="limit" type="number" min={1} max={9999999999} step={1} className={field} placeholder="10000 = 100.00"/></label>
          </div>
          <div className="space-y-2"><h3 className="text-sm font-semibold">Requested products (not permissions)</h3><div className="flex flex-wrap gap-4">{products.map(product=><label key={product} className="flex items-center gap-2 text-sm"><input name="product" type="checkbox" value={product}/>{product.replaceAll("_"," ")}</label>)}</div></div>
          <label className="flex items-center gap-2 text-sm font-semibold"><input type="checkbox" checked={reporting} onChange={e=>setReporting(e.target.checked)}/>Configure reporting credentials</label>
          {reporting&&<div className="grid gap-3 md:grid-cols-2">
            {!pending && <label className="text-sm font-medium">User group<input name="userGroup" required pattern="[0-9]{1,10}" className={field}/></label>}
            <label className="text-sm font-medium">Username<input name="username" type="password" required maxLength={16} autoComplete="off" className={field}/></label>
            <label className="text-sm font-medium">Password<input name="password" type="password" required maxLength={32} autoComplete="new-password" className={field}/></label>
            <label className="text-sm font-medium">Acquirer<input name="acquirer" required pattern="[A-Za-z0-9]{3,32}" className={field}/></label>
            <label className="text-sm font-medium">Merchant USN<input name="merchantUsn" required pattern="[0-9]{5,20}" className={field}/></label>
          </div>}
          <div className="flex flex-wrap gap-2">
            <button className={primaryButton} type="submit">{pending?"Complete encrypted sandbox profile":"Save encrypted "+environment+" profile"}</button>
            {!pending && <button className={button} type="button" disabled={summary.state!=="staged"} onClick={()=>{if(window.confirm("Revoke this staged profile and erase its stored credential payload?"))void run("revoke");}}>Revoke staged profile</button>}
          </div>
        </fieldset>
      </form>}
      </>}
      </div>
    </div>
    <div role="tabpanel" id={tabId+"-panel-diagnostics"} aria-labelledby={tabId+"-tab-diagnostics"} hidden={section!=="diagnostics"}>
      <div className="space-y-4">
      <section className="rounded-xl border border-border p-4 space-y-2 text-sm" aria-label="Authentication troubleshooting">
        <h3 className="font-semibold">Authentication troubleshooting</h3>
        <p>HTTPS reachability, local credential validation and bank authentication are separate checks. A successful local rehearsal does not establish the certificate's assignment or bank permissions.</p>
        <p className="text-muted-foreground">If the bank returns an authentication or application error, stop further network tests and ask Nedbank to verify the issued certificate, Test Application ID, merchant profile and approved authentication method. Do not regenerate credentials to troubleshoot an unconfirmed error.</p>
      </section>
      <section className="rounded-xl border border-border p-4 space-y-3">
        <h3 className="font-semibold">Gateway HTTPS connectivity</h3>
        <p className="text-sm text-muted-foreground">Test the shared Nedbank endpoint. Reachability does not establish bank authentication.</p>
        <button type="button" className={button} disabled={!scoped||busy} onClick={()=>void testTransport()}>Test gateway HTTPS</button>
      </section>
    {transport&&<section className="rounded-xl border border-border p-4 space-y-2" aria-label="Gateway transport diagnostic">
      <h3 className="text-sm font-semibold">{transport.transport_reachable?"HTTPS reachable":"HTTPS unavailable"}</h3>
      <p className="text-sm">{transport.endpoint} · HEAD{transport.http_status!==null?" · HTTP "+transport.http_status:""}</p>
      <p className="text-sm">Observed {new Date(transport.observed_at).toLocaleString()} · Shared gateway, not an environment credential test.</p>
      <p className="text-sm text-muted-foreground">{transport.transport_reachable?"An HTTP response confirms HTTPS reachability only; even 405 does not validate credentials.":"Check server DNS, TLS and outbound network access."} No payment instructions sent.</p>
      <p className="text-xs break-all text-muted-foreground">Audit reference: {transport.audit_id}</p>
    </section>}

      {summary&&scoped&&<>
      {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Sandbox authentication rehearsal">
        <h3 className="text-sm font-semibold">Offline authentication rehearsal</h3>
        <p className="text-sm text-muted-foreground">Use stored sandbox credentials to prepare a test status enquiry locally. This does not send any request to Nedbank.</p>
        <button type="button" className={button} disabled={busy||!summary.configuration_valid||summary.state!=="staged"} onClick={()=>void rehearseAuthentication()}>Rehearse sandbox authentication</button>
        {rehearsal&&<div className="space-y-1 text-sm" role="status">
          <p className="font-semibold">Local rehearsal passed · Profile version {rehearsal.profile_version}</p>
          <p>Credential format and test enquiry preparation: passed locally.</p>
          <p>Digest signing: {rehearsal.digest_signing==="passed_locally"?"Passed locally":"Not applicable (legacy)"}</p>
          <p>Bank authentication: unverified. Network request: not sent.</p>
          <p className="text-xs break-all text-muted-foreground">Audit reference: {rehearsal.audit_id}</p>
        </div>}
      </section>}
      {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3">
        <h3 className="text-sm font-semibold">Acquirer-approved read-only gateway enquiry</h3>
        <p className="text-sm text-muted-foreground">Requires server opt-in, a valid legacy sandbox profile and a bank-approved test reference. This is a real read-only network request, not a debit or proof of authentication. Digest profiles are not supported by this action.</p>
        <label className="text-sm font-medium">Approved test transaction reference<input className={field} value={gatewayReference} maxLength={64} autoComplete="off" disabled={busy} onChange={e=>{setGatewayReference(e.target.value);setGatewayEvidence(null);}}/></label>
        <button type="button" className={button} disabled={busy||!summary.configuration_valid||summary.authentication!=="legacy"||summary.state!=="staged"||!/^[A-Za-z0-9_.-]{1,64}$/.test(gatewayReference)} onClick={()=>void gatewayEnquiry()}>Send approved read-only enquiry</button>
        {gatewayEvidence&&<div role="status" className="space-y-1 text-sm"><p>{gatewayEvidence.outcome.replaceAll("_"," ")}{gatewayEvidence.http_status!==null?" · HTTP "+gatewayEvidence.http_status:""}</p><p>Payment verification and provider certification remain unverified.</p><p className="text-xs break-all">Audit: {gatewayEvidence.audit_id}</p></div>}
      </section>}

      </>}
      {environment==="sandbox"&&(!summary||!scoped)&&<p className="text-sm text-muted-foreground">Load profile status to access authentication rehearsal and the approved read-only enquiry.</p>}
      </div>
    </div>
    {environment==="sandbox"&&<>
    <div role="tabpanel" id={tabId+"-panel-tests"} aria-labelledby={tabId+"-tab-tests"} hidden={section!=="tests"}>
      <div className="space-y-4">
    <section className="rounded-xl border border-border p-4 space-y-3" aria-label="Nedbank Debit certification">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Nedbank Debit certification</h3>
        <span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">{debitStatus?.attempt?"Attempt recorded — no replay":debitStatus?.enabled===true?"Certification server opt-in enabled":debitStatus?"Certification gate locked":"Load certification status"}</span>
      </div>
      <p className="text-sm text-muted-foreground">One fixed M1.00 LSL Test Debit for a bank-approved synthetic instrument. Not a customer collection. A committed attempt prevents replay even when the outcome is uncertain. Bank certification, payment verification and posting remain unverified or disabled.</p>
      <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void manageDebitCertification("load")}>Load Debit certification status</button>
      {debitStatus?.attempt?<div role="status" className="rounded-lg border border-border p-3 space-y-2 text-sm">
        <p className="font-semibold">{debitStatus.attempt.outcome==="started"?"Interrupted or in progress — reconciliation required":debitStatus.attempt.outcome.replaceAll("_"," ")}</p>
        <p>M1.00 LSL · Profile version {debitStatus.attempt.profile_version}{debitStatus.attempt.http_status!==null?" · HTTP "+debitStatus.attempt.http_status:""}{debitStatus.attempt.provider_code!==null?" · Provider code "+debitStatus.attempt.provider_code:""}</p>
        <dl className="grid gap-2 sm:grid-cols-2 text-xs"><div><dt>Reference</dt><dd className="break-all font-mono">{debitStatus.attempt.reference}</dd></div><div><dt>Trace</dt><dd className="break-all font-mono">{debitStatus.attempt.trace}</dd></div><div><dt>Audit ID</dt><dd className="break-all">{debitStatus.attempt.audit_id}</dd></div><div><dt>Observed</dt><dd>{debitStatus.attempt.observed_at?new Date(debitStatus.attempt.observed_at).toLocaleString():"Not yet observed"}</dd></div></dl>
        <p>Manual reconciliation required. No retry, payment verification or financial posting authorized.</p>
      </div>:<>
        <label className="block max-w-xs text-sm font-medium">Certification test expiry (MMYY)<input aria-label="Certification test expiry" className={field} value={debitExpiry} maxLength={4} inputMode="numeric" autoComplete="off" disabled={busy||!debitReady} onChange={e=>{setDebitExpiry(e.target.value);setDebitConfirmed(emptyDebitConfirmations);}}/></label>
        <div className="grid gap-2 sm:grid-cols-2">{debitConfirmations.map(c=><label key={c.key} className="flex items-start gap-2 text-sm"><input type="checkbox" checked={debitConfirmed[c.key]} disabled={busy||!debitReady} onChange={e=>setDebitConfirmed(previous=>({...previous,[c.key]:e.target.checked}))}/>{c.label}</label>)}</div>
      </>}
      <button type="button" className={primaryButton} disabled={busy||!debitReady||!/^(0[1-9]|1[0-2])[0-9]{2}$/.test(debitExpiry)||!debitConfirmations.every(c=>debitConfirmed[c.key])} onClick={()=>void manageDebitCertification("run")}>Run approved M1.00 Test Debit</button>
    </section>
    <section className="rounded-xl border border-border p-4 space-y-3" aria-label="Certification reconciliation">
      <h3 className="font-semibold">Certification reconciliation</h3>
      <p className="text-sm text-muted-foreground">Read-only observations of the recorded M1.00 LSL Test Debit. Compare reported outcomes without altering the original attempt. No new debit, verified payment, settlement or posting. Server enforces a 60-second cooldown, a maximum of three enquiries and blocks interrupted observations.</p>
      {!originalDebit?<p className="text-sm text-muted-foreground">Load the original Debit certification attempt first.</p>:<>
        <div className="rounded-lg border border-border p-3 text-sm space-y-1">
          <p className="font-semibold">Original attempt: {originalDebit.outcome.replaceAll("_"," ")}</p>
          <p className="text-xs break-all">Reference: {originalDebit.reference}</p>
          <p className="text-xs break-all">Audit: {originalDebit.audit_id}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void manageCertificationHistory("load")}>Load status observation history</button>
          <span className="text-xs font-semibold">{certificationHistory===null?"History not loaded":!certificationHistory.enabled?"Read-only server gate locked":statusReloadRequired?"Reload history before further enquiry":"Read-only server opt-in enabled"}</span>
        </div>
        {certificationHistory&&<>
          <p className="text-sm">Recorded observations: {certificationHistory.observations.length} / 3</p>
          {certificationHistory.observations.length===0?<p className="text-sm text-muted-foreground">No status observations recorded.</p>:
            <div className="space-y-2">{certificationHistory.observations.map(o=><div key={o.audit_id} className="rounded-lg border border-border p-3 text-sm space-y-1">
              <p className="font-semibold">{o.outcome==="started"?"Interrupted status observation — manual review required":comparisonLabels[o.comparison]}</p>
              <p>{o.outcome.replaceAll("_"," ")}{o.http_status!==null?" · HTTP "+o.http_status:""}{o.provider_code!==null?" · Provider code "+o.provider_code:""}</p>
              <p className="text-xs break-all">Observation audit: {o.audit_id} · {o.observed_at?new Date(o.observed_at).toLocaleString():"Not yet observed"}</p>
              <p className="text-xs text-muted-foreground">Reported test evidence only; payment verification and settlement remain unverified.</p>
            </div>)}</div>}
          {certificationHistory.observations.some(o=>o.outcome==="started")&&<p className="text-sm font-semibold">Further enquiries blocked: an observation is interrupted or in progress.</p>}
          {certificationHistory.observations.length>=3&&<p className="text-sm font-semibold">Observation limit reached — manual reconciliation required.</p>}
          {summary?.version!==originalDebit.profile_version&&<p className="text-sm font-semibold">Current profile differs from the original attempt. Historical evidence only.</p>}
        </>}
        <div className="grid gap-2 sm:grid-cols-2">{statusConfirmations.map(c=><label key={c.key} className="flex items-start gap-2 text-sm"><input type="checkbox" checked={statusConfirmed[c.key]} disabled={busy||!canObserveStatus} onChange={e=>setStatusConfirmed(previous=>({...previous,[c.key]:e.target.checked}))}/>{c.label}</label>)}</div>
        <button type="button" className={primaryButton} disabled={busy||!canObserveStatus||!statusConfirmations.every(c=>statusConfirmed[c.key])} onClick={()=>void manageCertificationHistory("observe")}>Send approved certification status enquiry</button>
      </>}
    </section>
    {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Synthetic accounting rehearsal">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Synthetic accounting rehearsal</h3>
        <span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">Offline fixture — non-posting</span>
      </div>
      <p className="text-sm text-muted-foreground">Fixed synthetic direct-settlement lifecycle using the default pricing policy, not the selected merchant's actual tariff or transactions. Collection and refund principal remain outside IthutePay's ledger. Void commission waiver is a hypothetical test assumption, not an approved commercial term.</p>
      <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void loadAccountingRehearsal()}>Load synthetic accounting report</button>
      {accountingReport&&<div className="space-y-3">
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {[["Hypothetical fee revenue",accountingReport.hypothetical_fee_revenue_minor],["Synthetic fees received",accountingReport.synthetic_fee_cash_minor],
            ["Synthetic receivable",accountingReport.fee_receivable_minor],["Actual merchant balance effect",accountingReport.merchant_balance_effect_minor]].map(([label,value])=>
            <div key={String(label)} className="rounded-lg border border-border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="font-semibold text-lg tabular-nums">{accountingMoney(Number(value))}</p></div>)}
        </div>
        <p className="text-sm font-semibold">Balanced synthetic trial balance · {accountingReport.journal_count} journals</p>
        <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Synthetic trial balance">
          <thead><tr className="text-muted-foreground border-b border-border"><th scope="col" className="text-left p-2">Account</th><th scope="col" className="text-right p-2">Debit</th><th scope="col" className="text-right p-2">Credit</th></tr></thead>
          <tbody>{accountingAccounts.map(a=><tr key={a} className="border-b border-border"><th scope="row" className="text-left p-2 font-normal">{accountingLabels[a]}</th><td className="text-right p-2 tabular-nums">{accountingMoney(accountingReport.trial_balance[a].debit_minor)}</td><td className="text-right p-2 tabular-nums">{accountingMoney(accountingReport.trial_balance[a].credit_minor)}</td></tr>)}</tbody>
          <tfoot><tr className="font-semibold"><th scope="row" className="text-left p-2">Total</th><td className="text-right p-2 tabular-nums">{accountingMoney(accountingReport.total_debit_minor)}</td><td className="text-right p-2 tabular-nums">{accountingMoney(accountingReport.total_credit_minor)}</td></tr></tfoot>
        </table></div>
        <div className="space-y-2">{accountingReport.journals.map(j=><div key={j.event_id} className="rounded-lg border border-border p-3 text-sm">
          <p className="font-semibold capitalize">{j.kind.replaceAll("_"," ")}</p>
          <p className="text-xs text-muted-foreground break-all">{j.reference} · {j.collection_id}</p>
          {j.lines.map(l=><div key={l.account} className="flex flex-wrap items-center justify-between gap-2 pt-1"><span>{accountingLabels[l.account]}</span><span className="tabular-nums">{l.debit_minor?"Debit "+accountingMoney(l.debit_minor):"Credit "+accountingMoney(l.credit_minor)}</span></div>)}
        </div>)}</div>
        <p className="text-xs break-all">Fixture evidence SHA-256: {accountingReport.evidence_sha256}</p>
        <p className="text-sm font-semibold">Actual recognized revenue: {accountingMoney(accountingReport.actual_recognized_revenue_minor)} · Posting disabled · Settlement unverified</p>
      </div>}
    </section>}
    {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Bank-approved sandbox tokenization">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Bank-approved PANToken test</h3>
        <span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">{summary?.sandbox_tokenization_enabled===true?"Server opt-in enabled":"Server gate locked"}</span>
      </div>
      <p className="text-sm text-muted-foreground">One real sandbox tokenization request for a fixed documented test instrument only. Requires a current legacy profile and explicit Nedbank approval of that instrument. No customer card numbers or payments. Optional encrypted retention is limited to the dedicated synthetic test customer.</p>
      <label className="block max-w-xs text-sm font-medium">Approved test expiry (MMYY)<input aria-label="Approved test expiry" className={field} value={tokenExpiry} maxLength={4} inputMode="numeric" autoComplete="off" disabled={busy||!scoped||!summary?.configuration_valid||summary.authentication!=="legacy"||summary.sandbox_tokenization_enabled!==true} onChange={e=>{setTokenExpiry(e.target.value);setTokenEvidence(null);}}/></label>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={retainToken} disabled={busy||summary?.sandbox_tokenization_enabled!==true} onChange={e=>{setRetainToken(e.target.checked);setTokenEvidence(null);}}/> Retain successful test token in encrypted storage</label>
      <button type="button" className={primaryButton} disabled={busy||!scoped||!summary?.configuration_valid||summary.state!=="staged"||summary.authentication!=="legacy"||summary.sandbox_tokenization_enabled!==true||!/^(0[1-9]|1[0-2])[0-9]{2}$/.test(tokenExpiry)} onClick={()=>void testTokenization()}>Run approved PANToken test</button>
      {tokenEvidence&&<div role="status" className="rounded-lg border border-border p-3 space-y-1 text-sm">
        <p className="font-semibold">{tokenEvidence.outcome.replaceAll("_"," ")}{tokenEvidence.http_status!==null?" · HTTP "+tokenEvidence.http_status:""}{tokenEvidence.provider_code!==null?" · Provider code "+tokenEvidence.provider_code:""}</p>
        {tokenEvidence.outcome==="uncorrelated_gateway_error"&&<p>Gateway-level error; no correlated enquiry was returned. The code is diagnostic only, not proof of authentication or application assignment. Confirm the cause with Nedbank before retrying.</p>}
        <p>{tokenEvidence.token_retained?"Encrypted test token retained.":tokenEvidence.retention_status==="review_required"?"Retention requires review.":"No token retained."} No payment verified or authorized. Provider certification remains pending.</p>
        <p className="text-xs break-all text-muted-foreground">Audit: {tokenEvidence.audit_id} · {new Date(tokenEvidence.observed_at).toLocaleString()}</p>
      </div>}
    </section>}
    {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Retained sandbox tokens">
      <h3 className="font-semibold">Retained sandbox tokens</h3>
      <p className="text-sm text-muted-foreground">Metadata only. Stored tokens are non-executable and may be stale. Local revocation erases the encrypted payload, not the provider-side token.</p>
      <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void manageStoredTokens()}>Load retained tokens</button>
      {storedTokens&&<div className="space-y-2">{storedTokens.length===0?<p className="text-sm text-muted-foreground">No retained test tokens.</p>:storedTokens.map(t=><div key={t.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border p-3"><div className="min-w-0"><p className="break-all text-xs font-mono">{t.id}</p><p className="text-xs text-muted-foreground">Sandbox test · version {t.version} · payment disabled</p></div><button type="button" className={button} disabled={busy} onClick={()=>void manageStoredTokens(t)}>Revoke local token</button></div>)}</div>}
    </section>}
    {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Sandbox mandate drafts">
      <h3 className="font-semibold">Sandbox mandate drafts</h3>
      <p className="text-sm text-muted-foreground">Local synthetic terms only, not verified cardholder consent. Load retained test tokens first. Maximum M1,000 per test, also subject to the profile limit. Monthly dates are exact day-of-month with no rollover.</p>
      <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void manageMandates("load")}>Load mandate drafts</button>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="text-sm font-medium">Retained test token<select className={field} disabled={busy||!storedTokens?.length} value={mandateForm.token_id} onChange={e=>setMandateForm({...mandateForm,token_id:e.target.value})}><option value="">Select retained test token</option>{storedTokens?.map(t=><option key={t.id} value={t.id}>{t.id}</option>)}</select></label>
        <label className="text-sm font-medium">Synthetic reference<input className={field} maxLength={64} disabled={busy} value={mandateForm.reference} onChange={e=>setMandateForm({...mandateForm,reference:e.target.value})}/></label>
        <label className="text-sm font-medium">Maximum amount (lisente)<input className={field} type="number" min={1} max={100000} step={1} disabled={busy} value={mandateForm.maximum_minor} onChange={e=>setMandateForm({...mandateForm,maximum_minor:e.target.value})}/></label>
        <label className="text-sm font-medium">Collection frequency<select className={field} disabled={busy} value={mandateForm.frequency} onChange={e=>setMandateForm({...mandateForm,frequency:e.target.value==="monthly"?"monthly":"once"})}><option value="once">Once</option><option value="monthly">Monthly</option></select></label>
        <label className="text-sm font-medium">Start date<input className={field} type="date" disabled={busy} min={mandateToday||undefined} value={mandateForm.starts_on} onChange={e=>setMandateForm({...mandateForm,starts_on:e.target.value})}/></label>
        <label className="text-sm font-medium">End date<input className={field} type="date" disabled={busy} min={mandateForm.starts_on||mandateToday||undefined} value={mandateForm.ends_on} onChange={e=>setMandateForm({...mandateForm,ends_on:e.target.value})}/></label>
      </div>
      <button type="button" className={primaryButton} disabled={busy||!scoped||!storedTokens?.some(t=>t.id===mandateForm.token_id)||!summary?.configuration_valid||summary.state!=="staged"||summary.authentication!=="legacy"||summary.currency!=="LSL"||!summary.products.includes("recurring")||!summary.limit_configured||!/^[A-Za-z0-9_.-]{1,64}$/.test(mandateForm.reference)||!/^\d+$/.test(mandateForm.maximum_minor)||Number(mandateForm.maximum_minor)<1||Number(mandateForm.maximum_minor)>100000||!mandateForm.starts_on||!mandateForm.ends_on} onClick={()=>void manageMandates("create")}>Create test mandate draft</button>
      {mandates&&<div className="space-y-2">
        <p className="text-xs text-muted-foreground">Lesotho business date: {mandateToday}. Assessment does not reserve an installment or check a bank balance.</p>
        <label className="block max-w-xs text-sm font-medium">Assessment amount (lisente)<input className={field} type="number" min={1} max={100000} step={1} disabled={busy} value={assessmentAmount} onChange={e=>{setAssessmentAmount(e.target.value);setMandateAssessment(null);}}/></label>
        {mandates.length===0?<p className="text-sm text-muted-foreground">No sandbox mandate drafts.</p>:mandates.map(m=><div key={m.id} className="rounded-lg border border-border p-3 space-y-2">
          <p className="font-semibold text-sm break-all">{m.reference}</p><p className="text-sm">M{(m.maximum_minor/100).toFixed(2)} maximum · {m.frequency} · {m.starts_on} to {m.ends_on}</p>
          <p className="text-xs text-muted-foreground">Test draft · version {m.version} · consent unverified · payment disabled</p>
          <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy||!summary?.configuration_valid||!mandateToday||!/^\d+$/.test(assessmentAmount)||Number(assessmentAmount)<1||Number(assessmentAmount)>m.maximum_minor} onClick={()=>void manageMandates("assess",m)}>Assess today's test terms</button><button type="button" className={button} disabled={busy} onClick={()=>void manageMandates("revoke",m)}>Revoke test mandate</button></div>
          <div className="border-t border-border pt-3 space-y-2">
            <h4 className="text-sm font-semibold">Local installment schedule</h4>
            <p className="text-xs text-muted-foreground">Exact dates only. Holds are non-financial records; they do not reserve or debit bank funds.</p>
            <label className="block max-w-xs text-sm font-medium">Installment amount (lisente)<input className={field} type="number" min={1} max={m.maximum_minor} step={1} disabled={busy} value={scheduleAmount} onChange={e=>setScheduleAmount(e.target.value)}/></label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={button} disabled={busy} onClick={()=>void manageSchedule("load",m)}>Load installments</button>
              <button type="button" className={button} disabled={busy||!summary?.configuration_valid||!/^\d+$/.test(scheduleAmount)||Number(scheduleAmount)<1||Number(scheduleAmount)>m.maximum_minor} onClick={()=>void manageSchedule("generate",m)}>Generate test schedule</button>
            </div>
            {schedule?.mandate_id===m.id&&<div className="space-y-2">
              <p className="text-xs text-muted-foreground">Business date: {schedule.today}. {schedule.items.length} local installments.</p>
              {schedule.items.length===0?<p className="text-sm">No installments yet.</p>:schedule.items.map(i=><div key={i.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-2">
                <div><p className="text-sm font-medium">{i.due_on} · M{(i.amount_minor/100).toFixed(2)}</p><p className="text-xs text-muted-foreground">{i.state==="sandbox_planned"?"Planned":i.state==="sandbox_held"?"Locally held":"Cancelled"} · version {i.version}</p></div>
                <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy||!summary?.configuration_valid||i.state!=="sandbox_planned"||i.due_on!==schedule.today||i.mandate_version!==m.version} onClick={()=>void manageSchedule("hold",m,i)}>Hold locally</button><button type="button" className={button} disabled={busy||i.state==="sandbox_cancel"} onClick={()=>void manageSchedule("cancel",m,i)}>Cancel installment</button></div>
                {i.state==="sandbox_planned"&&i.due_on===schedule.today&&i.mandate_version===m.version&&<section aria-label="Hypothetical repayment preview" className="w-full border-t border-border pt-3 space-y-2">
                  <h5 className="text-sm font-semibold">Hypothetical repayment preview</h5>
                  <p className="text-xs text-muted-foreground">Use synthetic debt amounts only. This preview does not verify debt, cardholder permission or bank funds, and does not reserve or collect an amount.</p>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className="text-sm font-medium">Hypothetical outstanding debt (lisente)<input className={field} type="number" min={0} max={9999999999} step={1} disabled={busy} value={previewDebt} onChange={e=>{setPreviewDebt(e.target.value);setRepaymentPreview(null);}}/></label>
                    <label className="text-sm font-medium">Requested repayment (lisente)<input className={field} type="number" min={1} max={100000} step={1} disabled={busy} value={previewRequested} onChange={e=>{setPreviewRequested(e.target.value);setRepaymentPreview(null);}}/></label>
                  </div>
                  <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={previewPartial} disabled={busy} onChange={e=>{setPreviewPartial(e.target.checked);setRepaymentPreview(null);}}/>Assume partial amount permission for this synthetic test only</label>
                  <button type="button" className={button} disabled={busy||!summary?.configuration_valid||!/^\d+$/.test(previewDebt)||Number(previewDebt)>9999999999||!/^\d+$/.test(previewRequested)||Number(previewRequested)<1||Number(previewRequested)>100000} onClick={()=>void previewRepayment(m,i)}>Calculate test repayment</button>
                  {summary?.configuration_valid&&repaymentPreview?.id===i.id&&<div role="status" className="rounded-md border border-border p-3 space-y-1 text-sm">
                    <p className="font-semibold">{repaymentPreview.outcome==="amount_prepared"?"Hypothetical amount prepared":repaymentPreview.outcome==="nothing_due"?"Nothing due in this test":"Amount change requires permission"}</p>
                    <p>Proposed amount: M{(repaymentPreview.proposed_minor/100).toFixed(2)}</p>
                    <p>Hypothetical remaining debt: M{(repaymentPreview.hypothetical_remaining_minor/100).toFixed(2)}</p>
                    <p className="text-xs text-muted-foreground">No payment authorized. No debt or balance verified. No reservation created.</p>
                  </div>}
                </section>}
              </div>)}
            </div>}
          </div>
          {mandateAssessment?.id===m.id&&<p role="status" className="text-sm">Local terms match: M{(mandateAssessment.amount_minor/100).toFixed(2)} on {mandateAssessment.due_on}. No payment authorized.</p>}
        </div>)}
      </div>}
    </section>}
    {environment==="sandbox"&&<section className="rounded-xl border border-border p-4 space-y-3" aria-label="Synthetic sandbox transaction testing">
      <h3 className="font-semibold">Synthetic transaction testing</h3>
      <p className="text-sm text-muted-foreground">Eleven fixed offline scenarios using synthetic tokens and LSL 20.00 fixture principal. No bank credentials, customer cards, ledger posting or real payments. Authorisation, cancellation and recurring cases check local request planning only.</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={!scoped||busy} onClick={()=>void runSuite("run")}>Run synthetic suite</button>
        <button type="button" className={button} disabled={!scoped||busy} onClick={()=>void runSuite("history")}>Load test history</button>
      </div>
      {suite&&<div className="space-y-2" role="status">
        <p className="font-semibold">{suite.passed}/{suite.total} local scenarios passed</p>
        <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b border-border"><th className="p-2">Scenario</th><th className="p-2">Expected</th><th className="p-2">Observed</th><th className="p-2">Result</th></tr></thead><tbody>{suite.results.map(row=><tr key={row.scenario} className="border-b border-border"><td className="p-2 capitalize">{row.scenario.replaceAll("_"," ")}</td><td className="p-2">{row.expected.replaceAll("_"," ")}</td><td className="p-2">{row.observed.replaceAll("_"," ")}</td><td className="p-2 font-medium">{row.passed?"Passed locally":"Failed"}</td></tr>)}</tbody></table></div>
        <p className="text-xs break-all text-muted-foreground">Audit reference: {suite.audit_id} · No provider certification.</p>
      </div>}
      {history&&<div className="space-y-2"><h4 className="text-sm font-semibold">Recent synthetic runs</h4>
        {history.length===0?<p className="text-sm">No test history.</p>:<div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr><th className="p-2">Observed</th><th className="p-2">Passed</th><th className="p-2">Audit reference</th></tr></thead><tbody>{history.map(row=><tr key={row.audit_id} className="border-t border-border"><td className="p-2">{new Date(row.observed_at).toLocaleString()}</td><td className="p-2">{row.passed}/{row.total}</td><td className="p-2 break-all">{row.audit_id}</td></tr>)}</tbody></table></div>}
      </div>}
    </section>}

      </div>
    </div>
    </>}
    {environment==="sandbox"&&<div role="tabpanel" id={tabId+"-panel-settlement"} aria-labelledby={tabId+"-tab-settlement"} hidden={section!=="settlement"}>
      <section className="rounded-xl border border-border p-4 space-y-3 mb-4" aria-label="Reporting request preparation">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">Reporting request preparation</h3><span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">Offline only</span></div>
        <p className="text-sm text-muted-foreground">Validates a Test reconciliation download request against the current encrypted reporting profile. Credentials and request bytes remain server-side. No request is sent to Nedbank.</p>
        <p className="text-sm">{summary?.configuration_valid&&summary.reporting_configured?"Encrypted reporting settings available":"Save and load sandbox reporting credentials first."}</p>
        <label className="block text-sm font-medium max-w-xs">Acquirer cycle<input className={field} value={reportCycle} disabled={busy||!scoped} maxLength={8} inputMode="numeric" onChange={e=>{setReportCycle(e.target.value);setReportRequest(null);}} autoComplete="off"/></label>
        <button type="button" className={button} disabled={busy||!scoped||!summary?.configuration_valid||!summary.reporting_configured||!/^\d{5,8}$/.test(reportCycle)} onClick={()=>void prepareReportRequest()}>Prepare reporting request offline</button>
        {reportRequest&&<p role="status" className="text-sm font-semibold">Test RECON XML request prepared locally · Bank unauthenticated · Posting disabled</p>}
      </section>
      <section className="rounded-xl border border-border p-4 space-y-3 mb-4" aria-label="Native report archive rehearsal">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">Native report archive rehearsal</h3><span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">Native schema not verified</span></div>
        <p className="text-sm text-muted-foreground">Run fixed synthetic SOAP and ZIP archive checks. No file upload, bank request, transaction extraction or settlement confirmation. Nedbank must supply the actual report specification and authenticated redacted sample.</p>
        <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void runReportRehearsal()}>Run offline archive checks</button>
        {reportRehearsal&&<div role="status" className="space-y-2">
          <dl className="divide-y divide-border">{Object.keys(reportChecks).map(k=><div key={k} className="flex justify-between gap-3 py-2 text-sm"><dt className="capitalize">{k.replaceAll("_"," ")}</dt><dd className="font-medium">{reportRehearsal.checks[k as keyof typeof reportChecks]==="rejected"?"Rejected as expected":"Unverified envelope only"}</dd></div>)}</dl>
          <p className="text-sm font-semibold">Bank unauthenticated · Rows not extracted · Posting disabled</p>
          <ul className="list-disc pl-5 text-sm">{reportRehearsal.blockers.map(k=><li key={k}>{k.replaceAll("_"," ")}</li>)}</ul>
        </div>}
      </section>
      <section className="rounded-xl border border-border p-4 space-y-4" aria-label="Synthetic bank settlement preview">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">Bank settlement reconciliation</h3><span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">Offline fixture — non-posting</span></div>
        <p className="text-sm text-muted-foreground">Compare synthetic expected collections, reported collections and normalized bank deposits. Internal test format only; not an authenticated Nedbank statement. Do not enter actual customer, account or card data.</p>
        <label className="block text-sm font-medium">Settlement model<select className={field} value={settlementModel} disabled={busy||!scoped} onChange={e=>{setSettlementModel(e.target.value as SettlementModel);setSettlementPreview(null);setCustodyPreview(null);setPayoutRows("");setMessage("");}}><option value="provider_direct">Model A — Direct settlement (default)</option><option value="payfac_custody">Model B — PayFac custody (offline only)</option></select></label>
        <p className="text-sm text-muted-foreground">{settlementModel==="provider_direct"?"IthutePay commission is billed separately from provider settlement.":"Simulate bank deposits to IthutePay, retention of commission and merchant payouts. Selection applies only to this fixture, not actual routing; bank custody approval is required."}</p>
        <div className="flex flex-wrap gap-2"><button type="button" className={button} disabled={busy||!scoped} onClick={()=>{setSettlementInput(sampleSettlement);setSettlementPreview(null);setCustodyPreview(null);setPayoutRows(settlementModel==="payfac_custody"?"fixture-payout,100000":"");setMessage("");}}>Load synthetic settlement example</button><button type="button" className={button} disabled={busy} onClick={resetSettlement}>Clear fixture</button></div>
        <div className="grid gap-3 md:grid-cols-3">
          {([["acquirer","Fixture acquirer",32],["merchant_usn","Fixture merchant USN",20],["cycle","Fixture cycle",8]] as const).map(([key,label,max])=><label key={key} className="text-sm font-medium">{label}<input className={field} value={settlementInput[key]} maxLength={max} disabled={busy||!scoped} onChange={e=>editSettlement(key,e.target.value)} autoComplete="off"/></label>)}
        </div>
        <p className="text-xs text-muted-foreground">Collection rows: reconciliation reference, gross minor units, provider cost minor units (no header; one row per line). 100 minor units = M1.00.</p>
        <div className="grid gap-3 lg:grid-cols-2">
          {([["expected","Expected collection rows"],["reported","Reported collection rows"]] as const).map(([key,label])=><label key={key} className="text-sm font-medium">{label}<textarea className="mt-1 min-h-28 w-full rounded-xl border border-border bg-background p-3 font-mono text-xs" value={settlementInput[key]} maxLength={100000} disabled={busy||!scoped} onChange={e=>editSettlement(key,e.target.value)}/></label>)}
        </div>
        <label className="block text-sm font-medium">Normalized bank CSV<textarea className="mt-1 min-h-32 w-full rounded-xl border border-border bg-background p-3 font-mono text-xs" value={settlementInput.bank_csv} maxLength={256000} disabled={busy||!scoped} onChange={e=>editSettlement("bank_csv",e.target.value)} spellCheck={false}/></label>
        {settlementModel==="payfac_custody"&&<label className="block text-sm font-medium">Synthetic payout rows (reference, minor units)<textarea className="mt-1 min-h-20 w-full rounded-xl border border-border bg-background p-3 font-mono text-xs" value={payoutRows} maxLength={100000} disabled={busy||!scoped} onChange={e=>{setPayoutRows(e.target.value);setCustodyPreview(null);setMessage("");}}/></label>}
        <button type="button" className={primaryButton} disabled={busy||!scoped||!settlementInput.bank_csv} onClick={()=>void previewSettlement()}>Preview synthetic settlement</button>
        {custodyPreview&&<div className="space-y-3" role="status">
          <p className="font-semibold">{custodyPreview.status==="preview_available"?"Synthetic custody settlement matched":"Custody fixture blocked"}</p>
          <p className="text-sm">Bank deposits: {accountingMoney(custodyPreview.bank_total_minor)} · Difference: {accountingMoney(custodyPreview.bank_difference_minor)}</p>
          {custodyPreview.accounting&&<><div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">{([["Hypothetical commission retained",custodyPreview.accounting.hypothetical_retained_commission_minor],["Merchant payable",custodyPreview.accounting.merchant_payable_minor],["Synthetic merchant payout",custodyPreview.accounting.synthetic_payout_minor],["Outstanding merchant payable",custodyPreview.accounting.outstanding_merchant_payable_minor],["Synthetic custody cash",custodyPreview.accounting.synthetic_custody_cash_minor],["Actual payout",custodyPreview.accounting.actual_payout_minor]] as const).map(([label,n])=><div key={label} className="rounded-lg border border-border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="font-semibold tabular-nums">{accountingMoney(n)}</p></div>)}</div>
          <h4 className="font-semibold">Synthetic custody trial balance</h4><div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr><th className="text-left">Account</th><th>Debit</th><th>Credit</th></tr></thead><tbody>{Object.entries(custodyPreview.accounting.trial_balance).map(([k,v])=><tr key={k}><td>{k.replaceAll("_"," ")}</td><td className="text-right">{accountingMoney(v.debit_minor)}</td><td className="text-right">{accountingMoney(v.credit_minor)}</td></tr>)}<tr className="font-semibold"><td>Total</td><td className="text-right">{accountingMoney(custodyPreview.accounting.total_debit_minor)}</td><td className="text-right">{accountingMoney(custodyPreview.accounting.total_credit_minor)}</td></tr></tbody></table></div>
          <p className="text-sm">{custodyPreview.accounting.journal_count} balanced synthetic journals · Default test pricing only</p></>}
          <p className="text-sm font-semibold">Actual posting and payouts blocked · No funds moved</p>
          <ul className="list-disc pl-5 text-sm">{[...custodyPreview.reasons,...custodyPreview.blockers].map(k=><li key={k}>{k.replaceAll("_"," ")}</li>)}</ul>
          <p className="text-xs break-all">Scoped rehearsal SHA-256: {custodyPreview.evidence_sha256}</p>
        </div>}
        {settlementPreview&&<div className="space-y-3" role="status">
          <p className="font-semibold">{settlementPreview.outcome==="matched_fixture"?"Synthetic settlement matched":"Settlement fixture requires review"}</p>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">{([["Expected provider net",settlementPreview.expected_provider_net_minor],["Reported provider net",settlementPreview.reported_provider_net_minor],["Bank deposits",settlementPreview.bank_total_minor],["Bank difference",settlementPreview.bank_difference_minor],["Transaction net difference",settlementPreview.transaction_net_difference_minor]] as const).map(([label,n])=><div key={label} className="rounded-lg border border-border p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="font-semibold tabular-nums">{accountingMoney(n)}</p></div>)}</div>
          <p className="text-sm">Deposits: {settlementPreview.deposit_count} · Transaction discrepancies: {settlementPreview.transaction_discrepancies}</p>
          {settlementPreview.reasons.length>0&&<ul className="list-disc pl-5 text-sm">{settlementPreview.reasons.map(reason=><li key={reason}>{reason.replaceAll("_"," ")}</li>)}</ul>}
          <p className="text-xs break-all">Fixture evidence SHA-256: {settlementPreview.evidence_sha256}</p>
          <p className="text-sm font-semibold">Bank unauthenticated · Not persisted · Posting disabled</p>
          <div className="rounded-lg border border-border p-3 space-y-2">
            <h4 className="font-semibold">Financial posting rehearsal</h4>
            <p className="text-sm">Default card collection test pricing only. No approved agreement or actual transaction evidence.</p>
            {settlementPreview.posting_rehearsal.accounting?<p className="text-sm">Hypothetical commission receivable: {accountingMoney(settlementPreview.posting_rehearsal.accounting.fee_receivable_minor)} · {settlementPreview.posting_rehearsal.accounting.journal_count} balanced synthetic journals</p>:<p className="text-sm">No journal preview available.</p>}
            <p className="text-sm font-semibold">Actual posting blocked</p>
            <ul className="list-disc pl-5 text-sm">{settlementPreview.posting_rehearsal.blockers.map(b=><li key={b}>{b.replaceAll("_"," ")}</li>)}</ul>
            <p className="text-xs break-all">Scoped rehearsal SHA-256: {settlementPreview.posting_rehearsal.evidence_sha256}</p>
          </div>
        </div>}
      </section>
    </div>}
    <div role="tabpanel" id={tabId+"-panel-readiness"} aria-labelledby={tabId+"-tab-readiness"} hidden={section!=="readiness"}>
      <div className="space-y-4">
      {environment==="sandbox"&&<section aria-label="Certification readiness inventory" className="rounded-xl border border-border p-4 space-y-3">
        <div className="flex flex-wrap justify-between items-center gap-2"><h3 className="font-semibold">Certification readiness inventory</h3><span className="rounded-lg border border-border px-2 py-1 text-xs font-semibold">Release: No go</span></div>
        <p className="text-sm text-muted-foreground">Read-only snapshot of existing evidence. Reported results and offline tests do not certify the provider. No bank request or financial posting is made.</p>
        <button type="button" className={button} disabled={busy||!scoped} onClick={()=>void loadCertificationInventory()}>Refresh certification inventory</button>
        {readinessInventory&&<div role="status" className="space-y-3">
          <p className="text-sm">Profile version {readinessInventory.profile_version} · {readinessInventory.profile_valid?"Locally validated":"Not validated"}</p>
          <dl className="divide-y divide-border">{certificationChecks.map(k=><div key={k} className="flex justify-between gap-3 py-2 text-sm"><dt className="capitalize">{k.replaceAll("_"," ")}</dt><dd className="font-medium text-right">{certificationStates[readinessInventory.checks[k]]}</dd></div>)}</dl>
          {readinessInventory.merchant_debit_attempt_reserved&&<p className="text-sm font-semibold">A merchant-wide Debit attempt is reserved. Never replay it.</p>}
          <div className="grid gap-2 sm:grid-cols-3">{Object.entries(readinessInventory.network_switches).map(([k,v])=><div key={k} className="rounded-lg border border-border p-2 text-sm"><p className="capitalize">{k.replaceAll("_"," ")}</p><p className="font-semibold">{v?"Server opt-in enabled":"Server gate locked"}</p></div>)}</div>
          <h4 className="text-sm font-semibold">External requirements — all pending</h4>
          <ul className="list-disc pl-5 text-sm">{readinessInventory.external_blockers.map(k=><li key={k}>{k.replaceAll("_"," ")}</li>)}</ul>
          <p className="text-sm font-semibold">Provider uncertified · Posting disabled · Live disabled</p>
        </div>}
      </section>}
      {(!summary||!scoped)&&<p className="rounded-xl border border-dashed border-border p-5 text-sm text-muted-foreground">Select an active merchant and application, then load profile status to view or configure credentials.</p>}
      {summary&&scoped&&<>
      <dl className="grid gap-2 rounded-xl border border-border p-3 text-sm md:grid-cols-2">
        <div><dt className="text-muted-foreground">Gateway</dt><dd className="break-all">{summary.gateway}</dd></div><div><dt className="text-muted-foreground">State / version</dt><dd className="font-semibold">{summary.state.replaceAll("_"," ")} / {summary.version}</dd></div>
        <div><dt className="text-muted-foreground">Local validation</dt><dd>{summary.configuration_valid?"Valid staged profile":"Not validated"}</dd></div>
        <div><dt className="text-muted-foreground">Authentication / currency</dt><dd>{summary.authentication??"—"} / {summary.currency??"—"}</dd></div>
        <div><dt className="text-muted-foreground">Requested products</dt><dd>{summary.products.join(", ")||"None"}</dd></div>
        <div><dt className="text-muted-foreground">Reporting / callback</dt><dd>{summary.reporting_configured?"Set":"Not set"} / {summary.callback_configured?"Set":"Not set"}</dd></div>
        <div><dt className="text-muted-foreground">3DS return / amount limit</dt><dd>{summary.three_ds_return_configured?"Set":"Not set"} / {summary.limit_configured?"Set":"Not set"}</dd></div>
      </dl>
      <details className="rounded-xl border border-border p-4" open>
        <summary className="cursor-pointer text-sm font-semibold">Validation and release assessment — No go</summary>
        <p className="mt-2 text-sm text-muted-foreground">Local checks validate stored configuration only. Optional entries may be absent. No bank authentication or network request is performed by loading this status.</p>
        <div className="mt-3 grid gap-4 lg:grid-cols-2">
          {[{title:"Local validation",checks:summary.local_checks},{title:"External bank verification",checks:summary.external_checks}].map(group=><div key={group.title}>
            <h3 className="text-sm font-semibold">{group.title}</h3>
            <dl className="divide-y divide-border">{Object.entries(group.checks).map(([name,state])=><div key={name} className="flex justify-between gap-3 py-2 text-sm"><dt className="capitalize">{name.replaceAll("_"," ")}</dt><dd className="font-medium">{state==="pass"?"Passed locally":state==="blocked"?"Blocked":state==="not_configured"?"Not configured":"Unverified"}</dd></div>)}</dl>
          </div>)}
        </div>
      </details>

      </>}
      </div>
    </div>

  </section>;
}
export default function EnvironmentProfilesPage(){
  const [environment,setEnvironment]=useState<Environment>("sandbox");
  const [busy,setBusy]=useState(false);
  const environments:readonly {id:Environment;label:string}[]=[{id:"sandbox",label:"Sandbox / Test"},{id:"production",label:"Production / Live"}];
  return <div className="w-full space-y-4">
    <PageHeader title="Nedbank / iVeri environment profiles" description="Configure bank-issued credentials, test connectivity and review certification readiness."/>
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card p-3">
      <p className="text-sm text-muted-foreground">Profiles are encrypted and inactive. No payment activation. Never enter cardholder data.</p>
      <div className="flex flex-wrap gap-3"><Link className="text-sm font-semibold text-primary underline-offset-4 hover:underline" href="/dashboard/providers/iveri">Legacy test configuration</Link><Link className="text-sm font-semibold text-primary underline-offset-4 hover:underline" href="/dashboard/providers/iveri/certification">Certification evidence</Link></div>
    </div>
    <Tabs id="iveri-environment" label="Payment environment" items={environments} value={environment} onChange={setEnvironment} disabled={busy}/>
    <p className="text-xs text-muted-foreground">Switching environments clears unsaved inputs and displayed diagnostics. Saved profiles are unaffected.</p>
    {environments.map(item=><div key={item.id} role="tabpanel" id={"iveri-environment-panel-"+item.id} aria-labelledby={"iveri-environment-tab-"+item.id} hidden={environment!==item.id}>
      {environment===item.id&&<EnvironmentPanel key={item.id} environment={item.id} onBusyChange={setBusy}/>}
    </div>)}
  </div>;
}
