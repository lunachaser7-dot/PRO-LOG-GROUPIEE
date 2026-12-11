const CURRENCY_SYMBOLS = {
  USD: "$",
  PHP: "₱",
  EUR: "€",
  GBP: "£",
  JPY: "¥",
};

const PALETTE = [
  "#1d4ed8", "#15803d", "#b45309", "#b91c1c", "#7e22ce",
  "#0369a1", "#be185d", "#4d7c0f", "#c2410c", "#3730a3"
];

const TOKEN_KEY = "budgetwise_auth_token";

let authToken = localStorage.getItem(TOKEN_KEY) || "";
let currentUser = null;

let appState = {
  transactions: [],
  budgets: [],
  goals: [],
  currency: "USD",
  summary: {
    total_income: 0,
    total_expense: 0,
    net_balance: 0,
    savings_rate: 0,
    category_totals: {},
  },
  advice: [],
  rules_source: "",
  prolog_native: false,
  engine: {},
  metrics: {},
  queryDefs: [],
};

function authHeaders(extra = {}) {
  return {
    ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
    ...extra,
  };
}

function showAuthAlert(message, type = "error") {
  const el = document.getElementById("auth-alert");
  el.textContent = message;
  el.className = `auth-alert ${type}`;
}

function clearAuthAlert() {
  const el = document.getElementById("auth-alert");
  el.textContent = "";
  el.className = "auth-alert hidden";
}

function switchAuthMode(mode) {
  clearAuthAlert();
  const isLogin = mode === "login";
  document.getElementById("tab-login").classList.toggle("active", isLogin);
  document.getElementById("tab-register").classList.toggle("active", !isLogin);
  document.getElementById("login-form").classList.toggle("hidden", !isLogin);
  document.getElementById("register-form").classList.toggle("hidden", isLogin);
}

