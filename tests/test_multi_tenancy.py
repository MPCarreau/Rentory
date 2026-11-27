"""Integration tests for Rentory's multi-tenant architecture.

Coverage:
- Customer and company registration
- Atomic company registration
- Inventory management
- Role-based authorization
- Tenant isolation
- Reservation cancellation
- Equipment availability
- OpenAPI contract conformance
"""

import uuid
from datetime import date, timedelta

import pytest
import requests

from app.database import connect

from conformance_test import (
    BASE,
    login,
    validate_request,
    validate_response,
    reservation_headers
)


# --------------------------------------------------
# HTTP request helper
# --------------------------------------------------

def api_request(
    method,
    path,
    expected_status,
    headers=None,
    body=None,
    contract_path=None,
    check_request=True
):
    """Send an HTTP request and validate its response."""

    schema_path = contract_path or path

    # Validate outgoing requests against the API contract.
    if body is not None and check_request:
        validate_request(
            schema_path,
            method,
            body
        )

    response = requests.request(
        method,
        f"{BASE}{path}",
        headers=headers,
        json=body,
        timeout=10
    )

    # Verify the expected HTTP status.
    assert response.status_code == expected_status, (
        f"{method} {path}: expected {expected_status}, "
        f"received {response.status_code}: {response.text}"
    )

    # Verify the response against the OpenAPI contract.
    validate_response(
        schema_path,
        method,
        response
    )

    return response.json()


# --------------------------------------------------
# Test data helpers
# --------------------------------------------------

def register_customer(email, password):
    """Create a customer and retrieve authentication headers."""

    account = api_request(
        "POST",
        "/auth/register",
        201,
        body={
            "email": email,
            "password": password
        }
    )

    assert account["role"] == "customer"
    assert account["company_id"] is None

    return {
        "account": account,
        "headers": login(email, password)
    }


def register_company(name, email, password):
    """Create a company and authenticate its administrator."""

    result = api_request(
        "POST",
        "/companies",
        201,
        body={
            "name": name,
            "email": email,
            "password": password
        }
    )

    company = result["company"]
    administrator = result["administrator"]

    assert administrator["role"] == "company_admin"
    assert administrator["company_id"] == company["id"]

    return {
        "company": company,
        "administrator": administrator,
        "headers": login(email, password)
    }


def create_item(headers, name):
    """Create an inventory item."""

    return api_request(
        "POST",
        "/items",
        201,
        headers=headers,
        body={"name": name}
    )


def reservation_body(item_id, days_from_today=30):
    """Generate a rental period for an inventory item."""

    start = date.today() + timedelta(
        days=days_from_today
    )

    end = start + timedelta(days=2)

    return {
        "item_id": item_id,
        "start_date": start.isoformat(),
        "end_date": end.isoformat()
    }


def create_reservation(headers, body, expected_status=201):
    """Create a reservation using a fresh idempotency key."""

    return api_request(
        "POST",
        "/reservations",
        expected_status,
        headers=reservation_headers(headers),
        body=body
    )


def cancel_reservation(headers, reservation_id, expected_status=200):
    """Cancel a reservation and validate the response."""

    return api_request(
        "DELETE",
        f"/reservations/{reservation_id}",
        expected_status,
        headers=headers,
        contract_path="/reservations/{reservation_id}"
    )


# --------------------------------------------------
# Test fixture and database cleanup
# --------------------------------------------------

