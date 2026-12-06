from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field


class DocTypeEnum(str, Enum):
    contract = "contract"        # Договор (поставка, подряд, услуги, NDA)
    tech_spec = "tech_spec"      # Техническое задание (ТЗ)
    brief = "brief"              # Бриф / коммерческое предложение
    policy = "policy"            # Регламент / политика
    other = "other"              # Прочий документ


class RiskLevelEnum(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"
    unknown = "unknown"


class ConfidenceEnum(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class IssueSeverityEnum(str, Enum):
    critical = "critical"
    warning = "warning"
    info = "info"


class ReviewIssue(BaseModel):
    severity: IssueSeverityEnum
    category: str = Field(..., min_length=2, description="Область: сроки, оплата, ответственность, приёмка, безопасность и т.д.")
    title: str = Field(..., min_length=3, description="Короткое название риска или замечания")
    description: str = Field(..., min_length=5, description="Суть замечания и последствия для заказчика")
    quote_or_hint: Optional[str] = Field(default=None, description="Фрагмент из текста или указание на пробел")


class KeyClauses(BaseModel):
    subject: Optional[str] = Field(default=None, description="Предмет документа/ТЗ, если указан явно")
    parties: Optional[str] = Field(default=None, description="Стороны документа, если указаны явно")
    budget_or_price: Optional[str] = Field(default=None, description="Сумма/бюджет/порядок оплаты, если указаны")
    deadline: Optional[str] = Field(default=None, description="Сроки выполнения/действия, если указаны")
    acceptance_criteria: Optional[str] = Field(default=None, description="Критерии приёмки, если указаны")


class LLMReviewResult(BaseModel):
    summary: str = Field(..., min_length=5, description="Краткое резюме документа (1-3 предложения)")
    risk_level: RiskLevelEnum
    completeness_score: int = Field(..., ge=0, le=100, description="Полнота проработки документа от 0 до 100")
    key_clauses: KeyClauses
    issues: List[ReviewIssue] = Field(default_factory=list)
    missing_sections: List[str] = Field(default_factory=list, description="Обязательные разделы, которых нет в тексте")
    recommendations: List[str] = Field(default_factory=list, description="Конкретные правки перед подписанием/запуском")
    confidence: ConfidenceEnum
    needs_review: bool = Field(default=False, description="Требуется ли ручная проверка юристом/аналитиком")
    review_reason: Optional[str] = Field(default=None, description="Причина направления на ручную проверку")


class DocumentCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200, description="Название документа или ТЗ")
    doc_type: DocTypeEnum = Field(default=DocTypeEnum.tech_spec, description="Тип документа")
    source: str = Field(default="web_panel", description="Источник загрузки")
    raw_text: str = Field(..., min_length=1, description="Исходный текст документа или ТЗ")


class ReviewTriggerRequest(BaseModel):
    simulate_invalid_json: bool = Field(
        default=False,
        description="Тестовый флаг: эмулирует битый JSON от LLM для проверки валидации и needs_review=true"
    )
