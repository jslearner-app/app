"""LedgerStream AI - standalone serverless backend (AWS Lambda via Mangum, Vercel, or any ASGI host)."""
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from html.parser import HTMLParser
from typing import List, Literal, Optional
from urllib.parse import urlparse

import bcrypt
import httpx
import jwt
import pandas as pd
import stripe
from google.api_core import exceptions as gexc
from google.api_core.client_options import ClientOptions
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.cloud import documentai_v1 as documentai
from google.oauth2 import id_token as google_id_token
from google.oauth2 import service_account
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from mangum import Mangum
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field, field_validator
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from starlette.middleware.cors import CORSMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("ledgerstream")


# =====================================================================
# Configuration & database (DATABASE_URL = MongoDB connection string)
# =====================================================================
def _connect_database():
    mongo = AsyncIOMotorClient(os.environ.get("DATABASE_URL") or os.environ["MONGO_URL"])
    return mongo, mongo.get_default_database(os.environ.get("DB_NAME"))


client, db = _connect_database()

JWT_ALGORITHM = "HS256"
COOKIE_OPTS = dict(httponly=True, secure=True, samesite="none", path="/")
FREE_PAGE_LIMIT = 50
PAID_PLANS = {"starter", "agency"}
PLAN_PAGE_LIMITS = {"free": FREE_PAGE_LIMIT, "starter": 200, "agency": 1000}
LOW_PAGE_THRESHOLD = Decimal("0.8")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
CENT = Decimal("0.01")

stripe.api_key = os.environ["STRIPE_SECRET_KEY"]
STRIPE_WEBHOOK_SECRET = os.environ["STRIPE_WEBHOOK_SECRET"]
STRIPE_TAX_MODE = "full"
PLAN_LOOKUP = {"starter": "starter_monthly", "agency": "agency_monthly"}
STRIPE_CATALOG = {
    "starter_monthly": {"product_key": "ledgerstream_starter", "name": "LedgerStream AI Starter", "amount": 9900},
    "agency_monthly": {"product_key": "ledgerstream_agency", "name": "LedgerStream AI Agency", "amount": 19900},
}

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO")
RESEND_API_URL = "https://api.resend.com/emails"
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "LedgerStream AI")
EMAIL_BASE_URL = f"https://{os.environ.get('DOMAIN', 'ledgerstreamai.com')}"
EMAIL_KEY = os.environ.get("RESEND_API_KEY", "")


_RAW_ORIGINS = [o.strip().rstrip("/") for o in os.environ["CORS_ORIGINS"].split(",") if o.strip()]
if "*" in _RAW_ORIGINS:
    logger.warning("CORS_ORIGINS='*' is ignored: list the exact frontend origins instead")
ALLOWED_ORIGINS = [o for o in _RAW_ORIGINS if o != "*"]


def now():
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def d2(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


# =====================================================================
# Auth helpers (JWT cookies + Google session tokens)
# =====================================================================
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def _jwt_secret() -> str:
    return os.environ["JWT_SECRET"]


def create_access_token(user_id: str, email: str) -> str:
    payload = {"sub": user_id, "email": email, "iat": now().timestamp(),
               "exp": now() + timedelta(minutes=15), "type": "access"}
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def create_refresh_token(user_id: str) -> str:
    payload = {"sub": user_id, "iat": now().timestamp(), "exp": now() + timedelta(days=7), "type": "refresh"}
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_token(token: str, expected_type: str) -> dict:
    payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    if payload.get("type") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def set_auth_cookies(response, user_id: str, email: str) -> str:
    refresh_token = create_refresh_token(user_id)
    response.set_cookie("access_token", create_access_token(user_id, email), max_age=900, **COOKIE_OPTS)
    response.set_cookie("refresh_token", refresh_token, max_age=604800, **COOKIE_OPTS)
    return refresh_token


# ---------- CSRF: token = HMAC of the long-lived session cookie, sent back in X-CSRF-Token ----------
CSRF_COOKIES = ("refresh_token",)
CSRF_EXEMPT_PATHS = {"/api/auth/login", "/api/auth/register", "/api/auth/google", "/api/auth/forgot-password",
                     "/api/auth/reset-password", "/api/auth/refresh", "/api/auth/logout", "/api/stripe/webhook"}
CSRF_EXEMPT_PREFIXES = ("/api/webhooks/",)


def csrf_exempt(path: str) -> bool:
    return path in CSRF_EXEMPT_PATHS or path.startswith(CSRF_EXEMPT_PREFIXES)


def csrf_token_for(base: str) -> str:
    return hmac.new(_jwt_secret().encode(), f"csrf:{base}".encode(), hashlib.sha256).hexdigest()


def request_csrf_token(request: Request):
    bases = [request.cookies[n] for n in CSRF_COOKIES if request.cookies.get(n)]
    return csrf_token_for(bases[0]) if bases else None


def csrf_valid(request: Request) -> bool:
    sent = request.headers.get("X-CSRF-Token", "")
    return any(hmac.compare_digest(sent, csrf_token_for(request.cookies[n])) for n in CSRF_COOKIES if request.cookies.get(n))


def client_ip(request: Request) -> str:
    """Real client = entry added by the outermost trusted proxy (TRUSTED_PROXY_HOPS); earlier entries are spoofable."""
    hops = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))
    entries = [e.strip() for e in request.headers.get("x-forwarded-for", "").split(",") if e.strip()]
    if hops and len(entries) >= hops:
        return entries[-hops]
    return request.client.host if request.client else "unknown"


async def throttle(request: Request, scope: str, limit: int, window_minutes: int = 60):
    key = f"{scope}:{client_ip(request)}"
    if await db.rate_limits.count_documents({"key": key, "created_at": {"$gte": now() - timedelta(minutes=window_minutes)}}) >= limit:
        raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")
    await db.rate_limits.insert_one({"key": key, "created_at": now()})


def trusted_origin(url: str, request: Request) -> str:
    """Only our own frontends may be used as Stripe/email return addresses."""
    origin = (url or "").rstrip("/")
    parsed = urlparse(origin)
    same_host = parsed.scheme == "https" and parsed.netloc in (
        request.headers.get("x-forwarded-host"), request.headers.get("host"))
    if origin in ALLOWED_ORIGINS or same_host:
        return origin
    raise HTTPException(status_code=400, detail="Unrecognised app address")


def _as_utc(dt):
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def token_revoked(user: dict, payload: dict) -> bool:
    """Tokens issued before the last password reset are no longer accepted."""
    changed = user.get("password_changed_at")
    return bool(changed) and payload.get("iat", 0) < _as_utc(changed).timestamp()


