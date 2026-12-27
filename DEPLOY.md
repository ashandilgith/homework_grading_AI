# Deploying Eskwela for free (Streamlit Community Cloud)

Fixed cost: LKR 0. No Cloud SQL, no Cloud Storage. You pay only for Gemini tokens.

## 1. Create the app
1. Go to https://share.streamlit.io and click **Create app** > **Deploy a public app from GitHub**.
2. Repository: `ashandilgith/homework_grading_AI`, branch: `ui-refresh-dec26` (or `main` once merged), main file: `app.py`.
3. App URL: pick something like `eskwela` or keep `eskwela2` (delete the old app first to reuse its URL).
4. Python version: 3.12. Open **Advanced settings** and paste the secrets below.

## 2. Secrets (paste into Advanced settings > Secrets, fill in your values)
```toml
GEMINI_API_KEY = "paste-your-key-here"
GEMINI_MODEL = "gemini-3.8-flash"        # or gemini-3.1-pro-preview on a paid key
ADMIN_PASS = "choose-a-long-password"
TUTOR_QUOTAS = "DEMO:275000"             # code:token_limit; about 55,000 tokens a paper, so 5 papers = 275000
AVG_TOKENS_PER_PAPER = "55000"
STORE_PAPERS = "0"                       # never keep students' papers
# DATABASE_URL = "postgresql://user:password@host:5432/postgres"   # add before the first paid customer
```
Leave `CONTACT_WHATSAPP` out: the app then tells tutors to message the Eskwela Facebook page.

## 3. Database
- Without `DATABASE_URL` the app uses SQLite on the server. That is fine for demos, but Streamlit
  Cloud wipes the disk when the app restarts, so usage counts (papers left) reset.
- Before the first paid pack, create a free Postgres at https://supabase.com (or https://neon.tech),
  copy its connection string (Supabase: Project settings > Database > Connection string > URI, use the
  "Session pooler" one), and add it as `DATABASE_URL`. The table is created automatically.

## 4. Keep it awake
Free Streamlit apps sleep after a few days without visits. Open the app once a day while running
outreach, or ask Claude to schedule a daily visit.

## Free-tier Gemini key caveat
Keys on the free tier (no billing) have low limits (Gemini 3.8 Flash: 5 requests a minute, 20 a day)
and Google may use the prompts to improve its products. Use a paid key for real students' papers.
