from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token
from app.models.enums import UserRole
from app.models.user import User


def test_register_employee_success(client: TestClient) -> None:
    response = client.post(
        "/auth/register",
        json={
            "email": "New.User@Example.com",
            "full_name": "New Employee",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["email"] == "new.user@example.com"
    assert data["full_name"] == "New Employee"
    assert data["role"] == UserRole.EMPLOYEE.value
    assert data["is_active"] is True
    assert "password" not in data
    assert "password_hash" not in data


def test_register_rejects_role_escalation_field(client: TestClient) -> None:
    response = client.post(
        "/auth/register",
        json={
            "email": "hacker@example.com",
            "full_name": "Attempt Admin",
            "password": "StrongPassword123!",
            "role": "admin",
        },
    )

    assert response.status_code == 422


def test_register_duplicate_email_returns_409(client: TestClient, employee_user: User) -> None:
    response = client.post(
        "/auth/register",
        json={
            "email": employee_user.email.upper(),
            "full_name": "Duplicate User",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 409


def test_register_invalid_email_and_short_password(client: TestClient) -> None:
    bad_email = client.post(
        "/auth/register",
        json={"email": "not-an-email", "full_name": "User", "password": "StrongPassword123!"},
    )
    assert bad_email.status_code == 422

    short_pw = client.post(
        "/auth/register",
        json={"email": "ok@example.com", "full_name": "User", "password": "short"},
    )
    assert short_pw.status_code == 422


def test_login_and_me_success(client: TestClient, employee_user: User) -> None:
    login_response = client.post(
        "/auth/login",
        json={"email": employee_user.email, "password": "EmployeePass123!"},
    )
    assert login_response.status_code == 200
    token_data = login_response.json()
    assert token_data["token_type"] == "bearer"
    assert token_data["access_token"]
    assert token_data["expires_in_seconds"] > 0

    me_response = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token_data['access_token']}"},
    )
    assert me_response.status_code == 200
    me_data = me_response.json()
    assert me_data["id"] == str(employee_user.id)
    assert me_data["email"] == employee_user.email
    assert me_data["role"] == UserRole.EMPLOYEE.value


def test_login_invalid_credentials(client: TestClient, employee_user: User) -> None:
    wrong_pw = client.post(
        "/auth/login",
        json={"email": employee_user.email, "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401

    unknown_user = client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": "AnyPassword123!"},
    )
    assert unknown_user.status_code == 401


def test_me_requires_valid_non_expired_jwt(client: TestClient, employee_user: User) -> None:
    missing = client.get("/auth/me")
    assert missing.status_code == 401

    invalid = client.get("/auth/me", headers={"Authorization": "Bearer not-a-real-jwt"})
    assert invalid.status_code == 401

    expired_token = create_access_token(
        subject=employee_user.id,
        role=employee_user.role,
        expires_delta=timedelta(seconds=-10),
    )
    expired = client.get("/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert expired.status_code == 401


def test_login_rate_limiting(client: TestClient, employee_user: User) -> None:
    max_attempts = get_settings().login_rate_limit_attempts

    for _ in range(max_attempts):
        resp = client.post(
            "/auth/login",
            json={"email": employee_user.email, "password": "WrongPassword!"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/auth/login",
        json={"email": employee_user.email, "password": "WrongPassword!"},
    )
    assert blocked.status_code == 429


def test_inactive_user_cannot_authenticate(client: TestClient, db_session: Session, employee_user: User) -> None:
    employee_user.is_active = False
    db_session.commit()

    login_resp = client.post(
        "/auth/login",
        json={"email": employee_user.email, "password": "EmployeePass123!"},
    )
    assert login_resp.status_code == 401
