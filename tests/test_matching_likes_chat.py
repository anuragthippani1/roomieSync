from tests.conftest import login, post_form, post_json, user_id_for


def test_reciprocal_gender_and_city_rent_filters(app, client):
    login(client, "sam@demo.local")
    page = client.get("/discover")
    assert page.status_code == 200
    assert b"Aanya" not in page.data

    login(client, "alex@demo.local")
    page = client.get("/discover")
    assert page.status_code == 200
    assert b"Kabir" in page.data
    assert "₹".encode("utf-8") in page.data


def test_answer_like_and_mutual_chat_permission(app, client):
    alex = user_id_for(app, "alex@demo.local")
    casey = user_id_for(app, "casey@demo.local")

    login(client, "alex@demo.local")
    blocked = client.get(f"/chat/{casey}")
    assert blocked.status_code == 302
    assert "/likes" in blocked.headers["Location"]

    like = post_json(
        client,
        "/like",
        {"liked_id": casey, "field": "sleep", "note": "Same quiet nights?"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert like.status_code == 200
    payload = like.get_json()
    assert payload["ok"] is True
    assert payload["mutual"] is False

    still_blocked = client.get(f"/chat/{casey}")
    assert still_blocked.status_code == 302

    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    mutual = post_json(
        client,
        "/like",
        {"liked_id": alex, "field": "guests", "note": "Weekend guests work for me"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert mutual.get_json()["mutual"] is True

    chat = client.get(f"/chat/{alex}")
    assert chat.status_code == 200
    assert b"Starter" in chat.data

    sent = post_form(
        client,
        f"/chat/{alex}",
        {"body": "Want to compare quiet hours this week?"},
        follow_redirects=True,
    )
    assert sent.status_code == 200
    assert b"Want to compare quiet hours" in sent.data

    again = client.get(f"/chat/{alex}")
    assert b"Want to compare quiet hours" in again.data


def test_like_persists_across_requests(app, client):
    casey = user_id_for(app, "casey@demo.local")
    login(client, "alex@demo.local")
    post_json(
        client,
        "/like",
        {"liked_id": casey, "field": "clean", "note": ""},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    page = client.get(f"/people/{casey}")
    assert b"You liked this" in page.data
