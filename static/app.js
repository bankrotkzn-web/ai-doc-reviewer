let currentDocId = null;
let currentDetail = null;
let currentRawTab = "validated";

function switchScreen(screenId) {
  document.querySelectorAll(".screen").forEach((s) => s.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
  document.getElementById(screenId).classList.add("active");
  const navBtn = document.querySelector(`.nav-btn[data-screen="${screenId}"]`);
  if (navBtn) navBtn.classList.add("active");

  if (screenId === "showcaseScreen") {
    loadStats();
    loadDocuments();
  } else if (screenId === "auditScreen") {
    loadReviewQueue();
    loadAuditRuns();
  }
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchScreen(btn.dataset.screen));
});

document.getElementById("backBtn").addEventListener("click", () => switchScreen("showcaseScreen"));
document.getElementById("goBackToListBtn").addEventListener("click", () => switchScreen("showcaseScreen"));

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function riskBadge(risk) {
  const map = {
    high: ["badge-high", "Высокий"],
    medium: ["badge-medium", "Средний"],
    low: ["badge-low", "Низкий"],
    unknown: ["badge-unknown", "Не определён"],
  };
  const [cls, label] = map[risk] || ["badge-unknown", risk || "—"];
  return `<span class="badge ${cls}">${label}</span>`;
}

function statusBadge(status, needsReview) {
  if (needsReview || status === "NEEDS_REVIEW") {
    return `<span class="badge badge-review">⚠ Требует проверки</span>`;
  }
  if (status === "VALIDATION_ERROR" || status === "LLM_ERROR") {
    return `<span class="badge badge-error">${escapeHtml(status)}</span>`;
  }
  if (status === "REVIEWED" || status === "REVIEWED_MANUALLY" || status === "SUCCESS") {
    return `<span class="badge badge-ok">${escapeHtml(status)}</span>`;
  }
  return `<span class="badge badge-info">${escapeHtml(status)}</span>`;
}

async function loadStats() {
  const res = await fetch("/api/stats");
  const s = await res.json();
  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi-card"><div class="label">Всего документов</div><div class="value">${s.total_documents}</div></div>
    <div class="kpi-card"><div class="label">Требует ручной проверки</div><div class="value" style="color:#d97706">${s.needs_review_count}</div></div>
    <div class="kpi-card"><div class="label">Высокий риск</div><div class="value" style="color:#dc2626">${s.high_risk_count}</div></div>
    <div class="kpi-card"><div class="label">Средний балл полноты</div><div class="value">${s.avg_completeness_score} / 100</div></div>
    <div class="kpi-card"><div class="label">Запусков в audit_runs</div><div class="value">${s.total_audit_runs}</div></div>
  `;
  const badge = document.getElementById("navReviewBadge");
  badge.textContent = s.needs_review_count;
  badge.classList.toggle("hidden", s.needs_review_count === 0);
}

async function loadDocuments() {
  const params = new URLSearchParams();
  const rev = document.getElementById("filterReview").value;
  const risk = document.getElementById("filterRisk").value;
  const search = document.getElementById("filterSearch").value.trim();
  if (rev !== "") params.set("needs_review", rev);
  if (risk) params.set("risk_level", risk);
  if (search) params.set("search", search);

  const res = await fetch(`/api/documents?${params.toString()}`);
  const docs = await res.json();
  const tbody = document.getElementById("docsTableBody");

  if (!docs.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px;">Документов пока нет. Добавьте новый документ выше или нажмите «Прогнать 10 тестов».</td></tr>`;
    return;
  }

  tbody.innerHTML = docs.map((d) => `
    <tr>
      <td>#${d.id}</td>
      <td>
        <strong>${escapeHtml(d.title)}</strong>
        ${d.review_reason ? `<div class="muted">${escapeHtml(d.review_reason)}</div>` : ""}
      </td>
      <td>${escapeHtml(d.doc_type)}</td>
      <td>${riskBadge(d.risk_level)} <span class="muted">${d.completeness_score !== null ? d.completeness_score + "/100" : "—"}</span></td>
      <td>${statusBadge(d.status, d.needs_review)}</td>
      <td>${d.issues_count ?? 0}</td>
      <td>
        <button class="btn small primary" onclick="openDocument(${d.id})">Открыть</button>
      </td>
    </tr>
  `).join("");
}

window.openDocument = async function (docId) {
  currentDocId = docId;
  const res = await fetch(`/api/documents/${docId}`);
  if (!res.ok) return;
  currentDetail = await res.json();
  renderDetail();
  switchScreen("detailScreen");
};

