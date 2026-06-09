"""
Kullanım:
  python preview_apply.py <job_id>

Her sayfayı LLM'e analiz ettirir, ne yapılacağına LLM karar verir.
preview_apply: submit adımını atlar ama diğer her şeyi gerçek gibi çalıştırır.
"""
import json
import sys
import os

from playwright.sync_api import sync_playwright
from config import load_config
from db import JobDB
from llm_client import OllamaClient, load_cv

GREEN  = "\033[92m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
RED    = "\033[91m"
GRAY   = "\033[90m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

# ── Sayfa durumunu çıkaran JS ────────────────────────────────────────────────
PAGE_STATE_JS = """
() => {
    // Sadece display:none olanları gizli say — diğer tüm elementler görünür
    const notHidden = el => {
        let cur = el;
        while (cur && cur !== document.body) {
            const s = window.getComputedStyle(cur);
            if (s.display === 'none') return false;
            cur = cur.parentElement;
        }
        return true;
    };
    const getLabel = el => {
        if (el.id) {
            const l = document.querySelector('label[for="' + el.id + '"]');
            if (l) return l.innerText.trim();
        }
        const wrap = el.closest('label,[class*="field"],[class*="form-group"],[class*="input-wrap"]');
        if (wrap) {
            const l = wrap.querySelector('label,[class*="label"]');
            if (l && l !== el) return l.innerText.trim();
        }
        return el.placeholder || el.name || el.id || '';
    };
    // Buton: button, a (tüm linkler), input[type=submit]
    const allClickable = Array.from(
        document.querySelectorAll('button, a, input[type=submit], input[type=button]')
    );
    return {
        title: document.title,
        text:  (document.body.innerText || '').replace(/\\s+/g,' ').trim().slice(0, 3000),
        buttons: allClickable
            .filter(notHidden)
            .map(el => ({
                text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0,80),
                tag:  el.tagName,
                type: el.type || '',
                id:   el.id || '',
            }))
            .filter(b => b.text.length > 1)
            .slice(0, 40),
        inputs: Array.from(document.querySelectorAll('input,textarea,select'))
            .filter(notHidden)
            .map(el => ({
                type:     el.type || el.tagName.toLowerCase(),
                name:     el.name || '',
                id:       el.id   || '',
                label:    getLabel(el),
                required: el.required,
            }))
            .slice(0, 25),
        has_file_input: !!document.querySelector('input[type="file"]'),
    };
}
"""


def js_fill(page, selector: str, value: str) -> bool:
    """JS nativeInputValueSetter ile gizli/React input'ları doldurur."""
    return page.evaluate("""
    ([sel, val]) => {
        const el = document.querySelector(sel);
        if (!el) return false;
        try {
            const setter = Object.getOwnPropertyDescriptor(
                window.HTMLInputElement.prototype, 'value'
            ).set;
            setter.call(el, val);
        } catch(e) { el.value = val; }
        el.dispatchEvent(new Event('input',  {bubbles:true}));
        el.dispatchEvent(new Event('change', {bubbles:true}));
        return true;
    }
    """, [selector, value])


def execute_step(page, ctx, step: dict, cv_path: str, is_preview: bool = True):
    """Tek bir LLM adımını uygular."""
    t = step.get("type", "")

    if t == "fill":
        sel = step.get("selector", "")
        val = step.get("value", "")
        if not sel or not val:
            return
        filled = False
        try:
            el = page.locator(sel).first
            if el.count() > 0:
                el.click(force=True)
                page.wait_for_timeout(200)
                el.fill(val, force=True)
                filled = True
        except Exception:
            pass
        if not filled:
            filled = js_fill(page, sel, val)
        method = "playwright" if filled else "failed"
        print(f"    {GRAY}fill [{method}]{RESET} {sel} = {CYAN}{val[:50]}{RESET}")

    elif t == "click":
        sel = step.get("selector", "")
        fallback = step.get("fallback_text", "")
        clicked = False
        if sel:
            try:
                el = page.locator(sel).first
                if el.count() > 0:
                    el.click()
                    clicked = True
                    print(f"    {GRAY}click{RESET} {sel}")
            except Exception:
                pass
        if not clicked and fallback:
            page.evaluate("""
            (txt) => {
                const el = Array.from(document.querySelectorAll('button,a,input[type=submit]'))
                    .find(b => (b.innerText||b.value||b.getAttribute('aria-label')||'')
                        .trim().toLowerCase() === txt.toLowerCase());
                if (el) el.click();
            }
            """, fallback)
            print(f"    {GRAY}click (text){RESET} '{fallback}'")

    elif t == "submit":
        if is_preview:
            print(f"    {YELLOW}[PREVIEW] submit atlandı{RESET}")
        else:
            page.evaluate("""
            () => {
                const btn = document.querySelector(
                    'button[type="submit"]:not([aria-label*="Apple"]):not([aria-label*="Google"]),' +
                    'input[type="submit"]'
                );
                if (btn) btn.click();
            }
            """)
            print(f"    {GREEN}submit{RESET}")

    elif t == "upload_cv":
        try:
            fi = page.locator("input[type='file']").first
            if fi.count() > 0:
                fi.set_input_files(cv_path)
                print(f"    {GREEN}upload_cv{RESET} {cv_path}")
        except Exception as e:
            print(f"    {RED}upload_cv hata: {e}{RESET}")


