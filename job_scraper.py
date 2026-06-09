import logging
from typing import Iterator

import pandas as pd
from jobspy import scrape_jobs

from config import SearchConfig
from db import Job

logger = logging.getLogger(__name__)


def scrape(cfg: SearchConfig) -> Iterator[Job]:
    """Her site + keyword kombinasyonunu sırayla tarar."""
    total_new = 0
    for keyword in cfg.keywords:
        for site in cfg.sites:
            yield from _scrape_one(cfg, keyword, site)


def _scrape_one(cfg: SearchConfig, keyword: str, site: str) -> Iterator[Job]:
    logger.info(f"[{site.upper():<12}] '{keyword}' aranıyor...")
    try:
        df = scrape_jobs(
            site_name=[site],
            search_term=keyword,
            location=cfg.location,
            results_wanted=cfg.max_results_per_site,
            hours_old=cfg.hours_old,
            is_remote=bool(cfg.remote_only),
            country_indeed="usa",
            linkedin_fetch_description=True,
        )
    except Exception as e:
        logger.error(f"[{site.upper()}] Hata: {e}")
        return

    if df is None or df.empty:
        logger.info(f"[{site.upper():<12}] Sonuç yok.")
        return

    count = 0
    for _, row in df.iterrows():
        job = _row_to_job(row)
        if job:
            platform = f"[{job.source.upper():<12}]"
            location = job.location or "Konum belirtilmemiş"
            logger.info(f"  {platform}  {job.title} @ {job.company}  |  {location}")
            count += 1
            yield job

    logger.info(f"  {'─'*60}")
    logger.info(f"  [{site.upper():<12}]  '{keyword}' → {count} ilan\n")


def _row_to_job(row: pd.Series) -> Job | None:
    url = str(row.get("job_url") or "").strip()
    title = str(row.get("title") or "").strip()
    if not url or not title:
        return None

    return Job(
        title=title,
        company=str(row.get("company") or "Bilinmiyor").strip(),
        location=str(row.get("location") or "").strip(),
        url=url,
        description=str(row.get("description") or "").strip(),
        source=str(row.get("site") or "unknown").strip(),
    )
