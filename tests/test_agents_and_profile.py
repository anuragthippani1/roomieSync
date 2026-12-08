from agents import briefing, intake
from matching import compare, compatible
from tests.conftest import login, post_form, post_json


def test_intake_proposes_habits_without_saving_identity():
    picks, used_llm = intake(
        "I'm a night owl, work hybrid, host friends on weekends, "
        "like a cleaning rota, pet-friendly, cook most days."
    )
    assert used_llm is False
    assert picks["sleep"] == "Night owl"
    assert picks["work"] == "Hybrid"
    assert picks["guests"] == "Weekends"
    assert picks["clean"] == "Shared routine"
    assert picks["pets"] == "Pet-friendly"
    assert picks["cooking"] == "Most days"
    assert "gender" not in picks


def test_compatibility_agent_briefing_is_concrete():
    a = {
        "name": "A",
        "gender": "Woman",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "company": "",
        "hours": "",
        "work": "Hybrid",
        "sleep": "Night owl",
        "guests": "Weekends",
        "clean": "Shared routine",
        "cooking": "Some days",
        "pets": "Pet-friendly",
        "min_rent": 18000,
        "max_rent": 28000,
        "move_date": "2026-05-01",
        "guests_strict": False,
        "sleep_strict": False,
        "bio": "",
    }
    b = dict(a)
    b["name"] = "B"
    b["sleep"] = "Early bird"
    b["clean"] = "Very tidy"
    assert compatible(a, b)
    report = compare(a, b)
    intro, starter, source = briefing(report)
    assert "shared" in intro.lower() or "differences" in intro.lower() or "line up" in intro.lower()
    assert starter.endswith("?")
    assert source == "Built-in rules"
    assert any(t[0].startswith("My usual sleep") for t in report["tension"])


def test_onboarding_api_requires_review(client):
    login(client, "alex@demo.local")
    res = post_json(
        client,
        "/api/onboarding/propose",
        {"note": "night owl who rarely hosts guests and is very tidy"},
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["proposals"]
    assert "review" in data["message"].lower()
    fields = {p["field"] for p in data["proposals"]}
    assert "sleep" in fields


def test_profile_edit_persists(client, app):
    login(client, "alex@demo.local")
    res = post_form(
        client,
        "/profile",
        {
            "name": "Aanya Updated",
            "gender": "Nonbinary",
            "prefer": "Open to any gender",
            "city": "Hyderabad",
            "area": "Jubilee Hills",
            "company": "Design studio",
            "hours": "10am–6pm hybrid",
            "work": "Hybrid",
            "sleep": "Flexible",
            "guests": "Weekends",
            "clean": "Shared routine",
            "cooking": "Most days",
            "pets": "Pet-friendly",
            "min_rent": "18000",
            "max_rent": "28000",
            "move_date": "2026-05-01",
            "bio": "Updated bio for tests.",
            "housing_status": "seeker",
            "prompt_key_1": "quiet_hours",
            "prompt_answer_1": "Quiet after 11 on weeknights.",
            "photo_seed": "seed_sage",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    page = client.get("/profile")
    assert b"Aanya Updated" in page.data
    assert b"Updated bio for tests." in page.data
    assert b"Quiet after 11" in page.data


def test_dealbreaker_filters_out_sleep_mismatch(app, client):
    login(client, "jordan@demo.local")
    page = client.get("/discover")
    assert b"Aanya" not in page.data