function showAuthenticatedApp(user) {
  currentUser = user;
  document.getElementById("auth-screen").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");

  const initials = (user.full_name || "U")
    .split(" ")
    .map((part) => part[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();

  document.getElementById("user-avatar").textContent = initials;
  document.getElementById("user-name-display").textContent = user.full_name;
  document.getElementById("user-email-display").textContent = user.email;

  fetchState();
}

function showAuthScreen(message = "") {
  currentUser = null;
  authToken = "";
  localStorage.removeItem(TOKEN_KEY);
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("auth-screen").classList.remove("hidden");
  switchAuthMode("login");
  if (message) showAuthAlert(message, "error");
}

function fmtMoney(val) {
  const sym = CURRENCY_SYMBOLS[appState.currency] || "$";
  const num = Number(val || 0);
  return `${sym}${num.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

async function fetchState() {
  const month = document.getElementById("month-filter").value;
  const query = month ? `?month=${encodeURIComponent(month)}` : "";
  const res = await fetch(`/api/state${query}`, { headers: authHeaders() });
  if (res.status === 401) {
    showAuthScreen("Your session expired. Please sign in again.");
    return;
  }
  appState = await res.json();
  renderAll();
  fetchPrologInspect();
}

async function fetchPrologInspect() {
  const month = document.getElementById("month-filter").value;
  const query = month ? `?month=${encodeURIComponent(month)}` : "";
  try {
    const res = await fetch(`/api/prolog/inspect${query}`, { headers: authHeaders() });
    if (!res.ok) return;
    const data = await res.json();
    appState.engine = data.engine || {};
    appState.metrics = data.metrics || {};
    appState.queryDefs = data.query_definitions || [];
    renderEnginePanel();
  } catch {
    /* engine panel stays on cached values */
  }
}

const BACKEND_LABELS = {
  pyswip: "SWI-Prolog native (pyswip)",
  "swipl-cli": "SWI-Prolog CLI bridge (swipl)",
  mirror: "Python mirror (no SWI runtime)",
};

function backendLabel(engine = appState.engine) {
  return BACKEND_LABELS[engine.backend_used || engine.backend] || "Unknown engine";
}

function renderAll() {
  document.getElementById("currency-select").value = appState.currency;
  const badge = document.getElementById("engine-status");
  badge.textContent = appState.prolog_native ? backendLabel() : "Logic Engine Mirror";

  renderDashboard();
  renderTransactionsTable();
  renderBudgets();
  renderGoals();
  renderRulesInspector();
  renderEnginePanel();
}

function renderDashboard() {
  const { total_income, total_expense, net_balance, savings_rate, category_totals } = appState.summary;

  document.getElementById("kpi-income").textContent = fmtMoney(total_income);
  document.getElementById("kpi-expense").textContent = fmtMoney(total_expense);

  const balEl = document.getElementById("kpi-balance");
  balEl.textContent = fmtMoney(net_balance);
  balEl.className = `kpi-value ${net_balance >= 0 ? "text-green" : "text-red"}`;

  document.getElementById("kpi-savings-rate").textContent = `${savings_rate.toFixed(1)}%`;

  renderCategoryChart(category_totals);
  renderFlowChart(total_income, total_expense);
  renderAdvice();
}

function renderCategoryChart(categoryTotals) {
  const canvas = document.getElementById("category-chart");
  const ctx = canvas.getContext("2d");
  const legendEl = document.getElementById("category-legend");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  legendEl.innerHTML = "";

  const entries = Object.entries(categoryTotals).filter(([, v]) => v > 0);
  const total = entries.reduce((acc, [, v]) => acc + v, 0);

  if (total === 0) {
    ctx.fillStyle = "#64748b";
    ctx.font = "14px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("No expense data for selected period", canvas.width / 2, canvas.height / 2);
    return;
  }

  const cx = canvas.width / 2;
  const cy = canvas.height / 2;
  const radius = Math.min(cx, cy) - 20;
  let startAngle = -Math.PI / 2;

  entries.forEach(([cat, val], idx) => {
    const slice = (val / total) * Math.PI * 2;
    const color = PALETTE[idx % PALETTE.length];

    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.arc(cx, cy, radius, startAngle, startAngle + slice);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();

    startAngle += slice;

    const pct = ((val / total) * 100).toFixed(1);
    const item = document.createElement("div");
    item.className = "legend-item";
    item.innerHTML = `<span class="legend-dot" style="background:${color}"></span><span>${cat}: ${fmtMoney(val)} (${pct}%)</span>`;
    legendEl.appendChild(item);
  });

  ctx.beginPath();
  ctx.arc(cx, cy, radius * 0.55, 0, Math.PI * 2);
  ctx.fillStyle = getComputedStyle(document.body).getPropertyValue("--surface").trim() || "#ffffff";
  ctx.fill();
}

function renderFlowChart(income, expense) {
  const canvas = document.getElementById("flow-chart");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const maxVal = Math.max(income, expense, 1);
  const chartBottom = canvas.height - 40;
  const maxBarHeight = canvas.height - 80;
  const barWidth = 80;

  const bars = [
    { label: "Income", value: income, color: "#15803d", x: canvas.width * 0.28 - barWidth / 2 },
    { label: "Expenses", value: expense, color: "#b91c1c", x: canvas.width * 0.72 - barWidth / 2 },
  ];

  const textColor = getComputedStyle(document.body).getPropertyValue("--text").trim() || "#0f172a";

  bars.forEach((b) => {
    const h = (b.value / maxVal) * maxBarHeight;
    const y = chartBottom - h;

    ctx.fillStyle = b.color;
    ctx.fillRect(b.x, y, barWidth, h);

    ctx.fillStyle = textColor;
    ctx.font = "bold 13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(fmtMoney(b.value), b.x + barWidth / 2, y - 8);
    ctx.fillText(b.label, b.x + barWidth / 2, chartBottom + 20);
  });
}

function renderAdvice() {
  const list = document.getElementById("advice-list");
  document.getElementById("advice-count").textContent = `${appState.advice.length} Active Insights`;
  list.innerHTML = "";

  if (appState.advice.length === 0) {
    list.innerHTML = `<p class="muted-text">All financial metrics are within normal thresholds.</p>`;
    return;
  }

  appState.advice.forEach((a) => {
    const div = document.createElement("div");
    div.className = `advice-item ${a.level}`;
    div.innerHTML = `
      <div class="advice-header">
        <span>${a.title}</span>
        <span class="pill">${a.level.toUpperCase()}</span>
      </div>
      <div>${a.message}</div>
      ${a.rule ? `<code class="advice-rule">Rule: ${a.rule}</code>` : ""}
      ${a.engine ? `<div class="advice-engine">Evaluated by ${a.engine}</div>` : ""}
    `;
    list.appendChild(div);
  });
}

function renderTransactionsTable() {
  const tbody = document.getElementById("tx-table-body");
  const search = document.getElementById("tx-search").value.toLowerCase();
  const typeFilter = document.getElementById("tx-type-filter").value;
  const catFilterSelect = document.getElementById("tx-cat-filter");
  const currentCatFilter = catFilterSelect.value;

  const categories = [...new Set(appState.transactions.map((t) => t.category))].sort();
  catFilterSelect.innerHTML = `<option value="all">All Categories</option>` +
    categories.map((c) => `<option value="${c}">${c}</option>`).join("");
  if (categories.includes(currentCatFilter)) {
    catFilterSelect.value = currentCatFilter;
  }

  const filtered = appState.transactions.filter((t) => {
    const matchesSearch =
      t.description.toLowerCase().includes(search) ||
      t.category.toLowerCase().includes(search) ||
      (t.notes || "").toLowerCase().includes(search);
    const matchesType = typeFilter === "all" || t.type === typeFilter;
    const matchesCat = catFilterSelect.value === "all" || t.category === catFilterSelect.value;
    return matchesSearch && matchesType && matchesCat;
  });

  tbody.innerHTML = "";
  filtered.forEach((t) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${t.date}</td>
      <td><strong>${t.description}</strong>${t.notes ? `<br><small>${t.notes}</small>` : ""}</td>
      <td><span class="pill">${t.category}</span></td>
      <td>${t.type === "income" ? "Income" : "Expense"}</td>
      <td>${t.recurring !== "none" ? t.recurring : "—"}</td>
      <td class="text-right ${t.type === "income" ? "text-green" : "text-red"}">
        <strong>${t.type === "income" ? "+" : "-"}${fmtMoney(t.amount)}</strong>
      </td>
      <td class="text-right">
        <button class="btn-secondary btn-xs" onclick="openEditModal(${t.id})">Edit</button>
        <button class="btn-danger" onclick="deleteTransaction(${t.id})">Delete</button>
      </td>
    `;
    tbody.appendChild(tr);
  });
}

