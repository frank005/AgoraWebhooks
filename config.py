import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    # Database Configuration
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./agora_webhooks.db")
    
    # Server Configuration
    # nginx terminates TLS and proxies to this address
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "8080"))
    
    # Security
    # Agora NCS signature verification. NCS_SECRET applies to every App ID;
    # NCS_SECRETS="appid1:secret1,appid2:secret2" sets per-App-ID secrets.
    NCS_SECRET = os.getenv("NCS_SECRET", "").strip()
    NCS_SECRETS = {
        k.strip(): v.strip()
        for k, v in (pair.split(":", 1) for pair in os.getenv("NCS_SECRETS", "").split(",") if ":" in pair)
    }
    # When true, webhooks for App IDs without a configured secret are rejected.
    NCS_REQUIRE_SIGNATURE = os.getenv("NCS_REQUIRE_SIGNATURE", "false").lower() == "true"

    # Dashboard/API HTTP Basic auth (everything except the webhook endpoint and /health)
    DASHBOARD_USERNAME = os.getenv("DASHBOARD_USERNAME", "")
    DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")

    # Comma-separated list of origins allowed to call the API cross-origin ("*" = any, the default)
    CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
    
    # Logging
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    LOG_FILE = os.getenv("LOG_FILE", "agora_webhooks.log")
    LOG_MAX_MB = int(os.getenv("LOG_MAX_MB", "20"))
    LOG_BACKUP_COUNT = int(os.getenv("LOG_BACKUP_COUNT", "5"))
