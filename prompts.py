"""Custom roommate prompts — self-authored answers, never inferred traits."""

PROMPT_CATALOG = {
    "quiet_hours": "The apartment should feel quiet after…",
    "guest_notice": "Before friends come over, I’d like…",
    "chore_style": "Shared chores work best when…",
    "kitchen_vibe": "In the kitchen I’m usually…",
    "weekend_energy": "My ideal weekend at home is…",
    "deal_talk": "A roommate conversation I want early is…",
    "work_space": "When I work from home I need…",
    "pet_care": "About pets, I’m clear that…",
}

MAX_PROMPTS = 3
MAX_ANSWER_LEN = 280


def prompt_title(key: str) -> str:
    return PROMPT_CATALOG.get(key, key)


def parse_prompt_answers(form) -> tuple[list[dict], list[str]]:
    """Read prompt_key_N / prompt_answer_N fields from a form."""
    errors = []
    answers = []
    seen = set()
    for i in range(1, MAX_PROMPTS + 1):
        key = (form.get(f"prompt_key_{i}") or "").strip()
        text = (form.get(f"prompt_answer_{i}") or "").strip()
        if not key and not text:
            continue
        if key not in PROMPT_CATALOG:
            errors.append(f"Unknown prompt choice #{i}.")
            continue
        if not text:
            errors.append(f"Add an answer for “{PROMPT_CATALOG[key]}”.")
            continue
        if len(text) > MAX_ANSWER_LEN:
            errors.append(f"Prompt answer #{i} must be under {MAX_ANSWER_LEN} characters.")
            continue
        if key in seen:
            errors.append("Each prompt can only be used once.")
            continue
        seen.add(key)
        answers.append({"prompt_key": key, "answer": text, "sort_order": len(answers)})
    return answers, errors