function renderBudgets() {
  const container = document.getElementById("budgets-list");
  container.innerHTML = "";

  appState.budgets.forEach((b) => {
    const spent = appState.summary.category_totals[b.category] || 0;
    const pct = b.monthly_limit > 0 ? (spent / b.monthly_limit) * 100 : 0;
    const fillClass = pct > 100 ? "over" : pct >= 80 ? "warn" : "";

    const card = document.createElement("div");
    card.className = "budget-card";
    card.innerHTML = `
      <div class="card-header" style="margin-bottom:0">
        <strong>${b.category}</strong>
        <button class="btn-danger" onclick="deleteBudget('${b.category.replace(/'/g, "\\'")}')">Remove</button>
      </div>
      <div>${fmtMoney(spent)} spent of <strong>${fmtMoney(b.monthly_limit)}</strong> (${pct.toFixed(1)}%)</div>
      <div class="progress-track">
        <div class="progress-fill ${fillClass}" style="width: ${Math.min(pct, 100)}%"></div>
      </div>
    `;
    container.appendChild(card);
  });
}

function renderGoals() {
  const container = document.getElementById("goals-list");
  container.innerHTML = "";

  appState.goals.forEach((g) => {
    const pct = g.target_amount > 0 ? (g.current_amount / g.target_amount) * 100 : 0;
    const card = document.createElement("div");
    card.className = "goal-card";
    card.innerHTML = `
      <div class="card-header" style="margin-bottom:0">
        <strong>${g.name}</strong>
        <button class="btn-danger" onclick="deleteGoal(${g.id})">Delete</button>
      </div>
      <div>${fmtMoney(g.current_amount)} / <strong>${fmtMoney(g.target_amount)}</strong> (${pct.toFixed(1)}%)</div>
      ${g.deadline ? `<small>Target Date: ${g.deadline}</small>` : ""}
      <div class="progress-track">
        <div class="progress-fill" style="width: ${Math.min(pct, 100)}%"></div>
      </div>
      <div class="inline-form" style="margin-top:6px">
        <button class="btn-secondary btn-xs" onclick="depositGoal(${g.id}, 50)">+50</button>
        <button class="btn-secondary btn-xs" onclick="depositGoal(${g.id}, 100)">+100</button>
        <button class="btn-primary btn-xs" onclick="depositGoal(${g.id}, 250)">+250</button>
      </div>
    `;
    container.appendChild(card);
  });
}

