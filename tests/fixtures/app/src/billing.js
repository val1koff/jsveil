import { BILLING_URL } from "./config.js";

class BillingClient {
  constructor(baseUrl) {
    this.baseUrl = baseUrl;
  }
  call(path, init) {
    return fetch(`${this.baseUrl}${path}`, init);
  }
  invoices(accountId) {
    return this.call(`/accounts/${accountId}/invoices`);
  }
  refund(invoiceId, amount) {
    return this.call(`/invoices/${invoiceId}/refund`, {
      method: "POST",
      body: JSON.stringify({ amount, reason: "requested_by_customer" }),
    });
  }
}

export const billing = new BillingClient(BILLING_URL);
