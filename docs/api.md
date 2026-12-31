# PrUnderground API

Public listings as JSON. Read-only, no key or account needed, CORS is open.

```
GET https://prunderground.app/api/v1/listings
```

OpenAPI spec: `/api/v1/openapi.json`

## Filters

| Parameter | Meaning | Example |
|---|---|---|
| `material` | A ticker, or several separated by commas | `?material=RAT,DW` |
| `location` | Part of a location name | `?location=antares` |

Without filters you get every active listing. Listings in stock come first, then the most recently updated.

## Response

```json
{
  "count": 1,
  "generated_at": "2026-12-31T05:04:00Z",
  "cx_prices_synced_at": "2026-12-31T04:45:10Z",
  "listings": [
    {
      "id": "9adee8232776c63c",
      "material": "DW",
      "quantity": {"amount": 4200, "source": "fio", "synced_at": "2026-12-31T03:12:44Z"},
      "stock_status": "in_stock",
      "price": {
        "type": "cx_relative",
        "amount": 86.36,
        "currency": "NCC",
        "exchange": "NC1",
        "offset": -12.5,
        "offset_type": "percent"
      },
      "location": {"name": "Moria Station", "natural_id": "MOR"},
      "seller": {
        "username": "Example",
        "company_code": "EXMP",
        "company_name": "Example Corp",
        "managing_director": null
      },
      "notes": null,
      "created_at": "2026-12-01T10:00:00Z",
      "updated_at": "2026-12-30T22:15:03Z",
      "expires_at": null
    }
  ]
}
```

- **`id`** stays with the listing and is never given to another one. It changes if the seller deletes the listing and makes a new one.
- **`quantity`**: `source` is `fio` when the amount was read from the seller's in-game storage (`synced_at` says when) and `manual` when they typed it in. `amount` is null when it is not known.
- **`stock_status`** is `in_stock`, `low`, `out` or `unknown`. The seller sets what counts as low.
- **`price.type`** is `fixed`, `cx_relative` or `contact`.
  - `amount` is the price per unit. For `cx_relative` it is calculated from the exchange's ask price at `cx_prices_synced_at`. It is null when there is no price to give: always for `contact`, and for `cx_relative` when the seller named no exchange or nothing is on sale there.
  - `currency` is known only for `cx_relative` prices with an exchange. Sellers do not state one for fixed prices.
- **`location`** is null when the seller gave none. `natural_id` is the planet or station ID, and is null when the name is free text.
- **Times** are UTC.

## Limits

- 60 requests a minute per IP, then you get a 429.
- Responses are cached for 60 seconds, so there's no point polling faster.

## Stability

v1 will only ever gain fields. Breaking changes would go in a v2, so ignore any fields you don't recognise.

This is a one-person hobby project. No uptime guarantee.

Missing something? [Open an issue](https://github.com/Zillatron27/PrUnderground/issues).