function renderDetail() {
  const d = currentDetail.document;
  const rev = currentDetail.latest_review;
  const issues = currentDetail.issues || [];

  document.getElementById("detailEmpty").classList.add("hidden");
  document.getElementById("detailContent").classList.remove("hidden");
  document.getElementById("detailTitle").textContent = `#${d.id} — ${d.title}`;
  document.getElementById("detailMeta").textContent = `Тип: ${d.doc_type} · Источник: ${d.source} · Создан: ${d.created_at}`;

  const banner = document.getElementById("manualReviewBanner");
  if (d.needs_review) {
    banner.classList.remove("hidden");
    document.getElementById("manualReviewReason").textContent = d.review_reason || "Требуется подтверждение специалиста";
  } else {
    banner.classList.add("hidden");
  }

  document.getElementById("detailMetrics").innerHTML = `
    <div class="metric-pill"><div class="k">Статус</div><div class="v">${statusBadge(d.status, d.needs_review)}</div></div>
    <div class="metric-pill"><div class="k">Уровень риска</div><div class="v">${riskBadge(d.risk_level)}</div></div>
    <div class="metric-pill"><div class="k">Полнота</div><div class="v">${d.completeness_score !== null ? d.completeness_score + " / 100" : "Не оценено"}</div></div>
    <div class="metric-pill"><div class="k">Уверенность ИИ</div><div class="v">${rev ? escapeHtml(rev.confidence) : "—"}</div></div>
    <div class="metric-pill"><div class="k">Модель</div><div class="v" style="font-size:13px">${rev ? escapeHtml(rev.model_used) : "—"}</div></div>
  `;

  document.getElementById("detailSummaryBox").innerHTML = rev
    ? `<strong>Резюме ИИ:</strong> ${escapeHtml(rev.summary)}`
    : `<strong>ИИ-ревью ещё не запускалось.</strong> Нажмите «Запустить ИИ-ревью» сверху.`;

  document.getElementById("issuesList").innerHTML = issues.length
    ? issues.map((i) => `
        <div class="issue-card">
          <div class="issue-top">
            <strong>${escapeHtml(i.title)}</strong>
            <span class="badge badge-${i.severity === "critical" ? "critical" : i.severity === "warning" ? "warning" : "info"}">${escapeHtml(i.severity)} · ${escapeHtml(i.category)}</span>
          </div>
          <p>${escapeHtml(i.description)}</p>
          ${i.quote_or_hint ? `<div class="hint">Фрагмент / указание: ${escapeHtml(i.quote_or_hint)}</div>` : ""}
        </div>
      `).join("")
    : `<p class="muted">Замечания появятся после запуска ИИ-ревью.</p>`;

  const kc = rev ? rev.key_clauses : {};
  document.getElementById("clausesBox").innerHTML = `
    <div class="clause-row"><strong>Предмет:</strong> ${escapeHtml(kc.subject || "—")}</div>
    <div class="clause-row"><strong>Стороны:</strong> ${escapeHtml(kc.parties || "—")}</div>
    <div class="clause-row"><strong>Бюджет / оплата:</strong> ${escapeHtml(kc.budget_or_price || "—")}</div>
    <div class="clause-row"><strong>Сроки:</strong> ${escapeHtml(kc.deadline || "—")}</div>
    <div class="clause-row"><strong>Критерии приёмки:</strong> ${escapeHtml(kc.acceptance_criteria || "—")}</div>
  `;

  document.getElementById("missingList").innerHTML = (rev && rev.missing_sections.length)
    ? rev.missing_sections.map((m) => `<li>${escapeHtml(m)}</li>`).join("")
    : `<li class="muted">Отсутствующих разделов не выявлено</li>`;

  document.getElementById("recsList").innerHTML = (rev && rev.recommendations.length)
    ? rev.recommendations.map((r) => `<li>${escapeHtml(r)}</li>`).join("")
    : `<li class="muted">Нет рекомендаций</li>`;

  document.getElementById("rawInputPre").textContent = d.raw_text;
  renderRawOutputTab();
}

function renderRawOutputTab() {
  const pre = document.getElementById("rawOutputPre");
  const rev = currentDetail ? currentDetail.latest_review : null;
  if (!rev) {
    pre.textContent = "Нет данных (ИИ-ревью не запускалось)";
    return;
  }
  if (currentRawTab === "validated") {
    pre.textContent = JSON.stringify(rev.validated_json_obj, null, 2);
  } else {
    pre.textContent = rev.raw_llm_output || "(пусто)";
  }
}

document.querySelectorAll(".small-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".small-tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    currentRawTab = tab.dataset.rawtab;
    renderRawOutputTab();
  });
});

async function createDoc(andReview) {
  const title = document.getElementById("docTitle").value.trim();
  const doc_type = document.getElementById("docType").value;
  const raw_text = document.getElementById("docText").value.trim();
  const statusEl = document.getElementById("formStatus");
  if (!title || !raw_text) return;

  statusEl.textContent = "Сохранение...";
  const res = await fetch("/api/documents", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, doc_type, source: "web_panel", raw_text }),
  });
  const doc = await res.json();

  if (andReview) {
    statusEl.textContent = "Запуск ИИ-рецензии...";
    await fetch(`/api/documents/${doc.id}/review`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ simulate_invalid_json: false }),
    });
  }

  document.getElementById("createDocForm").reset();
  statusEl.textContent = `Готово! Создан документ #${doc.id}`;
  await loadStats();
  await loadDocuments();
  if (andReview) openDocument(doc.id);
}

