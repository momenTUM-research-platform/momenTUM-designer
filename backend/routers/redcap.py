import os
import json
import re
import html as html_lib
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Form, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from motor.motor_asyncio import AsyncIOMotorDatabase
import httpx

from models.study import StudyCreate as StudyModel   # no _id/timestamp
from db import get_db
import logging

import re
import html as html_lib


TAG_RE = re.compile(r"<[^>]+>")
YES = {"yes","y","true","t","1"}
NO  = {"no","n","false","f","0"}

def _strip_html_collapse(s: str) -> str:
    s = html_lib.unescape(TAG_RE.sub("", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s

def _scalarize(val) -> str:
    # list/tuple/set -> first non-null
    if isinstance(val, (list, tuple, set)):
        val = next((x for x in val if x is not None), "")
    elif isinstance(val, dict):
        val = val.get("label") or val.get("value") or json.dumps(val, separators=(",", ":"))
    return "" if val is None else str(val)

def _to_code(clean: str) -> str:
    """
    Convert a cleaned label into a REDCap-friendly code:
    - yes/no -> 1/0 (REDCap yesno)
    - leading integer (e.g., '4 — Normal Mood') -> '4'
    - otherwise, return the cleaned text (works for text fields)
    """
    if not clean:
        return ""
    low = clean.lower()
    if low in YES: return "1"
    if low in NO:  return "0"
    # strong: only keep the leading integer if present
    m = re.match(r"\s*(\d+)", clean)
    if m:
        return m.group(1)
    return clean

async def _map_label_to_code(
    db: AsyncIOMotorDatabase,
    study_id: str,
    module_id: str,
    question_id: str,
    label_text: str,
) -> Optional[str]:
    """
    Convert a UI label into the coded value REDCap expects for that question.

    Supports:
      - Yes/No -> 1 / 0 (REDCap yesno)
      - Options that start with a number (e.g., "4 — Severe Anxiety") -> that number
      - Plain string options (e.g., "Very good") -> 1-based index (1,2,3,...)
      - Object-shaped options -> use code/value if present, else 1-based index
    Returns None if we can't confidently map (caller will fall back).
    """
    # quick yes/no
    low = (label_text or "").strip().lower()
    if low in {"yes", "y", "true", "t", "1"}:
        return "1"
    if low in {"no", "n", "false", "f", "0"}:
        return "0"

    # normalize label (strip HTML, collapse spaces, lowercase)
    wanted = _strip_html_collapse(label_text).lower()

    # pull the study schema
    study_doc = await db["studies"].find_one(
        {"properties.study_id": study_id},
        {"modules": 1}
    )
    if not study_doc:
        return None

    modules = study_doc.get("modules", []) or []
    # prefer the given module_id, but fall back to searching all modules
    candidate_modules = [m for m in modules if str(m.get("id")) == str(module_id)] or modules

    label_keys = ("label", "text", "name", "title", "display")
    code_keys  = ("code", "value", "val", "id", "key")

    for mod in candidate_modules:
        params = mod.get("params", {}) or {}
        sections = params.get("sections") or []
        for sec in sections:
            for q in (sec.get("questions") or []):
                if str(q.get("id")) != str(question_id):
                    continue

                options = q.get("options") or q.get("choices") or q.get("answers") or []

                # (A) object-shaped options
                any_object = False
                for idx, opt in enumerate(options, start=1):
                    if isinstance(opt, dict):
                        any_object = True
                        # compare normalized labels
                        disp = None
                        for lk in label_keys:
                            if lk in opt:
                                disp = _strip_html_collapse(str(opt[lk]))
                                break
                        if disp is None or disp.lower() != wanted:
                            continue
                        # return explicit code if present
                        for ck in code_keys:
                            if ck in opt and opt[ck] is not None:
                                return str(opt[ck])
                        # else 1-based index
                        return str(idx)

                # (B) string options (your case)
                if not any_object:
                    for idx, s in enumerate(options, start=1):
                        if not isinstance(s, str):
                            continue
                        s_clean = _strip_html_collapse(s)
                        if s_clean.lower() != wanted:
                            continue
                        # begins with a number? use it
                        m = re.match(r"^\s*(-?\d+)", s_clean)
                        if m:
                            return m.group(1)
                        # otherwise use 1-based index
                        return str(idx)

                # if we got here for this question but didn't match, stop looking
                return None

    return None

def _normalize_datetime_like(clean: str, qtype: Optional[str], subtype: Optional[str]) -> str:
    """
    Keep datetime answers intact. If we can, extract a clean YYYY-MM-DD or HH:MM(:SS).
    We do NOT strip to leading numbers here.
    """
    if not clean:
        return ""
    if qtype == "datetime":
        st = (subtype or "").lower()
        if st == "date":
            m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", clean)
            return m.group(1) if m else clean
        if st == "time":
            # matches 20:52 or 20:52:37, optionally preceded by 'T'
            m = re.search(r"(?:T)?(\d{2}:\d{2}(?::\d{2})?)", clean)
            return m.group(1) if m else clean
    return clean

async def _get_question_info(
    db: AsyncIOMotorDatabase,
    study_id: str,
    module_id: str,
    question_id: str,
) -> Dict[str, Optional[str]]:
    """
    Return {'type': ..., 'subtype': ..., 'radio': bool} for a question from the study schema.
    If not found, returns empty dict.
    """
    study_doc = await db["studies"].find_one(
        {"properties.study_id": study_id},
        {"modules": 1}
    )
    if not study_doc:
        return {}

    modules = (study_doc.get("modules") or [])
    candidate_modules = [m for m in modules if str(m.get("id")) == str(module_id)] or modules

    for mod in candidate_modules:
        params = mod.get("params") or {}
        for sec in (params.get("sections") or []):
            for q in (sec.get("questions") or []):
                if str(q.get("id")) == str(question_id):
                    return {
                        "type":    (q.get("type") or "").lower() or None,
                        "subtype": (q.get("subtype") or "").lower() or None,
                        "radio":   bool(q.get("radio")),
                    }
    return {}

# --- Config ------------------------------------------------------------------

REDCAP_VERIFY = os.getenv("REDCAP_VERIFY", "true").lower() != "false"
REDCAP_STRIP_HTML = os.getenv("REDCAP_STRIP_HTML", "true").lower() != "false"

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/redcap", tags=["redcap"])

REDCAP_API_URL = os.getenv(
    "REDCAP_API_URL",
    "https://tuspl22-redcap.srv.mwn.de/redcap/api/"
)
REDCAP_SUPER_TOKEN = os.getenv("REDCAP_SUPER_API_TOKEN")
if not REDCAP_SUPER_TOKEN:
    raise RuntimeError("Missing REDCAP_SUPER_API_TOKEN in environment")

TAG_RE = re.compile(r"<[^>]+>")

# --- Models ------------------------------------------------------------------

class LogEntry(BaseModel):
    data_type:       str
    user_id:         str
    study_id:        str
    module_index:    int
    platform:        str
    page:            str
    event:           str
    timestamp:       str
    timestamp_in_ms: int

class ResponseEntry(BaseModel):
    data_type:            str
    user_id:              str
    study_id:             str
    module_index:         int
    platform:             str
    module_id:            str
    module_name:          str
    responses:            Optional[str]
    entries:              Optional[List[int]]
    response_time:        str
    response_time_in_ms:  int
    alert_time:           str

class Key(BaseModel):
    study_id: str
    api_key:  str

# --- Helpers -----------------------------------------------------------------

async def _get_redcap_api_url(
    db: AsyncIOMotorDatabase,
    study_id: str
) -> str:
    """
    Look for a study-specific REDCap URL in Mongo; return it if found,
    otherwise fall back to the global REDCAP_API_URL.
    """
    doc = await db["studies"].find_one(
        {"properties.study_id": study_id},
        {"properties.redcap_server_api_url": 1}
    )
    if doc:
        props = doc.get("properties", {}) or {}
        url = props.get("redcap_server_api_url")
        if url:
            return url
    return REDCAP_API_URL


def _to_single_value(val: Any) -> str:
    """
    Coerce any UI answer into a single scalar string for REDCap text fields.
    - If it's a list/tuple/set -> keep the FIRST non-None element.
    - If it's a dict -> prefer 'label', else 'value', else compact JSON.
    - Otherwise -> str(value).
    """
    if isinstance(val, (list, tuple, set)):
        for x in val:
            val = x
            break
        else:
            val = ""
    elif isinstance(val, dict):
        val = val.get("label") or val.get("value") or json.dumps(val, separators=(",", ":"))

    s = "" if val is None else str(val)

    # Unescape entities first
    s = html_lib.unescape(s)

    # Optionally strip HTML tags (safe when there is no HTML)
    if REDCAP_STRIP_HTML and ("<" in s and ">" in s):
        s = TAG_RE.sub("", s)

    # Normalize whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


# --- REDCap submission --------------------------------------------------------

async def _submit_to_redcap(
    db:  AsyncIOMotorDatabase,
    rsp: ResponseEntry
) -> None:
    # look up API key
    key_doc = await db["keys"].find_one({"study_id": rsp.study_id})
    if not key_doc:
        return

    api_key = key_doc["api_key"]

    # optional HTML stripping (default = on). Set REDCAP_STRIP_HTML=false to keep HTML.
    strip_html = os.getenv("REDCAP_STRIP_HTML", "true").lower() != "false"
    TAG_RE = re.compile(r"<[^>]+>")

    def to_scalar(val: Any) -> str:
        if isinstance(val, (list, tuple, set)):
            val = next((x for x in val if x is not None), "")
        elif isinstance(val, dict):
            val = val.get("label") or val.get("value") or json.dumps(val, separators=(",", ":"))
        s = "" if val is None else str(val)
        if strip_html:
            s = html_lib.unescape(TAG_RE.sub("", s))
            s = re.sub(r"\s+", " ", s).strip()
        return s

    # Build the REDCap record. IMPORTANT: do NOT send 'record_id' here.
    record: Dict[str, Any] = {
        # Your project’s primary key is a real field named 'field_record_id'
        "field_record_id": rsp.user_id,

        "redcap_repeat_instrument": f"module_{rsp.module_id}",
        "redcap_repeat_instance": "new",
        f"field_response_time_in_ms_{rsp.module_index}": rsp.response_time_in_ms,
        f"field_response_time_{rsp.module_index}":      rsp.response_time,
    }

    # Map each answered question to field_<qid>
    if rsp.responses:
        try:
            resp_obj = json.loads(rsp.responses) or {}
        except Exception:
            resp_obj = {}

        for qid, raw_val in resp_obj.items():
            clean = _strip_html_collapse(_scalarize(raw_val))
            qinfo = await _get_question_info(db, rsp.study_id, rsp.module_id, qid)
            qtype = (qinfo.get("type") or "").lower()
            subtype = (qinfo.get("subtype") or "").lower()
            is_radio = bool(qinfo.get("radio"))

            mapped: Optional[str] = None

            if qtype == "yesno":
                # explicit yes/no -> 1/0
                low = clean.lower()
                if low in YES: mapped = "1"
                elif low in NO: mapped = "0"
                else: mapped = clean  # fallback as text
            elif qtype == "multi" or is_radio:
                # radio/dropdown: map label to coded value (index or explicit code)
                mapped = await _map_label_to_code(db, rsp.study_id, rsp.module_id, qid, clean)
                if mapped is None:
                    # last resort: keep the cleaned text (but DO NOT strip to leading number)
                    mapped = clean
            else:
                # free text / numeric / datetime: keep as text and normalize date/time if applicable
                mapped = _normalize_datetime_like(clean, qtype, subtype)

            record[f"field_{qid}"] = mapped

    # Optional module-level entries (if you use it)
    if rsp.entries is not None:
        text = _strip_html_collapse(_scalarize(rsp.entries))
        record[f"field_{rsp.module_id}"] = _to_code(text)

    # Backup to Mongo
    backup_doc = dict(record)
    backup_doc["raw"] = rsp.json()
    await db["responses_backup"].insert_one(backup_doc)

    # Post to REDCap
    payload = {
        "token":   api_key,
        "content": "record",
        "format":  "json",
        "type":    "flat",
        "data":    json.dumps([record]),
    }
    url = await _get_redcap_api_url(db, rsp.study_id)

    try:
        async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
            r = await client.post(url, data=payload, timeout=15.0)
            r.raise_for_status()
            # DEBUG: fetch back the freshly written record to verify the value actually landed
            try:
                check_payload = {
                    "token":   api_key,
                    "content": "record",
                    "format":  "json",
                    "type":    "flat",
                    "records": [rsp.user_id],
                }
                vr = await client.post(url, data=check_payload, timeout=15.0)
                vr.raise_for_status()
                logger.info("REDCap echoed record for %s: %s", rsp.user_id, vr.text[:600])
            except Exception:
                logger.warning("REDCap verify read-back failed for %s", rsp.user_id, exc_info=True)
            body = (r.text or "").strip()
            if body.upper().startswith("ERROR"):
                logger.error(
                    "REDCap logical error for study %s, module %s: %s",
                    rsp.study_id, rsp.module_id, body
                )
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, body)
            else:
                logger.info("REDCap import OK: %s", body)
    except httpx.HTTPStatusError as e:
        logger.error(
            "REDCap API error %s for study %s, module %s: %s",
            e.response.status_code,
            rsp.study_id,
            rsp.module_id,
            e.response.text.strip()
        )
        raise
    except Exception:
        logger.exception(
            "Unexpected error when submitting to REDCap for study %s, module %s",
            rsp.study_id,
            rsp.module_id
        )
        raise

# --- Project/metadata/user provisioning --------------------------------------

async def _import_metadata(
    db:      AsyncIOMotorDatabase,
    study:   StudyModel,
    api_key: str
) -> None:
    meta: List[Dict[str, Any]] = []

    for idx, module in enumerate(study.modules):
        form = f"module_{module.id}"
        if idx == 0:
            meta.append({
                "field_name":     "field_record_id",
                "form_name":      form,
                "section_header": "",
                "field_type":     "text",
                "field_label":    "Record ID",
                **{k: "" for k in [
                    "select_choices_or_calculations","field_note",
                    "text_validation_type_or_show_slider_number",
                    "text_validation_min","text_validation_max",
                    "identifier","branching_logic","required_field",
                    "custom_alignment","question_number",
                    "matrix_group_name","matrix_ranking",
                    "field_annotation"
                ]}
            })

        for suffix, label in [
            (f"response_time_in_ms_{idx}", "Response Time (ms)"),
            (f"response_time_{idx}",       "Response Time"),
        ]:
            meta.append({
                "field_name":     f"field_{suffix}",
                "form_name":      form,
                "section_header": "",
                "field_type":     "text",
                "field_label":    label,
                **{k: "" for k in [
                    "select_choices_or_calculations","field_note",
                    "text_validation_type_or_show_slider_number",
                    "text_validation_min","text_validation_max",
                    "identifier","branching_logic","required_field",
                    "custom_alignment","question_number",
                    "matrix_group_name","matrix_ranking",
                    "field_annotation"
                ]}
            })

        params = module.params
        if hasattr(params, "sections"):
            for section in params.sections:
                for q in section.questions:
                    meta.append({
                        "field_name":     f"field_{q.id}",
                        "form_name":      form,
                        "section_header": "",
                        "field_type":     "text",
                        "field_label":    q.text,
                        **{k: "" for k in [
                            "select_choices_or_calculations","field_note",
                            "text_validation_type_or_show_slider_number",
                            "text_validation_min","text_validation_max",
                            "identifier","branching_logic","required_field",
                            "custom_alignment","question_number",
                            "matrix_group_name","matrix_ranking",
                            "field_annotation"
                        ]}
                    })
        else:
            meta.append({
                "field_name":     f"field_{params.id}",
                "form_name":      form,
                "section_header": "",
                "field_type":     "text",
                "field_label":    "PVT results",
                **{k: "" for k in [
                    "select_choices_or_calculations","field_note",
                    "text_validation_type_or_show_slider_number",
                    "text_validation_min","text_validation_max",
                    "identifier","branching_logic","required_field",
                    "custom_alignment","question_number",
                    "matrix_group_name","matrix_ranking",
                    "field_annotation"
                ]}
            })

    url = await _get_redcap_api_url(db, study.properties.study_id)
    payload = {
        "token":   api_key,
        "content": "metadata",
        "format":  "json",
        "type":    "flat",
        "data":    json.dumps(meta),
    }
    async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
        r = await client.post(url, data=payload, timeout=30.0)
        r.raise_for_status()


async def _enable_repeating_instruments(
    db:      AsyncIOMotorDatabase,
    study:   StudyModel,
    api_key: str
) -> None:
    repeating = [
        {"form_name": f"module_{m.id}", "custom_form_label": ""}
        for m in study.modules
    ]

    url = await _get_redcap_api_url(db, study.properties.study_id)
    payload = {
        "token":   api_key,
        "content": "repeatingFormsEvents",
        "format":  "json",
        "type":    "flat",
        "data":    json.dumps(repeating),
    }
    async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
        r = await client.post(url, data=payload, timeout=30.0)
        r.raise_for_status()


async def _import_user(
    db:       AsyncIOMotorDatabase,
    username: str,
    api_key:  str
) -> None:
    user_payload = [{
        "username":                     username,
        "expiration":                   "",
        "data_access_group":            "",
        "data_access_group_id":         "",
        "design":                       1,
        "user_rights":                  1,
        **{f: 1 for f in [
            "data_access_groups","reports","stats_and_charts",
            "manage_survey_participants","calendar","data_import_tool",
            "data_comparison_tool","logging","file_repository",
            "data_quality_create","data_quality_execute",
            "api_export","api_import","record_create",
            "record_rename","record_delete",
            "lock_records_all_forms","lock_records",
            "lock_records_customization"
        ]},
        "mobile_app":                   0,
        "mobile_app_download_data":     0,
        "forms":                        {},
        "forms_export":                 {},
    }]

    # NOTE: if your REDCap URL is per-study, you may want to pass a study_id
    # here instead of 'username'. Kept as-is to match your previous behavior.
    url = await _get_redcap_api_url(db, username)
    payload = {
        "token":   api_key,
        "content": "user",
        "format":  "json",
        "type":    "flat",
        "data":    json.dumps(user_payload),
    }
    async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
        r = await client.post(url, data=payload, timeout=30.0)
        r.raise_for_status()

# --- Routes ------------------------------------------------------------------

@router.post(
    "/log",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Ingest a raw log event"
)
async def save_log(
    log: LogEntry                      = Depends(),
    db:  AsyncIOMotorDatabase          = Depends(get_db),
):
    await db["logs"].insert_one(log.dict())


@router.post(
    "/response",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Back up one response and queue REDCap push"
)
async def save_response(
    background: BackgroundTasks,
    data_type:            str  = Form(...),
    user_id:              str  = Form(...),
    study_id:             str  = Form(...),
    module_index:         int  = Form(...),
    platform:             str  = Form(...),
    module_id:            str  = Form(...),
    module_name:          str  = Form(...),
    responses:            Optional[str] = Form(None),
    entries:              Optional[str] = Form(None),
    response_time:        str  = Form(...),
    response_time_in_ms:  int  = Form(...),
    alert_time:           str  = Form(...),
    db:                   AsyncIOMotorDatabase = Depends(get_db),
):
    rsp = ResponseEntry(
        data_type            = data_type,
        user_id              = user_id,
        study_id             = study_id,
        module_index         = module_index,
        platform             = platform,
        module_id            = module_id,
        module_name          = module_name,
        responses            = responses,
        entries              = json.loads(entries) if entries else None,
        response_time        = response_time,
        response_time_in_ms  = response_time_in_ms,
        alert_time           = alert_time,
    )
    await db["responses_backup"].insert_one(rsp.dict())
    background.add_task(_submit_to_redcap, db, rsp)
    return {"accepted": True}


@router.get("/response/{study_id}/{user_id}")
async def get_combined_response(
    study_id: str,
    user_id:  str,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    mongo_record = await db["responses_backup"].find_one({
        "study_id": study_id,
        "user_id":  user_id
    })
    if not mongo_record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Record not found")

    if "_id" in mongo_record:
        mongo_record["_id"] = str(mongo_record["_id"])

    key_doc = await db["keys"].find_one({"study_id": study_id})
    redcap_resp: Optional[Dict[str, Any]] = None
    if key_doc:
        url = await _get_redcap_api_url(db, study_id)
        payload = {
            "token":   key_doc["api_key"],
            "content": "record",
            "format":  "json",
            "type":    "flat",
        }
        try:
            async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
                r = await client.post(url, data=payload, timeout=15.0)
                r.raise_for_status()
                for rec in r.json():
                    if rec.get("field_record_id") == user_id:
                        redcap_resp = rec
                        break
        except Exception:
            redcap_resp = None

    return {
        "mongodb_response": mongo_record,
        "redcap_response":  redcap_resp,
    }


@router.post(
    "/project/{username}",
    status_code=status.HTTP_201_CREATED,
    summary="Create a new REDCap project for this study + user"
)
async def create_redcap_project(
    username: str,
    study:    StudyModel,
    db:       AsyncIOMotorDatabase = Depends(get_db),
):
    sid = study.properties.study_id

    # 0) if we already have a key for this study, don’t re–create
    existing = await db["keys"].find_one({"study_id": sid})
    if existing:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"message": f"REDCap project already exists for study '{sid}'"}
        )

    # 1) create the project on the REDCap server
    url = await _get_redcap_api_url(db, sid)
    payload = {
        "token":   REDCAP_SUPER_TOKEN,
        "content": "project",
        "format":  "json",
        "type":    "flat",
        "data":    json.dumps([{
            "project_title":                study.properties.study_name,
            "purpose":                      "2",
            "is_longitudinal":              "1",
            "surveys_enabled":              "1",
            "record_autonumbering_enabled": "0",
            "project_notes":                study.properties.instructions,
        }]),
    }
    async with httpx.AsyncClient(verify=REDCAP_VERIFY) as client:
        resp = await client.post(url, data=payload, timeout=30.0)
        try:
            resp.raise_for_status()
        except httpx.HTTPError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"REDCap project creation failed: {resp.text}"
            )

    api_key = resp.text.strip().strip('"')

    # 2) persist that API key privately
    await db["keys"].replace_one(
        {"study_id": sid},
        {"study_id": sid, "api_key": api_key},
        upsert=True
    )

    # 3) mirror all modules/forms/users into REDCap
    await _import_metadata(db, study, api_key)
    await _enable_repeating_instruments(db, study, api_key)
    await _import_user(db, username, api_key)

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={"message": f"REDCap project created for study '{sid}'"}
    )


@router.get("/keys/{study_id}", summary="(debug) get stored REDCap key")
async def debug_get_key(study_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    """
    Debug-only: retrieve the {study_id}→api_key doc from Mongo.
    """
    doc = await db["keys"].find_one({"study_id": study_id})
    if doc and "_id" in doc:
        doc["_id"] = str(doc["_id"])
    return {"key": doc}