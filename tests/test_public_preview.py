import pytest

from wsgi import create_preview


@pytest.fixture
def preview():
    return create_preview().test_client()


def test_preview_home_health_and_stylesheet(preview):
    home = preview.get("/")
    assert home.status_code == 200
    assert b"Hyderabad beta coming soon" in home.data
    assert b"Profiles and signups" in home.data
    assert b"Meera" not in home.data and b"Arjun" not in home.data
    assert preview.get("/healthz").get_json() == {"ok": True, "public_preview": True}
    assert preview.get("/static/css/app.css").status_code == 200


@pytest.mark.parametrize("path", ["/discover", "/public-demo", "/demo", "/people/2", "/chat", "/signup", "/login"])
def test_old_links_show_no_profiles_even_with_old_cookie(preview, path):
    preview.set_cookie("session", "old-demo-session")
    response = preview.get(path, follow_redirects=True)
    assert response.status_code == 200
    assert b"Hyderabad beta coming soon" in response.data
    assert b"Meera" not in response.data and b"Arjun" not in response.data


@pytest.mark.parametrize("path", ["/public-demo/persona", "/signup", "/login", "/api/like"])
def test_preview_does_not_accept_mutations(preview, path):
    assert preview.post(path, json={"persona": "meera"}).status_code == 404


def test_preview_does_not_publish_fictional_assets(preview):
    assert preview.get("/static/illustrations/demo-arjun.webp").status_code == 404
    assert preview.get("/media/photo/1").status_code == 404
