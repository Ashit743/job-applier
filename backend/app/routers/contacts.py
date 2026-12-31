from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from ..database import get_session
from ..models import Company, Contact, Job
from ..schemas import ContactCreate, ContactRead, ContactUpdate

router = APIRouter(prefix="/api/contacts", tags=["contacts"])


@router.get("", response_model=list[ContactRead])
def list_contacts(session: Session = Depends(get_session)) -> list[ContactRead]:
    rows = session.exec(select(Contact).order_by(Contact.created_at.desc())).all()
    return [ContactRead.model_validate(r, from_attributes=True) for r in rows]


@router.post("", response_model=ContactRead, status_code=201)
def create_contact(payload: ContactCreate, session: Session = Depends(get_session)) -> ContactRead:
    company_name = payload.company_name.strip()
    if payload.company_id is not None and not company_name:
        company = session.get(Company, payload.company_id)
        if company is not None:
            company_name = company.name
    if payload.job_id is not None and not company_name:
        job = session.get(Job, payload.job_id)
        if job is not None:
            company_name = job.company_name
    rel_type = payload.relationship_type.strip() or "recruiter"
    name = payload.name.strip()
    if not name:
        name = "LinkedIn Contact" if (payload.linkedin_url.strip() or rel_type == "referral") else ""
    contact = Contact(
        company_id=payload.company_id,
        company_name=company_name,
        job_id=payload.job_id,
        name=name,
        role=payload.role.strip(),
        email=payload.email.strip(),
        linkedin_url=payload.linkedin_url.strip(),
        relationship_type=rel_type,
        notes=payload.notes.strip(),
        last_contacted_at=payload.last_contacted_at,
    )
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return ContactRead.model_validate(contact, from_attributes=True)


@router.patch("/{contact_id}", response_model=ContactRead)
def update_contact(
    contact_id: int, payload: ContactUpdate, session: Session = Depends(get_session)
) -> ContactRead:
    contact = session.get(Contact, contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    for field in (
        "company_id",
        "company_name",
        "job_id",
        "name",
        "role",
        "email",
        "linkedin_url",
        "relationship_type",
        "notes",
        "last_contacted_at",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(contact, field, val.strip() if isinstance(val, str) else val)
    session.add(contact)
    session.commit()
    session.refresh(contact)
    return ContactRead.model_validate(contact, from_attributes=True)


@router.delete("/{contact_id}", status_code=204)
def delete_contact(contact_id: int, session: Session = Depends(get_session)) -> None:
    contact = session.get(Contact, contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="Contact not found")
    session.delete(contact)
    session.commit()