@pytest.fixture
def tenants():
    """Create isolated companies and customers for each test."""

    # Generate unique identifiers so repeated test runs
    # cannot conflict with existing accounts.
    run_id = uuid.uuid4().hex

    password = "RentoryIntegrationTest123!"

    company_a_email = f"admin-a-{run_id}@rentory.test"
    company_b_email = f"admin-b-{run_id}@rentory.test"

    customer_a_email = f"customer-a-{run_id}@rentory.test"
    customer_b_email = f"customer-b-{run_id}@rentory.test"

    company_a_name = f"Test Company A {run_id}"
    company_b_name = f"Test Company B {run_id}"

    rollback_company_name = f"Rollback Company {run_id}"

    emails = [
        company_a_email,
        company_b_email,
        customer_a_email,
        customer_b_email
    ]

    company_names = [
        company_a_name,
        company_b_name,
        rollback_company_name
    ]

    try:

        # Create two independent rental companies.
        company_a = register_company(
            company_a_name,
            company_a_email,
            password
        )

        company_b = register_company(
            company_b_name,
            company_b_email,
            password
        )

        # Create two independent customer accounts.
        customer_a = register_customer(
            customer_a_email,
            password
        )

        customer_b = register_customer(
            customer_b_email,
            password
        )

        # Create separate inventory for each company.
        item_a = create_item(
            company_a["headers"],
            "Test Camera A"
        )

        item_b = create_item(
            company_b["headers"],
            "Test Camera B"
        )

        yield {
            "company_a": company_a,
            "company_b": company_b,
            "customer_a": customer_a,
            "customer_b": customer_b,
            "item_a": item_a,
            "item_b": item_b,
            "password": password,
            "customer_a_email": customer_a_email,
            "rollback_company_name": rollback_company_name
        }

    finally:

        # Remove only records created by this test.
        # Delete dependent records before their parent records.
        with connect() as conn:

            conn.execute(
                """
                DELETE FROM outbox_events
                WHERE reservation_id IN (
                    SELECT id
                    FROM reservations
                    WHERE user_id IN (
                        SELECT id
                        FROM users
                        WHERE email = ANY(%s)
                    )
                    OR item_id IN (
                        SELECT i.id
                        FROM items i
                        JOIN companies c
                            ON c.id = i.company_id
                        WHERE c.name = ANY(%s)
                    )
                )
                """,
                (emails, company_names)
            )

            conn.execute(
                """
                DELETE FROM reservation_idempotency
                WHERE user_id IN (
                    SELECT id
                    FROM users
                    WHERE email = ANY(%s)
                )
                """,
                (emails,)
            )

            conn.execute(
                """
                DELETE FROM reservations
                WHERE user_id IN (
                    SELECT id
                    FROM users
                    WHERE email = ANY(%s)
                )
                OR item_id IN (
                    SELECT i.id
                    FROM items i
                    JOIN companies c
                        ON c.id = i.company_id
                    WHERE c.name = ANY(%s)
                )
                """,
                (emails, company_names)
            )

            conn.execute(
                """
                DELETE FROM items
                WHERE company_id IN (
                    SELECT id
                    FROM companies
                    WHERE name = ANY(%s)
                )
                """,
                (company_names,)
            )

            conn.execute(
                """
                DELETE FROM users
                WHERE email = ANY(%s)
                """,
                (emails,)
            )

            conn.execute(
                """
                DELETE FROM companies
                WHERE name = ANY(%s)
                """,
                (company_names,)
            )


# --------------------------------------------------
# Registration tests
# --------------------------------------------------

def test_customer_registration(tenants):
    """Customers must not belong to a specific company."""

    account = tenants["customer_a"]["account"]

    assert account["role"] == "customer"
    assert account["company_id"] is None


def test_company_registration(tenants):
    """Company administrators must belong to their own company."""

    company = tenants["company_a"]["company"]
    administrator = tenants["company_a"]["administrator"]

    assert administrator["role"] == "company_admin"
    assert administrator["company_id"] == company["id"]


def test_duplicate_customer_email(tenants):
    """Reject registration using an existing email address."""

    result = api_request(
        "POST",
        "/auth/register",
        409,
        body={
            "email": tenants["customer_a_email"],
            "password": tenants["password"]
        }
    )

    assert result["detail"] == "email_already_registered"


def test_company_registration_rollback(tenants):
    """Failed administrator creation must roll back the company."""

    company_name = tenants["rollback_company_name"]

    result = api_request(
        "POST",
        "/companies",
        409,
        body={
            "name": company_name,
            "email": tenants["customer_a_email"],
            "password": tenants["password"]
        }
    )

    assert result["detail"] == "email_already_registered"

    # Verify that the failed registration left no orphan company.
    with connect() as conn:

        count = conn.execute(
            """
            SELECT COUNT(*)
            FROM companies
            WHERE name = %s
            """,
            (company_name,)
        ).fetchone()[0]

    assert count == 0


# --------------------------------------------------
# Public catalogue tests
# --------------------------------------------------

