/* CommercePulse E-Commerce Analytics Dashboard */
(() => {
  "use strict";

  const PALETTE = {
    indigo: "#4f46e5",
    indigoSoft: "rgba(79, 70, 229, 0.14)",
    teal: "#0d9488",
    tealSoft: "rgba(13, 148, 136, 0.16)",
    emerald: "#10b981",
    emeraldSoft: "rgba(16, 185, 129, 0.16)",
    amber: "#f59e0b",
    rose: "#f43f5e",
    sky: "#0ea5e9",
    violet: "#8b5cf6",
    slate: "#64748b",
  };

  const PAGE = document.body.dataset.page || "overview";

  const state = {
    trendMode: "monthly",
    cityMode: "top10",
    productMetric: "profit",
    monthlyCache: [],
    yearlyCache: [],
    cityCache: [],
    allProductsCache: [],
    productCategories: {},
    allProductsList: [],
    ordersPage: 1,
    ordersPageSize: 15,
    ordersSearch: "",
    ordersSortBy: "order_date",
    ordersSortDir: "desc",
    productSearch: "",
    charts: {},
    activeRequests: 0,
  };

  // ==================== Formatters ====================
  const inrFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  });

  const inrExactFormatter = new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  });

  const intFormatter = new Intl.NumberFormat("en-IN");

  function fmtINR(val, exact = false) {
    const n = Number(val || 0);
    return exact ? inrExactFormatter.format(n) : inrFormatter.format(n);
  }

  function fmtCompactINR(val) {
    const n = Number(val || 0);
    const abs = Math.abs(n);
    if (abs >= 1e7) return `₹${(n / 1e7).toFixed(2)} Cr`;
    if (abs >= 1e5) return `₹${(n / 1e5).toFixed(2)} L`;
    if (abs >= 1e3) return `₹${(n / 1e3).toFixed(1)}K`;
    return fmtINR(n);
  }

  function fmtInt(val) {
    return intFormatter.format(Math.round(Number(val || 0)));
  }

  function fmtPct(val) {
    return `${Number(val || 0).toFixed(1)}%`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function setText(id, value, title = null) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = value;
    if (title !== null) el.title = title;
  }

  function statusBadge(status) {
    const map = {
      Delivered: "badge-green",
      Paid: "badge-green",
      Shipped: "badge-blue",
      Processing: "badge-amber",
      Pending: "badge-amber",
      Cancelled: "badge-red",
      Failed: "badge-red",
      Returned: "badge-indigo",
      Refunded: "badge-indigo",
    };
    return `<span class="badge ${map[status] || "badge-gray"}">${escapeHtml(status)}</span>`;
  }

  // ==================== Loading & Error UI ====================
  function beginLoading() {
    state.activeRequests++;
    const bar = document.getElementById("loadingBar");
    const inline = document.getElementById("loadingIndicator");
    if (bar) bar.classList.add("active");
    if (inline) inline.classList.remove("hidden");
  }

  function endLoading() {
    state.activeRequests = Math.max(0, state.activeRequests - 1);
    if (state.activeRequests === 0) {
      const bar = document.getElementById("loadingBar");
      const inline = document.getElementById("loadingIndicator");
      if (bar) bar.classList.remove("active");
      if (inline) inline.classList.add("hidden");
    }
  }

  function showError(msg) {
    const banner = document.getElementById("errorBanner");
    const text = document.getElementById("errorBannerText");
    if (!banner || !text) return;
    text.textContent = msg;
    banner.classList.remove("hidden");
  }

  function hideError() {
    const banner = document.getElementById("errorBanner");
    if (banner) banner.classList.add("hidden");
  }

  // ==================== Filter State ====================
  function getFilterBarExists() {
    return Boolean(document.getElementById("filterCategory"));
  }

  function getFilterParams() {
    const params = new URLSearchParams();
    if (!getFilterBarExists()) {
      return window.location.search.replace(/^\?/, "");
    }

    const mapping = [
      ["filterCategory", "category"],
      ["filterProduct", "product"],
      ["filterCity", "city"],
      ["filterPayment", "payment_method"],
      ["filterStatus", "order_status"],
      ["filterYear", "year"],
      ["filterStartDate", "start_date"],
      ["filterEndDate", "end_date"],
    ];

    let activeCount = 0;
    mapping.forEach(([elId, key]) => {
      const el = document.getElementById(elId);
      if (!el) return;
      const val = (el.value || "").trim();
      if (val && val !== "all") {
        params.set(key, val);
        activeCount++;
      }
    });

    const badge = document.getElementById("activeFilterCount");
    if (badge) {
      if (activeCount > 0) {
        badge.textContent = `${activeCount} filter${activeCount > 1 ? "s" : ""} active`;
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }
    }

    const qs = params.toString();

    // Sync CSV export button and sidebar links with active filters
    const exportBtn = document.getElementById("exportCsvBtn");
    if (exportBtn) {
      exportBtn.href = qs ? `/api/orders/export?${qs}` : "/api/orders/export";
    }

    document.querySelectorAll(".nav-item[href]").forEach((link) => {
      const basePath = link.getAttribute("href").split("?")[0];
      link.setAttribute("href", qs && basePath !== "/powerbi" && basePath !== "/about" ? `${basePath}?${qs}` : basePath);
    });

    // Update URL cleanly without reloading
    const newUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    if (window.location.pathname + window.location.search !== newUrl) {
      window.history.replaceState({}, "", newUrl);
    }

    return qs;
  }

  function applyUrlParamsToFilters() {
    if (!getFilterBarExists()) return;
    const urlParams = new URLSearchParams(window.location.search);
    const map = [
      ["category", "filterCategory"],
      ["product", "filterProduct"],
      ["city", "filterCity"],
      ["payment_method", "filterPayment"],
      ["order_status", "filterStatus"],
      ["year", "filterYear"],
      ["start_date", "filterStartDate"],
      ["end_date", "filterEndDate"],
    ];
    map.forEach(([key, elId]) => {
      const val = urlParams.get(key);
      const el = document.getElementById(elId);
      if (val && el) {
        if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === val)) {
          return;
        }
        el.value = val;
      }
    });
  }

  function syncProductDropdownForCategory() {
    const catEl = document.getElementById("filterCategory");
    const prodEl = document.getElementById("filterProduct");
    if (!catEl || !prodEl) return;

    const selectedCat = catEl.value;
    const currentProd = prodEl.value;
    const filteredProducts =
      selectedCat && selectedCat !== "all"
        ? state.allProductsList.filter((p) => state.productCategories[p] === selectedCat)
        : state.allProductsList;

    prodEl.innerHTML = `<option value="all">All Products</option>`;
    filteredProducts.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p;
      opt.textContent = p;
      prodEl.appendChild(opt);
    });

    if (filteredProducts.includes(currentProd)) {
      prodEl.value = currentProd;
    } else {
      prodEl.value = "all";
    }
  }

  // ==================== HTTP & Chart Helpers ====================
  async function apiGet(url) {
    beginLoading();
    try {
      const resp = await fetch(url, { headers: { Accept: "application/json" } });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || `Request failed (${resp.status})`);
      }
      return data;
    } finally {
      endLoading();
    }
  }

  function upsertChart(id, config) {
    const canvas = document.getElementById(id);
    if (!canvas || typeof Chart === "undefined") return;
    if (state.charts[id]) {
      state.charts[id].destroy();
    }
    state.charts[id] = new Chart(canvas, config);
  }

  function configureChartDefaults() {
    if (typeof Chart === "undefined") return;
    Chart.defaults.font.family = '"Inter", "Segoe UI", system-ui, sans-serif';
    Chart.defaults.font.size = 12;
    Chart.defaults.color = "#64748b";
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.boxWidth = 8;
    Chart.defaults.plugins.legend.labels.padding = 14;
    Chart.defaults.plugins.tooltip.backgroundColor = "#0f172a";
    Chart.defaults.plugins.tooltip.titleColor = "#f8fafc";
    Chart.defaults.plugins.tooltip.bodyColor = "#e2e8f0";
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
  }

  function closeMobileSidebar() {
    const sb = document.getElementById("sidebar");
    const bd = document.getElementById("sidebarBackdrop");
    if (sb) sb.classList.remove("open");
    if (bd) bd.classList.remove("visible");
  }

  // ==================== Health & Filter Options ====================
  async function loadHealth() {
    const badge = document.getElementById("dbStatusBadge");
    const text = document.getElementById("dbStatusText");
    try {
      const info = await apiGet("/api/health");
      if (badge) badge.className = "status-pill status-ok";
      if (text) text.textContent = `SQL Live • ${fmtInt(info.row_count)} rows`;
      setText("sidebarDbMeta", `${info.database}.${info.table}`);
      setText("sidebarDriverMeta", `${info.hosting_mode} • ${info.auth_mode}`);
      if (info.cache_loaded_at) {
        const dt = new Date(info.cache_loaded_at);
        setText("footerSyncInfo", `Cached at ${dt.toLocaleTimeString()} • ${fmtInt(info.row_count)} rows`);
      } else {
        setText("footerSyncInfo", `Connected to ${info.database} (${fmtInt(info.row_count)} rows)`);
      }
    } catch (err) {
      if (badge) badge.className = "status-pill status-error";
      if (text) text.textContent = "SQL Offline";
      setText("sidebarDbMeta", "Connection error");
      showError(`Database connection failed: ${err.message}`);
    }
  }

  async function loadFilterOptions() {
    if (!getFilterBarExists()) return;
    const data = await apiGet("/api/filters");
    state.allProductsList = data.products || [];
    state.productCategories = data.product_categories || {};

    const fillSelect = (id, values, defaultLabel) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.innerHTML = `<option value="all">${defaultLabel}</option>`;
      values.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = String(v);
        opt.textContent = String(v);
        el.appendChild(opt);
      });
    };

    fillSelect("filterCategory", data.categories || [], "All Categories");
    fillSelect("filterProduct", state.allProductsList, "All Products");
    fillSelect("filterCity", data.cities || [], "All Cities");
    fillSelect("filterPayment", data.payment_methods || [], "All Methods");
    fillSelect("filterStatus", data.order_statuses || [], "All Statuses");
    fillSelect("filterYear", data.years || [], "All Years");

    const startEl = document.getElementById("filterStartDate");
    const endEl = document.getElementById("filterEndDate");
    if (data.min_date && startEl && endEl) {
      startEl.min = data.min_date;
      endEl.min = data.min_date;
    }
    if (data.max_date && startEl && endEl) {
      startEl.max = data.max_date;
      endEl.max = data.max_date;
    }

    applyUrlParamsToFilters();
    syncProductDropdownForCategory();
    applyUrlParamsToFilters();
  }

  // ==================== Shared Chart Renderers ====================
  function renderOverviewKPIs(kpi) {
    setText("kpiTotalRevenue", fmtCompactINR(kpi.total_revenue), fmtINR(kpi.total_revenue, true));
    setText("kpiRevenueRate", `${Number(kpi.revenue_realization_pct || 0).toFixed(1)}% realized`);

    setText("kpiTotalProfit", fmtCompactINR(kpi.total_profit), fmtINR(kpi.total_profit, true));
    setText("kpiProfitMargin", fmtPct(kpi.profit_margin_pct), `Net profit margin: ${fmtPct(kpi.profit_margin_pct)}`);

    setText("kpiTotalSales", fmtCompactINR(kpi.total_sales), fmtINR(kpi.total_sales, true));
    setText("kpiTotalQty", `${fmtInt(kpi.total_quantity)} units`);

    setText("kpiTotalOrders", fmtInt(kpi.total_orders));
    setText("kpiDeliveredOrders", `${fmtInt(kpi.delivered_orders)} delivered`);
    setText("kpiReturnRate", `${fmtPct(kpi.return_cancel_rate_pct)} ret/can`);

    setText("kpiUniqueCustomers", fmtInt(kpi.unique_customers));
    setText("kpiOrdersPerCustomer", `${Number(kpi.orders_per_customer || 0).toFixed(2)} avg`);

    setText("kpiAOV", fmtINR(kpi.average_order_value), fmtINR(kpi.average_order_value, true));
  }

  function renderMonthlyCharts() {
    const isMonthly = state.trendMode === "monthly";
    const rows = isMonthly ? state.monthlyCache : state.yearlyCache;
    const labels = rows.map((r) => (isMonthly ? r.month : String(r.year)));

    upsertChart("monthlyRevenueChart", {
      type: isMonthly ? "line" : "bar",
      data: {
        labels,
        datasets: [
          {
            label: "Revenue",
            data: rows.map((r) => r.revenue),
            borderColor: PALETTE.teal,
            backgroundColor: isMonthly ? PALETTE.tealSoft : PALETTE.teal,
            borderWidth: 2.2,
            fill: isMonthly,
            tension: 0.3,
            borderRadius: isMonthly ? 0 : 6,
            pointRadius: isMonthly ? 2.5 : 0,
            pointHoverRadius: 5,
          },
          {
            label: "Gross Sales",
            data: rows.map((r) => r.sales),
            borderColor: PALETTE.indigo,
            backgroundColor: PALETTE.indigoSoft,
            borderWidth: 1.8,
            borderDash: isMonthly ? [4, 4] : [],
            fill: false,
            tension: 0.3,
            pointRadius: isMonthly ? 1.5 : 0,
            type: "line",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: {
            callbacks: {
              label: (ctx) => `${ctx.dataset.label}: ${fmtINR(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: isMonthly ? 12 : 8 } },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
        },
      },
    });

    upsertChart("monthlyProfitChart", {
      data: {
        labels,
        datasets: [
          {
            type: "bar",
            label: "Profit",
            data: rows.map((r) => r.profit),
            backgroundColor: PALETTE.emerald,
            borderRadius: 4,
            yAxisID: "y",
          },
          {
            type: "line",
            label: "Margin %",
            data: rows.map((r) => r.profit_margin_pct),
            borderColor: PALETTE.violet,
            backgroundColor: PALETTE.violet,
            borderWidth: 2,
            tension: 0.3,
            pointRadius: isMonthly ? 2 : 4,
            yAxisID: "y1",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: {
            callbacks: {
              label: (ctx) =>
                ctx.dataset.yAxisID === "y1"
                  ? `${ctx.dataset.label}: ${fmtPct(ctx.parsed.y)}`
                  : `${ctx.dataset.label}: ${fmtINR(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { maxTicksLimit: isMonthly ? 12 : 8 } },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
          y1: {
            position: "right",
            beginAtZero: true,
            grid: { drawOnChartArea: false },
            ticks: { callback: (v) => `${v}%` },
          },
        },
      },
    });
  }

  function renderCategorySales(rows) {
    upsertChart("categorySalesChart", {
      type: "bar",
      data: {
        labels: rows.map((r) => r.category),
        datasets: [
          { label: "Sales", data: rows.map((r) => r.sales), backgroundColor: PALETTE.indigo, borderRadius: 5 },
          { label: "Revenue", data: rows.map((r) => r.revenue), backgroundColor: PALETTE.teal, borderRadius: 5 },
          { label: "Profit", data: rows.map((r) => r.profit), backgroundColor: PALETTE.emerald, borderRadius: 5 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: {
            callbacks: { label: (ctx) => `${ctx.dataset.label}: ${fmtINR(ctx.parsed.y)}` },
          },
        },
        scales: {
          x: { grid: { display: false } },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
        },
      },
    });
  }

  function renderCityRevenue() {
    const rows =
      state.cityMode === "top10" ? state.cityCache.slice(0, 10) : state.cityCache;

    upsertChart("cityRevenueChart", {
      type: "bar",
      data: {
        labels: rows.map((r) => r.city),
        datasets: [
          {
            label: "Revenue",
            data: rows.map((r) => r.revenue),
            backgroundColor: PALETTE.sky,
            borderRadius: 5,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const row = rows[ctx.dataIndex];
                return `Revenue: ${fmtINR(row.revenue)} • ${fmtInt(row.orders)} orders (${fmtPct(row.profit_margin_pct)} margin)`;
              },
            },
          },
        },
        scales: {
          x: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
          y: {
            grid: { display: false },
            ticks: { autoSkip: false, font: { size: state.cityMode === "all" ? 10 : 12 } },
          },
        },
      },
    });
  }

  function renderOrderStatus(rows) {
    const statusColorMap = {
      Delivered: PALETTE.emerald,
      Shipped: PALETTE.sky,
      Processing: PALETTE.amber,
      Cancelled: PALETTE.rose,
      Returned: PALETTE.violet,
    };

    upsertChart("orderStatusChart", {
      type: "doughnut",
      data: {
        labels: rows.map((r) => r.order_status),
        datasets: [
          {
            data: rows.map((r) => r.orders),
            backgroundColor: rows.map((r) => statusColorMap[r.order_status] || PALETTE.slate),
            borderWidth: 2,
            borderColor: "#ffffff",
            hoverOffset: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "62%",
        plugins: {
          legend: { position: "right" },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const row = rows[ctx.dataIndex];
                return `${row.order_status}: ${fmtInt(row.orders)} (${fmtPct(row.order_share_pct)})`;
              },
            },
          },
        },
      },
    });

    const tbody = document.querySelector("#orderStatusTable tbody");
    if (tbody) {
      tbody.innerHTML = rows.length
        ? rows
            .map(
              (r) => `
            <tr>
              <td>${statusBadge(r.order_status)}</td>
              <td class="num">${fmtInt(r.orders)}</td>
              <td class="num">${fmtPct(r.order_share_pct)}</td>
              <td class="num">${fmtINR(r.sales)}</td>
              <td class="num">${fmtINR(r.revenue)}</td>
              <td class="num">${fmtINR(r.profit)}</td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="6" style="text-align:center;color:#64748b;">No matching data.</td></tr>`;
    }
  }

  function renderPaymentAnalysis(payload) {
    const methods = payload.data || [];
    const statuses = payload.payment_status || [];

    upsertChart("paymentMethodChart", {
      type: "bar",
      data: {
        labels: methods.map((r) => r.payment_method),
        datasets: [
          {
            label: "Orders",
            data: methods.map((r) => r.orders),
            backgroundColor: [
              PALETTE.indigo,
              PALETTE.teal,
              PALETTE.sky,
              PALETTE.amber,
              PALETTE.violet,
              PALETTE.emerald,
            ],
            borderRadius: 6,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const r = methods[ctx.dataIndex];
                return `${fmtInt(r.orders)} orders (${fmtPct(r.order_share_pct)}) • ${fmtINR(r.revenue)}`;
              },
            },
          },
        },
        scales: {
          x: { beginAtZero: true, grid: { color: "#eef2f6" } },
          y: { grid: { display: false } },
        },
      },
    });

    const payStatusColors = {
      Paid: PALETTE.emerald,
      Pending: PALETTE.amber,
      Refunded: PALETTE.violet,
      Failed: PALETTE.rose,
    };

    upsertChart("paymentStatusChart", {
      type: "doughnut",
      data: {
        labels: statuses.map((r) => r.payment_status),
        datasets: [
          {
            data: statuses.map((r) => r.orders),
            backgroundColor: statuses.map((r) => payStatusColors[r.payment_status] || PALETTE.slate),
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "60%",
        plugins: {
          legend: { position: "right" },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const r = statuses[ctx.dataIndex];
                return `${r.payment_status}: ${fmtInt(r.orders)} (${fmtPct(r.order_share_pct)})`;
              },
            },
          },
        },
      },
    });

    const tbody = document.querySelector("#paymentMethodTable tbody");
    if (tbody) {
      tbody.innerHTML = methods.length
        ? methods
            .map(
              (r) => `
            <tr>
              <td><strong>${escapeHtml(r.payment_method)}</strong></td>
              <td class="num">${fmtInt(r.orders)}</td>
              <td class="num">${fmtPct(r.order_share_pct)}</td>
              <td class="num">${fmtINR(r.sales)}</td>
              <td class="num">${fmtINR(r.revenue)}</td>
              <td class="num">${fmtINR(r.profit)}</td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="6" style="text-align:center;color:#64748b;">No matching data.</td></tr>`;
    }
  }

  // ==================== Products Page Renderers ====================
  function renderTopProductsChart() {
    const metric = state.productMetric;
    const sorted = [...state.allProductsCache]
      .sort((a, b) => Number(b[metric]) - Number(a[metric]))
      .slice(0, 10);

    const colorMap = {
      profit: PALETTE.emerald,
      revenue: PALETTE.teal,
      sales: PALETTE.indigo,
    };
    const labelMap = {
      profit: "Profit",
      revenue: "Revenue",
      sales: "Sales",
    };

    upsertChart("topProductsChart", {
      type: "bar",
      data: {
        labels: sorted.map((p) => `${p.product} (${p.category})`),
        datasets: [
          {
            label: labelMap[metric],
            data: sorted.map((p) => p[metric]),
            backgroundColor: colorMap[metric],
            borderRadius: 5,
          },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const p = sorted[ctx.dataIndex];
                return `${labelMap[metric]}: ${fmtINR(p[metric])} • ${fmtInt(p.quantity)} units (${fmtPct(p.profit_margin_pct)} margin)`;
              },
            },
          },
        },
        scales: {
          x: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
          y: { grid: { display: false }, ticks: { autoSkip: false } },
        },
      },
    });
  }

  function renderAllProductsTable() {
    const tbody = document.querySelector("#allProductsTable tbody");
    if (!tbody) return;
    const q = state.productSearch.toLowerCase();
    const rows = q
      ? state.allProductsCache.filter(
          (p) =>
            p.product.toLowerCase().includes(q) ||
            p.category.toLowerCase().includes(q)
        )
      : state.allProductsCache;

    tbody.innerHTML = rows.length
      ? rows
          .map(
            (p) => `
          <tr>
            <td><strong>${escapeHtml(p.product)}</strong></td>
            <td>${escapeHtml(p.category)}</td>
            <td class="num">${fmtInt(p.orders)}</td>
            <td class="num">${fmtInt(p.quantity)}</td>
            <td class="num">${fmtINR(p.sales)}</td>
            <td class="num">${fmtINR(p.revenue)}</td>
            <td class="num">${fmtINR(p.profit)}</td>
            <td class="num"><span class="badge badge-green">${fmtPct(p.profit_margin_pct)}</span></td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="8" style="text-align:center;color:#64748b;padding:18px;">No matching products found.</td></tr>`;
  }

  function renderProductsPage(summary, categoryRes, productsRes) {
    setText("prodKpiRevenue", fmtCompactINR(summary.total_revenue), fmtINR(summary.total_revenue, true));
    setText("prodKpiProfit", fmtCompactINR(summary.total_profit), fmtINR(summary.total_profit, true));
    setText("prodKpiMargin", fmtPct(summary.profit_margin_pct));
    setText("prodKpiUnits", fmtInt(summary.total_quantity));

    const categories = categoryRes.data || [];
    state.allProductsCache = productsRes.all_products || productsRes.data || [];
    setText("prodKpiCount", `${fmtInt(state.allProductsCache.length)} active products`);

    const sortedMargin = [...categories].sort((a, b) => b.profit_margin_pct - a.profit_margin_pct);
    upsertChart("categoryMarginChart", {
      type: "bar",
      data: {
        labels: sortedMargin.map((r) => r.category),
        datasets: [
          {
            label: "Profit Margin %",
            data: sortedMargin.map((r) => r.profit_margin_pct),
            backgroundColor: [
              PALETTE.emerald,
              PALETTE.teal,
              PALETTE.indigo,
              PALETTE.sky,
              PALETTE.violet,
              PALETTE.amber,
            ],
            borderRadius: 6,
            maxBarThickness: 44,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: { label: (ctx) => `Margin: ${fmtPct(ctx.parsed.y)}` },
          },
        },
        scales: {
          x: { grid: { display: false } },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => `${v}%` },
          },
        },
      },
    });

    const discounts = productsRes.discount_impact || [];
    upsertChart("discountImpactChart", {
      data: {
        labels: discounts.map((d) => d.discount),
        datasets: [
          {
            type: "bar",
            label: "Total Sales",
            data: discounts.map((d) => d.sales),
            backgroundColor: PALETTE.indigo,
            borderRadius: 5,
            yAxisID: "y",
          },
          {
            type: "line",
            label: "Profit Margin %",
            data: discounts.map((d) => d.profit_margin_pct),
            borderColor: PALETTE.rose,
            backgroundColor: PALETTE.rose,
            borderWidth: 2.5,
            tension: 0.25,
            yAxisID: "y1",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: {
            callbacks: {
              label: (ctx) =>
                ctx.dataset.yAxisID === "y1"
                  ? `${ctx.dataset.label}: ${fmtPct(ctx.parsed.y)}`
                  : `${ctx.dataset.label}: ${fmtINR(ctx.parsed.y)}`,
            },
          },
        },
        scales: {
          x: { grid: { display: false } },
          y: {
            beginAtZero: true,
            grid: { color: "#eef2f6" },
            ticks: { callback: (v) => fmtCompactINR(v) },
          },
          y1: {
            position: "right",
            beginAtZero: true,
            grid: { drawOnChartArea: false },
            ticks: { callback: (v) => `${v}%` },
          },
        },
      },
    });

    renderTopProductsChart();
    renderAllProductsTable();

    const tbody = document.querySelector("#categorySummaryTable tbody");
    if (tbody) {
      tbody.innerHTML = categories.length
        ? categories
            .map(
              (r) => `
            <tr>
              <td><strong>${escapeHtml(r.category)}</strong></td>
              <td class="num">${fmtInt(r.orders)}</td>
              <td class="num">${fmtInt(r.quantity)}</td>
              <td class="num">${fmtINR(r.sales)}</td>
              <td class="num">${fmtINR(r.revenue)}</td>
              <td class="num">${fmtINR(r.profit)}</td>
              <td class="num"><span class="badge badge-green">${fmtPct(r.profit_margin_pct)}</span></td>
              <td class="num">${fmtPct(r.sales_share_pct)}</td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="8" style="text-align:center;color:#64748b;">No records match the active filters.</td></tr>`;
    }
  }

  // ==================== Orders & Payments Page Renderers ====================
  async function loadOrdersTable() {
    const tbody = document.querySelector("#ordersTable tbody");
    if (!tbody) return;
    const qs = getFilterParams();
    const params = new URLSearchParams(qs);
    params.set("page", String(state.ordersPage));
    params.set("page_size", String(state.ordersPageSize));
    params.set("sort_by", state.ordersSortBy);
    params.set("sort_dir", state.ordersSortDir);
    if (state.ordersSearch) {
      params.set("search", state.ordersSearch);
    }

    const res = await apiGet(`/api/orders?${params.toString()}`);
    tbody.innerHTML = res.data.length
      ? res.data
          .map(
            (r) => `
          <tr>
            <td><strong>${escapeHtml(r.order_id)}</strong></td>
            <td>${escapeHtml(r.order_date)}</td>
            <td>${escapeHtml(r.customer_id)}</td>
            <td>${escapeHtml(r.product)}</td>
            <td>${escapeHtml(r.category)}</td>
            <td>${escapeHtml(r.city)}</td>
            <td class="num">${fmtInt(r.quantity)}</td>
            <td class="num">${fmtINR(r.sales_amount, true)}</td>
            <td class="num">${fmtINR(r.profit, true)}</td>
            <td>${escapeHtml(r.payment_method)}</td>
            <td>${statusBadge(r.payment_status)}</td>
            <td>${statusBadge(r.order_status)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="12" style="text-align:center;color:#64748b;padding:18px;">No matching orders found.</td></tr>`;

    setText("ordersCountText", `${fmtInt(res.total)} matching SQL Server orders`);
    setText("paginationInfo", `Page ${res.page} of ${res.total_pages}`);
    const prev = document.getElementById("prevPageBtn");
    const next = document.getElementById("nextPageBtn");
    if (prev) prev.disabled = res.page <= 1;
    if (next) next.disabled = res.page >= res.total_pages;
  }

  function renderCustomersSection(summary, customersRes) {
    setText("ordKpiOrders", fmtInt(summary.total_orders));
    setText("ordKpiDelivered", `${fmtInt(summary.delivered_orders)} delivered`);
    setText("ordKpiCustomers", fmtInt(customersRes.unique_customers));
    setText("ordKpiRepeatRate", `${fmtPct(customersRes.repeat_rate_pct)} repeat buyers`);
    setText("ordKpiAOV", fmtINR(summary.average_order_value), fmtINR(summary.average_order_value, true));
    setText("ordKpiRevPerCust", fmtINR(customersRes.avg_revenue_per_customer));
    setText("ordKpiOpc", `${Number(customersRes.orders_per_customer || 0).toFixed(2)} orders/customer`);

    const tbody = document.querySelector("#topCustomersTable tbody");
    if (tbody) {
      const list = customersRes.top_customers || [];
      tbody.innerHTML = list.length
        ? list
            .map(
              (c) => `
            <tr>
              <td><strong>${escapeHtml(c.customer_id)}</strong></td>
              <td class="num">${fmtInt(c.orders)}</td>
              <td class="num">${fmtInt(c.quantity)}</td>
              <td class="num">${fmtINR(c.sales)}</td>
              <td class="num">${fmtINR(c.revenue)}</td>
              <td class="num">${fmtINR(c.profit)}</td>
            </tr>`
            )
            .join("")
        : `<tr><td colspan="6" style="text-align:center;color:#64748b;">No matching customers.</td></tr>`;
    }
  }

  // ==================== Page Data Loaders ====================
  async function loadPageData() {
    hideError();
    const qs = getFilterParams();
    const suffix = qs ? `?${qs}` : "";

    try {
      if (PAGE === "overview") {
        const [summary, monthly, category, city, payments, orderStatus] =
          await Promise.all([
            apiGet(`/api/summary${suffix}`),
            apiGet(`/api/monthly-sales${suffix}`),
            apiGet(`/api/category-sales${suffix}`),
            apiGet(`/api/city-sales${suffix}`),
            apiGet(`/api/payment-analysis${suffix}`),
            apiGet(`/api/order-status${suffix}`),
          ]);
        renderOverviewKPIs(summary);
        state.monthlyCache = monthly.data || [];
        state.yearlyCache = monthly.yearly || [];
        renderMonthlyCharts();
        renderCategorySales(category.data || []);
        state.cityCache = city.data || [];
        renderCityRevenue();
        renderPaymentAnalysis(payments);
        renderOrderStatus(orderStatus.data || []);
      } else if (PAGE === "products") {
        const [summary, category, products] = await Promise.all([
          apiGet(`/api/summary${suffix}`),
          apiGet(`/api/category-sales${suffix}`),
          apiGet(`/api/top-products${suffix}${qs ? "&" : "?"}limit=50`),
        ]);
        renderProductsPage(summary, category, products);
      } else if (PAGE === "orders") {
        const [summary, customers, payments, orderStatus] = await Promise.all([
          apiGet(`/api/summary${suffix}`),
          apiGet(`/api/customers${suffix}`),
          apiGet(`/api/payment-analysis${suffix}`),
          apiGet(`/api/order-status${suffix}`),
        ]);
        renderCustomersSection(summary, customers);
        renderPaymentAnalysis(payments);
        renderOrderStatus(orderStatus.data || []);
        await loadOrdersTable();
      }
    } catch (err) {
      showError(`Error loading analytics data: ${err.message}`);
    }
  }

  // ==================== Event Bindings ====================
  function bindEvents() {
    const menuBtn = document.getElementById("menuToggleBtn");
    if (menuBtn) {
      menuBtn.addEventListener("click", () => {
        document.getElementById("sidebar").classList.add("open");
        document.getElementById("sidebarBackdrop").classList.add("visible");
      });
    }

    const backdrop = document.getElementById("sidebarBackdrop");
    if (backdrop) backdrop.addEventListener("click", closeMobileSidebar);

    const dismissErr = document.getElementById("dismissErrorBtn");
    if (dismissErr) dismissErr.addEventListener("click", hideError);

    const refreshBtn = document.getElementById("refreshBtn");
    if (refreshBtn) {
      refreshBtn.addEventListener("click", async () => {
        refreshBtn.classList.add("spinning");
        refreshBtn.disabled = true;
        try {
          await apiGet("/api/refresh");
          await loadHealth();
          await loadFilterOptions();
          await loadPageData();
        } catch (err) {
          showError(`Refresh failed: ${err.message}`);
        } finally {
          refreshBtn.classList.remove("spinning");
          refreshBtn.disabled = false;
        }
      });
    }

    // Filter changes
    [
      "filterCategory",
      "filterProduct",
      "filterCity",
      "filterPayment",
      "filterStatus",
      "filterYear",
      "filterStartDate",
      "filterEndDate",
    ].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener("change", () => {
        if (id === "filterCategory") {
          syncProductDropdownForCategory();
        }
        state.ordersPage = 1;
        loadPageData();
      });
    });

    const resetBtn = document.getElementById("resetFiltersBtn");
    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        [
          "filterCategory",
          "filterProduct",
          "filterCity",
          "filterPayment",
          "filterStatus",
          "filterYear",
        ].forEach((id) => {
          const el = document.getElementById(id);
          if (el) el.value = "all";
        });
        ["filterStartDate", "filterEndDate"].forEach((id) => {
          const el = document.getElementById(id);
          if (el) el.value = "";
        });
        syncProductDropdownForCategory();
        state.ordersPage = 1;
        loadPageData();
      });
    }

    // Overview toggles
    const monthlyBtn = document.getElementById("trendMonthlyBtn");
    const yearlyBtn = document.getElementById("trendYearlyBtn");
    if (monthlyBtn && yearlyBtn) {
      monthlyBtn.addEventListener("click", () => {
        state.trendMode = "monthly";
        monthlyBtn.classList.add("active");
        yearlyBtn.classList.remove("active");
        renderMonthlyCharts();
      });
      yearlyBtn.addEventListener("click", () => {
        state.trendMode = "yearly";
        yearlyBtn.classList.add("active");
        monthlyBtn.classList.remove("active");
        renderMonthlyCharts();
      });
    }

    const cityTop10Btn = document.getElementById("cityTop10Btn");
    const cityAllBtn = document.getElementById("cityAllBtn");
    if (cityTop10Btn && cityAllBtn) {
      cityTop10Btn.addEventListener("click", () => {
        state.cityMode = "top10";
        cityTop10Btn.classList.add("active");
        cityAllBtn.classList.remove("active");
        renderCityRevenue();
      });
      cityAllBtn.addEventListener("click", () => {
        state.cityMode = "all";
        cityAllBtn.classList.add("active");
        cityTop10Btn.classList.remove("active");
        renderCityRevenue();
      });
    }

    // Products toggles & search
    const prodProfit = document.getElementById("prodMetricProfitBtn");
    const prodRevenue = document.getElementById("prodMetricRevenueBtn");
    const prodSales = document.getElementById("prodMetricSalesBtn");
    if (prodProfit && prodRevenue && prodSales) {
      const setMetric = (metric, activeBtn) => {
        state.productMetric = metric;
        [prodProfit, prodRevenue, prodSales].forEach((b) => b.classList.remove("active"));
        activeBtn.classList.add("active");
        renderTopProductsChart();
      };
      prodProfit.addEventListener("click", () => setMetric("profit", prodProfit));
      prodRevenue.addEventListener("click", () => setMetric("revenue", prodRevenue));
      prodSales.addEventListener("click", () => setMetric("sales", prodSales));
    }

    const productSearchInput = document.getElementById("productSearchInput");
    if (productSearchInput) {
      productSearchInput.addEventListener("input", (e) => {
        state.productSearch = e.target.value.trim();
        renderAllProductsTable();
      });
    }

    // Orders explorer controls
    const ordersSearch = document.getElementById("ordersSearchInput");
    if (ordersSearch) {
      let timer = null;
      ordersSearch.addEventListener("input", (e) => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          state.ordersSearch = e.target.value.trim();
          state.ordersPage = 1;
          loadOrdersTable().catch((err) => showError(err.message));
        }, 250);
      });
    }

    const ordersSort = document.getElementById("ordersSortSelect");
    if (ordersSort) {
      ordersSort.addEventListener("change", (e) => {
        const [col, dir] = e.target.value.split(":");
        state.ordersSortBy = col || "order_date";
        state.ordersSortDir = dir || "desc";
        state.ordersPage = 1;
        loadOrdersTable().catch((err) => showError(err.message));
      });
    }

    const prevBtn = document.getElementById("prevPageBtn");
    const nextBtn = document.getElementById("nextPageBtn");
    if (prevBtn) {
      prevBtn.addEventListener("click", () => {
        if (state.ordersPage > 1) {
          state.ordersPage--;
          loadOrdersTable().catch((err) => showError(err.message));
        }
      });
    }
    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        state.ordersPage++;
        loadOrdersTable().catch((err) => showError(err.message));
      });
    }
  }

  // ==================== Boot ====================
  document.addEventListener("DOMContentLoaded", async () => {
    configureChartDefaults();
    bindEvents();

    await loadHealth();
    await loadFilterOptions();
    await loadPageData();
  });
})();
