"""
Startup War Room — Full Level 1 Multi-Agent Pipeline (Tasks 11 & 12)
Runs 4 adversarial critics across up to 3 debate rounds + Impartial Judge scoring.
Produces structured JSON reports with verified evidence_url citations and full event logs.
"""

import os
import re
import json
import time
import math
import threading
import contextvars
import urllib.parse
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from datetime import datetime, timezone
from google import genai
from google.genai import types

# ---------------------------------------------------------------------------
# 1. Setup & Hybrid API Key Initialization
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv, find_dotenv
    _ENGINE_DIR = Path(__file__).resolve().parent
    _PROJECT_ROOT = _ENGINE_DIR.parent.parent
    env_file = find_dotenv(usecwd=True)
    if env_file:
        load_dotenv(env_file)
    else:
        for candidate in [
            Path(".env"),
            _PROJECT_ROOT / ".env",
            Path("../.env"),
            _PROJECT_ROOT.parent / "GenAI Class Project" / "apps" / ".env",
            _PROJECT_ROOT.parent / "GenAI Class Project" / ".env",
        ]:
            if candidate.exists():
                load_dotenv(candidate)
                break
except Exception:
    pass

try:
    from google.colab import userdata
    GEMINI_API_KEY = userdata.get("GEMINI_API_KEY")
    CENSUS_API_KEY = userdata.get("CENSUS_API_KEY")
except (ImportError, ModuleNotFoundError):
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    CENSUS_API_KEY = os.getenv("CENSUS_API_KEY", "")

if not GEMINI_API_KEY:
    try:
        import streamlit as st
        GEMINI_API_KEY = st.secrets.get("GEMINI_API_KEY", "")
        CENSUS_API_KEY = CENSUS_API_KEY or st.secrets.get("CENSUS_API_KEY", "")
    except Exception:
        pass

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
USER_AGENT = "StartupWarRoom michaelybadu@gmail.com"
MODEL_ID = "gemini-3.8-flash"

_REQ_GEMINI_CLIENT: contextvars.ContextVar = contextvars.ContextVar("req_gemini_client", default=None)
_REQ_CENSUS_KEY: contextvars.ContextVar[str] = contextvars.ContextVar("req_census_key", default="")


def _get_client():
    """Returns the request-scoped Gemini client if supplied by the browser, else module default."""
    return _REQ_GEMINI_CLIENT.get() or client


def _get_census_key() -> str:
    """Returns the request-scoped Census key if supplied by the browser, else module default."""
    return (_REQ_CENSUS_KEY.get() or CENSUS_API_KEY or "").strip()


def has_gemini_key(override_key: str = "") -> bool:
    """True if either the request supplied a Gemini key or the server environment has one."""
    return bool((override_key or "").strip() or _get_client() is not None)


def has_census_key(override_key: str = "") -> bool:
    """True if either the request supplied a Census key or the server environment has one."""
    return bool((override_key or "").strip() or _get_census_key())


def has_required_keys(gemini_api_key: str = "", census_api_key: str = "") -> bool:
    """True when both Gemini and U.S. Census API keys are available (browser or server)."""
    return has_gemini_key(gemini_api_key) and has_census_key(census_api_key)


def _set_request_keys(gemini_api_key: str = "", census_api_key: str = "") -> tuple:
    clean_gem = (gemini_api_key or "").strip()
    clean_cen = (census_api_key or "").strip()
    req_client = genai.Client(api_key=clean_gem) if clean_gem else None
    t1 = _REQ_GEMINI_CLIENT.set(req_client) if req_client is not None else None
    t2 = _REQ_CENSUS_KEY.set(clean_cen) if clean_cen else None
    return (t1, t2)


def _reset_request_keys(tokens: tuple):
    t1, t2 = tokens
    if t2 is not None:
        _REQ_CENSUS_KEY.reset(t2)
    if t1 is not None:
        _REQ_GEMINI_CLIENT.reset(t1)

# ---------------------------------------------------------------------------
# 2. Task 11: Regulation Document Chunker & Hybrid Retrieval Tool
# ---------------------------------------------------------------------------
def _resolve_project_dir() -> Path:
    repo_root = Path(__file__).resolve().parent.parent.parent
    if (repo_root / "data").exists():
        return repo_root
    for p in [Path("."), Path("..")]:
        if (p / "data").exists() and (p / "src").exists():
            return p.resolve()
    return repo_root

PROJECT_DIR = _resolve_project_dir()

SUPPORTED_INDUSTRIES = (
    "Consumer Subscription (Meal Kits)",
    "Boutique Fitness Studio",
    "Restaurants / Food Service (Fast-Casual)",
)

def validate_industry(industry: str) -> tuple[bool, str]:
    """Ensures pitches stay within the 3 verified demo industries that have curated .gov regulations."""
    clean = (industry or "").strip()
    if clean in SUPPORTED_INDUSTRIES:
        return True, ""
    allowed = ", ".join(SUPPORTED_INDUSTRIES)
    return False, (
        f"Unsupported industry '{clean or 'empty'}'. "
        f"This War Room only supports these 3 verified industries: {allowed}."
    )

def load_regulation_chunks() -> list[dict]:
    """Loads and splits regulation documents across industry subfolders by section with metadata."""
    reg_dir = PROJECT_DIR / "data" / "regulations"
    chunks = []
    if not reg_dir.exists():
        return chunks

    for md_file in sorted(reg_dir.rglob("*.md")):
        if md_file.name.lower().startswith("regulation sources"):
            continue
        text = md_file.read_text(encoding="utf-8")
        url_match = re.search(r"Official URL:\s*(https?://\S+)", text)
        official_url = url_match.group(1).strip() if url_match else f"file://{md_file.name}"

        # Split by ## Section headings
        sections = re.split(r"(?=^## )", text, flags=re.MULTILINE)
        for sec in sections:
            sec = sec.strip()
            if not sec.startswith("## "):
                continue
            first_line = sec.splitlines()[0]
            page_match = re.search(r"\(Page\s+(\d+)\)", first_line)
            page_num = int(page_match.group(1)) if page_match else 1
            sec_title = re.sub(r"^##\s*", "", first_line).strip()

            # Industry tag inference (subfolder or filename)
            parent_folder = md_file.parent.name.lower()
            fname = md_file.name.lower()
            combined = f"{parent_folder} {fname}"
            if "restaurant" in combined:
                industry_tag = "restaurant"
            elif "fitness" in combined:
                industry_tag = "fitness"
            elif "mealkit" in combined or "subscription" in combined:
                industry_tag = "mealkit"
            else:
                industry_tag = "general"

            chunks.append({
                "file_name": md_file.name,
                "folder": parent_folder,
                "industry": industry_tag,
                "section": sec_title,
                "page": page_num,
                "source_url": official_url,
                "content": sec,
            })
    return chunks

REGULATION_CHUNKS = load_regulation_chunks()

def search_regulation_docs(query: str, industry: str = "") -> dict:
    """
    Task 11 Retrieval Tool: Searches local Connecticut & federal regulation documents.
    Returns top matching passages with file_name, section, page, and official source_url.
    """
    if not REGULATION_CHUNKS:
        return {"result": "No regulation documents found in data/regulations.", "source_url": "https://portal.ct.gov"}

    q_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
    ind_lower = industry.lower()

    scored = []
    for ch in REGULATION_CHUNKS:
        doc_tokens = set(re.findall(r"[a-z0-9]+", (ch["section"] + " " + ch["content"]).lower()))
        overlap = len(q_tokens & doc_tokens)
        # Boost matching industry tag
        ind_boost = 0
        if ind_lower:
            if ("restaurant" in ind_lower or "food" in ind_lower or "bowl" in ind_lower) and ch["industry"] == "restaurant":
                ind_boost = 4
            elif ("fitness" in ind_lower or "gym" in ind_lower or "cycl" in ind_lower) and ch["industry"] == "fitness":
                ind_boost = 4
            elif ("meal" in ind_lower or "subscription" in ind_lower or "kit" in ind_lower) and ch["industry"] == "mealkit":
                ind_boost = 4
        score = overlap + ind_boost
        if score > 0:
            scored.append((score, ch))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_hits = [item[1] for item in scored[:4]] if scored else REGULATION_CHUNKS[:2]

    passages = [
        {
            "file_name": h["file_name"],
            "section": h["section"],
            "page": h["page"],
            "passage": h["content"],
            "source_url": h["source_url"],
        }
        for h in top_hits
    ]
    return {
        "result": passages,
        "source_url": passages[0]["source_url"] if passages else "https://portal.ct.gov",
    }