async def _user_from_jwt(token: str):
    try:
        payload = decode_token(token, "access")
    except jwt.InvalidTokenError:
        return None
    user = await db.users.find_one({"user_id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    return None if not user or token_revoked(user, payload) else user


async def get_current_user(request: Request) -> dict:
    bearer = request.headers.get("Authorization", "")
    bearer = bearer[7:] if bearer.startswith("Bearer ") else None
    access = request.cookies.get("access_token") or bearer
    user = await _user_from_jwt(access) if access else None
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def get_owned_client(owner_id: str, client_id: str) -> dict:
    doc = await db.clients.find_one({"id": client_id, "owner_id": owner_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Client not found")
    return doc


# =====================================================================
# Monthly page counting, caps and the 80% low-page alert
# =====================================================================
def current_period() -> str:
    return now().strftime("%Y-%m")


def next_period_start() -> str:
    n = now()
    return (datetime(n.year + (n.month == 12), n.month % 12 + 1, 1, tzinfo=timezone.utc)).date().isoformat()


def page_limit(u: dict) -> int:
    return PLAN_PAGE_LIMITS.get(u.get("plan", "free"), FREE_PAGE_LIMIT)


def usage_pages(u: dict) -> int:
    """Lifetime pages for the free trial; current UTC calendar month for paid plans."""
    if u.get("plan") not in PAID_PLANS:
        return u.get("pages_used", 0)
    return u.get("period_pages", 0) if u.get("usage_period") == current_period() else 0


def low_page_alert(u: dict) -> bool:
    limit = page_limit(u)
    return bool(limit) and usage_pages(u) >= limit * LOW_PAGE_THRESHOLD


async def reserve_pages(u: dict, pages: int) -> bool:
    """Atomically books pages against the plan limit; False when the limit would be exceeded."""
    limit = page_limit(u)
    if u.get("plan") not in PAID_PLANS:
        res = await db.users.update_one(
            {"user_id": u["user_id"], "pages_used": {"$lte": limit - pages}}, {"$inc": {"pages_used": pages}})
        return res.modified_count == 1
    period = current_period()
    await db.users.update_one({"user_id": u["user_id"], "usage_period": {"$ne": period}},
                              {"$set": {"usage_period": period, "period_pages": 0}})
    res = await db.users.update_one(
        {"user_id": u["user_id"], "usage_period": period, "period_pages": {"$lte": limit - pages}},
        {"$inc": {"period_pages": pages, "pages_used": pages}})
    return res.modified_count == 1


async def release_pages(u: dict, pages: int):
    await db.users.update_one({"user_id": u["user_id"]}, {"$inc": {"pages_used": -pages}})
    if u.get("plan") in PAID_PLANS:
        await db.users.update_one(
            {"user_id": u["user_id"], "usage_period": current_period(), "period_pages": {"$gte": pages}},
            {"$inc": {"period_pages": -pages}})


def page_limit_message(u: dict, pages: int) -> str:
    limit = page_limit(u)
    remaining = max(limit - usage_pages(u), 0)
    if u.get("plan") in PAID_PLANS:
        return (f"Monthly page limit reached: your {u['plan'].title()} plan includes {limit} pages per month and "
                f"{remaining} are left, but this statement has {pages} page(s). The allowance resets on {next_period_start()}.")
    return (f"Free trial limit reached: this statement has {pages} page(s) and you have {remaining} of "
            f"{limit} free pages left. Upgrade to continue.")


def public_user(u: dict) -> dict:
    plan = u.get("plan", "free")
    return {
        "user_id": u["user_id"],
        "email": u["email"],
        "name": u.get("name", ""),
        "firm_name": u.get("firm_name", ""),
        "picture": u.get("picture"),
        "auth_provider": u.get("auth_provider", "password"),
        "plan": plan,
        "subscription_status": u.get("subscription_status", "active_subscriber" if plan in PAID_PLANS else "trial"),
        "pages_used": u.get("pages_used", 0),
        "usage_pages": usage_pages(u),
        "page_limit": page_limit(u),
        "low_page_alert": low_page_alert(u),
        "limit_period": "month" if plan in PAID_PLANS else "trial",
        "period_resets_at": next_period_start() if plan in PAID_PLANS else None,
    }


# =====================================================================
# Bank statement pipeline: PDF -> Google Document AI (Bank Statement Parser) -> Pandas -> rows
# =====================================================================
STATEMENT_COLUMNS = ["date", "description", "reference", "withdrawal", "deposit", "balance"]
EXPORT_HEADERS = ["Date", "Description", "Reference/Check #", "Withdrawals", "Deposits", "Balance"]
AMOUNT_COLUMNS = ["withdrawal", "deposit", "balance"]
COLUMN_KEYWORDS = [
    ("balance", ("balance",)),
    ("withdrawal", ("withdraw", "debit", "payments", "charges")),
    ("deposit", ("deposit", "credit")),
    ("reference", ("ref", "check", "chk", "cheque")),
    ("date", ("date", "posted")),
    ("description", ("description", "details", "transaction", "memo", "payee")),
]


DOCAI_MAX_PAGES = 150


class DocumentAINotConfigured(Exception):
    pass


class DocumentAIError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def count_pages(pdf_bytes: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf_bytes)).pages)


def docai_settings() -> dict:
    return {
        "credentials_json": os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON", ""),
        "location": os.environ.get("DOCUMENTAI_LOCATION", ""),
        "processor_id": os.environ.get("DOCUMENTAI_PROCESSOR_ID", ""),
    }


def docai_enabled() -> bool:
    return all(docai_settings().values())


_docai_cache = {}


def docai_client():
    """Returns (client, processor_name, service_account_email); cached for warm Lambda reuse."""
    cfg = docai_settings()
    if not all(cfg.values()):
        raise DocumentAINotConfigured(
            "Google Document AI is not connected yet. Add GOOGLE_APPLICATION_CREDENTIALS_JSON, DOCUMENTAI_LOCATION "
            "and DOCUMENTAI_PROCESSOR_ID to enable PDF parsing")
    key = tuple(cfg.values())
    if key not in _docai_cache:
        try:
            info = json.loads(cfg["credentials_json"])
            creds = service_account.Credentials.from_service_account_info(
                info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
            project = os.environ.get("DOCUMENTAI_PROJECT_ID") or info["project_id"]
        except (ValueError, KeyError, TypeError):
            raise DocumentAIError("invalid_credentials",
                                  "GOOGLE_APPLICATION_CREDENTIALS_JSON is not a valid service account key (JSON)")
        client = documentai.DocumentProcessorServiceClient(
            credentials=creds, client_options=ClientOptions(api_endpoint=f"{cfg['location']}-documentai.googleapis.com"))
        _docai_cache.clear()
        _docai_cache[key] = (client, client.processor_path(project, cfg["location"], cfg["processor_id"]),
                             info.get("client_email", ""))
    return _docai_cache[key]


def docai_failure(e: Exception):
    if isinstance(e, gexc.PermissionDenied):
        return "permission_denied", ("The service account can't use this processor. Enable the Document AI API and grant "
                                      "the service account the Document AI API User role.")
    if isinstance(e, gexc.NotFound):
        return "processor_not_found", "Processor not found. Check DOCUMENTAI_PROCESSOR_ID and DOCUMENTAI_LOCATION (us or eu)."
    if isinstance(e, (gexc.Unauthenticated, GoogleAuthError)):
        return "invalid_credentials", "Google rejected the service account key. Create a new JSON key and save it again."
    if isinstance(e, (gexc.ServiceUnavailable, gexc.DeadlineExceeded, gexc.RetryError)):
        return "unreachable", "Could not reach Google Document AI. Try again in a moment."
    return "docai_error", f"Google Document AI rejected the document: {getattr(e, 'message', None) or e}"


def process_with_docai(pdf_bytes: bytes):
    client, name, _ = docai_client()
    try:
        result = client.process_document(request=documentai.ProcessRequest(
            name=name, raw_document=documentai.RawDocument(content=pdf_bytes, mime_type="application/pdf")), timeout=120)
    except (gexc.GoogleAPICallError, gexc.RetryError, GoogleAuthError) as e:
        raise DocumentAIError(*docai_failure(e))
    return result.document


def _prop_text(props: dict, *names):
    for n in names:
        p = props.get(n)
        if p is not None and (p.mention_text or "").strip():
            return " ".join(p.mention_text.split())
    return None


def parse_amount(value):
    if value is None:
        return None
    s = re.sub(r"(GBP|EUR|USD|CAD|AUD|\$|£|€)", "", str(value).strip(), flags=re.I).strip()
    if not s or s in {"-", "—"}:
        return None
    negative = (s.startswith("(") and s.endswith(")")) or s.startswith("-") or s.endswith("-")
    s = s.strip("()+- ").replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) == 2:
            s = "".join(parts[:-1]) + "." + parts[-1]
        else:
            s = s.replace(",", "")
    try:
        amount = d2(s)
    except Exception:
        return None
    return float(-abs(amount) if negative else abs(amount))


def entities_to_dataframe(document) -> pd.DataFrame:
    """Maps Bank Statement Parser table_item entities onto the ledger columns."""
    records = []
    for ent in document.entities:
        if ent.type_ != "table_item":
            continue
        props = {p.type_: p for p in ent.properties}
        withdrawal = parse_amount(_prop_text(props, "transaction_withdrawal"))
        records.append({
            "date": _prop_text(props, "transaction_deposit_date", "transaction_withdrawal_date") or "",
            "description": _prop_text(props, "transaction_deposit_description", "transaction_withdrawal_description")
            or " ".join((ent.mention_text or "").split()),
            "reference": _prop_text(props, "reference_number", "check_number", "transaction_reference") or "",
            "withdrawal": abs(withdrawal) if withdrawal is not None else None,
            "deposit": parse_amount(_prop_text(props, "transaction_deposit")),
            "balance": parse_amount(_prop_text(props, "balance", "ending_daily_balance", "transaction_balance")),
        })
    df = pd.DataFrame(records, columns=STATEMENT_COLUMNS)
    df = df[df["date"].astype(str).str.strip() != ""]
    df = df.astype(object).where(pd.notna(df), None)
    return df.reset_index(drop=True)


def _layout_text(document, layout) -> str:
    segments = layout.text_anchor.text_segments
    return " ".join("".join(document.text[int(s.start_index):int(s.end_index)] for s in segments).split())


def _map_columns(headers: list) -> dict:
    """Maps header cell index -> canonical ledger column using COLUMN_KEYWORDS."""
    mapping, used = {}, set()
    for idx, header in enumerate(headers):
        h = header.lower()
        for canonical, keywords in COLUMN_KEYWORDS:
            if canonical not in used and any(k in h for k in keywords):
                mapping[idx] = canonical
                used.add(canonical)
                break
    return mapping


def tables_to_dataframe(document) -> pd.DataFrame:
    """Form Parser fallback: reads detected tables whose header has at least Date + Description columns."""
    records = []
    for page in document.pages:
        for table in page.tables:
            rows = [*table.header_rows, *table.body_rows]
            texts = [[_layout_text(document, c.layout) for c in r.cells] for r in rows]
            header_idx = next((i for i, t in enumerate(texts)
                               if {"date", "description"} <= set(_map_columns(t).values())), None)
            if header_idx is None:
                continue
            mapping = _map_columns(texts[header_idx])
            for cells in texts[header_idx + 1:]:
                records.append({canon: cells[i] if i < len(cells) else "" for i, canon in mapping.items()})
    df = pd.DataFrame(records, columns=STATEMENT_COLUMNS).fillna("")
    df["date"] = df["date"].astype(str).str.strip()
    df = df[df["date"] != ""]
    for col in AMOUNT_COLUMNS:
        df[col] = df[col].map(parse_amount).astype(object)
    df["withdrawal"] = df["withdrawal"].map(lambda v: abs(v) if v is not None else None).astype(object)
    df = df.astype(object).where(pd.notna(df), None)
    return df.reset_index(drop=True)


def document_to_dataframe(document) -> pd.DataFrame:
    """Bank Statement Parser entities first; falls back to Form Parser tables."""
    df = entities_to_dataframe(document)
    return df if len(df) else tables_to_dataframe(document)


def statement_totals(document) -> dict:
    found = {}
    for ent in document.entities:
        if ent.type_ in ("starting_balance", "ending_balance") and ent.type_ not in found:
            found[ent.type_] = parse_amount(ent.mention_text)
    return {"starting_balance": found.get("starting_balance"), "ending_balance": found.get("ending_balance")}


def classify_transaction(description: str, withdrawal, deposit) -> dict:
    desc = (description or "").upper()
    if any(k in desc for k in ("SOLDE DE DEBUT", "BEGIN SALDO", "OPENING BALANCE", "SOLDE INITIAL", "BROUGHT FORWARD")):
        return {"category": "Bank & Merchant Fees", "tax_code": "Out of Scope", "triage": "sure"}

    if deposit and not withdrawal:
        if any(k in desc for k in ("STRIPE", "SHOPIFY", "SQUARE", "PAYPAL", "DELIVEROO", "DOORDASH", "UBEREATS", "TOAST", "LAWPAY", "AMAZON SELLER", "TIKTOK", "ETSY", "KLARNA", "MOLLIE", "ADYEN", "SUMUP", "ZETTLE", "WORLDLINE", "MONERIS", "TYRO", "AFTERPAY")):
            return {"category": "Sales & Merchant Payouts", "tax_code": "Standard VAT / GST / Sales Tax", "triage": "sure"}
        if any(k in desc for k in ("INTEREST", "REFUND", "REBATE", "REMBOURSEMENT")):
            return {"category": "Bank & Merchant Fees", "tax_code": "Exempt / Zero Rated", "triage": "sure"}
        return {"category": "Sales & Merchant Payouts", "tax_code": "Verify Receipt", "triage": "check_it"}

    if any(k in desc for k in ("HMRC", "IRS", "CRA ", "CANADA REVENUE", "ATO ", "AUSTRALIAN TAXATION", "VAT", "GST", "HST", "TAX", "COMPANIES HOUSE", "ASIC", "FRANCHISE TAX", "TVA", "BTW", "SPF FINANCES", "FOD FINANCIEN", "ONSS", "RSZ", "SECUREX", "PARTENA", "ACERTA", "LIANTIS")):
        return {"category": "Taxes & HMRC / IRS", "tax_code": "Out of Scope", "triage": "sure"}
    if any(k in desc for k in ("AWS", "GOOGLE", "MICROSOFT", "XERO", "QUICKBOOKS", "INTUIT", "MYOB", "SAGE", "FREEAGENT", "SLACK", "ZOOM", "ADOBE", "CANVA", "CLOUDFLARE", "HOSTINGER", "VERCEL", "RENDER", "GITHUB", "OPENAI", "ANTHROPIC", "HUBSPOT", "DROPBOX", "YUKI", "EXACT ONLINE", "ODOO")):
        return {"category": "Software & Subscriptions", "tax_code": "Standard VAT / GST / Reverse Charge", "triage": "sure"}
    if any(k in desc for k in ("META ADS", "FACEBOOK", "GOOGLE ADS", "LINKEDIN", "TIKTOK ADS", "MAILCHIMP")):
        return {"category": "Advertising & Marketing", "tax_code": "Standard VAT / GST / Reverse Charge", "triage": "sure"}
    if any(k in desc for k in ("BANK FEE", "OVERDRAFT", "MONTHLY FEE", "ACCOUNT FEE", "WIRE FEE", "STRIPE FEE", "WISE FEE", "REVOLUT FEE", "MERCHANT FEE", "FRAIS BANCAIRES", "KOSTEN")):
        return {"category": "Bank & Merchant Fees", "tax_code": "Exempt / Zero Rated", "triage": "sure"}
    if any(k in desc for k in ("VODAFONE", "EE ", "O2 ", "BT ", "THREE", "VERIZON", "AT&T", "T-MOBILE", "COMCAST", "ROGERS", "BELL ", "TELUS", "SHAW", "TELSTRA", "OPTUS", "TPG", "AGL ", "ORIGIN ENERGY", "BRITISH GAS", "EDF", "OCTOPUS ENERGY", "PROXIMUS", "TELENET", "ORANGE", "BASE ", "ENGIE", "LUMINUS", "TOTALENERGIES", "VIVAQUA")):
        return {"category": "Utilities & Telecom", "tax_code": "Standard VAT / GST", "triage": "sure"}
    if any(k in desc for k in ("UBER", "LYFT", "DIDI", "OLA ", "TRAINLINE", "TFL", "NATIONAL RAIL", "PRESTO", "OPAL", "MYKI", "DELTA", "UNITED", "AMERICAN AIRLINES", "BRITISH AIRWAYS", "AIR CANADA", "WESTJET", "QANTAS", "VIRGIN AUSTRALIA", "JETSTAR", "RYANAIR", "EASYJET", "HOTEL", "MARRIOTT", "HILTON", "AIRBNB", "SHELL", "BP ", "ESSO", "CHEVRON", "PETRO-CANADA", "CALTEX", "AMPOL", "SNCB", "NMBS", "STIB", "MIVB", "DE LIJN", "TEC ", "Q-PARK", "INDIGO", "TOTAL ", "Q8 ", "TEXACO", "LUKOIL", "BRUSSELS AIRLINES")):
        return {"category": "Travel & Subsistence", "tax_code": "Verify Receipt (VAT / GST Trap)", "triage": "check_it"}
    if any(k in desc for k in ("AMAZON", "AMZN", "TESCO", "SAINSBURY", "ASDA", "MORRISONS", "WALMART", "TARGET", "COSTCO", "STAPLES", "OFFICEWORKS", "BUNNINGS", "HOME DEPOT", "LOWES", "CANADIAN TIRE", "LOBLAWS", "SHOPPERS DRUG", "WOOLWORTHS", "COLES", "KMART", "IKEA", "APPLE STORE", "BEST BUY", "COLRUYT", "DELHAIZE", "CARREFOUR", "ALDI", "LIDL", "ACTION", "KREFEL", "KRËFEL", "VANDEN BORRE", "MEDIAMARKT", "BOL.COM", "COOLBLUE", "BRICO", "HUBO", "FNAC")):
        return {"category": "Office & Supplies", "tax_code": "Verify Receipt (Mixed Use)", "triage": "check_it"}
    if any(k in desc for k in ("PRET", "STARBUCKS", "COSTA", "TIM HORTONS", "RESTAURANT", "CAFE", "BISTRO", "PUB", "NANDO", "MCDONALD", "CHIPOTLE", "SUBWAY", "HUNGRY JACK", "GUZMAN", "QUICK ", "EXKI", "PANOS", "PAUL ", "LE PAIN QUOTIDIEN")):
        return {"category": "Meals & Client Entertaining", "tax_code": "No VAT Reclaim / FBT Check", "triage": "check_it"}
    if any(k in desc for k in ("ATM", "CASH", "DIRECTOR", "OWNER DRAW", "PERSONAL", "TRANSFER TO", "ZELLE", "VENMO", "INTERAC E-TRANSFER", "PAYID", "RETRAIT", "GELDOPNAME")):
        return {"category": "Owner's Draw / Director's Loan", "tax_code": "Out of Scope", "triage": "ask_client"}
    return {"category": "Uncategorized - Ask Client", "tax_code": "Verify Receipt", "triage": "ask_client"}

def dataframe_to_rows(df: pd.DataFrame) -> list:
    rows = []
    for rec in df.to_dict("records"):
        rec["id"] = uuid.uuid4().hex[:10]
        rec["reference"] = rec.get("reference") or ""
        rec["description"] = rec.get("description") or ""
        meta = classify_transaction(rec["description"], rec.get("withdrawal"), rec.get("deposit"))
        rec["category"] = meta["category"]
        rec["tax_code"] = meta["tax_code"]
        rec["triage"] = meta["triage"]
        rows.append(rec)
    return rows

def run_statement_pipeline(pdf_bytes: bytes):
    document = process_with_docai(pdf_bytes)
    return dataframe_to_rows(document_to_dataframe(document)), statement_totals(document)


# ---------- Document AI end-to-end connection check (sample statement, no pages charged) ----------
DIAG_HEADER = ["Date", "Description", "Reference", "Withdrawals", "Deposits", "Balance"]
DIAG_ROWS = [
    ["09/01/2026", "Opening deposit", "", "", "1,000.00", "1,000.00"],
    ["09/02/2026", "Office supplies", "1001", "150.25", "", "849.75"],
    ["09/03/2026", "Client payment", "", "", "420.00", "1,269.75"],
]
DIAG_COOLDOWN_SECONDS = 30


def build_sample_statement_pdf() -> bytes:
    buf = io.BytesIO()
    table = Table([DIAG_HEADER, *DIAG_ROWS])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 10)]))
    SimpleDocTemplate(buf, pagesize=letter).build(
        [Paragraph("LedgerStream Diagnostic Bank - Sample Statement", getSampleStyleSheet()["Title"]), table])
    return buf.getvalue()


