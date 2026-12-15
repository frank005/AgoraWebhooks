"""Data export endpoints."""
import asyncio
import logging
import time
from datetime import datetime, timedelta
from fastapi import Request, HTTPException, Depends
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from sqlalchemy import func
from database import get_db, ChannelSession, WebhookEvent
from models import ExportRequest
from export_service import ExportService
from security import ExportSecurity
from fastapi import APIRouter
from timeutil import utcnow

router = APIRouter()
logger = logging.getLogger(__name__)


# Rate limiting storage (in-memory, per client IP)
rate_limit_storage = {}


def rate_limit(max_requests: int = 100, window_seconds: int = 60):
    """Simple rate limiting decorator"""
    def decorator(func):
        import functools
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            # Get client IP from Request object
            request = None
            for arg in args:
                if isinstance(arg, Request):
                    request = arg
                    break
            
            # Also check kwargs for Request
            if not request:
                for key, value in kwargs.items():
                    if isinstance(value, Request):
                        request = value
                        break
            
            if not request:
                # If no Request found, try to get it from Depends
                # This shouldn't happen, but handle gracefully
                return await _call(*args, **kwargs)
            
            client_ip = request.client.host if request.client else "unknown"
            current_time = time.time()
            
            # Clean old entries
            cutoff_time = current_time - window_seconds
            rate_limit_storage[client_ip] = [
                timestamp for timestamp in rate_limit_storage.get(client_ip, [])
                if timestamp > cutoff_time
            ]
            
            # Check rate limit
            if len(rate_limit_storage.get(client_ip, [])) >= max_requests:
                raise HTTPException(
                    status_code=429, 
                    detail=f"Rate limit exceeded: {max_requests} requests per {window_seconds} seconds"
                )
            
            # Add current request
            if client_ip not in rate_limit_storage:
                rate_limit_storage[client_ip] = []
            rate_limit_storage[client_ip].append(current_time)
            
            return await _call(*args, **kwargs)

        async def _call(*args, **kwargs):
            # Sync endpoints run in the threadpool so they don't block the event loop
            if asyncio.iscoroutinefunction(func):
                return await func(*args, **kwargs)
            return await run_in_threadpool(func, *args, **kwargs)
        return wrapper
    return decorator


@router.post("/api/export/{app_id}")
@rate_limit(max_requests=10, window_seconds=60)  # 10 exports per minute
def export_data(app_id: str, request_body: ExportRequest, http_request: Request, db: Session = Depends(get_db)):
    """Export data for a specific App ID with optional filters"""
    try:
        # Set the app_id from the URL path
        request_body.app_id = app_id
        
        # Parse string dates to datetime objects if they're strings
        if isinstance(request_body.start_date, str):
            request_body.start_date = datetime.fromisoformat(request_body.start_date.replace('Z', '+00:00'))
        if isinstance(request_body.end_date, str):
            request_body.end_date = datetime.fromisoformat(request_body.end_date.replace('Z', '+00:00'))
        
        # Validate export request for security
        validation_result = ExportSecurity.validate_export_request(request_body.model_dump())
        if not validation_result['valid']:
            raise HTTPException(status_code=400, detail=f"Export validation failed: {', '.join(validation_result['errors'])}")
        
        # Use sanitized data
        request_body = ExportRequest(**validation_result['sanitized_data'])
        
        # Validate request
        if not request_body.start_date and not request_body.end_date:
            # Default to last 7 days if no date range provided
            request_body.start_date = utcnow() - timedelta(days=7)
            request_body.end_date = utcnow()
        
        # Create export service
        export_service = ExportService(db)
        
        # Generate export
        export_result = export_service.export_data(request_body)
        
        # Log completion - handle both regular and chunked export formats
        total_records = export_result.get('export_info', {}).get('total_records', 0) or export_result.get('total_records', 0)
        logger.info(f"Export completed for app_id {app_id}: {total_records} records")
        
        # Handle CSV export (zip file) - check for both zip_file (regular) and zip_content (chunked)
        if request_body.format.lower() == "csv":
            if "zip_file" in export_result:
                zip_data = export_result["zip_file"]
                filename = f"agora_export_{app_id}_{request_body.start_date.strftime('%Y%m%d')}_to_{request_body.end_date.strftime('%Y%m%d')}.zip"
                total_records = export_result.get('export_info', {}).get('total_records', 0)
                return Response(
                    content=zip_data,
                    media_type="application/zip",
                    headers={
                        "Content-Disposition": f"attachment; filename={filename}",
                        "X-Total-Records": str(total_records)
                    }
                )
            elif "zip_content" in export_result:
                # Handle chunked export
                zip_data = export_result["zip_content"]
                filename = export_result.get("filename", f"agora_export_{app_id}_{request_body.start_date.strftime('%Y%m%d')}_to_{request_body.end_date.strftime('%Y%m%d')}.zip")
                total_records = export_result.get('total_records', 0)
                return Response(
                    content=zip_data,
                    media_type="application/zip",
                    headers={
                        "Content-Disposition": f"attachment; filename={filename}",
                        "X-Total-Records": str(total_records)
                    }
                )
        
        # Handle JSON export
        return export_result
        
    except ValueError as e:
        logger.error(f"Export validation error for app_id {app_id}: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error exporting data for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/export/{app_id}/channels")
