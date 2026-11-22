from flask import Flask


def test_app_is_created(client):
    assert isinstance(client.application, Flask)


def test_login_page_loads(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"Sign in" in response.data


def test_unknown_page_returns_404(client):
    response = client.get("/not-a-real-page")

    assert response.status_code == 404


def test_directory_redirects_to_login(client):
    response = client.get("/directory")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_profile_redirects_to_login(client):
    response = client.get("/user/1")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_app_test_configuration(client):
    assert client.application.config["TESTING"] is True
    assert client.application.config["SECRET_KEY"]


def test_session_cookie_uses_strict_samesite(client):
    with client.session_transaction() as session:
        session["employee_id"] = 1

    response = client.get("/logout")

    assert "SameSite=Strict" in response.headers["Set-Cookie"]
