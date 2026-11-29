# Rentory

Rentory is a multi-tenant equipment rental and reservation platform

Rental companies manage their inventory and view reservations through a company portal. Customers browse companies and equipment, check availability, create reservations and cancel eligible bookings through a customer portal.

## Project information

- Product: Rentory
- Done entirely by Micah P Carreau
- Technology: Python, FastAPI, PostgreSQL, Psycopg, HTML, CSS, JavaScript, Docker Compose
- Authentication: RS256 JWT and bcrypt password hashing
- API specification: OpenAPI 3.1.0 (`openapi.json`)
- Deployment: Local Docker Compose environment

## Features

- Customer registration and authentication
- Company registration and administrator authentication
- Company-specific inventory creation, renaming, activation and deactivation
- Public company listings and equipment availability calendars
- Customer reservation history and cancellation of eligible future reservations
- Company reservation dashboard
- Concurrency-safe reservations and idempotent booking requests
- Asynchronous reservation confirmations through a simulated external notification service
- Persistent database storage, ordered SQL migrations and automated tests

## Quick start — Docker (recommended)

### Prerequisites

- Git
- Docker Desktop with a working WSL 2 backend on Windows, or a compatible Docker Engine with Docker Compose
- Internet access for the initial clone and image build
- Visual Studio Code (optional)

Python and PostgreSQL do not need to be installed separately. The following commands use Windows PowerShell and must be run from the repository directory unless otherwise indicated.

### 1. Clone the repository

```powershell
git clone https://github.com/MPCarreau/Rentory.git
cd Rentory
```

### 2. Configure the environment

```powershell
Copy-Item .env.example .env
```

Open `.env` and replace the placeholders for:

- `POSTGRES_PASSWORD`
- `TEST_BOOKER_PASSWORD`
- `TEST_READER_PASSWORD`
- `TEST_BOOKER2_PASSWORD`

Use strong, unique passwords. Use alphanumeric characters for the database password to avoid connection URL encoding issues. Demo account passwords must satisfy the application's password requirements (at least eight characters and at most 72 UTF-8 bytes).

For Docker, the Compose configuration overrides `DATABASE_URL`, the API key paths and the worker's notification provider URL. The local database URL placeholder in `.env.example` does not need to be changed for Docker-only use.

Do not commit `.env` or private keys. Do not overwrite an existing environment file when updating an installation. Changing `POSTGRES_PASSWORD` after a database volume has been initialized does not automatically change the existing database user's password.

### 3. Build the application image and generate RSA keys

Ensure Docker is running:

```powershell
docker --version
docker compose version
docker info --format '{{.ServerVersion}}'
```

Build the image and generate keys using a temporary container:

```powershell
New-Item -ItemType Directory -Force keys
docker compose build api
docker run --rm --mount "type=bind,source=$((Get-Location).Path)\keys,target=/app/keys" rentory:local python generate_keys.py
Get-ChildItem .\keys
```

The `keys` directory should contain `private.pem` and `public.pem`. Generate keys only on initial setup; the script refuses to overwrite existing keys. The API mounts the keys directory read-only.

Verify that sensitive files are ignored:

```powershell
git check-ignore .env keys/private.pem keys/public.pem
```

### 4. Start Rentory

For local development with live code reloading:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml up --build -d
```

For local execution without live development mounts:

```powershell
docker compose up --build -d
```

Use the same Compose configuration consistently when recreating containers.

### 5. Verify startup

```powershell
docker compose ps -a
```

| Service  | Responsibility                          | Expected status  |
| -------- | --------------------------------------- | ---------------- |
| db       | PostgreSQL 17                           | Running, healthy |
| init     | Ordered migrations and demo records     | Exited (0)       |
| api      | FastAPI and frontend                    | Running          |
| provider | Simulated external notification service | Running          |
| worker   | Asynchronous notification processing    | Running          |

The initialization service is a one-time job per startup cycle, not a continuously running server.

### 6. Access the application

| Resource                     | URL                                |
| ---------------------------- | ---------------------------------- |
| Customer portal              | http://localhost:8000/demo         |
| Company portal               | http://localhost:8000/admin        |
| Swagger UI                   | http://localhost:8000/docs         |
| Published API contract       | http://localhost:8000/openapi.json |
| API liveness                 | http://localhost:8000/health/live  |
| API readiness                | http://localhost:8000/health/ready |
| Notification provider health | http://localhost:8001/health       |

The API and notification provider are published on loopback interfaces for local use. PostgreSQL is accessible through the internal Compose network, not a published host port.

## Demo accounts

The initialization script creates the following local test accounts using the passwords configured in `.env`.

| Account       | Email                | Password variable     | Permissions                 |
| ------------- | -------------------- | --------------------- | --------------------------- |
| Booker        | booker@rentory.test  | TEST_BOOKER_PASSWORD  | Read and write reservations |
| Reader        | reader@rentory.test  | TEST_READER_PASSWORD  | Read reservations           |
| Second booker | booker2@rentory.test | TEST_BOOKER2_PASSWORD | Read and write reservations |

The initialization script also creates default demo inventory. Register a company through `/admin` to obtain a company administrator account. Existing account passwords are not automatically replaced by editing `.env` and restarting.

## Using Rentory

1. Register a rental company through the company portal and log in.
2. Add equipment to the company's inventory.
3. Register or log in as a customer through the customer portal.
4. Select a company and item, inspect its availability and create a reservation.
5. View the reservation in the customer history and company dashboard.
6. Cancel an eligible future reservation if desired.

## Docker operations and live development

```powershell
# View service status and logs
docker compose ps -a
docker compose logs --tail=50 api
docker compose logs --tail=50 worker
docker compose logs --tail=50 provider

