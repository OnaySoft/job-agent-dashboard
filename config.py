import os
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv

load_dotenv()  # .env dosyasını otomatik yükler


@dataclass
class LLMConfig:
    base_url: str = "http://localhost:11434"
    model: str = "hermes3"
    match_threshold: int = 60  # Bu puanın altındaki ilanlara başvurulmaz


@dataclass
class SearchConfig:
    keywords: list[str] = field(default_factory=lambda: [
        "SOC Analyst",
        "SOC Specialist",
        "SOC Engineer",
        "SOC Team Lead",
        "Incident Response Analyst",
        "Incident Response Engineer",
        "Incident Handler",
        "CSIRT Specialist",
        "CERT Analyst",
        "Threat Hunting Specialist",
        "Proactive Threat Analyst",
        "Cyber Threat Hunter",
        "DFIR Analyst",
        "DFIR Specialist",
        "Computer Forensics Examiner",
        "Cyber Forensics Analyst",
        "SIEM Engineer",
        "SIEM Content Developer",
        "Security Detection Analyst",
        "Cyber Defense Engineer",
    ])
    sites: list[str] = field(default_factory=lambda: ["linkedin", "indeed"])
    location: str = "Tampa, FL"
    remote_only: bool = False
    max_results_per_site: int = 50
    hours_old: int = 24


@dataclass
class GmailConfig:
    address: str = os.environ.get("GMAIL_ADDRESS", "")
    app_password: str = os.environ.get("GMAIL_APP_PASSWORD", "")

    @property
    def enabled(self) -> bool:
        return bool(self.address and self.app_password)


@dataclass
class LinkedInConfig:
    email: str = os.environ.get("LINKEDIN_EMAIL", "")
    password: str = os.environ.get("LINKEDIN_PASSWORD", "")
    headless: bool = True


@dataclass
class Config:
    cv_path: str = "data/cv.pdf"
    profile_path: str = "data/profile.json"
    db_path: str = "data/jobs.db"
    log_dir: str = "logs"

    llm: LLMConfig = field(default_factory=LLMConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    linkedin: LinkedInConfig = field(default_factory=LinkedInConfig)
    gmail: GmailConfig = field(default_factory=GmailConfig)


def load_config(**overrides) -> Config:
    cfg = Config()
    for key, value in overrides.items():
        if hasattr(cfg, key):
            setattr(cfg, key, value)
    return cfg
