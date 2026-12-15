"""
Security configuration and utilities for Agora Webhooks Server
"""

from typing import Dict, Any
from datetime import datetime

class SecurityConfig:
    """Security configuration settings"""
    
    # Export limits
    MAX_EXPORT_RECORDS = 100000
    MAX_EXPORT_DAYS = 30
    CHUNK_THRESHOLD = 10000
    
    # Security headers
    SECURITY_HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; connect-src 'self' https://cdn.jsdelivr.net;",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains"
    }
    
    # Webhook validation
    WEBHOOK_TIMEOUT = 30  # seconds
    MAX_PAYLOAD_SIZE = 1024 * 1024  # 1MB

class WebhookValidator:
    """Webhook payload validation and security checks"""
    
    @staticmethod
    def validate_payload_size(payload: str, max_size: int = SecurityConfig.MAX_PAYLOAD_SIZE) -> bool:
        """Validate webhook payload size"""
        return len(payload.encode('utf-8')) <= max_size
    
    @staticmethod
    def validate_app_id(app_id: str) -> bool:
        """Validate App ID format"""
        if not app_id or len(app_id) < 10:
            return False
        
        # Basic format validation (adjust based on your App ID format)
        return app_id.replace('-', '').replace('_', '').isalnum()
    
    @staticmethod
    def sanitize_input(input_str: str) -> str:
        """Basic input sanitization"""
        if not input_str:
            return ""
        
        # Remove potentially dangerous characters
        dangerous_chars = ['<', '>', '"', "'", '&', ';', '(', ')', '|', '`', '$']
        for char in dangerous_chars:
            input_str = input_str.replace(char, '')
        
        return input_str.strip()

class ExportSecurity:
    """Export-specific security measures"""
    
    @staticmethod
    def validate_export_request(request_data: Dict[str, Any]) -> Dict[str, Any]:
        """Validate export request for security and limits"""
        errors = []
        warnings = []
        
        # Check date range
        if request_data.get('start_date') and request_data.get('end_date'):
            start_date = request_data['start_date']
            end_date = request_data['end_date']
            
            if isinstance(start_date, str):
                start_date = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            if isinstance(end_date, str):
                end_date = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            
            date_diff = end_date - start_date
            if date_diff.days > SecurityConfig.MAX_EXPORT_DAYS:
                errors.append(f"Date range cannot exceed {SecurityConfig.MAX_EXPORT_DAYS} days")
        
        # Check app_id
        if not WebhookValidator.validate_app_id(request_data.get('app_id', '')):
            errors.append("Invalid App ID format")
        
        # Check channel name if provided
        if 'channel_name' in request_data and request_data['channel_name']:
            sanitized_channel = WebhookValidator.sanitize_input(request_data['channel_name'])
            if sanitized_channel != request_data['channel_name']:
                warnings.append("Channel name was sanitized")
                request_data['channel_name'] = sanitized_channel
        
        return {
            'valid': len(errors) == 0,
            'errors': errors,
            'warnings': warnings,
            'sanitized_data': request_data
        }
