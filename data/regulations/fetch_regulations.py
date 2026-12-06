"""
Automated Official .gov Regulation Fetcher (Hardened Approaches 1 & 2)
- Approach 1: Official eCFR Renderer REST API (https://www.ecfr.gov/api/renderer/v1/...)
- Approach 2: Targeted official .gov pages & statutes (cga.ct.gov, fda.gov, sba.gov)
Hardened Checks:
1. Rejects HTTP >= 400.
2. Rejects Soft-404s & Bot-Challenge pages by inspecting <title> and HTML body.
3. Enforces minimum extracted legal text length (>= 1,200 chars) and keyword relevance.

Run:
    uv run "project/GenAI Class Project/data/regulations/fetch_regulations.py"
"""

import html
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import requests

REG_DIR = Path(__file__).resolve().parent

SOFT_404_PATTERNS = (
    "404 error",
    "404 not found",
    "page not found",
    "page is no longer here",
    "cannot be found",
    "url is invalid",
    "just a moment...",
    "client challenge",
    "attention required! | cloudflare",
)

SOURCES = [
    # -----------------------------------------------------------------------
    # 1. RESTAURANTS / FOOD SERVICE
    # -----------------------------------------------------------------------
    {
        "folder": "restaurants",
        "filename": "gov_ct_dph_food_protection_program.md",
        "title": "Connecticut Public Health & Retail Food Code Statutes (C.G.S. Ch. 368a, §§ 19a-36g to 19a-36o)",
        "official_url": "https://www.cga.ct.gov/current/pub/chap_368a.htm",
        "fetch_url": "https://www.cga.ct.gov/current/pub/chap_368a.htm",
        "method": "Targeted .gov Statute",
        "keywords": ["health", "food", "commissioner", "inspection"],
        "summary": "Connecticut statutory authority adopting the FDA Food Code, Class 1-4 food establishment inspections, Certified Food Protection Managers, and local health enforcement.",
    },
    {
        "folder": "restaurants",
        "filename": "gov_ct_drs_business_and_meals_tax.md",
        "title": "Connecticut Sales, Use & Prepared Meals Tax Act (C.G.S. Chapter 219)",
        "official_url": "https://www.cga.ct.gov/current/pub/chap_219.htm",
        "fetch_url": "https://www.cga.ct.gov/current/pub/chap_219.htm",
        "method": "Targeted .gov Statute",
        "keywords": ["tax", "sales", "meals", "permit"],
        "summary": "Connecticut statutory rules requiring seller's tax permits, 6.35% base sales tax plus 1% prepared meals and beverages tax (7.35% total), and filing penalties.",
    },
    {
        "folder": "restaurants",
        "filename": "gov_fda_food_code_2022_overview.md",
        "title": "FDA Food Code 2022 Standards & Allergen Compliance",
        "official_url": "https://www.fda.gov/food/fda-food-code/food-code-2022",
        "fetch_url": "https://www.fda.gov/food/fda-food-code/food-code-2022",
        "method": "Targeted .gov Page",
        "keywords": ["food code", "fda", "allergen", "safety"],
        "summary": "Federal FDA Food Code baseline for cold/hot TCS holding temperatures, Person-in-Charge certification, and major food allergen disclosures.",
    },
    {
        "folder": "restaurants",
        "filename": "ecfr_29_cfr_570_youth_kitchen_safety.md",
        "title": "DOL Hazardous Occupations & Commercial Kitchen Equipment Rules (29 CFR Part 570 Subpart C)",
        "official_url": "https://www.ecfr.gov/current/title-29/subtitle-B/chapter-V/subchapter-A/part-570/subpart-C",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-29?part=570&subpart=C",
        "method": "Official eCFR API",
        "keywords": ["minors", "cooking", "baking", "food"],
        "summary": "Federal Child Labor regulations governing teen workers, permissible kitchen duties, and prohibited bakery/meat-slicer/power machinery operation.",
    },
    # -----------------------------------------------------------------------
    # 2. BOUTIQUE FITNESS STUDIO
    # -----------------------------------------------------------------------
    {
        "folder": "fitness",
        "filename": "gov_ct_cga_health_club_act_ch420.md",
        "title": "Connecticut Health Club Act (C.G.S. Chapter 420, §§ 21a-216 to 21a-227)",
        "official_url": "https://www.cga.ct.gov/current/pub/chap_420.htm",
        "fetch_url": "https://www.cga.ct.gov/current/pub/chap_420.htm",
        "method": "Targeted .gov Statute",
        "keywords": ["health club", "contract", "guaranty", "license"],
        "summary": "Full statutory text of the CT Health Club Act covering DCP licensing, 3-day cancellation rights, pre-sale escrow, AED mandates, and the Guaranty Fund.",
    },
    {
        "folder": "fitness",
        "filename": "ecfr_29_cfr_1910_95_noise_exposure.md",
        "title": "OSHA Occupational Noise Exposure Standard (29 CFR § 1910.95)",
        "official_url": "https://www.ecfr.gov/current/title-29/subtitle-B/chapter-XVII/part-1910/subpart-G/section-1910.95",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-29?part=1910&section=1910.95",
        "method": "Official eCFR API",
        "keywords": ["noise", "decibels", "hearing", "sound"],
        "summary": "Federal OSHA permissible noise exposure limits (85 dBA action level / 90 dBA PEL) relevant to studios hosting loud live-DJ indoor cycling classes.",
    },
    {
        "folder": "fitness",
        "filename": "ecfr_28_cfr_36_ada_accessibility.md",
        "title": "DOJ ADA Title III Public Accommodations & Exercise Facility Access (28 CFR Part 36 Subpart C)",
        "official_url": "https://www.ecfr.gov/current/title-28/chapter-I/part-36/subpart-C",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-28?part=36&subpart=C",
        "method": "Official eCFR API",
        "keywords": ["disability", "accommodations", "accessible", "facility"],
        "summary": "Federal Americans with Disabilities Act nondiscrimination rules requiring accessible routes, locker rooms, and equal participation in fitness studios.",
    },
    {
        "folder": "fitness",
        "filename": "gov_sba_apply_licenses_permits.md",
        "title": "SBA Guide: Federal & State Business Licenses and Permits",
        "official_url": "https://www.sba.gov/business-guide/launch-your-business/apply-licenses-permits",
        "fetch_url": "https://www.sba.gov/business-guide/launch-your-business/apply-licenses-permits",
        "method": "Targeted .gov Page",
        "keywords": ["licenses", "permits", "state", "federal"],
        "summary": "U.S. Small Business Administration checklist for federal, state, and municipal operating permits, zoning approvals, and tax registrations.",
    },
    # -----------------------------------------------------------------------
    # 3. CONSUMER SUBSCRIPTION / MEAL KITS
    # -----------------------------------------------------------------------
    {
        "folder": "mealkits",
        "filename": "ecfr_16_cfr_425_negative_option_rule.md",
        "title": "FTC Negative Option & Recurring Subscriptions Rule (16 CFR Part 425)",
        "official_url": "https://www.ecfr.gov/current/title-16/chapter-I/subchapter-D/part-425",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-16?part=425",
        "method": "Official eCFR API",
        "keywords": ["negative option", "seller", "subscription", "cancel"],
        "summary": "Federal Trade Commission rules governing prenotification negative option plans, clear pre-billing disclosures, and cancellation protections.",
    },
    {
        "folder": "mealkits",
        "filename": "gov_ct_cga_automatic_renewal_ch743.md",
        "title": "Connecticut Consumer Protection & Automatic Renewal Statutes (C.G.S. Ch. 743)",
        "official_url": "https://www.cga.ct.gov/current/pub/chap_743.htm",
        "fetch_url": "https://www.cga.ct.gov/current/pub/chap_743.htm",
        "method": "Targeted .gov Statute",
        "keywords": ["renewal", "consumer", "contract", "notice"],
        "summary": "Connecticut statutory disclosure and cancellation obligations for consumer contracts containing automatic renewal clauses (C.G.S. § 42-126b).",
    },
    {
        "folder": "mealkits",
        "filename": "ecfr_21_cfr_1_fsma_sanitary_transport.md",
        "title": "FDA FSMA Sanitary Transportation of Food (21 CFR Part 1 Subpart O)",
        "official_url": "https://www.ecfr.gov/current/title-21/chapter-I/subchapter-A/part-1/subpart-O",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-21?part=1&subpart=O",
        "method": "Official eCFR API",
        "keywords": ["transportation", "temperature", "sanitary", "food"],
        "summary": "Federal FDA Food Safety Modernization Act temperature-control, sanitation, and carrier recordkeeping rules for perishable food transit.",
    },
    {
        "folder": "mealkits",
        "filename": "ecfr_7_cfr_205_100_usda_organic.md",
        "title": "USDA National Organic Program Handler Certification (7 CFR § 205.100)",
        "official_url": "https://www.ecfr.gov/current/title-7/subtitle-B/chapter-I/subchapter-M/part-205/subpart-B/section-205.100",
        "fetch_url": "https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-7?part=205&section=205.100",
        "method": "Official eCFR API",
        "keywords": ["organic", "certified", "handling", "operation"],
        "summary": "Federal USDA National Organic Program mandate requiring handler certification before repacking, portioning, or selling products labeled organic.",
    },
    {
        "folder": "mealkits",
        "filename": "gov_fda_falcpa_allergen_labeling.md",
        "title": "FDA Food Allergen Labeling (FALCPA & FASTER Act)",
        "official_url": "https://www.fda.gov/food/food-allergensgluten-free-guidance-documents-regulatory-information/food-allergen-labeling-and-consumer-protection-act-2004-falcpa",
        "fetch_url": "https://www.fda.gov/food/food-allergensgluten-free-guidance-documents-regulatory-information/food-allergen-labeling-and-consumer-protection-act-2004-falcpa",
        "method": "Targeted .gov Page",
        "keywords": ["allergen", "labeling", "food", "falcpa"],
        "summary": "Federal FDA statutory labeling rules requiring plain-English disclosure of all 9 major food allergens (including sesame) on packaged foods.",
    },
]


