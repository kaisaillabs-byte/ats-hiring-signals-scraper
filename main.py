#!/usr/bin/env python3
"""Multi-ATS B2B Hiring, Salary & Tech-Stack Signals Scraper (Greenhouse, Lever, Ashby)."""
import asyncio
import html
import json
import re
import sys
from datetime import datetime, timezone
import httpx

TECH_PATTERNS = [
    ("Python", r"\bpython\b"),
    ("TypeScript", r"\btypescript\b"),
    ("Rust", r"\brust\b"),
    ("Go", r"\bgolang\b|\bgo\s+programming\b"),
    ("React", r"\breact(?:\.js|js)?\b"),
    ("Next.js", r"\bnext\.?js\b"),
    ("Kubernetes", r"\bkubernetes\b|\bk8s\b"),
    ("Terraform", r"\bterraform\b"),
    ("AWS", r"\baws\b|amazon web services"),
    ("GCP", r"\bgcp\b|google cloud"),
    ("Azure", r"\bazure\b"),
    ("Snowflake", r"\bsnowflake\b"),
    ("Databricks", r"\bdatabricks\b"),
    ("dbt", r"\bdbt\b"),
    ("Postgres", r"\bpostgres(?:ql)?\b"),
    ("Kafka", r"\bkafka\b"),
    ("LLM/AI Agents", r"\bllm(?:s)?\b|\bmcp\b|\blangchain\b|\brag\b|\bopenai\b|\banthropic\b"),
    ("PyTorch", r"\bpytorch\b"),
    ("Salesforce", r"\bsalesforce\b"),
    ("HubSpot", r"\bhubspot\b"),
    ("n8n/Automation", r"\bn8n\b|\bclay\b|\bzapier\b"),
]

SALARY_RE = re.compile(r"(\$[0-9]{2,3}(?:,[0-9]{3})?(?:\s*[kK])?\s*(?:[-–—]|to)\s*\$[0-9]{2,3}(?:,[0-9]{3})?(?:\s*[kK])?)")


def strip_html(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def detect_stack(text: str) -> list[str]:
    found = []
    for label, pat in TECH_PATTERNS:
        if re.search(pat, text, re.I):
            found.append(label)
    return found


def parse_board_spec(spec: str) -> tuple[str, str]:
    s = spec.strip().rstrip("/")
    if ":" in s and not s.startswith("http"):
        prov, slug = s.split(":", 1)
        return prov.strip().lower(), slug.strip()
    if "ashbyhq.com/" in s:
        return "ashby", s.split("ashbyhq.com/", 1)[1].split("/")[0]
    if "greenhouse.io/" in s:
        return "greenhouse", s.split("greenhouse.io/", 1)[1].split("/")[0]
    if "lever.co/" in s:
        return "lever", s.split("lever.co/", 1)[1].split("/")[0]
    return "greenhouse", s


async def scrape_ashby(client: httpx.AsyncClient, slug: str) -> list[dict]:
    r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", params={"includeCompensation": "true"})
    if r.status_code != 200:
        return []
    jobs = r.json().get("jobs") or []
    out = []
    for j in jobs:
        plain = strip_html(j.get("descriptionPlain") or j.get("descriptionHtml") or "")
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        if not comp:
            m = SALARY_RE.search(plain)
            comp = m.group(1) if m else None
        loc = j.get("location") or ""
        is_remote = bool(j.get("isRemote")) or "remote" in loc.lower() or str(j.get("workplaceType") or "").lower() == "remote"
        out.append({
            "ats_provider": "ashby",
            "company_slug": slug,
            "job_id": j.get("id"),
            "job_title": j.get("title"),
            "department": j.get("department") or j.get("team"),
            "employment_type": j.get("employmentType"),
            "location": loc,
            "is_remote": is_remote,
            "compensation_summary": comp,
            "detected_tech_stack": detect_stack(f"{j.get('title','')} {plain}"),
            "description_excerpt": plain[:500],
            "published_at": j.get("publishedAt"),
            "apply_url": j.get("jobUrl") or j.get("applyUrl"),
            "scraped_at": datetime.now(timezone.utc).isoformat(),
        })
    return out


async def scrape_greenhouse(client: httpx.AsyncClient, slug: str) -> list[dict]:
    r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})
    if r.status_code != 200:
        return []
    jobs = r.json().get("jobs") or []
    out = []
    for j in jobs:
        plain = strip_html(j.get("content") or "")
        m = SALARY_RE.search(plain)
        depts = [d.get("name") for d in (j.get("departments") or []) if d.get("name")]
        loc = (j.get("location") or {}).get("name") or ""
        out.append({
            "ats_provider": "greenhouse",
            "company_slug": slug,
            "job_id": str(j.get("id")),
            "job_title": j.get("title"),
            "department": ", ".join(depts) if depts else None,
            "employment_type": "FullTime",
            "location": loc,
            "is_remote": "remote" in loc.lower() or "anywhere" in loc.lower(),
            "compensation_summary": m.group(1) if m else None,
            "detected_tech_stack": detect_stack(f"{j.get('title','')} {plain}"),
            "description_excerpt": plain[:500],
            "published_at": j.get("updated_at"),
            "apply_url": j.get("absolute_url"),
            "scraped_at": datetime.now(timezone.utc).isoformat(),
        })
    return out


