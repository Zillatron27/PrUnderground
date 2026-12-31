# PrUnderground Changelog

## 1.3.0 — Contracts & Public API (2026-12-31)

### Features

- **Contract button** on every listing (browse and profile). Enter a quantity, check the price and days, and copy a contract that Refined PrUn's import on the CONTD template form can read. It works in a browser and inside APEX through `XIT WEB`. Needs Refined PrUn 26.11.12 or later with its full feature set turned on.
- **Public listings API** at `/api/v1/listings`: read-only, no key needed, usable from browser-based tools. See `docs/api.md`. The shared filters come from FOREVEREALIZE's pull request.

### Changes

- Prices show their decimals: 149.99 is no longer shown as 150. This applies to listings, bundles, the Discord text and the copy buttons.
- Notes take less room in the listings tables on wide screens; the full note is in the tooltip.

## 1.2.1 — Narrow Table Fit (2026-12-07)

### Fixes

- Browse, profile and bundle tables no longer run off the side of narrow screens when names are long. Long seller names, bundle names and typed locations give way with an ellipsis; the full text is in the tooltip and is what the copy button copies. Buttons, badges, quantities and prices are never cut.
- Bundle names in the wide tables wrap to at most two lines.
- Dashboard tables fit from 376px wide upwards, with tighter spacing.
- An expired listing or bundle shows only the Expired badge.
- The bundle dialog wraps a long seller name.
- Long names in the profile header stay inside the page on narrow screens.

### Known issues

- Below 376px wide the dashboard tables can still cut off the Delete button.

## 1.2.0 — Themes, Accessibility & Stock Accuracy (2026-12-06)

### Features

- **UI themes** — choose PrUn (default), DryDock, CRT, Vivid or Colorblind on the account page. The choice is saved to your account and applied before the page paints.
- **Hubur exchange** added, and CX labels corrected (thanks to FOREVEREALIZE).
- **Status shapes** — stock status is shown by shape as well as colour: circle (in stock), triangle (low), cross (out), diamond (made to order), hollow square (unlimited).
- **Accessibility**
  - Text, badges, buttons and form fields meet WCAG AA contrast in every theme.
  - Everything can be reached and used from the keyboard, with a visible focus ring and a skip-to-content link.
  - Screen readers are told about statuses, errors, confirmations and copies.
  - Animations stop when the browser asks for reduced motion.
  - Small controls have larger click and tap areas.
- **Larger table text in narrow layouts** — 11px on the browse, profile and dashboard bundle tables.
- **Material tiles are all the same width**, whatever the ticker length.

### Fixes

- Stock status follows one rule on every page: a listing linked to FIO storage uses the FIO figure, otherwise the quantity you typed.
- Each FIO stock figure shows its own age, and a warning when it is stale.
- FIO stock counts only items in inventory storage.
- A linked storage stays selected when FIO cannot be reached; relinking clears the old figure.
- The dashboard no longer shows an invented FIO stock figure.
- CX-relative listings sort by their calculated price.
- Duplicate tickers in a bundle are merged into one row.
- Listing and bundle forms apply the same checks as import.
- Embed mode (`?embed=1`) is kept across redirects, form posts and link clicks.
- Dashboard tables no longer cut off the Edit and Delete buttons between 451 and 540px wide.
- 999,999 shows as 1.0m, not 1000.0k, in narrow layouts.
- Usage stats are counted per UTC day.
- The materials and planets sync retries if FIO was down at start-up.

### Security

- Security updates.

### Maintenance

- htmx is served by the app instead of a CDN.
- The generated API docs pages (`/docs`, `/redoc`) are no longer published.
- `/health` checks the database and reports the version.
- Unused code, styles and models removed; type annotations completed.

### Migration

```bash
python scripts/add_stock_synced_at.py
python scripts/add_ui_theme.py
```

---

## 1.1.3 — Security Updates (2026-12-05)

### Security

- Security updates.

### Changes

