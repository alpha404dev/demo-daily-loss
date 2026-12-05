# Refund window

The vague version: "Customers can get a refund within 30 days." Guesses hidden inside it: 30 days from order, payment, shipping or delivery? Calendar days or business days? In whose time zone? Does it cover used items, sale items, shipping fees? What happens on day 30 at 23:59? The table below is one possible set of answers, to show the method outside trading.

**What it does:** Decides whether a refund request is accepted and how much is refunded.

**Status:** example

## Definitions

- Window start: the delivery time recorded by the carrier.
- Day: calendar day in the shop's time zone (UTC+8). The window closes at 23:59:59 on day 30.
- Item price: what the customer paid for the item after discounts. Shipping is separate.

## Rules

| ID | Rule | Example | Expected |
| --- | --- | --- | --- |
| R1 | Refund accepted within 30 days of delivery | Delivered 1 Mar 10:00; request 20 Mar | Accepted |
| R2 | Day 30 counts until 23:59:59 | Delivered 1 Mar; request 31 Mar 23:59 | Accepted |
| R3 | Day 31 is too late | Delivered 1 Mar; request 1 Apr 00:00 | Rejected, reason "window closed" |
| R4 | Window starts at delivery, not at order | Ordered 1 Feb, delivered 25 Feb; request 20 Mar | Accepted |
| R5 | No delivery record means no refund yet | Order shipped, no delivery scan; request today | Held for manual review, not rejected |
| R6 | Refund is the price paid, not list price | List 100, paid 80 with a coupon | Refund 80 |
| R7 | Shipping is refunded only when the item was faulty | Faulty item, shipping 10 | Refund item price + 10 |
| R8 | A second request for the same item is not paid twice | Refund already paid; same request sent again | No second payment; reply "already refunded" |

## Always / never

- The total refunded for an order never exceeds what the customer paid for it.
- A request is never rejected only because the delivery record is missing.

## Open red cards

- Do opened cosmetics count as "used"? (owner to decide)
