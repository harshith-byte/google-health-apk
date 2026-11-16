from fastapi.testclient import TestClient


def test_health_needs_no_token(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_auth_check_accepts_the_app_token(client: TestClient, auth_headers: dict[str, str]) -> None:
    response = client.get("/auth/check", headers=auth_headers)
    assert response.status_code == 204
    assert response.content == b""


def test_auth_check_rejects_a_missing_token(client: TestClient) -> None:
    response = client.get("/auth/check")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_auth_check_rejects_a_wrong_token(client: TestClient) -> None:
    response = client.get("/auth/check", headers={"Authorization": "Bearer not-the-token"})
    assert response.status_code == 401


def test_auth_check_rejects_a_non_bearer_scheme(
    client: TestClient, auth_headers: dict[str, str]
) -> None:
    token = auth_headers["Authorization"].removeprefix("Bearer ")
    response = client.get("/auth/check", headers={"Authorization": f"Basic {token}"})
    assert response.status_code == 401
