import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { pathToFileURL } from "node:url";
import { join } from "node:path";

const { IPayClient, IPayError, IthutePayBridgeClient, PayBridgeClient } =
  await import(pathToFileURL(join(process.env.SDK_BUILD_DIR, "index.js")).href);

test("signed recovery uses original key and isolated credential", async () => {
  assert.equal(IPayClient, IthutePayBridgeClient);
  assert.equal(IPayClient, PayBridgeClient);
  const previous = globalThis.fetch;
  const captured = [];
  globalThis.fetch = async (url, options) => {
    captured.push({url, ...options});
    return new Response(JSON.stringify({financial_evidence: false}), {status: 200});
  };
  try {
    for (const apiKey of ["ipb_test_alpha", "ipb_test_beta"]) {
      const sdk = new IPayClient({apiKey, baseUrl: "https://example.invalid/api/v1", signRequests: true});
      assert.equal((await sdk.recoverPayment("payout", "same-key")).financial_evidence, false);
      const {url, method, body, headers} = captured.at(-1);
      assert.equal(url, "https://example.invalid/api/v1/developer/payment-recovery");
      assert.equal(method, "POST");
      assert.deepEqual(JSON.parse(body), {resource_type: "payout", idempotency_key: "same-key"});
      assert.equal(headers.Authorization, "Bearer " + apiKey);
      const canonical = [headers["X-IPB-Timestamp"], headers["X-IPB-Nonce"], method,
        new URL(url).pathname, createHash("sha256").update(body).digest("hex")].join("\n");
      assert.equal(headers["X-IPB-Signature"], "sha256=" + createHmac("sha256", apiKey).update(canonical).digest("hex"));
      assert.equal(headers["Idempotency-Key"], undefined);
    }
    assert.notEqual(captured[0].headers["X-IPB-Nonce"], captured[1].headers["X-IPB-Nonce"]);
  } finally {
    globalThis.fetch = previous;
  }
});

test("schedule pagination, original idempotency header and no retry", async () => {
  const previous = globalThis.fetch;
  const captured = [];
  globalThis.fetch = async (url, options) => {
    captured.push({url, ...options});
    return new Response(JSON.stringify({}), {status: captured.length === 3 ? 404 : 200});
  };
  try {
    const sdk = new IPayClient({apiKey: "ipb_test_fixture"});
    await sdk.createPayout({amount: "23.45"}, "loan-one");
    assert.equal(captured[0].headers["Idempotency-Key"], "loan-one");
    await sdk.collectionSchedule(31, 50, "fixture");
    assert.equal(new URL(captured[1].url).searchParams.get("horizon_days"), "31");
    assert.equal(new URL(captured[1].url).searchParams.get("after"), "fixture");
    await assert.rejects(sdk.recoverPayment("payout", "loan-one"), error => error instanceof IPayError && error.statusCode === 404);
    assert.equal(captured.length, 3);
    assert.throws(() => sdk.getPayout("../other"), /Invalid resource/);
    assert.equal(captured.length, 3);
  } finally {
    globalThis.fetch = previous;
  }
});

test("reviewed discovery identity refuses other company and live or pending mappings", async () => {
  const expected = {platform: "loanhub", externalCompanyId: "company-a", merchantId: "merchant-a", applicationId: "app-a"};
  const binding = {platform: "loanhub", external_company_id: "company-a", merchant_id: "merchant-a",
    application_id: "app-a", environment: "test", status: "active", execution_authorized: false, live_enabled: false};
  const previous = globalThis.fetch;
  let response = {...binding, application_environment: "test", lending_company: binding};
  globalThis.fetch = async () => new Response(JSON.stringify(response), {status: 200});
  try {
    const sdk = new IPayClient({apiKey: "ipb_test_company"});
    assert.deepEqual(await sdk.verifyLendingCompany(expected), binding);
    for (const wrong of [{external_company_id: "company-b"}, {merchant_id: "merchant-b"},
      {application_id: "app-b"}, {live_enabled: true}, {status: "pending"}]) {
      response = {...response, lending_company: {...binding, ...wrong}};
      await assert.rejects(sdk.verifyLendingCompany(expected), /identity mismatch/);
    }
    response.lending_company = null;
    await assert.rejects(sdk.verifyLendingCompany(expected), /identity mismatch/);
  } finally {
    globalThis.fetch = previous;
  }
});

