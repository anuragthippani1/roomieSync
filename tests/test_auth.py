from tests.conftest import csrf_token, login, post_form


def test_signup_login_logout(client):
    res = post_form(
        client,
        "/signup",
        {"email": "new@example.com", "password": "securepass"},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/onboarding" in res.headers["Location"]

    res = post_form(client, "/logout", {}, follow_redirects=False)
    assert res.status_code == 302

    res = login(client, "new@example.com", "securepass")
    assert res.status_code == 302

    post_form(client, "/logout", {})
    res = login(client, "new@example.com", "wrong-password")
    assert res.status_code == 401


def test_signup_rejects_short_password(client):
    res = post_form(
        client,
        "/signup",
        {"email": "short@example.com", "password": "short"},
        follow_redirects=False,
    )
    assert res.status_code == 400


def test_demo_login(client):
    res = login(client, "alex@demo.local")
    assert res.status_code == 302
    page = client.get("/discover")
    assert page.status_code == 200
    assert b"Discover" in page.data


def test_csrf_required_on_login(client):
    client.get("/login")
    res = client.post(
        "/login",
        data={"email": "alex@demo.local", "password": "demo1234"},
        follow_redirects=False,
    )
    assert res.status_code == 400