def switch_to_new_tab(page, ctx):
    """Yeni sekme açıldıysa ona geç."""
    pages = ctx.pages
    if len(pages) > 1 and pages[-1] != page:
        new_page = pages[-1]
        new_page.wait_for_load_state("domcontentloaded")
        return new_page
    return page


def _find_and_click_register(page, ctx) -> bool:
    """Login başarısız olduğunda sayfada kayıt/create account linkini arar."""
    clicked = page.evaluate("""
    () => {
        const kws = ['create profile!','create profile','create account','create an account',
                     'register','sign up','new user','new applicant',
                     'don\'t have an account','first time applicant',
                     'first time','new to this site','not registered'];
        const all = Array.from(document.querySelectorAll('a,button'));
        for (const kw of kws) {
            const el = all.find(e =>
                (e.innerText||e.textContent||'').toLowerCase().includes(kw)
            );
            if (el) { el.click(); return el.innerText.trim(); }
        }
        return null;
    }
    """)
    if clicked:
        print(f"  {GREEN}Kayıt linki bulundu ve tıklandı: '{clicked}'{RESET}")
        page.wait_for_timeout(3000)
        return True
    print(f"  {RED}Kayıt linki bulunamadı.{RESET}")
    return False


def run_agent_loop(page, ctx, job, cv_data, llm, cfg, db, profile,
                   max_steps: int = 15, is_preview: bool = True):
    """
    LLM'in her sayfayı analiz ettiği ve karar verdiği ana döngü.
    URL değişmezse login başarısız sayılır → kayıt dener → credential günceller.
    """
    from urllib.parse import urlparse
    import secrets, string

    prev_url = None
    same_url_count = 0
    login_tried_domains = set()   # login denemesi yapılan domain'ler

    for step_num in range(1, max_steps + 1):
        page.wait_for_timeout(2500)
        current_url = page.url

        # URL değişmedi mi → önceki adım etkisiz
        if current_url == prev_url:
            same_url_count += 1
        else:
            same_url_count = 0
        prev_url = current_url

        print(f"\n{BOLD}── Adım {step_num} ──────────────────────────────────{RESET}")
        print(f"  URL: {current_url[:80]}")

        domain = urlparse(current_url).netloc

        # ── Login döngüsünde sıkıştık ─────────────────────────────────────
        is_login_page = any(k in current_url.lower() for k in ["login","signin","sign-in","auth"])
        if same_url_count >= 2 and is_login_page:
            print(f"  {YELLOW}Login {same_url_count}x başarısız → kayıt olmayı deniyorum...{RESET}")
            # Kötü credential'ı sil
            db.save_credential(domain, "", "")   # boş yaz (üzerine yaz)
            login_tried_domains.add(domain)
            found = _find_and_click_register(page, ctx)
            if not found:
                print(f"  {RED}Kayıt linki yok. Manuel müdahale gerekiyor.{RESET}")
                input("  → Tarayıcıda devam et, sonra Enter: ")
            same_url_count = 0
            page = switch_to_new_tab(page, ctx)
            continue

        # ── Apply butonunu direkt ara (LLM'den önce, her sayfada) ───────────
        apply_clicked = page.evaluate("""
        () => {
            const patterns = [
                /^apply now$/i, /^apply$/i, /^apply for this job$/i,
                /^apply today$/i, /^start application$/i, /^submit application$/i,
                /^apply on company website$/i,
                /^başvur$/i, /^şimdi başvur$/i, /^başvuru yap$/i,
                /^şirket web sitesinde başvur$/i,
            ];
            // aria-label önce
            const ariaMatches = [
                'a[aria-label*="Apply on company"]',
                'a[aria-label*="sitesinde başvur"]',
                'a[aria-label*="Başvur"]',
            ];
            for (const sel of ariaMatches) {
                const el = document.querySelector(sel);
                if (el) { el.click(); return el.getAttribute('aria-label'); }
            }
            // Metin eşleşmesi
            for (const el of document.querySelectorAll('button,a,input[type=submit]')) {
                const t = (el.innerText || el.value || '').trim();
                if (patterns.some(p => p.test(t))) {
                    el.click(); return t;
                }
            }
            return null;
        }
        """)
        if apply_clicked:
            print(f"  {GREEN}Apply butonu tıklandı: '{apply_clicked}'{RESET}")
            page.wait_for_timeout(3000)
            page = switch_to_new_tab(page, ctx)
            same_url_count = 0
            prev_url = page.url
            continue

        # Sayfa durumunu çıkar
        try:
            state = page.evaluate(PAGE_STATE_JS)
        except Exception as e:
            print(f"  {RED}Sayfa okunamadı: {e}{RESET}")
            break

        print(f"  Sayfa: {state.get('title','')[:60]}")
        print(f"  Buton: {[b['text'] for b in state.get('buttons',[])[:8]]}")
        print(f"  Input: {[i.get('label') or i.get('type') for i in state.get('inputs',[])[:8]]}")

        # Credential — LinkedIn vs DB vs yok
        cred = None
        if "linkedin.com" in domain:
            cred = {"email": cfg.linkedin.email, "password": cfg.linkedin.password}
        elif domain not in login_tried_domains:
            cred = db.get_credential(domain)
            if cred and not cred.get("email"):
                cred = None  # boş kayıt → geçersiz say

        # ── Akıllı auth tespiti: login + register seçeneği var, credential yok ──
        page_text_lower = state.get('text', '').lower()
        inputs = state.get('inputs', [])
        has_login_inputs = any(
            i.get('type') in ('text', 'email', 'password') or
            'user' in (i.get('label','') + i.get('name','')).lower() or
            'password' in (i.get('label','') + i.get('name','')).lower()
            for i in inputs
        )
        has_register_option = any(kw in page_text_lower for kw in [
            'create profile', 'create account', 'first time', 'new applicant',
            'register', 'sign up', 'not registered'
        ])
        if has_login_inputs and has_register_option and not cred:
            print(f"  {CYAN}Login + Register sayfası, credential yok → 'Create profile' tıklanıyor{RESET}")
            found = _find_and_click_register(page, ctx)
            if found:
                login_tried_domains.add(domain)
                same_url_count = 0
                page = switch_to_new_tab(page, ctx)
                continue
            else:
                print(f"  {YELLOW}Register butonu bulunamadı, LLM'e bırakılıyor...{RESET}")

        # LLM'e sor
        print(f"  {GRAY}LLM analiz ediyor [{llm.model}]...{RESET}")
        decision = llm.decide_action(
            url=current_url,
            page_state=state,
            cv_data=cv_data,
            job_title=job.title,
            company=job.company,
            profile=profile,
            credentials=cred,
        )

        action    = decision.get("action", "stuck")
        reasoning = decision.get("reasoning", "")
        steps     = decision.get("steps", [])

        print(f"  {CYAN}{BOLD}{action.upper()}{RESET} — {reasoning}")

        if action == "done":
            print(f"\n{GREEN}{BOLD}Başvuru tamamlandı!{RESET}")
            return True

        if action == "stuck":
            print(f"\n{YELLOW}LLM ne yapacağını bilmiyor. Tarayıcıya bak ve Enter'a bas.{RESET}")
            input("  → Enter: ")
            page = switch_to_new_tab(page, ctx)
            same_url_count = 0
            continue

        if action == "handle_2fa":
            print(f"  {YELLOW}Doğrulama / 2FA — tarayıcıda tamamla, Enter'a bas.{RESET}")
            input("  → Enter: ")
            page = switch_to_new_tab(page, ctx)
            same_url_count = 0
            continue

        # register → yeni şifre üret, steps'e enjekte et
        new_password = None
        if action == "register":
            new_password = "".join(
                secrets.choice(string.ascii_letters + string.digits + "!@#$")
                for _ in range(16)
            )
            for s in steps:
                if s.get("type") == "fill" and "password" in s.get("selector","").lower():
                    s["value"] = new_password
            print(f"  Yeni şifre üretildi: {domain}")

        # Adımları uygula
        for s in steps:
            execute_step(page, ctx, s, cfg.cv_path, is_preview=is_preview)
            page.wait_for_timeout(400)

        # register tamamlandıysa credential kaydet
        if action == "register" and new_password:
            db.save_credential(domain, cv_data.get("email",""), new_password)
            print(f"  {GREEN}Yeni credential kaydedildi: {domain}{RESET}")

        # Yeni sekme açıldıysa geç
        page.wait_for_timeout(2000)
        page = switch_to_new_tab(page, ctx)

    print(f"{YELLOW}Maksimum adım sayısına ({max_steps}) ulaşıldı.{RESET}")
    return False