test("M-PESA lending preview and existing plan recovery never call execution routes", async () => {
  const previous = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({url, ...options});
    return new Response(JSON.stringify({execution_authorized: false}), {status: 200});
  };
  try {
    const sdk = new IPayClient({apiKey: "ipb_test_company"});
    const payload = {reference: "loan-operation-001", confirm_synthetic_only: true};
    assert.equal((await sdk.previewLendingMpesaDisbursement(payload)).execution_authorized, false);
    await sdk.previewLendingMpesaCheckout(payload);
    await sdk.recoverLendingMpesaPlan("loan-operation-001");
    await sdk.getLendingMpesaPlan("fixture-id");
    assert.deepEqual(calls.map(c => new URL(c.url).pathname), [
      "/api/v1/payments/lending/mpesa/disbursement-preview",
      "/api/v1/payments/lending/mpesa/checkout-preview",
      "/api/v1/payments/lending/mpesa/disbursement-plans",
      "/api/v1/payments/lending/mpesa/disbursement-plans/fixture-id",
    ]);
    assert.deepEqual(calls.map(c => c.method), ["POST","POST","GET","GET"]);
    assert.equal(new URL(calls[2].url).searchParams.get("reference"), "loan-operation-001");
    calls.forEach(c => assert.equal(c.headers["Idempotency-Key"], undefined));
    assert.throws(() => sdk.getLendingMpesaPlan("../foreign"), /Invalid resource/);
  } finally {
    globalThis.fetch = previous;
  }
});

test("durable lending request lifecycle uses original key and local routes", async () => {
  const previous = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({url, ...options});
    return new Response(JSON.stringify({execution_authorized: false}), {status: calls.length === 8 ? 409 : 200});
  };
  try {
    const sdk = new IPayClient({apiKey: "ipb_test_company"});
    const payload = {reference: "loan-op-001"};
    assert.equal((await sdk.createLendingMpesaDisbursementRequest(payload, "original-key")).execution_authorized, false);
    await sdk.createLendingMpesaCheckoutRequest(payload, "original-key");
    await sdk.listLendingMpesaRequests(3, "fixture-id");
    await sdk.recoverLendingMpesaRequest("loan-op-001");
    await sdk.getLendingMpesaRequest("fixture-id");
    await sdk.reconcileLendingMpesaRequest("fixture-id");
    await sdk.cancelLendingMpesaRequest("fixture-id", 0);
    assert.deepEqual(calls.map(c => new URL(c.url).pathname.split("/requests")[1]),
      ["/disbursement", "/checkout", "", "/recover", "/fixture-id", "/fixture-id/reconciliation", "/fixture-id/cancel"]);
    assert.deepEqual(calls.map(c => c.method), ["POST", "POST", "GET", "GET", "GET", "GET", "POST"]);
    assert.equal(calls[0].headers["Idempotency-Key"], "original-key");
    assert.equal(calls[1].headers["Idempotency-Key"], "original-key");
    assert.equal(new URL(calls[2].url).searchParams.get("after"), "fixture-id");
    assert.equal(new URL(calls[3].url).searchParams.get("reference"), "loan-op-001");
    assert.deepEqual(JSON.parse(calls[6].body), {expected_version: 0});
    await assert.rejects(sdk.createLendingMpesaCheckoutRequest(payload, "original-key"), e => e instanceof IPayError && e.statusCode === 409);
    assert.equal(calls.length, 8);
    assert.throws(() => sdk.getLendingMpesaRequest("../other"), /Invalid resource/);
  } finally {
    globalThis.fetch = previous;
  }
});
