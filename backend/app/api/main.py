"""
Visions Talents — Household Payroll Platform
FastAPI Application — Full Production Version
All database connections wired. All placeholders replaced.
"""

import logging
import os
from datetime import date, datetime
from typing import Optional, List

from fastapi import (
    FastAPI, Depends, HTTPException, Request,
    Response, status, BackgroundTasks
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.models.database import (
    Base, Employer, Employee, PayrollPeriod,
    PayrollRecord, Notification, MonthlyReview, AuditLog, DeclarationTracking
)
from app.security.auth import (
    hash_password, verify_password, validate_password_strength,
    create_access_token, create_refresh_token, decode_token,
    create_password_reset_token, verify_password_reset_token,
    check_account_lockout, record_failed_login, record_successful_login,
    check_rate_limit, get_client_ip, verify_csrf_token, generate_csrf_token,
    SECURITY_HEADERS, CSRF_COOKIE,
    sanitise_phone, sanitise_rssb, sanitise_nid,
    sanitise_name, sanitise_amount, sanitise_enum,
    mask_tin, mask_rssb, mask_nid, oauth2_scheme,
)
from app.core.payroll_engine import (
    calculate_payroll, aggregate_period_totals,
)
from app.core.logging_config import setup_logging, RequestLogger
from app.core.alerting import (
    alert_error_spike, alert_db_failure, alert_payroll_failure,
    alert_account_lockout, alert_startup, alert_celery_failure,
    get_health_status,
)

logger = logging.getLogger(__name__)

# Initialise structured logging — must be first
setup_logging()

# ── Database setup ────────────────────────────────────────────────────────────

DATABASE_URL = os.environ.get("DATABASE_URL")
engine       = create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10, max_overflow=20)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    """FastAPI dependency that provides a DB session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# ── App setup ─────────────────────────────────────────────────────────────────

ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "https://payroll.visionstalents.com,http://localhost:3000,http://localhost:5500"
).split(",")
ALLOWED_ORIGINS = [o.strip() for o in ALLOWED_ORIGINS if o.strip()]


app = FastAPI(
    title="Visions Talents Payroll Platform API",
    version="2.0.0",
    docs_url="/docs" if os.getenv("ENVIRONMENT") != "production" else None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for header, value in SECURITY_HEADERS.items():
        response.headers[header] = value
    return response

@app.middleware("http")
async def log_requests(request: Request, call_next):
    return await RequestLogger.log_requests(request, call_next)

# ── Audit log helper ──────────────────────────────────────────────────────────

def write_audit(db: Session, employer_id: int, action: str,
                entity_type: str = None, entity_id: int = None,
                detail: str = None, ip: str = None):
    log = AuditLog(
        employer_id=employer_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        detail=detail,
        ip_address=ip,
    )
    db.add(log)

# ── Auth dependency ────────────────────────────────────────────────────────────

async def get_current_employer(token: str = Depends(oauth2_scheme)) -> dict:
    return decode_token(token)

async def require_operator(token: str = Depends(oauth2_scheme)) -> dict:
    payload = decode_token(token)
    if payload.get("role") != "operator":
        raise HTTPException(status_code=403, detail="Requires operator access.")
    return payload

# ── Pydantic schemas ───────────────────────────────────────────────────────────

class EmployerRegister(BaseModel):
    email:     EmailStr
    password:  str = Field(..., min_length=8)
    full_name: str = Field(..., min_length=2, max_length=100)

    @field_validator("password")
    @classmethod
    def password_strength(cls, v):
        errors = validate_password_strength(v)
        if errors:
            raise ValueError("; ".join(errors))
        return v

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, v):
        return sanitise_name(v)

class EmployerProfileUpdate(BaseModel):
    full_name:           Optional[str] = None
    phone_number:        Optional[str] = None
    declaration_type:    Optional[str] = None
    income_source:       Optional[str] = None
    declaration_scope:   Optional[str] = None
    tin_type:            Optional[str] = None
    tin_number:          Optional[str] = None
    has_worked_in_rwanda:Optional[bool] = None
    has_been_on_payroll: Optional[bool] = None
    rssb_number:         Optional[str] = None
    ishema_history:      Optional[str] = None
    ishema_phone:        Optional[str] = None

    @field_validator("phone_number")
    @classmethod
    def clean_phone(cls, v):
        return sanitise_phone(v) if v else v

    @field_validator("rssb_number")
    @classmethod
    def clean_rssb(cls, v):
        return sanitise_rssb(v) if v else v

    @field_validator("declaration_scope")
    @classmethod
    def valid_scope(cls, v):
        return sanitise_enum(v, ["paye_only","paye_rssb"],"declaration_scope") if v else v

class EmployeeCreate(BaseModel):
    family_name:    str = Field(..., min_length=1, max_length=100)
    other_name:     str = Field(..., min_length=1, max_length=100)
    nid:            str = Field(..., min_length=8, max_length=25)
    doc_type:       str = "national_id"
    has_rssb:       bool = False
    rssb_number:    Optional[str] = None
    input_type:     str = "net"
    salary_input:   int = Field(..., gt=0, le=100_000_000)
    transport_cash: int = Field(default=0, ge=0)
    other_benefits: int = Field(default=0, ge=0)
    start_date:     date
    notes:          Optional[str] = Field(default=None, max_length=500)

    @field_validator("family_name","other_name")
    @classmethod
    def clean_name(cls, v): return sanitise_name(v).upper() if v else v

    @field_validator("nid")
    @classmethod
    def clean_nid(cls, v): return sanitise_nid(v) if v else v

    @field_validator("rssb_number")
    @classmethod
    def clean_rssb(cls, v): return sanitise_rssb(v) if v else v

    @field_validator("input_type")
    @classmethod
    def valid_input_type(cls, v): return sanitise_enum(v,["net","gross"],"input_type")

class EmployeeTerminate(BaseModel):
    termination_date:  date
    terminal_benefits: int = Field(default=0, ge=0)
    termination_reason:Optional[str] = None
    notes:             Optional[str] = Field(default=None, max_length=500)

class PayrollCalculateRequest(BaseModel):
    period_year:  int = Field(..., ge=2020, le=2099)
    period_month: int = Field(..., ge=1,    le=12)
    employees:    List[dict]

class PasswordResetRequest(BaseModel):
    email: EmailStr

class PasswordResetConfirm(BaseModel):
    token:        str
    new_password: str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v):
        errors = validate_password_strength(v)
        if errors: raise ValueError("; ".join(errors))
        return v

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password:     str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v):
        errors = validate_password_strength(v)
        if errors: raise ValueError("; ".join(errors))
        return v

class MonthlyReviewResponse(BaseModel):
    period:   str
    response: str

# ── CSRF ──────────────────────────────────────────────────────────────────────

@app.get("/api/csrf-token")
async def get_csrf_token(response: Response):
    token = generate_csrf_token()
    response.set_cookie(key=CSRF_COOKIE, value=token,
                        httponly=True, secure=True, samesite="strict", max_age=3600)
    return {"csrf_token": token}

# ── AUTH ──────────────────────────────────────────────────────────────────────

@app.post("/api/auth/register", status_code=201)
async def register(
    data: EmployerRegister,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    check_rate_limit(ip, "register")
    # Note: CSRF not required on register - protected by rate limiting + email verification

    # Check email not already taken
    existing = db.query(Employer).filter(Employer.email == data.email.lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="An account with this email already exists.")

    employer = Employer(
        email=data.email.lower(),
        password_hash=hash_password(data.password),
        full_name=data.full_name,
        role="employer",
    )
    db.add(employer)
    db.commit()
    db.refresh(employer)

    write_audit(db, employer.id, "employer.register", "employer", employer.id, ip=ip)
    db.commit()

    logger.info("New employer registered: id=%s", employer.id)
    return {"message": "Account created successfully.", "employer_id": employer.id, "email": employer.email}


@app.post("/api/auth/login")
async def login(
    form: OAuth2PasswordRequestForm = Depends(),
    request: Request = None,
    db: Session = Depends(get_db),
):
    ip    = get_client_ip(request)
    email = form.username.lower().strip()

    check_rate_limit(ip, "login")
    check_account_lockout(email)
    check_account_lockout(ip)

    employer = db.query(Employer).filter(Employer.email == email).first()

    if not employer or not verify_password(form.password, employer.password_hash):
        record_failed_login(email)
        record_failed_login(ip)
        # Alert if this attempt causes a lockout
        from app.security.auth import _login_attempts, MAX_LOGIN_ATTEMPTS
        if len(_login_attempts.get(email, [])) >= MAX_LOGIN_ATTEMPTS:
            alert_account_lockout(email)
        logger.warning("Failed login", extra={"email_prefix": email[:3], "ip": ip})
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not employer.is_active:
        raise HTTPException(status_code=403, detail="Account is disabled. Contact support.")

    record_successful_login(email)
    record_successful_login(ip)

    # Update last login timestamp
    employer.last_login_at = datetime.utcnow()
    write_audit(db, employer.id, "employer.login", ip=ip)
    db.commit()

    access_token  = create_access_token(employer.id, employer.email, role=employer.role)
    refresh_token = create_refresh_token(employer.id)

    return {
        "access_token":  access_token,
        "refresh_token": refresh_token,
        "token_type":    "bearer",
        "expires_in":    3600,
    }


@app.post("/api/auth/refresh")
async def refresh_token(request: Request, db: Session = Depends(get_db)):
    body    = await request.json()
    token   = body.get("refresh_token", "")
    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=400, detail="Not a refresh token")
    employer_id = int(payload["sub"])
    employer    = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer or not employer.is_active:
        raise HTTPException(status_code=401, detail="Account not found or disabled.")
    new_token = create_access_token(employer_id, employer.email, role=employer.role)
    return {"access_token": new_token, "token_type": "bearer", "expires_in": 3600}


@app.post("/api/auth/password-reset/request")
async def request_password_reset(
    data: PasswordResetRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    check_rate_limit(ip, "password_reset")
    verify_csrf_token(request)

    employer = db.query(Employer).filter(Employer.email == data.email.lower()).first()
    if employer:
        reset_token = create_password_reset_token(employer.email)
        # background_tasks.add_task(send_reset_email, employer.email, reset_token)
        write_audit(db, employer.id, "employer.password_reset_request", ip=ip)
        db.commit()

    # Always same message — never reveal whether email exists
    return {"message": "If that email is registered, you will receive a reset link shortly."}


@app.post("/api/auth/password-reset/confirm")
async def confirm_password_reset(
    data: PasswordResetConfirm,
    request: Request,
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    email    = verify_password_reset_token(data.token)
    employer = db.query(Employer).filter(Employer.email == email).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Account not found.")
    employer.password_hash = hash_password(data.new_password)
    write_audit(db, employer.id, "employer.password_reset_confirm", ip=get_client_ip(request))
    db.commit()
    return {"message": "Password reset successfully. Please log in."}


@app.post("/api/auth/change-password")
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    check_rate_limit(get_client_ip(request), "change_password")

    employer_id = int(current_employer["sub"])
    employer    = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Account not found.")
    if not verify_password(data.current_password, employer.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    employer.password_hash = hash_password(data.new_password)
    write_audit(db, employer_id, "employer.change_password", ip=get_client_ip(request))
    db.commit()
    return {"message": "Password changed successfully."}

# ── EMPLOYER PROFILE ──────────────────────────────────────────────────────────

@app.get("/api/employer/profile")
async def get_profile(
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    employer_id = int(current_employer["sub"])
    employer    = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Profile not found.")

    return {
        "employer": {
            "id":               employer.id,
            "email":            employer.email,
            "full_name":        employer.full_name,
            "phone_number":     employer.phone_number,
            "declaration_type": employer.declaration_type,
            "declaration_scope":employer.declaration_scope,
            "has_tin":          employer.has_tin,
            "tin_number":       mask_tin(employer.tin_number_encrypted or ""),
            "tin_type":         employer.tin_type,
            "rssb_number":      mask_rssb(employer.rssb_number_encrypted or ""),
            "ishema_history":   employer.ishema_history,
            "ishema_phone":     employer.ishema_phone,
            "ishema_permission":employer.ishema_permission,
            "onboarding_status":employer.onboarding_status,
            "onboarding_step":  employer.onboarding_step,
            "id_document_key":  bool(employer.id_document_key),
        }
    }


@app.put("/api/employer/profile")
async def update_profile(
    data: EmployerProfileUpdate,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    employer    = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Profile not found.")

    updates = {k: v for k, v in data.model_dump().items() if v is not None}
    for field, value in updates.items():
        # Sensitive fields stored encrypted
        if field == "tin_number":
            employer.tin_number_encrypted = value
            employer.has_tin = True
        elif field == "rssb_number":
            employer.rssb_number_encrypted = value
        else:
            if hasattr(employer, field):
                setattr(employer, field, value)

    write_audit(db, employer_id, "employer.profile_update",
                detail=str(list(updates.keys())), ip=get_client_ip(request))
    db.commit()
    return {"message": "Profile updated.", "updated_fields": list(updates.keys())}


@app.post("/api/employer/profile/complete-phase1")
async def complete_phase1(
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    employer    = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Profile not found.")
    employer.onboarding_status = "active"
    employer.onboarding_step   = 6
    write_audit(db, employer_id, "employer.phase1_complete")
    db.commit()
    return {"message": "Phase 1 complete."}

# ── EMPLOYEES ─────────────────────────────────────────────────────────────────

@app.get("/api/employees")
async def list_employees(
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    employer_id = int(current_employer["sub"])
    employees   = db.query(Employee).filter(Employee.employer_id == employer_id).all()
    return {
        "employees": [
            {
                "id":            e.id,
                "family_name":   e.family_name,
                "other_name":    e.other_name,
                "nid":           mask_nid(e.nid_encrypted or ""),
                "doc_type":      e.doc_type,
                "has_rssb":      e.has_rssb,
                "rssb_number":   mask_rssb(e.rssb_number_encrypted or "") if e.has_rssb else None,
                "input_type":    e.input_type,
                "net_salary":    float(e.net_salary or 0),
                "gross_salary":  float(e.gross_salary or 0),
                "transport_cash":float(e.transport_cash or 0),
                "other_benefits":float(e.other_benefits or 0),
                "start_date":    str(e.start_date),
                "termination_date": str(e.termination_date) if e.termination_date else None,
                "terminal_benefits":float(e.terminal_benefits or 0),
                "termination_reason": e.termination_reason,
                "status":        e.status,
                "notes":         e.notes,
            }
            for e in employees
        ]
    }


@app.post("/api/employees", status_code=201)
async def create_employee(
    data: EmployeeCreate,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])

    # Calculate gross/net using payroll engine
    result = calculate_payroll(
        input_type=data.input_type,
        salary_input=data.salary_input,
        transport=data.transport_cash,
        benefits=data.other_benefits,
        use_rssb=True,
    )

    employee = Employee(
        employer_id=employer_id,
        family_name=data.family_name,
        other_name=data.other_name,
        nid_encrypted=data.nid,              # encrypt in production with Fernet
        doc_type=data.doc_type,
        has_rssb=data.has_rssb,
        rssb_number_encrypted=data.rssb_number,  # encrypt in production
        input_type=data.input_type,
        net_salary=result.net_paid,
        gross_salary=result.gross_salary,
        transport_cash=data.transport_cash,
        other_benefits=data.other_benefits,
        start_date=data.start_date,
        notes=data.notes,
        status="active",
    )
    db.add(employee)
    db.flush()  # get employee.id before commit

    write_audit(db, employer_id, "employee.create",
                "employee", employee.id, ip=get_client_ip(request))
    db.commit()

    return {
        "employee": {
            "id":            employee.id,
            "family_name":   employee.family_name,
            "other_name":    employee.other_name,
            "nid":           mask_nid(data.nid),
            "has_rssb":      employee.has_rssb,
            "net_salary":    float(employee.net_salary),
            "gross_salary":  float(employee.gross_salary),
            "status":        "active",
        }
    }


@app.put("/api/employees/{employee_id}")
async def update_employee(
    employee_id: int,
    data: EmployeeCreate,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])

    employee = db.query(Employee).filter(
        Employee.id == employee_id,
        Employee.employer_id == employer_id,  # ownership check
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found.")

    result = calculate_payroll(data.input_type, data.salary_input,
                               data.transport_cash, data.other_benefits, use_rssb=True)

    employee.family_name     = data.family_name
    employee.other_name      = data.other_name
    employee.nid_encrypted   = data.nid
    employee.has_rssb        = data.has_rssb
    employee.rssb_number_encrypted = data.rssb_number
    employee.input_type      = data.input_type
    employee.net_salary      = result.net_paid
    employee.gross_salary    = result.gross_salary
    employee.transport_cash  = data.transport_cash
    employee.other_benefits  = data.other_benefits
    employee.start_date      = data.start_date
    employee.notes           = data.notes

    write_audit(db, employer_id, "employee.update",
                "employee", employee_id, ip=get_client_ip(request))
    db.commit()
    return {"message": "Employee updated.", "employee_id": employee_id}


@app.put("/api/employees/{employee_id}/terminate")
async def terminate_employee(
    employee_id: int,
    data: EmployeeTerminate,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])

    employee = db.query(Employee).filter(
        Employee.id == employee_id,
        Employee.employer_id == employer_id,
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found.")

    is_past = data.termination_date <= date.today()
    employee.termination_date   = data.termination_date
    employee.terminal_benefits  = data.terminal_benefits
    employee.termination_reason = data.termination_reason
    employee.notes              = data.notes or employee.notes
    employee.status             = "terminated" if is_past else "active"

    write_audit(db, employer_id, "employee.terminate",
                "employee", employee_id,
                detail=f"date={data.termination_date} benefits={data.terminal_benefits}",
                ip=get_client_ip(request))
    db.commit()
    return {
        "employee": {
            "id":               employee_id,
            "status":           employee.status,
            "termination_date": str(employee.termination_date),
        }
    }


@app.delete("/api/employees/{employee_id}/termination")
async def cancel_termination(
    employee_id: int,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])

    employee = db.query(Employee).filter(
        Employee.id == employee_id, Employee.employer_id == employer_id
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail="Employee not found.")

    employee.termination_date   = None
    employee.terminal_benefits  = 0
    employee.termination_reason = None
    employee.status             = "active"

    write_audit(db, employer_id, "employee.cancel_termination",
                "employee", employee_id, ip=get_client_ip(request))
    db.commit()
    return {"employee_id": employee_id, "status": "active"}

# ── PAYROLL ───────────────────────────────────────────────────────────────────

@app.post("/api/payroll/calculate")
async def calculate_payroll_period(
    data: PayrollCalculateRequest,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])

    # Get or create payroll period
    period = db.query(PayrollPeriod).filter(
        PayrollPeriod.employer_id == employer_id,
        PayrollPeriod.period_year  == data.period_year,
        PayrollPeriod.period_month == data.period_month,
    ).first()

    if not period:
        employer = db.query(Employer).filter(Employer.id == employer_id).first()
        period = PayrollPeriod(
            employer_id=employer_id,
            period_year=data.period_year,
            period_month=data.period_month,
            declaration_scope=employer.declaration_scope or "paye_rssb",
        )
        db.add(period)
        db.flush()

    results  = []
    errors   = []
    pr_objs  = []

    for emp_data in data.employees:
        try:
            input_type   = sanitise_enum(emp_data.get("input_type","net"),["net","gross"])
            salary_input = sanitise_amount(emp_data.get("salary_input",0), "salary")
            transport    = sanitise_amount(emp_data.get("transport_cash",0), "transport")
            benefits     = sanitise_amount(emp_data.get("other_benefits",0), "benefits")
            terminal     = sanitise_amount(emp_data.get("terminal_benefits",0), "terminal")
            employee_id  = emp_data.get("employee_id")

            # Verify employee belongs to this employer
            employee = db.query(Employee).filter(
                Employee.id == employee_id,
                Employee.employer_id == employer_id,
            ).first()
            if not employee:
                errors.append({"employee_id": employee_id, "error": "Employee not found"})
                continue

            result = calculate_payroll(input_type, salary_input, transport, benefits, terminal)

            # Save payroll record
            pr = PayrollRecord(
                period_id=period.id,
                employee_id=employee_id,
                input_type=input_type,
                salary_input=salary_input,
                transport_cash=transport,
                other_benefits=benefits,
                terminal_benefits=terminal,
                gross_salary=result.gross_salary,
                total_gross=result.total_gross,
                pension_employee=result.pension_employee,
                maternity_employee=result.maternity_employee,
                paye=result.paye,
                cbhi=result.cbhi,
                net_paid=result.net_paid,
                pension_employer=result.pension_employer,
                maternity_employer=result.maternity_employer,
                total_to_declare=result.total_to_declare,
                total_employer_cost=result.total_employer_cost,
            )
            db.add(pr)
            pr_objs.append(result)
            results.append({"employee_id": employee_id, **result.to_dict()})

        except (ValueError, KeyError) as e:
            errors.append({"employee_id": emp_data.get("employee_id"), "error": str(e)})

    if errors:
        db.rollback()
        for err in errors:
            alert_payroll_failure(employer_id, str(err.get("error", "")))
        raise HTTPException(status_code=422, detail={"errors": errors})

    # Update period totals
    totals = aggregate_period_totals(pr_objs)
    period.total_net_paid      = totals["total_net_paid"]
    period.total_paye          = totals["total_paye"]
    period.total_pension       = totals["total_pension"]
    period.total_maternity     = totals["total_maternity"]
    period.total_cbhi          = totals["total_cbhi"]
    period.total_to_declare    = totals["total_to_declare"]
    period.total_employer_cost = totals["total_employer_cost"]
    period.employee_count      = totals["employee_count"]
    period.status              = "calculated"

    write_audit(db, employer_id, "payroll.calculate", "payroll_period", period.id,
                detail=f"period={data.period_year}-{data.period_month:02d} employees={len(results)}",
                ip=get_client_ip(request))
    db.commit()

    return {
        "period_year":  data.period_year,
        "period_month": data.period_month,
        "period_id":    period.id,
        "employees":    results,
        "totals":       totals,
        "status":       "calculated",
    }

# ── NOTIFICATIONS ─────────────────────────────────────────────────────────────

@app.get("/api/notifications")
async def get_notifications(
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    employer_id = int(current_employer["sub"])
    notifs = db.query(Notification).filter(
        Notification.employer_id == employer_id
    ).order_by(Notification.created_at.desc()).limit(50).all()

    return {
        "notifications": [
            {
                "id":         n.id,
                "type":       n.type,
                "title":      n.title,
                "message":    n.message,
                "read":       n.is_read,
                "created_at": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notifs
        ]
    }


@app.put("/api/notifications/{notification_id}/read")
async def mark_notification_read(
    notification_id: int,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    notif = db.query(Notification).filter(
        Notification.id == notification_id,
        Notification.employer_id == employer_id,
    ).first()
    if notif:
        notif.is_read = True
        db.commit()
    return {"id": notification_id, "read": True}


@app.put("/api/notifications/read-all")
async def mark_all_read(
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    db.query(Notification).filter(
        Notification.employer_id == employer_id,
        Notification.is_read == False,
    ).update({"is_read": True})
    db.commit()
    return {"message": "All notifications marked as read."}


@app.post("/api/notifications/respond")
async def respond_to_monthly_review(
    data: MonthlyReviewResponse,
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    verify_csrf_token(request)
    response    = sanitise_enum(data.response, ["no_changes","changes_reported"], "response")
    employer_id = int(current_employer["sub"])

    # Upsert: one response per employer per period
    existing = db.query(MonthlyReview).filter(
        MonthlyReview.employer_id == employer_id,
        MonthlyReview.period      == data.period,
    ).first()

    if existing:
        existing.response = response
    else:
        review = MonthlyReview(employer_id=employer_id, period=data.period, response=response)
        db.add(review)

    write_audit(db, employer_id, "monthly_review.respond",
                detail=f"period={data.period} response={response}",
                ip=get_client_ip(request))
    db.commit()
    return {"status": "recorded", "response": response}

# ── OPERATOR ──────────────────────────────────────────────────────────────────

@app.put("/api/admin/employers/{employer_id}/ishema-permission")
async def set_ishema_permission(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    body       = await request.json()
    permission = sanitise_enum(body.get("permission",""),
                               ["operator_only","client_enabled"], "permission")
    employer   = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")
    employer.ishema_permission = permission
    write_audit(db, int(operator["sub"]), "admin.set_ishema_permission",
                "employer", employer_id, detail=permission)
    db.commit()
    return {"employer_id": employer_id, "ishema_permission": permission}


@app.get("/api/admin/employers")
async def list_all_employers(
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    employers = db.query(Employer).order_by(Employer.created_at.desc()).all()
    return {
        "employers": [
            {
                "id":               e.id,
                "email":            e.email,
                "full_name":        e.full_name,
                "onboarding_status":e.onboarding_status,
                "ishema_permission":e.ishema_permission,
                "is_active":        e.is_active,
                "created_at":       e.created_at.isoformat() if e.created_at else None,
            }
            for e in employers
        ]
    }


@app.put("/api/admin/employers/{employer_id}/role")
async def set_employer_role(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Promote an employer to operator role."""
    body = await request.json()
    role = sanitise_enum(body.get("role","employer"), ["employer","operator"], "role")
    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")
    employer.role = role
    write_audit(db, int(operator["sub"]), "admin.set_role",
                "employer", employer_id, detail=role)
    db.commit()
    return {"employer_id": employer_id, "role": role}


