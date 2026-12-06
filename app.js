const categories = ["All", "Taxes & Economy", "Education", "Healthcare", "Tech & Energy", "Business & Law"];

let bills = [];
let visibleBills = [];
let activeCategory = "All";

const grid = document.querySelector("#bill-grid");
const searchInput = document.querySelector("#search");
const statusFilter = document.querySelector("#status-filter");
const sortFilter = document.querySelector("#sort-filter");
const calculatorFilter = document.querySelector("#calculator-filter");
const clearSearch = document.querySelector("#clear-search");
const categoryFilters = document.querySelector("#category-filters");
const resultsCount = document.querySelector("#results-count");
const emptyState = document.querySelector("#empty-state");
const modal = document.querySelector("#bill-modal");
const modalContent = document.querySelector("#modal-content");

async function loadBills() {
  try {
    const response = await fetch("./data/bills.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`Unable to load bills (${response.status})`);
    bills = await response.json();
    buildFilters();
    renderBills();

    const requestedBill = new URLSearchParams(window.location.search).get("bill");
    if (requestedBill) {
      const match = bills.find((b) => b.bill_id.toLowerCase() === requestedBill.toLowerCase());
      if (match) openBill(match);
    }
  } catch (error) {
    grid.innerHTML = "";
    emptyState.hidden = false;
    emptyState.querySelector("h2").textContent = "Bills could not be loaded";
    emptyState.querySelector("p").textContent = error.message;
  }
}

function buildFilters() {
  categoryFilters.innerHTML = "";
  categories.forEach((category) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `pill ${category === activeCategory ? "active" : ""}`;
    button.textContent = category;
    button.setAttribute("aria-pressed", String(category === activeCategory));
    button.addEventListener("click", () => {
      activeCategory = category;
      categoryFilters.querySelectorAll(".pill").forEach((pill) => {
        const isActive = pill === button;
        pill.classList.toggle("active", isActive);
        pill.setAttribute("aria-pressed", String(isActive));
      });
      renderBills();
    });
    categoryFilters.appendChild(button);
  });

  const statuses = [...new Set(bills.map((bill) => bill.status).filter(Boolean))].sort();
  statusFilter.innerHTML = '<option value="All">All statuses</option>';
  statuses.forEach((status) => {
    const option = document.createElement("option");
    option.value = status;
    option.textContent = status;
    statusFilter.appendChild(option);
  });
}

function renderBills() {
  const query = searchInput.value.trim().toLowerCase();
  const status = statusFilter.value;
  const calculator = calculatorFilter.value;

  visibleBills = bills.filter((bill) => {
    const matchesCategory = activeCategory === "All" || bill.category === activeCategory;
    const matchesStatus = status === "All" || bill.status === status;
    const matchesCalculator = calculator === "All" || Boolean(bill.calculator_id);
    const sponsorsText = Array.isArray(bill.sponsors) ? bill.sponsors.join(" ") : "";
    const haystack = `${bill.bill_id} ${bill.title} ${bill.what_it_does} ${sponsorsText}`.toLowerCase();
    return matchesCategory && matchesStatus && matchesCalculator && haystack.includes(query);
  });

  visibleBills.sort((a, b) => sortFilter.value === "bill"
    ? a.bill_id.localeCompare(b.bill_id, undefined, { numeric: true })
    : (b.last_action_date || "").localeCompare(a.last_action_date || ""));

  grid.innerHTML = "";
  emptyState.hidden = visibleBills.length !== 0;
  resultsCount.textContent = `${visibleBills.length} ${visibleBills.length === 1 ? "bill" : "bills"} found`;

  visibleBills.forEach((bill) => grid.appendChild(createBillCard(bill)));
}

