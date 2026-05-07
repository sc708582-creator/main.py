# ServeNova

ServeNova is a production-minded restaurant management SaaS starter that runs with the Python standard library. It includes a SQLite-backed backend API, seeded restaurant data, and a static web console for core restaurant operations.

## Features

- Company and multi-branch architecture with branch-scoped operations
- Role-aware sessions for owner, captain, cashier, and kitchen staff
- Restaurant dashboard with branch-scoped revenue, open-order, reservation, and low-stock metrics
- Table management with live statuses
- Branch-aware menu catalog with categories, availability, and pricing
- Branch-aware order creation, status updates, KOT states, holds, cancellations, and line-item modifications
- Table transfer, merge, and split workflows that preserve order integrity
- Split bills, discounts, cash/UPI/card payment modes, and GST-ready CGST/SGST tax breakdowns
- Recipe-based inventory checks that block unavailable items and deduct stock when orders are paid
- Procurement engine with vendors, purchase orders, receiving, stock replenishment, and moving ingredient costs
- Recipe costing and owner profitability reporting
- Customer CRM with loyalty points, visit counts, and spend tracking
- Deep reporting for daily/monthly/yearly sales, peak hours, item profitability, staff productivity, tax summaries, and branch comparisons
- Admin settings for company and branch configuration, menu pricing, category management, and branch profile controls
- Reservation list and inventory visibility
- Dependency-free local development runtime

## Quick start

```bash
python -m servenova --host 127.0.0.1 --port 8000
```

Then open <http://127.0.0.1:8000>. The web console can switch seeded roles and, for owners, active branches.

The app stores data in `servenova.sqlite3` by default. Override it with:

```bash
SERVENOVA_DB=/path/to/database.sqlite3 python -m servenova
```

## API overview

- `POST /api/auth/login` with `{ "role": "owner" | "captain" | "cashier" | "kitchen_staff" }`
- `GET /api/auth/me`
- `GET /api/health`
- `GET /api/readiness`
- `GET /api/companies`
- `GET /api/branches`
- `PATCH /api/branches/{id}`
- `GET /api/dashboard?branch_id=1`
- `GET /api/tables`
- `PATCH /api/tables/{id}`
- `GET /api/menu`
- `POST /api/menu`
- `PATCH /api/menu/{id}`
- `GET /api/menu/categories`
- `POST /api/orders`
- `GET /api/orders`
- `GET /api/orders/{id}`
- `PATCH /api/orders/{id}`
- `GET /api/orders/{id}/invoice`
- `PATCH /api/orders/{id}/kot`
- `POST /api/orders/{id}/hold`
- `POST /api/orders/{id}/resume`
- `POST /api/orders/{id}/cancel`
- `PATCH /api/orders/{id}/items`
- `POST /api/orders/{id}/discount`
- `POST /api/orders/{id}/split-bill`
- `POST /api/tables/{id}/transfer`
- `POST /api/tables/{id}/merge`
- `POST /api/tables/{id}/split`
- `GET /api/reservations`
- `POST /api/reservations`
- `PATCH /api/reservations/{id}`
- `GET /api/inventory`
- `GET /api/vendors`
- `GET /api/purchase-orders`
- `POST /api/purchase-orders`
- `POST /api/purchase-orders/{id}/receive`
- `GET /api/customers`
- `POST /api/customers`
- `GET /api/customers/insights`
- `GET /api/reports/owner`
- `GET /api/reports/sales?period=daily|monthly|yearly`
- `GET /api/reports/peak-hours`
- `GET /api/reports/items`
- `GET /api/reports/staff`
- `GET /api/reports/tax`
- `GET /api/reports/payments`
- `GET /api/reports/branches`
- `GET /api/reports/recipes`
- `GET /api/settings`
- `POST /api/settings`
- `GET /api/audit`


## API consistency notes

List endpoints continue to return arrays by default for backwards compatibility. Mobile/API clients can request pagination with `page` and `per_page`; paginated responses use:

```json
{ "data": [], "pagination": { "page": 1, "per_page": 50, "total": 0, "has_next": false } }
```

Useful filters include `branch_id` on branch-aware resources, `status` and `search` on orders, `category` and `search` on menu, `status` on reservations, and `search` on customers.

## Development checks

```bash
python -m compileall servenova tests
python -m unittest discover -s tests
```

## Seeded development roles

The dependency-free local runtime seeds bearer tokens for role testing:

- Owner: `dev-owner-token`
- Captain: `dev-captain-token`
- Cashier: `dev-cashier-token`
- Kitchen staff: `dev-kitchen-token`

Existing unauthenticated API calls still run as a legacy owner session so previous integrations remain runnable while newer clients can send `Authorization: Bearer <token>`.

## Production deployment notes

ServeNova remains dependency-free, so deployment can be as simple as running the Python module behind a reverse proxy or process manager. Runtime configuration is environment-driven:

- `SERVENOVA_HOST` — bind host, default `127.0.0.1`
- `SERVENOVA_PORT` — bind port, default `8000`
- `SERVENOVA_DB` — SQLite database path, default `servenova.sqlite3`
- `SERVENOVA_MAX_REQUEST_BYTES` — JSON body size guard, default `1000000`
- `SERVENOVA_CORS_ORIGIN` — optional CORS origin for API clients
- `SERVENOVA_DEBUG_ERRORS` — set to `true` to print tracebacks during development

Initialize persistent storage before first deployment if desired:

```bash
SERVENOVA_DB=/data/servenova.sqlite3 python -m servenova --init-only
```

Example container/process-manager command:

```bash
SERVENOVA_HOST=0.0.0.0 SERVENOVA_PORT=8000 SERVENOVA_DB=/data/servenova.sqlite3 python -m servenova
```

The first run creates and seeds the SQLite database automatically. For production, mount the database path on persistent storage and run the process behind HTTPS termination.

## Final closeout coverage

The test suite includes realistic end-to-end closeout flows for table order creation, KOT progression, payment, inventory deduction, loyalty accrual, invoice generation, payment reconciliation, cancellation cleanup, `--init-only` database bootstrapping, and CORS preflight handling.
