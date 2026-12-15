"""Session analytics helpers shared by the route modules."""
import logging
from datetime import datetime
from database import WebhookEvent
from mappings import PLATFORM_MAPPING, PRODUCT_ID_MAPPING

logger = logging.getLogger(__name__)


def calculate_role_minutes_from_events(sessions, role_events, channel_session_id, db=None):
    """Calculate host/audience minutes by splitting user presence segments at role changes"""
    host_minutes = 0.0
    audience_minutes = 0.0
    
    # Group sessions by user
    user_sessions = {}
    for session in sessions:
        if session.uid not in user_sessions:
            user_sessions[session.uid] = []
        user_sessions[session.uid].append(session)
    
    # Process each user's sessions
    for uid, user_session_list in user_sessions.items():
        # Get role events for this user in this channel session, sorted by timestamp
        user_role_events = [
            re for re in role_events 
            if re.uid == uid and re.channel_session_id == channel_session_id
        ]
        user_role_events.sort(key=lambda x: x.ts)
        
        # Process each session for this user
        for session in user_session_list:
            if not session.join_time or not session.leave_time:
                continue
            
            join_ts = int(session.join_time.timestamp())
            leave_ts = int(session.leave_time.timestamp())
            
            # Get role events that occurred during this session
            session_role_events = [
                re for re in user_role_events
                if join_ts <= re.ts <= leave_ts
            ]
            
            # Determine initial role: look at join webhook event if available, otherwise infer from first role event
            initial_role = None
            if db:
                # Try to find the join event for this session
                join_event = db.query(WebhookEvent).filter(
                    WebhookEvent.app_id == session.app_id,
                    WebhookEvent.channel_name == session.channel_name,
                    WebhookEvent.channel_session_id == channel_session_id,
                    WebhookEvent.uid == uid,
                    WebhookEvent.event_type.in_([103, 105, 107]),  # Join events
                    WebhookEvent.ts >= join_ts - 5,  # Allow small time difference
                    WebhookEvent.ts <= join_ts + 5
                ).order_by(WebhookEvent.ts).first()
                
                if join_event:
                    # 103/107 = host, 105 = audience
                    initial_role = 'host' if join_event.event_type in [103, 107] else 'audience'
            
            # If couldn't determine from join event, infer from first role event or use session.is_host
            if initial_role is None:
                if session_role_events:
                    # If first role event switches TO host (111), initial was audience
                    # If first role event switches TO audience (112), initial was host
                    first_event = session_role_events[0]
                    initial_role = 'audience' if first_event.new_role == 111 else 'host'
                else:
                    # No role events, use session.is_host (which should reflect initial role)
                    initial_role = 'host' if session.is_host else 'audience'
            
            # If no role events, use the entire session duration with initial role
            if not session_role_events:
                duration_minutes = (session.duration_seconds or 0) / 60.0
                if initial_role == 'host':
                    host_minutes += duration_minutes
                else:
                    audience_minutes += duration_minutes
                continue
            
            # Split session at role change points
            current_role = initial_role
            last_ts = join_ts
            for role_event in session_role_events:
                # Calculate duration from last_ts to this role event
                if last_ts < role_event.ts:
                    segment_duration = (role_event.ts - last_ts) / 60.0
                    if current_role == 'host':
                        host_minutes += segment_duration
                    else:
                        audience_minutes += segment_duration
                    
                    last_ts = role_event.ts
                
                # Update current role based on event
                current_role = 'host' if role_event.new_role == 111 else 'audience'
            
            # Add remaining segment from last role event to leave
            if last_ts < leave_ts:
                segment_duration = (leave_ts - last_ts) / 60.0
                if current_role == 'host':
                    host_minutes += segment_duration
                else:
                    audience_minutes += segment_duration
    
    return host_minutes, audience_minutes