# Stop existing containers without removing them
docker compose stop

# Start the existing containers
docker compose start

# Remove containers while preserving named volumes
docker compose -f compose.yaml -f compose.dev.yaml down

# Recreate the development environment
docker compose -f compose.yaml -f compose.dev.yaml up -d
```

Docker Desktop can also start and stop existing containers. Use Compose to create the complete application rather than launching the `rentory:local` image as an isolated container.

The development override bind-mounts API source code, frontend files and the contract. Uvicorn automatically reloads API Python source changes. Refresh the browser for frontend changes. Restart the API when changing the cached contract, and restart the worker or provider after changes to their mounted source files. Changes to dependencies, migrations or other image contents require rebuilding the relevant images and recreating the affected containers.

### Persistence

The `postgres_data` named volume stores PostgreSQL data. The `notification_data` volume stores the provider's SQLite notification records. Both survive normal container removal and recreation.

**Warning:** `docker compose down -v` deletes the named volumes and their data. Do not use it unless intentionally resetting the environment.

### Offline operation

After the initial images have been built and downloaded, Rentory can be started without internet access:

```powershell
docker compose -f compose.yaml -f compose.dev.yaml up -d --no-build --pull never
```

Docker must already be running and the local configuration and keys must exist. The local portals and simulated provider do not require an external service. Swagger UI may depend on CDN-hosted assets and is not guaranteed to load in an uncached browser offline.

## Architecture

```mermaid
flowchart TD
    C[Customer portal] --> API[FastAPI interface]
    A[Company portal] --> API
    API --> AUTH[Authentication and authorization]
    API --> S[Service layer]
    S --> D[Domain rules]
    S --> R[Repository layer]
    AUTH --> R
    R --> DB[(PostgreSQL)]
    I[Initialization job] --> DB
    W[Background worker] --> R
    W --> N[Notification client]
    N -->|HTTP| P[Simulated notification provider]
    P --> SQ[(SQLite)]