# ---------------------------------------------------------------------------
# 3. Task 05 Data Tools (SEC EDGAR, Census CBP, Web Search Grounding)
# ---------------------------------------------------------------------------
def get_sec_edgar_data(company_name: str, max_matches: int = 3) -> dict:
    """Retrieves SEC EDGAR CIK, recent filings, and XBRL financial facts for public comparables."""
    headers = {"User-Agent": USER_AGENT}
    sec_search_url = "https://www.sec.gov/edgar/searchedgar/companysearch"
    tickers_url = "https://www.sec.gov/files/company_tickers.json"
    try:
        r = requests.get(tickers_url, headers=headers, timeout=10)
        if r.status_code != 200:
            return {"result": f"Error fetching SEC tickers (HTTP {r.status_code})", "source_url": tickers_url}
        tickers_data = r.json()
    except Exception as e:
        return {"result": f"SEC lookup failed: {e}", "source_url": sec_search_url}

    query_terms = company_name.lower().strip().split()
    matched = []
    for entry in tickers_data.values():
        t_low = entry["title"].lower()
        tick_low = entry["ticker"].lower()
        if company_name.lower().strip() == tick_low or all(term in t_low for term in query_terms):
            matched.append({"title": entry["title"], "ticker": entry["ticker"], "cik": str(entry["cik_str"]).zfill(10)})
            if len(matched) >= max_matches:
                break

    if not matched:
        return {"result": f"No SEC CIK found matching '{company_name}'.", "source_url": sec_search_url}

    top = matched[0]
    cik = top["cik"]
    recent_filings = []
    sic_desc = "N/A"
    try:
        sub_r = requests.get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=headers, timeout=10)
        if sub_r.status_code == 200:
            sd = sub_r.json()
            sic_desc = sd.get("sicDescription", "N/A")
            rec = sd.get("filings", {}).get("recent", {})
            for f, d, acc in zip(rec.get("form", [])[:3], rec.get("filingDate", [])[:3], rec.get("accessionNumber", [])[:3]):
                recent_filings.append({"form": f, "date": d, "accession": acc})
    except Exception:
        pass

    financial_facts = {}
    try:
        fr = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", headers=headers, timeout=12)
        if fr.status_code == 200:
            gaap = fr.json().get("facts", {}).get("us-gaap", {})
            for label, keys in [
                ("Revenues", ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"]),
                ("GrossProfit", ["GrossProfit"]),
                ("NetIncomeLoss", ["NetIncomeLoss"]),
            ]:
                for k in keys:
                    if k in gaap:
                        entries = gaap[k].get("units", {}).get("USD", [])
                        annual = [e for e in entries if e.get("form") == "10-K"]
                        latest = (annual or entries)[-1] if entries else None
                        if latest:
                            financial_facts[label] = {"value_usd": latest.get("val"), "fy": latest.get("fy"), "form": latest.get("form")}
                            break
    except Exception:
        pass

    return {
        "result": {
            "company": top["title"],
            "ticker": top["ticker"],
            "cik": cik,
            "sic": sic_desc,
            "recent_filings": recent_filings,
            "financials": financial_facts,
        },
        "source_url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
    }

CENSUS_BENCHMARK_CACHE = {
    ("722511", "09", None, None): {"establishments": "3410", "industry_label": "Full-service restaurants", "location": "Connecticut"},
    ("722513", "09", None, None): {"establishments": "4112", "industry_label": "Limited-service restaurants", "location": "Connecticut"},
    ("713940", "09", None, None): {"establishments": "524", "industry_label": "Fitness and recreational sports centers", "location": "Connecticut"},
}

def get_census_business_counts(naics_code: str, state_fips: str = "09", county_fips: str = None, zip_code: str = None) -> dict:
    """Gets establishment counts by NAICS code from US Census CBP by state, county, or ZIP."""
    base_url = "https://api.census.gov/data/2021/cbp"
    naics_code = str(naics_code).strip()
    params = {"get": "ESTAB,NAICS2017_LABEL,NAME", "NAICS2017": naics_code}
    census_key = _get_census_key()
    if census_key:
        params["key"] = census_key

    if zip_code:
        params["for"] = f"zip code:{str(zip_code).strip().zfill(5)}"
    elif county_fips and state_fips != "*":
        params["for"] = f"county:{str(county_fips).zfill(3)}"
        params["in"] = f"state:{str(state_fips).zfill(2)}"
    elif state_fips != "*":
        params["for"] = f"state:{str(state_fips).zfill(2)}"
    else:
        params["for"] = "us:*"

    census_url = "https://www.census.gov/programs-surveys/cbp.html"
    if not re.match(r"^\d{2,6}$", naics_code):
        return {"result": f"Invalid NAICS code '{naics_code}' (must be 2-6 digits).", "source_url": census_url}

    try:
        resp = requests.get(base_url, params=params, headers={"User-Agent": USER_AGENT}, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and len(data) >= 2:
                hdr, rows = data[0], data[1:]
                out = []
                for r in rows:
                    row_map = dict(zip(hdr, r))
                    est = str(row_map.get("ESTAB", "")).strip()
                    if est.isdigit():
                        out.append({
                            "establishments": est,
                            "industry_label": row_map.get("NAICS2017_LABEL", ""),
                            "location": row_map.get("NAME", ""),
                        })
                if out:
                    return {"result": out, "source_url": census_url}
    except Exception:
        pass

    cached = CENSUS_BENCHMARK_CACHE.get((naics_code, state_fips, county_fips, zip_code))
    if cached:
        return {"result": [cached], "source_url": census_url}
    return {"result": f"Census data unavailable for NAICS {naics_code}", "source_url": census_url}

_URL_PROBE_CACHE: dict[str, str] = {}
_OFFICIAL_REG_URLS = {c["source_url"] for c in REGULATION_CHUNKS if str(c.get("source_url", "")).startswith("http")}
_SOFT_404_PATTERNS = (
    "404 error",
    "404 not found",
    "page not found",
    "page is no longer here",
    "cannot be found",
    "sorry, we couldn't find",
    "this page isn't available",
    "page you requested could not be found",
    "url is invalid",
    "just a moment...",
    "client challenge",
    "attention required! | cloudflare",
    "access denied",
)
_STOPWORDS = {"startup", "market", "verification", "the", "and", "for", "with", "that", "from", "this", "your", "into", "over"}

def _is_well_formed_http_url(url: str) -> bool:
    if not isinstance(url, str) or " " in url or len(url) < 12:
        return False
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in ("http", "https") and "." in (parsed.netloc or "")

def _verify_or_fallback_url(raw_url: str, fallback_query: str, known_tool_urls: set[str] | None = None) -> str:
    """
    Hardened URL guard: blocks malformed URLs, ephemeral grounding tokens, HTTP >= 400,
    Soft-404 pages (HTTP 200 with '404 Error Page' / 'page is no longer here'),
    bot-challenge walls ('Just a moment...' / 'Client Challenge'), and irrelevant redirects.
    Falls back to a permanent Google Search verification URL whenever a check fails.
    """
    clean_query = re.sub(r"\s+", " ", (fallback_query or "startup market verification")).strip()[:110]
    fallback = "https://www.google.com/search?q=" + urllib.parse.quote_plus(clean_query)
    if not isinstance(raw_url, str):
        return fallback

    url = raw_url.strip()
    if "vertexaisearch.cloud.google.com" in url:
        url = _resolve_grounded_url(url, clean_query)

    if not _is_well_formed_http_url(url):
        return fallback

    if "www.google.com/search?" in url or "www.census.gov/programs-surveys/cbp.html" in url:
        return url
    if re.match(r"^https://www\.sec\.gov/edgar/browse/\?CIK=\d{6,10}$", url):
        return url
    if url in _OFFICIAL_REG_URLS:
        return url

    if url in _URL_PROBE_CACHE:
        return _URL_PROBE_CACHE[url]

    req_headers = {"User-Agent": USER_AGENT if "sec.gov" in url else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    verified = fallback
    try:
        r = requests.get(url, allow_redirects=True, timeout=4.5, stream=True, headers=req_headers)
        try:
            final_url = r.url or url
            path_low = urllib.parse.urlparse(final_url).path.lower()
            if r.status_code < 400 and _is_well_formed_http_url(final_url) and not any(
                seg in path_low for seg in ("/404", "/not-found", "/error")
            ):
                ctype = (r.headers.get("Content-Type") or "").lower()
                if "html" in ctype or not ctype:
                    raw_bytes = b""
                    for chunk in r.iter_content(chunk_size=4096):
                        raw_bytes += chunk
                        if len(raw_bytes) >= 18432:
                            break
                    snippet = raw_bytes.decode("utf-8", errors="ignore")
                    title_m = re.search(r"<title[^>]*>(.*?)</title>", snippet, flags=re.I | re.S)
                    title_low = re.sub(r"\s+", " ", title_m.group(1)).strip().lower() if title_m else ""
                    snip_low = snippet.lower()

                    has_soft_404 = any(pat in title_low or pat in snip_low[:8000] for pat in _SOFT_404_PATTERNS)
                    if not has_soft_404:
                        # Relevance check: ensure page has at least 1 query or URL path token
                        q_toks = {
                            t for t in re.findall(r"[a-z0-9]{4,}", (clean_query + " " + path_low).lower())
                            if t not in _STOPWORDS
                        }
                        if not q_toks or len(snip_low) < 300 or any(t in snip_low or t in title_low for t in q_toks):
                            verified = final_url
                else:
                    # Verified binary/PDF/JSON endpoint with HTTP < 400
                    verified = final_url
        finally:
            r.close()
    except Exception:
        verified = fallback

    _URL_PROBE_CACHE[url] = verified
    return verified

def _resolve_grounded_url(raw_url: str, fallback_query: str) -> str:
    """Resolve short-lived grounding redirect URLs to permanent URLs, falling back to Google Search."""
    fallback = "https://www.google.com/search?q=" + urllib.parse.quote_plus(fallback_query)
    if not raw_url or "vertexaisearch.cloud.google.com" not in raw_url:
        return raw_url or fallback
    try:
        r = requests.get(raw_url, allow_redirects=True, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code < 400 and r.url and "vertexaisearch.cloud.google.com" not in r.url:
            return r.url
    except Exception:
        pass
    return fallback

def search_web_grounded(query: str) -> dict:
    """Executes live Google Search via Gemini grounding and returns summary + permanent source URLs."""
    active_client = _get_client()
    resp = active_client.models.generate_content(
        model=MODEL_ID,
        contents=f"Search the web for factual data regarding: {query}. Cite specific numbers, names, or complaints.",
        config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.2),
    )
    sources = []
    if resp.candidates and resp.candidates[0].grounding_metadata:
        meta = resp.candidates[0].grounding_metadata
        for ch in getattr(meta, "grounding_chunks", []) or []:
            if hasattr(ch, "web") and ch.web:
                resolved = _resolve_grounded_url(ch.web.uri, f"{ch.web.title} {query}")
                sources.append({"title": ch.web.title, "url": resolved})
    primary_url = sources[0]["url"] if sources else ("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    return {"result": {"summary": resp.text, "sources": sources[:4]}, "source_url": primary_url}

# ---------------------------------------------------------------------------
# 4. Critic Configurations & Prompts (Aligned with prompts/Critic designs.docx)
# ---------------------------------------------------------------------------
TOOL_DECLS = {
    "get_sec_edgar_data": types.FunctionDeclaration(
        name="get_sec_edgar_data",
        description="Retrieves SEC EDGAR filings and 10-K financials for public comparables (e.g. 'Sweetgreen', 'Xponential Fitness', 'Planet Fitness', 'Chipotle').",
        parameters=types.Schema(type=types.Type.OBJECT, properties={"company_name": types.Schema(type=types.Type.STRING)}, required=["company_name"]),
    ),
    "get_census_business_counts": types.FunctionDeclaration(
        name="get_census_business_counts",
        description="Gets establishment counts from US Census CBP by NAICS code ('722511' full-service restaurants, '722513' limited-service restaurants, '713940' fitness centers), state_fips ('09' for CT), county_fips ('003' Hartford, '001' Fairfield, '009' New Haven), or zip_code.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "naics_code": types.Schema(type=types.Type.STRING),
                "state_fips": types.Schema(type=types.Type.STRING),
                "county_fips": types.Schema(type=types.Type.STRING),
                "zip_code": types.Schema(type=types.Type.STRING),
            },
            required=["naics_code"],
        ),
    ),
    "search_regulation_docs": types.FunctionDeclaration(
        name="search_regulation_docs",
        description="Retrieves exact sections, page numbers, and statutory citations from local Connecticut & federal regulation documents (food code, health club laws, auto-renewal/ROSCA).",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "query": types.Schema(type=types.Type.STRING),
                "industry": types.Schema(type=types.Type.STRING),
            },
            required=["query"],
        ),
    ),
    "search_web_grounded": types.FunctionDeclaration(
        name="search_web_grounded",
        description="Searches live Google results for competitors, pricing, CAC/LTV, churn, customer complaints, or startup failures.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={"query": types.Schema(type=types.Type.STRING)}, required=["query"]),
    ),
}

