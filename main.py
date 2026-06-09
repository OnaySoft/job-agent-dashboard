import argparse
import logging
import os
import sys
from datetime import datetime

from config import load_config
from db import Job, JobDB
from gmail_reader import GmailReader
from llm_client import OllamaClient, load_cv
from job_scraper import scrape
from site_applicator import SiteApplicator


def setup_logging(log_dir: str):
    os.makedirs(log_dir, exist_ok=True)
    log_file = os.path.join(log_dir, f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # Dosya: tam detay
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    # Terminal: sadece mesaj
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(logging.Formatter("%(message)s"))

    root.addHandler(fh)
    root.addHandler(ch)


def scrape_phase(cfg, db: JobDB) -> int:
    """İlanları toplar, DB'ye kaydeder. Yeni ilan sayısını döner."""
    logger = logging.getLogger("scrape")
    new_count = 0

    for job in scrape(cfg.search):
        if db.exists(job.url):
            continue
        if db.insert(job):
            new_count += 1
            logger.info(f"  [{job.source}] {job.title} @ {job.company}")

    logger.info(f"Toplam {new_count} yeni ilan eklendi.")
    return new_count


def score_phase(cfg, db: JobDB, cv_text: str, llm: OllamaClient):
    """Bekleyen ilanları LLM ile puanlar, eşiğin altındakileri 'ignored' yapar."""
    logger = logging.getLogger("score")
    pending = db.get_pending()
    logger.info(f"{len(pending)} ilan puanlanıyor...")

    for job in pending:
        result = llm.match_score(cv_text, job.description or job.title)
        job.match_score = result["score"]
        job.missing_skills = result.get("missing_skills", [])

        if job.match_score < cfg.llm.match_threshold:
            db.update_status(job.id, "ignored")
            logger.info(f"  SKIP ({job.match_score}) {job.title} @ {job.company}")
        else:
            # Skoru güncelle (DB'de doğrudan UPDATE)
            with db._conn() as conn:
                import json
                conn.execute(
                    "UPDATE jobs SET match_score = ?, missing_skills = ? WHERE id = ?",
                    (job.match_score, json.dumps(job.missing_skills, ensure_ascii=False), job.id),
                )
            logger.info(f"  OK  ({job.match_score}) {job.title} @ {job.company}")


def _load_cv_data(cfg, cv_text: str, llm: OllamaClient) -> dict:
    import json
    cache_path = "data/cv_data.json"
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            cv_data = json.load(f)
        logging.getLogger("apply").info(f"CV verisi önbellekten yüklendi ({cache_path})")
        return cv_data

    logging.getLogger("apply").info("CV verisi ilk kez çıkarılıyor, önbelleğe kaydedilecek...")
    cv_data = llm.parse_cv_data(cv_text)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cv_data, f, ensure_ascii=False, indent=2)
    logging.getLogger("apply").info(f"  Kaydedildi → {cache_path}  (bir daha sorulmayacak)")
    return cv_data


def apply_phase(cfg, db: JobDB, cv_text: str, llm: OllamaClient, dry_run: bool):
    """Puanı eşiğin üstündeki ilanlara başvurur."""
    logger = logging.getLogger("apply")
    candidates = [j for j in db.get_pending() if j.match_score >= cfg.llm.match_threshold]
    logger.info(f"{len(candidates)} iş ilanına başvuru yapılacak (dry_run={dry_run}).")

    cv_data = _load_cv_data(cfg, cv_text, llm)

    profile = {}
    if os.path.exists(cfg.profile_path):
        import json
        with open(cfg.profile_path, encoding="utf-8") as f:
            profile = json.load(f)
        logger.info(f"Profil yüklendi: {cfg.profile_path}")
    else:
        logger.warning(f"Profil dosyası bulunamadı: {cfg.profile_path}")

    gmail = None
    if cfg.gmail.enabled:
        gmail = GmailReader(cfg.gmail.address, cfg.gmail.app_password)
        logger.info(f"Gmail entegrasyonu aktif: {cfg.gmail.address}")
    else:
        logger.warning("Gmail App Password ayarlanmamış — email doğrulaması manuel yapılacak.")

    with SiteApplicator(cfg.linkedin, db, llm=llm, cv_path=cfg.cv_path,
                        profile=profile, gmail=gmail, dry_run=dry_run) as applicator:
        for job in candidates:
            cover = llm.generate_cover_letter(cv_text, job.description, job.company, job.title)
            success = applicator.apply(job, cv_data, cover)
            status = "applied" if success else "ignored"
            db.update_status(
                job.id, status,
                applied_at=datetime.now().isoformat() if success else None,
            )


def list_jobs(db: JobDB):
    jobs = db.all()
    if not jobs:
        print("Veritabanında ilan yok.")
        return

    status_icon = {"new": "🟡", "applied": "✅", "ignored": "⛔", "rejected": "❌"}
    col = {"new": 33, "applied": 32, "ignored": 90, "rejected": 31}

    print(f"\n{'#':<4} {'DUR':<2} {'PUAN':<5} {'BAŞLIK':<40} {'ŞİRKET':<30} {'KAYNAK'}")
    print("─" * 100)
    for j in jobs:
        icon = status_icon.get(j.status, "?")
        c = col.get(j.status, 37)
        score = f"{j.match_score:>3}" if j.match_score else "  -"
        print(f"\033[{c}m{j.id:<4} {icon}  {score}   {j.title[:38]:<40} {j.company[:28]:<30} {j.source}\033[0m")

    counts = {}
    for j in jobs:
        counts[j.status] = counts.get(j.status, 0) + 1
    print(f"\nToplam: {len(jobs)} ilan  |  " + "  ".join(f"{k}:{v}" for k, v in counts.items()))


def main():
    parser = argparse.ArgumentParser(description="Job Agent — otomatik iş başvuru aracı")
    parser.add_argument("--cv", default=None, help="CV dosya yolu (.txt / .md)")
    parser.add_argument("--dry-run", action="store_true", help="Başvuru yapmadan simüle et")
    parser.add_argument("--list", action="store_true", help="Veritabanındaki ilanları listele")
    parser.add_argument(
        "--phase",
        choices=["all", "scrape", "score", "apply"],
        default="all",
        help="Hangi aşama çalıştırılsın (varsayılan: all)",
    )
    args = parser.parse_args()

    cfg = load_config()
    if args.cv:
        cfg.cv_path = args.cv

    if args.list:
        db = JobDB(cfg.db_path)
        list_jobs(db)
        return

    setup_logging(cfg.log_dir)
    logger = logging.getLogger("main")

    os.makedirs("data", exist_ok=True)

    if not os.path.exists(cfg.cv_path):
        logger.error(f"CV dosyası bulunamadı: {cfg.cv_path}. 'data/cv.pdf' dosyasını koyun.")
        sys.exit(1)

    cv_text = load_cv(cfg.cv_path)
    db = JobDB(cfg.db_path)
    llm = OllamaClient(model=cfg.llm.model, base_url=cfg.llm.base_url)

    if args.phase in ("all", "scrape"):
        scrape_phase(cfg, db)

    if args.phase in ("all", "score"):
        score_phase(cfg, db, cv_text, llm)

    if args.phase in ("all", "apply"):
        apply_phase(cfg, db, cv_text, llm, dry_run=args.dry_run)

    logger.info("Tamamlandı.")


if __name__ == "__main__":
    main()
