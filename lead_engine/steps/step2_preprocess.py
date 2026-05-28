import logging
from datetime import date

logger = logging.getLogger(__name__)

POSTGRAD_KEYWORDS = ["mba", "m.b.a", "master", "phd", "ph.d", "doctorate", "graduate school", "law school"]
HIGHSCHOOL_KEYWORDS = ["high school", "secondary school", "k-12", "prep school"]


def _is_undergrad(edu: dict) -> bool:
    degree = str(edu.get("degreeName", "") or edu.get("degree", "") or "").lower()
    field = str(edu.get("fieldOfStudy", "") or "").lower()
    school = str(edu.get("schoolName", "") or "").lower()

    for kw in POSTGRAD_KEYWORDS:
        if kw in degree or kw in field:
            return False
    for kw in HIGHSCHOOL_KEYWORDS:
        if kw in school:
            return False
    return True


def _estimate_age(education: list) -> tuple:
    if not education:
        return None, None

    current_year = date.today().year
    best_year = None

    for edu in education:
        if not _is_undergrad(edu):
            continue

        ended = edu.get("endedOn") or edu.get("end") or {}
        year = None
        if isinstance(ended, dict):
            year = ended.get("year")
        elif isinstance(ended, int):
            year = ended
        elif isinstance(ended, str):
            try:
                year = int(ended[:4])
            except (ValueError, TypeError):
                pass

        if year and 1960 <= year <= current_year:
            if best_year is None or year < best_year:
                best_year = year

    if best_year is None:
        return None, None

    estimated_age = (current_year - best_year) + 22
    return best_year, estimated_age


def _extract_current_position(positions: list) -> tuple:
    if not positions:
        return "", "", ""
    for pos in positions:
        if pos.get("current") or not pos.get("endedOn"):
            return (
                str(pos.get("title") or ""),
                str(pos.get("companyName") or pos.get("company") or ""),
                str(pos.get("description") or ""),
            )
    # Fallback: first position
    first = positions[0]
    return (
        str(first.get("title") or ""),
        str(first.get("companyName") or first.get("company") or ""),
        str(first.get("description") or ""),
    )


def _clean_profile(raw: dict) -> dict | None:
    profile_url = (
        raw.get("publicUrl") or raw.get("profileUrl") or raw.get("profile_url") or ""
    ).strip()
    if not profile_url:
        logger.warning("Skipping profile with no URL: %s", raw.get("fullName", "(unknown)"))
        return None

    # "positions" is the full history; "currentPositions" is also present in this actor's output
    positions = raw.get("positions") or raw.get("currentPositions") or raw.get("experience") or []
    education = raw.get("educations") or raw.get("education") or []
    languages = raw.get("languages") or []
    skills_raw = raw.get("skills") or []

    job_title, company_name, current_desc = _extract_current_position(positions)
    # Top-level fields as fallback if positions array didn't yield values
    if not job_title:
        job_title = str(raw.get("jobTitle") or raw.get("headline") or "").strip()
    if not company_name:
        company_name = str(raw.get("companyName") or "").strip()

    ug_year, estimated_age = _estimate_age(education)

    # Normalise languages to list of strings
    if languages and isinstance(languages[0], dict):
        languages = [l.get("name", "") for l in languages if l.get("name")]

    # Normalise skills to list of strings
    if skills_raw and isinstance(skills_raw[0], dict):
        skills = [s.get("name", "") for s in skills_raw if s.get("name")]
    else:
        skills = [str(s) for s in skills_raw if s]

    # Extract school names only from education for LLM context
    edu_school_names = [
        str(e.get("schoolName") or e.get("school") or "")
        for e in education
        if e.get("schoolName") or e.get("school")
    ]

    connections_raw = raw.get("numOfConnections") or raw.get("connections") or raw.get("connectionsCount") or 0
    try:
        connections = int(connections_raw)
    except (ValueError, TypeError):
        connections = 0

    return {
        "full_name": str(raw.get("fullName") or raw.get("full_name") or "").strip(),
        "profile_url": profile_url,
        "location": str(raw.get("location") or raw.get("geoLocation") or "").strip(),
        "job_title": job_title,
        "company_name": company_name,
        "industry": str(raw.get("industry") or "").strip(),
        "connections": connections,
        "languages": languages,
        "skills": skills,
        "ug_school_name": edu_school_names[0] if edu_school_names else "",
        "ug_graduation_year": ug_year,
        "estimated_age": estimated_age,
        "raw_education": education,
        "raw_summary": str(raw.get("summary") or raw.get("about") or "").strip(),
        "current_position_description": current_desc,
        # Contact data returned directly by the Apify actor
        "scraper_email": str(raw.get("primaryEmail") or "").strip(),
        "scraper_phone": str(raw.get("mobileNumber") or "").strip(),
    }


def run(raw_profiles: list) -> list:
    logger.info("[Step 2] Preprocessing %d raw profiles.", len(raw_profiles))
    cleaned = []
    skipped = 0

    for raw in raw_profiles:
        profile = _clean_profile(raw)
        if profile is None:
            skipped += 1
            continue
        cleaned.append(profile)

    logger.info(
        "[Step 2] Preprocessing complete. %d valid profiles, %d skipped.",
        len(cleaned), skipped,
    )
    return cleaned
