import csv
import io
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import DB_PATH
from app.database import (
    create_document,
    get_document_detail,
    get_stats,
    init_db,
    list_audit_runs,
    list_documents,
    log_audit_run,
    mark_document_reviewed_manually,
)
from app.reviewer import run_ai_review
from app.schemas import DocumentCreateRequest, ReviewTriggerRequest


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(DB_PATH)
    yield


app = FastAPI(
    title="ИИ-рецензент документов и технических заданий",
    description=(
        "Выпускной проект: веб-панель -> FastAPI -> SQLite (3 доменные таблицы + audit_runs) "
        "-> LLM строгий JSON (t=0.2) -> контроль качества и ручная проверка (needs_review=true)."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
TESTS_FILE = Path(__file__).resolve().parent.parent / "tests_data" / "specs.jsonl"

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_web_panel():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ТОЧКА 1 — «Создать / запустить»: принимает входные данные и создаёт сущность в базе
@app.post("/api/documents")
def api_create_document(payload: DocumentCreateRequest):
    started = time.perf_counter()
    doc = create_document(
        title=payload.title.strip(),
        doc_type=payload.doc_type.value,
        source=payload.source.strip() or "web_panel",
        raw_text=payload.raw_text.strip(),
        db_path=DB_PATH,
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    log_audit_run(
        action="create_document",
        status="SUCCESS",
        input_data={"title": doc["title"], "doc_type": doc["doc_type"], "source": doc["source"]},
        output_data={"document_id": doc["id"]},
        duration_ms=duration_ms,
        document_id=doc["id"],
        db_path=DB_PATH,
    )
    return doc


# ТОЧКА 2 — «Витрина»: отдаёт список сущностей для таблицы веб-панели
@app.get("/api/documents")
def api_list_documents(
    needs_review: Optional[bool] = Query(default=None),
    risk_level: Optional[str] = Query(default=None),
    doc_type: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
):
    return list_documents(
        needs_review=needs_review,
        risk_level=risk_level,
        doc_type=doc_type,
        search=search,
        limit=limit,
        db_path=DB_PATH,
    )


@app.get("/api/documents/{document_id}")
def api_get_document(document_id: int):
    detail = get_document_detail(document_id, db_path=DB_PATH)
    if not detail:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return detail


# ТОЧКА 3 — «ИИ-обработка»: вызывает LLM, валидирует строгий JSON, проверяет needs_review и пишет аудит
@app.post("/api/documents/{document_id}/review")
def api_review_document(document_id: int, payload: Optional[ReviewTriggerRequest] = None):
    simulate = payload.simulate_invalid_json if payload else False
    try:
        return run_ai_review(document_id=document_id, simulate_invalid_json=simulate, db_path=DB_PATH)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class ManualResolveRequest(BaseModel):
    comment: str = ""


@app.post("/api/documents/{document_id}/resolve-review")
def api_resolve_manual_review(document_id: int, payload: ManualResolveRequest):
    started = time.perf_counter()
    updated = mark_document_reviewed_manually(document_id, comment=payload.comment.strip(), db_path=DB_PATH)
    if not updated:
        raise HTTPException(status_code=404, detail="Документ не найден")
    duration_ms = int((time.perf_counter() - started) * 1000)
    log_audit_run(
        action="manual_review_resolved",
        status="SUCCESS",
        input_data={"document_id": document_id, "comment": payload.comment.strip()},
        output_data={"status": updated["status"], "needs_review": False},
        duration_ms=duration_ms,
        document_id=document_id,
        db_path=DB_PATH,
    )
    return updated


@app.get("/api/audit")
def api_list_audit(
    status: Optional[str] = Query(default=None),
    action: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
):
    return list_audit_runs(status=status, action=action, limit=limit, db_path=DB_PATH)


@app.get("/api/stats")
def api_stats():
    return get_stats(db_path=DB_PATH)


@app.get("/api/export/json")
def api_export_json():
    started = time.perf_counter()
    docs = list_documents(limit=500, db_path=DB_PATH)
    detailed = [get_document_detail(d["id"], db_path=DB_PATH) for d in docs]
    duration_ms = int((time.perf_counter() - started) * 1000)
    log_audit_run(
        action="export_json",
        status="SUCCESS",
        input_data={"format": "json"},
        output_data={"exported_records": len(detailed)},
        duration_ms=duration_ms,
        db_path=DB_PATH,
    )
    return JSONResponse(
        content={"exported_count": len(detailed), "items": detailed},
        headers={"Content-Disposition": 'attachment; filename="doc_reviews_export.json"'},
    )


@app.get("/api/export/csv")
def api_export_csv():
    started = time.perf_counter()
    docs = list_documents(limit=500, db_path=DB_PATH)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "id", "title", "doc_type", "source", "status",
        "risk_level", "completeness_score", "needs_review",
        "review_reason", "issues_count", "created_at",
    ])
    for d in docs:
        writer.writerow([
            d["id"], d["title"], d["doc_type"], d["source"], d["status"],
            d["risk_level"], d["completeness_score"] if d["completeness_score"] is not None else "",
            "Да" if d["needs_review"] else "Нет",
            d["review_reason"] or "", d.get("issues_count", 0), d["created_at"],
        ])
    duration_ms = int((time.perf_counter() - started) * 1000)
    log_audit_run(
        action="export_csv",
        status="SUCCESS",
        input_data={"format": "csv"},
        output_data={"exported_records": len(docs)},
        duration_ms=duration_ms,
        db_path=DB_PATH,
    )
    csv_bytes = ("﻿" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="doc_reviews_export.csv"'},
    )


@app.post("/api/tests/run-sample")
def api_run_sample_tests():
    """Загружает и прогоняет 10 тестовых документов из tests_data/specs.jsonl."""
    if not TESTS_FILE.exists():
        raise HTTPException(status_code=404, detail="Файл tests_data/specs.jsonl не найден")

    results = []
    for line in TESTS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        item = json.loads(line)
        doc = create_document(
            title=item["title"],
            doc_type=item.get("doc_type", "tech_spec"),
            source=item.get("source", "tests_data"),
            raw_text=item["raw_text"],
            db_path=DB_PATH,
        )
        log_audit_run(
            action="create_document",
            status="SUCCESS",
            input_data={"title": doc["title"], "source": doc["source"]},
            output_data={"document_id": doc["id"]},
            document_id=doc["id"],
            db_path=DB_PATH,
        )
        rev = run_ai_review(
            document_id=doc["id"],
            simulate_invalid_json=bool(item.get("simulate_invalid_json", False)),
            db_path=DB_PATH,
        )
        results.append({
            "document_id": doc["id"],
            "title": doc["title"],
            "status": rev["status"],
            "risk_level": rev["result"]["risk_level"],
            "needs_review": rev["result"]["needs_review"],
        })

    return {"processed": len(results), "results": results, "stats": get_stats(DB_PATH)}
