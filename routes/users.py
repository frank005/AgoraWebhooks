"""Per-user metrics and analytics endpoints."""
import logging
from fastapi import HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy import desc
from database import get_db, ChannelSession
from models import UserDetailResponse
from analytics_utils import get_platform_name, get_product_name
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/user/{app_id}/{uid}")
def get_user_metrics(app_id: str, uid: int, db: Session = Depends(get_db)):
    """Get metrics for a specific user"""
    try:
        # Get user sessions
        sessions = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.uid == uid
        ).order_by(desc(ChannelSession.join_time)).all()
        
        # Group by channel
        channel_stats = {}
        for session in sessions:
            channel = session.channel_name
            if channel not in channel_stats:
                channel_stats[channel] = {
                    'total_minutes': 0,
                    'session_count': 0
                }
            
            channel_stats[channel]['total_minutes'] += (session.duration_seconds or 0) / 60.0
            channel_stats[channel]['session_count'] += 1
        
        return {
            "uid": uid,
            "app_id": app_id,
            "channel_stats": channel_stats,
            "total_sessions": len(sessions)
        }
        
    except Exception as e:
        logger.error(f"Error getting user metrics for {app_id}/{uid}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/user/{app_id}/{uid}/detailed")
def get_user_detailed_analytics(app_id: str, uid: int, db: Session = Depends(get_db)):
    """Get detailed user analytics including role switches, platform distribution, and quality insights"""
    try:
        # Get all sessions for this user
        sessions = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.uid == uid
        ).order_by(desc(ChannelSession.join_time)).all()
        
        if not sessions:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Calculate comprehensive metrics
        total_channels_joined = len(set(s.channel_name for s in sessions))
        total_active_minutes = sum(s.duration_seconds or 0 for s in sessions) / 60.0
        total_role_switches = sum(s.role_switches or 0 for s in sessions)
        
        # Platform distribution
        platform_counts = {}
        for session in sessions:
            if session.platform:
                platform_name = get_platform_name(session.platform)
                platform_counts[platform_name] = platform_counts.get(platform_name, 0) + 1
        
        # Quality metrics based on reason codes
        avg_session_length = total_active_minutes / len(sessions) if sessions else 0
        
        # Categorize exits by reason codes
        good_exits = len([s for s in sessions if s.reason == 1])  # Normal leave
        network_timeouts = len([s for s in sessions if s.reason == 2])  # Connection timeout
        permission_issues = len([s for s in sessions if s.reason == 3])  # Permissions issue
        server_issues = len([s for s in sessions if s.reason == 4])  # Server load adjustment
        device_switches = len([s for s in sessions if s.reason == 5])  # Device switch
        ip_switching = len([s for s in sessions if s.reason == 9])  # Multiple IP addresses
        network_issues = len([s for s in sessions if s.reason == 10])  # Network connection problems
        churn_events = len([s for s in sessions if s.reason == 999])  # Abnormal user
        other_issues = len([s for s in sessions if s.reason == 0])  # Other reasons
        
        failed_calls = len([s for s in sessions if (s.duration_seconds or 0) < 5])
        spike_detection_score = churn_events / len(sessions) if sessions else 0
        
        # Product breakdown
        product_breakdown = {}
        for session in sessions:
            product_name = get_product_name(session.product_id)
            minutes = (session.duration_seconds or 0) / 60.0
            product_breakdown[product_name] = product_breakdown.get(product_name, 0) + minutes
        
        # Channels list with details
        channels_list = []
        channel_stats = {}
        for session in sessions:
            channel = session.channel_name
            if channel not in channel_stats:
                channel_stats[channel] = {
                    'total_minutes': 0,
                    'session_count': 0,
                    'role_switches': 0,
                    'is_host': False,
                    'communication_mode': 0,
                    'last_activity': session.join_time
                }
            
            channel_stats[channel]['total_minutes'] += (session.duration_seconds or 0) / 60.0
            channel_stats[channel]['session_count'] += 1
            channel_stats[channel]['role_switches'] += session.role_switches or 0
            # Check if user was host/broadcaster
            # Host can be: broadcaster (communication_mode=0, is_host=True) OR communication host (communication_mode=1, is_host=True)
            if session.is_host:
                channel_stats[channel]['is_host'] = True
            # Use the communication_mode from the most recent session for this channel
            if session.join_time > channel_stats[channel]['last_activity']:
                channel_stats[channel]['communication_mode'] = session.communication_mode or 0
                channel_stats[channel]['last_activity'] = session.join_time
        
        for channel, stats in channel_stats.items():
            channels_list.append({
                'channel_name': channel,
                'total_minutes': round(stats['total_minutes'], 2),
                'session_count': stats['session_count'],
                'role_switches': stats['role_switches'],
                'is_host': stats['is_host'],
                'communication_mode': stats['communication_mode'],
                'last_activity': stats['last_activity'].isoformat()
            })
        
        # Quality insights based on reason codes
        quality_insights = []
        
        # High impact issues
        if churn_events > 0:
            quality_insights.append(f"🔴 User {uid} experienced {churn_events} abnormal leaves (reason=999) - frequent join/leave")
        if other_issues > 0:
            quality_insights.append(f"🔴 {other_issues} unknown issues (reason=0) - investigate further")
        
        # Medium impact issues
        if network_timeouts > 0:
            quality_insights.append(f"🟡 {network_timeouts} connection timeouts (reason=2) - network instability")
        if network_issues > 0:
            quality_insights.append(f"🟡 {network_issues} network connection problems (reason=10) - check connectivity")
        if ip_switching > 0:
            quality_insights.append(f"🟡 {ip_switching} IP switching events (reason=9) - VPN or multiple IPs detected")
        if server_issues > 0:
            quality_insights.append(f"🟡 {server_issues} server load adjustments (reason=4) - Agora server issues")
        
        # Low impact issues
        if permission_issues > 0:
            quality_insights.append(f"🟢 {permission_issues} permission issues (reason=3) - admin actions")
        if device_switches > 0:
            quality_insights.append(f"🟢 {device_switches} device switches (reason=5) - user behavior")
        
        # Good indicators
        if good_exits > 0:
            quality_insights.append(f"✅ {good_exits} normal exits (reason=1) - good user experience")
        
        # Other quality indicators
        if failed_calls > 0:
            quality_insights.append(f"📞 {failed_calls} failed calls detected (duration < 5s)")
        if total_role_switches > 5:
            quality_insights.append(f"🔄 High role switching activity: {total_role_switches} switches")
        if avg_session_length < 1:
            quality_insights.append(f"⏱️ Short average session length: {avg_session_length:.1f} minutes")
        
        # Collect SID from sessions - get the most recent non-null SID
        sid = None
        for session in sorted(sessions, key=lambda s: s.join_time, reverse=True):
            if session.sid:
                sid = session.sid
                break
        
        return UserDetailResponse(
            uid=uid,
            app_id=app_id,
            total_channels_joined=total_channels_joined,
            total_active_minutes=round(total_active_minutes, 2),
            total_role_switches=total_role_switches,
            platform_distribution=platform_counts,
            avg_session_length=round(avg_session_length, 2),
            spike_detection_score=round(spike_detection_score, 3),
            churn_events=churn_events,
            failed_calls=failed_calls,
            product_breakdown={k: round(v, 2) for k, v in product_breakdown.items()},
            channels_list=channels_list,
            quality_insights=quality_insights,
            sid=sid
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting detailed user analytics for {app_id}/{uid}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