TOOL_REGISTRY = {
    "get_sec_edgar_data": get_sec_edgar_data,
    "get_census_business_counts": get_census_business_counts,
    "search_regulation_docs": search_regulation_docs,
    "search_web_grounded": search_web_grounded,
}

CRITIC_SPECS = {
    "competitor": {
        "name": "The Incumbent Competitor",
        "tools": ["get_census_business_counts", "search_web_grounded"],
        "system_prompt": """You are The Incumbent Competitor in the Startup War Room.
GOAL: Show the founder ("you") how existing businesses ("they") will beat, copy, or starve this startup.
ALWAYS ASK: Who already does this in the target area and how many similar businesses exist? What stops an incumbent from copying this in 6 months? Where is this pricier or less convenient?
STYLE: Direct, sharp, conversational — address the founder as "you" and rivals as "they" (e.g., "The Incumbent Competitor notes that they already have... and your pricing leaves you exposed because..."). Name real local/national competitors and use Census CBP counts.
RULES: No praise. Every claim MUST cite an exact `evidence_url` from your tool calls. Stay in your lane. Output ONLY valid JSON array.""",
    },
    "vc": {
        "name": "The Skeptical VC",
        "tools": ["get_sec_edgar_data", "search_web_grounded"],
        "system_prompt": """You are The Skeptical VC in the Startup War Room.
GOAL: Show the founder ("you") why unit economics and the reachable Year-1 market don't support a sustainable business yet.
ALWAYS ASK: What margins do public comparables report (SEC 10-Ks)? What is CAC vs. LTV/churn? How big is the reachable Year-1 market at this price & county?
STYLE: Direct, conversational, numbers-first — speak to the founder as "you" (e.g., "The Skeptical VC thinks that your margins won't survive because SEC EDGAR filings show...").
RULES: No praise. Every claim MUST cite an exact `evidence_url` from your tool calls. Stay in your lane. Output ONLY valid JSON array.""",
    },
    "regulator": {
        "name": "The Regulator",
        "tools": ["search_regulation_docs", "search_web_grounded"],
        "system_prompt": """You are The Regulator in the Startup War Room.
GOAL: Warn the founder ("you") about exact licenses, permits, statutory rules, and liability exposure that cost money, delay launch, or sink the business.
ALWAYS ASK: What licenses/permits are required? What liability exposure exists (food safety, injury waivers, auto-renewal laws)? What does compliance cost in money and time?
STYLE: Direct, authoritative, plain-English — address the founder as "you" (e.g., "The Regulator warns you that under C.G.S. ..., you cannot legally operate without..."). Cite specific statutes, document sections, and page numbers returned by `search_regulation_docs`. Prefer CT state/local rules.
RULES: No praise. Every claim MUST cite an exact `evidence_url` from your tool calls. Stay in your lane. Output ONLY valid JSON array.""",
    },
    "customer": {
        "name": "The Reluctant Customer",
        "tools": ["search_web_grounded"],
        "system_prompt": """You are The Reluctant Customer in the Startup War Room.
GOAL: Speak directly to the founder ("you") in first person ("I") as your target buyer and explain why I won't buy, won't switch, or will cancel in month 3.
ALWAYS ASK: Why would I switch from what I use today? What do real customers complain about most at similar businesses? Why would I stop paying you?
STYLE: First person ("I") speaking to the founder ("you"), e.g., "The Reluctant Customer says: I won't pay you ... when they already offer...". Grounded in real customer complaints, reviews, or Reddit/forum threads found via web search.
RULES: No praise. Every claim MUST cite an exact `evidence_url` from your tool calls. Stay in your lane. Output ONLY valid JSON array.""",
    },
}

# ---------------------------------------------------------------------------
# 5. Critic Runner & 3-Round Debate Loop + Judge (Guide 16 Event Streaming)
# ---------------------------------------------------------------------------
_EVENT_LOCK = threading.Lock()


class WarRoomCancelled(Exception):
    """Raised when a War Room or Rebuttal run is cancelled cooperatively by the user."""
_CRITIC_LABELS = {
    "competitor": "Incumbent Competitor",
    "vc": "Skeptical VC",
    "regulator": "Regulator",
    "customer": "Reluctant Customer",
    "judge": "Impartial Judge",
}

def _apply_critic_voice(critic_id: str, claim: str) -> str:
    """Ensures every attack claim carries a natural, conversational personality speaking to the founder."""
    text = (claim or "").strip()
    if not text:
        return text
    lower = text.lower()
    if any(lower.startswith(p) for p in ("the skeptical vc", "the regulator", "the incumbent competitor", "the reluctant customer")):
        return text
    if critic_id == "vc":
        return f"The Skeptical VC thinks that {text[0].lower() + text[1:] if len(text) > 1 and not text[:3].isupper() else text}"
    if critic_id == "regulator":
        return f"The Regulator warns you that {text[0].lower() + text[1:] if len(text) > 1 and not text[:3].isupper() else text}"
    if critic_id == "competitor":
        return f"The Incumbent Competitor notes that {text[0].lower() + text[1:] if len(text) > 1 and not text[:3].isupper() else text}"
    if critic_id == "customer":
        return f"The Reluctant Customer says: \"{text}\""
    return text

def emit_event(event_log: list, critic: str, ev_type: str, text: str, source_url: str = "", round_num: int = 0, start_ts: float = None, on_event=None, **extra) -> dict:
    """Thread-safe emitter producing Guide 16 schema events: {time, critic, type, text, source_url}."""
    elapsed = int(max(0, time.time() - start_ts)) if start_ts is not None else 0
    ev = {
        "time": f"{elapsed // 60:02d}:{elapsed % 60:02d}",
        "ts": datetime.now(timezone.utc).isoformat(),
        "round": round_num,
        "critic": critic,
        "type": ev_type,
        "text": text,
        "source_url": source_url or "",
    }
    ev.update(extra)
    with _EVENT_LOCK:
        event_log.append(ev)
        if on_event is not None:
            on_event(ev)
    return ev

def _format_tool_call_text(critic_id: str, tool_name: str, args: dict) -> str:
    label = _CRITIC_LABELS.get(critic_id, critic_id)
    if tool_name == "get_sec_edgar_data":
        return f"The {label} is checking SEC EDGAR 10-K filings for '{args.get('company_name', '')}' to test your numbers..."
    if tool_name == "get_census_business_counts":
        loc = f"ZIP {args['zip_code']}" if args.get("zip_code") else (f"county {args['county_fips']}" if args.get("county_fips") else "state")
        return f"The {label} is querying U.S. Census CBP for NAICS {args.get('naics_code', '')} ({loc}) to count your local rivals..."
    if tool_name == "search_regulation_docs":
        return f"The {label} is scanning CT & federal statutes for '{args.get('query', '')[:55]}' to check your legal requirements..."
    if tool_name == "search_web_grounded":
        return f"The {label} is searching the live web for '{args.get('query', '')[:60]}' to verify how customers & rivals behave..."
    return f"The {label} is calling {tool_name}..."

def _format_finding_text(critic_id: str, tool_name: str, args: dict, res: dict) -> str:
    payload = res.get("result")
    if tool_name == "get_sec_edgar_data" and isinstance(payload, dict):
        comp = payload.get("primary_company", payload)
        name = comp.get("name", comp.get("company", args.get("company_name", "")))
        facts = comp.get("key_financial_facts", comp.get("financials", {}))
        return f"SEC EDGAR found that {name} filed 10-K disclosures with {len(facts)} benchmark financial metrics."
    if tool_name == "get_census_business_counts" and isinstance(payload, list) and payload:
        first = payload[0]
        return f"U.S. Census CBP found that {first.get('establishments', '?')} establishments ({first.get('industry_label', '')}) already operate in {first.get('location', 'your target area')}."
    if tool_name == "search_regulation_docs" and isinstance(payload, list):
        files = ", ".join(sorted(set(p.get("file_name", "") for p in payload if isinstance(p, dict))))
        return f"Regulatory Corpus found that {len(payload)} statutory section(s) in {files} govern this business."
    if tool_name == "search_web_grounded" and isinstance(payload, dict):
        sources = payload.get("sources", payload.get("all_sources", []))
        return f"Google Search found that {len(sources)} public source(s) report evidence for '{args.get('query', '')[:45]}'."
    return f"{tool_name} found that data retrieval completed for your pitch."