async def scrape_lever(client: httpx.AsyncClient, slug: str) -> list[dict]:
    r = await client.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    if r.status_code != 200 or not isinstance(r.json(), list):
        return []
    out = []
    for j in r.json():
        cats = j.get("categories") or {}
        plain = strip_html((j.get("descriptionPlain") or j.get("description") or "") + " " + (j.get("additionalPlain") or ""))
        sr = j.get("salaryRange") or {}
        comp = None
        if sr.get("min") and sr.get("max"):
            comp = f"{sr.get('currency','USD')} {sr.get('min'):,}-{sr.get('max'):,} ({sr.get('interval','year')})"
        else:
            m = SALARY_RE.search(plain)
            comp = m.group(1) if m else None
        loc = cats.get("location") or ""
        wt = str(j.get("workplaceType") or "").lower()
        created_ms = j.get("createdAt")
        pub = datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).isoformat() if isinstance(created_ms, (int, float)) else None
        out.append({
            "ats_provider": "lever",
            "company_slug": slug,
            "job_id": j.get("id"),
            "job_title": j.get("text"),
            "department": cats.get("department") or cats.get("team"),
            "employment_type": cats.get("commitment"),
            "location": loc,
            "is_remote": wt == "remote" or "remote" in loc.lower(),
            "compensation_summary": comp,
            "detected_tech_stack": detect_stack(f"{j.get('text','')} {plain}"),
            "description_excerpt": plain[:500],
            "published_at": pub,
            "apply_url": j.get("hostedUrl") or j.get("applyUrl"),
            "scraped_at": datetime.now(timezone.utc).isoformat(),
        })
    return out


async def run_scraper(inp: dict) -> list[dict]:
    boards = inp.get("boards") or ["ashby:linear", "greenhouse:cloudflare", "lever:palantir"]
    kw = str(inp.get("roleKeyword") or "").strip().lower()
    only_remote = bool(inp.get("onlyRemote", False))
    max_items = int(inp.get("maxItems") or 100)

    results = []
    async with httpx.AsyncClient(follow_redirects=True, timeout=25.0, headers={"User-Agent": "ATSHiringSignalsScraper/1.0"}) as client:
        for spec in boards:
            if len(results) >= max_items:
                break
            prov, slug = parse_board_spec(str(spec))
            if prov == "ashby":
                rows = await scrape_ashby(client, slug)
            elif prov == "lever":
                rows = await scrape_lever(client, slug)
            else:
                rows = await scrape_greenhouse(client, slug)

            for row in rows:
                if only_remote and not row["is_remote"]:
                    continue
                if kw:
                    hay = f"{row.get('job_title','')} {row.get('department','')} {row.get('description_excerpt','')} {' '.join(row.get('detected_tech_stack',[]))}".lower()
                    if kw not in hay:
                        continue
                results.append(row)
                if len(results) >= max_items:
                    break

    return results[:max_items]


async def main():
    try:
        from apify import Actor
        async with Actor:
            inp = await Actor.get_input() or {}
            rows = await run_scraper(inp)
            for row in rows:
                await Actor.push_data(row)
                try:
                    cr = await Actor.charge(event_name="job_signal_scraped", count=1)
                    if getattr(cr, "event_charge_limit_reached", False):
                        break
                except Exception:
                    pass
            Actor.log.info(f"Extracted {len(rows)} multi-ATS B2B hiring & tech-stack signal records.")
    except ImportError:
        inp = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {"boards": ["ashby:linear", "lever:palantir"], "maxItems": 4}
        print(json.dumps(await run_scraper(inp), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
