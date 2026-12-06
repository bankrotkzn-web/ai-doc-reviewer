import json
import re
from typing import Tuple
from app.config import OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL, LLM_TEMPERATURE, MOCK_MODE

SYSTEM_PROMPT = """Ты — старший ИИ-рецензент юридических договоров, технических заданий (ТЗ) и бизнес-брифов.
Твоя задача: проанализировать текст документа и вернуть СТРОГИЙ валидный JSON по заданной схеме.

КРИТИЧЕСКИЕ ПРАВИЛА КАЧЕСТВА:
1. НИКОГДА не выдумывай факты, суммы, сроки, стороны или условия, которых нет в тексте. Если данных нет — ставь null.
2. Верни ТОЛЬКО валидный JSON без пояснений и Markdown-обёрток.
3. Используй ТОЛЬКО допустимые значения enum:
   - risk_level: "high" | "medium" | "low" | "unknown"
   - confidence: "high" | "medium" | "low"
   - issues[].severity: "critical" | "warning" | "info"
4. Правила «ручной проверки» (needs_review=true):
   - Если текст слишком короткий (< 120 символов), обрывочный, содержит маркеры «уточнить позже / TBD / [дописать]» или противоречивые суммы/сроки -> ставь confidence="low", needs_review=true и чётко опиши причину в review_reason.
   - Если выявлены критические правовые/финансовые риски (например, 100% предоплата без ответственности исполнителя, неограниченные штрафы, односторонний отказ без возврата) -> ставь risk_level="high", а при нехватке контекста также needs_review=true.

СХЕМА JSON:
{
  "summary": "Краткое резюме сути документа (1-3 предложения)",
  "risk_level": "high | medium | low | unknown",
  "completeness_score": 0..100,
  "key_clauses": {
    "subject": "Предмет или null",
    "parties": "Стороны или null",
    "budget_or_price": "Цена/оплата или null",
    "deadline": "Срок или null",
    "acceptance_criteria": "Критерии приёмки или null"
  },
  "issues": [
    {
      "severity": "critical | warning | info",
      "category": "Оплата / Сроки / Приёмка / Ответственность / Безопасность / Полнота",
      "title": "Короткий заголовок риска",
      "description": "Подробное объяснение риска",
      "quote_or_hint": "Цитата или указание на пробел"
    }
  ],
  "missing_sections": ["Список отсутствующих обязательных разделов"],
  "recommendations": ["Список конкретных правок"],
  "confidence": "high | medium | low",
  "needs_review": false,
  "review_reason": null
}"""


