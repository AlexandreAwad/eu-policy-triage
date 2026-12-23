"""Onboarding form: answers in, config/clients/<id>.yaml out.

    pip install -r requirements-ui.txt
    streamlit run app/onboarding.py

Run it from the repository root. It writes the profile file locally; commit and push it
for the scheduled job to use it. All the rules live in src/triage/onboarding.py.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import streamlit as st
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from triage import onboarding as ob  # noqa: E402
from triage.clients import for_prompt, slug  # noqa: E402

st.set_page_config(page_title="EU Policy Triage: set up alerts", page_icon="🇪🇺")
st.title("Set up your EU policy alerts")
st.caption("Every item in your brief comes from an official EU source and links to it.")

# 1. Who is it for -------------------------------------------------------------------------------
st.header("1. Who are these alerts for?")
who = st.radio("Who are these alerts for?", ["An organisation", "Myself"], horizontal=True,
               label_visibility="collapsed",
               captions=["Company, association, NGO, or a client you advise",
                         "Follow the EU topics you care about and know when you can have a say"])
user_type = "business" if who == "An organisation" else "individual"

# 2. About ---------------------------------------------------------------------------------------
st.header("2. About " + ("the organisation" if user_type == "business" else "you"))
answers: dict = {"user_type": user_type}


def other_box(label: str, key: str, placeholder: str = "") -> str:
    """Tick boxes cover the usual answers; free text only opens when 'Other' is ticked."""
    if st.checkbox(label, key=f"other:{key}"):
        return st.text_area(label, key=f"text:{key}", placeholder=placeholder, label_visibility="collapsed")
    return ""


if user_type == "business":
    answers["name"] = st.text_input("Organisation name")
    c1, c2 = st.columns(2)
    answers["org_type"] = c1.selectbox("Type", ob.ORG_TYPES)
    answers["size"] = c2.selectbox("Size", ob.SIZES, index=None, placeholder="Choose (optional)")
    answers["country"] = st.selectbox("Country of headquarters", ob.COUNTRIES, index=None,
                                      placeholder="Choose (optional)")
    st.write("Tick what applies (these change which EU rules matter):")
    cols = st.columns(2)
    answers["facts"] = [f for n, f in enumerate(ob.BUSINESS_FACTS)
                        if cols[n % 2].checkbox(f, key=f"fact:{f}")]
    answers["about"] = other_box("Other: describe something else", "about",
                                 "e.g. Builds offshore wind farms in the North Sea.")
    with st.expander("Or start from a document (annual report, client brief)"):
        st.write("The model reads the PDF and suggests a description and EU files. You still review everything "
                 "below. Needs an LLM key in your environment (e.g. GEMINI_API_KEY).")
        pdf = st.file_uploader("PDF about the organisation", type=["pdf"])
        if pdf and st.button("Draft from this document"):
            from triage.classifier import generate
            from triage.clients import draft_profile

            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / pdf.name
                path.write_bytes(pdf.getvalue())
                try:
                    with st.spinner("Reading the document..."):
                        st.session_state["draft"] = draft_profile(path, generate)
                except Exception as e:  # noqa: BLE001 - show any provider or PDF error to the user
                    st.error(f"Could not draft a profile: {e}")
    draft = st.session_state.get("draft")
    if draft:
        st.info(f"Suggested from the document: **{draft['name']}**. {draft['description']}")
        if not answers["about"]:
            answers["about"] = draft["description"]
else:
    answers["name"] = st.text_input("Your name (or a nickname)")
    answers["role"] = st.selectbox("Which describes you best?", ob.INDIVIDUAL_ROLES)
    answers["country"] = st.selectbox("Country you live in", ob.COUNTRIES, index=None,
                                      placeholder="Choose (optional)")
    answers["about"] = other_box("Other: anything else that shapes what you follow", "about")
    draft = None

# 3. Interests -----------------------------------------------------------------------------------
cat = ob.catalogue(user_type)
st.header("3. " + ("Sectors affected by EU regulation" if user_type == "business" else "Topics you care about"))
answers["sectors"] = st.multiselect("Pick all that apply", list(cat))
picked: list[str] = []
if draft:
    st.subheader("From your document")
    picked += [f for f in draft["policy_interests"] if st.checkbox(f, value=True, key=f"draft:{f}")]
for sector in answers["sectors"]:
    st.subheader(sector)
    picked += [f for f in cat[sector] if st.checkbox(f, value=True, key=f"{sector}:{f}")]
extra = other_box("Other: add EU files or angles of your own", "interests",
                  "One per line, e.g. Cyber Resilience Act: vulnerability reporting deadlines")
answers["interests"] = picked + extra.splitlines()

st.subheader("Leave out")
st.caption("Ticked areas are dropped from your brief. Nothing is pre-ticked: an excluded area can hide an "
           "indirect effect (e.g. a health rule that applies to software makers).")
rest = [c for c in cat if c not in answers["sectors"]]
cols = st.columns(2)
answers["exclusions"] = [c for n, c in enumerate(rest) if cols[n % 2].checkbox(c, key=f"excl:{c}")]
answers["not_interested_in"] = other_box("Other: something else to leave out", "exclude")
if draft and not answers["not_interested_in"]:
    answers["not_interested_in"] = draft["not_interested_in"]

# 4. Alert days ----------------------------------------------------------------------------------
st.header("4. When do you want your brief?")
labels = [ob.DAY_NAMES[d] for d in ob.DAYS]
chosen = st.multiselect(f"Up to {ob.MAX_ALERT_DAYS} days a week, around 08:00 CET", labels, default=["Friday"],
                        max_selections=ob.MAX_ALERT_DAYS)
answers["alert_days"] = [d for d in ob.DAYS if ob.DAY_NAMES[d] in chosen]
if len(chosen) > 1:
    st.caption("Each brief covers what was published since the previous one.")

# 5. Review and save -----------------------------------------------------------------------------
st.header("5. Review")
try:
    profile = ob.build_profile(answers)
except ob.OnboardingError as e:
    st.warning(str(e))
    st.stop()

if user_type == "individual":
    st.caption("Profiles for individuals are not covered by the accuracy evaluation yet (it was done for one "
               "business client), so treat the first briefs as a trial.")
st.write("This is exactly what the model reads when it decides whether an EU document matters to you:")
st.code(yaml.safe_dump(for_prompt(profile), sort_keys=False, allow_unicode=True, width=100), language="yaml")

client_id = st.text_input("File name (client id)", value=slug(profile["name"]))
overwrite = st.checkbox("A profile with this id exists: replace it",
                        value=False) if (Path("config/clients") / f"{client_id}.yaml").exists() else False
reviewed = st.checkbox("I have read this profile and the interests are right")
if st.button("Save profile", type="primary", disabled=not reviewed):
    try:
        path = ob.save_profile(profile, client_id, overwrite=overwrite)
    except ob.OnboardingError as e:
        st.error(str(e))
    else:
        days = ", ".join(ob.DAY_NAMES[d] for d in profile["alert_days"])
        st.success(f"Saved {path}. Commit and push it: from the next {days} run, the brief goes to "
                   f"briefs/{client_id}/.")