def test_public_company_directory(tenants):
    """Customers and unauthenticated visitors can browse companies."""

    companies = api_request(
        "GET",
        "/companies",
        200
    )

    company_ids = {
        company["id"]
        for company in companies
    }

    assert tenants["company_a"]["company"]["id"] in company_ids
    assert tenants["company_b"]["company"]["id"] in company_ids


def test_public_company_inventory(tenants):
    """Public inventory must be filtered by company."""

    company_id = tenants["company_a"]["company"]["id"]

    items = api_request(
        "GET",
        f"/companies/{company_id}/items",
        200,
        contract_path="/companies/{company_id}/items"
    )

    item_ids = {
        item["id"]
        for item in items
    }

    assert tenants["item_a"]["id"] in item_ids
    assert tenants["item_b"]["id"] not in item_ids

    assert all(
        item["company_id"] == company_id
        for item in items
    )


# --------------------------------------------------
# Inventory management tests
# --------------------------------------------------

def test_administrator_creates_item(tenants):
    """New equipment must belong to the authenticated company."""

    company = tenants["company_a"]["company"]

    item = create_item(
        tenants["company_a"]["headers"],
        "Additional Test Camera"
    )

    assert item["company_id"] == company["id"]
    assert item["active"] is True


def test_administrator_updates_item(tenants):
    """Administrators can modify their own equipment."""

    item_id = tenants["item_a"]["id"]

    result = api_request(
        "PATCH",
        f"/items/{item_id}",
        200,
        headers=tenants["company_a"]["headers"],
        body={"name": "Updated Test Camera"},
        contract_path="/items/{item_id}"
    )

    assert result["id"] == item_id
    assert result["name"] == "Updated Test Camera"


def test_cross_company_item_update_rejected(tenants):
    """Company A must not modify equipment owned by Company B."""

    item_id = tenants["item_b"]["id"]

    result = api_request(
        "PATCH",
        f"/items/{item_id}",
        404,
        headers=tenants["company_a"]["headers"],
        body={"name": "Unauthorized Modification"},
        contract_path="/items/{item_id}"
    )

    assert result["detail"] == "item_not_found"

    # Verify that the unauthorized operation changed nothing.
    items = api_request(
        "GET",
        "/companies/me/items",
        200,
        headers=tenants["company_b"]["headers"]
    )

    item = next(
        item for item in items
        if item["id"] == item_id
    )

    assert item["name"] == tenants["item_b"]["name"]


def test_administrator_inventory_isolation(tenants):
    """Administrators must only see their own private inventory."""

    items = api_request(
        "GET",
        "/companies/me/items",
        200,
        headers=tenants["company_a"]["headers"]
    )

    item_ids = {
        item["id"]
        for item in items
    }

    assert tenants["item_a"]["id"] in item_ids
    assert tenants["item_b"]["id"] not in item_ids


def test_item_deactivation_and_reactivation(tenants):
    """Inactive equipment must disappear from public inventory."""

    item_id = tenants["item_a"]["id"]
    company_id = tenants["company_a"]["company"]["id"]

    headers = tenants["company_a"]["headers"]

    # Deactivate the equipment.
    result = api_request(
        "PATCH",
        f"/items/{item_id}",
        200,
        headers=headers,
        body={"active": False},
        contract_path="/items/{item_id}"
    )

    assert result["active"] is False

    # Public company inventory must exclude inactive equipment.
    public_items = api_request(
        "GET",
        f"/companies/{company_id}/items",
        200,
        contract_path="/companies/{company_id}/items"
    )

    assert item_id not in {
        item["id"] for item in public_items
    }

    # The global public catalogue must also exclude it.
    all_items = api_request(
        "GET",
        "/items",
        200
    )

    assert item_id not in {
        item["id"] for item in all_items
    }

    # Administrators must still be able to see inactive equipment.
    private_items = api_request(
        "GET",
        "/companies/me/items",
        200,
        headers=headers
    )

    inactive_item = next(
        item for item in private_items
        if item["id"] == item_id
    )

    assert inactive_item["active"] is False

    # Reactivate the equipment.
    result = api_request(
        "PATCH",
        f"/items/{item_id}",
        200,
        headers=headers,
        body={"active": True},
        contract_path="/items/{item_id}"
    )

    assert result["active"] is True

    public_items = api_request(
        "GET",
        f"/companies/{company_id}/items",
        200,
        contract_path="/companies/{company_id}/items"
    )

    assert item_id in {
        item["id"] for item in public_items
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": None},
        {"active": None},
        {"active": "false"},
        {"company_id": 999}
    ]
)
def test_invalid_inventory_update(tenants, body):
    """Reject invalid or unauthorized inventory update fields."""

    api_request(
        "PATCH",
        f"/items/{tenants['item_a']['id']}",
        422,
        headers=tenants["company_a"]["headers"],
        body=body,
        contract_path="/items/{item_id}",
        check_request=False
    )


