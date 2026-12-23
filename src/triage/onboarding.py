"""Onboarding answers -> a client profile in the same shape as config/clients/*.yaml.

The UI (app/onboarding.py) only collects answers; everything that decides what the
classifier sees lives here, so it is testable without Streamlit.

Two kinds of user:
- business: a company, trade association, NGO, or a consultancy setting up one of its clients.
  "Act now" means there is still time to influence the file (consultation, vote, deadline).
- individual: a person who wants to follow EU policy on topics they care about.
  Anyone can answer a Have Your Say consultation, so "act now" means one closes soon.

Interests start from a catalogue of named EU files per sector or topic. The classifier
works from named files with an angle (e.g. "Cyber Resilience Act: vulnerability reporting"),
not from bare sector names, so the user picks files and can edit or add to them.
"""
from __future__ import annotations

from datetime import date

from .clients import DEFAULT_URGENCY

USER_TYPES = ("business", "individual")
ORG_TYPES = ["Company", "Trade or industry association", "NGO or civil society organisation",
             "Consultancy (setting up a client)", "Public body or research institute"]
INDIVIDUAL_ROLES = ["Citizen who wants to have a say", "Student or researcher", "Journalist or writer",
                    "Professional following my field"]

COUNTRIES = ["Austria", "Belgium", "Bulgaria", "Croatia", "Cyprus", "Czechia", "Denmark", "Estonia", "Finland",
             "France", "Germany", "Greece", "Hungary", "Ireland", "Italy", "Latvia", "Lithuania", "Luxembourg",
             "Malta", "Netherlands", "Poland", "Portugal", "Romania", "Slovakia", "Slovenia", "Spain", "Sweden",
             "Outside the EU"]
SIZES = ["Micro (under 10 people)", "Small (10-49)", "Medium (50-249)", "Large (250+)"]
# Facts that change which EU rules apply. Ticked boxes become sentences in the description,
# so the classifier gets the same signal a typed description would give.
BUSINESS_FACTS = {
    "Builds or uses AI systems": "It builds or uses AI systems.",
    "Makes software or connected (digital) products": "It makes software or connected products.",
    "Handles personal data at scale": "It handles personal data at scale.",
    "Handles health data": "It handles health data.",
    "Sells to public administrations": "It sells to public administrations.",
    "Sells to consumers": "It sells to consumers.",
    "Runs critical infrastructure or essential services": "It runs critical infrastructure or essential services.",
    "Operates in several EU countries": "It operates in several EU countries.",
    "Exports outside the EU or imports into it": "It trades across the EU's external border.",
    "Receives or applies for EU funding": "It receives or applies for EU funding.",
}

# Weekdays only: the EU institutions publish on working days, and the job runs Monday to Friday.
DAYS = ("mon", "tue", "wed", "thu", "fri")
DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday"}
MAX_ALERT_DAYS = 3
DEFAULT_ALERT_DAYS = ["fri"]