def get_export_channels(app_id: str, db: Session = Depends(get_db)):
    """Get list of channels available for export for a specific App ID"""
    try:
        # Get unique channels for the app
        channels = db.query(ChannelSession.channel_name).filter(
            ChannelSession.app_id == app_id
        ).distinct().all()
        
        channel_list = [{"channel_name": channel[0]} for channel in channels]
        
        return {
            "app_id": app_id,
            "channels": channel_list,
            "total_channels": len(channel_list)
        }
        
    except Exception as e:
        logger.error(f"Error getting export channels for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/export/{app_id}/date-range")
def get_export_date_range(app_id: str, db: Session = Depends(get_db)):
    """Get available date range for export for a specific App ID"""
    try:
        # Get date range from webhook events
        date_range = db.query(
            func.min(WebhookEvent.received_at).label('earliest'),
            func.max(WebhookEvent.received_at).label('latest')
        ).filter(WebhookEvent.app_id == app_id).first()
        
        if not date_range or not date_range.earliest:
            return {
                "app_id": app_id,
                "earliest_date": None,
                "latest_date": None,
                "message": "No data available for export"
            }
        
        return {
            "app_id": app_id,
            "earliest_date": date_range.earliest.isoformat(),
            "latest_date": date_range.latest.isoformat(),
            "total_days": (date_range.latest - date_range.earliest).days + 1
        }
        
    except Exception as e:
        logger.error(f"Error getting export date range for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/api/export/{app_id}/validate")
def validate_export_request(app_id: str, request_body: ExportRequest, db: Session = Depends(get_db)):
    """Validate export request and return limits information"""
    try:
        # Set the app_id from the URL path
        request_body.app_id = app_id
        
        # Parse string dates to datetime objects if they're strings
        if isinstance(request_body.start_date, str):
            request_body.start_date = datetime.fromisoformat(request_body.start_date.replace('Z', '+00:00'))
        if isinstance(request_body.end_date, str):
            request_body.end_date = datetime.fromisoformat(request_body.end_date.replace('Z', '+00:00'))
        
        # Create export service
        export_service = ExportService(db)
        
        # Validate export limits
        validation_result = export_service.validate_export_limits(request_body)
        
        return validation_result
        
    except Exception as e:
        logger.error(f"Error validating export request for {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/api/export/{app_id}/share")
def create_public_share(app_id: str, request_body: ExportRequest):
    """Public share links for exports are not implemented (no token storage yet).
    The dashboard's "Share Link" button uses permalinks instead."""
    raise HTTPException(status_code=501, detail="Public export sharing is not implemented")


@router.get("/api/export/public/{token}")
def get_public_share(token: str):
    """See create_public_share."""
    raise HTTPException(status_code=501, detail="Public export sharing is not implemented")