# --------------------------------------------------
# Role-based authorization tests
# --------------------------------------------------

def test_customer_cannot_create_item(tenants):
    """Customer accounts must not administer inventory."""

    result = api_request(
        "POST",
        "/items",
        403,
        headers=tenants["customer_a"]["headers"],
        body={"name": "Unauthorized Item"}
    )

    assert result["detail"] == "insufficient_scope"


def test_customer_cannot_update_item(tenants):
    """Customers cannot modify company inventory."""

    api_request(
        "PATCH",
        f"/items/{tenants['item_a']['id']}",
        403,
        headers=tenants["customer_a"]["headers"],
        body={"active": False},
        contract_path="/items/{item_id}"
    )


def test_customer_cannot_access_admin_inventory(tenants):
    """Customers cannot access private inventory operations."""

    api_request(
        "GET",
        "/companies/me/items",
        403,
        headers=tenants["customer_a"]["headers"]
    )


def test_customer_cannot_access_company_reservations(tenants):
    """Customers cannot access private company reservations."""

    api_request(
        "GET",
        "/companies/me/reservations",
        403,
        headers=tenants["customer_a"]["headers"]
    )


def test_administrator_cannot_reserve(tenants):
    """Company administrators cannot create customer reservations."""

    result = create_reservation(
        tenants["company_a"]["headers"],
        reservation_body(tenants["item_a"]["id"]),
        expected_status=403
    )

    assert result["detail"] == "insufficient_scope"


def test_administrator_cannot_cancel(tenants):
    """Company administrators cannot cancel customer reservations."""

    reservation = create_reservation(
        tenants["customer_a"]["headers"],
        reservation_body(tenants["item_a"]["id"])
    )

    cancel_reservation(
        tenants["company_a"]["headers"],
        reservation["id"],
        expected_status=403
    )


# --------------------------------------------------
# Multi-tenant reservation tests
# --------------------------------------------------

def test_customer_can_reserve_across_companies(tenants):
    """One customer account can reserve from multiple companies."""

    headers = tenants["customer_a"]["headers"]

    first = create_reservation(
        headers,
        reservation_body(tenants["item_a"]["id"])
    )

    second = create_reservation(
        headers,
        reservation_body(tenants["item_b"]["id"])
    )

    assert first["status"] == "confirmed"
    assert second["status"] == "confirmed"

    assert first["user_id"] == second["user_id"]

    assert first["item_id"] != second["item_id"]


def test_company_reservation_isolation(tenants):
    """Companies must only retrieve reservations for their inventory."""

    customer_headers = tenants["customer_a"]["headers"]

    reservation_a = create_reservation(
        customer_headers,
        reservation_body(tenants["item_a"]["id"])
    )

    reservation_b = create_reservation(
        customer_headers,
        reservation_body(tenants["item_b"]["id"])
    )

    company_a_reservations = api_request(
        "GET",
        "/companies/me/reservations",
        200,
        headers=tenants["company_a"]["headers"]
    )

    company_b_reservations = api_request(
        "GET",
        "/companies/me/reservations",
        200,
        headers=tenants["company_b"]["headers"]
    )

    company_a_ids = {
        reservation["id"]
        for reservation in company_a_reservations
    }

    company_b_ids = {
        reservation["id"]
        for reservation in company_b_reservations
    }

    assert reservation_a["id"] in company_a_ids
    assert reservation_b["id"] not in company_a_ids

    assert reservation_b["id"] in company_b_ids
    assert reservation_a["id"] not in company_b_ids


