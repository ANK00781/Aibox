"""Runtime configuration for the AI aggregator.

Everything is overridable through environment variables so the same image can
run as the API server or as a browser worker.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("AIAGG_DATA_DIR", BASE_DIR / "data"))
ADAPTERS_DIR = Path(os.environ.get("AIAGG_ADAPTERS_DIR", BASE_DIR / "adapters"))
STATIC_DIR = Path(os.environ.get("AIAGG_STATIC_DIR", BASE_DIR / "static"))

CATALOG_FILE = Path(os.environ.get("AIAGG_CATALOG_FILE", DATA_DIR / "ai_services_list.json"))
ENRICHED_FILE = Path(os.environ.get("AIAGG_ENRICHED_FILE", DATA_DIR / "providers.enriched.json"))

HOST = os.environ.get("AIAGG_HOST", "0.0.0.0")
PORT = int(os.environ.get("AIAGG_PORT", "8080"))

BROWSER_WORKER_URL = os.environ.get("AIAGG_BROWSER_WORKER_URL", "").rstrip("/")
REQUEST_TIMEOUT = float(os.environ.get("AIAGG_REQUEST_TIMEOUT", "90"))
PROVIDER_MAX_WORKERS = int(os.environ.get("AIAGG_MAX_WORKERS", "8"))

CHUNK_CHARS = int(os.environ.get("AIAGG_CHUNK_CHARS", "1800"))
CHUNK_OVERLAP = int(os.environ.get("AIAGG_CHUNK_OVERLAP", "120"))

# How many providers a race/vote strategy fans out to by default.
FANOUT = int(os.environ.get("AIAGG_FANOUT", "3"))

# Catalog entries only auto-enable when an adapter exists AND the transport is
# usable in this deployment. Mocks are always available.
DEFAULT_CATALOG_ENABLED = os.environ.get("AIAGG_DEFAULT_CATALOG_ENABLED", "0") == "1"
DISABLE_DEMOS = os.environ.get("AIAGG_DISABLE_DEMOS", "0") == "1"