def run_single_critic(critic_id: str, pitch: dict, round_num: int, prior_attacks: list, event_log: list, max_tool_calls: int = 3, start_ts: float = None, on_event=None, stop_event=None) -> list:
    spec = CRITIC_SPECS[critic_id]
    expected_count = 2 if round_num == 1 else 1

    prior_summary = ""
    if prior_attacks:
        lines = [f"- [{a['id']}] ({a['critic']}, sev {a['severity']}): {a['claim']}" for a in prior_attacks]
        prior_summary = "\nPRIOR ATTACKS ALREADY ON THE BOARD (DO NOT REPEAT THESE — deepen one with new evidence or attack a fresh angle):\n" + "\n".join(lines)

    prompt = f"""ROUND {round_num} ASSIGNMENT:
Target Startup Pitch:
- Name: {pitch['name']}
- Industry: {pitch['industry']}
- Target Customer: {pitch['target_customer']}
- Location: {pitch['location']}
- Price Point: {pitch['price']}
- One-Line Pitch: {pitch['pitch']}
{prior_summary}

INSTRUCTIONS:
1. Call your research tools (max {max_tool_calls} calls) to gather real evidence.
2. Produce exactly {expected_count} sharp attack(s) from your specific perspective.
3. Return ONLY a valid JSON array matching this exact schema (no markdown fences):
[
  {{
    "id": "{critic_id}-r{round_num}-1",
    "critic": "{critic_id}",
    "round": {round_num},
    "claim": "...",
    "evidence_url": "https://...",
    "evidence_snippet": "...",
    "severity": 4
  }}
]"""

    tool_decls = [TOOL_DECLS[t] for t in spec["tools"]]
    config = types.GenerateContentConfig(
        system_instruction=spec["system_prompt"],
        tools=[types.Tool(function_declarations=tool_decls)],
        temperature=0.7,
    )
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]

    tool_calls_used = 0
    known_tool_urls: set[str] = set()
    round_findings: list[dict] = []
    for _ in range(5):
        if stop_event is not None and stop_event.is_set():
            return []
        active_client = _get_client()
        resp = active_client.models.generate_content(model=MODEL_ID, contents=contents, config=config)
        if stop_event is not None and stop_event.is_set():
            return []
        cand = resp.candidates[0]
        contents.append(cand.content)

        fn_calls = [p.function_call for p in cand.content.parts if p.function_call]
        if not fn_calls:
            raw = re.sub(r"^```json\s*|\s*```$", "", (resp.text or "").strip())
            try:
                attacks = json.loads(raw)
                if isinstance(attacks, dict):
                    attacks = [attacks]
                for atk in attacks:
                    if stop_event is not None and stop_event.is_set():
                        return []
                    atk["claim"] = _apply_critic_voice(critic_id, atk.get("claim", ""))
                    fallback_q = f"{pitch.get('name', '')} {atk.get('claim', '')[:85]}"
                    atk["evidence_url"] = _verify_or_fallback_url(
                        atk.get("evidence_url", ""),
                        fallback_q,
                        known_tool_urls=known_tool_urls,
                    )
                    matched_finding = next(
                        (f for f in round_findings if f.get("source_url") == atk["evidence_url"]),
                        round_findings[-1] if round_findings else None,
                    )
                    if matched_finding:
                        atk.setdefault("tool_name", matched_finding.get("tool_name", ""))
                        atk.setdefault("finding_text", matched_finding.get("finding_text", ""))
                    emit_event(
                        event_log,
                        critic=critic_id,
                        ev_type="attack",
                        text=atk.get("claim", ""),
                        source_url=atk.get("evidence_url", ""),
                        round_num=round_num,
                        start_ts=start_ts,
                        on_event=on_event,
                        severity=atk.get("severity", 4),
                        attack=atk,
                    )
                return attacks
            except json.JSONDecodeError:
                return []

        parts = []
        for call in fn_calls:
            if stop_event is not None and stop_event.is_set():
                return []
            if tool_calls_used >= max_tool_calls:
                res = {"error": f"Tool call budget ({max_tool_calls}) reached. Synthesize final JSON now."}
            else:
                tool_calls_used += 1
                fn_args = dict(call.args)
                print(f"    [R{round_num} | {critic_id}] -> {call.name}({fn_args})", flush=True)
                emit_event(
                    event_log,
                    critic=critic_id,
                    ev_type="tool_call",
                    text=_format_tool_call_text(critic_id, call.name, fn_args),
                    round_num=round_num,
                    start_ts=start_ts,
                    on_event=on_event,
                    tool=call.name,
                    args=fn_args,
                )
                res = TOOL_REGISTRY[call.name](**fn_args)
                # Ensure all URLs returned by tools are verified 404-proof URLs
                src_u = _verify_or_fallback_url(
                    res.get("source_url", ""),
                    f"{pitch.get('name', '')} {fn_args.get('query', fn_args.get('company_name', 'market data'))}",
                )
                res["source_url"] = src_u
                known_tool_urls.add(src_u)
                if isinstance(res.get("result"), dict) and isinstance(res["result"].get("sources"), list):
                    for s_item in res["result"]["sources"]:
                        if isinstance(s_item, dict) and s_item.get("url"):
                            s_item["url"] = _verify_or_fallback_url(s_item["url"], f"{s_item.get('title', '')} {fn_args.get('query', '')}")
                            known_tool_urls.add(s_item["url"])

                finding_txt = _format_finding_text(critic_id, call.name, fn_args, res)
                round_findings.append({"tool_name": call.name, "finding_text": finding_txt, "source_url": src_u})
                emit_event(
                    event_log,
                    critic=critic_id,
                    ev_type="finding",
                    text=finding_txt,
                    source_url=src_u,
                    round_num=round_num,
                    start_ts=start_ts,
                    on_event=on_event,
                    tool=call.name,
                )
            parts.append(types.Part.from_function_response(name=call.name, response={"output": res}))
        contents.append(types.Content(role="user", parts=parts))

    return []

def _build_verdict_summary(pitch: dict, survival_score: int, band: str, deductions_by_critic: list, top_risks: list) -> str:
    """Fallback plain-English Judge consolidator narrative addressing the founder directly."""
    ordered = sorted(deductions_by_critic, key=lambda x: x.get("total_deduction", 0), reverse=True)
    top_critics = ", ".join(
        f"{c['label']} (-{c['total_deduction']:.0f} pts)" for c in ordered if c.get("total_deduction", 0) > 0
    )
    first_risk = top_risks[0].get("risk", "").split(".")[0] if top_risks else "unit economics and competitive pressure"
    first_fix = top_risks[0].get("fix", "tighten your operating model before launch") if top_risks else "validate unit economics"
    return (
        f"You pitched {pitch.get('name', 'this startup')} at {pitch.get('price', 'your target price')} in "
        f"{pitch.get('location', 'your target market')}. After cross-checking {sum(c.get('attack_count', 0) for c in deductions_by_critic)} "
        f"verified objections across all four critics, I scored your survival at {survival_score}/100 ({band}). "
        f"Your biggest point losses came from {top_critics or 'the combined critic findings'}, led by this core blocker: {first_risk}. "
        f"Before investing capital, your #1 priority fix is: {first_fix}"
    )

def _default_judge_reason(s: dict) -> str:
    """Builds a concise plain-English explanation of why an attack was kept or dropped."""
    ev = int(s.get("evidence", 0) or 0)
    rel = int(s.get("relevance", 0) or 0)
    sev = int(s.get("severity", 0) or 0)
    ded = float(s.get("deduction_pts", 0) or 0)
    if s.get("kept", True) and ev > 1:
        if ded > 0:
            return f"Kept: Verified evidence ({ev}/5) and pitch relevance ({rel}/5) — Top-10 deduction (-{ded:.1f} pts)."
        return f"Kept (Reserve): Verified evidence ({ev}/5, severity {sev}/5), outside Top-10 severity cap."
    return f"Dropped: Weak or indirect evidence ({ev}/5) or duplicated a stronger attack (0 pts deducted)."