def run_docai_diagnostic() -> dict:
    steps = []

    def step(key, label, ok, detail):
        steps.append({"id": key, "label": label, "ok": ok, "detail": detail})

    configured = docai_enabled()
    step("config", "Document AI settings saved", configured, "Service account key, location and processor ID are set"
         if configured else "Add GOOGLE_APPLICATION_CREDENTIALS_JSON, DOCUMENTAI_LOCATION and DOCUMENTAI_PROCESSOR_ID")
    if not configured:
        return {"status": "not_configured", "steps": steps}
    try:
        _, name, email = docai_client()
        step("credentials", "Service account key valid", True, f"Using {email or 'service account'}")
    except DocumentAIError as e:
        step("credentials", "Service account key valid", False, str(e))
        return {"status": e.status, "steps": steps}
    try:
        document = process_with_docai(build_sample_statement_pdf())
    except DocumentAIError as e:
        step("processing", "Processor accepted the sample statement", False, str(e))
        return {"status": e.status, "steps": steps}
    step("processing", "Processor accepted the sample statement", True,
         f"Processor {name.rsplit('/', 1)[-1]} answered in {docai_settings()['location']}")
    rows = dataframe_to_rows(document_to_dataframe(document))
    ok = len(rows) > 0
    step("pipeline", "Transactions extracted", ok,
         f"{len(rows)} transaction(s) extracted from the {len(DIAG_ROWS)}-row sample" if ok
         else "No transactions came back. Use a Bank Statement Parser or Form Parser processor.")
    return {"status": "ready" if ok else "parse_mismatch", "steps": steps}


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Neutralises spreadsheet formula injection in exported text cells."""
    return f"'{value}" if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES) else value


def rows_to_export(rows: list, fmt: str) -> bytes:
    triage_labels = {"sure": "Sure", "check_it": "Check It", "ask_client": "Ask Client"}
    enriched = []
    for r in rows:
        meta = classify_transaction(r.get("description", ""), r.get("withdrawal"), r.get("deposit"))
        enriched.append({
            "Date": safe_cell(r.get("date", "")),
            "Description": safe_cell(r.get("description", "")),
            "Reference/Check #": safe_cell(r.get("reference", "")),
            "Category": safe_cell(r.get("category") or meta["category"]),
            "Tax Code": safe_cell(r.get("tax_code") or meta["tax_code"]),
            "Review Status": triage_labels.get(r.get("triage") or meta["triage"], "Ask Client"),
            "Withdrawals": r.get("withdrawal"),
            "Deposits": r.get("deposit"),
            "Balance": r.get("balance"),
        })
    df = pd.DataFrame(enriched)
    if fmt == "xlsx":
        buf = io.BytesIO()
        df.to_excel(buf, index=False, sheet_name="Transactions", engine="openpyxl")
        return buf.getvalue()
    return df.to_csv(index=False, float_format="%.2f").encode("utf-8")

# ---------- Running-balance reconciliation ("Needs Review") ----------
def _row_net(row) -> Decimal:
    return (d2(row["deposit"]) if row.get("deposit") is not None else Decimal("0")) - (
        d2(row["withdrawal"]) if row.get("withdrawal") is not None else Decimal("0"))


def _reconcile_totals(rows: list, totals: dict) -> dict:
    """Statement-level check when no running balances exist: starting balance + net activity vs ending balance."""
    opening, reported = d2(totals["starting_balance"]), d2(totals["ending_balance"])
    computed = opening + sum((_row_net(r) for r in rows), Decimal("0"))
    return {
        "status": "mismatch" if computed != reported else "reconciled",
        "opening_balance": float(opening),
        "computed_closing": float(computed),
        "reported_closing": float(reported),
        "difference": float(reported - computed),
        "mismatched_rows": [],
    }


def reconcile(rows: list, totals: Optional[dict] = None) -> dict:
    """Checks opening balance + deposits - withdrawals against each printed running balance and the closing balance."""
    first = next((i for i, r in enumerate(rows) if r.get("balance") is not None), None)
    if first is None:
        if totals and totals.get("starting_balance") is not None and totals.get("ending_balance") is not None:
            return _reconcile_totals(rows, totals)
        return {"status": "unavailable", "message": "No running balance column was found on this statement."}
    opening = d2(rows[first]["balance"]) - _row_net(rows[first])
    for r in rows[:first]:
        opening -= _row_net(r)
    running, mismatches = opening, []
    for idx, r in enumerate(rows):
        running += _row_net(r)
        if r.get("balance") is None:
            continue
        printed = d2(r["balance"])
        if printed != running:
            mismatches.append({"id": r["id"], "row": idx + 1, "date": r.get("date", ""),
                               "expected": float(running), "actual": float(printed),
                               "difference": float(printed - running)})
            running = printed
    computed_closing = opening + sum((_row_net(r) for r in rows), Decimal("0"))
    reported_closing = d2(next(r["balance"] for r in reversed(rows) if r.get("balance") is not None))
    return {
        "status": "mismatch" if mismatches or computed_closing != reported_closing else "reconciled",
        "opening_balance": float(opening),
        "computed_closing": float(computed_closing),
        "reported_closing": float(reported_closing),
        "difference": float(reported_closing - computed_closing),
        "mismatched_rows": mismatches,
    }


def summarize(rows: list, totals: Optional[dict] = None) -> dict:
    withdrawals = sum((d2(r["withdrawal"]) for r in rows if r.get("withdrawal") is not None), Decimal("0"))
    deposits = sum((d2(r["deposit"]) for r in rows if r.get("deposit") is not None), Decimal("0"))
    balances = [r["balance"] for r in rows if r.get("balance") is not None]
    return {
        "transactions": len(rows),
        "total_withdrawals": float(withdrawals),
        "total_deposits": float(deposits),
        "closing_balance": balances[-1] if balances else (totals or {}).get("ending_balance"),
        "reconciliation": reconcile(rows, totals),
    }


def normalize_rows(rows: list) -> list:
    for r in rows:
        for k in AMOUNT_COLUMNS:
            r[k] = float(d2(r[k])) if r.get(k) is not None else None
        meta = classify_transaction(r.get("description", ""), r.get("withdrawal"), r.get("deposit"))
        r["category"] = (r.get("category") or "").strip() or meta["category"]
        r["tax_code"] = (r.get("tax_code") or "").strip() or meta["tax_code"]
        r["triage"] = (r.get("triage") or "").strip() or meta["triage"]
    return rows



# =====================================================================
# Merchant payout splitter (Toast, DoorDash, UberEats, Shopify, Stripe, LawPay)
# =====================================================================
PLATFORMS = ["toast", "doordash", "ubereats", "shopify", "stripe", "lawpay"]
PLATFORM_NAMES = {"toast": "Toast", "doordash": "DoorDash", "ubereats": "UberEats", "shopify": "Shopify",
                  "stripe": "Stripe", "lawpay": "LawPay"}

GROSS_KEYWORDS = ("gross", "subtotal", "sales", "order total", "amount", "total")
NET_KEYWORDS = ("net", "payout", "deposit")
COMMISSION_KEYWORDS = ("commission", "service fee", "marketplace fee", "platform fee", "fee")
PROCESSING_FEE_KEYWORDS = ("processing fee", "card fee", "payment fee", "stripe fee")
TIP_KEYWORDS = ("tip", "gratuity")
PROMO_KEYWORDS = ("promo", "discount", "marketing", "ad fee", "funded")
TAX_KEYWORDS = ("sales tax", "tax collected", "vat", "gst", "tax")
MARKETPLACE_TAX_KEYWORDS = ("marketplace facilitator tax", "marketplace tax", "facilitator tax")
ADJUSTMENT_KEYWORDS = ("error", "adjustment", "dispute", "chargeback", "penalty")

FILE_FEE_PLATFORMS = {"lawpay"}
QBO_HEADERS = ["Journal No", "Journal Date", "Account", "Debits", "Credits", "Description", "Name", "Memo"]

SAMPLE_CSV = {
    "toast": "Business Date,Order Count,Gross Sales,Discounts,Sales Tax,Tips,Net Sales,Deposit Amount\n"
             "2026-09-01,84,2841.50,-40.00,224.12,410.00,2801.50,3435.62\n"
             "2026-09-02,91,3120.75,0.00,249.66,485.20,3120.75,3855.61\n"
             "2026-09-03,77,2560.20,-25.50,202.78,360.00,2534.70,3097.48\n",
    "doordash": "Payout Date,Order ID,Subtotal,Sales Tax Collected,Marketplace Facilitator Tax,Customer Tip,Commission,Payment Processing Fee,Merchant Funded Promo,Error Charge,Net Total\n"
                "2026-09-04,DD-10021,120.00,9.60,9.60,18.00,-30.00,-3.85,-10.00,0.00,94.15\n"
                "2026-09-04,DD-10022,85.00,6.80,0.00,12.00,-21.25,-2.75,0.00,0.00,79.80\n"
                "2026-09-05,DD-10023,200.00,16.00,16.00,25.00,-50.00,-6.20,-15.00,0.00,153.80\n"
                "2026-09-05,ADJ-501,0.00,0.00,0.00,0.00,0.00,0.00,0.00,-12.50,-12.50\n",
    "ubereats": "Date,Order ID,Sales (incl. tax),Tips,Uber Service Fee,Total Payout\n"
                "2026-09-06,UE-5501,48.75,6.00,-14.63,40.12\n"
                "2026-09-06,UE-5502,92.30,11.50,-27.69,76.11\n"
                "2026-09-07,UE-5503,31.15,4.00,-9.35,25.80\n",
    "shopify": "Payout Date,Transaction ID,Gross Amount,Fee,Net Payout\n"
               "2026-09-08,SH-7781,149.00,-4.62,144.38\n"
               "2026-09-08,SH-7782,89.50,-2.90,86.60\n"
               "2026-09-09,SH-7783,320.00,-9.58,310.42\n",
    "stripe": "id,Created (UTC),Gross,Fee,Net\n"
              "txn_1,2026-09-10,250.00,7.55,242.45\ntxn_2,2026-09-10,99.00,3.17,95.83\n"
              "txn_3,2026-09-11,1200.00,35.10,1164.90\n",
    "lawpay": "Date,Transaction ID,Client Matter,Deposit Account,Amount,Fee,Net Deposit\n"
              "2026-09-12,LP-90311,Harper v. Lane - Retainer,Trust,5000.00,147.50,5000.00\n"
              "2026-09-12,LP-90312,Estate of Moreno - Retainer,Trust,2500.00,73.75,2500.00\n"
              "2026-09-13,LP-90313,Kim LLC - Retainer,Trust,1750.00,51.63,1750.00\n",
}


def _to_number(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().str.replace(r"[\$,\s]", "", regex=True)
    negative = s.str.startswith("(") & s.str.endswith(")")
    s = s.str.strip("()")
    nums = pd.to_numeric(s, errors="coerce")
    return nums.where(~negative, -nums)


def _pick_column(df: pd.DataFrame, keywords, exclude=(), used_cols=None):
    used_cols = used_cols or set()
    for kw in keywords:
        for col in df.columns:
            if col in used_cols:
                continue
            name = str(col).strip().lower()
            if kw in name and not any(x in name for x in exclude) and _to_number(df[col]).notna().any():
                return col
    return None


def _sum(series: pd.Series) -> Decimal:
    return sum((d2(v) for v in _to_number(series).dropna()), Decimal("0"))


def effective_rate(gross_total: float, fee_total: float) -> float:
    return float(d2(Decimal(str(fee_total)) / Decimal(str(gross_total)) * 100)) if gross_total else 0.0

def _parse_money(text: str) -> Decimal:
    if not text:
        return Decimal("0")
    cleaned = str(text).strip().replace("$", "").replace(",", "")
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        return d2(cleaned)
    except Exception:
        return Decimal("0")

def _parse_toast_xlsx(raw: bytes) -> dict:
    """Reads Toast Sales Summary .xlsx using actual sheet table headers for exact 14-line breakdown."""
    wb = pd.ExcelFile(io.BytesIO(raw))

    gross_sales = Decimal("0")
    net_sales = Decimal("0")
    discounts = Decimal("0")
    tax_total = Decimal("0")
    tips_total = Decimal("0")
    grat_total = Decimal("0")
    statement_date = date.today().strftime("%Y-%m-%d")

    categories = {}
    tenders = {"card": Decimal("0"), "uber": Decimal("0"), "cash": Decimal("0"), "gift": Decimal("0"), "voucher": Decimal("0")}

    for sheet in wb.sheet_names:
        df = wb.parse(sheet, header=None).fillna("")
        s_lower = sheet.strip().lower()

        # 1. Scan for statement date & Revenue/Net Sales summary rows
        for _, row in df.iterrows():
            cells = [str(c).strip() for c in row.tolist() if str(c).strip() != ""]
            if not cells:
                continue
            m_dt = re.search(r"(\d{4}-\d{2}-\d{2})\s*(?:-|to)\s*(\d{4}-\d{2}-\d{2})", " ".join(cells))
            if m_dt:
                statement_date = m_dt.group(2)

            first = cells[0].lower()
            if s_lower in ("revenue summary", "net sales summary", "all data"):
                if first == "gross sales" and len(cells) > 1 and gross_sales == 0:
                    gross_sales = _parse_money(cells[1])
                elif first == "net sales" and len(cells) > 1 and net_sales == 0:
                    net_sales = _parse_money(cells[1])
                elif "discount" in first and len(cells) > 1 and discounts == 0:
                    discounts = abs(_parse_money(cells[1]))
                elif first in ("tax", "taxes", "gst", "total tax") and len(cells) > 1 and tax_total == 0:
                    tax_total = _parse_money(cells[1])
                elif first in ("tips", "total tips") and len(cells) > 1 and tips_total == 0:
                    tips_total = _parse_money(cells[1])
                elif first in ("gratuity", "gratuities", "total gratuity") and len(cells) > 1 and grat_total == 0:
                    grat_total = _parse_money(cells[1])

        # 2. Parse Sales category summary using the real header row
        if s_lower == "sales category summary":
            hdr_idx = None
            for i, row in df.iterrows():
                vals = [str(c).strip().lower() for c in row.tolist()]
                if "sales category" in vals and "gross sales" in vals:
                    hdr_idx = i
                    col_cat = vals.index("sales category")
                    col_gross = vals.index("gross sales")
                    break
            if hdr_idx is not None:
                for _, row in df.iloc[hdr_idx + 1:].iterrows():
                    cat_name = str(row.iloc[col_cat]).strip()
                    if not cat_name or cat_name.lower() == "total":
                        continue
                    amt = _parse_money(row.iloc[col_gross])
                    if amt > 0:
                        categories[cat_name] = amt

        # 3. Parse Payments summary using the real "Total" column index
        if s_lower == "payments summary":
            hdr_idx = None
            for i, row in df.iterrows():
                vals = [str(c).strip().lower() for c in row.tolist()]
                if "total" in vals and any("payment" in v for v in vals):
                    hdr_idx = i
                    col_tot = vals.index("total")
                    break
            if hdr_idx is not None:
                for _, row in df.iloc[hdr_idx + 1:].iterrows():
                    label_parts = [str(row.iloc[j]).strip() for j in range(col_tot) if str(row.iloc[j]).strip() != ""]
                    row_label = " ".join(label_parts).lower()
                    if not row_label or "total" in row_label:
                        continue
                    amt = _parse_money(row.iloc[col_tot])
                    if amt <= 0:
                        continue
                    if "uber" in row_label:
                        tenders["uber"] += amt
                    elif "cash" in row_label:
                        tenders["cash"] += amt
                    elif "gift" in row_label:
                        tenders["gift"] += amt
                    elif "voucher" in row_label or "promo" in row_label:
                        tenders["voucher"] += amt
                    elif any(k in row_label for k in ("interac", "mastercard", "visa", "amex", "discover")):
                        tenders["card"] += amt

    if gross_sales == 0:
        raise ValueError(f"Could not locate 'Gross sales' in Toast Excel tabs: {', '.join(wb.sheet_names)}.")

    if discounts == 0 and net_sales > 0 and gross_sales > net_sales:
        discounts = gross_sales - net_sales

    combined_tips = tips_total + grat_total
    expected_clearing = gross_sales - discounts + tax_total + combined_tips
    parsed_tender_sum = sum(tenders.values())
    has_tenders = abs(parsed_tender_sum - expected_clearing) <= Decimal("1.00")
    cash_paid_out = combined_tips if has_tenders and tenders["cash"] > 0 else Decimal("0")

    custom_lines = []
    if has_tenders:
        if tenders["card"] > 0:
            custom_lines.append({"date": statement_date, "account": "Card Processor Clearing", "debit": float(tenders["card"]), "credit": 0.0, "memo": "Interac / Visa / Mastercard batches (incl. GST & tips)"})
        if tenders["uber"] > 0:
            custom_lines.append({"date": statement_date, "account": "Uber Eats Clearing Account", "debit": float(tenders["uber"]), "credit": 0.0, "memo": "POS-integrated Uber Eats orders (incl. GST)"})
        if tenders["cash"] > 0:
            custom_lines.append({"date": statement_date, "account": "Cash Clearing / Till Drawer", "debit": float(tenders["cash"]), "credit": 0.0, "memo": "Cash collected at register"})
        if tenders["gift"] > 0:
            custom_lines.append({"date": statement_date, "account": "Gift Card Liability", "debit": float(tenders["gift"]), "credit": 0.0, "memo": "Gift card redemptions"})
        if tenders["voucher"] > 0:
            custom_lines.append({"date": statement_date, "account": "Merchant-Funded Promotions", "debit": float(tenders["voucher"]), "credit": 0.0, "memo": "Promotional vouchers redeemed"})
    else:
        custom_lines.append({"date": statement_date, "account": "Bank Clearing Account", "debit": float(expected_clearing), "credit": 0.0, "memo": "Total POS net sales, tax & tips collected"})

    if discounts > 0:
        custom_lines.append({"date": statement_date, "account": "Delivery Refunds & Comps", "debit": float(discounts), "credit": 0.0, "memo": "Sales discounts, promos & staff meals"})
    if cash_paid_out > 0:
        custom_lines.append({"date": statement_date, "account": "Employee Tips Payable", "debit": float(cash_paid_out), "credit": 0.0, "memo": "Tips & gratuities paid out from cash drawer"})

    if categories and d2(sum(categories.values())) == gross_sales:
        for cat_name, cat_amt in categories.items():
            custom_lines.append({"date": statement_date, "account": f"Gross Sales - {cat_name}", "debit": 0.0, "credit": float(cat_amt), "memo": f"Gross {cat_name.lower()} sales"})
    else:
        custom_lines.append({"date": statement_date, "account": "Gross Sales Revenue", "debit": 0.0, "credit": float(gross_sales), "memo": "Total gross sales"})

    if tax_total > 0:
        custom_lines.append({"date": statement_date, "account": "Sales Tax Payable", "debit": 0.0, "credit": float(tax_total), "memo": "Sales tax / GST collected"})
    if combined_tips > 0:
        custom_lines.append({"date": statement_date, "account": "Employee Tips Payable", "debit": 0.0, "credit": float(combined_tips), "memo": "Customer tips & gratuities liability"})
    if cash_paid_out > 0:
        custom_lines.append({"date": statement_date, "account": "Cash Clearing / Till Drawer", "debit": 0.0, "credit": float(cash_paid_out), "memo": "Cash drawer offset for tips paid out"})

    net_clearing = (tenders["card"] + tenders["uber"] + tenders["cash"] - cash_paid_out) if has_tenders else expected_clearing

    return {
        "rows_parsed": len(wb.sheet_names),
        "gross_column": "Gross sales (Toast Excel)",
        "net_column": "Payments Total (Toast Excel)",
        "gross_total": float(gross_sales),
        "refund_total": float(discounts),
        "file_net_total": float(net_clearing),
        "fee_column": None,
        "fee_total": 0.0,
        "fee_line_items": 0,
        "processing_fee_total": 0.0,
        "tip_total": float(combined_tips),
        "promo_total": 0.0,
        "tax_total": float(tax_total),
        "adjustment_total": 0.0,
        "custom_lines": custom_lines,
    }


def _parse_ubereats_pdf(raw: bytes) -> dict:
    """Extracts each weekly payout page separately with exact deposit date, pre-tax sales, fees & recoverable fee GST."""
    reader = PdfReader(io.BytesIO(raw))
    payout_pages = reader.pages[1:] if len(reader.pages) > 1 else reader.pages

    gross = Decimal("0")
    other = Decimal("0")
    tax = Decimal("0")
    fees = Decimal("0")
    fee_tax = Decimal("0")
    net_payout = Decimal("0")
    pages_matched = 0
    custom_lines = []

    for page in payout_pages:
        txt = page.extract_text() or ""
        m_fee = re.search(r"Marketplace\s+fee[^\d\-$]*-?\$?([\d,]+\.\d{2})", txt, re.I)
        if not m_fee:
            continue

        m_food = re.search(r"Food\s+sales[^\d\-$]*\$?([\d,]+\.\d{2})", txt, re.I)
        m_tax = re.search(r"(?:Tax\s+on\s+(?:food\s+)?sales|GST\s+(?:collected|on\s+sales))[^\d\-$]*\$?([\d,]+\.\d{2})", txt, re.I)
        m_other = re.search(r"Other\s+(?:charges|sales)[^\d\-$]*\$?([\d,]+\.\d{2})", txt, re.I)

        page_tax = _parse_money(m_tax.group(1)) if m_tax else Decimal("0")
        page_other = _parse_money(m_other.group(1)) if m_other else Decimal("0")

        if m_food:
            page_food = _parse_money(m_food.group(1))
        else:
            m_gross = re.search(r"Gross\s+sales[^\d\-$]*\$?([\d,]+\.\d{2})", txt, re.I)
            if not m_gross:
                continue
            page_food = max(Decimal("0"), _parse_money(m_gross.group(1)) - page_tax - page_other)

        page_fee = _parse_money(m_fee.group(1))
        m_fee_tax = re.search(r"(?:Tax\s+on\s+marketplace\s+fee|GST\s+on\s+(?:marketplace\s+)?fee)[^\d\-$]*-?\$?([\d,]+\.\d{2})", txt, re.I)
        page_fee_tax = _parse_money(m_fee_tax.group(1)) if m_fee_tax else Decimal("0")

        m_payout = re.search(r"(?:Total\s+payout|Payout\s+total|Total\s+deposited|Net\s+payout)[^\d\-$]*\$?([\d,]+\.\d{2})", txt, re.I)
        page_net = _parse_money(m_payout.group(1)) if m_payout else (page_food + page_other + page_tax - page_fee - page_fee_tax)
        if abs(page_net - (page_food + page_other + page_tax - page_fee - page_fee_tax)) > Decimal("1.00"):
            page_net = page_food + page_other + page_tax - page_fee - page_fee_tax

                # Extract payout date (either explicit Payout date or Sunday period end + 1 day = Monday deposit)
        p_date = date.today().strftime("%Y-%m-%d")
        m_pdate = re.search(r"(?:Payout\s+date|Initiated\s+on|Paid\s+on)[^\w]*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", txt, re.I)
        m_period = re.search(r"(?:Oct|Sep|Nov|Dec|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug)[a-z]*\s+\d{1,2}\s*[-–]\s*([A-Za-z]+\s+\d{1,2},?\s+\d{4})", txt, re.I)
        if m_pdate:
            try:
                p_date = pd.to_datetime(m_pdate.group(1)).strftime("%Y-%m-%d")
            except Exception:
                pass
        elif m_period:
            try:
                p_date = (pd.to_datetime(m_period.group(1)) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            except Exception:
                pass


        pages_matched += 1
        gross += page_food
        other += page_other
        tax += page_tax
        fees += page_fee
        fee_tax += page_fee_tax
        net_payout += page_net

        custom_lines.extend([
            {"date": p_date, "account": "Bank Clearing Account", "debit": float(page_net), "credit": 0.0, "memo": f"Uber Eats net payout ({p_date})"},
            {"date": p_date, "account": "Delivery Commissions Expense", "debit": float(page_fee), "credit": 0.0, "memo": "Uber Eats marketplace commission"},
            {"date": p_date, "account": "GST Paid on Fees (ITC)", "debit": float(page_fee_tax), "credit": 0.0, "memo": "Recoverable GST/tax on marketplace fee"},
            {"date": p_date, "account": "Gross Sales Revenue", "debit": 0.0, "credit": float(page_food + page_other), "memo": "Gross food & other sales"},
            {"date": p_date, "account": "Sales Tax Payable", "debit": 0.0, "credit": float(page_tax), "memo": "Sales tax / GST collected on orders"},
        ])

    if pages_matched == 0:
        raise ValueError("Could not extract weekly payout summaries from this Uber Eats PDF.")

    return {
        "rows_parsed": pages_matched,
        "gross_column": "Uber Eats PDF Payouts",
        "net_column": "Total payout (PDF)",
        "gross_total": float(gross + other),
        "refund_total": 0.0,
        "file_net_total": float(net_payout),
        "fee_column": "Marketplace fee (PDF)",
        "fee_total": float(fees),
        "fee_line_items": pages_matched,
        "processing_fee_total": 0.0,
        "tip_total": 0.0,
        "promo_total": 0.0,
        "tax_total": float(tax),
        "adjustment_total": float(fee_tax),
        "custom_lines": custom_lines,
    }



def parse_platform_csv(raw: bytes, platform: str = "", filename: str = "") -> dict:
    """Detects gross, net, commissions, processing fees, tips, promos, sales tax, and adjustments."""
    fname = (filename or "").lower()
    if fname.endswith((".xlsx", ".xls")):
        return _parse_toast_xlsx(raw)
    if fname.endswith(".pdf"):
        return _parse_ubereats_pdf(raw)

    try:
        df = pd.read_csv(io.BytesIO(raw), dtype=str, encoding_errors="replace")

    except Exception:
        raise ValueError("Could not read this file as CSV")
    if df.empty:
        raise ValueError("The CSV file has no data rows")

    used = set()
    gross_col = _pick_column(df, GROSS_KEYWORDS, exclude=("net", "fee", "commission", "count", "id", "payout", "tax", "tip", "promo"), used_cols=used)
    if gross_col is None:
        raise ValueError(f"Could not detect a gross sales column. Columns found: {', '.join(map(str, df.columns))}")
    used.add(gross_col)

    net_col = _pick_column(df, NET_KEYWORDS, exclude=("fee", "commission", "date", "id", "count", "net sales"), used_cols=used)
    if net_col:
        used.add(net_col)

    proc_fee_col = _pick_column(df, PROCESSING_FEE_KEYWORDS, exclude=("net", "gross", "rate", "%", "date", "id"), used_cols=used)
    if proc_fee_col:
        used.add(proc_fee_col)

    fee_col = _pick_column(df, COMMISSION_KEYWORDS, exclude=("net", "gross", "rate", "%", "date", "id", "type", "processing"), used_cols=used)
    if fee_col:
        used.add(fee_col)

    if platform in FILE_FEE_PLATFORMS and fee_col is None:
        raise ValueError(f"Could not find a fee column in this file. Columns found: {', '.join(map(str, df.columns))}")

    tip_col = _pick_column(df, TIP_KEYWORDS, exclude=("id", "date", "rate", "%"), used_cols=used)
    if tip_col:
        used.add(tip_col)

    promo_col = _pick_column(df, PROMO_KEYWORDS, exclude=("id", "date", "code", "name"), used_cols=used)
    if promo_col:
        used.add(promo_col)

    mkt_tax_col = _pick_column(df, MARKETPLACE_TAX_KEYWORDS, exclude=("id", "date"), used_cols=used)
    if mkt_tax_col:
        used.add(mkt_tax_col)

    tax_col = _pick_column(df, TAX_KEYWORDS, exclude=("id", "date", "incl", "marketplace", "facilitator"), used_cols=used)
    if tax_col:
        used.add(tax_col)

    adj_col = _pick_column(df, ADJUSTMENT_KEYWORDS, exclude=("id", "date", "reason", "type"), used_cols=used)
    if adj_col:
        used.add(adj_col)

    # Note: In CSVs, fees/promos/adjustments may be negative (-30.00) and refunds positive (+8.75).
    # Taking -_sum(...) converts normal charges into positive expense amounts while preserving refund credits.
    def _expense_sum(col_name):
        if col_name is None:
            return None
        raw_sum = _sum(df[col_name])
        # If column is stored as positive numbers (e.g. Stripe Fee = 7.55), keep positive; if negative (-30.00), flip sign
        vals = _to_number(df[col_name]).dropna()
        neg_count = (vals < 0).sum()
        pos_count = (vals > 0).sum()
        return float(-raw_sum if neg_count > pos_count else raw_sum)

    gross_vals = _to_number(df[gross_col]).dropna()
    gross_total = float(sum((d2(v) for v in gross_vals if v > 0), Decimal("0")))
    refund_total = float(sum((d2(abs(v)) for v in gross_vals if v < 0), Decimal("0")))
    tax_collected = float(_sum(df[tax_col])) if tax_col else 0.0
    mkt_tax = float(_sum(df[mkt_tax_col])) if mkt_tax_col else 0.0
    # Exclude marketplace facilitator tax retained by platform
    remitted_tax = float(max(Decimal("0"), d2(tax_collected) - d2(mkt_tax))) if tax_col else None

    fees = _to_number(df[fee_col]).dropna() if fee_col is not None else pd.Series(dtype=float)

    return {
        "rows_parsed": int(len(df)),
        "gross_column": str(gross_col),
        "net_column": str(net_col) if net_col is not None else None,
        "gross_total": gross_total,
        "file_net_total": float(_sum(df[net_col])) if net_col is not None else None,
        "fee_column": str(fee_col) if fee_col is not None else None,
        "fee_total": _expense_sum(fee_col),
        "fee_line_items": int(len(fees)),
        "processing_fee_total": _expense_sum(proc_fee_col),
        "tip_total": float(_sum(df[tip_col])) if tip_col is not None else None,
        "promo_total": _expense_sum(promo_col),
        "tax_total": remitted_tax,
        "adjustment_total": _expense_sum(adj_col),
        "refund_total": refund_total,
    }


def _trust_ledger(gross: Decimal, fees: Decimal) -> dict:
    """LawPay trust deposits: full amount stays in trust, exact processing fees post against operating."""
    lines = [
        {"account": "Trust Bank Account (IOLTA)", "side": "debit", "debit": float(gross), "credit": 0.0,
         "memo": "Full client funds deposited to trust"},
        {"account": "Client Trust Liability", "side": "credit", "debit": 0.0, "credit": float(gross),
         "memo": "Funds held in trust for clients"},
        {"account": "Credit Card Processing Fees", "side": "debit", "debit": float(fees), "credit": 0.0,
         "memo": "LawPay processing fees (line items from file)"},
        {"account": "Operating Bank Account", "side": "credit", "debit": 0.0, "credit": float(fees),
         "memo": "Fees paid from operating, not trust"},
    ]
    total = gross + fees
    return {"lines": lines, "total_debits": float(total), "total_credits": float(total),
            "difference": 0.0, "balanced": True}


def build_ledger(
    gross_total: float,
    commission_rate: float,
    platform: str = "",
    fee_total: float = None,
    processing_fee_total: float = None,
    tip_total: float = None,
    promo_total: float = None,
    tax_total: float = None,
    adjustment_total: float = None,
    refund_total: float = None,
    custom_lines: list = None,
    force_rate: bool = False,
) -> dict:
    if custom_lines:
        formatted = []
        for x in custom_lines:
            dr = float(d2(x.get("debit", 0)))
            cr = float(d2(x.get("credit", 0)))
            formatted.append({
                "date": x.get("date"),
                "account": x["account"],
                "side": "debit" if dr > 0 else "credit",
                "debit": dr,
                "credit": cr,
                "memo": x.get("memo", ""),
            })
        td = d2(sum(d2(x["debit"]) for x in formatted))
        tc = d2(sum(d2(x["credit"]) for x in formatted))
        return {
            "lines": formatted,
            "total_debits": float(td),
            "total_credits": float(tc),
            "balanced": td == tc and td > 0,
        }

    gross = d2(gross_total)

    # Use exact fee column from CSV unless user explicitly clicked Recalculate with a custom rate
    use_file_fees = (fee_total is not None) and not force_rate
    if use_file_fees:
        commission = d2(fee_total)
        comm_memo = "Platform commissions (exact from file)"
    else:
        rate = Decimal(str(commission_rate)) / Decimal("100")
        commission = d2(gross * rate)
        comm_memo = f"Platform commission @ {commission_rate:g}%"

    proc_fee = d2(processing_fee_total or 0)
    tips = d2(tip_total or 0)
    promos = d2(promo_total or 0)
    tax = d2(tax_total or 0)
    adjustments = d2(adjustment_total or 0)
    refunds = d2(refund_total or 0)

    # Net cash deposited = Gross - Refunds + Tips + Tax - Commission - Processing - Promos - Adjustments
    net = gross - refunds + tips + tax - commission - proc_fee - promos - adjustments

    lines = [
        {"account": "Bank Clearing Account", "side": "debit", "debit": float(net), "credit": 0.0,
         "memo": "Net cash deposited"},
    ]
    if commission != 0:
        lines.append({"account": "Delivery Commissions Expense", "side": "debit",
                      "debit": float(commission) if commission > 0 else 0.0,
                      "credit": float(abs(commission)) if commission < 0 else 0.0,
                      "memo": comm_memo})
    if proc_fee != 0:
        lines.append({"account": "Merchant Processing Fees", "side": "debit",
                      "debit": float(proc_fee) if proc_fee > 0 else 0.0,
                      "credit": float(abs(proc_fee)) if proc_fee < 0 else 0.0,
                      "memo": "Payment card processing fees"})
    if promos != 0:
        lines.append({"account": "Merchant-Funded Promotions", "side": "debit",
                      "debit": float(promos) if promos > 0 else 0.0,
                      "credit": float(abs(promos)) if promos < 0 else 0.0,
                      "memo": "Marketing & merchant-funded discounts"})
    if adjustments != 0:
        lines.append({"account": "Delivery Error Adjustments", "side": "debit",
                      "debit": float(adjustments) if adjustments > 0 else 0.0,
                      "credit": float(abs(adjustments)) if adjustments < 0 else 0.0,
                      "memo": "Order error charges & dispute adjustments"})
    if refunds != 0:
        lines.append({"account": "Delivery Refunds & Comps", "side": "debit",
                      "debit": float(refunds), "credit": 0.0,
                      "memo": "Customer refunds & order voids (contra-revenue)"})

    lines.append({"account": "Gross Sales Revenue", "side": "credit", "debit": 0.0, "credit": float(gross),
                  "memo": "Total gross sales"})

    if tax != 0:
        lines.append({"account": "Sales Tax Payable", "side": "credit",
                      "debit": float(abs(tax)) if tax < 0 else 0.0,
                      "credit": float(tax) if tax > 0 else 0.0,
                      "memo": "Sales tax collected (excl. marketplace facilitator tax)"})
    if tips != 0:
        lines.append({"account": "Employee Tips Payable", "side": "credit",
                      "debit": float(abs(tips)) if tips < 0 else 0.0,
                      "credit": float(tips) if tips > 0 else 0.0,
                      "memo": "Customer tips liability (excluded from revenue)"})

    total_debits = sum((d2(l["debit"]) for l in lines), Decimal("0"))
    total_credits = sum((d2(l["credit"]) for l in lines), Decimal("0"))
    return {
        "lines": lines,
        "total_debits": float(total_debits),
        "total_credits": float(total_credits),
        "difference": float(total_debits - total_credits),
        "balanced": total_debits == total_credits,
    }



def net_variance(file_net_total, ledger: dict):
    """Compares the file's reported net payout with all cash/tender clearing lines of the journal entry."""
    if file_net_total is None:
        return None
    clearing_accounts = {
        "Bank Clearing Account",
        "Card Processor Clearing",
        "Uber Eats Clearing Account",
        "Cash Clearing / Till Drawer",
    }
    clearing_lines = [x for x in ledger["lines"] if x["account"] in clearing_accounts]
    if clearing_lines:
        calculated = d2(sum((d2(x["debit"]) - d2(x["credit"]) for x in clearing_lines), Decimal("0")))
    else:
        calculated = d2(ledger["lines"][0]["debit"])
    file_net = d2(file_net_total)
    diff = file_net - calculated
    return {
        "file_net": float(file_net),
        "calculated_net": float(calculated),
        "difference": float(diff),
        "flagged": diff != 0,
    }