def click_linkedin_apply_btn(page, ctx) -> bool:
    """
    LinkedIn iş ilanı sayfasındaki 'Başvur' / 'Apply' butonunu doğrudan bulur ve tıklar.
    Hardcoded — aria-label, text ve class tabanlı arama yapar.
    Döner: True → tıklandı, False → bulunamadı
    """
    result = page.evaluate("""
    () => {
        // 1. aria-label ile ara (EN + TR)
        const ariaPatterns = [
            'a[aria-label*="Apply on company"]',
            'a[aria-label*="sitesinde başvur"]',
            'a[aria-label*="Başvur"]',
            'button[aria-label*="Başvur"]',
            'a[aria-label*="Apply"]',
        ];
        for (const sel of ariaPatterns) {
            const el = document.querySelector(sel);
            if (el) { el.click(); return el.getAttribute('aria-label') || sel; }
        }

        // 2. Tam metin eşleşmesi (TR + EN)
        const keywords = ['başvur', 'apply on company website', 'şirket web sitesinde başvur',
                          'apply now', 'apply today'];
        const all = Array.from(document.querySelectorAll('a, button'));
        for (const kw of keywords) {
            const el = all.find(e =>
                (e.innerText || e.textContent || '').trim().toLowerCase() === kw
            );
            if (el) { el.click(); return el.innerText.trim(); }
        }

        // 3. Kısmi metin (başvur içeriyorsa) — son çare
        const partial = all.find(e => {
            const t = (e.innerText || '').trim().toLowerCase();
            return (t.includes('başvur') || t.includes('apply')) &&
                   !t.includes('premium') && t.length < 40;
        });
        if (partial) { partial.click(); return partial.innerText.trim(); }

        return null;
    }
    """)
    if result:
        print(f"  {GREEN}LinkedIn Apply tıklandı: '{result}'{RESET}")
        page.wait_for_timeout(4000)
        # Yeni sekme açıldıysa geç
        pages = ctx.pages
        if len(pages) > 1:
            new_page = pages[-1]
            new_page.wait_for_load_state("domcontentloaded")
            return new_page
        return page
    else:
        print(f"  {RED}LinkedIn Apply butonu bulunamadı.{RESET}")
        return None


