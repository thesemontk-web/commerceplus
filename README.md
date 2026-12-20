# CommercePulse — Public E-Commerce Analytics Web Application

A modern, responsive, full-stack E-Commerce Analytics web application built with **Python**, **Flask**, **Microsoft SQL Server / Azure SQL (`pyodbc` + `pandas`)**, **HTML5/CSS3/JavaScript**, **Chart.js**, and **Power BI** integration — ready to deploy publicly over **HTTPS** with **Docker + Gunicorn** on **Render**.

## Pages Included

| Page | Route | What It Shows |
| --- | --- | --- |
| **Overview** | `/` or `/overview` | 7 core KPIs (Revenue, Profit, Profit Margin, Sales, Orders, Unique Customers, AOV), Monthly Revenue, Monthly Profit, Category-wise Sales, City-wise Revenue, Payment Method & Order Status |
| **Profit & Products** | `/products` | Margin by category, Discount impact tiers, Top 10 Products (Profit/Revenue/Sales toggle), Category summary table & searchable Product table |
| **Orders & Payments** | `/orders` | Repeat customer analytics, Payment status breakdown, Order status financial impact, Top 10 Customers & searchable/sortable/paginated SQL Server Orders Explorer |
| **Power BI Reports** | `/powerbi` | Embedded Power BI report via `POWERBI_PUBLISH_URL`, public-link safety warning & future secure Power BI Embedded checklist |
| **About Project** | `/about` | Verified dataset summary, technology stack, cloud architecture diagram & API catalog |

## Verified SQL Server Dataset (Read-Only)

- **Server (local):** `DESKTOP-TU31M9M\SQLEXPRESS`
- **Database:** `project41`
- **Table:** `dbo.ecommerce`
- **Records:** `15,000` unique orders (`2,985` unique customers, `6` categories, `36` products, `20` cities, `2023-01-01` to `2026-12-20`)
- **Access:** Strictly **read-only** (`readonly=True`, `SELECT` statements only). Existing SQL Server records are never modified, inserted, updated, or deleted.

## Project Structure

```text
ecommerce_analytics_project/
├── app.py                   # Flask app, pages, REST APIs, validation & security headers
├── database.py              # Read-only SQL Server / Azure SQL + parameterized SQL + cache
├── powerbi_embed.py         # Power BI Publish-to-web config + future Embedded scaffold
├── requirements.txt         # Python dependencies (Gunicorn included for Linux cloud)
├── Procfile                 # WSGI production start command
├── Dockerfile               # Debian + ODBC Driver 18 for SQL Server + Gunicorn
├── render.yaml              # Render cloud blueprint (free Docker web service)
├── .env.example             # Environment variable template (safe to commit)
├── .gitignore               # Blocks .env, secrets, backups, and CSV exports
├── .dockerignore            # Keeps Docker image lean and secret-free
├── sql/
│   └── azure_sql_schema.sql # Schema-only DDL for Azure SQL (contains NO data)
├── templates/
│   ├── index.html           # Base responsive layout shell & global filter bar
│   ├── overview.html        # Overview page (7 KPIs + 6 interactive charts)
│   ├── products.html        # Profit & Products page
│   ├── orders.html          # Orders & Payments page
│   ├── powerbi.html         # Power BI Reports page
│   └── about.html           # About Project & API catalog page
└── static/
    ├── css/style.css        # Modern responsive styling
    └── js/
        ├── dashboard.js     # Filters, loading bar, Chart.js renderers & tables
        └── vendor/
            └── chart.umd.min.js
```

## Run Locally (Windows)

