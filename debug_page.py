"""Sayfadaki tüm butonları döker — Apply butonunu bulmak için."""
from playwright.sync_api import sync_playwright
from config import load_config

cfg = load_config()
url = "https://www.linkedin.com/jobs/view/4425944173/"

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=False)
    ctx  = browser.new_context()
    page = ctx.new_page()

    # LinkedIn girişi
    page.goto("https://www.linkedin.com/login")
    print("Tarayıcıda giriş yap, sonra Enter'a bas.")
    input("→ Enter: ")

    page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_timeout(4000)  # LinkedIn JS'nin yüklenmesini bekle

    # Tüm butonları ve linkleri dök
    elements = page.evaluate("""
    () => Array.from(document.querySelectorAll('button, a[href]'))
        .filter(el => (el.innerText || '').trim().length > 0)
        .map(el => ({
            tag:   el.tagName,
            text:  (el.innerText || '').trim().slice(0, 80),
            class: el.className.slice(0, 60),
            href:  el.href || '',
        }))
    """)

    print(f"\n{len(elements)} element bulundu:\n")
    for e in elements:
        print(f"  [{e['tag']}] {e['text']:<50} | {e['class'][:40]}")

    input("\nEnter ile kapat.")
    browser.close()
