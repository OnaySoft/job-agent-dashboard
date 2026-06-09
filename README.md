# Job Agent Dashboard

Automated cybersecurity job application agent for Tampa, FL (USA).

Scrapes LinkedIn & Indeed, scores jobs against your CV using a local LLM, and shows a dashboard where you can apply with one click.

## Features

- **Job Scraping** — LinkedIn & Indeed via JobSpy (no browser required)
- **LLM Scoring** — matches jobs to your CV using a local Ollama model (hermes3 / qwen2.5)
- **Dashboard** — Streamlit UI with clickable apply links, score colors, manual status tracking
- **Apply Automation** — Playwright-based browser agent (work in progress)
- **Gmail Integration** — reads verification codes automatically via IMAP

## Setup

### 1. Install dependencies

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

### 2. Install Ollama and pull a model

```bash
# https://ollama.com
ollama pull hermes3
```

### 3. Configure credentials

```bash
cp .env.example .env
# Edit .env with your credentials
```

### 4. Add your CV

Place your CV at `data/cv.pdf`.

### 5. Configure your profile

```bash
cp data/profile.example.json data/profile.json
# Edit profile.json with your personal info
```

## Usage

```bash
# Scrape new jobs
python main.py --phase scrape

# Score jobs against CV
python main.py --phase score

# Run everything
python main.py --phase all

# Open dashboard
streamlit run dashboard.py
```

Dashboard opens at `http://localhost:8501`

## Project Structure

```
job-agent/
├── main.py              # CLI entrypoint
├── config.py            # Configuration dataclasses
├── db.py                # SQLite database
├── job_scraper.py       # JobSpy-based scraper
├── llm_client.py        # Ollama LLM client
├── site_applicator.py   # Playwright apply automation
├── preview_apply.py     # Test apply flow without submitting
├── gmail_reader.py      # Gmail IMAP verification code reader
├── dashboard.py         # Streamlit dashboard
└── data/
    ├── cv.pdf           # Your CV (gitignored)
    ├── profile.json     # Your profile answers (gitignored)
    └── jobs.db          # SQLite database (gitignored)
```

## Environment Variables

| Variable | Description |
|---|---|
| `LINKEDIN_EMAIL` | LinkedIn account email |
| `LINKEDIN_PASSWORD` | LinkedIn account password |
| `GMAIL_ADDRESS` | Gmail address for verification codes |
| `GMAIL_APP_PASSWORD` | Gmail App Password (not your regular password) |

## Requirements

- Python 3.11+
- Ollama running locally
- Chromium (installed via `playwright install chromium`)
