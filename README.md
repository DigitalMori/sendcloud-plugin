# Sendcloud

Buy carrier labels for orders from ZenShop and keep tracking and delivery status in sync. The core is untouched.

## Setup
1. In Sendcloud create an API integration; paste its public and secret key in the plugin settings (stored encrypted).
2. Enter the numeric ID of the shipping method (carrier + service) labels are bought with, and optionally the sender address ID.
3. In Sendcloud, point the integration webhook to `https://<your-store>/api/v1/plugins/sendcloud/webhook`. Webhooks are verified with the secret key (`Sendcloud-Signature`).

## API (permission `orders:manage`, under `/api/v1/plugins/sendcloud`)
- `POST /orders/{id}/parcel` buys the label (idempotent) and moves the order to *shipped*.
- `GET /orders/{id}/parcel` carrier, tracking number and URL, status.
- `GET /orders/{id}/label` the label PDF. `DELETE /orders/{id}/parcel` cancels the parcel.
- A *Delivered* update from Sendcloud completes a shipped order.

## Limits
The "order shipped" email and the order detail show the carrier and tracking code of the parcel (the plugin answers the core's `get_shipment_tracking` hook). The order detail has a Shipping label panel (create, download, cancel).

## Tests
`pytest app/plugins/sendcloud/tests`

## Pickup points

The plugin answers the core's `get_pickup_points` hook with Sendcloud service points near the customer's postal code, so the checkout can offer a pickup point chooser (lockers, parcel shops). When the customer picked one, the label is bought with `to_service_point`. The shipping method id you configured must be a service-point method of its carrier, otherwise Sendcloud refuses the label.

## Checkout rates

Turn on **Use Sendcloud rates at checkout** and the courier fee is the Sendcloud price of the configured shipping method to the customer's country, instead of the store's weight tiers. The free-shipping threshold and store pickup still apply first, and the tiers remain the fallback when Sendcloud does not serve the country or the parcel weight, or cannot be reached. Prices are read from the method's `countries` list (cached for 10 minutes) and must be in the store currency. The fee is computed on the server by the checkout quote, so what the customer sees is what the payment plugin charges.
