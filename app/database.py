import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from app.config import DB_PATH


def _ensure_parent_dir(db_path: str) -> None:
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def get_connection(db_path: str = DB_PATH) -> sqlite3.Connection:
    _ensure_parent_dir(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str = DB_PATH) -> None:
    with get_connection(db_path) as conn:
        # Доменная таблица 1: документы и ТЗ
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                source TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'NEW',
                needs_review INTEGER NOT NULL DEFAULT 0,
                review_reason TEXT,
                risk_level TEXT DEFAULT 'unknown',
                completeness_score INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            '''
        )
        # Доменная таблица 2: результаты ИИ-рецензий
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                summary TEXT NOT NULL,
                risk_level TEXT NOT NULL,
                completeness_score INTEGER NOT NULL,
                key_clauses_json TEXT NOT NULL,
                missing_sections_json TEXT NOT NULL,
                recommendations_json TEXT NOT NULL,
                confidence TEXT NOT NULL,
                needs_review INTEGER NOT NULL DEFAULT 0,
                review_reason TEXT,
                raw_llm_output TEXT,
                validated_json TEXT NOT NULL,
                model_used TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            '''
        )
        # Доменная таблица 3: выявленные риски и замечания
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS review_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_id INTEGER NOT NULL,
                document_id INTEGER NOT NULL,
                severity TEXT NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                quote_or_hint TEXT,
                FOREIGN KEY (review_id) REFERENCES reviews(id) ON DELETE CASCADE,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            '''
        )
        # Обязательная таблица аудита всех запусков
        conn.execute(
            '''
            CREATE TABLE IF NOT EXISTS audit_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER,
                action TEXT NOT NULL,
                input TEXT,
                output TEXT,
                status TEXT NOT NULL,
                error TEXT,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            '''
        )
        conn.commit()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_audit_run(
    action: str,
    status: str,
    input_data: Any = None,
    output_data: Any = None,
    error: Optional[str] = None,
    duration_ms: int = 0,
    document_id: Optional[int] = None,
    db_path: str = DB_PATH,
) -> int:
    def _serialize(val: Any) -> Optional[str]:
        if val is None:
            return None
        if isinstance(val, str):
            return val
        return json.dumps(val, ensure_ascii=False)

    with get_connection(db_path) as conn:
        cur = conn.execute(
            '''
            INSERT INTO audit_runs (
                document_id, action, input, output, status, error, duration_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                document_id,
                action,
                _serialize(input_data),
                _serialize(output_data),
                status,
                error,
                duration_ms,
                utc_now(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def create_document(
    title: str,
    doc_type: str,
    source: str,
    raw_text: str,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    now = utc_now()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            '''
            INSERT INTO documents (
                title, doc_type, source, raw_text, status, needs_review,
                review_reason, risk_level, completeness_score, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'NEW', 0, NULL, 'unknown', NULL, ?, ?)
            ''',
            (title, doc_type, source, raw_text, now, now),
        )
        doc_id = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return dict(row)


def save_review_and_update_document(
    document_id: int,
    result_dict: Dict[str, Any],
    raw_llm_output: Optional[str],
    model_used: str,
    doc_status: str,
    db_path: str = DB_PATH,
) -> int:
    now = utc_now()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            '''
            INSERT INTO reviews (
                document_id, summary, risk_level, completeness_score,
                key_clauses_json, missing_sections_json, recommendations_json,
                confidence, needs_review, review_reason, raw_llm_output,
                validated_json, model_used, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                document_id,
                result_dict["summary"],
                result_dict["risk_level"],
                int(result_dict["completeness_score"]),
                json.dumps(result_dict["key_clauses"], ensure_ascii=False),
                json.dumps(result_dict["missing_sections"], ensure_ascii=False),
                json.dumps(result_dict["recommendations"], ensure_ascii=False),
                result_dict["confidence"],
                1 if result_dict["needs_review"] else 0,
                result_dict.get("review_reason"),
                raw_llm_output,
                json.dumps(result_dict, ensure_ascii=False),
                model_used,
                now,
            ),
        )
        review_id = int(cur.lastrowid)

        for issue in result_dict.get("issues", []):
            conn.execute(
                '''
                INSERT INTO review_issues (
                    review_id, document_id, severity, category, title, description, quote_or_hint
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ''',
                (
                    review_id,
                    document_id,
                    issue["severity"],
                    issue["category"],
                    issue["title"],
                    issue["description"],
                    issue.get("quote_or_hint"),
                ),
            )

        conn.execute(
            '''
            UPDATE documents
            SET status = ?,
                needs_review = ?,
                review_reason = ?,
                risk_level = ?,
                completeness_score = ?,
                updated_at = ?
            WHERE id = ?
            ''',
            (
                doc_status,
                1 if result_dict["needs_review"] else 0,
                result_dict.get("review_reason"),
                result_dict["risk_level"],
                int(result_dict["completeness_score"]),
                now,
                document_id,
            ),
        )
        conn.commit()
        return review_id


def mark_document_reviewed_manually(document_id: int, comment: str = "", db_path: str = DB_PATH) -> Optional[Dict[str, Any]]:
    now = utc_now()
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        if not row:
            return None
        note = f"Проверено вручную: {comment}" if comment else "Подтверждено специалистом вручную"
        conn.execute(
            '''
            UPDATE documents
            SET status = 'REVIEWED_MANUALLY',
                needs_review = 0,
                review_reason = ?,
                updated_at = ?
            WHERE id = ?
            ''',
            (note, now, document_id),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        return dict(updated)


def list_documents(
    needs_review: Optional[bool] = None,
    risk_level: Optional[str] = None,
    doc_type: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 200,
    db_path: str = DB_PATH,
) -> List[Dict[str, Any]]:
    query = '''
        SELECT d.*,
               (SELECT COUNT(*) FROM review_issues ri
                WHERE ri.review_id = (SELECT MAX(r.id) FROM reviews r WHERE r.document_id = d.id)
               ) AS issues_count
        FROM documents d
        WHERE 1=1
    '''
    params: List[Any] = []
    if needs_review is not None:
        query += " AND d.needs_review = ?"
        params.append(1 if needs_review else 0)
    if risk_level:
        query += " AND d.risk_level = ?"
        params.append(risk_level)
    if doc_type:
        query += " AND d.doc_type = ?"
        params.append(doc_type)
    if search:
        query += " AND (LOWER(d.title) LIKE ? OR LOWER(d.raw_text) LIKE ?)"
        like_val = f"%{search.lower()}%"
        params.extend([like_val, like_val])

    query += " ORDER BY d.needs_review DESC, d.id DESC LIMIT ?"
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["needs_review"] = bool(item["needs_review"])
            result.append(item)
        return result


def get_document_detail(document_id: int, db_path: str = DB_PATH) -> Optional[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        doc_row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        if not doc_row:
            return None
        doc = dict(doc_row)
        doc["needs_review"] = bool(doc["needs_review"])

        rev_row = conn.execute(
            "SELECT * FROM reviews WHERE document_id = ? ORDER BY id DESC LIMIT 1",
            (document_id,),
        ).fetchone()

        latest_review = None
        issues: List[Dict[str, Any]] = []
        if rev_row:
            latest_review = dict(rev_row)
            latest_review["needs_review"] = bool(latest_review["needs_review"])
            latest_review["key_clauses"] = json.loads(latest_review["key_clauses_json"])
            latest_review["missing_sections"] = json.loads(latest_review["missing_sections_json"])
            latest_review["recommendations"] = json.loads(latest_review["recommendations_json"])
            latest_review["validated_json_obj"] = json.loads(latest_review["validated_json"])

            issue_rows = conn.execute(
                "SELECT * FROM review_issues WHERE review_id = ? ORDER BY id ASC",
                (latest_review["id"],),
            ).fetchall()
            issues = [dict(i) for i in issue_rows]

        audit_rows = conn.execute(
            "SELECT * FROM audit_runs WHERE document_id = ? ORDER BY id DESC LIMIT 20",
            (document_id,),
        ).fetchall()

        return {
            "document": doc,
            "latest_review": latest_review,
            "issues": issues,
            "audit_history": [dict(a) for a in audit_rows],
        }


def list_audit_runs(
    status: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 200,
    db_path: str = DB_PATH,
) -> List[Dict[str, Any]]:
    query = "SELECT * FROM audit_runs WHERE 1=1"
    params: List[Any] = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if action:
        query += " AND action = ?"
        params.append(action)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with get_connection(db_path) as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def get_stats(db_path: str = DB_PATH) -> Dict[str, Any]:
    with get_connection(db_path) as conn:
        total_docs = conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"]
        needs_review_count = conn.execute("SELECT COUNT(*) AS c FROM documents WHERE needs_review = 1").fetchone()["c"]
        high_risk_count = conn.execute("SELECT COUNT(*) AS c FROM documents WHERE risk_level = 'high'").fetchone()["c"]
        reviewed_count = conn.execute("SELECT COUNT(*) AS c FROM documents WHERE status != 'NEW'").fetchone()["c"]
        total_audits = conn.execute("SELECT COUNT(*) AS c FROM audit_runs").fetchone()["c"]
        error_audits = conn.execute(
            "SELECT COUNT(*) AS c FROM audit_runs WHERE status IN ('VALIDATION_ERROR', 'LLM_ERROR', 'ERROR')"
        ).fetchone()["c"]
        by_status = conn.execute("SELECT status, COUNT(*) AS c FROM documents GROUP BY status").fetchall()
        by_risk = conn.execute("SELECT risk_level, COUNT(*) AS c FROM documents GROUP BY risk_level").fetchall()
        avg_score_row = conn.execute(
            "SELECT ROUND(AVG(completeness_score), 1) AS avg_s FROM documents WHERE completeness_score IS NOT NULL"
        ).fetchone()
        return {
            "total_documents": total_docs,
            "reviewed_documents": reviewed_count,
            "needs_review_count": needs_review_count,
            "high_risk_count": high_risk_count,
            "avg_completeness_score": avg_score_row["avg_s"] or 0,
            "total_audit_runs": total_audits,
            "error_audit_runs": error_audits,
            "by_status": {r["status"]: r["c"] for r in by_status},
            "by_risk": {r["risk_level"]: r["c"] for r in by_risk},
        }
