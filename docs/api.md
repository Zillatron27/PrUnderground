# PrUnderground API

Read-only access to the public listings, as JSON. No key or account is needed, and it can be called from a web page or browser extension on any site.

```
GET https://prunderground.app/api/v1/listings
```

The machine-readable description is at `/api/v1/openapi.json`.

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

- 60 requests a minute per IP address; beyond that you get a 429.
- Answers may be cached for 60 seconds. Stock and prices change less often than that, so there is nothing to gain from polling faster.

## What you can rely on

Within v1, fields may be added but not removed, renamed or given a new meaning. Anything else would be a v2 at a new address. Ignore fields you do not recognise.

This is a hobby project, run as well as one person can run it. There is no uptime guarantee.

Building something with it, or missing a field? [Open an issue](https://github.com/Zillatron27/PrUnderground/issues).