```powershell
cd c:\ecommerce_analytics_project
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

## REST API Endpoints

All analytics endpoints support interactive query filters: `category`, `product`, `city`, `year`, `start_date`, `end_date`, `payment_method`, and `order_status`.

- `GET /api/health` — Database connection status & row count
- `GET /api/filters` — Available filter options & date bounds
- `GET /api/summary` (alias `/api/kpis`) — Combined KPI summary
- `GET /api/revenue` (alias `/api/total-revenue`) — Total revenue & monthly revenue series
- `GET /api/profit` (alias `/api/total-profit`) — Total profit, margin % & monthly profit series
- `GET /api/orders` — Searchable, sortable, paginated orders (`?mode=sql` runs a direct parameterized SQL query)
- `GET /api/orders/export` — Download filtered orders as formula-safe CSV
- `GET /api/customers` (alias `/api/unique-customers`) — Customer KPIs & top 10 customers
- `GET /api/city-sales` — City-wise revenue, sales, profit & margin
- `GET /api/category-sales` — Category-wise sales, revenue, profit & share
- `GET /api/monthly-sales` — Monthly & yearly trends
- `GET /api/payment-analysis` (alias `/api/payment-methods`) — Payment methods & statuses
- `GET /api/order-status` — Order status breakdown & financial impact
- `GET /api/top-products` — Product rankings & discount tier impact
- `GET /api/powerbi/config` — Non-secret Power BI embed configuration status
- `POST /api/refresh` — Reload live SQL Server data (with cooldown)

## Connecting Power BI (Demo Mode)

> **Warning:** Power BI *Publish to web* generates a **public** URL viewable by anyone on the internet. Only use it with synthetic or demonstration datasets.

1. In Power BI Service (`https://app.powerbi.com`), open your report.
2. Go to **File → Embed report → Publish to web (public)** and copy the `https://app.powerbi.com/view?...` link.
3. Add `POWERBI_PUBLISH_URL=<your-link>` to your local `.env` file (or in Render's **Environment** settings for your public site).
4. Restart the app and open **Power BI Reports**.

## Deploying Publicly (GitHub → Azure SQL → Render)

> **Important:** Do **not** expose your personal Windows PC or local SQL Server Express directly to the internet. Use a managed cloud database (**Azure SQL Database**) and a cloud web host (**Render**).

### Step 1: Push Source Code to GitHub
1. Create a new repository on [GitHub](https://github.com/new) (e.g., `commercepulse-analytics`).
2. Confirm `.env` is ignored (`.gitignore` already blocks it — never commit passwords or `.env`).
3. Push this folder:
   ```powershell
   git init
   git add .
   git status   # Confirm .env is NOT listed!
   git commit -m "Initial CommercePulse web application"
   git branch -M main
   git remote add origin https://github.com/<your-username>/commercepulse-analytics.git
   git push -u origin main
   ```

### Step 2: Create Azure SQL Database (Cloud Copy)
1. Sign in to the [Azure Portal](https://portal.azure.com) (free tier / Azure SQL Database serverless offer is available for eligible accounts).
2. Create an **Azure SQL Database** named `project41`.
3. Under **Networking**, allow Azure services and temporarily add your current IP so you can create the schema and copy your synthetic/approved dataset.
4. Run `sql/azure_sql_schema.sql` to create the empty `dbo.ecommerce` table and indexes.
5. **After your approval**, copy the 15,000 rows from local `project41.dbo.ecommerce` into Azure SQL (e.g. via SQL Server Management Studio → *Tasks → Import/Export Data* or *Deploy Database to Microsoft Azure SQL Database*).
6. Create a dedicated **read-only SQL user** (`db_datareader` role only) for the public web app.

### Step 3: Deploy Web App to Render (Public HTTPS URL)
1. Sign in to [Render](https://render.com) with your GitHub account.
2. Click **New → Web Service** (or **New → Blueprint** to automatically read `render.yaml`).
3. Choose your `commercepulse-analytics` GitHub repository and **Docker** runtime (automatically installs Microsoft `ODBC Driver 18 for SQL Server` and starts **Gunicorn**).
4. Add these **Environment Variables** in Render:
   - `FLASK_ENV` = `production`
   - `FLASK_DEBUG` = `false`
   - `FORCE_HTTPS` = `true`
   - `TRUST_PROXY` = `true`
   - `SECRET_KEY` = *(click Generate)*
   - `SQL_SERVER` = `<your-server>.database.windows.net`
   - `SQL_PORT` = `1433`
   - `SQL_DATABASE` = `project41`
   - `SQL_TABLE` = `dbo.ecommerce`
   - `SQL_DRIVER` = `ODBC Driver 18 for SQL Server`
   - `SQL_TRUSTED_CONNECTION` = `no`
   - `SQL_ENCRYPT` = `yes`
   - `SQL_TRUST_SERVER_CERTIFICATE` = `no`
   - `SQL_USERNAME` = `<your-readonly-user>`
   - `SQL_PASSWORD` = `<your-strong-password>`
   - `POWERBI_PUBLISH_URL` = *(optional public Power BI embed URL)*
5. Click **Deploy**. Render builds the Docker container, enables automatic **HTTPS**, checks `/api/health`, and gives you a public URL like:
   `https://commercepulse-analytics.onrender.com`

Share that URL with anyone on computers or mobile phones worldwide!
