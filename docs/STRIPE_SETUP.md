# Historical manual Stripe Payment Links

The public checkout uses the official pricing page. The repository documents
the PayPal fulfillment service separately. The steps below describe the old
manual Stripe workflow and do not change the live checkout.
[Official pricing](https://getroar.tech/#pricing) · [PayPal fulfillment](VERCEL_FULFILLMENT.md)

The old site used static GitHub Pages. A Stripe Payment Link hosted its own
payment form and kept the purchase amount on the processor side.

## 1. Create three one-time prices

In the Stripe Dashboard create three products, each with a **one-time** price
(never recurring — ROAR is not a subscription):

| Product          | Price |
|------------------|------:|
| ROAR Pro         |   $19 |
| ROAR Developer   |   $29 |
| ROAR Supporter   |   $49 |

These must match `PRICING` in `commercial_config.py`. That dict is the single
source of truth for what ROAR costs; Stripe is just where the money moves.

## 2. Create a Payment Link per product

For each product, create a Payment Link. Under "After payment", set a redirect
to:

    https://getroar.tech/purchase/success.html

Collect the buyer's email — you need it to send the licence.

## 3. Put the links in the site

Paste each link into the `purchase` block near the bottom of `site/index.html`:

```js
purchase: {
  pro: "https://buy.stripe.com/…",
  developer: "https://buy.stripe.com/…",
  supporter: "https://buy.stripe.com/…",
},
```

In the historical deployment, GitHub Pages served `site/`. An edition left
empty offered a pre-order email link.

Payment Links are **public URLs and are safe to commit**. A Stripe *secret key*
or *webhook secret* is never safe to commit — and this setup does not need one.

## 4. Fulfil the licence

> **Stripe payment completion must not automatically imply that a license was
> delivered.** Delivery only counts once you have issued the licence and sent
> it. The success page says the licence "will be delivered" for exactly this
> reason — never edit it to claim one was emailed.

Fulfilment is manual and deliberately so: the Ed25519 signing key lives only on
the owner's machine (`~/.roar-signing/`), never on a server and never in this
repository.

1. Stripe notifies you that a payment succeeded.
2. Confirm it in the Stripe Dashboard. Never trust a redirect or a URL
   parameter as proof of payment.
3. Sign the licence offline:

   ```bash
   export ROAR_LICENSE_PRIVATE_KEY_FILE=~/.roar-signing/roar_license_private_key.pem
   python scripts/issue_license.py --edition pro --name "Buyer Name" --email buyer@example.com
   ```

4. Email the resulting `.json` to the buyer. They import it under
   Settings → License; verification happens on their own device.
5. Record the Stripe payment id you fulfilled, so a duplicate notification
   cannot produce a second licence for one sale.

`fulfillment.py` marks where an automated version of step 3 would live. It
validates a request and then refuses, on purpose — see
`docs/WEBSITE_IMPLEMENTATION.md` for what a real implementation would have to
do first.

## 5. Test before charging anyone

Use Stripe **test mode** first: complete a purchase, cancel one, and repeat a
purchase to see what a double-buy looks like. Keep test and live links
separate — never paste a test link into the live site.

## Refunds

Refund in Stripe. A refunded licence stays technically valid, because validation
is offline and there is nothing to phone home to. That makes refunds a trust
matter rather than a technical one: record them alongside the issued-licence
log. See `docs/REFUND_POLICY.md`.

## PayPal variant

The same seam accepts PayPal links — per edition, mixable with Stripe. Two
kinds pass the site's trusted-host test:

1. **PayPal payment links (recommended).** In the PayPal Business dashboard:
   Pay Links and Buttons → Create pay link → "Sell a product or service" →
   fixed amount ($19 / $29 / $49, one per edition, one-time). The amount is
   fixed on PayPal's side, like a Stripe Payment Link. Links look like
   `https://www.paypal.com/ncp/payment/XXXXXXXX`.
2. **PayPal.Me** (`https://paypal.me/<handle>/19`) — instant if you have a
   handle, but the buyer can edit the amount before paying, so treat the
   payment email as the source of truth, not the link.

Differences from Stripe to plan around:

- **No custom redirect** on simple PayPal links — buyers see PayPal's own
  confirmation, not `purchase/success.html`. Fulfilment is AUTOMATED for
  PayPal via the Vercel service (docs/VERCEL_FULFILLMENT.md); the manual path
  (verify in the dashboard → `scripts/issue_license.py` → email) remains the
  fallback and the refund route.
- The same rule applies with extra force: **PayPal payment completion must not
  automatically imply a licence was delivered** — verify the payment in the
  dashboard before signing, and record the transaction ID against the issued
  licence so one sale can never mint two.
- Never commit PayPal API credentials, client IDs with secrets, or webhook
  IDs — payment LINKS are public; credentials never are.

## What we deliberately do not do

- No account, no login, no customer portal.
- No telemetry, and no purchase data inside the app.
- No licence key in the browser. The FOUNDER signing key is never on any
  server; the only server-held key is the subordinate, revocable fulfilment
  key (docs/VERCEL_FULFILLMENT.md).
- No subscription, and no recurring price in Stripe or PayPal.