- Everyone needs to log in again after this update.
- Logging out now signs you out on every device, including inside APEX.
- Import now lists any records it could not read. A Replace import is cancelled, with nothing changed, if the file contains a record it cannot read.
- Browse and About pages now respect embed mode (`?embed=1`).

### Maintenance

- Dependencies pinned to exact versions.
- First automated test suite.

### Migration

```bash
python scripts/add_session_version.py
```

---

## 1.1.2 — Seller Identity & Sort Improvements (2026-02-08)

### Features

- **Seller identity** — new `User.md_name` and `User.discord_username` columns. Seller column on browse page shows MD name when set, falls back to FIO username. Discord username shown on public profile only.
- **Default sort improvements** — browse page default sort now shows available items first (in stock/low stock above out of stock), most recently updated as tiebreaker within availability groups. Stock status column is now sortable.
- **Copy-to-clipboard buttons** — copy buttons on listing fields (material, price, location, seller name) for easier contract creation in APEX.

### Fixes

- Copy buttons hidden on listing tables at 450px and below to prevent layout overflow (hotfix).

### Security

- **Auth bypass fix** — fixed `/auth/check-user` endpoint that allowed session creation without credential proof.
- **CSRF on all POST endpoints** — added `verify_csrf` to import and admin endpoints.

### Migration

```bash
python scripts/add_contact_columns.py
```

---

## 1.1.1 — Theme Persistence & Embed Protocol (2026-02-07)

### Features

- **Theme persistence** — theme preferences (color palette, tile style) now saved to database. Previously only stored client-side.
- **Embed protocol** — postMessage protocol for embed mode (`?embed=1`): `pru:ready` on load, `pru:navigate` on link clicks. Enables rPrUn host to react to PrUnderground navigation.

### Fixes

- Discord `{date}` variable now uses current time instead of last FIO sync timestamp.

### Migration

```bash
python scripts/add_theme_columns.py
```

---

## 1.1.0 — Theme Customization & Bundle Status (2026-02-05)

### Features

- **Theme customization** — 4 color palettes (Refined PrUn, PrUn Default, High Contrast, Monochrome), 2 tile styles (Filled, Lite). Live preview in Account Settings.
- **Bundle status column** — STATUS column on dashboard, browse, and profile bundle tables. Responsive badges: IN STOCK (green), LOW (orange), OUT (red), MTO (purple), ∞ (cyan). Three-tier responsive rendering (badge → dot → colored qty).
- **Browse page improvements** — collapsible filter section, active filters as removable pills, unified filter UI between listings and bundles.

### Fixes

- Fixed 450-540px breakpoint gap for qty/status handoff.
- Fixed wide-medium tier (724-986px) table overflow.
- Fixed button spacing in action columns.

---

## 1.0.5 — Low Stock, Discord Templates, CX Prices, Admin (2026-01-29)

### Features

- **Low stock threshold** — user-defined threshold per listing (default: 10) and bundle (optional).
- **Discord templates** — user-customizable Discord copy format with variables (`{company_code}`, `{username}`, `{date}`, `{material}`, `{quantity}`, `{price}`, `{location}`, `{profile_url}`).
- **CX price display** *(suggested by @kaij)* — background sync every 30 minutes via APScheduler. Shows calculated prices for CX-relative listings (e.g., "CX.NC1-5%").
- **Admin dashboard** — usage telemetry + admin stats at `/admin/stats` (requires `ADMIN_USERNAMES` env var).

### Fixes

- Fixed stock quantity text colors on browse/profile pages.

### Dependencies

- Added `apscheduler>=3.10.0`

### Migration

```bash
python scripts/add_low_stock_threshold.py
python scripts/add_discord_template.py
python scripts/add_exchange_table.py
python scripts/add_usage_stats.py
```

---

## 1.0.4 — Bundle Stock Modes (2026-01-27)

### Features