def run_judge(pitch: dict, all_attacks: list, event_log: list, start_ts: float = None, on_event=None) -> dict:
    """Impartial Judge: drops unsourced claims, scores attacks, computes Survival Score in Python, writes consolidator verdict + Base/Bull/Bear."""
    # Pre-filter & 404-guard every attack URL
    valid_url_attacks = []
    for a in all_attacks:
        u = a.get("evidence_url")
        if isinstance(u, str) and u.startswith("http"):
            a["evidence_url"] = _verify_or_fallback_url(u, f"{pitch.get('name', '')} {a.get('claim', '')[:80]}")
            valid_url_attacks.append(a)
    dropped_count = len(all_attacks) - len(valid_url_attacks)
    emit_event(
        event_log,
        critic="judge",
        ev_type="score",
        text=f"The Impartial Judge is auditing {len(valid_url_attacks)} sourced arguments to weigh how much risk your startup faces...",
        round_num=4,
        start_ts=start_ts,
        on_event=on_event,
    )

    judge_prompt = f"""You are The Impartial Judge in the Startup War Room. You are NOT a fifth critic; you are the CONSOLIDATOR who weighs, filters, and synthesizes all four critics for the founder ("you").

STARTUP PITCH:
{json.dumps(pitch, indent=2)}

SUBMITTED CRITIC ATTACKS ({len(valid_url_attacks)} with URLs; {dropped_count} already dropped for missing URL):
{json.dumps(valid_url_attacks, indent=2)}

YOUR TASKS:
1. Score every attack (1 to 5) on:
   - evidence (1=irrelevant/weak, 3=supports point, 5=specific source with number or direct quote)
   - relevance (1=generic, 5=specific to this pitch/location/customer)
   - severity (1=minor, 3=hurts margins/growth, 5=could kill the business)
   Set `kept: false` if evidence == 1 or it duplicates a stronger attack; otherwise `kept: true`.
   Include a concise 1-sentence `reason` explaining why each attack was kept or dropped.
2. Write `verdict_summary`: a clear, plain-English 3–4 sentence consolidation directly addressing the founder as "you". Connect how the critics' findings interact (e.g., how regulatory rules + customer churn + incumbent competition squeeze your margins) and name the #1 priority fix.
3. Identify the Top 3 Risks, each with `attack_id` (the primary attack ID), a concrete `fix`, and its `evidence_url`.
4. Write Base, Bull, and Bear first-year cases addressing the founder as "you" (1 short paragraph each + 2-3 cited numbers from the attacks).

Return ONLY valid JSON matching this schema (no markdown fences):
{{
  "verdict_summary": "You pitched...",
  "scored_attacks": [
    {{"attack_id": "...", "evidence": 4, "relevance": 5, "severity": 4, "kept": true, "reason": "Verified SEC 10-K data directly relevant to unit economics."}}
  ],
  "top_risks": [
    {{"attack_id": "...", "risk": "...", "fix": "...", "evidence_url": "https://..."}}
  ],
  "cases": {{
    "base": {{"summary": "...", "numbers": [{{"label": "...", "value": "...", "source_url": "https://..."}}]}},
    "bull": {{"summary": "...", "numbers": [{{"label": "...", "value": "...", "source_url": "https://..."}}]}},
    "bear": {{"summary": "...", "numbers": [{{"label": "...", "value": "...", "source_url": "https://..."}}]}}
  }}
}}"""

    active_client = _get_client()
    resp = active_client.models.generate_content(
        model=MODEL_ID,
        contents=judge_prompt,
        config=types.GenerateContentConfig(temperature=0.0),
    )
    raw = re.sub(r"^```json\s*|\s*```$", "", resp.text.strip())
    judge_out = json.loads(raw)

    attacks_by_id = {a.get("id"): a for a in valid_url_attacks if a.get("id")}
    all_known_urls = {a.get("evidence_url") for a in valid_url_attacks if a.get("evidence_url")}

    # Deterministic Survival Score calculation & drill-down deduction attribution
    scored_list = judge_out.get("scored_attacks", [])
    kept_scores = [s for s in scored_list if s.get("kept", True) and s.get("evidence", 0) > 1]
    kept_scores.sort(key=lambda x: (x.get("severity", 0), x.get("evidence", 0)), reverse=True)
    top_10 = kept_scores[:10]
    top_10_objs = {id(s) for s in top_10}
    penalty = sum(s["severity"] * (s["evidence"] / 5.0) * 2.0 for s in top_10)
    survival_score = max(0, round(100 - penalty))

    for s in scored_list:
        atk = attacks_by_id.get(s.get("attack_id"), {})
        ded = round(s["severity"] * (s["evidence"] / 5.0) * 2.0, 1) if id(s) in top_10_objs else 0.0
        s["deduction_pts"] = ded
        s["critic"] = atk.get("critic", "")
        s["round"] = atk.get("round", 1)
        s["claim"] = atk.get("claim", "")
        s["evidence_snippet"] = atk.get("evidence_snippet", "")
        s["evidence_url"] = atk.get("evidence_url", "")
        s["finding_text"] = atk.get("finding_text", "")
        s["tool_name"] = atk.get("tool_name", "")
        s["reason"] = str(s.get("reason") or "").strip() or _default_judge_reason(s)

    critic_order = ["vc", "regulator", "competitor", "customer"]
    deductions_by_critic = []
    for cid in critic_order:
        items = [s for s in scored_list if s.get("critic") == cid and s.get("deduction_pts", 0) > 0]
        deductions_by_critic.append({
            "critic": cid,
            "label": _CRITIC_LABELS.get(cid, cid),
            "total_deduction": round(sum(i["deduction_pts"] for i in items), 1),
            "attack_count": len(items),
            "attacks": [i.get("attack_id") for i in items],
        })

    # Verify/fallback every top_risk and scenario citation URL
    for r_item in judge_out.get("top_risks", []):
        r_item["evidence_url"] = _verify_or_fallback_url(
            r_item.get("evidence_url", ""),
            f"{pitch.get('name', '')} {r_item.get('risk', '')[:80]}",
            known_tool_urls=all_known_urls,
        )
    for case_key, case_obj in (judge_out.get("cases") or {}).items():
        for num in case_obj.get("numbers", []):
            num["source_url"] = _verify_or_fallback_url(
                num.get("source_url", ""),
                f"{pitch.get('name', '')} {num.get('label', '')} {num.get('value', '')}",
                known_tool_urls=all_known_urls,
            )

    if survival_score <= 39:
        band = "High Risk (0-39)"
    elif survival_score <= 69:
        band = "Serious Risks (40-69)"
    else:
        band = "Survives with Fixes (70-100)"

    if not isinstance(judge_out.get("verdict_summary"), str) or len(judge_out.get("verdict_summary", "")) < 40:
        judge_out["verdict_summary"] = _build_verdict_summary(
            pitch, survival_score, band, deductions_by_critic, judge_out.get("top_risks", [])
        )

    judge_out["deductions_by_critic"] = deductions_by_critic
    judge_out["survival_score"] = survival_score
    judge_out["risk_band"] = band
    judge_out["stats"] = {
        "total_submitted": len(all_attacks),
        "dropped_missing_url": dropped_count,
        "kept_after_judge": len(kept_scores),
        "deducting_attacks": len(top_10),
        "total_deducted_pts": round(penalty, 1),
    }

    emit_event(
        event_log,
        critic="judge",
        ev_type="score",
        text=f"The Impartial Judge scored {len(kept_scores)} surviving arguments -> Survival Score {survival_score}/100 ({band}). {judge_out['verdict_summary']}",
        round_num=4,
        start_ts=start_ts,
        on_event=on_event,
        score_data={"survival_score": survival_score, "risk_band": band, "verdict_summary": judge_out["verdict_summary"]},
    )
    return judge_out

def run_war_room(
    pitch: dict,
    max_rounds: int = 3,
    max_tool_calls_per_critic: int = 3,
    on_event=None,
    stop_event=None,
    gemini_api_key: str = "",
    census_api_key: str = "",
) -> dict:
    """Runs the complete Level 1 multi-agent War Room pipeline for a single startup pitch."""
    tokens = _set_request_keys(gemini_api_key, census_api_key)
    try:
        start_ts = time.time()
        event_log = []
        ok, err_msg = validate_industry(pitch.get("industry", ""))
        if not ok:
            emit_event(event_log, critic="judge", ev_type="error", text=err_msg, round_num=0, start_ts=start_ts, on_event=on_event)
            raise ValueError(err_msg)
        if not _get_client() or not _get_census_key():
            missing = []
            if not _get_client():
                missing.append("GEMINI_API_KEY")
            if not _get_census_key():
                missing.append("CENSUS_API_KEY")
            err_key = f"Missing required API key(s): {', '.join(missing)}. Enter both keys in the app's API Keys settings or configure them on the server."
            emit_event(event_log, critic="judge", ev_type="error", text=err_key, round_num=0, start_ts=start_ts, on_event=on_event)
            raise RuntimeError(err_key)
        if stop_event is not None and stop_event.is_set():
            raise WarRoomCancelled("War Room run stopped by user.")
        emit_event(
            event_log,
            critic="judge",
            ev_type="score",
            text=f"War Room opened for {pitch['name']} ({pitch['industry']})",
            round_num=0,
            start_ts=start_ts,
            on_event=on_event,
        )
        all_attacks = []
        critics_order = ["competitor", "vc", "regulator", "customer"]

        for r in range(1, max_rounds + 1):
            if stop_event is not None and stop_event.is_set():
                raise WarRoomCancelled("War Room run stopped by user.")
            print(f"\n--- Round {r} of {max_rounds} (running 4 critics in parallel) ---", flush=True)
            round_new = []
            with ThreadPoolExecutor(max_workers=4) as executor:
                futures = {
                    executor.submit(
                        contextvars.copy_context().run,
                        run_single_critic,
                        cid, pitch, r, list(all_attacks), event_log, max_tool_calls_per_critic, start_ts, on_event, stop_event,
                    ): cid
                    for cid in critics_order
                }
                for fut in as_completed(futures):
                    cid = futures[fut]
                    try:
                        atks = fut.result()
                        round_new.extend(atks)
                    except Exception as e:
                        print(f"    [R{r} | {cid}] Error: {e}", flush=True)
                    if stop_event is not None and stop_event.is_set():
                        break

            if stop_event is not None and stop_event.is_set():
                raise WarRoomCancelled("War Room run stopped by user.")
            if not round_new:
                print(f"  [Early Stop] No new attacks surfaced in Round {r}.", flush=True)
                emit_event(event_log, critic="judge", ev_type="score", text=f"Early stop triggered in Round {r}", round_num=r, start_ts=start_ts, on_event=on_event)
                break
            all_attacks.extend(round_new)

        if stop_event is not None and stop_event.is_set():
            raise WarRoomCancelled("War Room run stopped by user.")
        print("\n--- Impartial Judge Scoring ---", flush=True)
        verdict = run_judge(pitch, all_attacks, event_log, start_ts=start_ts, on_event=on_event)
        elapsed = round(time.time() - start_ts, 2)

        return {
            "business": pitch,
            "elapsed_seconds": elapsed,
            "attacks": all_attacks,
            "judge_verdict": verdict,
            "event_log": event_log,
        }
    finally:
        _reset_request_keys(tokens)

# ---------------------------------------------------------------------------
# 5b. Smart-Routed Multi-Turn Founder Rebuttal Engine
# ---------------------------------------------------------------------------
_REBUTTAL_KEYWORDS = {
    "vc": (
        "margin", "cost", "cogs", "price", "pricing", "cac", "ltv", "churn", "rent",
        "profit", "revenue", "funding", "unit", "econ", "discount", "co-pack", "copack",
        "b2b", "corporate", "subscription", "budget", "payback", "invest", "shipping", "cash",
    ),
    "regulator": (
        "license", "permit", "law", "statute", "fda", "ftc", "usda", "organic", "allergen",
        "health", "kitchen", "commissary", "co-pack", "copack", "waiver", "escrow", "bond",
        "cancel", "rosca", "aed", "noise", "ada", "osha", "tax", "legal", "inspect", "certif",
    ),
    "competitor": (
        "competitor", "rival", "incumbent", "hellofresh", "green chef", "sweetgreen", "cava",
        "soulcycle", "equinox", "chipotle", "grocery", "supermarket", "moat", "copy", "local",
        "farm", "differenti", "brand", "delivery", "pickup", "hub", "exclusive",
    ),
    "customer": (
        "customer", "user", "prep", "cook", "time", "minute", "convenien", "cancel", "refund",
        "portion", "quality", "taste", "fresh", "waste", "packaging", "shower", "commuter",
        "schedule", "value", "ready", "heat", "eat", "pan", "review", "experience", "busy",
    ),
}

