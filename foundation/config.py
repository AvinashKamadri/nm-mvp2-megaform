"""Shared foundation settings. Identical in both MVP repos (checked by tools/check_foundation_sync.py).

Everything comes from environment variables (a local .env file is loaded if present).
Secrets are never stored here: the Gemini key is read at runtime from the file named in
GEMINI_API_KEY_FILE and is never printed, logged or copied.
"""
import os
from pathlib import Path

FOUNDATION_DIR = Path(__file__).resolve().parent
REPO_DIR = FOUNDATION_DIR.parent
SNAPSHOT_DIR = FOUNDATION_DIR / "snapshot"


def _load_dotenv():
    env = REPO_DIR / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

# Which MVP this repo is ("mvp1" or "mvp2"); stamped on every log line.
MVP = os.environ.get("NM_MVP", "unset")

# Model: one exact model and one configuration for both MVPs (experiment rule).
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-argon")
GEMINI_API_KEY_FILE = os.environ.get("GEMINI_API_KEY_FILE", "")
# Endpoint style: "auto" picks by key type. Keys starting "AQ." are Vertex AI express-mode keys;
# keys starting "AIza" are Google AI Studio keys. Same model and request body either way.
GEMINI_API_STYLE = os.environ.get("GEMINI_API_STYLE", "auto")  # auto | vertex_express | ai_studio
GEMINI_ENDPOINTS = {
    "ai_studio": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
    "vertex_express": "https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent",
}
GEMINI_EMBED_MODEL = os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
GEMINI_EMBED_ENDPOINTS = {
    "ai_studio": "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents",
    "vertex_express": "https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:predict",
}
GEMINI_EMBED_DIM = int(os.environ.get("GEMINI_EMBED_DIM", "3072"))  # length of fake-mode vectors only
GEMINI_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "medium")  # low | medium | high
GEMINI_MAX_OUTPUT_TOKENS = int(os.environ.get("GEMINI_MAX_OUTPUT_TOKENS", "8192"))
GEMINI_TIMEOUT_S = float(os.environ.get("GEMINI_TIMEOUT_S", "120"))
RUN_SPEND_CAP_USD = float(os.environ.get("RUN_SPEND_CAP_USD", "5"))

# Price per 1M tokens (USD), by date the price applies from. Thinking tokens bill as output.
GEMINI_PRICES = {
    "gemini-4-argon": [("2000-01-01", 2.00, 10.00), ("2026-12-01", 4.00, 20.00)],
    "gemini-3.8-flash": [("2000-01-01", 0.75, 3.75), ("2027-01-01", 1.50, 7.50)],
    "gemini-embedding-001": [("2000-01-01", 0.15, 0.0)],
}

# Price per 1M CACHED input tokens (Gemini implicit/explicit context caching; usageMetadata.cachedContentTokenCount).
# Cached tokens are part of promptTokenCount and bill at this rate instead of the input rate. A model missing here is
# priced at its full input rate (conservative). Source: Google AI Studio pricing page, read 2026-11-27.
GEMINI_CACHE_PRICES = {
    "gemini-4-argon": [("2000-01-01", 0.10), ("2026-12-01", 0.20)],
    "gemini-3.8-flash": [("2000-01-01", 0.075), ("2027-01-01", 0.15)],
}

# L1 only. The adapter refuses any address that looks like live Stevie.
L1_BASE_URL = os.environ.get("L1_BASE_URL", "http://localhost:18000")
FORBIDDEN_HOST_PARTS = ("stevieawards.com", "the-stevie-awards", "stevie-awards.com")

LOG_DIR = Path(os.environ.get("NM_LOG_DIR", str(REPO_DIR / "logs")))