def test_inactive_equipment_cannot_be_reserved(tenants):
    """Reject new reservations for deactivated equipment."""

    item_id = tenants["item_a"]["id"]

    api_request(
        "PATCH",
        f"/items/{item_id}",
        200,
        headers=tenants["company_a"]["headers"],
        body={"active": False},
        contract_path="/items/{item_id}"
    )

    result = create_reservation(
        tenants["customer_a"]["headers"],
        reservation_body(item_id),
        expected_status=409
    )

    assert result["detail"] == "item_unavailable"


# --------------------------------------------------
# Reservation cancellation tests
# --------------------------------------------------

def test_customer_cancels_own_reservation(tenants):
    """Customers can cancel their own future reservations."""

    headers = tenants["customer_a"]["headers"]

    reservation = create_reservation(
        headers,
        reservation_body(tenants["item_a"]["id"])
    )

    cancelled = cancel_reservation(
        headers,
        reservation["id"]
    )

    assert cancelled["id"] == reservation["id"]
    assert cancelled["status"] == "cancelled"

    # Verify that cancellation is persisted.
    reservations = api_request(
        "GET",
        "/reservations/me",
        200,
        headers=headers
    )

    stored = next(
        record for record in reservations
        if record["id"] == reservation["id"]
    )

    assert stored["status"] == "cancelled"


def test_cross_customer_cancellation_rejected(tenants):
    """Customers must not cancel another customer's reservation."""

    reservation = create_reservation(
        tenants["customer_a"]["headers"],
        reservation_body(tenants["item_a"]["id"])
    )

    result = cancel_reservation(
        tenants["customer_b"]["headers"],
        reservation["id"],
        expected_status=404
    )

    assert result["detail"] == "reservation_not_found"

    # Verify that the unauthorized attempt changed nothing.
    reservations = api_request(
        "GET",
        "/reservations/me",
        200,
        headers=tenants["customer_a"]["headers"]
    )

    stored = next(
        record for record in reservations
        if record["id"] == reservation["id"]
    )

    assert stored["status"] == "confirmed"


def test_started_reservation_cannot_be_cancelled(tenants):
    """Reservations cannot be cancelled on or after their start date."""

    headers = tenants["customer_a"]["headers"]

    # Retrieve the database date to avoid timezone differences.
    with connect() as conn:

        today = conn.execute(
            "SELECT CURRENT_DATE"
        ).fetchone()[0]

    body = {
        "item_id": tenants["item_a"]["id"],
        "start_date": today.isoformat(),
        "end_date": (
            today + timedelta(days=2)
        ).isoformat()
    }

    reservation = create_reservation(
        headers,
        body
    )

    result = cancel_reservation(
        headers,
        reservation["id"],
        expected_status=409
    )

    assert result["detail"] == "cancellation_not_allowed"


def test_repeated_cancellation_is_idempotent(tenants):
    """Repeating cancellation must not produce additional changes."""

    headers = tenants["customer_a"]["headers"]

    reservation = create_reservation(
        headers,
        reservation_body(tenants["item_a"]["id"])
    )

    first = cancel_reservation(
        headers,
        reservation["id"]
    )

    second = cancel_reservation(
        headers,
        reservation["id"]
    )

    assert first == second
    assert second["status"] == "cancelled"


def test_cancellation_releases_inventory(tenants):
    """Cancelled reservations must no longer block availability."""

    customer_a = tenants["customer_a"]["headers"]
    customer_b = tenants["customer_b"]["headers"]

    body = reservation_body(
        tenants["item_a"]["id"]
    )

    # Customer A reserves the equipment.
    first = create_reservation(
        customer_a,
        body
    )

    # Customer B cannot reserve overlapping dates.
    create_reservation(
        customer_b,
        body,
        expected_status=409
    )

    # Customer A releases the equipment.
    cancel_reservation(
        customer_a,
        first["id"]
    )

    # Customer B can now reserve the same equipment and dates.
    second = create_reservation(
        customer_b,
        body
    )

    assert second["status"] == "confirmed"
    assert first["id"] != second["id"]
    assert first["item_id"] == second["item_id"]