document.getElementById("createDocForm").addEventListener("submit", (e) => {
  e.preventDefault();
  createDoc(true);
});

document.getElementById("createOnlyBtn").addEventListener("click", () => createDoc(false));

document.getElementById("runTestsBtn").addEventListener("click", async () => {
  const statusEl = document.getElementById("formStatus");
  statusEl.textContent = "Прогон 10 тестов из tests_data/specs.jsonl...";
  const res = await fetch("/api/tests/run-sample", { method: "POST" });
  const data = await res.json();
  statusEl.textContent = `Обработано ${data.processed} тестовых документов (требует проверки: ${data.stats.needs_review_count})`;
  await loadStats();
  await loadDocuments();
});

document.getElementById("rerunReviewBtn").addEventListener("click", async () => {
  if (!currentDocId) return;
  await fetch(`/api/documents/${currentDocId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ simulate_invalid_json: false }),
  });
  await openDocument(currentDocId);
  await loadStats();
});

document.getElementById("simulateBrokenBtn").addEventListener("click", async () => {
  if (!currentDocId) return;
  await fetch(`/api/documents/${currentDocId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ simulate_invalid_json: true }),
  });
  await openDocument(currentDocId);
  await loadStats();
});

document.getElementById("resolveReviewBtn").addEventListener("click", async () => {
  if (!currentDocId) return;
  await fetch(`/api/documents/${currentDocId}/resolve-review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ comment: "Проверено специалистом через веб-панель" }),
  });
  await openDocument(currentDocId);
  await loadStats();
});

async function loadReviewQueue() {
  const res = await fetch("/api/documents?needs_review=true");
  const items = await res.json();
  const tbody = document.getElementById("reviewQueueBody");
  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:18px;">Записей, требующих ручной проверки, сейчас нет.</td></tr>`;
    return;
  }
  tbody.innerHTML = items.map((d) => `
    <tr>
      <td>#${d.id}</td>
      <td><strong>${escapeHtml(d.title)}</strong></td>
      <td>${riskBadge(d.risk_level)}</td>
      <td>${escapeHtml(d.review_reason || "—")}</td>
      <td><button class="btn small primary" onclick="openDocument(${d.id})">Проверить</button></td>
    </tr>
  `).join("");
}

let auditCache = [];

async function loadAuditRuns() {
  const params = new URLSearchParams();
  const st = document.getElementById("auditStatusFilter").value;
  const act = document.getElementById("auditActionFilter").value;
  if (st) params.set("status", st);
  if (act) params.set("action", act);

  const res = await fetch(`/api/audit?${params.toString()}`);
  auditCache = await res.json();
  const tbody = document.getElementById("auditTableBody");
  if (!auditCache.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:18px;">Записей аудита пока нет.</td></tr>`;
    return;
  }
  tbody.innerHTML = auditCache.map((a, idx) => `
    <tr>
      <td>#${a.id}</td>
      <td class="muted">${escapeHtml(a.created_at.slice(0, 19).replace("T", " "))}</td>
      <td><code>${escapeHtml(a.action)}</code></td>
      <td>${a.document_id ? "#" + a.document_id : "—"}</td>
      <td>${statusBadge(a.status, a.status === "NEEDS_REVIEW")}</td>
      <td>${a.duration_ms} мс</td>
      <td>
        ${a.error ? `<div class="muted" style="color:#b91c1c">${escapeHtml(a.error.slice(0, 70))}</div>` : ""}
        <button class="btn small outline" onclick="showAuditModal(${idx})">Input / Output</button>
      </td>
    </tr>
  `).join("");
}

window.showAuditModal = function (idx) {
  const a = auditCache[idx];
  document.getElementById("auditModalTitle").textContent = `audit_runs #${a.id} — ${a.action} (${a.status})`;
  document.getElementById("auditModalInput").textContent = a.input || "(пусто)";
  document.getElementById("auditModalOutput").textContent = a.output || "(пусто)";
  document.getElementById("auditModalError").textContent = a.error || "Ошибок нет";
  document.getElementById("auditModal").classList.remove("hidden");
};

document.getElementById("closeAuditModal").addEventListener("click", () => {
  document.getElementById("auditModal").classList.add("hidden");
});

["filterReview", "filterRisk"].forEach((id) => {
  document.getElementById(id).addEventListener("change", loadDocuments);
});
document.getElementById("filterSearch").addEventListener("input", loadDocuments);
document.getElementById("refreshListBtn").addEventListener("click", () => { loadStats(); loadDocuments(); });
document.getElementById("refreshAuditBtn").addEventListener("click", () => { loadStats(); loadReviewQueue(); loadAuditRuns(); });
document.getElementById("auditStatusFilter").addEventListener("change", loadAuditRuns);
document.getElementById("auditActionFilter").addEventListener("change", loadAuditRuns);

loadStats();
loadDocuments();
