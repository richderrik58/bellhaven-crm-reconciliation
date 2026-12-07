"""Settings in one place. Nothing else in the project hard-codes a URL or a name."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "review.db"

SITE_BASE = "https://analyst-assessment-production.up.railway.app"
API_BASE = SITE_BASE + "/api/v1"

# The operator we are reconciling, exactly as its parent account is named in the CRM.
PARENT_NAME = "Bellhaven Senior Living (Parent Account)"

# Website wording -> CRM care_type value.
CARE_TYPE_MAP = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Independent Living": "Independent Living",
}

# Operators Bellhaven has absorbed, most complete acquisition first (source: the
# website's About page: Harborview joined in 2025, "select" Cedar Trail communities
# in 2026). Used ONLY as a last tie-break when several non-Bellhaven accounts sit at
# one address and nothing else separates them.
ACQUIRED_PARENTS = [
    "Harborview Care Group (Parent Account)",
    "Cedar Trail Communities (Parent Account)",
]

# Safety valve for the daily run: if the scrape returns fewer than this share of
# the locations we saw last time, assume the website is broken and stop before
# flagging healthy accounts as "no longer on the website".
MIN_SCRAPE_RATIO = 0.8


def load_token() -> str:
    """Read the CRM token from the environment, or from a local .env file."""
    token = os.environ.get("CRM_TOKEN")
    env_file = ROOT / ".env"
    if not token and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("CRM_TOKEN="):
                token = line.split("=", 1)[1].strip()
    if not token:
        raise SystemExit("Set CRM_TOKEN in the environment or in a .env file.")
    return token


def crm_browser_url() -> str:
    """Optional link to the read-only CRM browser, so the review app can link each account to it.
    It contains the personal token, so it lives in .env (CRM_BROWSER_URL), never in the code."""
    url = os.environ.get("CRM_BROWSER_URL", "")
    env_file = ROOT / ".env"
    if not url and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("CRM_BROWSER_URL="):
                url = line.split("=", 1)[1].strip()
    return url.rstrip("/")
