import json
import logging
import requests
from typing import Optional

logger = logging.getLogger(__name__)

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "llama3.1:8b"


class OllamaClient:
    def __init__(self, model: str = DEFAULT_MODEL, base_url: str = OLLAMA_BASE_URL):
        self.model = model
        self.base_url = base_url
        self._verify_connection()

    def _verify_connection(self):
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            models = [m["name"] for m in resp.json().get("models", [])]
            if not any(self.model in m for m in models):
                logger.warning(f"Model '{self.model}' bulunamadı. Mevcut: {models}")
        except requests.exceptions.ConnectionError:
            raise RuntimeError(
                f"Ollama'ya bağlanılamadı ({self.base_url}). "
                "'ollama serve' çalışıyor mu?"
            )

    def _chat(self, prompt: str, system: str = "", temperature: float = 0.2) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "options": {"temperature": temperature},
        }
        try:
            resp = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=120,
            )
            resp.raise_for_status()
            return resp.json()["message"]["content"].strip()
        except requests.exceptions.Timeout:
            logger.error("Ollama yanıt vermedi (timeout)")
            raise
        except Exception as e:
            logger.error(f"Ollama isteği başarısız: {e}")
            raise

    def match_score(self, cv_text: str, job_description: str) -> dict:
        """
        CV ile iş ilanını karşılaştırır.
        Döner: {"score": int (0-100), "reasons": list[str], "missing_skills": list[str]}
        """
        system = (
            "Sen bir insan kaynakları uzmanısın. "
            "CV ile iş ilanını karşılaştırarak JSON formatında yanıt verirsin. "
            "Sadece JSON döndür, başka açıklama ekleme."
        )
        prompt = f"""
Aşağıdaki CV ve iş ilanını karşılaştır.

CV:
{cv_text}

İş İlanı:
{job_description}

Şu formatta JSON döndür:
{{
  "score": <0-100 arası eşleşme puanı>,
  "reasons": ["neden uygun olduğuna dair maddeler"],
  "missing_skills": ["CV'de eksik olan beceriler"],
  "summary": "kısa Türkçe özet"
}}
"""
        raw = self._chat(prompt, system=system)
        return self._parse_json(raw, fallback={"score": 0, "reasons": [], "missing_skills": [], "summary": ""})

    def generate_cover_letter(self, cv_text: str, job_description: str, company: str, position: str) -> str:
        """Kişiselleştirilmiş ön yazı üretir."""
        system = (
            "Sen profesyonel bir kariyer danışmanısın. "
            "Kısa, özgün ve ikna edici ön yazılar yazarsın. "
            "Türkçe veya İngilizce yaz — iş ilanının diline göre karar ver."
        )
        prompt = f"""
Aşağıdaki CV ve iş ilanı için {company} şirketine, {position} pozisyonu için ön yazı yaz.

CV:
{cv_text}

İş İlanı:
{job_description}

Kurallar:
- 3 paragraf, maksimum 250 kelime
- İlk paragraf: neden bu şirkete başvuruyorum
- İkinci paragraf: öne çıkan 2-3 somut başarım
- Üçüncü paragraf: kapanış ve iletişim daveti
- Şablona benzetme, kişiselleştir
"""
        return self._chat(prompt, system=system, temperature=0.5)

    def extract_job_requirements(self, job_description: str) -> dict:
        """
        İş ilanından yapılandırılmış veri çıkarır.
        Döner: {"title", "company", "location", "required_skills", "experience_years", "remote"}
        """
        system = "İş ilanlarından yapılandırılmış veri çıkaran bir araçsın. Sadece JSON döndür."
        prompt = f"""
Aşağıdaki iş ilanından bilgileri çıkar:

{job_description}

Şu formatta JSON döndür:
{{
  "title": "pozisyon adı",
  "company": "şirket adı",
  "location": "konum",
  "required_skills": ["beceri listesi"],
  "experience_years": <tahmini yıl sayısı veya null>,
  "remote": <true/false/null>,
  "salary_range": "maaş aralığı veya null"
}}
"""
        raw = self._chat(prompt, system=system)
        return self._parse_json(raw, fallback={
            "title": "", "company": "", "location": "",
            "required_skills": [], "experience_years": None,
            "remote": None, "salary_range": None,
        })

    def parse_cv_data(self, cv_text: str) -> dict:
        """CV'den yapılandırılmış kişisel bilgileri çıkarır."""
        system = "CV'den kişisel bilgileri çıkaran bir araçsın. Sadece JSON döndür."
        prompt = f"""
Aşağıdaki CV'den bilgileri çıkar:

{cv_text}

Şu formatta JSON döndür:
{{
  "full_name": "Ad Soyad",
  "email": "email@ornek.com",
  "phone": "telefon numarası",
  "location": "Şehir, Eyalet",
  "linkedin_url": "linkedin profil url veya boş string",
  "years_of_experience": <toplam deneyim yılı, sayı>,
  "current_title": "mevcut veya son ünvan",
  "summary": "kısa profesyonel özet",
  "skills": ["beceri listesi"],
  "education": "en yüksek eğitim bilgisi",
  "certifications": ["sertifika listesi"]
}}
"""
        raw = self._chat(prompt, system=system)
        return self._parse_json(raw, fallback={
            "full_name": "", "email": "", "phone": "", "location": "",
            "linkedin_url": "", "years_of_experience": 0, "current_title": "",
            "summary": "", "skills": [], "education": "", "certifications": [],
        })

    def fill_form_fields(self, fields: list[dict], cv_data: dict, cover_letter: str, job_title: str, company: str, profile: dict | None = None) -> dict:
        """
        Sayfadaki form alanlarına ne yazılacağına karar verir.
        fields: [{"label": str, "type": str, "name": str, "id": str, "required": bool, "options": list}]
        Döner: {"field_id_or_name": "doldurulacak değer"}
        """
        system = (
            "Sen bir iş başvurusu asistanısın. "
            "Form alanlarını CV bilgileriyle eşleştirip doldurursun. "
            "Sadece JSON döndür."
        )
        profile_section = ""
        if profile:
            profile_section = f"""
Standart başvuru soruları için önceden belirlenmiş cevaplar:
{json.dumps(profile, ensure_ascii=False, indent=2)}
"""

        prompt = f"""
Aşağıdaki iş başvurusu formunu doldurmam gerekiyor.
Pozisyon: {job_title} @ {company}

Aday bilgileri:
{json.dumps(cv_data, ensure_ascii=False, indent=2)}
{profile_section}
Ön yazı:
{cover_letter}

Form alanları:
{json.dumps(fields, ensure_ascii=False, indent=2)}

Her alan için uygun değeri belirle.
Kurallar:
- "type": "file" olan alanları atla (bunlar CV yükleme alanları, ayrıca işlenir)
- "type": "checkbox" veya "radio" için "true"/"false" ya da seçenek değerini yaz
- "options" listesi varsa listeden uygun birini seç
- Bilmediğin alanı boş bırak ("")
- required=true olan alanları mutlaka doldur

Şu formatta JSON döndür (key = alanın "id" değeri, yoksa "name" değeri):
{{
  "alan_id_veya_name": "doldurulacak değer",
  ...
}}
"""
        raw = self._chat(prompt, system=system, temperature=0.1)
        return self._parse_json(raw, fallback={})

    def decide_action(self, url: str, page_state: dict, cv_data: dict,
                      job_title: str, company: str,
                      profile: dict | None = None,
                      credentials: dict | None = None) -> dict:
        """
        Sayfa içeriğine bakarak bir sonraki adıma karar verir.
        Returns: {"action": str, "reasoning": str, "steps": list}
        """
        system = (
            "You are an intelligent job application agent controlling a browser. "
            "Analyze the web page state and return ONLY a JSON object describing the next action. "
            "No markdown, no explanation outside the JSON."
        )

        cred_hint = ""
        if credentials:
            cred_hint = f"\nStored credentials for this domain: email={credentials.get('email')}, password={credentials.get('password')}"
        elif cv_data.get("email"):
            cred_hint = f"\nApplicant email: {cv_data.get('email')}"

        profile_hint = ""
        if profile:
            p = profile.get("personal", {})
            profile_hint = (
                f"\nApplicant: {cv_data.get('full_name')}, {p.get('phone','')}, "
                f"{p.get('city','')}, {p.get('state','')}"
            )

        prompt = f"""
You are applying for: {job_title} at {company}
Current URL: {url}
Page title: {page_state.get('title', '')}
{cred_hint}{profile_hint}

=== VISIBLE TEXT (first 1500 chars) ===
{page_state.get('text', '')[:1500]}

=== VISIBLE BUTTONS ===
{json.dumps(page_state.get('buttons', [])[:20], ensure_ascii=False)}

=== FORM INPUTS ===
{json.dumps(page_state.get('inputs', [])[:20], ensure_ascii=False)}

=== LINKS ===
{json.dumps(page_state.get('links', [])[:10], ensure_ascii=False)}

Has file upload: {page_state.get('has_file_input', False)}

Decide the single next action. Return ONLY this JSON (no trailing text):
{{
  "action": "<login|register|click_apply|fill_form|upload_cv|handle_2fa|done|stuck>",
  "reasoning": "<one sentence>",
  "steps": [
    {{"type": "fill",   "selector": "<css>", "value": "<value>"}},
    {{"type": "click",  "selector": "<css>", "fallback_text": "<button text>"}},
    {{"type": "submit"}},
    {{"type": "upload_cv"}}
  ]
}}

Rules:
- login: email+password form visible → fill credentials, submit (NOT Apple/Google/Facebook buttons)
  → use selector 'form button[type="submit"]' for submit
- register: create account / sign up form → fill name, email, password fields
- click_apply: any of these buttons/links visible → click it:
    English: "Apply", "Apply now", "Apply for this job", "Apply on company website", "Apply today", "Start application"
    Turkish: "Başvur", "Şimdi başvur", "Başvuru yap", "Şirket web sitesinde başvur", "Başvuruya başla"
    → For LinkedIn, prefer aria-label selectors: 'a[aria-label*="Apply on company"]' or 'a[aria-label*="sitesinde başvur"]' or 'a[aria-label*="Başvur"]'
- fill_form: job application form with multiple fields → fill all visible required fields
- upload_cv: file upload input for resume/CV → add upload_cv step
- handle_2fa: verification code / captcha / 2FA prompt visible
- done: "Thank you", "Application submitted", "Successfully applied", "We received your application"
- stuck: none of the above applies
"""
        raw = self._chat(prompt, system=system, temperature=0.1)
        return self._parse_json(raw, fallback={
            "action": "stuck",
            "reasoning": "LLM parse error",
            "steps": [],
        })

    def should_apply(self, score: int, threshold: int = 60) -> bool:
        return score >= threshold

    @staticmethod
    def _parse_json(text: str, fallback: dict) -> dict:
        # Markdown code block içindeyse temizle
        if "```" in text:
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        try:
            return json.loads(text.strip())
        except json.JSONDecodeError:
            logger.warning(f"JSON parse başarısız, fallback kullanılıyor. Ham yanıt: {text[:200]}")
            return fallback


def load_cv(cv_path: str) -> str:
    """CV dosyasını okur. PDF, txt ve md desteklenir."""
    if cv_path.lower().endswith(".pdf"):
        return _read_pdf(cv_path)
    with open(cv_path, "r", encoding="utf-8") as f:
        return f.read()


def _read_pdf(path: str) -> str:
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            pages = [p.extract_text() or "" for p in pdf.pages]
        return "\n".join(pages).strip()
    except ImportError:
        raise RuntimeError(
            "PDF okumak için 'pdfplumber' gerekli: pip install pdfplumber"
        )
