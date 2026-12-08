"""Two-way eligibility plus transparent matching; no hidden character scores."""
from datetime import date

CHOICES = {
    "gender": ["Prefer not to say", "Man", "Woman", "Nonbinary", "Another identity"],
    "prefer": ["Open to any gender", "Men", "Women", "Nonbinary people"],
    "sleep": ["Early bird", "Flexible", "Night owl"],
    "guests": ["Rarely", "Weekends", "Often"],
    "clean": ["Relaxed", "Shared routine", "Very tidy"],
    "pets": ["No pets", "Pet-friendly", "I have a pet"],
    "work": ["On-site", "Hybrid", "Remote", "Student", "Other"],
    "cooking": ["Rarely", "Some days", "Most days"],
}
TITLES = {"sleep": "My usual sleep rhythm", "guests": "Friends and house parties",
          "clean": "How I keep shared spaces", "work": "My work setup",
          "pets": "My take on pets", "cooking": "What happens in my kitchen",
          "bio": "A little about me"}
WEIGHTS = {"sleep": 24, "guests": 25, "clean": 20, "pets": 12, "cooking": 5}
QUESTIONS = {
    "sleep": "What time should the flat go quiet on work nights?",
    "guests": "How much notice should we give before hosting, and are overnight guests okay?",
    "clean": "What should always be clean before the end of the day?",
    "pets": "Can we agree on pets, care responsibilities and any allergies?",
    "cooking": "How should we handle kitchen time and washing up?",
}
FIELDS = ("name","gender","prefer","city","area","company","hours","work","sleep",
          "guests","clean","cooking","pets","min_rent","max_rent","move_date",
          "guests_strict","sleep_strict","bio")

def compatible(a, b):
    for viewer, other in [(a, b), (b, a)]:
        allowed = {"Men":"Man","Women":"Woman","Nonbinary people":"Nonbinary"}
        if viewer["prefer"] in allowed and other["gender"] != allowed[viewer["prefer"]]:
            return False
        if viewer["guests_strict"] and viewer["guests"] != other["guests"]:
            return False
        if viewer["sleep_strict"] and viewer["sleep"] != other["sleep"]:
            return False
    return a["city"].casefold() == b["city"].casefold() and max(a["min_rent"], b["min_rent"]) <= min(a["max_rent"], b["max_rent"])

def compare(a, b):
    matches, tension = [], []
    score = 0
    for field, weight in WEIGHTS.items():
        x, y = a[field], b[field]
        if x == y:
            score += weight
            matches.append((TITLES[field], x))
        elif field == "sleep" and "Flexible" in (x, y):
            score += weight // 2
            tension.append((TITLES[field], x, y, QUESTIONS[field]))
        elif field == "pets" and {x,y} == {"Pet-friendly","I have a pet"}:
            score += weight
            matches.append((TITLES[field], "Both are open to living with pets"))
        else:
            tension.append((TITLES[field],x,y,QUESTIONS[field]))
    if a["area"].strip() and a["area"].casefold() == b["area"].casefold():
        score += 8
        matches.append(("Location", a["area"]))
    gap = abs((date.fromisoformat(a["move_date"]) - date.fromisoformat(b["move_date"])).days)
    if gap <= 21:
        score += 6
        matches.append(("Move-in timing", "Within three weeks"))
    else:
        tension.append(("Move-in timing", a["move_date"], b["move_date"], "Can either of you move earlier or cover a gap?"))
    return {"score": score, "matches": matches, "tension": tension,
            "budget": (max(a["min_rent"],b["min_rent"]), min(a["max_rent"],b["max_rent"]))}
