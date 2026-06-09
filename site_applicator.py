import logging
import os
import secrets
import string
import time
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, Page, TimeoutError as PWTimeout

from config import LinkedInConfig
from db import Job, JobDB
from gmail_reader import GmailReader
from llm_client import OllamaClient

logger = logging.getLogger(__name__)

# Başvuru tamamlandı sinyalleri
SUCCESS_SIGNALS = [
    "application submitted", "successfully submitted", "thank you for applying",
    "application received", "we'll be in touch", "application complete",
    "your application has been", "başvurunuz alındı", "teşekkürler",
]

# Geçilecek buton metinleri (sırayla denenecek)
NEXT_BUTTON_TEXTS = ["next", "continue", "proceed", "save & continue", "next step", "devam"]
SUBMIT_BUTTON_TEXTS = ["submit", "submit application", "apply", "send application", "apply now"]


class SiteApplicator:
    def __init__(self, cfg_linkedin: LinkedInConfig, db: JobDB, llm: OllamaClient,
                 cv_path: str = "", profile: dict | None = None,
                 gmail: GmailReader | None = None, dry_run: bool = False):
        self.cfg = cfg_linkedin
        self.db = db
        self.llm = llm
        self.cv_path = os.path.abspath(cv_path) if cv_path else ""
        self.profile = profile or {}
        self.gmail = gmail
        self.dry_run = dry_run

        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(
            headless=cfg_linkedin.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx = self.browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )
        self.page: Page = ctx.new_page()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.browser.close()
        self._pw.stop()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def apply(self, job: Job, cv_data: dict, cover_letter: str) -> bool:
        if self.dry_run:
            logger.info(f"[DRY-RUN] {job.title} @ {job.company}")
            return False

        logger.info(f"\nBaşvuruluyor: {job.title} @ {job.company}")
        logger.info(f"  URL: {job.url}")

        try:
            self.page.goto(job.url, wait_until="domcontentloaded", timeout=30_000)
            self.page.wait_for_timeout(2000)
        except PWTimeout:
            logger.error("  Sayfa yüklenemedi.")
            return False

        # Sayfada "Apply" butonu varsa tıkla (şirket sitelerine yönlendirebilir)
        self._click_apply_button()

        # Login duvarı var mı? Varsa giriş yap ya da hesap aç
        self._handle_auth_wall(cv_data)

        # Form doldurma döngüsü (çok adımlı formlar için)
        return self._fill_and_submit(job, cv_data, cover_letter)

    # ------------------------------------------------------------------
    # Form ajanı
    # ------------------------------------------------------------------

    def _click_company_apply_btn(self):
        """Şirket sitesindeki 'Apply now' butonunu tıklar."""
        clicked = self.page.evaluate("""
        () => {
            const keywords = ['apply now', 'apply', 'başvur', 'start application',
                              'apply for this job', 'apply today'];
            const els = Array.from(document.querySelectorAll('a, button'));
            for (const kw of keywords) {
                const el = els.find(e => {
                    const t = (e.innerText || e.textContent || '').trim().toLowerCase();
                    const label = (e.getAttribute('aria-label') || '').toLowerCase();
                    return t === kw || label === kw;
                });
                if (el) { el.click(); return (el.innerText || kw).trim(); }
            }
            return null;
        }
        """)
        if clicked:
            logger.info(f"  Şirket Apply tıklandı: '{clicked}'")
            self.page.wait_for_timeout(3000)
            all_pages = self.page.context.pages
            if len(all_pages) > 1:
                self.page = all_pages[-1]
                self.page.wait_for_load_state("domcontentloaded")

    def _fill_and_submit(self, job: Job, cv_data: dict, cover_letter: str) -> bool:
        # Şirket sitesine geldikten sonra "Apply now" varsa tıkla
        self._click_company_apply_btn()

        for step in range(10):
            logger.info(f"  Adım {step + 1}: form alanları okunuyor...")

            fields = self._extract_fields()
            if not fields:
                logger.info("  Form alanı bulunamadı.")
                break

            logger.info(f"  {len(fields)} alan bulundu → LLM dolduruyor...")
            values = self.llm.fill_form_fields(
                fields, cv_data, cover_letter, job.title, job.company, profile=self.profile
            )

            self._fill_page(fields, values)
            self._upload_cv()

            # Başarılı mı?
            if self._detect_success():
                logger.info("  Başvuru tamamlandı!")
                return True

            # Submit veya Next butonuna bas
            action = self._click_next_or_submit()
            if action == "submitted":
                self.page.wait_for_timeout(2000)
                if self._detect_success():
                    logger.info("  Başvuru tamamlandı!")
                    return True
                logger.info("  Submit tıklandı, sonuç belirsiz.")
                return True  # optimistik kabul
            elif action == "next":
                self.page.wait_for_timeout(1500)
            else:
                logger.info("  İlerleyecek buton bulunamadı.")
                break

        return False

    # ------------------------------------------------------------------
    # Form field çıkarma
    # ------------------------------------------------------------------

    def _extract_fields(self) -> list[dict]:
        """Sayfadaki görünür form alanlarını JS ile okur."""
        js = """
        () => {
            const visible = el => {
                const s = window.getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden' && el.offsetParent !== null;
            };
            const getLabel = el => {
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${el.id}"]`);
                    if (lbl) return lbl.innerText.trim();
                }
                const parent = el.closest('label, [class*="field"], [class*="form-group"], [class*="input-wrap"]');
                if (parent) {
                    const lbl = parent.querySelector('label, [class*="label"]');
                    if (lbl && lbl !== el) return lbl.innerText.trim();
                }
                return el.placeholder || el.name || el.id || '';
            };
            return Array.from(document.querySelectorAll('input, textarea, select'))
                .filter(visible)
                .map(el => ({
                    tag:      el.tagName.toLowerCase(),
                    type:     el.type || el.tagName.toLowerCase(),
                    name:     el.name || '',
                    id:       el.id || '',
                    label:    getLabel(el),
                    required: el.required,
                    options:  el.tagName === 'SELECT'
                                ? Array.from(el.options).map(o => o.text.trim()).filter(Boolean)
                                : [],
                    value:    el.value || '',
                }));
        }
        """
        try:
            return self.page.evaluate(js) or []
        except Exception as e:
            logger.debug(f"Field extraction hatası: {e}")
            return []

    # ------------------------------------------------------------------
    # Form doldurma
    # ------------------------------------------------------------------

    def _fill_page(self, fields: list[dict], values: dict):
        for field in fields:
            key = field.get("id") or field.get("name")
            if not key or field.get("type") == "file":
                continue

            value = values.get(key) or values.get(field.get("name", "")) or ""
            if not value:
                continue

            try:
                selector = f'#{key}' if field.get("id") else f'[name="{key}"]'
                el = self.page.locator(selector).first

                if field["tag"] == "select":
                    el.select_option(label=value)
                elif field["type"] in ("checkbox", "radio"):
                    if str(value).lower() in ("true", "yes", "1", "evet"):
                        el.check()
                elif field["type"] == "textarea" or field["tag"] == "textarea":
                    el.fill(value)
                else:
                    el.fill(value)

                logger.info(f"    [{field.get('label') or key}] → {str(value)[:60]}")
            except Exception as e:
                logger.debug(f"    Alan doldurulamadı ({key}): {e}")

    def _upload_cv(self):
        if not self.cv_path:
            return
        selectors = [
            "input[type='file'][name*='resume']",
            "input[type='file'][name*='cv']",
            "input[type='file'][accept*='pdf']",
            "input[type='file']",
        ]
        for sel in selectors:
            el = self.page.locator(sel).first
            if el.count() > 0:
                try:
                    el.set_input_files(self.cv_path)
                    logger.info(f"    [CV] → {os.path.basename(self.cv_path)} yüklendi")
                    self.page.wait_for_timeout(1000)
                    return
                except Exception:
                    continue

    # ------------------------------------------------------------------
    # Navigasyon
    # ------------------------------------------------------------------

    def _click_apply_button(self):
        """Sayfada 'Apply on company website' butonunu bulup tıklar."""
        self.page.wait_for_timeout(3000)
        clicked = self.page.evaluate("""
        () => {
            const selectors = [
                'a[aria-label="Apply on company website"]',
                'a[aria-label*="Apply on company"]',
                'a[aria-label="Şirket web sitesinde başvur"]',
                'a[aria-label*="sitesinde başvur"]',
                'button[aria-label="Apply on company website"]',
                'button[aria-label*="sitesinde başvur"]',
                'a[aria-label*="Apply now"]',
            ];
            for (const sel of selectors) {
                const el = document.querySelector(sel);
                if (el) { el.click(); return el.getAttribute('aria-label'); }
            }
            const all = Array.from(document.querySelectorAll('a, button'));
            const match = all.find(el => {
                const t = (el.innerText || el.textContent || '').trim();
                return t === 'Apply on company website' ||
                       t === 'Şirket web sitesinde başvur' ||
                       t === 'Apply now';
            });
            if (match) { match.click(); return match.innerText.trim(); }
            return null;
        }
        """)
        if clicked:
            logger.info(f"  Apply tıklandı: '{clicked}'")
            self.page.wait_for_timeout(3000)
            # Yeni sekme açıldıysa ona geç
            all_pages = self.page.context.pages
            if len(all_pages) > 1:
                self.page = all_pages[-1]
                self.page.wait_for_load_state("domcontentloaded")
                self.page.wait_for_timeout(2000)
                logger.info(f"  Şirket sitesi → {self.page.url}")

    def _click_next_or_submit(self) -> str:
        """Submit veya Next butonuna basar. 'submitted'/'next'/'none' döner."""
        for text in SUBMIT_BUTTON_TEXTS:
            try:
                btn = self.page.get_by_role("button", name=text, exact=False).first
                if btn.count() > 0 and btn.is_enabled():
                    btn.click()
                    return "submitted"
            except Exception:
                pass

        for text in NEXT_BUTTON_TEXTS:
            try:
                btn = self.page.get_by_role("button", name=text, exact=False).first
                if btn.count() > 0 and btn.is_enabled():
                    btn.click()
                    return "next"
            except Exception:
                pass

        return "none"

    # ------------------------------------------------------------------
    # Auth: kayıt / giriş
    # ------------------------------------------------------------------

    def _handle_auth_wall(self, cv_data: dict):
        """Login veya signup formu varsa otomatik halletir."""
        content = self.page.content().lower()
        has_login = any(kw in content for kw in ["sign in", "log in", "login", "giriş yap"])
        has_signup = any(kw in content for kw in ["sign up", "create account", "register", "join now", "kayıt"])

        if not (has_login or has_signup):
            return

        domain = urlparse(self.page.url).netloc
        cred = self.db.get_credential(domain)

        if cred:
            logger.info(f"  Kayıtlı hesap bulundu ({domain}), giriş yapılıyor...")
            self._login_existing(cred["email"], cred["password"])
        else:
            logger.info(f"  {domain} için hesap yok, yeni hesap açılıyor...")
            self._register(domain, cv_data)

    def _login_existing(self, email: str, password: str):
        """Mevcut hesapla giriş yapar."""
        fields = self._extract_fields()
        email_field = next((f for f in fields if "email" in (f.get("label", "") + f.get("name", "") + f.get("id", "")).lower()), None)
        pass_field = next((f for f in fields if f.get("type") == "password"), None)

        if email_field:
            sel = f'#{email_field["id"]}' if email_field["id"] else f'[name="{email_field["name"]}"]'
            self.page.locator(sel).first.fill(email)

        if pass_field:
            sel = f'#{pass_field["id"]}' if pass_field["id"] else f'[name="{pass_field["name"]}"]'
            self.page.locator(sel).first.fill(password)

        self._click_next_or_submit()
        self.page.wait_for_timeout(3000)

        # Doğrulama kodu istendi mi?
        if self._needs_verification_code():
            self._handle_verification_code(domain=urlparse(self.page.url).netloc)

    def _register(self, domain: str, cv_data: dict):
        """Yeni hesap açar, doğrulama emailini işler, credential'ı kaydeder."""
        email = cv_data.get("email", "")
        password = _generate_password()

        fields = self._extract_fields()
        values = {}

        for field in fields:
            label = (field.get("label", "") + field.get("name", "") + field.get("id", "")).lower()
            ftype = field.get("type", "")
            key = field.get("id") or field.get("name")
            if not key:
                continue

            if "email" in label:
                values[key] = email
            elif ftype == "password" or "password" in label:
                values[key] = password
            elif "first" in label and "name" in label:
                values[key] = cv_data.get("full_name", "").split()[0]
            elif "last" in label and "name" in label:
                parts = cv_data.get("full_name", "").split()
                values[key] = parts[-1] if len(parts) > 1 else ""
            elif "name" in label:
                values[key] = cv_data.get("full_name", "")
            elif "phone" in label:
                values[key] = cv_data.get("phone", "")

        self._fill_page(fields, values)
        self._click_next_or_submit()
        self.page.wait_for_timeout(3000)

        # Email doğrulama
        if self._needs_verification_code():
            self._handle_verification_code(domain=domain)

        self.db.save_credential(domain, email, password)
        logger.info(f"  Hesap oluşturuldu ve kaydedildi: {domain}")

    def _needs_verification_code(self) -> bool:
        content = self.page.content().lower()
        return any(kw in content for kw in [
            "verification code", "verify your email", "enter the code",
            "check your email", "confirmation code", "one-time code", "otp",
        ])

    def _handle_verification_code(self, domain: str):
        if not self.gmail:
            logger.warning("  Gmail entegrasyonu yok, kodu manuel gir.")
            return

        code = self.gmail.wait_for_code(sender_domain=domain, timeout=120)
        if not code:
            logger.error("  Doğrulama kodu alınamadı.")
            return

        # Kod giriş alanını bul ve doldur
        fields = self._extract_fields()
        code_field = next(
            (f for f in fields if any(kw in (f.get("label", "") + f.get("name", "") + f.get("id", "")).lower()
             for kw in ["code", "otp", "token", "verification", "confirm"])),
            None
        )
        if code_field:
            sel = f'#{code_field["id"]}' if code_field["id"] else f'[name="{code_field["name"]}"]'
            self.page.locator(sel).first.fill(code)
            self._click_next_or_submit()
            self.page.wait_for_timeout(2000)
            logger.info(f"  Doğrulama kodu girildi: {code}")

    def _detect_success(self) -> bool:
        content = self.page.content().lower()
        return any(signal in content for signal in SUCCESS_SIGNALS)


def _generate_password() -> str:
    chars = string.ascii_letters + string.digits + "!@#$%"
    return "".join(secrets.choice(chars) for _ in range(16))
