import json
import time
from typing import Any, Dict, Optional
from pydantic import ValidationError
from app.config import DB_PATH
from app.database import (
    get_document_detail,
    log_audit_run,
    save_review_and_update_document,
)
from app.llm_service import call_llm_review
from app.schemas import (
    ConfidenceEnum,
    IssueSeverityEnum,
    KeyClauses,
    LLMReviewResult,
    ReviewIssue,
    RiskLevelEnum,
)


def _safe_fallback_review(reason: str) -> LLMReviewResult:
    return LLMReviewResult(
        summary="Требуется ручная проверка: автоматическая рецензия не прошла контроль качества. Система не додумывает недостающие условия.",
        risk_level=RiskLevelEnum.unknown,
        completeness_score=0,
        key_clauses=KeyClauses(),
        issues=[
            ReviewIssue(
                severity=IssueSeverityEnum.critical,
                category="Контроль качества",
                title="Требуется ручная проверка документа",
                description=reason,
                quote_or_hint="Безопасный фолбэк системы контроля качества",
            )
        ],
        missing_sections=["Требуется ручной аудит документа специалистом"],
        recommendations=["Передать документ юристу или аналитику для ручной проверки"],
        confidence=ConfidenceEnum.low,
        needs_review=True,
        review_reason=reason,
    )


def run_ai_review(
    document_id: int,
    simulate_invalid_json: bool = False,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    started = time.perf_counter()
    detail = get_document_detail(document_id, db_path=db_path)
    if not detail:
        raise ValueError(f"Документ с id={document_id} не найден")

    doc = detail["document"]
    raw_llm_output: Optional[str] = None
    model_used = "unknown"
    audit_status = "SUCCESS"
    doc_status = "REVIEWED"
    error_text: Optional[str] = None

    try:
        raw_llm_output, model_used = call_llm_review(
            title=doc["title"],
            doc_type=doc["doc_type"],
            raw_text=doc["raw_text"],
            simulate_invalid_json=simulate_invalid_json,
        )
        # 1. Парсинг строгого JSON
        parsed = json.loads(raw_llm_output)
        # 2. Строгая валидация структуры по Pydantic-схеме
        review = LLMReviewResult.model_validate(parsed)

        # 3. Бизнес-правила принудительной ручной проверки
        reasons = []
        if review.confidence == ConfidenceEnum.low:
            reasons.append("Низкая уверенность языковой модели (confidence=low)")
        if review.needs_review and review.review_reason:
            reasons.append(review.review_reason)
        elif review.needs_review:
            reasons.append("Модель запросила ручную проверку (needs_review=true)")
        if len(doc["raw_text"].strip()) < 100 and not reasons:
            reasons.append("Текст документа короче 100 символов — недостаточно контекста")

        if reasons:
            review.needs_review = True
            review.review_reason = " | ".join(dict.fromkeys(reasons))
            audit_status = "NEEDS_REVIEW"
            doc_status = "NEEDS_REVIEW"

    except (json.JSONDecodeError, ValidationError) as exc:
        error_text = f"{type(exc).__name__}: {str(exc)[:320]}"
        reason = "Невалидный JSON или нарушение схемы ответа ИИ — включён безопасный режим ручной проверки"
        review = _safe_fallback_review(reason)
        audit_status = "VALIDATION_ERROR"
        doc_status = "NEEDS_REVIEW"
    except Exception as exc:
        error_text = f"{type(exc).__name__}: {str(exc)[:320]}"
        reason = "Технический сбой при обращении к LLM — документ передан на ручную проверку"
        review = _safe_fallback_review(reason)
        audit_status = "LLM_ERROR"
        doc_status = "NEEDS_REVIEW"

    duration_ms = int((time.perf_counter() - started) * 1000)
    result_dict = review.model_dump(mode="json")

    review_id = save_review_and_update_document(
        document_id=document_id,
        result_dict=result_dict,
        raw_llm_output=raw_llm_output,
        model_used=model_used,
        doc_status=doc_status,
        db_path=db_path,
    )

    audit_id = log_audit_run(
        action="ai_review",
        status=audit_status,
        input_data={
            "document_id": document_id,
            "title": doc["title"],
            "doc_type": doc["doc_type"],
            "simulate_invalid_json": simulate_invalid_json,
            "text_length": len(doc["raw_text"]),
        },
        output_data=result_dict,
        error=error_text,
        duration_ms=duration_ms,
        document_id=document_id,
        db_path=db_path,
    )

    return {
        "review_id": review_id,
        "audit_id": audit_id,
        "document_id": document_id,
        "status": audit_status,
        "model_used": model_used,
        "duration_ms": duration_ms,
        "result": result_dict,
    }
