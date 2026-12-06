import json
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app
from app.database import init_db
from app.config import DB_PATH


def main():
    init_db(DB_PATH)
    specs_path = Path("tests_data/specs.jsonl")
    lines = [ln.strip() for ln in specs_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    print(f"Запуск прогона {len(lines)} тестовых документов из {specs_path}...\n")

    with TestClient(app) as client:
        for idx, line in enumerate(lines, start=1):
            item = json.loads(line)
            # 1. Точка 1: создание документа
            c_resp = client.post("/api/documents", json={
                "title": item["title"],
                "doc_type": item.get("doc_type", "tech_spec"),
                "source": item.get("source", "tests_data"),
                "raw_text": item["raw_text"],
            })
            assert c_resp.status_code == 200, c_resp.text
            doc = c_resp.json()

            # 2. Точка 3: ИИ-обработка
            r_resp = client.post(
                f"/api/documents/{doc['id']}/review",
                json={"simulate_invalid_json": bool(item.get("simulate_invalid_json", False))},
            )
            assert r_resp.status_code == 200, r_resp.text
            rev = r_resp.json()
            res = rev["result"]
            flag = "NEEDS_REVIEW" if res["needs_review"] else "OK"
            print(
                f"[{idx:02d}] doc=#{doc['id']:<2} | status={rev['status']:<16} | {flag:<12} | "
                f"risk={res['risk_level']:<7} | score={res['completeness_score']:>3}/100 | {item['title'][:42]}"
            )

        # 3. Точка 2: витрина + экспорт JSON/CSV + аудит
        list_resp = client.get("/api/documents")
        assert list_resp.status_code == 200 and len(list_resp.json()) >= len(lines)

        exp_json = client.get("/api/export/json")
        assert exp_json.status_code == 200
        exp_csv = client.get("/api/export/csv")
        assert exp_csv.status_code == 200

        stats = client.get("/api/stats").json()
        print("\n--- ИТОГИ ПРОГОНА (GET /api/stats) ---")
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        assert stats["needs_review_count"] >= 3, "Должны сработать кейсы ручной проверки!"
        assert stats["total_audit_runs"] >= len(lines) * 2
        print("\nВсе 10 тестов, контроль качества, экспорт и audit_runs успешно проверены!")


if __name__ == "__main__":
    main()