def _fetch_and_validate_html(url: str, official_url: str) -> str:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    raw = ""
    try:
        r = requests.get(url, timeout=18, headers=headers)
        r.raise_for_status()
        raw = r.text
    except Exception:
        ps = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"$r = Invoke-WebRequest -UseBasicParsing -Uri '{url}' -TimeoutSec 18; if ($r.StatusCode -ge 400) {{ exit 1 }}; $r.Content",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        if ps.returncode != 0 or not ps.stdout:
            raise RuntimeError(f"Failed to fetch {url}")
        raw = ps.stdout

    # Hardened Soft-404 & Bot-Challenge check on <title> and head snippet
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.I | re.S)
    title = re.sub(r"\s+", " ", title_m.group(1)).strip().lower() if title_m else ""
    head_snip = raw[:12000].lower()
    for pat in SOFT_404_PATTERNS:
        if pat in title or (pat in head_snip and len(raw) < 60000):
            raise ValueError(f"Soft-404 or bot-challenge detected ({pat!r}) at {url} (title={title!r})")

    # If fetch_url was an eCFR API endpoint, also verify official_url itself doesn't soft-404!
    if official_url != url:
        r2 = requests.get(official_url, timeout=15, headers=headers)
        r2.raise_for_status()
        t2_m = re.search(r"<title[^>]*>(.*?)</title>", r2.text, flags=re.I | re.S)
        t2 = re.sub(r"\s+", " ", t2_m.group(1)).strip().lower() if t2_m else ""
        for pat in SOFT_404_PATTERNS:
            if pat in t2:
                raise ValueError(f"Official URL soft-404 ({pat!r}): {official_url}")

    return raw


