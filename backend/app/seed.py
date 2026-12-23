from datetime import datetime, timedelta, timezone
import json
from sqlmodel import Session, select

from .models import AnswerBankItem, Company, Contact, Job, Profile, TimelineEvent
from .services.ats import canonicalize_url, compute_dedup_hash, detect_ats_type, infer_work_mode
from .services.scoring import score_job


def ensure_baseline_rows(session: Session) -> None:
    """Create an editable empty profile and starter answer-bank prompts on first boot."""
    profile = session.get(Profile, 1)
    if not profile:
        profile = Profile(
            id=1,
            work_modes_json=json.dumps(["remote", "hybrid"]),
            salary_currency="INR",
        )
        session.add(profile)

    existing_answers = session.exec(select(AnswerBankItem)).first()
    if not existing_answers:
        starters = [
            AnswerBankItem(
                question="Why are you interested in this role?",
                keywords_csv="why,interest,motivation,company,role",
                answer="",
                category="motivation",
            ),
            AnswerBankItem(
                question="What is your notice period / earliest start date?",
                keywords_csv="notice,start date,joining,availability,earliest",
                answer="",
                category="logistics",
            ),
            AnswerBankItem(
                question="What are your compensation / CTC expectations?",
                keywords_csv="salary,compensation,ctc,expected,pay,rate",
                answer="",
                category="compensation",
            ),
        ]
        session.add_all(starters)

    session.commit()