```

The application uses a layered backend with a separately running worker and simulated external provider. Docker Compose coordinates the services; this is not a claim that every internal application layer is an independently deployed microservice.

| Component                    | Responsibility                                                        |
| ---------------------------- | --------------------------------------------------------------------- |
| `app/main.py`                | HTTP interface, request validation, responses and health endpoints    |
| `app/auth.py`                | JWT issuance, verification and permission checks                      |
| `app/domain.py`              | Business rules, rental intervals and domain validation                |
| `app/service.py`             | Business operations, authorization and transaction coordination       |
| `app/repository.py`          | PostgreSQL queries and data access                                    |
| `app/database.py`            | Database connections                                                  |
| `app/worker.py`              | Outbox processing, retry scheduling and failure handling              |
| `app/notification_client.py` | HTTP communication with the notification provider                     |
| `notification_provider.py`   | Separate simulated notification service with persistent deduplication |
| `app/logging_config.py`      | Structured application logging                                        |
| `frontend/`                  | Customer and company interfaces                                       |
| `sql/`                       | Ordered database migrations                                           |
| `init_db.py`                 | Database initialization and demo records                              |
| `generate_keys.py`           | RSA key generation                                                    |
| `tests/`                     | Automated tests                                                       |
| `openapi.json`               | Authoritative API contract                                            |

## Contract-first development

The version-controlled `openapi.json` defines operations, request and response schemas, authentication and documented errors. The running API serves this published contract at `/openapi.json`.

The initial specification was generated from the early FastAPI implementation, then reviewed, corrected and established as the authoritative contract. Subsequent changes follow a contract-first workflow: define and validate the contract, implement the layers, test conformance and commit the related changes together.

An example of a backward-compatible contract change is the optional reservation `notes` field. Existing clients can continue creating reservations without providing notes.

### API operations

| Method | Path                            | Purpose                                       |
| ------ | ------------------------------- | --------------------------------------------- |
| GET    | `/health`                       | Database health check                         |
| GET    | `/health/live`                  | Application liveness                          |
| GET    | `/health/ready`                 | Database readiness                            |
| POST   | `/auth/login`                   | Obtain an access token                        |
| POST   | `/auth/register`                | Register a customer                           |
| POST   | `/companies`                    | Register a company and administrator          |
| GET    | `/companies`                    | List companies                                |
| GET    | `/companies/me/items`           | List the administrator's inventory            |
| GET    | `/companies/me/reservations`    | List the administrator's company reservations |
| GET    | `/companies/{company_id}/items` | List active company inventory                 |
| GET    | `/items`                        | List active inventory                         |
| GET    | `/items/{item_id}/availability` | Retrieve reserved periods                     |
| POST   | `/items`                        | Create company inventory                      |
| PATCH  | `/items/{item_id}`              | Update company inventory                      |
| POST   | `/reservations`                 | Create an idempotent reservation              |
| GET    | `/reservations/me`              | List the customer's reservations              |
| DELETE | `/reservations/{id}`            | Cancel an eligible reservation                |

Consult `openapi.json` for exact path parameter names, request schemas and operation-specific responses.

### Error model

| HTTP status | Meaning                                                                               |
| ----------- | ------------------------------------------------------------------------------------- |
| 200         | Successful request                                                                    |
| 201         | Resource created                                                                      |
| 400         | Invalid business request, where applicable                                            |
| 401         | Missing or invalid authentication                                                     |
| 403         | Insufficient authorization                                                            |
| 404         | Resource not found or inaccessible                                                    |
| 409         | Business conflict, including overlapping reservations or conflicting idempotency keys |
| 422         | Invalid request data                                                                  |
| 503         | Service not ready                                                                     |

## Authentication, authorization and tenant isolation

Passwords are hashed using bcrypt. Login issues a signed RS256 JWT with a default lifetime of 15 minutes. Protected operations validate the signature, issuer, audience, expiry and required permissions. Token permissions are checked against current database permissions.

Customer permissions include `reservations:read` and `reservations:write`. Company administrator permissions include `inventory:read`, `inventory:write` and `company:reservations:read`.

Service-level authorization and scoped database queries prevent customers from accessing other customers' reservations and company administrators from modifying other companies' inventory or viewing their reservations. Public availability responses do not expose customer identities.

## Reservation rules and concurrency

Rental intervals follow `[start_date, end_date)`: the start is included and the end is excluded. Adjacent reservations are permitted. Each inventory record represents one rentable unit.

The contended resource is the rental item. PostgreSQL pessimistic row-level locking (`SELECT ... FOR UPDATE`) serializes competing booking transactions for that item. The transaction checks availability after acquiring the lock and creates the reservation only if no confirmed reservation overlaps. A competing overlapping request receives HTTP 409.

Cancellation is restricted to eligible future reservations belonging to the authenticated customer.

## Idempotency

Reservation creation requires an `Idempotency-Key` header. Keys are scoped to the authenticated user and associated with a hash of the request data.

- Repeating the same key and equivalent request returns the stored successful response.
- Reusing a key with different request data produces a conflict.
- The retention window is 24 hours.
- Reservation creation, outbox insertion and successful idempotency response storage occur in the same database transaction.

This protects against duplicate bookings caused by retries or lost responses.

## Foreign-service integration and failure handling

Rentory uses a transactional outbox to separate reservation creation from notification delivery. The reservation and its notification event are committed together in PostgreSQL. A background worker claims events and calls the separate notification provider over HTTP.

The worker uses a stable notification idempotency key, a request timeout, exponential backoff and a processing lease. The provider stores accepted notification keys in SQLite to prevent duplicate acceptance when a response is lost.

Default settings include a three-second HTTP timeout, five maximum attempts, a two-second initial retry delay and a 30-second processing lease.

Outbox states are `pending`, `processing`, `completed` and `needs_attention`. Exhausted or permanent failures require human investigation. A notification failure does not cancel a successfully committed reservation.

The operator can inspect failed events, verify provider acceptance and contact the customer manually when appropriate:

```powershell
docker compose exec api python check_failed_notifications.py
```

Inspect recent outbox events:

```powershell
docker compose exec db psql -U postgres -d rentory_db -c "SELECT id, status, attempts, last_error FROM outbox_events ORDER BY id DESC LIMIT 5;"
```

The provider supports simulated unavailability and lost replies through `NOTIFICATION_FAILURE_MODE` (`none`, `unavailable`, `lost_reply`). Restore `none` after failure demonstrations and recreate the provider to apply environment changes.

The provider simulates notification acceptance; it does not send real email.

## Database migrations

The initialization job executes the SQL migrations in filename order before the API and worker start.

| Migration | Purpose                                        |
| --------- | ---------------------------------------------- |
| 001       | Initial users, inventory and reservations      |
| 002       | Reservation idempotency records                |
| 003       | Transactional notification outbox              |
| 004       | Optional reservation notes                     |
| 005       | Companies, roles and tenant-specific inventory |

The current initializer reapplies idempotent migrations on startup and preserves existing records. It does not implement a separate migration-history tracking system.

## Observability and stability

- `/health/live` reports application liveness.
- `/health/ready` checks database connectivity and reports HTTP 503 when the database is unavailable.
- Structured application logs include correlation IDs; API responses include `X-Correlation-ID` for normally handled requests.
- Notification timeouts, bounded retries and processing leases limit the effects of foreign-service failures.
- Application debug mode is disabled.

## Automated testing

The full suite passed on both desktop and laptop Docker environments: **87 tests passed**.

Use a local test environment. Tests can create or modify database records; do not run them against production data.

Keep the API, database and provider running. Stop the background worker to avoid interference with tests that explicitly control outbox processing:

```powershell
docker compose stop worker
docker compose exec api python -m pip install -r requirements-dev.txt
docker compose exec api python -m pytest tests/ -v -c /dev/null
docker compose start worker
```

Restart the worker even if the test run fails. Test dependencies installed this way are temporary and must be reinstalled after the API container is recreated.

| Test category               |  Tests |
| --------------------------- | -----: |
| Contract conformance        |      9 |
| Authentication              |      1 |
| Concurrency                 |     10 |
| Idempotency                 |      9 |
| Service authorization       |      5 |
| User isolation              |      3 |
| Outbox                      |      4 |
| Foreign-service integration |      6 |
| Reservation notes           |      8 |
| Multi-tenancy               |     31 |
| Availability                |     10 |
| **Total**                   | **87** |

Run individual test groups:

```powershell
docker compose exec api python -m pytest tests/conformance_test.py -v -c /dev/null
docker compose exec api python -m pytest tests/test_concurrency.py -v -s -c /dev/null
```

The concurrency test submits ten competing reservation requests for the same item and overlapping dates. The expected outcome is one HTTP 201 response and nine HTTP 409 responses.

The conformance tests verify documented response statuses and schemas against the published contract. For standalone OpenAPI specification validation, install `openapi-spec-validator` as an additional development tool and run:

```powershell
docker compose exec api python -m pip install openapi-spec-validator
docker compose exec api python -c "import json; from openapi_spec_validator import validate; validate(json.load(open('openapi.json', encoding='utf-8'))); print('OpenAPI validation passed')"
```

## Alternative setup — native Windows development

Docker is recommended. For native development, install Python 3.14 and PostgreSQL, create an empty `rentory_db` database, configure `DATABASE_URL` and the demo account passwords in `.env`, and ensure the notification provider URL points to `http://127.0.0.1:8001`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python generate_keys.py
python init_db.py
```

Run the following commands in three separate terminals with the virtual environment activated:

```powershell
python -m uvicorn app.main:app --reload --port 8000
```

```powershell
python -m uvicorn notification_provider:app --port 8001
```

```powershell
python -m app.worker
```

For native testing, stop the worker, install `requirements-dev.txt`, and run `python -m pytest tests/ -v -c NUL`. Restart the worker afterward. Avoid running the native and Docker services simultaneously on the same ports.

## Known limitations and deployment scope

- Each inventory record represents one unit; quantity-based inventory is not implemented.
- Customers can cancel eligible future reservations; company-initiated cancellation is not implemented.
- Notification delivery is simulated, and cancellation notifications are not implemented.
- Payments and subscription billing are outside the current scope.