def _html_to_clean_text(raw_html: str) -> str:
    cleaned = re.sub(r"<(script|style|nav|footer|header|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    cleaned = re.sub(r"</?(h[1-6]|p|li|tr|div|section|br)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = []
    seen_recent = set()
    for line in cleaned.splitlines():
        norm = re.sub(r"\s+", " ", line).strip()
        if len(norm) < 25:
            continue
        low = norm.lower()
        if any(skip in low for skip in ("skip to main content", "cookie", "official website of the united states", "javascript is disabled", "browser does not support")):
            continue
        if norm in seen_recent:
            continue
        seen_recent.add(norm)
        lines.append(norm)
    return "\n".join(lines)


def _chunk_into_sections(clean_text: str, title: str, max_chars: int = 9800) -> list[str]:
    # Skip boilerplate table-of-contents lines on huge CT chapter pages by finding first "Sec." if present
    sec_idx = clean_text.find("Sec. ")
    if sec_idx > 400 and len(clean_text) - sec_idx > 2500:
        clean_text = clean_text[sec_idx:]
    trimmed = clean_text[:max_chars]
    lines = trimmed.splitlines()
    chunks = []
    cur = []
    cur_len = 0
    page = 1
    for ln in lines:
        cur.append(ln)
        cur_len += len(ln)
        if cur_len >= 1800:
            chunks.append(f"## Section {page}: Official Excerpt {page} (Page {page})\n" + "\n\n".join(cur))
            cur = []
            cur_len = 0
            page += 1
    if cur:
        chunks.append(f"## Section {page}: Official Excerpt {page} (Page {page})\n" + "\n\n".join(cur))
    return chunks


def main():
    fetched_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    manifest_rows = []

    for item in SOURCES:
        sub_dir = REG_DIR / item["folder"]
        sub_dir.mkdir(parents=True, exist_ok=True)
        out_path = sub_dir / item["filename"]

        raw_html = _fetch_and_validate_html(item["fetch_url"], item["official_url"])
        clean_text = _html_to_clean_text(raw_html)

        # Enforce substantive length & keyword relevance
        if len(clean_text) < 1200:
            raise ValueError(f"Insufficient content ({len(clean_text)} chars) extracted from {item['fetch_url']}")
        low_clean = clean_text.lower()
        matched_kw = [kw for kw in item["keywords"] if kw in low_clean]
        if len(matched_kw) < 2:
            raise ValueError(f"Relevance check failed for {item['filename']}: matched only {matched_kw}")

        sections = _chunk_into_sections(clean_text, item["title"])
        doc = (
            f"# {item['title']}\n"
            f"Source Method: {item['method']} (Verified & Fetched {fetched_ts})\n"
            f"Official URL: {item['official_url']}\n\n"
            f"## Section 0: Summary (Page 1)\n{item['summary']}\n\n"
            + "\n\n".join(sections)
            + "\n"
        )
        out_path.write_text(doc, encoding="utf-8")
        manifest_rows.append((item["folder"], item["filename"], item["method"], item["official_url"], item["summary"]))
        print(f"[VERIFIED] {item['folder']}/{item['filename']} ({len(sections)} sections, {len(doc)} chars, kw={matched_kw})")

    lines = [
        "# Regulation Sources (Task 06 & Hardened .gov Corpus)",
        "",
        "Official `.gov` regulations and statutory guides organized by demo industry, verified against HTTP errors, soft-404 pages, bot challenges, and keyword relevance.",
        "",
        "| Industry Folder | File | Retrieval Method | Official `.gov` URL | Summary |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for folder, fname, method, url, summ in manifest_rows:
        lines.append(f"| `{folder}/` | `{fname}` | {method} | {url} | {summ} |")
    lines.extend([
        "",
        "### Curated Core Compliance Guides",
        "- `ct_restaurant_food_code.md` — Concise CT Food Code Class 1-4, CFPM, Plan Review & allergen quick reference (`https://portal.ct.gov/dph/food-protection-program/food-protection-program`).",
        "- `ct_fitness_studio_regulations.md` — Concise CT Health Club Act, 3-day cancel, Guaranty Fund & Hanks waiver quick reference (`https://www.cga.ct.gov/current/pub/chap_420.htm`).",
        "- `subscription_mealkit_regulations.md` — Concise FTC ROSCA, Negative Option, FSMA & CT Commissary quick reference (`https://www.law.cornell.edu/uscode/text/15/8403`).",
    ])
    (REG_DIR / "Regulation sources.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote verified Regulation sources.md ({len(manifest_rows)} automated + 3 curated guides)")


if __name__ == "__main__":
    main()