- **Bundle stock modes** — MANUAL (existing), UNLIMITED (∞ symbol), MADE_TO_ORDER (badge + optional ready qty), FIO_SYNC (computed from FIO storage with live inventory preview).
- Form buttons restructured: Submit/Cancel side-by-side, Delete on separate row.
- Added missing Delete button to listing edit form.

### Migration

```bash
python scripts/migrate_bundle_stock_mode.py
```

---

## 1.0.3 — Security & Mobile UI (2026-01-25)

### Security

- FIO API keys encrypted at rest (Fernet).
- Removed legacy unsigned cookie bypass.
- Fixed innerHTML XSS vulnerability.
- Tightened CSP frame-ancestors.

### Features

- **Four-tier responsive CSS** (≤540px, 541-723px, 724-986px, >986px).
- **Cross-origin authentication** for APEX iframe embedding.
- Hamburger menu for narrow viewports.
- Debug URL params: `?embed=1`, `?narrow=1`, `?chrome=0`.

### Hotfixes

- X-Forwarded-Proto detection for Cloudflare Tunnel HTTPS detection.
- Container max-width enforcement at desktop breakpoint.
- ProxyHeadersMiddleware for X-Forwarded-Proto behind Cloudflare.
- Automatic cache-busting via file mtime query strings.

---

## 1.0.2 — Bundles, CX Absolute Offset, Multi-Column Sort (2026-01-26)

### Features

- **CX absolute offset** *(suggested by @Appletree23)* — CX offset can be a fixed amount (e.g. `CX.NC1-50`) as well as a percentage (`CX.NC1-10%`). Toggle between Percentage and Absolute when creating or editing a listing.
- **Bundles** *(suggested by @survivorbob)* — sell multiple materials together at one price. Browsed separately from individual listings; shown on the dashboard and public profile. Full JSON export/import support.
- **Multi-column sorting** *(suggested by @jcheung)* — click column headers on the browse table to build multi-level sorts. Sort chips show the current state; sort order is preserved in the URL.

### Improvements

- Materials and planets cached locally from FIO.
- Location autocomplete on the listing form; materials dropdown shows ticker + name.
- CX Relative tooltip explains Ask-price pricing.
- Zebra striping on all tables.
- Clearer form labels: "Inventory" and "Pickup Location".

---

## 1.0.1 — JSON Import/Export & FIO Sync (2026-01-25)

### Features

- **JSON import/export** — export listings as JSON for backup and import them again. Versioned schema.
- **FIO sync architecture** — FIO data synced to the local database in the background. Staleness indicator when data is more than 24h old; FIO API failures handled without losing existing data.

### Improvements

- Discord export groups listings by location.
- Stock status badges on the browse page.
- Added favicon.

### Fixes

- `available_quantity` no longer cleared when a storage is not found (stale data preserved).

---

## 1.0.0 — Launch (2026-01-24)

### Security

- Signed session cookies (30-day expiry).
- Rate limiting (auth: 10/min, FIO refresh: 5/min).
- CSRF protection on all forms.
- Audit logging (login, logout, listing CRUD, FIO refresh).

### Features

- **Stock status indicators** — colour-coded quantities on the dashboard, LOW STOCK and OUT OF STOCK badges. Public profile shows status without revealing inventory numbers.
- **FIO caching** — 10-minute TTL cache for FIO API data, with a manual "Refresh FIO Data" button.
- **APEX-inspired UI** — dark industrial theme, HTMX loading states.
- **Mobile responsive layout** for 768px and below.
- About page; version shown in footer.

### Improvements

- Two-step login flow and account settings page.
- Optional expiry dates for Special listings.
- Material autocomplete on the browse page.
- Notes column with truncation and hover tooltip.

---

## 0.x — Pre-release (2026-01-23)

- FIO authentication, listings CRUD, public profiles, browse with filters.
- Live inventory from FIO `/storage`, with storage selection and reserve quantity.
- CX stations grouped first in location dropdowns.
- Company code and name fetched on login.