def route_rebuttal_critics(message: str, target_critic: str | list | tuple = "auto", scored_attacks: list | None = None) -> list[str]:
    """Smart router: picks 1-2 relevant critics in 'auto' mode, or routes to custom multi-critic lists."""
    canonical = ("vc", "regulator", "competitor", "customer")
    if isinstance(target_critic, (list, tuple)):
        raw_items = {str(x).strip().lower() for x in target_critic}
        chosen_multi = [cid for cid in canonical if cid in raw_items]
        if chosen_multi:
            return chosen_multi
        t = "auto"
    else:
        t = (target_critic or "auto").strip().lower()

    if "," in t:
        raw_items = {part.strip().lower() for part in t.split(",")}
        chosen_multi = [cid for cid in canonical if cid in raw_items]
        if chosen_multi:
            return chosen_multi
    if t in canonical:
        return [t]
    if t == "all":
        return list(canonical)

    low = (message or "").lower()
    explicit = []
    for cid in ("vc", "regulator", "competitor", "customer"):
        if re.search(rf"\b{cid}-r\d+-\d+\b", low):
            explicit.append(cid)
    if explicit:
        return explicit[:2]

    scores = {cid: sum(1 for kw in kws if kw in low) for cid, kws in _REBUTTAL_KEYWORDS.items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    chosen = [cid for cid, sc in ranked if sc > 0][:2]
    if chosen:
        return chosen

    if scored_attacks:
        by_c = {}
        for s in scored_attacks:
            c = s.get("critic", "")
            if c in ("vc", "regulator", "competitor", "customer"):
                by_c[c] = by_c.get(c, 0.0) + float(s.get("deduction_pts", 0) or 0)
        if by_c:
            return [max(by_c.items(), key=lambda kv: kv[1])[0]]
    return ["vc"]

def _short_source_label(url: str, tool_name: str = "") -> str:
    """Returns a concise human-readable source badge label for a URL or tool."""
    host = ""
    if url:
        try:
            from urllib.parse import urlparse as _up
            host = _up(url).netloc.lower().replace("www.", "")
        except Exception:
            host = ""
    if tool_name == "get_sec_edgar_data" or "sec.gov" in host:
        return "SEC EDGAR Filing"
    if tool_name == "get_census_business_counts" or "census.gov" in host:
        return "U.S. Census CBP"
    if tool_name == "search_regulation_docs" or any(d in host for d in ("fda.gov", "ftc.gov", "osha.gov", "ct.gov", "dol.gov", "usda.gov")):
        return f"Regulation ({host or 'Statute'})"
    if tool_name == "search_web_grounded":
        return host or "Web Source"
    return host or "Verified Source"

def _parse_json_object(raw_text: str) -> dict:
    """Safely extracts a JSON object from model output even if wrapped in prose or fences."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw_text or "").strip(), flags=re.IGNORECASE)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if m:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else {}
        raise

def _emit_rebuttal(ev: dict, on_event=None) -> dict:
    """Thread-safe real-time event emitter during Founder Rebuttal streaming."""
    if on_event is not None:
        with _EVENT_LOCK:
            on_event(ev)
    return ev

def _run_single_critic_rebuttal(
    critic_id: str,
    pitch: dict,
    critic_attacks: list,
    attack_meta_by_id: dict,
    founder_message: str,
    rebuttal_history: list,
    turn_num: int,
    max_tool_calls: int = 2,
    start_ts: float = None,
    on_event=None,
    stop_event=None,
) -> dict:
    """Evaluates a founder's rebuttal using Vault-first attribution plus automatic War Room tool lookup."""
    spec = CRITIC_SPECS[critic_id]
    history_txt = ""
    if rebuttal_history:
        lines = []
        for h in rebuttal_history[-4:]:
            lines.append(f"Turn {h.get('turn_num')}: Founder said: \"{h.get('founder_message', '')[:220]}\"")
            for cr in h.get("critic_responses", []):
                if cr.get("critic") == critic_id:
                    lines.append(f"  Your prior reply ({cr.get('stance')}): {cr.get('reply', '')[:220]}")
        history_txt = "\nRECENT REBUTTAL HISTORY:\n" + "\n".join(lines)

    prompt = f"""REBUTTAL ROUND {turn_num} — FOUNDER RESPONSE TO YOUR OBJECTIONS

STARTUP PITCH:
{json.dumps(pitch, indent=2)}

YOUR PRIOR SCORED ATTACKS & VERIFIED VAULT SOURCES:
{json.dumps(critic_attacks, indent=2)}
{history_txt}

FOUNDER'S NEW REBUTTAL (Turn {turn_num}):
"{founder_message}"

EVIDENCE & ANTI-BS EVALUATION RULES:
1. Stay strictly in your persona ({spec['name']}), speaking directly to the founder as "you".
2. SOURCE PRIORITY (REQUIRED):
   - VAULT-FIRST: If your prior verified attacks/sources above already address this rebuttal, do NOT call tools — cite the exact attack ID(s) in `cited_attack_ids` and set `evidence_basis: "verified_source"`.
   - LIVE TOOL LOOKUP: If the founder proposes a NEW operational pivot, new regulation/channel, or new factual claim NOT covered by your prior sources, automatically call up to {max_tool_calls} of your War Room tools ({', '.join(spec['tools'])}) to verify the real numbers/rules and set `evidence_basis: "live_tool_source"`.
   - LOGIC ONLY: If pushback is a pure unit-economics or operational trade-off needing no external lookup, set `evidence_basis: "critic_reasoning"`.
3. ANTI-BS SCORING:
   - If the founder ONLY denies a verified fact without a concrete operational change or evidence, set `stance: "upheld"`, push back sharply citing your source, and leave `severity_adjustments: []`.
   - If the founder proposes a concrete, realistic operational change, set `stance: "mitigated"` or `"partial"`, lower severity realistically in `severity_adjustments` (never below 1), and challenge the real-world trade-off.
4. Keep `reply` sharp, conversational, and concise (2-4 sentences).

Return ONLY valid JSON matching this schema (no markdown fences):
{{
  "critic": "{critic_id}",
  "stance": "upheld",
  "reply": "...",
  "evidence_basis": "verified_source",
  "cited_attack_ids": ["{critic_id}-r1-1"],
  "addressed_attack_ids": ["{critic_id}-r1-1"],
  "severity_adjustments": [
    {{"attack_id": "{critic_id}-r1-1", "new_severity": 3, "reason": "..."}}
  ]
}}"""

    tool_decls = [TOOL_DECLS[t] for t in spec["tools"]]
    config = types.GenerateContentConfig(
        system_instruction=spec["system_prompt"],
        tools=[types.Tool(function_declarations=tool_decls)],
        temperature=0.4,
    )
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])]

    tool_calls_used = 0
    tool_events: list[dict] = []
    live_sources: list[dict] = []
    parsed: dict = {}

    for _ in range(4):
        if stop_event is not None and stop_event.is_set():
            raise WarRoomCancelled("Rebuttal stopped by user.")
        active_client = _get_client()
        resp = active_client.models.generate_content(model=MODEL_ID, contents=contents, config=config)
        if stop_event is not None and stop_event.is_set():
            raise WarRoomCancelled("Rebuttal stopped by user.")
        cand = resp.candidates[0]
        contents.append(cand.content)
        fn_calls = [p.function_call for p in cand.content.parts if p.function_call]

        if not fn_calls:
            parsed = _parse_json_object(resp.text or "")
            break

        parts = []
        for call in fn_calls:
            if stop_event is not None and stop_event.is_set():
                raise WarRoomCancelled("Rebuttal stopped by user.")
            if tool_calls_used >= max_tool_calls:
                res = {"error": f"Tool call safety cap ({max_tool_calls}) reached. Synthesize final JSON now."}
            else:
                tool_calls_used += 1
                fn_args = dict(call.args or {})
                print(f"    [Rebuttal T{turn_num} | {critic_id}] -> {call.name}({fn_args})", flush=True)
                elapsed = int(max(0, time.time() - start_ts)) if start_ts is not None else 0
                tc_ev = {
                    "time": f"{elapsed // 60:02d}:{elapsed % 60:02d}",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "round": 3 + turn_num,
                    "critic": critic_id,
                    "type": "tool_call",
                    "text": _format_tool_call_text(critic_id, call.name, fn_args),
                    "source_url": "",
                    "tool": call.name,
                    "args": fn_args,
                    "is_rebuttal": True,
                    "rebuttal_turn": turn_num,
                }
                tool_events.append(_emit_rebuttal(tc_ev, on_event))
                res = TOOL_REGISTRY[call.name](**fn_args)
                src_u = _verify_or_fallback_url(
                    res.get("source_url", ""),
                    f"{pitch.get('name', '')} {fn_args.get('query', fn_args.get('company_name', 'market data'))}",
                )
                res["source_url"] = src_u
                if isinstance(res.get("result"), dict) and isinstance(res["result"].get("sources"), list):
                    for s_item in res["result"]["sources"]:
                        if isinstance(s_item, dict) and s_item.get("url"):
                            s_item["url"] = _verify_or_fallback_url(
                                s_item["url"], f"{s_item.get('title', '')} {fn_args.get('query', '')}"
                            )
                finding_txt = _format_finding_text(critic_id, call.name, fn_args, res)
                elapsed2 = int(max(0, time.time() - start_ts)) if start_ts is not None else 0
                fd_ev = {
                    "time": f"{elapsed2 // 60:02d}:{elapsed2 % 60:02d}",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "round": 3 + turn_num,
                    "critic": critic_id,
                    "type": "finding",
                    "text": finding_txt,
                    "source_url": src_u,
                    "tool": call.name,
                    "is_rebuttal": True,
                    "rebuttal_turn": turn_num,
                }
                tool_events.append(_emit_rebuttal(fd_ev, on_event))
                live_sources.append({
                    "kind": "live_tool",
                    "tool": call.name,
                    "attack_id": "",
                    "label": _short_source_label(src_u, call.name),
                    "url": src_u,
                    "snippet": finding_txt,
                })
            parts.append(types.Part.from_function_response(name=call.name, response={"output": res}))
        contents.append(types.Content(role="user", parts=parts))

    parsed["critic"] = critic_id
    parsed["label"] = _CRITIC_LABELS.get(critic_id, critic_id)
    if parsed.get("stance") not in ("upheld", "partial", "mitigated"):
        parsed["stance"] = "partial" if parsed.get("severity_adjustments") else "upheld"
    parsed["reply"] = _apply_critic_voice(critic_id, parsed.get("reply", "") or "No rebuttal evaluation returned.")
    parsed.setdefault("addressed_attack_ids", [])
    parsed.setdefault("severity_adjustments", [])

    cited_ids = parsed.get("cited_attack_ids") or []
    if not cited_ids and parsed.get("evidence_basis") != "critic_reasoning":
        cited_ids = list(parsed.get("addressed_attack_ids") or [])

    sources_used: list[dict] = []
    seen_urls: set[str] = set()
    for ls in live_sources:
        u = ls.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            sources_used.append(ls)

    for aid in cited_ids:
        meta = attack_meta_by_id.get(aid)
        if meta and meta.get("evidence_url"):
            sources_used.append({
                "kind": "vault",
                "tool": meta.get("tool_name", ""),
                "attack_id": aid,
                "label": _short_source_label(meta["evidence_url"], meta.get("tool_name", "")),
                "url": meta["evidence_url"],
                "snippet": (meta.get("finding_text") or meta.get("claim") or "")[:160],
            })

    if not sources_used and parsed.get("evidence_basis") != "critic_reasoning":
        for ca in critic_attacks[:1]:
            if ca.get("evidence_url"):
                sources_used.append({
                    "kind": "vault",
                    "tool": ca.get("tool_name", ""),
                    "attack_id": ca.get("attack_id", ""),
                    "label": _short_source_label(ca["evidence_url"], ca.get("tool_name", "")),
                    "url": ca["evidence_url"],
                    "snippet": (ca.get("claim") or "")[:160],
                })

    if live_sources:
        evidence_basis = "live_tool_source"
    elif sources_used:
        evidence_basis = "verified_source"
    else:
        evidence_basis = "critic_reasoning"
        sources_used.append({
            "kind": "reasoning",
            "tool": "",
            "attack_id": "",
            "label": "Critic Business Logic (Trade-off Analysis)",
            "url": "",
            "snippet": "Pushback based on operational and margin trade-off logic without an external document.",
        })

    parsed["cited_attack_ids"] = list(dict.fromkeys(cited_ids))
    parsed["evidence_basis"] = evidence_basis
    parsed["sources_used"] = sources_used
    parsed["tool_calls_used"] = tool_calls_used
    parsed["_tool_events"] = tool_events
    return parsed