def test_cancelled_reservation_creation_replay(tenants):
    """Creation retries must preserve the original successful response."""

    headers = tenants["customer_a"]["headers"]

    body = reservation_body(
        tenants["item_a"]["id"]
    )

    # Reuse exactly the same idempotency key for both requests.
    request_headers = reservation_headers(headers)

    first = api_request(
        "POST",
        "/reservations",
        201,
        headers=request_headers,
        body=body
    )

    cancel_reservation(
        headers,
        first["id"]
    )

    replay = api_request(
        "POST",
        "/reservations",
        201,
        headers=request_headers,
        body=body
    )

    # The creation endpoint replays its original response.
    assert replay == first

    # The reservation's current persisted status remains cancelled.
    reservations = api_request(
        "GET",
        "/reservations/me",
        200,
        headers=headers
    )

    stored = next(
        record for record in reservations
        if record["id"] == first["id"]
    )

    assert stored["status"] == "cancelled"


# --------------------------------------------------
# Public equipment availability tests
# --------------------------------------------------

def get_availability(item_id, expected_status=200):
    return api_request(
        "GET",
        f"/items/{item_id}/availability",
        expected_status,
        contract_path="/items/{item_id}/availability"
    )


def test_availability_is_public(tenants):
    item_id = tenants["item_a"]["id"]

    result = get_availability(item_id)

    assert result["item_id"] == item_id


def test_availability_without_reservations(tenants):
    item_id = tenants["item_a"]["id"]

    result = get_availability(item_id)

    assert result["reserved_periods"] == []


def test_availability_confirmed_reservation(tenants):
    item_id = tenants["item_a"]["id"]
    headers = tenants["customer_a"]["headers"]

    body = reservation_body(item_id)

    create_reservation(headers, body)

    result = get_availability(item_id)

    assert result["reserved_periods"] == [
        {
            "start_date": body["start_date"],
            "end_date": body["end_date"]
        }
    ]


def test_availability_cancelled_reservation(tenants):
    item_id = tenants["item_a"]["id"]
    headers = tenants["customer_a"]["headers"]

    body = reservation_body(item_id)

    reservation = create_reservation(headers, body)

    cancel_reservation(headers, reservation["id"])

    result = get_availability(item_id)

    assert result["reserved_periods"] == []


def test_availability_inactive_item(tenants):
    item_id = tenants["item_a"]["id"]
    headers = tenants["company_a"]["headers"]

    api_request(
        "PATCH",
        f"/items/{item_id}",
        200,
        headers=headers,
        body={"active": False},
        contract_path="/items/{item_id}"
    )

    get_availability(item_id, expected_status=404)


def test_availability_nonexistent_item(tenants):
    get_availability(-1, expected_status=404)


def test_availability_invalid_item_id(tenants):
    get_availability("invalid", expected_status=422)


def test_availability_does_not_expose_private_data(tenants):
    item_id = tenants["item_a"]["id"]
    headers = tenants["customer_a"]["headers"]

    body = reservation_body(item_id)
    body["notes"] = "Private customer instructions"

    create_reservation(headers, body)

    result = get_availability(item_id)

    assert set(result.keys()) == {
        "item_id",
        "reserved_periods"
    }

    assert len(result["reserved_periods"]) == 1

    for period in result["reserved_periods"]:
        assert set(period.keys()) == {
            "start_date",
            "end_date"
        }


def test_availability_item_isolation(tenants):
    item_a = tenants["item_a"]["id"]
    item_b = tenants["item_b"]["id"]
    headers = tenants["customer_a"]["headers"]

    body = reservation_body(item_a)

    create_reservation(headers, body)

    result_a = get_availability(item_a)
    result_b = get_availability(item_b)

    assert len(result_a["reserved_periods"]) == 1
    assert result_b["reserved_periods"] == []


def test_availability_exclusive_end_date(tenants):
    item_id = tenants["item_a"]["id"]
    headers = tenants["customer_a"]["headers"]

    first = reservation_body(
        item_id,
        days_from_today=30
    )

    second = reservation_body(
        item_id,
        days_from_today=32
    )

    assert first["end_date"] == second["start_date"]

    create_reservation(headers, first)
    create_reservation(headers, second)

    result = get_availability(item_id)

    assert result["reserved_periods"] == [
        {
            "start_date": first["start_date"],
            "end_date": first["end_date"]
        },
        {
            "start_date": second["start_date"],
            "end_date": second["end_date"]
        }
    ]