"""Agora NCS webhook intake."""
import json
import logging
import hashlib
import hmac
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from config import Config
from models import WebhookRequest
from webhook_processor import WebhookProcessor
from security import WebhookValidator
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


# One processor for the whole app: it serialises webhook processing internally
webhook_processor = WebhookProcessor()


def _ncs_secret_for(app_id: str) -> str:
    return Config.NCS_SECRETS.get(app_id) or Config.NCS_SECRET


def _verify_ncs_signature(app_id: str, body: bytes, headers) -> bool:
    """Verify Agora NCS signatures (Agora-Signature-V2 = HMAC-SHA256, Agora-Signature = HMAC-SHA1,
    both hex digests of the raw body keyed with the NCS secret from Agora Console)."""
    secret = _ncs_secret_for(app_id)
    if not secret:
        return not Config.NCS_REQUIRE_SIGNATURE
    key = secret.encode("utf-8")
    sig_v2 = headers.get("agora-signature-v2")
    if sig_v2:
        expected = hmac.new(key, body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig_v2.strip().lower())
    sig_v1 = headers.get("agora-signature")
    if sig_v1:
        expected = hmac.new(key, body, hashlib.sha1).hexdigest()
        return hmac.compare_digest(expected, sig_v1.strip().lower())
    return False


# Only RTC channel events (productId 1) are modelled. Other Agora products
# (Conversational AI, moderation, recording, ...) are acknowledged and skipped
# so NCS doesn't retry them forever.
SUPPORTED_PRODUCT_IDS = {1}


@router.post("/{app_id}/webhooks")
# @rate_limit(max_requests=1000, window_seconds=60)  # Temporarily disabled for testing
async def receive_webhook(app_id: str, request: Request):
    """Receive webhook from Agora for specific App ID"""
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")
    
    logger.debug(f"Received webhook from {client_ip} for app_id: {app_id}, User-Agent: {user_agent}")
    
    try:
        # Validate App ID
        if not WebhookValidator.validate_app_id(app_id):
            logger.warning(f"Invalid App ID format: {app_id}")
            raise HTTPException(status_code=400, detail="Invalid App ID format")
        
        # Get raw body
        body = await request.body()
        logger.debug(f"Webhook body length: {len(body)} bytes")
        
        # Validate payload size
        if not WebhookValidator.validate_payload_size(body.decode('utf-8')):
            logger.warning(f"Payload too large from {client_ip}")
            raise HTTPException(status_code=413, detail="Payload too large")
        
        # Verify the NCS signature before trusting anything in the body
        if not _verify_ncs_signature(app_id, body, request.headers):
            logger.warning(f"Rejected webhook with missing/invalid NCS signature from {client_ip} for app_id: {app_id}")
            raise HTTPException(status_code=401, detail="Invalid signature")
        
        # Acknowledge (but skip) products other than RTC channel events
        try:
            raw = json.loads(body)
        except ValueError:
            raw = None
        if isinstance(raw, dict) and raw.get("productId") not in SUPPORTED_PRODUCT_IDS:
            logger.info(f"Ignoring unsupported webhook productId={raw.get('productId')} eventType={raw.get('eventType')} for app_id: {app_id}")
            return JSONResponse(content={"status": "ignored", "message": "Unsupported product"})
        
        # Parse webhook data
        try:
            webhook_data = WebhookRequest.model_validate_json(body)
            logger.debug(f"Parsed webhook: noticeId={webhook_data.noticeId}, eventType={webhook_data.eventType}")
        except Exception as e:
            logger.error(f"Failed to parse webhook data from {client_ip}: {e}")
            logger.error(f"Raw body: {body.decode('utf-8', errors='ignore')[:500]}")
            raise HTTPException(status_code=400, detail="Invalid webhook data")
        
        # Process in a worker thread so DB work doesn't block the event loop
        await run_in_threadpool(webhook_processor.process_webhook, app_id, webhook_data, body.decode('utf-8'))
        
        logger.info(f"Webhook processed successfully for app_id: {app_id}, event_type: {webhook_data.eventType}, product_id: {webhook_data.productId}, platform: {webhook_data.payload.platform}, reason: {webhook_data.payload.reason}, from: {client_ip}")
        return JSONResponse(content={"status": "success", "message": "Webhook processed"})
        
    except HTTPException as he:
        logger.error(f"HTTP error processing webhook from {client_ip} for app_id {app_id}: {he.detail}")
        raise
    except Exception as e:
        logger.error(f"Error processing webhook for app_id {app_id} from {client_ip}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/debug/cache")
async def debug_cache():
    """Debug endpoint to check webhook processor cache status"""
    return webhook_processor.get_cache_stats()