def linkedin_login(page, cfg):
    """LinkedIn'e otomatik giriş yapar."""
    page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
    page.wait_for_timeout(3000)

    # Email
    for sel in ["input[type='email']", "input[name='session_key']", "#username"]:
        try:
            el = page.locator(sel).first
            if el.count() > 0:
                el.click(force=True)
                page.wait_for_timeout(200)
                el.fill(cfg.linkedin.email, force=True)
                print(f"  Email girildi ({sel})")
                break
        except Exception:
            js_fill(page, sel, cfg.linkedin.email)
            print(f"  Email JS ile girildi")
            break

    # Password
    for sel in ["input[type='password']", "input[name='session_password']", "#password"]:
        try:
            el = page.locator(sel).first
            if el.count() > 0:
                el.click(force=True)
                page.wait_for_timeout(200)
                el.fill(cfg.linkedin.password, force=True)
                print(f"  Şifre girildi ({sel})")
                break
        except Exception:
            js_fill(page, sel, cfg.linkedin.password)
            print(f"  Şifre JS ile girildi")
            break

    page.wait_for_timeout(500)

    # Sign in butonu — form içindeki submit, sosyal login değil
    page.evaluate("""
    () => {
        const btn = document.querySelector('form button[type="submit"], form input[type="submit"]');
        if (btn && !/apple|google|facebook/i.test(btn.innerText||'')) {
            btn.click(); return;
        }
        // fallback: tam "Sign in" metni
        const all = Array.from(document.querySelectorAll('button,input[type=submit]'));
        const b = all.find(b => /^sign.?in$/i.test((b.innerText||b.value||'').trim()));
        if (b) b.click();
    }
    """)
    print(f"  Login butonu tıklandı")
    page.wait_for_timeout(5000)

    if "checkpoint" in page.url or "challenge" in page.url:
        print(f"  {YELLOW}LinkedIn doğrulama istiyor — tarayıcıda tamamla, Enter'a bas.{RESET}")
        input("  → Enter: ")


