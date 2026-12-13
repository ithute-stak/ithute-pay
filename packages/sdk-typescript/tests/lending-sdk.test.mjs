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