def ledger_to_qbo_csv(payout: dict) -> bytes:
    journal_no = f"LS-{payout['id'][-6:].upper()}"
    journal_date = date.today().strftime("%m/%d/%Y")
    desc = safe_cell(f"{PLATFORM_NAMES.get(payout['platform'], payout['platform'])} payout split - {payout['filename']}")
    rows = [
        [journal_no, journal_date, line["account"],
         f"{line['debit']:.2f}" if line["debit"] else "",
         f"{line['credit']:.2f}" if line["credit"] else "",
         desc, safe_cell(payout.get("client_name", "")), safe_cell(line["memo"])]
        for line in payout["ledger"]["lines"]
    ]
    return pd.DataFrame(rows, columns=QBO_HEADERS).to_csv(index=False).encode("utf-8")

XERO_JOURNAL_HEADERS = ["*Narration", "*Date", "Description", "*AccountCode", "*TaxRate", "*Amount"]

XERO_ACCOUNT_CODES = {
    "Bank Clearing Account": "105",
    "Card Processor Clearing": "106",
    "Uber Eats Clearing Account": "107",
    "Cash Clearing / Till Drawer": "108",
    "Delivery Commissions Expense": "404",
    "Merchant Processing Fees": "405",
    "Merchant-Funded Promotions": "406",
    "Delivery Error Adjustments": "407",
    "Delivery Refunds & Comps": "408",
    "Gross Sales Revenue": "200",
    "Sales Tax Payable": "820",
    "GST Paid on Fees (ITC)": "821",
    "Employee Tips Payable": "825",
    "Gift Card Liability": "830",
}