function renderRulesInspector() {
  document.getElementById("rules-code-block").textContent = appState.rules_source;
  document.getElementById("prolog-mode-pill").textContent = backendLabel();
}

function renderEnginePanel() {
  const eng = appState.engine || {};
  const metrics = appState.metrics || {};

  document.getElementById("engine-backend").textContent = backendLabel();
  document.getElementById("engine-version").textContent =
    eng.version || (eng.available ? "SWI-Prolog" : "SWI runtime not detected");
  document.getElementById("engine-facts").textContent = eng.facts_count ?? "—";
  document.getElementById("engine-rules").textContent =
    `${eng.rule_count ?? "—"} clauses · ${appState.advice.length} firing`;

  const facts = [
    ["Savings Rate", fmtPct(metrics.savings_rate)],
    ["Net Surplus", fmtMoney(metrics.net_surplus || 0)],
    ["Needs (≤50%)", fmtPct(metrics.needs_pct)],
    ["Wants (≤30%)", fmtPct(metrics.wants_pct)],
    ["Saved (≥20%)", fmtPct(metrics.savings_pct)],
    ["Fixed Bill Load", fmtPct(metrics.fixed_bill_ratio)],
    ["Emergency Runway", metrics.emergency_months != null ? `${Number(metrics.emergency_months).toFixed(1)} mo` : "No emergency goal"],
    ["Income Streams", metrics.income_streams ?? 0],
  ];
  document.getElementById("engine-facts-grid").innerHTML = facts.map(([label, value]) =>
    `<div class="fact-card"><span class="metric-label">${label}</span><strong>${value}</strong></div>`
  ).join("");

  const plan = document.getElementById("goal-plan-list");
  const goals = metrics.goals || [];
  if (!goals.length) {
    plan.innerHTML = `<p class="muted-text">No savings goals yet.</p>`;
  } else {
    plan.innerHTML = goals.map((g) => `
      <div class="goal-plan-row">
        <span class="goal-name">${g.name}</span>
        <span>Remaining: <strong>${fmtMoney(g.remaining)}</strong></span>
        <span>${g.months_left != null ? `${g.months_left} mo left` : "No deadline"}</span>
        <span>${g.required_per_month != null ? `≈ ${fmtMoney(g.required_per_month)}/mo` : "n/a"}</span>
        <span class="status-tag ${g.status}">${g.status}</span>
      </div>`).join("");
  }

  const bar = document.getElementById("prolog-query-bar");
  bar.innerHTML = "";
  appState.queryDefs.forEach((q) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "query-btn";
    btn.textContent = q.label;
    btn.title = q.description;
    btn.addEventListener("click", () => runPrologQuery(q, btn));
    bar.appendChild(btn);
  });
}