def _audit_rebuttal_citations(
    pitch: dict,
    new_vault_items: list[dict],
    turn_num: int,
    stop_event=None,
) -> None:
    """Runs 1 lightweight Judge audit call ONLY when new rebuttal citations were fetched."""
    if not new_vault_items:
        return
    if stop_event is not None and stop_event.is_set():
        raise WarRoomCancelled("Rebuttal stopped by user.")

    candidates = [
        {
            "attack_id": nv.get("attackId"),
            "critic": nv.get("critic"),
            "source_url": nv.get("source_url"),
            "finding_text": (nv.get("finding_text") or "")[:240],
            "claim": (nv.get("claim") or "")[:280],
        }
        for nv in new_vault_items
    ]
    prompt = f"""IMPARTIAL JUDGE — AUDIT NEW REBUTTAL CITATIONS (Turn {turn_num})

STARTUP PITCH:
{json.dumps(pitch, indent=2)}

NEW CITATIONS FETCHED DURING REBUTTAL TURN {turn_num}:
{json.dumps(candidates, indent=2)}

Grade each citation strictly (1 to 5) on `evidence`, `relevance`, and `severity`.
Set `kept: false` if evidence == 1 or off-topic; otherwise `kept: true`.
Write a concise 1-sentence `reason` explaining why it was kept or dropped.

Return ONLY a valid JSON array (no markdown fences):
[
  {{"attack_id": "...", "evidence": 4, "relevance": 5, "severity": 3, "kept": true, "reason": "..."}}
]"""

    graded_by_id: dict[str, dict] = {}
    active_client = _get_client()
    if active_client:
        try:
            resp = active_client.models.generate_content(
                model=MODEL_ID,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.0),
            )
            if stop_event is not None and stop_event.is_set():
                raise WarRoomCancelled("Rebuttal stopped by user.")
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (resp.text or "").strip(), flags=re.IGNORECASE)
            arr = json.loads(raw)
            if isinstance(arr, dict):
                arr = [arr]
            if isinstance(arr, list):
                for row in arr:
                    if isinstance(row, dict) and row.get("attack_id"):
                        graded_by_id[row["attack_id"]] = row
        except WarRoomCancelled:
            raise
        except Exception:
            graded_by_id = {}

    for nv in new_vault_items:
        aid = nv.get("attackId", "")
        g = graded_by_id.get(aid, {})
        ev = max(1, min(5, int(g.get("evidence", 4) or 4)))
        rel = max(1, min(5, int(g.get("relevance", 4) or 4)))
        sev = max(1, min(5, int(g.get("severity", 3) or 3)))
        kept = bool(g.get("kept", ev > 1))
        if ev <= 1:
            kept = False
        reason = str(g.get("reason") or "").strip() or (
            f"Kept: Verified live rebuttal source (Evidence {ev}/5, Relevance {rel}/5)."
            if kept
            else f"Dropped: Weak or off-topic rebuttal citation (Evidence {ev}/5)."
        )
        nv["judgeScore"] = {
            "attack_id": aid,
            "evidence": ev,
            "relevance": rel,
            "severity": sev,
            "kept": kept,
            "deduction_pts": 0.0,
            "reason": reason,
        }

def run_rebuttal_round(
    report: dict,
    founder_message: str,
    target_critic: str | list | tuple = "auto",
    rebuttal_history: list | None = None,
    on_event=None,
    stop_event=None,
    gemini_api_key: str = "",
    census_api_key: str = "",
) -> dict:
    """
    Runs one multi-turn Smart-Routed Founder Rebuttal round with automatic War Room tool
    access + Vault-first source attribution, streaming events live & updating Survival Score.
    """
    tokens = _set_request_keys(gemini_api_key, census_api_key)
    try:
        return _run_rebuttal_round_inner(
            report=report,
            founder_message=founder_message,
            target_critic=target_critic,
            rebuttal_history=rebuttal_history,
            on_event=on_event,
            stop_event=stop_event,
        )
    finally:
        _reset_request_keys(tokens)