def ledger_to_xero_csv(payout: dict) -> bytes:
    """Exports a balanced Xero Manual Journal CSV (Debits positive, Credits negative) grouped by payout date."""
    fallback_date = date.today().strftime("%Y-%m-%d")
    base_label = safe_cell(f"{PLATFORM_NAMES.get(payout['platform'], payout['platform'])} payout split - {payout['filename']}")
    rows = []
    for line in payout["ledger"]["lines"]:
        amt = d2(line["debit"]) - d2(line["credit"])
        if amt == 0:
            continue
        row_date = line.get("date") or fallback_date
        narration = f"{base_label} ({row_date})" if line.get("date") else base_label
        acct = line["account"]
        code = "200" if acct.startswith("Gross Sales") else XERO_ACCOUNT_CODES.get(acct, "200")
        desc = safe_cell(f"{acct} — {line['memo']}")
        rows.append([narration, row_date, desc, code, "Tax Exempt (0%)", f"{amt:.2f}"])
    return pd.DataFrame(rows, columns=XERO_JOURNAL_HEADERS).to_csv(index=False).encode("utf-8")



# =====================================================================
# Emergent managed email (Resend) with safety gate
# =====================================================================
_SHORTENERS = ("bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "goo.gl", "rebrand.ly")
_CRED_ASK = ("reply with your password", "reply with the code", "send your password", "cvv",
             "send us your password", "enter your password below", "confirm your card number",
             "your full card number", "seed phrase", "recovery phrase", "verify your card",
             "social security number", "confirm your bank details")
_HOSTISH = re.compile(r"\b(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})", re.I)


def _host_ok(host: str) -> bool:
    if not host or "xn--" in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return not any(host == s or host.endswith("." + s) for s in _SHORTENERS)


def _same_site(shown: str, real: str) -> bool:
    return shown == real or real.endswith("." + shown) or shown.endswith("." + real)


class _EmailScan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.urls, self.anchors = set(), [], []
        self._href, self._text = None, []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag.lower())
        self.urls += [v for k, v in attrs if k.lower() in ("href", "src") and v]
        if tag.lower() == "a":
            self._href = dict((k.lower(), v) for k, v in attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.anchors.append((self._href, "".join(self._text)))
            self._href, self._text = None, []


def _assert_safe_email(subject: str, html: str) -> None:
    scan = _EmailScan()
    scan.feed(html)
    if scan.tags & {"form", "input", "textarea", "select"}:
        raise ValueError("No forms or input fields in email (G2)")
    body = f"{subject}\n{html}".lower()
    for p in _CRED_ASK:
        if p in body:
            raise ValueError(f"Email asks the recipient for credentials: {p!r} (G2)")
    for url in scan.urls:
        low = url.strip().lower()
        if low.startswith(("mailto:", "tel:", "cid:", "#")):
            continue
        if not low.startswith("https://"):
            raise ValueError(f"Email links/assets must be absolute https: {url!r} (G3)")
        host = urlparse(low).hostname or ""
        if not _host_ok(host) or urlparse(low).username is not None:
            raise ValueError(f"Shortened, numeric-host or credential-bearing URL: {url!r} (G3)")
    for href, text in scan.anchors:
        real = urlparse(href.strip().lower()).hostname or ""
        if not real:
            continue
        for m in _HOSTISH.finditer(text):
            if not _same_site(m.group(1).lower(), real):
                raise ValueError(f"Anchor text {m.group(1)!r} != real link host {real!r} (G3)")


async def send_email(*, to: str, subject: str, html: str) -> str:
    _assert_safe_email(subject, html)
    
    # Resend requires a strict payload schema structure
    payload = {
        "from": f"{EMAIL_FROM_NAME} <support@ledgerstreamai.com>",
        "to": [to],
        "subject": subject,
        "html": html
    }
    if EMAIL_REPLY_TO:
        payload["reply_to"] = EMAIL_REPLY_TO

    try:
        async with httpx.AsyncClient(timeout=30) as http:
            resp = await http.post(
                RESEND_API_URL,  # Maps cleanly to 'https://resend.com'
                headers={
                    "Authorization": f"Bearer {EMAIL_KEY}", # Connects your active re_... token
                    "Content-Type": "application/json"
                }, 
                json=payload
            )
        resp.raise_for_status()
        return resp.json().get("id")
    except httpx.HTTPStatusError as e:
        logger.error("Email send failed: %s %s", e.response.status_code, e.response.text)
        raise HTTPException(status_code=502, detail="Failed to send email")
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Email send error: %s", e)
        raise HTTPException(status_code=500, detail="Failed to send email")



# =====================================================================
# Request models
# =====================================================================
class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    firm_name: str = Field(default="", max_length=160)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class GoogleCodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    redirect_uri: str = Field(min_length=1, max_length=500)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    password: str = Field(min_length=8, max_length=128)


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    industry: str = Field(default="", max_length=80)
    contact_email: str = Field(default="", max_length=160)
    platforms: List[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=1000)


class RateIn(BaseModel):
    commission_rate: float = Field(ge=0, le=100)


class StatementRow(BaseModel):
    id: str
    date: str
    description: str = ""
    reference: str = ""
    withdrawal: Optional[float] = None
    deposit: Optional[float] = None
    balance: Optional[float] = None
    category: Optional[str] = None
    tax_code: Optional[str] = None
    triage: Optional[str] = None


class StatementRows(BaseModel):
    rows: List[StatementRow]


class CheckoutIn(BaseModel):
    plan: str
    origin_url: str


class PortalIn(BaseModel):
    origin_url: str


class ContactIn(BaseModel):
    desk: Literal["support", "sales"]
    name: str = Field(min_length=1, max_length=120)
    role: Literal["firm_owner", "staff_bookkeeper", "freelance_bookkeeper", "controller", "other"]
    message: str = Field(min_length=10, max_length=4000)

    @field_validator("name", "message", mode="before")
    @classmethod
    def _strip(cls, v):
        return v.strip() if isinstance(v, str) else v


# =====================================================================
# FastAPI application
# =====================================================================
app = FastAPI(title="LedgerStream AI")


@app.get("/api/")
async def root():
    return {"service": "LedgerStream AI", "status": "ok"}


@app.get("/api/health")
async def health():
    return {"status": "ok", "parser_configured": docai_enabled()}


# ---------- Auth ----------
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


def new_user_doc(email: str, name: str, provider: str, **extra) -> dict:
    return {
        "user_id": new_id("user"), "email": email, "name": name, "auth_provider": provider,
        "plan": "free", "subscription_status": "trial", "pages_used": 0, "created_at": now(), **extra,
    }


@app.post("/api/auth/register")
async def register(body: RegisterIn, request: Request, response: Response, background: BackgroundTasks):
    await throttle(request, "register", 20)
    email = body.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="An account with this email already exists")
    doc = new_user_doc(email, body.name.strip(), "password",
                       firm_name=body.firm_name.strip(), password_hash=hash_password(body.password))
    await db.users.insert_one(doc)
    background.add_task(send_welcome_email, doc)
    refresh_token = set_auth_cookies(response, doc["user_id"], email)
    return {**public_user(doc), "csrf_token": csrf_token_for(refresh_token)}


