# Startup War Room — Teammate Guide

Welcome to the **Startup War Room**!

Think of this app like a **Shark Tank rehearsal room** on your computer. You pitch a startup idea, and **4 specialized AI critics** immediately investigate your market, competitors, laws, and customers using real public data (**SEC EDGAR**, **U.S. Census County Business Patterns (CBP)**, **Connecticut & Federal statutory guides**, and live web search). Afterward, an **impartial AI Judge** scores your startup's survival odds, and you can **talk back to the critics** in a live Q&A rebuttal.

---

## Which Way Do You Want to Run It?

| Option | Best For | Setup Needed | What Works |
| :--- | :--- | :--- | :--- |
| **Option A: Quick Offline Demo** | Clicking around the UI, viewing sample startups, or presenting without internet/keys | **None** (just double-click a file) | Built-in sample demos (`PrepBox`, `PulseCycle`, `GreenBowl Express`), Judge Verdict, Evidence Vault |
| **Option B: Full Live Mode** | Testing **your own custom startup idea** and asking live **Rebuttal Q&A** questions | **`uv`** *(easiest)* **or** **Python 3.11+** + free **Gemini & Census API keys** | Everything in Option A **plus** live AI research, custom pitches, and interactive rebuttal chat |

---

## Option A: Quick Offline Demo (Zero Setup)

1. Open the `./frontend/` folder inside this project.
2. Double-click `./frontend/war_room_app.html` to open it in Chrome, Edge, or Safari.
3. Make sure the top-right toggle is set to **`📦 Cached`**.
4. Pick a sample startup (`PrepBox`, `PulseCycle`, or `GreenBowl Express`) and click **Run War Room**.

> **Note:** In `📦 Cached` mode, live Rebuttal Q&A and custom pitches are paused because no AI server is running in the background. Switch to Option B whenever you want live AI responses.

---

## Option B: Full Live Mode (Step-by-Step Setup)

Choose **one** of the two setup paths below:
- **Path 1 (Recommended):** Use **`uv`** — a tiny free tool that automatically downloads Python 3.11+ and all required packages for you.
- **Path 2 (Without `uv`):** Use **Python 3.11+** and **`pip`** if you already have Python installed or prefer not to install `uv`.

### Step 1: Set Up Your Environment (One-Time)

#### Path 1: With `uv` (Recommended)
Open your computer's terminal (**PowerShell** on Windows, or **Terminal** on Mac), paste the matching command below, and press **Enter**:

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **Mac / Linux (Terminal):**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

> **Important:** After installing `uv`, **close your terminal window and open a fresh one** so your computer recognizes the `uv` command.

