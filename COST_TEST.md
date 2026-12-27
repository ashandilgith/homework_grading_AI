# Eskwela cost test (GTM step 1, due 29 Dec)

Measures real tokens and LKR per paper on Gemini 3.1 Pro and 3.8 Flash, using the Batch API (half price),
a cached marking scheme and capped thinking. Also compares Pro and Flash marks question by question.

## Run it (Windows, from this folder)
1. `pip install google-genai pypdf python-dotenv`
2. Put your key in a file called `.env` next to this file: `GEMINI_API_KEY=...`
3. Put the 10 student scripts (PDF, one per student) in a folder, e.g. `scripts\`
4. Run:
   `python measure_costs.py --scheme "IAL_AS_MAY_2022_MS_.pdf" --scripts scripts --models gemini-3.1-pro-preview gemini-3.8-flash --thinking 2048`
   Batch jobs usually finish within minutes to a few hours; the script waits and polls.
5. Results: `cost_run\cost_summary.md` and `cost_run\cost_results.csv`. Send the summary to the GTM thread.

Options: `--no-batch` (interactive calls, full price, faster), `--no-cache`, `--thinking 1024` (lower cap).
Uploaded papers and the cache are deleted from Gemini when the run ends. Real student scripts stay private.

## With the free "EskwelaFree" key (AI Studio)
The free tier has no Gemini 3.1 Pro (limit 0) and usually no Batch API, and Google may use free-tier prompts to improve its products.
So on the free key: test Flash only, in normal mode, on sample or consented scripts (not real students' papers):
`python measure_costs.py --scheme scheme.pdf --scripts scripts --models gemini-3.8-flash --no-batch`
The summary still shows what the same run would cost through the Batch API. Free-tier limits: 5 requests/min, 250K tokens/min, 20 requests/day.
To test Pro (the quality floor), the key needs a project with billing (paid tier).