WELCOME_SITE_URL = "https://ledgerstreamai.com"
WELCOME_BANNER_URL = f"{WELCOME_SITE_URL}/email/welcome-banner.jpg"
WELCOME_SUBJECT = "Welcome to LedgerStream AI \u2013 Your extraction dashboard is ready"
_P = 'style="margin:0 0 14px;font-size:14px;line-height:1.6;color:#0f172a"'
_H3 = 'style="margin:22px 0 10px;font-size:15px;color:#0b132b"'


def _render_welcome_email() -> str:
    return (
        '<table role="presentation" width="100%" style="font-family:Arial,sans-serif;background:#f8fafc">'
        '<tr><td style="padding:24px"><div style="max-width:600px;margin:0 auto">'
        '<div style="text-align: center; margin-bottom: 20px;">'
        f'<img src="{WELCOME_BANNER_URL}" alt="LedgerStream AI Welcome Banner" '
        'style="width: 100%; max-width: 600px; height: auto; border-radius: 4px;" /></div>'
        '<h2 style="margin:0 0 16px;font-size:20px;color:#0b132b">Welcome to LedgerStream AI</h2>'
        f'<p {_P}>Hi there,</p>'
        f'<p {_P}>Thank you for creating an account with LedgerStream AI! We are thrilled to help you automate your '
        'financial data pipelines and eliminate manual spreadsheet entry from your bookkeeping workflow.</p>'
        f'<p {_P}>Your secure, isolated workspace canvas is now fully active.</p>'
        f'<p {_P}>To help you get started right away, your practice profile has been credited with 5 free high-precision '
        'page extractions on the house. These are only deducted when a file conversion succeeds. You can log in and test '
        'the system immediately on your messiest data layouts:</p>'
        f'<p style="margin:22px 0"><a href="{WELCOME_SITE_URL}" style="background:#10b981;color:#052e1f;'
        'padding:11px 20px;border-radius:6px;text-decoration:none;font-weight:bold;display:inline-block">Open Dashboard</a></p>'
        f'<h3 {_H3}>What to test first:</h3>'
        '<ol style="margin:0 0 14px;padding-left:20px;font-size:14px;line-height:1.6;color:#0f172a">'
        '<li style="margin:0 0 10px"><strong>High-Precision Bank Statements:</strong> Drop any multi-page checking summary '
        'PDF into the uploader zone. Our enterprise-grade engine will extract transaction data rows cleanly into CSV or '
        'Excel files without dropping trailing decimals or shifting rows.</li>'
        '<li style="margin:0 0 10px"><strong>Merchant Payout Splitting:</strong> Upload unified statement distributions '
        'from platforms like Toast, DoorDash, UberEats, Shopify, Stripe, or LawPay. The system will automatically '
        'decompose bulk deposits, isolate network processing fees, and map out balanced ledger lines down to the exact '
        'penny.</li></ol>'
        f'<h3 {_H3}>Enterprise Security &amp; Isolation:</h3>'
        f'<p {_P}>We take data sovereignty incredibly seriously. Each accounting firm\'s data is kept entirely separate '
        'under strict isolation protocols, secured with enterprise-grade sign-in cookies and automated lockouts after '
        'repeated failed sign-ins to protect client financial logs.</p>'
        f'<p {_P}>If you encounter any complex statement layouts, need extra test credits for an agency trial batch, or '
        'have structural questions about QuickBooks/Xero ledger alignment, please reply directly to this thread. Our '
        'support team is here to assist you.</p>'
        f'<p {_P}>Best regards,<br>Abdullahi Badmus<br>Founder, LedgerStream AI<br>'
        '<a href="mailto:support@ledgerstreamai.com" style="color:#059669">support@ledgerstreamai.com</a><br>'
        f'<a href="{WELCOME_SITE_URL}" style="color:#059669">https://ledgerstreamai.com</a></p>'
        '</div></td></tr></table>'
    )


async def send_welcome_email(user: dict):
    """Runs after the sign-up response is sent; failures are logged, never surfaced to the user."""
    try:
        await send_email(to=user["email"], subject=WELCOME_SUBJECT, html=_render_welcome_email())
        logger.info("Welcome email sent to user %s", user["user_id"])
    except HTTPException as e:
        logger.warning("Welcome email failed for %s: %s", user["user_id"], e.detail)


@app.post("/api/auth/login")
async def login(body: LoginIn, request: Request, response: Response):
    email = body.email.lower()
    identifier = f"{client_ip(request)}:{email}"
    attempt = await db.login_attempts.find_one({"identifier": identifier}, {"_id": 0})
    if attempt and attempt.get("locked_until") and _as_utc(attempt["locked_until"]) > now():
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again in 15 minutes.")
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if not user or not user.get("password_hash") or not verify_password(body.password, user["password_hash"]):
        count = (attempt or {}).get("count", 0) + 1
        update = {"count": count, "updated_at": now()}
        if count >= MAX_LOGIN_ATTEMPTS:
            update = {"count": 0, "locked_until": now() + timedelta(minutes=LOCKOUT_MINUTES)}
        await db.login_attempts.update_one({"identifier": identifier}, {"$set": update}, upsert=True)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    await db.login_attempts.delete_one({"identifier": identifier})
    refresh_token = set_auth_cookies(response, user["user_id"], email)
    return {**public_user(user), "csrf_token": csrf_token_for(refresh_token)}