async function runPrologQuery(q, btn) {
  document.querySelectorAll(".query-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  const output = document.getElementById("prolog-query-output");
  output.classList.remove("hidden");
  output.textContent = `?- ${q.label}\nRunning on ${backendLabel()}...`;
  try {
    const res = await fetch(`/api/prolog/query?name=${encodeURIComponent(q.name)}`, { headers: authHeaders() });
    const data = await res.json();
    const lines = [
      `?- ${data.label}`,
      `% backend: ${data.backend} | ${q.description}`,
      data.bindings.length ? "" : "% No bindings on the current ledger.",
      ...data.bindings.map((b) => JSON.stringify(b)),
    ];
    output.textContent = lines.filter((l) => l !== undefined).join("\n");
  } catch (err) {
    output.textContent = `Query failed: ${err}`;
  }
}

function fmtPct(v) {
  return `${(Number(v) || 0).toFixed(1)}%`;
}

function openAddModal() {
  document.getElementById("tx-modal-title").textContent = "Add Transaction";
  document.getElementById("tx-id").value = "";
  document.getElementById("tx-type").value = "expense";
  document.getElementById("tx-date").value = new Date().toISOString().split("T")[0];
  document.getElementById("tx-desc").value = "";
  document.getElementById("tx-category").value = "";
  document.getElementById("tx-amount").value = "";
  document.getElementById("tx-recurring").value = "none";
  document.getElementById("tx-notes").value = "";
  document.getElementById("tx-modal").classList.remove("hidden");
}

window.openEditModal = function (id) {
  const tx = appState.transactions.find((t) => t.id === id);
  if (!tx) return;
  document.getElementById("tx-modal-title").textContent = "Edit Transaction";
  document.getElementById("tx-id").value = tx.id;
  document.getElementById("tx-type").value = tx.type;
  document.getElementById("tx-date").value = tx.date;
  document.getElementById("tx-desc").value = tx.description;
  document.getElementById("tx-category").value = tx.category;
  document.getElementById("tx-amount").value = tx.amount;
  document.getElementById("tx-recurring").value = tx.recurring;
  document.getElementById("tx-notes").value = tx.notes || "";
  document.getElementById("tx-modal").classList.remove("hidden");
};

window.deleteTransaction = async function (id) {
  await fetch(`/api/transactions/${id}`, { method: "DELETE", headers: authHeaders() });
  fetchState();
};

window.deleteBudget = async function (category) {
  await fetch(`/api/budgets/${encodeURIComponent(category)}`, { method: "DELETE", headers: authHeaders() });
  fetchState();
};

window.depositGoal = async function (id, amount) {
  await fetch(`/api/goals/${id}/deposit`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ amount }),
  });
  fetchState();
};

window.deleteGoal = async function (id) {
  await fetch(`/api/goals/${id}`, { method: "DELETE", headers: authHeaders() });
  fetchState();
};