function formatDate(isoDate) {
  if (!isoDate) return "Pending";
  const parsed = new Date(`${isoDate}T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" }).format(parsed);
}

function createBillCard(bill) {
  const card = document.createElement("article");
  card.className = "bill-card";
  const date = formatDate(bill.last_action_date);

  card.innerHTML = `
    <button class="card-button" type="button" aria-label="Open details for ${escapeHtml(bill.bill_id)}: ${escapeHtml(bill.title)}">
      <div class="card-top">
        <span class="bill-id">${escapeHtml(bill.bill_id)}</span>
        <span class="status-badge">${escapeHtml(bill.status)}</span>
      </div>
      <span class="category-pill">${escapeHtml(bill.category)}</span>
      <h2>${escapeHtml(bill.title)}</h2>
      <p class="preview">${escapeHtml(bill.what_it_does)}</p>
      <div class="card-footer">
        <span>Updated ${escapeHtml(date)}</span>
        <span>${escapeHtml(bill.fiscal_note || "No fiscal note filed")}</span>
        <span>View details →</span>
      </div>
    </button>`;

  card.querySelector("button").addEventListener("click", () => openBill(bill));
  return card;
}

function openBill(bill) {
  const sponsorsList = Array.isArray(bill.sponsors) && bill.sponsors.length > 0
    ? bill.sponsors.map(escapeHtml).join(", ")
    : "None listed";

  modalContent.className = "modal-content";
  modalContent.innerHTML = `
    <header class="modal-header">
      <span class="bill-id">${escapeHtml(bill.bill_id)}</span>
      <h2 id="modal-title">${escapeHtml(bill.title)}</h2>
      <div class="modal-meta">
        <span class="status-badge">${escapeHtml(bill.status)}</span>
        <span class="category-pill">${escapeHtml(bill.category)}</span>
      </div>
    </header>
    <div class="detail-grid">
      ${detailSection("What It Does", bill.what_it_does)}
      ${detailSection("Fiscal Note", bill.fiscal_note || "No fiscal note filed")}
      <div class="support-critics">
        ${detailSection("Supporters Argue", bill.supporters_argue)}
        ${detailSection("Critics Argue", bill.critics_argue)}
      </div>
    </div>
    <div class="detail-footer">
      <p><strong>Sponsors:</strong> ${sponsorsList}</p>
      <a href="${escapeAttribute(bill.official_url)}" target="_blank" rel="noopener noreferrer">Official legislature text ↗</a>
    </div>
    ${bill.calculator_id ? '<section class="detail-grid"><h3>Interactive Calculator</h3><div id="calculator-mount"></div></section>' : ""}
    <nav class="bill-nav" aria-label="Browse bills">
      <button id="previous-bill" type="button">← Previous bill</button>
      <button id="next-bill" type="button">Next bill →</button>
    </nav>`;

  if (!modal.open) modal.showModal();
  document.body.style.overflow = "hidden";

  const url = new URL(window.location);
  url.searchParams.set("bill", bill.bill_id);
  window.history.replaceState({}, "", url);

  if (bill.calculator_id) {
    renderCalculator(bill.calculator_id, modalContent.querySelector("#calculator-mount"));
  }

  const navList = visibleBills.length > 0 ? visibleBills : bills;
  const index = navList.findIndex((item) => item.bill_id === bill.bill_id);
  const previousButton = modalContent.querySelector("#previous-bill");
  const nextButton = modalContent.querySelector("#next-bill");
  previousButton.disabled = index <= 0;
  nextButton.disabled = index === -1 || index >= navList.length - 1;
  previousButton.addEventListener("click", () => {
    if (index > 0) openBill(navList[index - 1]);
  });
  nextButton.addEventListener("click", () => {
    if (index >= 0 && index < navList.length - 1) openBill(navList[index + 1]);
  });
}

function detailSection(title, text) {
  return `<section class="detail-section"><h3>${escapeHtml(title)}</h3><p>${escapeHtml(text)}</p></section>`;
}

function closeModal() {
  if (modal.open) modal.close();
  document.body.style.overflow = "";
  const url = new URL(window.location);
  url.searchParams.delete("bill");
  window.history.replaceState({}, "", url);
}

document.querySelector("#modal-close").addEventListener("click", closeModal);
modal.addEventListener("click", (event) => {
  if (event.target === modal) closeModal();
});
modal.addEventListener("close", closeModal);

searchInput.addEventListener("input", () => {
  clearSearch.classList.toggle("visible", searchInput.value.length > 0);
  renderBills();
});
statusFilter.addEventListener("change", renderBills);
sortFilter.addEventListener("change", renderBills);
calculatorFilter.addEventListener("change", renderBills);
clearSearch.addEventListener("click", () => {
  searchInput.value = "";
  clearSearch.classList.remove("visible");
  searchInput.focus();
  renderBills();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "/" && document.activeElement !== searchInput && !modal.open) {
    event.preventDefault();
    searchInput.focus();
  }
  if (event.key === "Escape" && modal.open) closeModal();
});

document.addEventListener("keydown", (event) => {
  if (
    event.key === "/" &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.altKey &&
    !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName) &&
    !modal.open
  ) {
    event.preventDefault();
    event.stopPropagation();
    searchInput.focus();
  }
  if (event.key === "Escape" && modal.open) closeModal();
});

const savedTheme = localStorage.getItem("fiscalscan-theme");
if (savedTheme === "dark") document.body.dataset.theme = "dark";
const themeToggle = document.querySelector("#theme-toggle");
function updateThemeButton() {
  const isDark = document.body.dataset.theme === "dark";
  themeToggle.setAttribute("aria-label", isDark ? "Switch to light mode" : "Switch to dark mode");
  themeToggle.innerHTML = isDark ? '<span aria-hidden="true">☾</span>' : '<span aria-hidden="true">☀</span>';
}
updateThemeButton();
themeToggle.addEventListener("click", () => {
  const isDark = document.body.dataset.theme === "dark";
  if (isDark) delete document.body.dataset.theme;
  else document.body.dataset.theme = "dark";
  localStorage.setItem("fiscalscan-theme", isDark ? "light" : "dark");
  updateThemeButton();
});

const newsletterTrigger = document.querySelector("#newsletter-trigger");
const newsletter = document.querySelector("#newsletter");
if (newsletterTrigger && newsletter) {
  newsletterTrigger.addEventListener("click", () => {
    newsletter.hidden = false;
    newsletter.classList.toggle("open");
    if (newsletter.classList.contains("open")) newsletter.querySelector("input").focus();
  });

  document.querySelector("#newsletter-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.textContent = "Coming soon";
    button.disabled = true;
    form.querySelector("input").disabled = true;
  });
}

function renderCalculator(calculatorId, mountElement) {
  if (!mountElement) return;

  if (calculatorId === "min_wage_calc") {
    mountElement.innerHTML = `
      <section class="calculator">
        <h3>Minimum Wage Impact Estimator</h3>
        <div class="calc-field">
          <label for="current-wage">Current hourly wage: <strong id="wage-value">$11.00</strong></label>
          <input id="current-wage" type="range" min="11" max="20" step="0.25" value="11">
        </div>
        <div class="calc-field">
          <label for="hours-worked">Hours worked per week: <strong id="hours-value">40</strong></label>
          <input id="hours-worked" type="range" min="10" max="40" step="1" value="40">
        </div>
        <div class="calc-output" aria-live="polite">
          <div class="output-box">Weekly change<strong id="weekly-change">$160.00</strong></div>
          <div class="output-box">Monthly change<strong id="monthly-change">$693.33</strong></div>
          <div class="output-box">Annual change<strong id="annual-change">$8,320.00</strong></div>
        </div>
        <div class="output-box" style="margin-top:8px">Estimated employer payroll tax impact (7.65%)<strong id="payroll-impact">$636.48</strong></div>
        <p class="disclaimer">Educational estimate only: compares your current wage against a $15.00/hr floor across 52 weeks. Excludes taxes, tips, overtime, and exemptions.</p>
      </section>`;

    const wageInput = mountElement.querySelector("#current-wage");
    const hoursInput = mountElement.querySelector("#hours-worked");
    const update = () => {
      const wage = Number(wageInput.value);
      const hours = Number(hoursInput.value);
      const increase = Math.max(0, 15 - wage);
      const weekly = increase * hours;
      const annual = weekly * 52;
      mountElement.querySelector("#wage-value").textContent = `$${wage.toFixed(2)}`;
      mountElement.querySelector("#hours-value").textContent = String(hours);
      mountElement.querySelector("#weekly-change").textContent = money(weekly);
      mountElement.querySelector("#monthly-change").textContent = money(annual / 12);
      mountElement.querySelector("#annual-change").textContent = money(annual);
      mountElement.querySelector("#payroll-impact").textContent = money(annual * 0.0765);
    };
    wageInput.addEventListener("input", update);
    hoursInput.addEventListener("input", update);
    update();
  }

  if (calculatorId === "income_tax_calc") {
    mountElement.innerHTML = `
      <section class="calculator">
        <h3>State Income Tax Change Estimator</h3>
        <div class="calc-field">
          <label for="taxable-income">Annual taxable income ($)</label>
          <input id="taxable-income" type="number" min="0" max="1000000" step="1000" value="75000">
        </div>
        <div class="calc-field">
          <label for="filing-status">Filing status</label>
          <select id="filing-status"><option>Single</option><option>Married Filing Jointly</option></select>
        </div>
        <div class="calc-output" aria-live="polite">
          <div class="output-box">Current top-rate tax (3.9%)<strong id="current-tax">$—</strong></div>
          <div class="output-box">Proposed tax (3.4%)<strong id="proposed-tax">$—</strong></div>
          <div class="output-box">Estimated annual savings<strong id="tax-savings">$—</strong></div>
        </div>
        <p class="disclaimer">Educational model only: compares Arkansas's current 3.9% top rate against an illustrative 3.4% proposal, factoring in a $2,340 single / $4,680 joint standard deduction.</p>
      </section>`;

    const incomeInput = mountElement.querySelector("#taxable-income");
    const statusInput = mountElement.querySelector("#filing-status");
    const update = () => {
      const raw = Number(incomeInput.value);
      const income = Number.isFinite(raw) ? Math.max(0, Math.min(2000000, raw)) : 0;
      const deduction = statusInput.value === "Single" ? 2340 : 4680;
      const taxable = Math.max(0, income - deduction);
      const currentTax = taxable * 0.039;
      const proposedTax = taxable * 0.034;
      mountElement.querySelector("#current-tax").textContent = money(currentTax);
      mountElement.querySelector("#proposed-tax").textContent = money(proposedTax);
      mountElement.querySelector("#tax-savings").textContent = money(currentTax - proposedTax);
    };
    incomeInput.addEventListener("input", update);
    incomeInput.addEventListener("blur", () => {
      if (!incomeInput.value || Number(incomeInput.value) < 0) {
        incomeInput.value = "0";
        update();
      }
    });
    statusInput.addEventListener("change", update);
    update();
  }
}

function money(value) {
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 }).format(value);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[character]);
}

function escapeAttribute(value) {
  return escapeHtml(value).replace(/`/g, "&#96;");
}

loadBills();