#### Path 2: Without `uv` (Standard Python + `pip`)
Make sure you have **Python 3.11 or newer** installed (download from [python.org](https://www.python.org/downloads/) if needed — on Windows, check **"Add Python to PATH"** during install). Then open your terminal inside this `startup-war-room` folder and install from `./requirements.txt`:

```bash
pip install -r ./requirements.txt
```

*(Optional, recommended if you want to keep these packages isolated in a project folder:)*
- **Windows (PowerShell):**
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1
  pip install -r ./requirements.txt
  ```
- **Mac / Linux (Terminal):**
  ```bash
  python3 -m venv .venv
  source .venv/bin/activate
  pip install -r ./requirements.txt
  ```

### Step 2: Add Your API Keys (Both Required for Live Mode)

Live Mode requires both a free **Google Gemini API key** ([Google AI Studio](https://aistudio.google.com/apikey)) and a free **U.S. Census API key** ([Census Key Signup](https://api.census.gov/data/key_signup.html)):

- **Option 1 — Enter directly in the app (Best when hosted online on Render/Railway):**
  Switch the top-right toggle to **`⚡ Live API`**, click **`🔑 API Keys`** at the top left, paste **both** your `GEMINI_API_KEY` and `CENSUS_API_KEY` (both fields are required—all or nothing), and click **`✓ Save Keys`**. Keys stay only in your browser tab (`sessionStorage`) and are never saved on the server.
- **Option 2 — Save locally in `./.env` (or in your host's Environment Variables):**
  1. Get your free Gemini key at [Google AI Studio](https://aistudio.google.com/apikey) and your free Census key at [api.census.gov](https://api.census.gov/data/key_signup.html).
  2. Create (or open) a file named `./.env` in the root of this `startup-war-room` folder.
  3. Add both keys on their own lines (no quotes or extra spaces):
     ```env
     GEMINI_API_KEY=your_gemini_key_here
     CENSUS_API_KEY=your_census_key_here
     ```
  4. Save `./.env`.

### Step 3: Start the App

1. In your terminal, navigate into this `startup-war-room` folder.
2. Run **one** of these commands depending on the path you chose in Step 1:
   - **With `uv` (Path 1):**
     ```bash
     uv run ./app.py
     ```
     *(On the very first run, `uv` automatically sets up Python 3.11+ and installs `google-genai`, `requests`, and `python-dotenv`.)*
   - **Without `uv` (Path 2 — Standard Python):**
     ```bash
     python ./app.py
     ```
     *(On Mac/Linux, use `python3 ./app.py` if `python` is not recognized. If you created a `.venv` in Step 1, make sure it is activated first.)*
3. Open `http://127.0.0.1:8050` in your browser.
4. Confirm the top-right badge says **SSE Server Connected** and switch the toggle to **`⚡ Live API`**.

### Step 4: Stop the App When You're Done

Click back into your terminal window and press **`Ctrl + C`** to shut down the local server cleanly.

---

## Plain-English Guide to the App & Terms

- **`📦 Cached` / `⚡ Live API`**: **Cached** replays a pre-saved demo instantly without using API credits; **Live API** runs real AI research, custom pitches, and rebuttal Q&A.
- **SSE Server Connected**: "SSE" means *live streaming updates* from the Python server to your browser. Green = connected; offline = only Cached demos are available.
- **4 Critics**: **Competitor** (rivals & pricing), **VC** (unit economics & growth), **Regulator** (federal & CT laws/permits), and **Customer** (real buyer demand).
- **Judge Verdict & Scenarios**: The impartial Judge scores your **Survival Score** and tests what-if risk scenarios.
- **Evidence Vault**: Organizes every collected fact into **`✓ Kept & Rebuttal`**, **`✕ Dropped`**, **`🔎 Raw Research Logs`**, and **`All Collected`**, with **`✓ Why Kept:`** / **`✕ Why Dropped:`** explanations and a **Session** filter.
- **Docked Rebuttal Q&A**: Ask follow-up questions or defend your pitch in `⚡ Live API` mode using **Auto-Route** or specific critic chips (**Competitor**, **VC**, **Regulator**, **Customer**). Replies show **`✨ NEW`** (freshly researched & audited), **`📎 Vault`** (existing verified evidence), or **`🧠 Logic`**.

---

## Visual Walkthrough: How to Use the App

### 1. Enter Your API Keys (Both Required for Live Mode)
Switch to **`⚡ Live API`** (the **`🔑 API Keys`** button appears automatically only in Live mode), click **`🔑 API Keys`**, paste **both** your **`GEMINI_API_KEY`** and **`CENSUS_API_KEY`** (saving is all-or-nothing), and click **`✓ Save Keys`**. The badge updates to **`✓ Browser Keys Ready`** (or shows **`✓ Server Keys Ready`** if `.env` / host environment variables are already configured).

![API Keys modal](./docs/screenshots/01_api_keys_setup.png)

### 2. Pick a Sample Pitch or Customize Your Own
Choose a sample preset or click **`✎ Customize Pitch`** to enter your own startup details, select **`📦 Cached`** or **`⚡ Live API`**, and click **`▶ Run War Room`**.

![Pitch controls and Customize Pitch drawer](./docs/screenshots/02_pitch_and_controls.png)

### 3. Watch the Live War Room Arena
All 4 critics and the Judge stream updates live into the **Activity Ledger**, **Spotlight**, **Survival Meter**, and **Stress Curve**.

![Live War Room Arena](./docs/screenshots/03_live_war_room_arena.png)

### 4. Review the Judge Verdict & Scenarios
Switch to **Judge Verdict & Scenarios** for the plain-English **Judge Consolidator Summary**, **Final Survival Score**, and **Top 3 Fatal Risks & Recommended Fixes**.

![Judge Verdict and Top 3 Risks](./docs/screenshots/04_judge_verdict_scenarios.png)

### 5. Audit Every Source in the Evidence Vault
Open **Evidence Vault** to inspect **`✓ Kept & Rebuttal`**, **`✕ Dropped`**, **`🔎 Raw Research Logs`**, and **`All Collected`** items with explanations and source links.

![Evidence Vault](./docs/screenshots/05_evidence_vault.png)

### 6. Fight Back in Founder Rebuttal Q&A
In **`⚡ Live API`** mode, challenge critics with operational fixes or pivots and watch the Judge update your **Survival Score** live.

![Founder Rebuttal Q&A](./docs/screenshots/06_rebuttal_qa.png)

---

## Project Structure (`src/` Layout)

```text
startup-war-room/
├── README.md                      # This teammate guide
├── app.py                         # Main Python SSE web server (binds 0.0.0.0:$PORT in cloud)
├── Procfile                       # Railway / Procfile start command (`web: python app.py`)
├── render.yaml                    # Render Blueprint (build + start + /api/health)
├── requirements.txt               # Python dependencies for Render / Railway
├── pyproject.toml                 # uv Python project configuration
├── .gitignore                     # Keeps .env and .venv/ out of Git
├── src/
│   └── war_room/
│       ├── __init__.py
│       ├── engine.py              # 4-critic parallel debate engine, Judge & 404-proof URL guard
│       └── logo.svg               # Aegis Prism SVG logo
├── frontend/
│   └── war_room_app.html          # Aegis Prism HTML UI (Live Arena, Verdict Drill-Down, Vault, Rebuttal)
├── data/
│   └── regulations/               # Local CT & federal statutory guides (.md)
├── tests/
│   ├── vc_run_*.json              # Task 08 VC critic test runs
│   └── war_room_report_*.json     # Verified cached demo reports (PrepBox, PulseCycle, GreenBowl)
├── notebooks/                     # Class notebooks (Tasks 05, 08, 11, 12)
└── docs/                          # Critic design spec & UI design inspiration images
```

---

## Troubleshooting Common Hiccups

- **`uv` is not recognized as a command**: Close your terminal window completely and open a new one after installing `uv`.
- **"Rebuttal Q&A is disabled in Cached mode"**: Click **`📦 Cached`** in the top-right corner to switch to **`⚡ Live API`** while `uv run ./app.py` is running.
- **Error saying `GEMINI_API_KEY` is missing**: Click **`🔑 API Keys`** at the top of the app to paste your Gemini key directly in your browser tab, or check that `./.env` has `GEMINI_API_KEY=...` saved with no extra spaces around `=`.
- **Port 8050 is already in use**: Close any other terminal running the app (`Ctrl + C`), then run `uv run ./app.py` again.

---

## Cloud Deployment (Optional)

### Deploy on Render (Free Tier)

1. Push `startup-war-room/` to a GitHub repository.
2. In Render, click **New → Blueprint** (uses `./render.yaml` automatically) or **New → Web Service** and connect your GitHub repo:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python app.py`
   - **Health Check Path:** `/api/health`
3. *(Optional)* Under **Environment → Environment Variables**, add `GEMINI_API_KEY` and `CENSUS_API_KEY` if you want a server-wide default key — or leave them blank and let each visitor enter their own key in the **`🔑 API Keys`** dialog inside the app.
4. Deploy — Render sets `PORT` automatically and serves the UI with live SSE streaming.

### Deploy on Railway

1. Push `startup-war-room/` to GitHub and click **New Project → Deploy from GitHub repo** in Railway.
2. Railway detects `./Procfile` (`web: python app.py`) and `./requirements.txt` automatically.
3. *(Optional)* Add `GEMINI_API_KEY` and `CENSUS_API_KEY` in the **Variables** tab (or let users input keys directly in **`🔑 API Keys`**), then generate a public domain under **Settings → Networking**.