def calculate_max_concurrency(sessions):
    """Calculate max concurrent users from join/leave pairs"""
    if not sessions:
        return 0, None, []
    
    # Collect all join/leave events with timestamps
    events = []
    for session in sessions:
        if session.join_time:
            events.append(('join', session.join_time.timestamp(), session.uid))
        if session.leave_time:
            events.append(('leave', session.leave_time.timestamp(), session.uid))
    
    if not events:
        return 0, None, []
    
    # Sort events by timestamp
    events.sort(key=lambda x: x[1])
    
    # Track concurrent users at each point
    active_users = set()
    max_concurrent = 0
    peak_time = None
    concurrency_over_time = []  # List of (timestamp, count) tuples
    
    for event_type, timestamp, uid in events:
        if event_type == 'join':
            active_users.add(uid)
        else:  # leave
            active_users.discard(uid)
        
        current_count = len(active_users)
        concurrency_over_time.append((timestamp, current_count))
        
        if current_count > max_concurrent:
            max_concurrent = current_count
            peak_time = datetime.fromtimestamp(timestamp)
    
    return max_concurrent, peak_time, concurrency_over_time


def analyze_user_reconnection_patterns(sessions, uid):
    """Analyze user reconnection patterns and burst behavior within the same call"""
    if not sessions:
        return {
            'reconnection_count': 0,
            'burst_sessions': 0,
            'rapid_reconnections': 0,
            'avg_session_gap_minutes': 0,
            'reconnection_pattern': 'stable'
        }
    
    # Sort sessions by join time
    sorted_sessions = sorted(sessions, key=lambda s: s.join_time)
    
    reconnection_count = 0
    burst_sessions = 0
    rapid_reconnections = 0
    session_gaps = []
    
    # Group sessions by channel_session_id to analyze within the same call
    channel_sessions = {}
    for session in sorted_sessions:
        channel_key = session.channel_session_id
        if channel_key not in channel_sessions:
            channel_sessions[channel_key] = []
        channel_sessions[channel_key].append(session)
    
    # Analyze each channel session
    for channel_key, channel_sessions_list in channel_sessions.items():
        if len(channel_sessions_list) <= 1:
            continue  # No reconnections in this channel
            
        # Sort by join time within this channel
        channel_sessions_list.sort(key=lambda s: s.join_time)
        
        # Count reconnections (multiple sessions in same channel = reconnections)
        reconnection_count += len(channel_sessions_list) - 1
        
        # Analyze gaps between sessions
        for i in range(1, len(channel_sessions_list)):
            prev_session = channel_sessions_list[i-1]
            curr_session = channel_sessions_list[i]
            
            # Calculate gap between sessions
            if prev_session.leave_time and curr_session.join_time:
                gap_minutes = (curr_session.join_time - prev_session.leave_time).total_seconds() / 60.0
                session_gaps.append(gap_minutes)
                
                # Rapid reconnection (within 2 minutes)
                if gap_minutes <= 2:
                    rapid_reconnections += 1
                    
                # Burst pattern (within 30 seconds)
                if gap_minutes <= 0.5:
                    burst_sessions += 1
    
    # Calculate average gap
    avg_session_gap_minutes = sum(session_gaps) / len(session_gaps) if session_gaps else 0
    
    # Determine reconnection pattern
    if rapid_reconnections >= 3:
        pattern = 'unstable'
    elif rapid_reconnections >= 1:
        pattern = 'moderate'
    elif reconnection_count > 0:
        pattern = 'stable'
    else:
        pattern = 'no_reconnections'
    
    return {
        'reconnection_count': reconnection_count,
        'burst_sessions': burst_sessions,
        'rapid_reconnections': rapid_reconnections,
        'avg_session_gap_minutes': round(avg_session_gap_minutes, 2),
        'reconnection_pattern': pattern
    }


def get_platform_name(platform_id: int) -> str:
    """Convert platform ID to readable name"""
    return PLATFORM_MAPPING.get(platform_id, f"Platform {platform_id}")


def get_product_name(product_id: int) -> str:
    """Convert product ID to readable name"""
    return PRODUCT_ID_MAPPING.get(product_id, f"Product {product_id}")