async function checkExistingSession() {
  if (!authToken) {
    showAuthScreen();
    return;
  }
  try {
    const res = await fetch("/api/auth/me", { headers: authHeaders() });
    if (!res.ok) {
      showAuthScreen();
      return;
    }
    const data = await res.json();
    showAuthenticatedApp(data.user);
  } catch {
    showAuthScreen();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  // Auth tab & demo actions
  document.getElementById("tab-login").addEventListener("click", () => switchAuthMode("login"));
  document.getElementById("tab-register").addEventListener("click", () => switchAuthMode("register"));

  document.getElementById("fill-demo-btn").addEventListener("click", () => {
    document.getElementById("login-email").value = "demo@budgetwise.app";
    document.getElementById("login-password").value = "BudgetWise123!";
    clearAuthAlert();
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthAlert();
    const email = document.getElementById("login-email").value;
    const password = document.getElementById("login-password").value;

    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAuthAlert(data.error || "Sign in failed.");
      return;
    }
    authToken = data.token;
    localStorage.setItem(TOKEN_KEY, authToken);
    showAuthenticatedApp(data.user);
  });

  document.getElementById("register-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAuthAlert();
    const full_name = document.getElementById("reg-name").value;
    const email = document.getElementById("reg-email").value;
    const password = document.getElementById("reg-password").value;

    const res = await fetch("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full_name, email, password }),
    });
    const data = await res.json();
    if (!res.ok) {
      showAuthAlert(data.error || "Registration failed.");
      return;
    }
    authToken = data.token;
    localStorage.setItem(TOKEN_KEY, authToken);
    showAuthenticatedApp(data.user);
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    try {
      await fetch("/api/auth/logout", { method: "POST", headers: authHeaders() });
    } catch {}
    showAuthScreen();
  });

  // Navigation
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".view-section").forEach((v) => v.classList.remove("active"));
      btn.classList.add("active");
      const target = btn.dataset.view;
      document.getElementById(`view-${target}`).classList.add("active");
      document.getElementById("view-title").textContent = btn.textContent;
    });
  });

  // Transaction modal
  document.getElementById("open-tx-modal-btn").addEventListener("click", openAddModal);
  document.getElementById("close-tx-modal-btn").addEventListener("click", () => {
    document.getElementById("tx-modal").classList.add("hidden");
  });
  document.getElementById("cancel-tx-btn").addEventListener("click", () => {
    document.getElementById("tx-modal").classList.add("hidden");
  });

  document.getElementById("tx-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("tx-id").value;
    const payload = {
      type: document.getElementById("tx-type").value,
      date: document.getElementById("tx-date").value,
      description: document.getElementById("tx-desc").value,
      category: document.getElementById("tx-category").value,
      amount: parseFloat(document.getElementById("tx-amount").value),
      recurring: document.getElementById("tx-recurring").value,
      notes: document.getElementById("tx-notes").value,
    };

    if (id) {
      await fetch(`/api/transactions/${id}`, {
        method: "PUT",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload),
      });
    } else {
      await fetch("/api/transactions", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload),
      });
    }

    document.getElementById("tx-modal").classList.add("hidden");
    fetchState();
  });

  document.getElementById("budget-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const category = document.getElementById("budget-cat-input").value;
    const monthly_limit = parseFloat(document.getElementById("budget-limit-input").value);
    await fetch("/api/budgets", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ category, monthly_limit }),
    });
    e.target.reset();
    fetchState();
  });

  document.getElementById("goal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await fetch("/api/goals", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        name: document.getElementById("goal-name-input").value,
        current_amount: parseFloat(document.getElementById("goal-current-input").value || 0),
        target_amount: parseFloat(document.getElementById("goal-target-input").value),
        deadline: document.getElementById("goal-deadline-input").value,
      }),
    });
    e.target.reset();
    fetchState();
  });

  document.getElementById("month-filter").addEventListener("change", fetchState);
  document.getElementById("clear-month-btn").addEventListener("click", () => {
    document.getElementById("month-filter").value = "";
    fetchState();
  });

  document.getElementById("currency-select").addEventListener("change", async (e) => {
    await fetch("/api/settings/currency", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ currency: e.target.value }),
    });
    fetchState();
  });

  const toggleTheme = () => {
    document.body.classList.toggle("dark");
    if (currentUser) renderDashboard();
  };
  document.getElementById("theme-toggle").addEventListener("click", toggleTheme);
  document.getElementById("auth-theme-btn").addEventListener("click", toggleTheme);

  document.getElementById("tx-search").addEventListener("input", renderTransactionsTable);
  document.getElementById("tx-type-filter").addEventListener("change", renderTransactionsTable);
  document.getElementById("tx-cat-filter").addEventListener("change", renderTransactionsTable);

  document.getElementById("apply-recurring-btn").addEventListener("click", async () => {
    await fetch("/api/transactions/apply-recurring", { method: "POST", headers: authHeaders() });
    fetchState();
  });

  document.getElementById("export-csv-btn").addEventListener("click", async () => {
    const res = await fetch("/api/export/csv", { headers: authHeaders() });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "budgetwise_transactions.csv";
    a.click();
    URL.revokeObjectURL(url);
  });

  document.getElementById("import-csv-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    await fetch("/api/import/csv", { method: "POST", headers: authHeaders(), body: formData });
    e.target.value = "";
    fetchState();
  });

  checkExistingSession();
});