@app.post("/api/auth/google")
async def google_login(body: GoogleCodeIn, request: Request, response: Response, background: BackgroundTasks):
    """Standard Google OAuth 2.0 code exchange; redirect_uri must be <trusted frontend>/auth/google."""
    await throttle(request, "google", 60)
    parsed = urlparse(body.redirect_uri)
    if parsed.path != "/auth/google":
        raise HTTPException(status_code=400, detail="Invalid Google redirect address")
    trusted_origin(f"{parsed.scheme}://{parsed.netloc}", request)
    client_id, client_secret = os.environ.get("GOOGLE_CLIENT_ID"), os.environ.get("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise HTTPException(status_code=503, detail="Google sign-in isn't configured yet")
    async with httpx.AsyncClient(timeout=15) as http:
        r = await http.post(GOOGLE_TOKEN_URL, data={
            "code": body.code, "client_id": client_id, "client_secret": client_secret,
            "redirect_uri": body.redirect_uri, "grant_type": "authorization_code",
        })
    if r.status_code != 200:
        logger.warning("Google token exchange failed: %s %s", r.status_code, r.text[:300])
        raise HTTPException(status_code=401, detail="Google sign-in failed. Please try again.")
    try:
        info = await run_in_threadpool(
            google_id_token.verify_oauth2_token, r.json()["id_token"], google_requests.Request(), client_id)
    except (ValueError, KeyError, GoogleAuthError):
        raise HTTPException(status_code=401, detail="Google sign-in could not be verified")
    if not info.get("email_verified"):
        raise HTTPException(status_code=401, detail="Your Google email address isn't verified")
    email = info["email"].lower()
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if user:
        await db.users.update_one({"user_id": user["user_id"]},
                                   {"$set": {"picture": info.get("picture"), "google_sub": info["sub"]}})
        user["picture"] = info.get("picture")
    else:
        user = new_user_doc(email, info.get("name", ""), "google", picture=info.get("picture"), google_sub=info["sub"])
        await db.users.insert_one(user)
        user.pop("_id", None)
        background.add_task(send_welcome_email, user)
    refresh_token = set_auth_cookies(response, user["user_id"], email)
    return {**public_user(user), "csrf_token": csrf_token_for(refresh_token)}


@app.get("/api/auth/me")
async def me(request: Request, user: dict = Depends(get_current_user)):
    return {**public_user(user), "csrf_token": request_csrf_token(request)}


@app.post("/api/auth/refresh")
async def refresh(request: Request, response: Response):
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token")
    try:
        payload = decode_token(token, "refresh")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    user = await db.users.find_one({"user_id": payload["sub"]}, {"_id": 0})
    if not user or token_revoked(user, payload):
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    response.set_cookie("access_token", create_access_token(user["user_id"], user["email"]), max_age=900, **COOKIE_OPTS)
    return {"ok": True}


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    for name in ("access_token", "refresh_token"):
        response.delete_cookie(name, path="/", secure=True, samesite="none")
    return {"ok": True}


async def _send_reset_email(user: dict, link: str):
    try:
        await send_email(to=user["email"], subject=f"Reset your {EMAIL_FROM_NAME} password",
                         html=_render_reset_email(user.get("name", ""), link))
    except HTTPException as e:
        logger.warning("Password reset email failed for %s: %s", user["user_id"], e.detail)


@app.post("/api/auth/forgot-password")
async def forgot_password(body: ForgotIn, request: Request, background: BackgroundTasks):
    await throttle(request, "forgot", 5)
    user = await db.users.find_one({"email": body.email.lower()}, {"_id": 0})
    if user:
        token = secrets.token_urlsafe(32)
        await db.password_reset_tokens.update_many({"user_id": user["user_id"], "used": False}, {"$set": {"used": True}})
        await db.password_reset_tokens.insert_one({
            "token": token, "user_id": user["user_id"], "used": False,
            "expires_at": now() + timedelta(hours=1),
        })
        try:
            base = trusted_origin(request.headers.get("origin", ""), request)
        except HTTPException:
            base = ALLOWED_ORIGINS[0]
        background.add_task(_send_reset_email, user, f"{base}/reset-password?token={token}")
    return {"ok": True}


def _render_reset_email(name: str, link: str) -> str:
    return (
        '<table role="presentation" width="100%" style="font-family:Arial,sans-serif;background:#f8fafc">'
        '<tr><td style="padding:24px">'
        '<h2 style="margin:0 0 12px;font-size:18px;color:#0b132b">Reset your password</h2>'
        f'<p style="margin:0 0 12px;font-size:14px;line-height:1.5;color:#0f172a">Hi {escape(name or "there")}, we received a '
        f'request to reset the password for your {escape(EMAIL_FROM_NAME)} account. The link below expires in 1 hour.</p>'
        f'<p style="margin:20px 0"><a href="{escape(link)}" style="background:#10b981;color:#052e1f;padding:10px 18px;'
        'border-radius:6px;text-decoration:none;font-weight:bold">Choose a new password</a></p>'
        '<p style="margin:0 0 12px;font-size:13px;color:#64748b">If you did not ask for this, you can ignore this email and '
        'your password stays the same.</p>'
        f'<p style="margin-top:16px;font-size:12px;color:#94a3b8">Sent by {escape(EMAIL_FROM_NAME)}. '
        'We never ask for your password or card details by email.</p>'
        '</td></tr></table>'
    )


@app.post("/api/auth/reset-password")
async def reset_password(body: ResetIn):
    rec = await db.password_reset_tokens.find_one({"token": body.token, "used": False}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=400, detail="Invalid or used reset token")
    if _as_utc(rec["expires_at"]) < now():
        raise HTTPException(status_code=400, detail="Reset token expired")
    await db.users.update_one({"user_id": rec["user_id"]}, {"$set": {
        "password_hash": hash_password(body.password), "password_changed_at": now()}})
    await db.password_reset_tokens.update_many({"user_id": rec["user_id"]}, {"$set": {"used": True}})
    return {"ok": True}


# ---------- Clients ----------
def _clean_client(body: ClientIn) -> dict:
    data = body.model_dump()
    data["name"] = data["name"].strip()
    data["platforms"] = [p for p in data["platforms"] if p in PLATFORMS]
    return data


@app.get("/api/clients")
async def list_clients(user: dict = Depends(get_current_user)):
    owner = user["user_id"]
    clients = await db.clients.find({"owner_id": owner}, {"_id": 0}).sort("created_at", -1).to_list(500)
    stats = {}
    async for s in db.statements.aggregate([
        {"$match": {"owner_id": owner}},
        {"$group": {"_id": "$client_id", "statements": {"$sum": 1}, "pages": {"$sum": "$pages"}}},
    ]):
        stats[s["_id"]] = {"statements": s["statements"], "pages": s["pages"]}
    payout_counts = {}
    async for p in db.payouts.aggregate([
        {"$match": {"owner_id": owner}}, {"$group": {"_id": "$client_id", "n": {"$sum": 1}}},
    ]):
        payout_counts[p["_id"]] = p["n"]
    for c in clients:
        st = stats.get(c["id"], {})
        c["statements_count"] = st.get("statements", 0)
        c["pages_converted"] = st.get("pages", 0)
        c["payouts_count"] = payout_counts.get(c["id"], 0)
    return clients


@app.post("/api/clients")
async def create_client(body: ClientIn, user: dict = Depends(get_current_user)):
    doc = {"id": new_id("cli"), "owner_id": user["user_id"], **_clean_client(body), "created_at": now().isoformat()}
    await db.clients.insert_one(doc)
    doc.pop("_id", None)
    return doc


@app.put("/api/clients/{client_id}")
async def update_client(client_id: str, body: ClientIn, user: dict = Depends(get_current_user)):
    owner = user["user_id"]
    await get_owned_client(owner, client_id)
    data = _clean_client(body)
    await db.clients.update_one({"id": client_id, "owner_id": owner}, {"$set": data})
    await db.statements.update_many({"client_id": client_id, "owner_id": owner}, {"$set": {"client_name": data["name"]}})
    await db.payouts.update_many({"client_id": client_id, "owner_id": owner}, {"$set": {"client_name": data["name"]}})
    return await get_owned_client(owner, client_id)


@app.delete("/api/clients/{client_id}")
async def delete_client(client_id: str, user: dict = Depends(get_current_user)):
    await get_owned_client(user["user_id"], client_id)
    await db.clients.delete_one({"id": client_id, "owner_id": user["user_id"]})
    return {"ok": True}


# ---------- Bank Statement Converter ----------
async def _read_upload(file: UploadFile) -> bytes:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the 25 MB limit")
    return raw


async def _last_engine_check(user_id: str):
    return await db.engine_checks.find_one({"user_id": user_id}, {"_id": 0, "user_id": 0}, sort=[("checked_at", -1)])


@app.get("/api/statements/engine")
async def statement_engine(user: dict = Depends(get_current_user)):
    return {"engine": "google_document_ai", "configured": docai_enabled(),
            "region": os.environ.get("DOCUMENTAI_LOCATION", ""), "last_check": await _last_engine_check(user["user_id"])}


@app.post("/api/statements/engine/check")
async def check_engine(user: dict = Depends(get_current_user)):
    last = await _last_engine_check(user["user_id"])
    if last and _as_utc(last["checked_at"]) > now() - timedelta(seconds=DIAG_COOLDOWN_SECONDS):
        raise HTTPException(status_code=429, detail=f"Please wait {DIAG_COOLDOWN_SECONDS} seconds between connection checks")
    result = await run_in_threadpool(run_docai_diagnostic)
    doc = {"user_id": user["user_id"], **result, "checked_at": now().isoformat()}
    await db.engine_checks.insert_one(doc)
    doc.pop("_id", None)
    doc.pop("user_id", None)
    return doc


@app.post("/api/statements")
async def convert_statement(
    file: UploadFile = File(...), client_id: str = Form(...), user: dict = Depends(get_current_user),
):
    client_doc = await get_owned_client(user["user_id"], client_id)
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF bank statements are supported")
    if not docai_enabled():
        raise HTTPException(
            status_code=503,
            detail="Google Document AI is not connected yet. Add GOOGLE_APPLICATION_CREDENTIALS_JSON, DOCUMENTAI_LOCATION and DOCUMENTAI_PROCESSOR_ID to enable PDF parsing.",
        )
    raw = await _read_upload(file)
    try:
        pages = await run_in_threadpool(count_pages, raw)
    except Exception:
        raise HTTPException(status_code=400, detail="This file is not a readable PDF")
    if pages > DOCAI_MAX_PAGES:
        raise HTTPException(status_code=400, detail=f"Statements can have up to {DOCAI_MAX_PAGES} pages per upload. "
                                                    f"This one has {pages}; split the PDF and upload each part.")
    if not await reserve_pages(user, pages):
        raise HTTPException(status_code=402, detail=page_limit_message(user, pages))
    try:
        rows, totals = await run_in_threadpool(run_statement_pipeline, raw)
    except Exception as e:
        await release_pages(user, pages)
        logger.exception("Document AI pipeline failed")
        reason = str(e) if isinstance(e, (DocumentAIError, DocumentAINotConfigured)) else "Statement parsing failed"
        raise HTTPException(status_code=424, detail=f"{reason}. Your pages were not charged.")
    doc = {
        "id": new_id("stm"), "kind": "statement", "owner_id": user["user_id"],
        "client_id": client_doc["id"], "client_name": client_doc["name"], "filename": file.filename,
        "pages": pages, "engine": "google_document_ai", "status": "completed", "rows": rows,
        "statement_totals": totals, "summary": summarize(rows, totals), "created_at": now().isoformat(),
    }
    await db.statements.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def _owned_statement(user: dict, statement_id: str) -> dict:
    doc = await db.statements.find_one({"id": statement_id, "owner_id": user["user_id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Statement not found")
    return doc


@app.get("/api/statements/{statement_id}")
async def get_statement(statement_id: str, user: dict = Depends(get_current_user)):
    return await _owned_statement(user, statement_id)


@app.put("/api/statements/{statement_id}/rows")
async def save_rows(statement_id: str, body: StatementRows, user: dict = Depends(get_current_user)):
    current = await _owned_statement(user, statement_id)
    rows = normalize_rows([r.model_dump() for r in body.rows])
    await db.statements.update_one(
        {"id": statement_id, "owner_id": user["user_id"]},
        {"$set": {"rows": rows, "summary": summarize(rows, current.get("statement_totals")),
                  "updated_at": now().isoformat()}},
    )
    return await _owned_statement(user, statement_id)


@app.get("/api/statements/{statement_id}/export")
async def export_statement(statement_id: str, fmt: str = "csv", user: dict = Depends(get_current_user)):
    doc = await _owned_statement(user, statement_id)
    fmt = "xlsx" if fmt == "xlsx" else "csv"
    content = await run_in_threadpool(rows_to_export, doc["rows"], fmt)
    base = doc["filename"].rsplit(".", 1)[0]
    media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if fmt == "xlsx" else "text/csv"
    return Response(content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{base}_ledger.{fmt}"'})


# ---------- Merchant Payout Splitter ----------
@app.get("/api/payouts/sample/{platform}")
async def sample_payout_csv(platform: str, user: dict = Depends(get_current_user)):
    if platform not in SAMPLE_CSV:
        raise HTTPException(status_code=404, detail="Unknown platform")
    return Response(SAMPLE_CSV[platform], media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="sample_{platform}_payout.csv"'})

@app.get("/api/payouts/{payout_id}/export/xero")
async def export_payout_xero(payout_id: str, user: dict = Depends(get_current_user)):
    doc = await _owned_payout(user, payout_id)
    csv_bytes = ledger_to_xero_csv(doc)
    fname = f"xero_journal_{doc['platform']}_{doc['id'][-6:]}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )



@app.post("/api/payouts")
async def split_payout(
    file: UploadFile = File(...), client_id: str = Form(...), platform: str = Form(...),
    commission_rate: float = Form(30.0), user: dict = Depends(get_current_user),
):
    client_doc = await get_owned_client(user["user_id"], client_id)
    if platform not in PLATFORMS:
        raise HTTPException(status_code=400, detail="Unsupported platform")
    if not 0 <= commission_rate <= 100:
        raise HTTPException(status_code=400, detail="Commission rate must be between 0 and 100")
    raw = await _read_upload(file)
    try:
            parsed = await run_in_threadpool(parse_platform_csv, raw, platform, file.filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if parsed.get("fee_total") is not None:
        commission_rate = effective_rate(parsed["gross_total"], parsed["fee_total"])
    ledger = build_ledger(
        parsed["gross_total"],
        commission_rate,
        platform,
        fee_total=parsed.get("fee_total"),
        processing_fee_total=parsed.get("processing_fee_total"),
        tip_total=parsed.get("tip_total"),
        promo_total=parsed.get("promo_total"),
        tax_total=parsed.get("tax_total"),
        adjustment_total=parsed.get("adjustment_total"),
        refund_total=parsed.get("refund_total"),
        custom_lines=parsed.get("custom_lines"),
    )
    doc = {
        "id": new_id("pay"), "kind": "payout", "owner_id": user["user_id"],
        "client_id": client_doc["id"], "client_name": client_doc["name"], "platform": platform,
        "filename": file.filename, **parsed, "commission_rate": commission_rate,
        "ledger": ledger, "net_variance": net_variance(parsed["file_net_total"], ledger),
        "created_at": now().isoformat(),
    }
    await db.payouts.insert_one(doc)
    doc.pop("_id", None)
    return doc


async def _owned_payout(user: dict, payout_id: str) -> dict:
    doc = await db.payouts.find_one({"id": payout_id, "owner_id": user["user_id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout not found")
    return doc


@app.get("/api/payouts/{payout_id}")
async def get_payout(payout_id: str, user: dict = Depends(get_current_user)):
    return await _owned_payout(user, payout_id)


@app.post("/api/payouts/{payout_id}/recalculate")
async def recalculate_payout(payout_id: str, body: RateIn, user: dict = Depends(get_current_user)):
    doc = await _owned_payout(user, payout_id)
    if doc["platform"] in FILE_FEE_PLATFORMS:
        raise HTTPException(status_code=400, detail="LawPay fees are read from the file and can't be recalculated with a rate")
    ledger = build_ledger(
        doc["gross_total"],
        body.commission_rate,
        doc["platform"],
        fee_total=doc.get("fee_total"),
        processing_fee_total=doc.get("processing_fee_total"),
        tip_total=doc.get("tip_total"),
        promo_total=doc.get("promo_total"),
        tax_total=doc.get("tax_total"),
        adjustment_total=doc.get("adjustment_total"),
        refund_total=doc.get("refund_total"),
        force_rate=True,
    )
    update = {"commission_rate": body.commission_rate, "ledger": ledger,
              "net_variance": net_variance(doc.get("file_net_total"), ledger)}
    await db.payouts.update_one({"id": payout_id, "owner_id": user["user_id"]}, {"$set": update})
    return {**doc, **update}


@app.get("/api/payouts/{payout_id}/qbo")
async def payout_qbo_csv(payout_id: str, user: dict = Depends(get_current_user)):
    doc = await _owned_payout(user, payout_id)
    return Response(ledger_to_qbo_csv(doc), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="qbo_journal_{doc["platform"]}_{payout_id[-6:]}.csv"'})


# ---------- History & Dashboard ----------
LIST_PROJECTION = {"_id": 0, "rows": 0}


@app.get("/api/history")
async def history(client_id: Optional[str] = None, kind: Optional[str] = None, user: dict = Depends(get_current_user)):
    query = {"owner_id": user["user_id"]}
    if client_id:
        query["client_id"] = client_id
    if kind == "needs_review":
        return await db.statements.find(
            {**query, "summary.reconciliation.status": "mismatch"}, LIST_PROJECTION
        ).sort("created_at", -1).to_list(1000)
    if kind == "variance":
        return await db.payouts.find(
            {**query, "net_variance.flagged": True}, LIST_PROJECTION
        ).sort("created_at", -1).to_list(1000)
    items = []
    if kind in (None, "statement"):
        items += await db.statements.find(query, LIST_PROJECTION).to_list(1000)
    if kind in (None, "payout"):
        items += await db.payouts.find(query, LIST_PROJECTION).to_list(1000)
    return sorted(items, key=lambda x: x["created_at"], reverse=True)


@app.get("/api/history/review-count")
async def review_count(user: dict = Depends(get_current_user)):
    owner = user["user_id"]
    return {
        "needs_review": await db.statements.count_documents({"owner_id": owner, "summary.reconciliation.status": "mismatch"}),
        "variance": await db.payouts.count_documents({"owner_id": owner, "net_variance.flagged": True}),
    }


VARIANCE_HEADERS = ["Date", "Client", "Platform", "File", "Gross Sales", "Commission / Fee Basis",
                    "File Net Payout", "Journal Deposit", "Difference"]


def variance_to_csv(payouts: list) -> bytes:
    rows = [[
        p["created_at"][:10], safe_cell(p.get("client_name", "")), PLATFORM_NAMES.get(p["platform"], p["platform"]),
        safe_cell(p["filename"]),
        f"{p['gross_total']:.2f}",
        f"{p['fee_total']:.2f} fees from file" if p["platform"] in FILE_FEE_PLATFORMS else f"{p['commission_rate']:g}% commission",
        f"{p['net_variance']['file_net']:.2f}", f"{p['net_variance']['calculated_net']:.2f}",
        f"{p['net_variance']['difference']:.2f}",
    ] for p in payouts]
    if rows:
        total = sum((d2(p["net_variance"]["difference"]) for p in payouts), Decimal("0"))
        rows.append(["Total", "", "", f"{len(payouts)} flagged payout(s)", "", "", "", "", f"{total:.2f}"])
    return pd.DataFrame(rows, columns=VARIANCE_HEADERS).to_csv(index=False).encode("utf-8")


@app.get("/api/history/variance-export")
async def variance_export(client_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    query = {"owner_id": user["user_id"], "net_variance.flagged": True}
    label = "all_clients"
    if client_id:
        client_doc = await get_owned_client(user["user_id"], client_id)
        query["client_id"] = client_id
        label = re.sub(r"[^a-z0-9]+", "_", client_doc["name"].lower()).strip("_") or "client"
    payouts = await db.payouts.find(query, LIST_PROJECTION).sort("created_at", 1).to_list(5000)
    return Response(variance_to_csv(payouts), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="payout_variances_{label}.csv"'})


@app.delete("/api/history/{kind}/{item_id}")
async def delete_history(kind: str, item_id: str, user: dict = Depends(get_current_user)):
    coll = {"statement": db.statements, "payout": db.payouts}.get(kind)
    if coll is None:
        raise HTTPException(status_code=404, detail="Not found")
    res = await coll.delete_one({"id": item_id, "owner_id": user["user_id"]})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return {"ok": True}


@app.get("/api/dashboard/summary")
async def dashboard_summary(user: dict = Depends(get_current_user)):
    owner = {"owner_id": user["user_id"]}
    txn = 0
    async for s in db.statements.aggregate([{"$match": owner}, {"$group": {"_id": None, "t": {"$sum": "$summary.transactions"}}}]):
        txn = s["t"]
    return {
        "clients": await db.clients.count_documents(owner),
        "statements": await db.statements.count_documents(owner),
        "payouts": await db.payouts.count_documents(owner),
        "transactions_extracted": txn,
    }


# ---------- Billing (Stripe subscriptions) ----------
async def _activate(session_id: str, session=None):
    """Idempotently marks a transaction paid and upgrades the user's plan."""
    res = await db.payment_transactions.update_one(
        {"session_id": session_id, "payment_status": {"$ne": "paid"}},
        {"$set": {"status": "completed", "payment_status": "paid",
                  "stripe_subscription_id": getattr(session, "subscription", None) if session else None,
                  "stripe_customer_id": getattr(session, "customer", None) if session else None,
                  "updated_at": now()}},
    )
    if res.modified_count == 0:
        return
    tx = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
    await db.users.update_one({"user_id": tx["user_id"]}, {"$set": {
        "plan": tx["plan"], "subscription_status": "active_subscriber", "stripe_customer_id": tx.get("stripe_customer_id"),
        "stripe_subscription_id": tx.get("stripe_subscription_id"), "plan_updated_at": now(),
    }})


def _create_checkout_session(kwargs):
    if STRIPE_TAX_MODE == "full":
        try:
            return stripe.checkout.Session.create(**kwargs, managed_payments={"enabled": True})
        except stripe.error.InvalidRequestError as e:
            msg = (e.user_message or str(e)).lower()
            if "managed payments" not in msg and "ineligible" not in msg and "managed_payments" not in msg:
                raise
            logger.warning("Managed payments unavailable, falling back to automatic tax: %s", msg)
    return stripe.checkout.Session.create(**kwargs, automatic_tax={"enabled": True}, billing_address_collection="required")


@app.get("/api/billing/summary")
async def billing_summary(user: dict = Depends(get_current_user)):
    return {**public_user(user), "has_portal": bool(user.get("stripe_customer_id"))}


def get_plan_price(lookup_key: str):
    """Returns the active plan price; creates the product + monthly USD price on first use in a new Stripe account."""
    prices = stripe.Price.list(lookup_keys=[lookup_key], active=True, limit=1).data
    if prices:
        return prices[0]
    entry = STRIPE_CATALOG[lookup_key]
    product = next((p for p in stripe.Product.list(active=True, limit=100).auto_paging_iter()
                    if (p.metadata or {}).get("emergent_product_id") == entry["product_key"]), None)
    if product is None:
        product = stripe.Product.create(name=entry["name"], tax_code="txcd_10103001", metadata={
            "managed_by": "emergent", "emergent_product_id": entry["product_key"]})
    logger.info("Creating Stripe price %s on product %s", lookup_key, product.id)
    return stripe.Price.create(product=product.id, unit_amount=entry["amount"], currency="usd",
                               recurring={"interval": "month"}, lookup_key=lookup_key, transfer_lookup_key=True)


@app.post("/api/payments/checkout")
async def create_checkout(body: CheckoutIn, request: Request, user: dict = Depends(get_current_user)):
    lookup_key = PLAN_LOOKUP.get(body.plan)
    if not lookup_key:
        raise HTTPException(status_code=400, detail="Unknown plan")
    try:
        price = await run_in_threadpool(get_plan_price, lookup_key)
    except stripe.error.StripeError as e:
        logger.exception("Stripe plan setup failed")
        raise HTTPException(status_code=502, detail=f"Stripe couldn't set up the {body.plan.title()} plan: "
                                                    f"{e.user_message or 'check that your Stripe key can create products and prices'}")
    origin = trusted_origin(body.origin_url, request)
    kwargs = dict(
        line_items=[{"price": price.id, "quantity": 1}],
        mode="subscription",
        success_url=f"{origin}/payment/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{origin}/payment/cancel",
        customer_email=user["email"],
        metadata={"user_id": user["user_id"], "plan": body.plan, "lookup_key": lookup_key},
    )
    try:
        session = _create_checkout_session(kwargs)
    except stripe.error.StripeError as e:
        logger.exception("Stripe checkout failed")
        raise HTTPException(status_code=502, detail=e.user_message or "Payment provider error")
    await db.payment_transactions.insert_one({
        "session_id": session.id, "user_id": user["user_id"], "plan": body.plan, "lookup_key": lookup_key,
        "amount": float(price.unit_amount or 0) / 100.0, "currency": price.currency,
        "status": "initiated", "payment_status": "pending", "created_at": now(), "updated_at": now(),
    })
    return {"checkout_url": session.url, "session_id": session.id}


@app.get("/api/payments/status/{session_id}")
async def payment_status(session_id: str, user: dict = Depends(get_current_user)):
    record = await db.payment_transactions.find_one({"session_id": session_id, "user_id": user["user_id"]}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if record.get("payment_status") != "paid":
        try:
            s = stripe.checkout.Session.retrieve(session_id)
            if s.payment_status == "paid" or s.status == "complete":
                await _activate(session_id, s)
                record = await db.payment_transactions.find_one({"session_id": session_id}, {"_id": 0})
        except stripe.error.StripeError:
            pass
    return {"session_id": record["session_id"], "status": record["status"],
            "payment_status": record["payment_status"], "plan": record.get("plan")}


def _portal_configuration_id() -> str:
    """Portal config that lets subscribers switch between Starter and Agency."""
    products = []
    for lookup_key in PLAN_LOOKUP.values():
        price = get_plan_price(lookup_key)
        products.append({"product": price.product, "prices": [price.id]})
    features = {
        "invoice_history": {"enabled": True},
        "payment_method_update": {"enabled": True},
        "subscription_cancel": {"enabled": True, "mode": "at_period_end"},
        "subscription_update": {"enabled": True, "default_allowed_updates": ["price"],
                                "proration_behavior": "create_prorations", "products": products},
    }
    for cfg in stripe.billing_portal.Configuration.list(active=True, limit=20).auto_paging_iter():
        if cfg.metadata.get("managed_by") == "ledgerstream":
            return stripe.billing_portal.Configuration.modify(cfg.id, features=features).id
    return stripe.billing_portal.Configuration.create(
        business_profile={"headline": "LedgerStream AI billing"}, features=features,
        metadata={"managed_by": "ledgerstream"},
    ).id


@app.post("/api/billing/portal")
async def billing_portal(body: PortalIn, request: Request, user: dict = Depends(get_current_user)):
    customer = user.get("stripe_customer_id")
    if not customer or user.get("plan") not in PAID_PLANS:
        raise HTTPException(status_code=400, detail="No active subscription to manage yet")
    try:
        session = stripe.billing_portal.Session.create(
            customer=customer, configuration=_portal_configuration_id(),
            return_url=f"{trusted_origin(body.origin_url, request)}/billing",
        )
    except stripe.error.StripeError as e:
        logger.exception("Stripe portal failed")
        raise HTTPException(status_code=502, detail=e.user_message or "Could not open the billing portal")
    return {"url": session.url}


@app.post("/api/webhooks/stripe")
@app.post("/api/stripe/webhook")
async def stripe_webhook(request: Request):
    payload = await request.body()
    try:
        event = stripe.Webhook.construct_event(payload, request.headers.get("stripe-signature", ""), STRIPE_WEBHOOK_SECRET)
    except (stripe.error.SignatureVerificationError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid signature")
    obj, t = event["data"]["object"], event["type"]
    if t in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        if obj.get("payment_status") == "paid" or obj.get("status") == "complete":
            await _activate(obj["id"], stripe.checkout.Session.construct_from(obj, stripe.api_key))
    elif t in ("checkout.session.async_payment_failed", "checkout.session.expired"):
        status = "failed" if t.endswith("failed") else "expired"
        await db.payment_transactions.update_one({"session_id": obj["id"]},
                                                 {"$set": {"status": status, "payment_status": status, "updated_at": now()}})
    elif t == "customer.subscription.updated" and obj.get("status") in ("active", "trialing"):
        items = (obj.get("items") or {}).get("data") or []
        lookup_key = items[0]["price"].get("lookup_key") if items else None
        plan = next((p for p, k in PLAN_LOOKUP.items() if k == lookup_key), None)
        if plan:
            await db.users.update_one(
                {"$or": [{"stripe_subscription_id": obj["id"]}, {"stripe_customer_id": obj.get("customer") or "_none_"}]},
                {"$set": {"plan": plan, "subscription_status": "active_subscriber",
                          "stripe_subscription_id": obj["id"], "plan_updated_at": now()}},
            )
    elif t == "customer.subscription.deleted":
        match = [{"stripe_subscription_id": obj["id"]}]
        if obj.get("customer"):
            match.append({"stripe_customer_id": obj["customer"]})
        await db.users.update_one(
            {"$or": match},
            {"$set": {"plan": "free", "subscription_status": "trial", "plan_updated_at": now()}},
        )
    logger.info("Stripe webhook processed: %s", t)
    return {"status": "ok"}


# ---------- Contact form (routes to support/sales desk + confirmation email) ----------
CONTACT_DESKS = {
    "support": ("General Support & Engineering", "SUPPORT_DESK_EMAIL"),
    "sales": ("Enterprise & Firm Sales", "SALES_DESK_EMAIL"),
}
CONTACT_ROLES = {
    "firm_owner": "Firm owner / CPA",
    "staff_bookkeeper": "Staff bookkeeper",
    "freelance_bookkeeper": "Freelance bookkeeper",
    "controller": "Controller / finance lead",
    "other": "Other",
}
CONTACT_HOURLY_LIMIT = 5
CONTACT_RESPONSE_TIMES = {
    "support": "an engineer will review and follow up within 12 business hours",
    "sales": "our partnership team will send pricing or a processing quote within 1 business day",
}


def _render_contact_confirmation(name: str, desk_label: str, desk: str, ref: str) -> str:
    return (
        '<table role="presentation" width="100%" style="font-family:Arial,sans-serif;background:#f8fafc">'
        '<tr><td style="padding:24px">'
        '<h2 style="margin:0 0 12px;font-size:18px;color:#0b132b">We got your message</h2>'
        f'<p style="margin:0 0 12px;font-size:14px;line-height:1.5;color:#0f172a">Hi {escape(name)}, thanks for contacting '
        f'the {escape(EMAIL_FROM_NAME)} {escape(desk_label)} desk. Your message has been received and '
        f'{escape(CONTACT_RESPONSE_TIMES[desk])}.</p>'
        f'<p style="margin:0 0 12px;font-size:13px;color:#64748b">Reference: {escape(ref)}</p>'
        f'<p style="margin-top:16px;font-size:12px;color:#94a3b8">Sent by {escape(EMAIL_FROM_NAME)}. '
        'We never ask for your password or card details by email.</p>'
        '</td></tr></table>'
    )


def _render_contact_message(desk_label: str, name: str, email: str, role: str, firm: str, plan: str, message: str) -> str:
    rows = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#64748b;font-size:13px">{k}</td>'
        f'<td style="padding:4px 0;font-size:13px;color:#0f172a">{v}</td></tr>'
        for k, v in [("Name", escape(name)), ("Account email", escape(email)), ("Role", escape(role)),
                     ("Firm", escape(firm or "-")), ("Plan", escape(plan))]
    )
    body = escape(message).replace("\n", "<br>")
    return (
        '<table role="presentation" width="100%" style="font-family:Arial,sans-serif;background:#f8fafc">'
        '<tr><td style="padding:24px">'
        f'<h2 style="margin:0 0 4px;font-size:18px;color:#0b132b">New {escape(desk_label)} message</h2>'
        '<p style="margin:0 0 16px;font-size:13px;color:#64748b">Submitted through the in-app contact form.</p>'
        f'<table role="presentation">{rows}</table>'
        '<div style="margin-top:16px;padding:16px;background:#ffffff;border:1px solid #e2e8f0;'
        f'border-radius:8px;font-size:14px;line-height:1.5;color:#0f172a">{body}</div>'
        f'<p style="margin-top:16px;font-size:12px;color:#94a3b8">Sent by {escape(EMAIL_FROM_NAME)}. '
        'Reply to the account email above to respond.</p>'
        '</td></tr></table>'
    )

@app.post("/api/contact")
async def submit_contact(body: ContactIn, user: dict = Depends(get_current_user)):
    since = (now() - timedelta(hours=1)).isoformat()
    recent = await db.contact_messages.count_documents(
        {"user_id": user["user_id"], "created_at": {"$gte": since}, "status": {"$ne": "failed"}})
    if recent >= CONTACT_HOURLY_LIMIT:
        raise HTTPException(status_code=429, detail="You've sent several messages recently. Please try again in an hour.")
    desk_label, env_key = CONTACT_DESKS[body.desk]
    record = {
        "id": new_id("msg"), "user_id": user["user_id"], "email": user["email"], "desk": body.desk,
        "name": body.name, "role": body.role, "message": body.message,
        "status": "pending", "created_at": now().isoformat(),
    }
    await db.contact_messages.insert_one(record)
    html = _render_contact_message(desk_label, record["name"], user["email"], CONTACT_ROLES[body.role],
                                   user.get("firm_name", ""), user.get("plan", "free"), record["message"])
    try:
        email_id = await send_email(to=os.environ[env_key],
                                    subject=f"[{EMAIL_FROM_NAME}] {desk_label} message from {body.name}", html=html)
    except HTTPException:
        await db.contact_messages.update_one({"id": record["id"]}, {"$set": {"status": "failed"}})
        raise
    await db.contact_messages.update_one({"id": record["id"]}, {"$set": {"status": "sent", "email_id": email_id}})
    confirmation = "sent"
    try:
        await send_email(
            to=user["email"], subject=f"We got your message - {EMAIL_FROM_NAME}",
            html=_render_contact_confirmation(record["name"], desk_label, body.desk, record["id"]),
        )
    except HTTPException as e:
        confirmation = "failed"
        logger.warning("Confirmation email failed for %s: %s", record["id"], e.detail)
    await db.contact_messages.update_one({"id": record["id"]}, {"$set": {"confirmation_status": confirmation}})
    return {"ok": True, "id": record["id"], "desk": body.desk, "confirmation_sent": confirmation == "sent"}



# ---------- Startup: indexes + optional demo account ----------
DEMO_CLIENTS = [
    {"name": "The Burger Shack", "industry": "Restaurant", "platforms": ["toast", "doordash", "ubereats"]},
    {"name": "Downtown Boutique", "industry": "Retail / E-commerce", "platforms": ["shopify", "stripe"]},
]


async def seed_demo_user():
    email, password = os.environ["DEMO_EMAIL"].lower(), os.environ["DEMO_PASSWORD"]
    existing = await db.users.find_one({"email": email}, {"_id": 0})
    if existing is None:
        user_id = new_id("user")
        await db.users.insert_one({
            "user_id": user_id, "email": email, "name": "Demo Bookkeeper", "firm_name": "Demo Bookkeeping Co.",
            "auth_provider": "password", "password_hash": hash_password(password),
            "plan": "free", "subscription_status": "trial", "pages_used": 0, "created_at": now(),
        })
        for c in DEMO_CLIENTS:
            await db.clients.insert_one({
                "id": new_id("cli"), "owner_id": user_id, "contact_email": "", "notes": "",
                **c, "created_at": now().isoformat(),
            })
    elif not existing.get("password_hash") or not verify_password(password, existing["password_hash"]):
        await db.users.update_one({"email": email}, {"$set": {"password_hash": hash_password(password)}})


_initialized = False


async def ensure_initialized():
    """Runs index creation and demo seeding once per process / warm Lambda container."""
    global _initialized
    if _initialized:
        return
    await db.users.create_index("email", unique=True)
    await db.users.create_index("user_id", unique=True)
    await db.login_attempts.create_index("identifier")
    await db.password_reset_tokens.create_index("expires_at", expireAfterSeconds=0)
    await db.clients.create_index([("owner_id", 1), ("created_at", -1)])
    await db.statements.create_index([("owner_id", 1), ("created_at", -1)])
    await db.payouts.create_index([("owner_id", 1), ("created_at", -1)])
    await db.payment_transactions.create_index("session_id", unique=True)
    await db.contact_messages.create_index([("user_id", 1), ("created_at", -1)])
    await db.engine_checks.create_index([("user_id", 1), ("checked_at", -1)])
    await db.rate_limits.create_index("created_at", expireAfterSeconds=3600)
    async for p in db.payouts.find({"net_variance": {"$exists": False}, "ledger.lines.0": {"$exists": True}},
                                   {"_id": 0, "id": 1, "file_net_total": 1, "ledger": 1}):
        await db.payouts.update_one({"id": p["id"]}, {"$set": {"net_variance": net_variance(p.get("file_net_total"), p["ledger"])}})
    if os.environ.get("DEMO_EMAIL") and os.environ.get("DEMO_PASSWORD"):
        await seed_demo_user()
    _initialized = True


@app.middleware("http")
async def init_once(request: Request, call_next):
    await ensure_initialized()
    return await call_next(request)


@app.middleware("http")
async def csrf_protect(request: Request, call_next):
    unsafe = request.method in ("POST", "PUT", "PATCH", "DELETE")
    has_session = any(request.cookies.get(n) for n in (*CSRF_COOKIES, "access_token"))
    if unsafe and has_session and not csrf_exempt(request.url.path) and not csrf_valid(request):
        return JSONResponse({"detail": "Security check failed. Refresh the page and try again."}, status_code=403)
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With", "Stripe-Signature", "X-CSRF-Token"],
    expose_headers=["Content-Disposition"],
    max_age=600,
)

# AWS Lambda entry point (configure handler as "lambda_function.lambda_handler").
lambda_handler = Mangum(app, lifespan="off")
