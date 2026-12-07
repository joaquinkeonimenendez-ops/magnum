"""The simulated checkout page, shown when no Stripe key is configured."""

from __future__ import annotations

from html import escape
from string import Template

from magnum.config import Config
from magnum.models import Lead
from magnum.payments.checkout import TRIAL_DAYS

_STYLE = """
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background: #f6f8fa;
         color: #1a2433; line-height: 1.45; }
  .test-mode { background: #fff4d6; color: #7a5200; text-align: center; padding: 9px 16px; font-size: 0.85rem;
               font-weight: 600; border-bottom: 1px solid #f0dca0; }
  main { max-width: 880px; margin: 0 auto; padding: 44px 20px 64px; display: grid; gap: 40px;
         grid-template-columns: 1fr 1fr; }
  .eyebrow { color: #68758a; font-size: 0.9rem; margin: 0 0 6px; }
  h1 { font-size: 1.55rem; margin: 0 0 4px; }
  .total { font-size: 2.3rem; font-weight: 700; margin: 6px 0 24px; }
  .total small { font-size: 0.95rem; font-weight: 500; color: #68758a; }
  .line { display: flex; justify-content: space-between; gap: 16px; padding: 14px 0; border-top: 1px solid #e3e8ef; }
  .line p { margin: 2px 0 0; color: #68758a; font-size: 0.88rem; }
  .line strong { white-space: nowrap; }
  .card { background: #fff; border: 1px solid #e3e8ef; border-radius: 12px; padding: 28px;
          box-shadow: 0 8px 24px rgba(26, 36, 51, 0.06); }
  .card h2 { font-size: 1.05rem; margin: 0 0 18px; }
  label { display: block; font-size: 0.85rem; font-weight: 600; margin: 14px 0 6px; }
  input { width: 100%; padding: 11px 12px; font: inherit; border: 1px solid #cfd7e2; border-radius: 7px; }
  input:focus { outline: 2px solid #b8cdfb; border-color: #2f6fed; }
  .pair { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  button { width: 100%; margin-top: 22px; padding: 13px; font: inherit; font-weight: 700; color: #fff;
           background: #2f6fed; border: 0; border-radius: 7px; cursor: pointer; }
  button:hover { background: #2259cf; }
  .note { margin: 14px 0 0; font-size: 0.8rem; color: #68758a; text-align: center; }
  .done { max-width: 520px; margin: 0 auto; padding: 72px 20px; text-align: center; }
  .check { width: 64px; height: 64px; margin: 0 auto 20px; border-radius: 50%; background: #e3f6ea; color: #1c8a4a;
           font-size: 2rem; line-height: 64px; }
  .done p { color: #68758a; }
  @media (max-width: 720px) { main { grid-template-columns: 1fr; gap: 28px; padding-top: 28px; } }
"""

_SHELL = Template("""\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex">
<title>$title</title>
<style>$style</style>
</head>
<body>
<div class="test-mode">Test mode: no real payment. Nothing is charged and no card details are sent.</div>
$body
</body>
</html>
""")

# the card inputs have no name attribute on purpose, so the browser never submits them
_CHECKOUT = Template("""\
<main>
  <section>
    <p class="eyebrow">Website for</p>
    <h1>$business</h1>
    <div class="total">$setup <small>due today</small></div>
    <div class="line">
      <div><strong>Website setup</strong><p>One-time fee</p></div>
      <strong>$setup</strong>
    </div>
    <div class="line">
      <div><strong>Hosting and maintenance</strong><p>$monthly per month after $trial days free</p></div>
      <strong>$trial days free</strong>
    </div>
  </section>
  <form class="card" method="post" action="/checkout/$token/pay">
    <h2>Pay with card</h2>
    <label for="email">Email</label>
    <input id="email" type="email" placeholder="you@example.com" autocomplete="off">
    <label for="card">Card number</label>
    <input id="card" inputmode="numeric" placeholder="4242 4242 4242 4242" autocomplete="off">
    <div class="pair">
      <div><label for="expiry">Expiry</label><input id="expiry" placeholder="MM / YY" autocomplete="off"></div>
      <div><label for="cvc">CVC</label><input id="cvc" inputmode="numeric" placeholder="123" autocomplete="off"></div>
    </div>
    <label for="holder">Name on card</label>
    <input id="holder" autocomplete="off">
    <button type="submit">Pay $setup</button>
    <p class="note">Simulated checkout. Any values work.</p>
  </form>
</main>
""")

_PAID = Template("""\
<div class="done">
  <div class="check">&#10003;</div>
  <h1>Payment received</h1>
  <p>$setup setup fee for <strong>$business</strong>. Hosting and maintenance starts at $monthly per month
     after $trial days free.</p>
  <p>This was a simulated payment. No money moved.</p>
</div>
""")


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def checkout_page(lead: Lead, config: Config, token: str) -> str:
    """The pay form, or the confirmation once the lead is marked paid."""
    body = _PAID if lead.paid else _CHECKOUT
    values = {
        "business": escape(lead.name),
        "setup": _money(config.setup_fee_cents),
        "monthly": _money(config.monthly_cents),
        "token": escape(token),
        "trial": TRIAL_DAYS,
    }
    title = "Payment received" if lead.paid else f"Checkout: {escape(lead.name)}"
    return _SHELL.substitute(title=title, style=_STYLE, body=body.substitute(values))