def load_demo_data(session: Session) -> dict[str, int]:
    """Idempotently populate realistic sample jobs/companies across all target platforms."""
    ensure_baseline_rows(session)
    now = datetime.now(timezone.utc)

    profile = session.get(Profile, 1)
    if profile and not profile.full_name:
        profile.full_name = "Alex Demo"
        profile.headline = "Software Engineer — Backend & Full-Stack"
        profile.target_roles_json = json.dumps(["Software Engineer", "Backend Engineer", "Full Stack Engineer"])
        profile.skills_json = json.dumps(["Python", "TypeScript", "React", "FastAPI", "PostgreSQL", "Docker", "AWS", "System Design"])
        profile.preferred_locations_json = json.dumps(["Bengaluru", "Remote", "India"])
        profile.work_modes_json = json.dumps(["remote", "hybrid"])
        session.add(profile)
        session.commit()

    sample_companies = [
        ("Stripe (Sample)", "greenhouse", "stripe", "https://boards.greenhouse.io/stripe", False),
        ("Linear (Sample)", "ashby", "linear", "https://jobs.ashbyhq.com/linear", False),
        ("Spotify (Sample)", "lever", "spotify", "https://jobs.lever.co/spotify", False),
        ("Acme Cloud (Sample)", "workday", "", "https://acme.wd5.myworkdayjobs.com/careers", False),
        ("Nova Labs (Sample)", "instahyre", "", "https://www.instahyre.com/", False),
    ]
    company_map: dict[str, Company] = {}
    added_companies = 0
    for name, ats_type, slug, careers_url, watchlisted in sample_companies:
        existing = session.exec(select(Company).where(Company.name == name)).first()
        if not existing:
            existing = Company(
                name=name,
                ats_type=ats_type,
                board_slug=slug,
                careers_url=careers_url,
                is_watchlisted=watchlisted,
                notes="Sample entry — edit or replace with your target companies.",
            )
            session.add(existing)
            session.flush()
            added_companies += 1
        company_map[name] = existing

    sample_jobs = [
        {
            "company_name": "Stripe (Sample)",
            "title": "Backend Software Engineer",
            "url": "https://boards.greenhouse.io/stripe/jobs/demo-1001",
            "location": "Bengaluru, India",
            "work_mode": "hybrid",
            "salary_text": "35-50 LPA",
            "status": "interview",
            "jd_raw": "Build reliable payment APIs using Python, Go, PostgreSQL, Docker, and AWS. Strong System Design fundamentals.",
            "notes": "Demo: System design round scheduled next week.",
            "applied_at": now - timedelta(days=9),
            "follow_up_at": now + timedelta(days=2),
            "source": "demo",
        },
        {
            "company_name": "Linear (Sample)",
            "title": "Full Stack Engineer",
            "url": "https://jobs.ashbyhq.com/linear/demo-1002",
            "location": "Remote",
            "work_mode": "remote",
            "salary_text": "$150k-$185k",
            "status": "shortlisted",
            "jd_raw": "Work across TypeScript, React, Node.js, and PostgreSQL crafting fast collaborative software.",
            "notes": "Demo: Tailor resume to emphasize React performance work.",
            "source": "demo",
        },
        {
            "company_name": "Spotify (Sample)",
            "title": "Senior Backend Engineer",
            "url": "https://jobs.lever.co/spotify/demo-1003",
            "location": "Remote / London",
            "work_mode": "remote",
            "salary_text": "Competitive",
            "status": "tailored",
            "jd_raw": "Scale streaming services with Python, FastAPI, Kafka, Docker, and distributed System Design.",
            "notes": "Demo: Resume variant ready, review cover letter before applying.",
            "source": "demo",
        },
        {
            "company_name": "Acme Cloud (Sample)",
            "title": "Platform Engineer",
            "url": "https://acme.wd5.myworkdayjobs.com/careers/job/demo-1004",
            "location": "Hyderabad, India",
            "work_mode": "hybrid",
            "salary_text": "28-40 LPA",
            "status": "applied",
            "jd_raw": "Own developer platform tooling using Python, AWS, Terraform, Docker, and Kubernetes.",
            "notes": "Demo: Applied via Workday portal; follow up in a few days.",
            "applied_at": now - timedelta(days=10),
            "follow_up_at": now - timedelta(days=1),
            "source": "demo",
        },
        {
            "company_name": "Nova Labs (Sample)",
            "title": "Full Stack Software Engineer",
            "url": "https://www.instahyre.com/job-demo-1005-nova-labs/",
            "location": "Bengaluru, India",
            "work_mode": "hybrid",
            "salary_text": "25-35 LPA",
            "status": "screening",
            "jd_raw": "Build customer-facing SaaS workflows with React, TypeScript, Python, FastAPI, and PostgreSQL.",
            "notes": "Demo: Recruiter reached out on Instahyre.",
            "applied_at": now - timedelta(days=5),
            "follow_up_at": now + timedelta(days=3),
            "source": "demo",
        },
        {
            "company_name": "DataFlow Inc (Sample)",
            "title": "Software Engineer II",
            "url": "https://www.linkedin.com/jobs/view/demo-1006/",
            "location": "Pune, India",
            "work_mode": "onsite",
            "salary_text": "20-28 LPA",
            "status": "discovered",
            "jd_raw": "Backend API development in Python, Django, SQL, and Docker.",
            "notes": "Demo: Clipped from LinkedIn alert email.",
            "source": "demo",
        },
        {
            "company_name": "FinEdge (Sample)",
            "title": "SDE-2 Backend",
            "url": "https://in.indeed.com/viewjob?jk=demo1007",
            "location": "Remote, India",
            "work_mode": "remote",
            "salary_text": "30 LPA",
            "status": "assessment",
            "jd_raw": "High-throughput fintech backend in Python, FastAPI, Redis, PostgreSQL, and AWS.",
            "notes": "Demo: Take-home OA due in 48 hours.",
            "applied_at": now - timedelta(days=4),
            "follow_up_at": now + timedelta(days=1),
            "source": "demo",
        },
    ]

    added_jobs = 0
    for item in sample_jobs:
        canon = canonicalize_url(item["url"])
        if session.exec(select(Job).where(Job.canonical_url == canon)).first():
            continue
        ats_type = detect_ats_type(canon)
        company = company_map.get(item["company_name"])
        work_mode = item.get("work_mode") or infer_work_mode(item["location"], item["jd_raw"])
        score, details = score_job(
            profile,
            company_name=item["company_name"],
            title=item["title"],
            location=item["location"],
            work_mode=work_mode,
            jd_raw=item["jd_raw"],
        )
        job = Job(
            company_id=company.id if company else None,
            company_name=item["company_name"],
            title=item["title"],
            location=item["location"],
            work_mode=work_mode,
            salary_text=item.get("salary_text", ""),
            canonical_url=canon,
            apply_url=canon,
            dedup_hash=compute_dedup_hash(item["company_name"], item["title"], item["location"]),
            source=item["source"],
            ats_type=ats_type,
            jd_raw=item["jd_raw"],
            status=item["status"],
            match_score=score,
            match_details_json=json.dumps(details),
            notes=item.get("notes", ""),
            applied_at=item.get("applied_at"),
            follow_up_at=item.get("follow_up_at"),
        )
        session.add(job)
        session.flush()
        session.add(TimelineEvent(job_id=job.id, event_type="created", summary="Loaded via sample demo data."))
        added_jobs += 1

    existing_contact = session.exec(select(Contact).where(Contact.name == "Priya Sharma (Sample)")).first()
    if not existing_contact:
        session.add(
            Contact(
                company_id=company_map["Nova Labs (Sample)"].id if "Nova Labs (Sample)" in company_map else None,
                company_name="Nova Labs (Sample)",
                name="Priya Sharma (Sample)",
                role="Technical Recruiter",
                email="recruiter@example.com",
                relationship_type="recruiter",
                notes="Sample recruiter entry from Instahyre outreach.",
                last_contacted_at=now - timedelta(days=2),
            )
        )

    session.commit()
    return {"added_companies": added_companies, "added_jobs": added_jobs}
