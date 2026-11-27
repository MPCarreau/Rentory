"""Unit tests for service-layer authorization."""

from datetime import date
from unittest.mock import Mock

import pytest

from app import service, repository

# Test that authorization works even when the API layer is bypassed.

# --------------------------------------------------
# 1. Reject reservation creation without write scope
# --------------------------------------------------

def test_service_rejects_read_only_user():

    user = {
        "id": 1,
        "scopes": {"reservations:read"}
    }

    conn = Mock()

    with pytest.raises(service.InsufficientScope):
        service.reserve(
            conn,
            user,
            1,
            date(2030, 1, 1),
            date(2030, 1, 3),
            "test-key"
        )

    # Verify that no database operations occurred.
    assert not conn.mock_calls


# --------------------------------------------------
# 2. Reject reservation creation without any scopes
# --------------------------------------------------

def test_service_rejects_user_without_scopes():

    user = {
        "id": 1,
        "scopes": set()
    }

    conn = Mock()

    with pytest.raises(service.InsufficientScope):
        service.reserve(
            conn,
            user,
            1,
            date(2030, 1, 1),
            date(2030, 1, 3),
            "test-key"
        )

    assert not conn.mock_calls


# --------------------------------------------------
# 3. Reject reservation retrieval without read scope
# --------------------------------------------------

def test_service_rejects_read_without_permission():

    user = {
        "id": 1,
        "scopes": {"reservations:write"}
    }

    conn = Mock()

    with pytest.raises(service.InsufficientScope):
        service.my_reservations(conn, user)

    assert not conn.mock_calls


# --------------------------------------------------
# 4. Permit authorized reservation retrieval
# --------------------------------------------------

def test_service_allows_authorized_read(monkeypatch):

    user = {
        "id": 1,
        "scopes": {"reservations:read"}
    }

    conn = Mock()

    mock_repository = Mock(return_value=[])

    monkeypatch.setattr(
        repository,
        "user_reservations",
        mock_repository
    )

    result = service.my_reservations(conn, user)

    assert result == []

    # Verify that the authenticated user's ID is used.
    mock_repository.assert_called_once_with(conn, 1)


# --------------------------------------------------
# 5. Verify user-specific reservation retrieval
# --------------------------------------------------

def test_service_enforces_user_identity(monkeypatch):

    conn = Mock()

    first_user = {
        "id": 1,
        "scopes": {"reservations:read"}
    }

    second_user = {
        "id": 2,
        "scopes": {"reservations:read"}
    }

    mock_repository = Mock(return_value=[])

    monkeypatch.setattr(
        repository,
        "user_reservations",
        mock_repository
    )

    service.my_reservations(conn, first_user)
    mock_repository.assert_called_once_with(conn, 1)

    mock_repository.reset_mock()

    service.my_reservations(conn, second_user)
    mock_repository.assert_called_once_with(conn, 2)