def main():
    if len(sys.argv) < 2:
        print("Kullanım: python preview_apply.py <job_id>")
        sys.exit(1)

    job_id = int(sys.argv[1])
    cfg    = load_config()
    db     = JobDB(cfg.db_path)
    llm    = OllamaClient(model=cfg.llm.model)

    jobs = [j for j in db.all() if j.id == job_id]
    if not jobs:
        print(f"ID={job_id} bulunamadı.")
        sys.exit(1)

    job = jobs[0]
    print(f"\n{BOLD}İLAN{RESET}")
    print(f"  Başlık : {job.title}")
    print(f"  Şirket : {job.company}")
    print(f"  URL    : {job.url}")
    print(f"  Puan   : {job.match_score}")

    cv_text = load_cv(cfg.cv_path)

    profile = {}
    if os.path.exists(cfg.profile_path):
        with open(cfg.profile_path, encoding="utf-8") as f:
            profile = json.load(f)

    # CV verisi önbellek
    cache_path = "data/cv_data.json"
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            cv_data = json.load(f)
        print(f"\n{BOLD}CV verisi önbellekten yüklendi.{RESET}")
    else:
        print(f"\n{BOLD}CV ayrıştırılıyor (bir kez)...{RESET}")
        cv_data = llm.parse_cv_data(cv_text)
        os.makedirs("data", exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cv_data, f, ensure_ascii=False, indent=2)

    print(f"  Ad    : {cv_data.get('full_name')}")
    print(f"  Email : {cv_data.get('email')}")

    print(f"\n{BOLD}Tarayıcı açılıyor...{RESET}")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        ctx = browser.new_context(user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ))
        page = ctx.new_page()

        # LinkedIn ise önce giriş yap
        if "linkedin.com" in job.url:
            print(f"\n{BOLD}LinkedIn girişi yapılıyor...{RESET}")
            linkedin_login(page, cfg)
            print(f"  {GREEN}Giriş tamamlandı.{RESET}")

        # İlan sayfasına git
        page.goto(job.url, wait_until="domcontentloaded", timeout=30_000)
        page.wait_for_timeout(3000)

        # LinkedIn ilanıysa önce Başvur/Apply butonunu doğrudan tıkla
        if "linkedin.com" in job.url:
            result = click_linkedin_apply_btn(page, ctx)
            if result and result is not page:
                page = result  # yeni sekmeye geçildi

        # Agent döngüsü başlat (preview=True → submit atlanır)
        run_agent_loop(page, ctx, job, cv_data, llm, cfg, db, profile,
                       max_steps=15, is_preview=True)

        print(f"\n{CYAN}Tarayıcı açık — inceleyebilirsin. Enter ile kapat.{RESET}")
        input()
        browser.close()

    print(f"\n{GREEN}Preview tamamlandı.{RESET}\n")


if __name__ == "__main__":
    main()