# Sector -> named EU files with the angle that usually matters. Starting points, not truth:
# the user ticks, edits and adds before saving.
BUSINESS_SECTORS: dict[str, list[str]] = {
    "Cybersecurity": [
        "NIS2 Directive: implementing acts, national transposition guidance",
        "Cyber Resilience Act (CRA): product requirements, vulnerability reporting, standards, delegated acts",
        "EU cybersecurity certification (Cybersecurity Act, EUCC, EUCS cloud scheme)",
        "Cyber Solidarity Act and Digital Europe Programme cybersecurity funding",
    ],
    "AI and data": [
        "AI Act: high-risk classification, guidelines, codes of practice, standards",
        "Data Act: data sharing obligations, cloud switching",
        "GDPR: enforcement, procedural rules, guidance relevant to the business",
        "Data Governance Act and European data spaces",
    ],
    "Online platforms and e-commerce": [
        "Digital Services Act (DSA): obligations for online platforms, delegated acts",
        "Digital Markets Act (DMA): gatekeeper obligations and their review",
        "Consumer protection online (unfair commercial practices, Digital Fairness initiative)",
    ],
    "Telecoms and connectivity": [
        "European Electronic Communications Code and the Digital Networks Act initiative",
        "Gigabit Infrastructure Act: network rollout rules",
        "Radio spectrum policy and satellite connectivity",
    ],
    "Financial services and fintech": [
        "DORA: ICT risk management and third-party provider oversight",
        "Payments (PSD3 and the Payment Services Regulation), instant payments, digital euro",
        "MiCA: crypto-asset service providers",
        "Anti-money laundering package and AMLA",
    ],
    "Energy and climate": [
        "EU Emissions Trading System (ETS and ETS2)",
        "Renewable Energy Directive and Energy Efficiency Directive",
        "Carbon Border Adjustment Mechanism (CBAM)",
        "Electricity market design and grid rules",
    ],
    "Sustainability reporting and due diligence": [
        "Corporate Sustainability Reporting Directive (CSRD) and reporting standards",
        "Corporate Sustainability Due Diligence Directive (CSDDD)",
        "EU Taxonomy and the simplification (omnibus) packages",
    ],
    "Health and pharma": [
        "European Health Data Space (EHDS): primary and secondary use of health data",
        "EU pharmaceutical package",
        "Medical devices rules (MDR, IVDR)",
    ],
    "Transport and automotive": [
        "CO2 standards for cars, vans and trucks",
        "Vehicle type-approval, including connected-vehicle and software rules",
        "Rail, aviation and maritime rules relevant to the business",
    ],
    "Food and agriculture": [
        "Common Agricultural Policy (CAP)",
        "Food labelling and food safety rules",
        "Packaging and Packaging Waste Regulation (PPWR)",
    ],
    "Products, chemicals and circular economy": [
        "Ecodesign for Sustainable Products Regulation (ESPR) and the digital product passport",
        "REACH and chemicals rules",
        "Product liability and general product safety rules",
    ],
    "Public procurement and EU funding": [
        "Public procurement directives and their revision",
        "EU funding programmes relevant to the business (e.g. Horizon Europe, Competitiveness Fund)",
        "State aid rules",
    ],
    "Employment and social": [
        "Platform Work Directive",
        "Pay Transparency Directive",
        "Health and safety at work rules",
    ],
}

INDIVIDUAL_TOPICS: dict[str, list[str]] = {
    "Privacy and online rights": [
        "GDPR and data protection rights",
        "Digital Services Act: what online platforms must do for users",
        "Rules on scanning private messages for child sexual abuse material (CSAM regulation)",
    ],
    "Consumer rights": [
        "Consumer protection online (unfair practices, subscriptions, Digital Fairness initiative)",
        "Right to repair and product durability",
        "Air and rail passenger rights",
    ],
    "Climate and environment": [
        "EU climate targets and the European Climate Law",
        "Nature restoration and biodiversity",
        "Air and water quality rules",
    ],
    "Health": [
        "European Health Data Space: access to and use of your health data",
        "Medicines availability and the pharmaceutical package",
    ],
    "Work and social rights": [
        "Platform Work Directive",
        "Pay transparency and equal pay",
        "Minimum wages and working conditions",
    ],
    "Education, youth and mobility": [
        "Erasmus+ and EU youth programmes",
        "Recognition of qualifications and studying abroad",
        "Border systems for travellers (EES, ETIAS)",
    ],
    "Money and banking": [
        "Digital euro",
        "Payment services and fraud protection (PSD3, Payment Services Regulation)",
    ],
    "Democracy and rule of law": [
        "European Democracy Shield and rules against disinformation",
        "Rule of law reports and procedures",
        "Transparency of political advertising",
    ],
    "AI and technology": [
        "AI Act: banned practices, transparency, citizens' rights",
        "Online safety of minors",
    ],
}

INDIVIDUAL_URGENCY = {
    "act_now": "An open Have Your Say consultation or call for evidence on an interest above that closes within the "
               "next 14 days: the person can still send feedback.",
    "this_month": "A decision step coming up in the next weeks (Parliament vote, Council position, final adoption) "
                  "on an interest above, worth following or contacting an MEP about.",
    "monitor": "Relevant but early-stage, informational, or no way to take part yet.",
}


class OnboardingError(ValueError):
    """An answer the profile cannot be built from; the message is shown to the user."""


def catalogue(user_type: str) -> dict[str, list[str]]:
    return BUSINESS_SECTORS if user_type == "business" else INDIVIDUAL_TOPICS


def validate_days(days: list[str]) -> list[str]:
    bad = [d for d in days if d not in DAYS]
    if bad:
        raise OnboardingError(f"Unknown day(s): {', '.join(bad)}. Pick from {', '.join(DAYS)}.")
    if not days:
        raise OnboardingError("Pick at least one alert day.")
    if len(days) > MAX_ALERT_DAYS:
        raise OnboardingError(f"Pick at most {MAX_ALERT_DAYS} alert days a week.")
    return [d for d in DAYS if d in days]  # keep week order, drop duplicates