def _mock_review_document(title: str, doc_type: str, raw_text: str) -> str:
    """Детерминированный локальный анализатор документов для запуска без внешнего API-ключа."""
    text = raw_text.strip()
    t = text.lower()

    has_placeholders = any(p in t for p in ["tbd", "уточнить позже", "дописать", "???", "пока нет", "договоримся потом"])
    too_short = len(text) < 120

    rub_amounts = re.findall(r"(\d[\d\s]{2,})\s*(?:руб|₽|тыс)", t)
    contradiction_hint = ("в п. 2" in t and "в п. 5" in t and len(rub_amounts) >= 2) or ("противореч" in t)

    if too_short or has_placeholders or contradiction_hint:
        reasons = []
        if too_short:
            reasons.append("Документ слишком короткий и не содержит существенных условий для надёжной оценки")
        if has_placeholders:
            reasons.append("В тексте обнаружены незаполненные заглушки (TBD / «уточнить позже» / «???»)")
        if contradiction_hint:
            reasons.append("Выявлено противоречие между условиями в разных пунктах документа")
        reason_str = "; ".join(reasons)
        return json.dumps({
            "summary": f"Документ «{title}» содержит критические пробелы или противоречия; автоматическое заключение без ручной проверки небезопасно.",
            "risk_level": "unknown" if too_short else "high",
            "completeness_score": 18 if too_short else 42,
            "key_clauses": {
                "subject": title if len(text) >= 40 else None,
                "parties": None,
                "budget_or_price": rub_amounts[0].strip() + " руб." if rub_amounts else None,
                "deadline": None,
                "acceptance_criteria": None
            },
            "issues": [
                {
                    "severity": "critical",
                    "category": "Полнота данных",
                    "title": "Недостаточно данных или противоречивые условия",
                    "description": reason_str + ". Система воздерживается от додумывания условий.",
                    "quote_or_hint": text[:140]
                }
            ],
            "missing_sections": [
                "Чёткий предмет и объём работ",
                "Согласованная стоимость и график оплаты",
                "Порядок приёмки и ответственность сторон"
            ],
            "recommendations": [
                "Передать документ юристу или ведущему аналитику для ручной проверки",
                "Запросить у автора документа финальную версию без заглушек и противоречий"
            ],
            "confidence": "low",
            "needs_review": True,
            "review_reason": reason_str
        }, ensure_ascii=False)

    budget_match = re.search(r"(\d[\d\s.,]*(?:млн|тыс\.?|руб\.?|₽)[^\n.;]{0,45})", text, flags=re.IGNORECASE)
    deadline_match = re.search(r"((?:срок|до\s+\d|в\s+течение\s+\d|\d+\s+(?:рабочих|календарных)\s+дн)[^\n.;]{0,55})", text, flags=re.IGNORECASE)
    parties_match = re.search(r"((?:ооо|ао|ип|заказчик|исполнитель|поставщик)[^\n.;]{0,70})", text, flags=re.IGNORECASE)

    has_acceptance = any(w in t for w in ["приёмк", "приемк", "акт", "критери", "тестирован", "упд"])
    has_liability = any(w in t for w in ["ответственност", "неустойк", "штраф", "пеня", "гаранти"])
    has_security_or_nda = any(w in t for w in ["конфиденц", "nda", "персональн", "152-фз", "безопасност", "исключительн", "права"])
    has_prepay_100 = "100% предоплат" in t or "100 % предоплат" in t or "полной предоплат" in t
    has_no_liability = "не несёт ответственности" in t or "не несет ответственности" in t or "без ограничения" in t
    has_unilateral = "в одностороннем порядке без возврата" in t or "не возвращается" in t or "автоматически считается принят" in t

    issues = []
    missing_sections = []
    recommendations = []
    score = 92

    if has_prepay_100:
        score -= 22
        issues.append({
            "severity": "critical",
            "category": "Оплата",
            "title": "100% предоплата создаёт высокий финансовый риск",
            "description": "При полной предоплате заказчик теряет рычаг контроля качества и сроков исполнения.",
            "quote_or_hint": "Обнаружено условие 100% предоплаты"
        })
        recommendations.append("Разбить оплату на этапы (например, 30% аванс / 40% промежуточный этап / 30% после подписания акта).")

    if has_no_liability:
        score -= 24
        issues.append({
            "severity": "critical",
            "category": "Ответственность",
            "title": "Дисбаланс ответственности сторон",
            "description": "Одностороннее снятие ответственности с исполнителя или неограниченные штрафы несут прямые убытки.",
            "quote_or_hint": "Условие об отсутствии ответственности / неограниченных санкциях"
        })
        recommendations.append("Установить взаимную и ограниченную ценой договора ответственность (например, пеня 0,1%/день, но не более 10%).")

    if has_unilateral:
        score -= 18
        issues.append({
            "severity": "critical",
            "category": "Приёмка и расторжение",
            "title": "Риск невозврата средств или автоматической приёмки",
            "description": "Формулировка позволяет списать деньги или закрыть этап без фактической проверки результата.",
            "quote_or_hint": "Односторонний отказ без возврата / автоматическая приёмка"
        })
        recommendations.append("Закрепить порядок мотивированного отказа от приёмки и возврат неотработанного аванса.")

    if not has_acceptance:
        score -= 15
        missing_sections.append("Критерии и порядок приёмки результатов (SLA / Акты)")
        issues.append({
            "severity": "warning",
            "category": "Приёмка",
            "title": "Отсутствуют измеримые критерии приёмки",
            "description": "Без чётких критериев приёмки и сроков проверки актов высок риск споров по качеству.",
            "quote_or_hint": "Раздел приёмки в тексте не найден"
        })
        recommendations.append("Добавить раздел «Порядок сдачи-приёмки» со сроком проверки акта (5–10 рабочих дней) и списком артефактов.")

    if not has_liability:
        score -= 12
        missing_sections.append("Ответственность сторон и неустойки")
        issues.append({
            "severity": "warning",
            "category": "Ответственность",
            "title": "Не описаны санкции за нарушение сроков",
            "description": "Отсутствие неустойки снижает дисциплину исполнения сроков.",
            "quote_or_hint": "Раздел ответственности в тексте не найден"
        })
        recommendations.append("Прописать зеркальную неустойку за просрочку сроков и оплаты.")

    if not has_security_or_nda:
        score -= 8
        missing_sections.append("Конфиденциальность (NDA) и интеллектуальные права / ИБ")
        issues.append({
            "severity": "info",
            "category": "Безопасность и IP",
            "title": "Не закреплены конфиденциальность и передача исключительных прав",
            "description": "Для ИТ-разработки и B2B важно явно зафиксировать переход прав на код/документы и режим NDA.",
            "quote_or_hint": "Нет упоминаний NDA / исключительных прав / 152-ФЗ"
        })
        recommendations.append("Добавить пункт о переходе исключительных прав к заказчику с момента оплаты и обязательстве о неразглашении.")

    if not deadline_match:
        score -= 12
        missing_sections.append("Календарный план и конкретные дедлайны")
        issues.append({
            "severity": "warning",
            "category": "Сроки",
            "title": "Не зафиксированы конкретные сроки исполнения",
            "description": "Отсутствие дедлайнов делает невозможным контроль исполнения и предъявление претензий.",
            "quote_or_hint": "Сроки в тексте не указаны"
        })
        recommendations.append("Зафиксировать конкретные даты или длительность каждого этапа в рабочих днях.")

    if not budget_match:
        score -= 10
        missing_sections.append("Стоимость и порядок расчётов")
        issues.append({
            "severity": "warning",
            "category": "Оплата",
            "title": "Не указана стоимость или порядок расчётов",
            "description": "Цена является существенным условием для коммерческих договоров и ТЗ.",
            "quote_or_hint": "Сумма или порядок оплаты не обнаружены"
        })
        recommendations.append("Указать фиксированную цену или ставку, НДС и график платежей.")

    score = max(15, min(98, score))

    critical_count = sum(1 for i in issues if i["severity"] == "critical")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")

    if critical_count >= 1 or score < 55:
        risk_level = "high"
    elif warning_count >= 2 or score < 80:
        risk_level = "medium"
    else:
        risk_level = "low"

    if not issues:
        issues.append({
            "severity": "info",
            "category": "Общая оценка",
            "title": "Существенные условия сбалансированы",
            "description": "Документ содержит основные разделы (предмет, сроки, оплату, приёмку, ответственность и конфиденциальность).",
            "quote_or_hint": "Критических пробелов не обнаружено"
        })
        recommendations.append("Документ готов к финальному согласованию реквизитов и подписанию.")

    return json.dumps({
        "summary": f"Проведена автоматическая рецензия документа «{title}» ({doc_type}): полнота {score}/100, выявлено замечаний — {len(issues)} (критических: {critical_count}).",
        "risk_level": risk_level,
        "completeness_score": score,
        "key_clauses": {
            "subject": text.split(".")[0][:160].strip(),
            "parties": parties_match.group(1).strip() if parties_match else None,
            "budget_or_price": budget_match.group(1).strip() if budget_match else None,
            "deadline": deadline_match.group(1).strip() if deadline_match else None,
            "acceptance_criteria": "Упомянуты процедуры приёмки / акты" if has_acceptance else None
        },
        "issues": issues,
        "missing_sections": missing_sections,
        "recommendations": recommendations,
        "confidence": "high" if score >= 60 else "medium",
        "needs_review": False,
        "review_reason": None
    }, ensure_ascii=False)


def call_llm_review(
    title: str,
    doc_type: str,
    raw_text: str,
    simulate_invalid_json: bool = False,
) -> Tuple[str, str]:
    """Вызывает LLM (или детерминированный mock) с temperature=0.2. Возвращает (raw_output, model_used)."""
    if simulate_invalid_json:
        return (
            'Вот мой анализ: {"summary": "Битый ответ", "risk_level": "SUPER_HIGH", "completeness_score": "много"',
            f"{OPENAI_MODEL} (simulated-invalid-json)",
        )

    if MOCK_MODE or not OPENAI_API_KEY or OPENAI_API_KEY == "sk-your-key-here":
        return (_mock_review_document(title, doc_type, raw_text), "local-rule-engine (MOCK_MODE)")

    from openai import OpenAI

    client = OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)
    response = client.chat.completions.create(
        model=OPENAI_MODEL,
        temperature=LLM_TEMPERATURE,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Название: {title}\nТип документа: {doc_type}\n\nТекст документа:\n{raw_text}",
            },
        ],
    )
    return (response.choices[0].message.content or "", OPENAI_MODEL)