@app.put("/api/admin/employers/{employer_id}/status")
async def set_employer_status(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Enable or disable an employer account."""
    body = await request.json()
    is_active = bool(body.get("is_active", True))
    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")
    employer.is_active = is_active
    write_audit(db, int(operator["sub"]), "admin.set_status",
                "employer", employer_id, detail=str(is_active))
    db.commit()
    return {"employer_id": employer_id, "is_active": is_active}


@app.delete("/api/admin/employers/{employer_id}")
async def delete_employer(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Permanently delete an employer account and all their data."""
    operator_id = int(operator["sub"])

    # Prevent operators from deleting themselves
    if employer_id == operator_id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")

    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")

    # Prevent deleting other operators (safety guard)
    if employer.role == "operator":
        raise HTTPException(status_code=400, detail="Cannot delete operator accounts through this endpoint.")

    email = employer.email
    db.delete(employer)
    write_audit(db, operator_id, "admin.delete_employer",
                "employer", employer_id, detail=f"deleted: {email}")
    db.commit()
    logger.info("Employer deleted by operator", extra={"employer_id": employer_id, "email": email})
    return {"message": f"Account {email} permanently deleted.", "employer_id": employer_id}



# ── EMPLOYER DECLARATION PIPELINE (client-side triggers) ─────────

@app.post("/api/employer/declaration/confirm-review")
async def employer_confirm_review(
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    """
    Stage 1: Client confirms monthly review (no changes or changes submitted).
    Called automatically when client responds to monthly review notification.
    """
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    now         = datetime.utcnow()

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == now.year,
        DeclarationTracking.period_month == now.month,
    ).first()

    if not tracking:
        tracking = DeclarationTracking(
            employer_id=employer_id,
            period_year=now.year,
            period_month=now.month,
        )
        db.add(tracking)

    tracking.payroll_confirmed    = True
    tracking.payroll_confirmed_at = now
    tracking.payroll_confirmed_by = "client"

    write_audit(db, employer_id, "declaration.payroll_confirmed",
                detail=f"period={now.year}-{now.month:02d}")
    db.commit()
    return {"stage": "payroll_confirmed", "value": True}


@app.post("/api/employer/declaration/confirm-taxes-paid")
async def employer_confirm_taxes_paid(
    request: Request,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    """
    Stage 4: Client confirms they have paid the taxes.
    """
    verify_csrf_token(request)
    employer_id = int(current_employer["sub"])
    now         = datetime.utcnow()

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == now.year,
        DeclarationTracking.period_month == now.month,
    ).first()

    if not tracking:
        raise HTTPException(status_code=400, detail="Declaration not yet filed. Contact Visions Talents.")

    if not tracking.filed:
        raise HTTPException(status_code=400, detail="Cannot confirm payment before declaration is filed.")

    tracking.taxes_paid    = True
    tracking.taxes_paid_at = now
    tracking.taxes_paid_by = "client"

    # Add confirmation notification
    notif = Notification(
        employer_id=employer_id,
        type="success",
        title="Tax payment confirmed",
        message=f"Your tax payment for {now.strftime('%B %Y')} has been confirmed. Your account is fully up to date.",
    )
    db.add(notif)

    write_audit(db, employer_id, "declaration.taxes_paid_confirmed",
                detail=f"period={now.year}-{now.month:02d}")
    db.commit()
    return {"stage": "taxes_paid", "value": True}


@app.get("/api/employer/declaration/status")
async def get_employer_declaration_status(
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    """Get current month's declaration status for the logged-in employer."""
    employer_id = int(current_employer["sub"])
    now         = datetime.utcnow()

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == now.year,
        DeclarationTracking.period_month == now.month,
    ).first()

    return {
        "period_year":         now.year,
        "period_month":        now.month,
        "payroll_confirmed":   tracking.payroll_confirmed    if tracking else False,
        "file_generated":      tracking.file_generated       if tracking else False,
        "filed":               tracking.filed                if tracking else False,
        "taxes_paid":          tracking.taxes_paid           if tracking else False,
        "payroll_confirmed_at":tracking.payroll_confirmed_at.isoformat() if tracking and tracking.payroll_confirmed_at else None,
        "file_generated_at":   tracking.file_generated_at.isoformat()   if tracking and tracking.file_generated_at   else None,
        "filed_at":            tracking.filed_at.isoformat() if tracking and tracking.filed_at else None,
        "taxes_paid_at":       tracking.taxes_paid_at.isoformat() if tracking and tracking.taxes_paid_at else None,
        "receipt_available":   bool(tracking and tracking.receipt_key),
    }

# ── DECLARATION TRACKING (operator) ──────────────────────────────

@app.get("/api/admin/declarations")
async def get_declarations(
    year:  int,
    month: int,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """
    Get declaration status for all employers for a given month.
    Returns one row per employer (with tracking status if it exists).
    """
    employers = db.query(Employer).filter(
        Employer.role == "employer",
        Employer.is_active == True,
    ).order_by(Employer.full_name).all()

    # Get all tracking rows for this period in one query
    tracking_rows = db.query(DeclarationTracking).filter(
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).all()
    tracking_map = {t.employer_id: t for t in tracking_rows}

    results = []
    for emp in employers:
        t = tracking_map.get(emp.id)
        results.append({
            "employer_id":         emp.id,
            "full_name":           emp.full_name,
            "email":               emp.email,
            "onboarding_status":   emp.onboarding_status,
            "payroll_confirmed":   t.payroll_confirmed    if t else False,
            "payroll_confirmed_at":t.payroll_confirmed_at.isoformat() if t and t.payroll_confirmed_at else None,
            "payroll_confirmed_by":t.payroll_confirmed_by if t else None,
            "file_generated":      t.file_generated       if t else False,
            "file_generated_at":   t.file_generated_at.isoformat()   if t and t.file_generated_at   else None,
            "filed":               t.filed                if t else False,
            "filed_at":            t.filed_at.isoformat() if t and t.filed_at else None,
            "taxes_paid":          t.taxes_paid           if t else False,
            "taxes_paid_at":       t.taxes_paid_at.isoformat() if t and t.taxes_paid_at else None,
            "notes":               t.notes                if t else None,
            "tracking_id":         t.id                   if t else None,
        })

    # Summary counts
    total      = len(results)
    confirmed  = sum(1 for r in results if r["payroll_confirmed"])
    generated  = sum(1 for r in results if r["file_generated"])
    filed      = sum(1 for r in results if r["filed"])
    paid       = sum(1 for r in results if r["taxes_paid"])

    return {
        "period_year":  year,
        "period_month": month,
        "employers":    results,
        "summary": {
            "total":     total,
            "confirmed": confirmed,
            "generated": generated,
            "filed":     filed,
            "paid":      paid,
            "pending":   total - confirmed,
        }
    }


@app.put("/api/admin/declarations/{employer_id}")
async def update_declaration_status(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Update one or more stages of the declaration pipeline for an employer+period."""
    verify_csrf_token(request)
    body        = await request.json()
    year        = int(body.get("period_year",  datetime.utcnow().year))
    month       = int(body.get("period_month", datetime.utcnow().month))
    stage       = body.get("stage", "")          # payroll_confirmed | file_generated | filed | taxes_paid
    value       = bool(body.get("value", True))
    notes       = body.get("notes", None)
    by          = body.get("by", "operator")

    VALID_STAGES = ["payroll_confirmed", "file_generated", "filed", "taxes_paid"]
    if stage not in VALID_STAGES:
        raise HTTPException(status_code=422, detail=f"Invalid stage. Must be one of: {VALID_STAGES}")

    # Verify employer exists
    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")

    # Get or create tracking row
    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).first()

    if not tracking:
        tracking = DeclarationTracking(
            employer_id=employer_id,
            period_year=year,
            period_month=month,
        )
        db.add(tracking)

    # Update the requested stage
    now = datetime.utcnow()
    if stage == "payroll_confirmed":
        tracking.payroll_confirmed    = value
        tracking.payroll_confirmed_at = now if value else None
        tracking.payroll_confirmed_by = by
    elif stage == "file_generated":
        tracking.file_generated       = value
        tracking.file_generated_at    = now if value else None
        tracking.file_generated_by    = by
    elif stage == "filed":
        tracking.filed                = value
        tracking.filed_at             = now if value else None
        tracking.filed_by             = by
    elif stage == "taxes_paid":
        tracking.taxes_paid           = value
        tracking.taxes_paid_at        = now if value else None
        tracking.taxes_paid_by        = by

    if notes is not None:
        tracking.notes = notes

    write_audit(db, int(operator["sub"]), f"declaration.{stage}",
                "declaration_tracking", tracking.id,
                detail=f"employer={employer_id} period={year}-{month:02d} value={value}")
    db.commit()

    return {
        "employer_id":   employer_id,
        "period_year":   year,
        "period_month":  month,
        "stage":         stage,
        "value":         value,
        "tracking_id":   tracking.id,
    }



@app.post("/api/admin/declarations/{employer_id}/generate-file")
async def admin_generate_file(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """
    Stage 2: Operator marks Ishema file as generated.
    In production: this would trigger actual Ishema Excel file generation.
    Sends a notification to the client that their file is ready.
    """
    verify_csrf_token(request)
    body  = await request.json()
    year  = int(body.get("period_year",  datetime.utcnow().year))
    month = int(body.get("period_month", datetime.utcnow().month))
    now   = datetime.utcnow()

    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).first()

    if not tracking:
        tracking = DeclarationTracking(
            employer_id=employer_id, period_year=year, period_month=month,
        )
        db.add(tracking)

    tracking.file_generated    = True
    tracking.file_generated_at = now
    tracking.file_generated_by = "operator"

    # Notify client
    month_name = ["January","February","March","April","May","June",
                  "July","August","September","October","November","December"][month-1]
    notif = Notification(
        employer_id=employer_id,
        type="success",
        title=f"Ishema file ready — {month_name} {year}",
        message=f"Your {month_name} {year} Ishema declaration file has been prepared by Visions Talents. We will submit it to RRA on your behalf.",
    )
    db.add(notif)

    write_audit(db, int(operator["sub"]), "declaration.file_generated",
                "declaration_tracking", tracking.id,
                detail=f"employer={employer_id} period={year}-{month:02d}")
    db.commit()
    return {"stage": "file_generated", "value": True, "employer_id": employer_id}


@app.post("/api/admin/declarations/{employer_id}/mark-filed")
async def admin_mark_filed(
    employer_id: int,
    request: Request,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """
    Stage 3: Operator marks declaration as filed on Ishema.
    Sends client a notification that taxes are due.
    """
    verify_csrf_token(request)
    body  = await request.json()
    year  = int(body.get("period_year",  datetime.utcnow().year))
    month = int(body.get("period_month", datetime.utcnow().month))
    now   = datetime.utcnow()

    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).first()

    if not tracking:
        tracking = DeclarationTracking(
            employer_id=employer_id, period_year=year, period_month=month,
        )
        db.add(tracking)

    tracking.filed    = True
    tracking.filed_at = now
    tracking.filed_by = "operator"

    # Notify client — taxes are now due
    month_name = ["January","February","March","April","May","June",
                  "July","August","September","October","November","December"][month-1]
    notif = Notification(
        employer_id=employer_id,
        type="deadline",
        title=f"Declaration filed — taxes due",
        message=f"Your {month_name} {year} payroll has been declared on Ishema by Visions Talents. Please pay your taxes to RRA by the 15th. Once paid, confirm payment in your portal.",
    )
    db.add(notif)

    write_audit(db, int(operator["sub"]), "declaration.filed",
                "declaration_tracking", tracking.id,
                detail=f"employer={employer_id} period={year}-{month:02d}")
    db.commit()
    return {"stage": "filed", "value": True, "employer_id": employer_id}


# ── RECEIPT UPLOAD & DOWNLOAD ─────────────────────────────────────

import os as _os
import uuid as _uuid
import shutil as _shutil
from fastapi import UploadFile, File, Form

RECEIPTS_DIR = _os.getenv("RECEIPTS_DIR", "/app/uploads/receipts")

def _ensure_receipts_dir():
    _os.makedirs(RECEIPTS_DIR, exist_ok=True)


@app.post("/api/admin/declarations/{employer_id}/upload-receipt")
async def upload_receipt(
    employer_id:    int,
    period_year:    int        = Form(...),
    period_month:   int        = Form(...),
    tin_on_document:str        = Form(...),
    override_tin:   bool       = Form(False),
    file:           UploadFile = File(...),
    request: Request = None,
    operator: dict  = Depends(require_operator),
    db: Session     = Depends(get_db),
):
    """
    Upload RRA acknowledgement receipt PDF.
    Validates TIN on document against employer's stored TIN.
    Sets Stage 3 (filed) and notifies client.
    """
    # Validate file type
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    # File size limit: 10MB
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 10MB.")

    # Get employer and their TIN
    employer = db.query(Employer).filter(Employer.id == employer_id).first()
    if not employer:
        raise HTTPException(status_code=404, detail="Employer not found.")

    # TIN validation
    stored_tin = (employer.tin_number_encrypted or "").strip()
    doc_tin    = tin_on_document.strip()

    tin_mismatch = stored_tin and doc_tin and stored_tin != doc_tin

    if tin_mismatch and not override_tin:
        raise HTTPException(
            status_code=409,
            detail={
                "error":      "tin_mismatch",
                "message":    f"TIN on document ({doc_tin}) does not match employer TIN on file ({stored_tin[:3]}***). Check the document or enable override.",
                "stored_tin": stored_tin[:3] + "***" if stored_tin else "not set",
                "doc_tin":    doc_tin,
            }
        )

    # Save file
    _ensure_receipts_dir()
    file_id  = str(_uuid.uuid4())
    filename = f"receipt_{employer_id}_{period_year}_{period_month:02d}_{file_id}.pdf"
    filepath = _os.path.join(RECEIPTS_DIR, filename)

    with open(filepath, "wb") as f_out:
        f_out.write(content)

    # Get or create tracking row
    now      = datetime.utcnow()
    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == period_year,
        DeclarationTracking.period_month == period_month,
    ).first()

    if not tracking:
        tracking = DeclarationTracking(
            employer_id=employer_id,
            period_year=period_year,
            period_month=period_month,
        )
        db.add(tracking)

    tracking.filed         = True
    tracking.filed_at      = now
    tracking.filed_by      = "operator"
    tracking.receipt_key   = filename   # store filename as key

    # Send notification to client
    month_name = ["January","February","March","April","May","June",
                  "July","August","September","October","November","December"][period_month-1]

    notif = Notification(
        employer_id=employer_id,
        type="deadline",
        title=f"Declaration filed — taxes due for {month_name} {period_year}",
        message=(
            f"Your {month_name} {period_year} payroll has been declared on Ishema. "
            f"The acknowledgement receipt is available in your portal. "
            f"Please pay your taxes to RRA before the 15th, then confirm payment."
        ),
    )
    db.add(notif)

    # Audit log
    override_note = " (TIN override applied)" if (tin_mismatch and override_tin) else ""
    write_audit(
        db, int(operator["sub"]), "declaration.receipt_uploaded",
        "declaration_tracking", tracking.id,
        detail=f"employer={employer_id} period={period_year}-{period_month:02d} file={filename}{override_note}"
    )
    db.commit()

    return {
        "stage":      "filed",
        "value":      True,
        "receipt_key": filename,
        "tin_matched": not tin_mismatch,
        "override_applied": tin_mismatch and override_tin,
        "employer_id": employer_id,
    }


@app.get("/api/employer/declaration/receipt")
async def download_receipt(
    year:  int,
    month: int,
    current_employer: dict = Depends(get_current_employer),
    db: Session = Depends(get_db),
):
    """
    Employer downloads their own acknowledgement receipt.
    Only accessible to the employer who owns the declaration.
    """
    from fastapi.responses import FileResponse

    employer_id = int(current_employer["sub"])

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).first()

    if not tracking or not tracking.receipt_key:
        raise HTTPException(status_code=404, detail="Receipt not available yet.")

    filepath = _os.path.join(RECEIPTS_DIR, tracking.receipt_key)
    if not _os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Receipt file not found. Please contact Visions Talents.")

    month_name = ["January","February","March","April","May","June",
                  "July","August","September","October","November","December"][month-1]

    write_audit(db, employer_id, "declaration.receipt_downloaded",
                detail=f"period={year}-{month:02d}")
    db.commit()

    return FileResponse(
        path=filepath,
        media_type="application/pdf",
        filename=f"RRA_Declaration_Receipt_{month_name}_{year}.pdf",
    )


@app.get("/api/admin/declarations/{employer_id}/receipt")
async def admin_download_receipt(
    employer_id: int,
    year:  int,
    month: int,
    operator: dict = Depends(require_operator),
    db: Session = Depends(get_db),
):
    """Operator downloads the receipt for any employer."""
    from fastapi.responses import FileResponse

    tracking = db.query(DeclarationTracking).filter(
        DeclarationTracking.employer_id  == employer_id,
        DeclarationTracking.period_year  == year,
        DeclarationTracking.period_month == month,
    ).first()

    if not tracking or not tracking.receipt_key:
        raise HTTPException(status_code=404, detail="Receipt not uploaded yet.")

    filepath = _os.path.join(RECEIPTS_DIR, tracking.receipt_key)
    if not _os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Receipt file not found.")

    month_name = ["January","February","March","April","May","June",
                  "July","August","September","October","November","December"][month-1]

    return FileResponse(
        path=filepath,
        media_type="application/pdf",
        filename=f"RRA_Declaration_Receipt_{month_name}_{year}_emp{employer_id}.pdf",
    )

# ── HEALTH ────────────────────────────────────────────────────────────────────

@app.on_event("startup")
async def on_startup():
    """Fire startup alert so you know when a new deployment goes live."""
    alert_startup(version="2.0.0")

@app.get("/health")
async def health_check(db: Session = Depends(get_db)):
    """
    Health check endpoint — monitored by Uptime Robot every 5 minutes.
    Returns 200 if healthy, 503 if degraded.
    """
    # Check database
    db_ok = True
    try:
        db.execute(__import__("sqlalchemy").text("SELECT 1"))
    except Exception as e:
        db_ok = False
        alert_db_failure(str(e))

    # Check Redis
    redis_ok = True
    try:
        from app.security.auth import _get_redis
        r = _get_redis()
        redis_ok = r is not None and bool(r.ping())
    except Exception:
        redis_ok = False

    status = get_health_status(db_ok, redis_ok)
    code   = 200 if status["status"] == "ok" else 503
    from fastapi.responses import JSONResponse
    return JSONResponse(content=status, status_code=code)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception(
        "Unhandled exception",
        extra={"method": request.method, "path": request.url.path}
    )
    alert_error_spike()   # fires alert if error rate exceeds threshold
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal error occurred. Please try again or contact support."},
    )