def _clean(lines: list[str]) -> list[str]:
    return list(dict.fromkeys(s.strip() for s in lines if s and s.strip()))


def build_profile(answers: dict) -> dict:
    """answers keys: user_type, name, country, org_type + size + facts (business) or role (individual),
    about (optional free text), sectors (catalogue keys), interests (named files, already edited),
    exclusions (catalogue keys to leave out), not_interested_in (optional free text), alert_days."""
    user_type = answers.get("user_type")
    if user_type not in USER_TYPES:
        raise OnboardingError("Choose whether this is for an organisation or for yourself.")
    name = (answers.get("name") or "").strip()
    if not name:
        raise OnboardingError("Give a name." if user_type == "individual" else "Give the organisation's name.")
    interests = _clean(answers.get("interests") or [])
    if not interests:
        raise OnboardingError("Pick or write at least one EU policy interest.")
    days = validate_days(list(answers.get("alert_days") or []))
    country = (answers.get("country") or "").strip()
    about = " ".join((answers.get("about") or "").split())
    where = f", based in {country}" if country else ""

    if user_type == "business":
        org_type = answers.get("org_type") or ORG_TYPES[0]
        size = answers.get("size")
        facts = " ".join(BUSINESS_FACTS[f] for f in answers.get("facts") or [] if f in BUSINESS_FACTS)
        head = org_type + (f" ({size.split(' (')[0].lower()} size)" if size else "")
        description = " ".join(x for x in (f"{head}{where}.", facts, about) if x)
        urgency = DEFAULT_URGENCY
    else:
        role = answers.get("role") or INDIVIDUAL_ROLES[0]
        description = (f"An individual{where} ({role.lower()}) who follows EU policy to understand it and take part, "
                       f"mainly through public consultations. Not a company: no compliance obligations. {about}").strip()
        urgency = INDIVIDUAL_URGENCY

    sectors = [s for s in (answers.get("sectors") or []) if s in catalogue(user_type)]
    profile = {
        "name": name,
        "enabled": True,
        "user_type": user_type,
        "alert_days": days,
        "onboarded": f"onboarding form on {date.today().isoformat()}"
                     + (f" (picked: {', '.join(sectors)})" if sectors else ""),
        "description": description,
        "policy_interests": interests,
    }
    excluded = [x for x in (answers.get("exclusions") or []) if x in catalogue(user_type) and x not in sectors]
    typed = " ".join((answers.get("not_interested_in") or "").split())
    not_interested = " ".join(x for x in ((", ".join(excluded) + ".") if excluded else "", typed) if x)
    if not_interested:
        profile["not_interested_in"] = not_interested
    profile["urgency_guide"] = urgency
    return profile


# ---- schedule ---------------------------------------------------------------------------------

def alert_days(profile: dict) -> list[str]:
    """Profiles written before onboarding existed have no alert_days: they keep the Friday brief."""
    return [d for d in DAYS if d in (profile.get("alert_days") or DEFAULT_ALERT_DAYS)]


def is_due(profile: dict, today: date) -> bool:
    return today.weekday() < len(DAYS) and DAYS[today.weekday()] in alert_days(profile)


def window_days(profile: dict, today: date) -> int:
    """How many days the brief written today covers: back to the day after the previous alert day.
    One alert day a week -> 7 days, as before; Mon+Thu -> Thursday covers 3 days, Monday 4."""
    days = [DAYS.index(d) for d in alert_days(profile)]
    wd = today.weekday()
    earlier = [d for d in days if d < wd]
    prev = max(earlier) if earlier else max(days) - 7
    return wd - prev


# ---- saving -------------------------------------------------------------------------------------

def save_profile(profile: dict, client_id: str | None = None, overwrite: bool = False):
    """Write config/clients/<id>.yaml. Never replaces an existing profile unless asked:
    a reviewed profile is worth more than a new form answer."""
    import yaml

    from . import clients

    clients.CLIENTS.mkdir(parents=True, exist_ok=True)
    path = clients.CLIENTS / f"{client_id or clients.slug(profile['name'])}.yaml"
    if path.exists() and not overwrite:
        raise OnboardingError(f"{path.name} already exists. Choose another id, or tick 'replace it'.")
    header = ("# Created with the onboarding form (app/onboarding.py). Edit freely: every verdict for this\n"
              "# profile depends on policy_interests. alert_days = weekdays the brief is written (max 3).\n")
    path.write_text(header + yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=110),
                    encoding="utf-8")
    return path
