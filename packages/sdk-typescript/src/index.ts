/** Server-side only: create one client per company, application and scope. */
export interface IthutePayBridgeOptions { apiKey: string; baseUrl?: string; signRequests?: boolean; }
export type GatewayPayload = Record<string, unknown>;
export type RecoveryKind = "payment_intent" | "payout" | "checkout_session" | "payment_link" |
  "transfer" | "mandate" | "mandate_charge" | "reversal";

export class IPayError extends Error {
  constructor(public readonly statusCode: number) {
    super(`iPay request failed (${statusCode}); reconcile the original request`);
  }
}

function identifier(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(value)) throw new Error("Invalid resource identifier");
  return value;
}
const hex = (bytes: Uint8Array) => Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");

export class IthutePayBridgeClient {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly signRequests: boolean;

  constructor(options: IthutePayBridgeOptions) {
    this.apiKey = options.apiKey;
    this.baseUrl = (options.baseUrl ?? "http://localhost:8001/api/v1").replace(/\/+$/, "");
    this.signRequests = options.signRequests ?? false;
  }

  private async request<T>(method: string, path: string, body?: GatewayPayload, idempotencyKey?: string,
                           query?: Record<string, string | number>): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`);
    Object.entries(query ?? {}).forEach(([key, value]) => url.searchParams.set(key, String(value)));
    const raw = body === undefined ? "" : JSON.stringify(body);
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.apiKey}`, Accept: "application/json",
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}),
    };
    if (this.signRequests) {
      const encoder = new TextEncoder();
      const stamp = String(Math.floor(Date.now() / 1000));
      const nonce = hex(crypto.getRandomValues(new Uint8Array(18)));
      const bodyHash = hex(new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(raw))));
      const canonical = `${stamp}\n${nonce}\n${method.toUpperCase()}\n${url.pathname}\n${bodyHash}`;
      const key = await crypto.subtle.importKey("raw", encoder.encode(this.apiKey),
        { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
      const digest = hex(new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(canonical))));
      Object.assign(headers, { "X-IPB-Timestamp": stamp, "X-IPB-Nonce": nonce, "X-IPB-Signature": `sha256=${digest}` });
    }
    // No automatic retry or fallback to another company's credentials.
    const response = await fetch(url.toString(), { method, headers, body: body === undefined ? undefined : raw });
    if (!response.ok) throw new IPayError(response.status);
    return await response.json() as T;
  }

  capabilities<T = GatewayPayload>(currency = "LSL") {
    return this.request<T>("GET", "/payments/capabilities", undefined, undefined, { currency });
  }

  /** Check discovery credentials against trusted server-side company configuration. */
  async verifyLendingCompany(expected: {platform: string; externalCompanyId: string; merchantId: string; applicationId: string}) {
    const result = await this.capabilities();
    const binding = result?.lending_company as GatewayPayload | null;
    if (!binding || !Object.values(expected).every(value => typeof value === "string" && value.length > 0)
      || binding.platform !== expected.platform || binding.external_company_id !== expected.externalCompanyId
      || binding.merchant_id !== expected.merchantId || binding.application_id !== expected.applicationId
      || binding.environment !== "test" || binding.status !== "active"
      || result.merchant_id !== expected.merchantId || result.application_id !== expected.applicationId
      || result.application_environment !== "test" || binding.execution_authorized !== false || binding.live_enabled !== false) {
      throw new Error("iPay lending company identity mismatch");
    }
    return binding;
  }

  /** Local identity only; not payment evidence or authority to retry. */
  recoverPayment<T = GatewayPayload>(resourceType: RecoveryKind, idempotencyKey: string) {
    return this.request<T>("POST", "/developer/payment-recovery",
      { resource_type: resourceType, idempotency_key: idempotencyKey });
  }

  /** Synthetic M-PESA payout planning; no dispatch or reservation. */
  previewLendingMpesaDisbursement<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/lending/mpesa/disbursement-preview", payload);
  }
  /** Synthetic borrower repayment planning; no checkout URL or charge. */
  previewLendingMpesaCheckout<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/lending/mpesa/checkout-preview", payload);
  }
  recoverLendingMpesaPlan<T = GatewayPayload>(reference: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/disbursement-plans", undefined, undefined, { reference });
  }
  getLendingMpesaPlan<T = GatewayPayload>(planId: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/disbursement-plans/" + identifier(planId));
  }

  /** Create a durable local test request, not a payout or checkout session. */
  createLendingMpesaDisbursementRequest<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payments/lending/mpesa/requests/disbursement", payload, idempotencyKey);
  }
  createLendingMpesaCheckoutRequest<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payments/lending/mpesa/requests/checkout", payload, idempotencyKey);
  }
  listLendingMpesaRequests<T = GatewayPayload>(limit = 50, after?: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests", undefined, undefined,
      { limit, ...(after ? { after: identifier(after) } : {}) });
  }
  recoverLendingMpesaRequest<T = GatewayPayload>(reference: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/recover", undefined, undefined, { reference });
  }
  getLendingMpesaRequest<T = GatewayPayload>(requestId: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/" + identifier(requestId));
  }
  reconcileLendingMpesaRequest<T = GatewayPayload>(requestId: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/" + identifier(requestId) + "/reconciliation");
  }
  cancelLendingMpesaRequest<T = GatewayPayload>(requestId: string, expectedVersion: number) {
    return this.request<T>("POST", "/payments/lending/mpesa/requests/" + identifier(requestId) + "/cancel",
      { expected_version: expectedVersion });
  }

  lendingMpesaEvents<T = GatewayPayload>(limit = 50, before?: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/events", undefined, undefined,
      { limit, ...(before ? { before: identifier(before) } : {}) });
  }
  lendingMpesaDelivery<T = GatewayPayload>(eventId: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/delivery", undefined, undefined,
      { event_id: identifier(eventId) });
  }
  lendingMpesaWebhookPreview<T = GatewayPayload>(eventId: string) {
    return this.request<T>("GET", "/payments/lending/mpesa/requests/webhook-preview", undefined, undefined,
      { event_id: identifier(eventId) });
  }
  reconcileLendingMpesaBatch<T = GatewayPayload>(requestIds: string[]) {
    return this.request<T>("POST", "/payments/lending/mpesa/requests/reconcile-batch", { request_ids: requestIds });
  }

  collectionSchedule<T = GatewayPayload>(horizonDays = 7, limit = 50, after?: string) {
    return this.request<T>("GET", "/payments/collections/mpesa-collection-schedule", undefined, undefined,
      { horizon_days: horizonDays, limit, ...(after ? { after: identifier(after) } : {}) });
  }

  listMandateFixtures<T = GatewayPayload>(limit = 50, after?: string) {
    return this.request<T>("GET", "/payments/collections/mpesa-mandate-fixtures", undefined, undefined,
      { limit, ...(after ? { after: identifier(after) } : {}) });
  }

  listEvents<T = GatewayPayload[]>(limit = 50) {
    return this.request<T>("GET", "/developer/events", undefined, undefined, { limit });
  }

  payfacEvents<T = GatewayPayload>(limit = 50, before?: string) {
    return this.request<T>("GET", "/payments/payfac/events", undefined, undefined,
      { limit, ...(before ? { before: identifier(before) } : {}) });
  }

  createPaymentIntent<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payment-intents", payload, idempotencyKey);
  }

  getPaymentIntent<T = GatewayPayload>(paymentId: string) {
    return this.request<T>("GET", `/payment-intents/${identifier(paymentId)}`);
  }

  refreshPaymentIntent<T = GatewayPayload>(paymentId: string) {
    return this.request<T>("POST", `/payment-intents/${identifier(paymentId)}/refresh-status`);
  }

  cancelPaymentIntent<T = GatewayPayload>(paymentId: string) {
    return this.request<T>("POST", `/payment-intents/${identifier(paymentId)}/cancel`);
  }

  confirmPaymentIntent<T = GatewayPayload>(paymentId: string) {
    return this.request<T>("POST", `/payment-intents/${identifier(paymentId)}/confirm`);
  }

  createCheckoutSession<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/checkout-sessions", payload, idempotencyKey);
  }

  getCheckoutSession<T = GatewayPayload>(sessionId: string) {
    return this.request<T>("GET", `/checkout-sessions/${identifier(sessionId)}`);
  }

  createPaymentLink<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payment-links", payload, idempotencyKey);
  }

  getPaymentLink<T = GatewayPayload>(linkId: string) {
    return this.request<T>("GET", `/payment-links/${identifier(linkId)}`);
  }

  quotePayout<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payouts/quote", payload);
  }

  createPayout<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payouts", payload, idempotencyKey);
  }

  getPayout<T = GatewayPayload>(payoutId: string) {
    return this.request<T>("GET", `/payouts/${identifier(payoutId)}`);
  }

  refreshPayout<T = GatewayPayload>(payoutId: string) {
    return this.request<T>("POST", `/payouts/${identifier(payoutId)}/refresh-status`);
  }

  createTransfer<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/transfers", payload, idempotencyKey);
  }

  getTransfer<T = GatewayPayload>(transferId: string) {
    return this.request<T>("GET", `/transfers/${identifier(transferId)}`);
  }

  createMandate<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/mandates", payload, idempotencyKey);
  }

  getMandate<T = GatewayPayload>(mandateId: string) {
    return this.request<T>("GET", `/mandates/${identifier(mandateId)}`);
  }

  refreshMandate<T = GatewayPayload>(mandateId: string) {
    return this.request<T>("POST", `/mandates/${identifier(mandateId)}/refresh`);
  }

  chargeMandate<T = GatewayPayload>(mandateId: string, payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", `/mandates/${identifier(mandateId)}/charges`, payload, idempotencyKey);
  }

  cancelMandate<T = GatewayPayload>(mandateId: string) {
    return this.request<T>("POST", `/mandates/${identifier(mandateId)}/cancel`);
  }

  getTransaction<T = GatewayPayload>(transactionId: string) {
    return this.request<T>("GET", `/transactions/${identifier(transactionId)}`);
  }

  refreshTransaction<T = GatewayPayload>(transactionId: string) {
    return this.request<T>("POST", `/transactions/${identifier(transactionId)}/refresh-status`);
  }

  reverseTransaction<T = GatewayPayload>(transactionId: string, payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", `/transactions/${identifier(transactionId)}/reversals`, payload, idempotencyKey);
  }

  getReversal<T = GatewayPayload>(reversalId: string) {
    return this.request<T>("GET", `/reversals/${identifier(reversalId)}`);
  }

  createCustomerFixture<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/customers", payload, idempotencyKey);
  }

  createCollectionDraft<T = GatewayPayload>(payload: GatewayPayload, idempotencyKey: string) {
    return this.request<T>("POST", "/payments/collections", payload, idempotencyKey);
  }

  getCollectionDraft<T = GatewayPayload>(draftId: string) {
    return this.request<T>("GET", `/payments/collections/${identifier(draftId)}`);
  }

  cancelCollectionDraft<T = GatewayPayload>(draftId: string, payload: GatewayPayload) {
    return this.request<T>("POST", `/payments/collections/${identifier(draftId)}/cancel`, payload);
  }

  previewLoanRepayment<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/collections/loan-repayment-preview", payload);
  }

  submitLenderSnapshot<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/collections/lender-snapshots", payload);
  }

  getLenderSnapshot<T = GatewayPayload>(loanReference: string) {
    return this.request<T>("GET", `/payments/collections/lender-snapshots/${identifier(loanReference)}`);
  }

  previewMpesaBatch<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/collections/mpesa-batch-preview", payload);
  }

  registerMandateFixture<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/collections/mpesa-mandate-fixtures", payload);
  }

  revokeMandateFixture<T = GatewayPayload>(mandateId: string) {
    return this.request<T>("POST", `/payments/collections/mpesa-mandate-fixtures/${identifier(mandateId)}/revoke`);
  }

  createCardLoanHold<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/payments/collections/payfac-loan-holds", payload);
  }

  getCardLoanHold<T = GatewayPayload>(loanReference: string) {
    return this.request<T>("GET", `/payments/collections/payfac-loan-holds/${identifier(loanReference)}`);
  }

  submitBeneficiaryFixture<T = GatewayPayload>(borrowerReference: string, payload: GatewayPayload) {
    return this.request<T>("POST", `/payments/payfac/beneficiaries/${identifier(borrowerReference)}`, payload);
  }

  submitDisbursementFixture<T = GatewayPayload>(loanReference: string, payload: GatewayPayload) {
    return this.request<T>("POST", `/payments/payfac/disbursements/${identifier(loanReference)}`, payload);
  }

  getDisbursementFixture<T = GatewayPayload>(loanReference: string) {
    return this.request<T>("GET", `/payments/payfac/disbursements/${identifier(loanReference)}`);
  }

  getDisbursementReadiness<T = GatewayPayload>(loanReference: string) {
    return this.request<T>("GET", `/payments/payfac/disbursements/${identifier(loanReference)}/readiness`);
  }

  listWebhookEndpoints<T = GatewayPayload[]>() {
    return this.request<T>("GET", "/developer/webhook-endpoints");
  }

  registerWebhook<T = GatewayPayload>(payload: GatewayPayload) {
    return this.request<T>("POST", "/developer/webhook-endpoints", payload);
  }

  replayWebhook<T = GatewayPayload>(deliveryId: string) {
    return this.request<T>("POST", `/developer/webhook-deliveries/${identifier(deliveryId)}/replay`);
  }
}

export const IPayClient = IthutePayBridgeClient;
export const PayBridgeClient = IthutePayBridgeClient;