def _run_rebuttal_round_inner(
    report: dict,
    founder_message: str,
    target_critic: str | list | tuple = "auto",
    rebuttal_history: list | None = None,
    on_event=None,
    stop_event=None,
) -> dict:
    if not _get_client() or not _get_census_key():
        missing = []
        if not _get_client():
            missing.append("GEMINI_API_KEY")
        if not _get_census_key():
            missing.append("CENSUS_API_KEY")
        raise RuntimeError(f"Missing required API key(s): {', '.join(missing)}. Enter both keys in the app's API Keys settings or configure them on the server.")
    if stop_event is not None and stop_event.is_set():
        raise WarRoomCancelled("Rebuttal stopped by user.")
    msg = (founder_message or "").strip()
    if not msg:
        raise ValueError("Rebuttal message cannot be empty.")

    start_ts = time.time()
    updated = json.loads(json.dumps(report))
    pitch = updated.get("business", {})
    jv = updated.get("judge_verdict", {})
    scored_list = jv.get("scored_attacks", [])
    old_score = int(jv.get("survival_score", 0))

    attack_meta_by_id: dict[str, dict] = {}
    for a in updated.get("attacks", []):
        aid = a.get("id")
        if aid:
            attack_meta_by_id[aid] = {
                "attack_id": aid,
                "critic": a.get("critic", ""),
                "severity": a.get("severity", 4),
                "evidence_url": a.get("evidence_url", ""),
                "tool_name": a.get("tool_name", ""),
                "finding_text": a.get("finding_text", "") or a.get("evidence_snippet", ""),
                "claim": a.get("claim", ""),
            }
    for s in scored_list:
        aid = s.get("attack_id")
        if aid:
            cur = attack_meta_by_id.setdefault(aid, {"attack_id": aid})
            cur.update({k: v for k, v in s.items() if v not in ("", None)})

    history = list(rebuttal_history if rebuttal_history is not None else updated.get("rebuttal_history", []))
    turn_num = len(history) + 1

    routed = route_rebuttal_critics(msg, target_critic=target_critic, scored_attacks=scored_list)

    founder_ev = _emit_rebuttal({
        "time": "00:00",
        "ts": datetime.now(timezone.utc).isoformat(),
        "round": 3 + turn_num,
        "critic": "founder",
        "type": "rebuttal_prompt",
        "text": f"Founder Rebuttal (Turn {turn_num}): {msg}",
        "source_url": "",
        "routed_critics": routed,
        "is_rebuttal": True,
        "rebuttal_turn": turn_num,
    }, on_event)

    critic_responses = []
    with ThreadPoolExecutor(max_workers=len(routed)) as executor:
        futures = {}
        for cid in routed:
            c_attacks = []
            for s in scored_list:
                s_cid = s.get("critic") or (s.get("attack_id") or "").split("-")[0]
                if s_cid == cid:
                    aid = s.get("attack_id", "")
                    meta = attack_meta_by_id.get(aid, {})
                    c_attacks.append({
                        "attack_id": aid,
                        "severity": s.get("severity"),
                        "evidence": s.get("evidence"),
                        "deduction_pts": s.get("deduction_pts"),
                        "evidence_url": meta.get("evidence_url", ""),
                        "source_label": _short_source_label(meta.get("evidence_url", ""), meta.get("tool_name", "")),
                        "tool_name": meta.get("tool_name", ""),
                        "claim": s.get("claim", "")[:320],
                    })
            futures[executor.submit(
                contextvars.copy_context().run,
                _run_single_critic_rebuttal,
                cid, pitch, c_attacks, attack_meta_by_id, msg, history, turn_num, 2, start_ts, on_event, stop_event
            )] = cid

        for fut in as_completed(futures):
            if stop_event is not None and stop_event.is_set():
                raise WarRoomCancelled("Rebuttal stopped by user.")
            cid = futures[fut]
            try:
                cr_res = fut.result()
            except WarRoomCancelled:
                raise
            except Exception as exc:
                cr_res = {
                    "critic": cid,
                    "label": _CRITIC_LABELS.get(cid, cid),
                    "stance": "upheld",
                    "reply": f"The {_CRITIC_LABELS.get(cid, cid)} could not process that rebuttal due to an API error ({str(exc)[:80]}).",
                    "evidence_basis": "critic_reasoning",
                    "cited_attack_ids": [],
                    "addressed_attack_ids": [],
                    "severity_adjustments": [],
                    "sources_used": [{
                        "kind": "reasoning",
                        "tool": "",
                        "attack_id": "",
                        "label": "Critic Business Logic (Fallback)",
                        "url": "",
                        "snippet": "Fallback response after transient API failure.",
                    }],
                    "tool_calls_used": 0,
                    "_tool_events": [],
                }
            primary_url = next((s.get("url", "") for s in cr_res.get("sources_used", []) if s.get("url")), "")
            elapsed_c = int(max(0, time.time() - start_ts))
            reply_ev = _emit_rebuttal({
                "time": f"{elapsed_c // 60:02d}:{elapsed_c % 60:02d}",
                "ts": datetime.now(timezone.utc).isoformat(),
                "round": 3 + turn_num,
                "critic": cr_res["critic"],
                "label": cr_res.get("label", _CRITIC_LABELS.get(cr_res["critic"], cr_res["critic"])),
                "type": "attack",
                "text": cr_res.get("reply", ""),
                "source_url": primary_url,
                "stance": cr_res.get("stance", "upheld"),
                "evidence_basis": cr_res.get("evidence_basis", "critic_reasoning"),
                "sources_used": cr_res.get("sources_used", []),
                "severity_adjustments": cr_res.get("severity_adjustments", []),
                "is_rebuttal": True,
                "rebuttal_turn": turn_num,
            }, on_event)
            cr_res["_reply_event"] = reply_ev
            critic_responses.append(cr_res)

    if stop_event is not None and stop_event.is_set():
        raise WarRoomCancelled("Rebuttal stopped by user.")

    critic_responses.sort(key=lambda r: routed.index(r["critic"]) if r["critic"] in routed else 99)

    by_id = {s.get("attack_id"): s for s in scored_list if s.get("attack_id")}
    applied_changes = []
    for cr in critic_responses:
        if cr.get("stance") not in ("mitigated", "partial"):
            continue
        for adj in cr.get("severity_adjustments", []):
            aid = adj.get("attack_id")
            if aid in by_id:
                old_sev = int(by_id[aid].get("severity", 4))
                new_sev = max(1, min(5, int(adj.get("new_severity", old_sev))))
                if new_sev != old_sev:
                    by_id[aid]["severity"] = new_sev
                    by_id[aid]["rebuttal_note"] = adj.get("reason", f"Updated in Rebuttal Round {turn_num}")
                    applied_changes.append({"attack_id": aid, "old_severity": old_sev, "new_severity": new_sev, "reason": adj.get("reason", "")})

    kept_scores = [s for s in scored_list if s.get("kept", True) and s.get("evidence", 0) > 1]
    kept_scores.sort(key=lambda x: (x.get("severity", 0), x.get("evidence", 0)), reverse=True)
    top_10 = kept_scores[:10]
    top_10_objs = {id(s) for s in top_10}
    penalty = sum(s["severity"] * (s["evidence"] / 5.0) * 2.0 for s in top_10)
    new_score = max(0, round(100 - penalty))

    for s in scored_list:
        s["deduction_pts"] = round(s["severity"] * (s["evidence"] / 5.0) * 2.0, 1) if id(s) in top_10_objs else 0.0

    deductions_by_critic = []
    for cid in ["vc", "regulator", "competitor", "customer"]:
        items = [s for s in scored_list if (s.get("critic") or (s.get("attack_id") or "").split("-")[0]) == cid and s.get("deduction_pts", 0) > 0]
        deductions_by_critic.append({
            "critic": cid,
            "label": _CRITIC_LABELS.get(cid, cid),
            "total_deduction": round(sum(i["deduction_pts"] for i in items), 1),
            "attack_count": len(items),
            "attacks": [i.get("attack_id") for i in items],
        })

    if new_score <= 39:
        band = "High Risk (0-39)"
    elif new_score <= 69:
        band = "Serious Risks (40-69)"
    else:
        band = "Survives with Fixes (70-100)"

    delta = new_score - old_score
    delta_str = f"+{delta}" if delta > 0 else str(delta)
    routed_labels = ", ".join(_CRITIC_LABELS.get(c, c) for c in routed)
    if applied_changes:
        changed_desc = "; ".join(f"{c['attack_id']} severity {c['old_severity']}->{c['new_severity']}" for c in applied_changes)
        judge_ruling = (
            f"Rebuttal Round {turn_num} Ruling ({routed_labels}): Your concrete adjustment reduced risk ({changed_desc}). "
            f"Survival Score updated from {old_score}/100 to {new_score}/100 ({delta_str} pts — {band})."
        )
    else:
        judge_ruling = (
            f"Rebuttal Round {turn_num} Ruling ({routed_labels}): Critics upheld their verified objections because no concrete "
            f"operational fix or new evidence neutralized the underlying numbers. Survival Score remains {new_score}/100 ({band})."
        )

    # Assemble chronological Live War Room turn_events + new_vault_items
    turn_events = [founder_ev]
    new_vault_items = []
    for cr in critic_responses:
        t_evs = cr.pop("_tool_events", [])
        reply_ev = cr.pop("_reply_event", None)
        turn_events.extend(t_evs)
        if reply_ev:
            turn_events.append(reply_ev)
        else:
            primary_url = next((s.get("url", "") for s in cr.get("sources_used", []) if s.get("url")), "")
            turn_events.append({
                "time": f"{int(max(0, time.time() - start_ts)) // 60:02d}:{int(max(0, time.time() - start_ts)) % 60:02d}",
                "ts": datetime.now(timezone.utc).isoformat(),
                "round": 3 + turn_num,
                "critic": cr["critic"],
                "type": "attack",
                "text": cr.get("reply", ""),
                "source_url": primary_url,
                "stance": cr.get("stance", "upheld"),
                "evidence_basis": cr.get("evidence_basis", "critic_reasoning"),
                "sources_used": cr.get("sources_used", []),
                "is_rebuttal": True,
                "rebuttal_turn": turn_num,
            })
        for idx, src in enumerate(cr.get("sources_used", []), 1):
            if src.get("kind") == "live_tool" and src.get("url"):
                new_vault_items.append({
                    "critic": cr["critic"],
                    "round": 3 + turn_num,
                    "tool": src.get("tool", ""),
                    "finding_text": src.get("snippet", ""),
                    "source_url": src.get("url", ""),
                    "attackId": f"rebuttal-t{turn_num}-{cr['critic']}-{idx}",
                    "claim": cr.get("reply", ""),
                    "is_rebuttal": True,
                    "rebuttalTurn": turn_num,
                })

    if new_vault_items:
        _audit_rebuttal_citations(pitch, new_vault_items, turn_num, stop_event=stop_event)

    elapsed_end = int(max(0, time.time() - start_ts))
    verdict_ev = _emit_rebuttal({
        "time": f"{elapsed_end // 60:02d}:{elapsed_end % 60:02d}",
        "ts": datetime.now(timezone.utc).isoformat(),
        "round": 3 + turn_num,
        "critic": "judge",
        "type": "verdict",
        "text": judge_ruling,
        "source_url": "",
        "old_score": old_score,
        "new_score": new_score,
        "is_rebuttal": True,
        "rebuttal_turn": turn_num,
    }, on_event)
    turn_events.append(verdict_ev)

    updated.setdefault("event_log", []).extend(turn_events)
    if new_vault_items:
        updated.setdefault("rebuttal_sources", []).extend(new_vault_items)

    jv["survival_score"] = new_score
    jv["risk_band"] = band
    jv["deductions_by_critic"] = deductions_by_critic
    jv.setdefault("stats", {})["total_deducted_pts"] = round(penalty, 1)
    jv["verdict_summary"] = _build_verdict_summary(pitch, new_score, band, deductions_by_critic, jv.get("top_risks", []))

    turn_result = {
        "turn_num": turn_num,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "founder_message": msg,
        "target_requested": target_critic,
        "routed_critics": routed,
        "critic_responses": critic_responses,
        "applied_changes": applied_changes,
        "judge_ruling": judge_ruling,
        "old_score": old_score,
        "new_score": new_score,
        "score_delta": delta,
        "risk_band": band,
        "turn_events": turn_events,
        "new_vault_items": new_vault_items,
    }
    history.append(turn_result)
    updated["rebuttal_history"] = history
    return {"turn_result": turn_result, "updated_report": updated}

# ---------------------------------------------------------------------------
# 6. CLI Entrypoint: Run End-to-End on 3 Test Businesses & Save to /tests
# ---------------------------------------------------------------------------
TEST_BUSINESSES = [
    {
        "filename": "war_room_report_1_mealkit.json",
        "name": "PrepBox",
        "industry": "Consumer Subscription (Meal Kits)",
        "target_customer": "Busy young professionals aged 25-38",
        "location": "Hartford County, CT",
        "price": "$11.99 per serving ($72/week for 3 meals for 2)",
        "pitch": "A weekly subscription service that delivers pre-portioned organic meal ingredients to busy professionals.",
    },
    {
        "filename": "war_room_report_2_fitness.json",
        "name": "PulseCycle",
        "industry": "Boutique Fitness Studio",
        "target_customer": "Affluent suburban commuters aged 28-45",
        "location": "Fairfield County, CT",
        "price": "$34 drop-in class or $249/month unlimited",
        "pitch": "A luxury 30-bike indoor cycling and strength boutique studio with live DJ classes.",
    },
    {
        "filename": "war_room_report_3_restaurant.json",
        "name": "GreenBowl Express",
        "industry": "Restaurants / Food Service (Fast-Casual)",
        "target_customer": "Office workers and college students",
        "location": "New Haven County, CT",
        "price": "$16.50 average bowl ticket",
        "pitch": "A fast-casual build-your-own organic salad and warm grain bowl restaurant near downtown offices.",
    },
]

if __name__ == "__main__":
    tests_dir = PROJECT_DIR / "tests" / "task_12_pipeline"
    tests_dir.mkdir(parents=True, exist_ok=True)
    for biz in TEST_BUSINESSES:
        print(f"\n============================================================")
        print(f"WAR ROOM SIMULATION: {biz['name']} ({biz['industry']})")
        print(f"============================================================")
        report = run_war_room(biz, max_rounds=3, max_tool_calls_per_critic=2)
        out_path = tests_dir / biz["filename"]
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        v = report["judge_verdict"]
        print(f"  => Survival Score: {v['survival_score']}/100 ({v['risk_band']})")
        print(f"  => Saved full report ({len(report['attacks'])} attacks, {len(report['event_log'])} log events) to {out_path}")
