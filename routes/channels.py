"""Channel list, channel detail and per-channel analytics endpoints."""
import logging
from typing import Optional
from fastapi import HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func, desc, and_, or_
from database import get_db, ChannelSession, RoleEvent
from models import ChannelSessionResponse, ChannelListResponse, ChannelDetailResponse, RoleAnalyticsResponse, QualityMetricsResponse
from analytics_utils import calculate_role_minutes_from_events, calculate_max_concurrency, analyze_user_reconnection_patterns, get_platform_name, get_product_name
from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/channels/{app_id}")
def get_channels(
    app_id: str, 
    page: int = 1, 
    per_page: int = 30,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    platform: Optional[int] = None,
    client_type: Optional[int] = None,
    role: Optional[str] = None,  # "host" or "audience"
    db: Session = Depends(get_db)
):
    """Get list of channels for an App ID with pagination and optional filters"""
    try:
        from datetime import datetime, time as dt_time
        
        # Log incoming filter parameters
        logger.debug(f"get_channels called - app_id: {app_id}, page: {page}, per_page: {per_page}, "
                   f"start_date: {start_date}, end_date: {end_date}, platform: {platform}, "
                   f"client_type: {client_type}, role: {role}")
        
        # Build base filter
        base_filter = [
            ChannelSession.app_id == app_id,
            ChannelSession.duration_seconds.isnot(None)  # Only include completed sessions
        ]
        
        # Apply date filter if provided (sessions that overlap the date range)
        if start_date or end_date:
            # If both dates provided and equal, filter for that single day
            # Otherwise, filter for sessions that overlap the date range
            if start_date and end_date:
                try:
                    start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                    end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                    if start_dt.tzinfo is None:
                        from datetime import timezone
                        start_dt = start_dt.replace(tzinfo=timezone.utc)
                    if end_dt.tzinfo is None:
                        from datetime import timezone
                        end_dt = end_dt.replace(tzinfo=timezone.utc)
                    
                    # Convert to naive UTC for SQLite compatibility (SQLite stores datetimes as strings)
                    # SQLite datetime comparisons work better with naive UTC datetimes
                    if start_dt.tzinfo:
                        start_dt = start_dt.replace(tzinfo=None)
                    if end_dt.tzinfo:
                        end_dt = end_dt.replace(tzinfo=None)
                    
                    # If same day, use simpler logic
                    if start_dt.date() == end_dt.date():
                        day_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                        day_end = datetime.combine(start_dt.date(), dt_time(23, 59, 59, 999999))
                        
                        logger.debug(f"Date filter (single day): day_start={day_start}, day_end={day_end} (naive UTC)")
                        
                        # Session overlaps if it starts before day ends and ends after day starts
                        base_filter.append(
                            or_(
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.isnot(None),
                                    ChannelSession.join_time <= day_end,
                                    ChannelSession.leave_time >= day_start
                                ),
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.is_(None),
                                    ChannelSession.join_time <= day_end
                                )
                            )
                        )
                    else:
                        # Date range - sessions that overlap the range
                        range_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                        range_end = datetime.combine(end_dt.date(), dt_time(23, 59, 59, 999999))
                        
                        logger.debug(f"Date filter (date range): range_start={range_start}, range_end={range_end} (naive UTC)")
                        
                        # Session overlaps if it starts before range ends and ends after range starts
                        base_filter.append(
                            or_(
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.isnot(None),
                                    ChannelSession.join_time <= range_end,
                                    ChannelSession.leave_time >= range_start
                                ),
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.is_(None),
                                    ChannelSession.join_time <= range_end
                                )
                            )
                        )
                except Exception as e:
                    logger.error(f"Invalid date format: start_date={start_date}, end_date={end_date}, error: {e}")
                    import traceback
                    logger.error(traceback.format_exc())
            elif start_date:
                # Only start_date provided
                try:
                    start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                    if start_dt.tzinfo is None:
                        from datetime import timezone
                        start_dt = start_dt.replace(tzinfo=timezone.utc)
                    
                    # Convert to naive UTC for SQLite compatibility
                    if start_dt.tzinfo:
                        start_dt = start_dt.replace(tzinfo=None)
                    
                    day_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                    day_end = datetime.combine(start_dt.date(), dt_time(23, 59, 59, 999999))
                    
                    logger.debug(f"Date filter (start_date only): day_start={day_start}, day_end={day_end} (naive UTC)")
                    
                    base_filter.append(
                        or_(
                            and_(
                                ChannelSession.join_time.isnot(None),
                                ChannelSession.leave_time.isnot(None),
                                ChannelSession.join_time <= day_end,
                                ChannelSession.leave_time >= day_start
                            ),
                            and_(
                                ChannelSession.join_time.isnot(None),
                                ChannelSession.leave_time.is_(None),
                                ChannelSession.join_time <= day_end
                            )
                        )
                    )
                except Exception as e:
                    logger.error(f"Invalid start_date format: {start_date}, error: {e}")
                    import traceback
                    logger.error(traceback.format_exc())
            elif end_date:
                # Only end_date provided
                try:
                    end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                    if end_dt.tzinfo is None:
                        from datetime import timezone
                        end_dt = end_dt.replace(tzinfo=timezone.utc)
                    
                    # Convert to naive UTC for SQLite compatibility
                    if end_dt.tzinfo:
                        end_dt = end_dt.replace(tzinfo=None)
                    
                    day_start = datetime.combine(end_dt.date(), dt_time(0, 0, 0))
                    day_end = datetime.combine(end_dt.date(), dt_time(23, 59, 59, 999999))
                    
                    logger.debug(f"Date filter (end_date only): day_start={day_start}, day_end={day_end} (naive UTC)")
                    
                    base_filter.append(
                        or_(
                            and_(
                                ChannelSession.join_time.isnot(None),
                                ChannelSession.leave_time.isnot(None),
                                ChannelSession.join_time <= day_end,
                                ChannelSession.leave_time >= day_start
                            ),
                            and_(
                                ChannelSession.join_time.isnot(None),
                                ChannelSession.leave_time.is_(None),
                                ChannelSession.join_time <= day_end
                            )
                        )
                    )
                except Exception as e:
                    logger.error(f"Invalid end_date format: {end_date}, error: {e}")
                    import traceback
                    logger.error(traceback.format_exc())
        
        # Apply platform filter if provided
        if platform is not None:
            base_filter.append(ChannelSession.platform == platform)
        
        # Apply client_type filter if provided
        if client_type is not None:
            logger.debug(f"Applying client_type filter: client_type={client_type}, type={type(client_type)}")
            # Ensure client_type is an integer
            try:
                client_type_int = int(client_type)
                logger.debug(f"Converted client_type to int: {client_type_int}")
                if client_type_int == -1:  # Special value for NULL client_type
                    base_filter.append(ChannelSession.client_type.is_(None))
                    logger.debug("Added filter: ChannelSession.client_type IS NULL")
                else:
                    base_filter.append(ChannelSession.client_type == client_type_int)
                    logger.debug(f"Added filter: ChannelSession.client_type == {client_type_int}")
            except (ValueError, TypeError) as e:
                logger.error(f"Failed to convert client_type to int: {client_type}, error: {e}")
                # Try direct comparison as fallback
                if client_type == -1:
                    base_filter.append(ChannelSession.client_type.is_(None))
                else:
                    base_filter.append(ChannelSession.client_type == client_type)
        
        # Apply role filter if provided
        if role:
            if role.lower() == "host":
                base_filter.append(ChannelSession.is_host == True)
            elif role.lower() == "audience":
                base_filter.append(ChannelSession.is_host == False)
        
        # Log filter application summary
        logger.debug(f"Filter application complete - total filters in base_filter: {len(base_filter)}, "
                   f"filters: app_id={app_id}, date_filter={bool(start_date or end_date)}, "
                   f"platform={platform}, client_type={client_type}, role={role}")
        
        # Debug: Log each filter condition type
        logger.debug(f"base_filter breakdown: {len(base_filter)} total conditions")
        if start_date or end_date:
            logger.debug("  - Date filter: APPLIED")
        if platform is not None:
            logger.debug(f"  - Platform filter: APPLIED (platform={platform})")
        if client_type is not None:
            logger.debug(f"  - Client type filter: APPLIED (client_type={client_type})")
        if role:
            logger.debug(f"  - Role filter: APPLIED (role={role})")
        
        # Calculate total count using subquery with filters
        subquery = db.query(
            ChannelSession.channel_name,
            ChannelSession.channel_session_id
        ).filter(
            and_(*base_filter)
        ).group_by(ChannelSession.channel_name, ChannelSession.channel_session_id).subquery()
        
        total_count = db.query(func.count()).select_from(subquery).scalar()
        logger.debug(f"Total channels matching filters: {total_count}")
        
        
        # Calculate offset for pagination
        offset = (page - 1) * per_page
        
        # Calculate metrics directly from channel sessions to ensure accuracy
        channel_sessions = db.query(
            ChannelSession.channel_name,
            ChannelSession.channel_session_id,
            func.sum(ChannelSession.duration_seconds).label('total_seconds'),
            func.count(func.distinct(ChannelSession.uid)).label('unique_users'),
            func.min(ChannelSession.join_time).label('first_activity'),
            func.max(ChannelSession.leave_time).label('last_activity')
        ).filter(
            and_(*base_filter)
        ).group_by(ChannelSession.channel_name, ChannelSession.channel_session_id).order_by(desc('last_activity')).offset(offset).limit(per_page).all()
        
        logger.debug(f"Retrieved {len(channel_sessions)} channel sessions for page {page}")
        if channel_sessions:
            logger.debug(f"Sample channels returned (first 3): {[(s.channel_name, s.channel_session_id, s.first_activity, s.last_activity) for s in channel_sessions[:3]]}")
        
        # Get client types for each channel session separately (SQLite compatible)
        # Apply the same filters as the main query to ensure consistency
        channel_client_types = {}
        for session in channel_sessions:
            key = (session.channel_name, session.channel_session_id)
            # Build filter for client_types query - apply same filters as main query
            client_type_filter = [
                ChannelSession.app_id == app_id,
                ChannelSession.channel_name == session.channel_name,
                ChannelSession.channel_session_id == session.channel_session_id,
                ChannelSession.client_type.isnot(None)
            ]
            
            # Apply date filter if it was applied to main query
            if start_date or end_date:
                # Rebuild the date filter for this query (same logic as main query)
                if start_date and end_date:
                    try:
                        start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                        end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                        if start_dt.tzinfo is None:
                            from datetime import timezone
                            start_dt = start_dt.replace(tzinfo=timezone.utc)
                        if end_dt.tzinfo is None:
                            from datetime import timezone
                            end_dt = end_dt.replace(tzinfo=timezone.utc)
                        
                        # Convert to naive UTC for SQLite compatibility
                        if start_dt.tzinfo:
                            start_dt = start_dt.replace(tzinfo=None)
                        if end_dt.tzinfo:
                            end_dt = end_dt.replace(tzinfo=None)
                        
                        if start_dt.date() == end_dt.date():
                            day_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                            day_end = datetime.combine(start_dt.date(), dt_time(23, 59, 59, 999999))
                            client_type_filter.append(
                                or_(
                                    and_(
                                        ChannelSession.join_time.isnot(None),
                                        ChannelSession.leave_time.isnot(None),
                                        ChannelSession.join_time <= day_end,
                                        ChannelSession.leave_time >= day_start
                                    ),
                                    and_(
                                        ChannelSession.join_time.isnot(None),
                                        ChannelSession.leave_time.is_(None),
                                        ChannelSession.join_time <= day_end
                                    )
                                )
                            )
                        else:
                            range_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                            range_end = datetime.combine(end_dt.date(), dt_time(23, 59, 59, 999999))
                            client_type_filter.append(
                                or_(
                                    and_(
                                        ChannelSession.join_time.isnot(None),
                                        ChannelSession.leave_time.isnot(None),
                                        ChannelSession.join_time <= range_end,
                                        ChannelSession.leave_time >= range_start
                                    ),
                                    and_(
                                        ChannelSession.join_time.isnot(None),
                                        ChannelSession.leave_time.is_(None),
                                        ChannelSession.join_time <= range_end
                                    )
                                )
                            )
                    except Exception as e:
                        logger.warning(f"Error applying date filter to client_types query: {e}")
                elif start_date:
                    try:
                        start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                        if start_dt.tzinfo is None:
                            from datetime import timezone
                            start_dt = start_dt.replace(tzinfo=timezone.utc)
                        
                        # Convert to naive UTC for SQLite compatibility
                        if start_dt.tzinfo:
                            start_dt = start_dt.replace(tzinfo=None)
                        
                        day_start = datetime.combine(start_dt.date(), dt_time(0, 0, 0))
                        day_end = datetime.combine(start_dt.date(), dt_time(23, 59, 59, 999999))
                        client_type_filter.append(
                            or_(
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.isnot(None),
                                    ChannelSession.join_time <= day_end,
                                    ChannelSession.leave_time >= day_start
                                ),
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.is_(None),
                                    ChannelSession.join_time <= day_end
                                )
                            )
                        )
                    except Exception as e:
                        logger.warning(f"Error applying start_date filter to client_types query: {e}")
                elif end_date:
                    try:
                        end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                        if end_dt.tzinfo is None:
                            from datetime import timezone
                            end_dt = end_dt.replace(tzinfo=timezone.utc)
                        
                        # Convert to naive UTC for SQLite compatibility
                        if end_dt.tzinfo:
                            end_dt = end_dt.replace(tzinfo=None)
                        
                        day_start = datetime.combine(end_dt.date(), dt_time(0, 0, 0))
                        day_end = datetime.combine(end_dt.date(), dt_time(23, 59, 59, 999999))
                        client_type_filter.append(
                            or_(
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.isnot(None),
                                    ChannelSession.join_time <= day_end,
                                    ChannelSession.leave_time >= day_start
                                ),
                                and_(
                                    ChannelSession.join_time.isnot(None),
                                    ChannelSession.leave_time.is_(None),
                                    ChannelSession.join_time <= day_end
                                )
                            )
                        )
                    except Exception as e:
                        logger.warning(f"Error applying end_date filter to client_types query: {e}")
            
            # Apply platform filter if provided
            if platform is not None:
                client_type_filter.append(ChannelSession.platform == platform)
            
            # Apply client_type filter if provided (but still get distinct client_types for display)
            # Note: This filter doesn't make sense for client_types query, but we apply it for consistency
            # Actually, we should NOT filter by client_type here since we want all client_types for the channel
            
            # Apply role filter if provided
            if role:
                if role.lower() == "host":
                    client_type_filter.append(ChannelSession.is_host == True)
                elif role.lower() == "audience":
                    client_type_filter.append(ChannelSession.is_host == False)
            
            client_types = db.query(ChannelSession.client_type).filter(
                and_(*client_type_filter)
            ).distinct().all()
            channel_client_types[key] = [ct[0] for ct in client_types if ct[0] is not None]
        
        channels = []
        for session in channel_sessions:
            # Keep channel name simple - no time ranges in the name
            display_name = session.channel_name
            
            # Convert seconds to minutes
            total_minutes = (session.total_seconds or 0) / 60.0
            
            # Get client types for this channel session
            key = (session.channel_name, session.channel_session_id)
            client_types = channel_client_types.get(key, [])
            
            channels.append(ChannelListResponse(
                channel_name=session.channel_name,
                display_name=display_name,
                channel_session_id=session.channel_session_id,
                total_minutes=float(total_minutes),
                unique_users=session.unique_users or 0,
                first_activity=session.first_activity,
                last_activity=session.last_activity,
                client_types=client_types if client_types else None
            ))
        
        # Calculate pagination info
        total_pages = (total_count + per_page - 1) // per_page
        has_next = page < total_pages
        has_prev = page > 1
        
        return {
            "channels": channels,
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total": total_count,
                "total_pages": total_pages,
                "has_next": has_next,
                "has_prev": has_prev
            }
        }
        
    except Exception as e:
        logger.error(f"Error getting channels for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/channel/{app_id}/{channel_name}")
def get_channel_details(app_id: str, channel_name: str, session_id: str = None, db: Session = Depends(get_db)):
    """Get detailed information for a specific channel session"""
    try:
        # Get channel sessions for the specific session ID
        query = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.channel_name == channel_name
        )
        
        if session_id:
            query = query.filter(ChannelSession.channel_session_id == session_id)
        else:
            # If no session_id specified, get the most recent channel session
            latest_channel_session = db.query(ChannelSession.channel_session_id).filter(
                ChannelSession.app_id == app_id,
                ChannelSession.channel_name == channel_name
            ).order_by(desc(ChannelSession.join_time)).first()
            
            if latest_channel_session:
                query = query.filter(ChannelSession.channel_session_id == latest_channel_session.channel_session_id)
        
        sessions = query.order_by(desc(ChannelSession.join_time)).limit(1000).all()  # Limit to prevent huge responses
        
        session_responses = []
        for session in sessions:
            session_responses.append(ChannelSessionResponse(
                id=session.id,
                app_id=session.app_id,
                channel_name=session.channel_name,
                uid=session.uid,
                join_time=session.join_time,
                leave_time=session.leave_time,
                duration_seconds=session.duration_seconds,
                duration_minutes=session.duration_seconds / 60.0 if session.duration_seconds else None,
                product_id=session.product_id,
                platform=session.platform,
                reason=session.reason,
                client_type=session.client_type,
                communication_mode=session.communication_mode,
                is_host=session.is_host,
                role_switches=session.role_switches or 0,
                account=session.account
            ))
        
        # Calculate metrics based on filtered sessions (if session_id provided, use filtered sessions)
        # Otherwise use all sessions for the channel
        if session_id:
            # Use filtered sessions for metrics when viewing a specific session
            sessions_for_metrics = sessions
        else:
            # Get all sessions for this channel when no session_id specified
            all_sessions = db.query(ChannelSession).filter(
                ChannelSession.app_id == app_id,
                ChannelSession.channel_name == channel_name
            ).all()
            sessions_for_metrics = all_sessions
        
        # Calculate total metrics from filtered sessions
        total_minutes = sum(s.duration_seconds or 0 for s in sessions_for_metrics) / 60.0
        unique_users = len(set(s.uid for s in sessions_for_metrics))
        
        # Get role events for filtered sessions only (if session_id provided)
        if session_id:
            # Filter role events by the specific session_id
            all_role_events = db.query(RoleEvent).filter(
                RoleEvent.app_id == app_id,
                RoleEvent.channel_name == channel_name,
                RoleEvent.channel_session_id == session_id
            ).all()
        else:
            # Get all role events for this channel (across all sessions)
            all_role_events = db.query(RoleEvent).filter(
                RoleEvent.app_id == app_id,
                RoleEvent.channel_name == channel_name
            ).all()
        
        # Group sessions by channel_session_id for role calculation
        sessions_by_session_id = {}
        for s in sessions_for_metrics:
            if s.channel_session_id not in sessions_by_session_id:
                sessions_by_session_id[s.channel_session_id] = []
            sessions_by_session_id[s.channel_session_id].append(s)
        
        # Calculate role-split metrics using role_events if available
        host_minutes = 0.0
        audience_minutes = 0.0
        
        if all_role_events:
            # Calculate role minutes for each channel_session_id
            for ch_session_id, ch_sessions in sessions_by_session_id.items():
                ch_role_events = [re for re in all_role_events if re.channel_session_id == ch_session_id]
                if ch_role_events:
                    h_min, a_min = calculate_role_minutes_from_events(ch_sessions, ch_role_events, ch_session_id, db)
                    host_minutes += h_min
                    audience_minutes += a_min
                else:
                    # Fallback for sessions without role events
                    h_min = sum((s.duration_seconds or 0) for s in ch_sessions if s.is_host) / 60.0
                    a_min = sum((s.duration_seconds or 0) for s in ch_sessions if not s.is_host) / 60.0
                    host_minutes += h_min
                    audience_minutes += a_min
        else:
            # Fallback: use session-based calculation
            host_minutes = sum((s.duration_seconds or 0) for s in sessions_for_metrics if s.is_host) / 60.0
            audience_minutes = total_minutes - host_minutes
        
        unique_hosts = len(set(s.uid for s in sessions_for_metrics if s.is_host))
        unique_audiences = len(set(s.uid for s in sessions_for_metrics if not s.is_host))
        
        # Calculate channel metrics (wall time, user-minutes sum, utilization) from filtered sessions
        channel_duration_minutes = None
        user_minutes_sum = total_minutes  # Same as total_minutes (sum of all durations)
        utilization = None
        
        if sessions_for_metrics:
            # Find min join_time and max leave_time from filtered sessions
            join_times = [s.join_time for s in sessions_for_metrics if s.join_time]
            leave_times = [s.leave_time for s in sessions_for_metrics if s.leave_time and s.leave_time]
            
            if join_times and leave_times:
                min_join = min(join_times)
                max_leave = max(leave_times)
                channel_duration_seconds = (max_leave - min_join).total_seconds()
                channel_duration_minutes = channel_duration_seconds / 60.0
                
                # Calculate utilization: user-minutes / wall-minutes
                if channel_duration_minutes > 0:
                    utilization = user_minutes_sum / channel_duration_minutes
        
        return ChannelDetailResponse(
            channel_name=channel_name,
            total_minutes=total_minutes,
            unique_users=unique_users,
            sessions=session_responses,
            host_minutes=round(host_minutes, 2),
            audience_minutes=round(audience_minutes, 2),
            unique_hosts=unique_hosts,
            unique_audiences=unique_audiences,
            channel_duration_minutes=round(channel_duration_minutes, 2) if channel_duration_minutes else None,
            user_minutes_sum=round(user_minutes_sum, 2),
            utilization=round(utilization, 3) if utilization else None
        )
        
    except Exception as e:
        logger.error(f"Error getting channel details for {app_id}/{channel_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/channel/{app_id}/{channel_name}/role-analytics")
def get_channel_role_analytics(app_id: str, channel_name: str, session_id: str = None, db: Session = Depends(get_db)):
    """Get role and product analytics for a specific channel session"""
    try:
        # Get sessions for this channel, optionally filtered by session_id
        query = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.channel_name == channel_name
        )
        
        if session_id:
            # Filter by specific session if provided
            query = query.filter(ChannelSession.channel_session_id == session_id)
        
        sessions = query.all()
        
        if not sessions:
            raise HTTPException(status_code=404, detail="Channel not found")
        
        # Get channel_session_id for filtering role events
        channel_session_id = sessions[0].channel_session_id if sessions else None
        
        # Get role events for this channel session if we have role events table
        role_events = []
        if channel_session_id:
            role_events = db.query(RoleEvent).filter(
                RoleEvent.app_id == app_id,
                RoleEvent.channel_name == channel_name,
                RoleEvent.channel_session_id == channel_session_id
            ).all()
        
        # Calculate role analytics
        total_minutes = sum(s.duration_seconds or 0 for s in sessions) / 60.0
        
        # Use role_events to calculate role minutes if available, otherwise fall back to session-based calculation
        if role_events:
            host_minutes, audience_minutes = calculate_role_minutes_from_events(sessions, role_events, channel_session_id, db)
        else:
            # Fallback: use session-based calculation
            host_minutes = sum((s.duration_seconds or 0) for s in sessions if s.is_host) / 60.0
            audience_minutes = total_minutes - host_minutes
        
        total_role_switches = len(role_events) if role_events else sum(s.role_switches or 0 for s in sessions)
        
        # Calculate wall clock time (channel elapsed time) = max(leave) - min(join) for this channel_session_id
        wall_clock_minutes = None
        if sessions:
            join_times = [s.join_time for s in sessions if s.join_time]
            leave_times = [s.leave_time for s in sessions if s.leave_time and s.leave_time]
            
            if join_times and leave_times:
                min_join = min(join_times)
                max_leave = max(leave_times)
                wall_clock_seconds = (max_leave - min_join).total_seconds()
                wall_clock_minutes = wall_clock_seconds / 60.0
        
        # Product breakdown
        product_breakdown = {}
        for session in sessions:
            product_name = get_product_name(session.product_id)
            minutes = (session.duration_seconds or 0) / 60.0
            product_breakdown[product_name] = product_breakdown.get(product_name, 0) + minutes
        
        # Platform breakdown
        platform_breakdown = {}
        for session in sessions:
            if session.platform:
                platform_name = get_platform_name(session.platform)
                minutes = (session.duration_seconds or 0) / 60.0
                platform_breakdown[platform_name] = platform_breakdown.get(platform_name, 0) + minutes
        
        return RoleAnalyticsResponse(
            channel_name=channel_name,
            total_minutes=round(total_minutes, 2),
            host_minutes=round(host_minutes, 2),
            audience_minutes=round(audience_minutes, 2),
            role_switches=total_role_switches,
            wall_clock_minutes=round(wall_clock_minutes, 2) if wall_clock_minutes else None,
            product_breakdown={k: round(v, 2) for k, v in product_breakdown.items()},
            platform_breakdown={k: round(v, 2) for k, v in platform_breakdown.items()}
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting role analytics for {app_id}/{channel_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/channel/{app_id}/{channel_name}/quality-metrics")
def get_channel_quality_metrics(app_id: str, channel_name: str, session_id: str = None, db: Session = Depends(get_db)):
    """Get quality and health indicators for a specific channel session"""
    try:
        # Get sessions for this channel, optionally filtered by session_id
        query = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.channel_name == channel_name
        )
        
        if session_id:
            # Filter by specific session if provided
            query = query.filter(ChannelSession.channel_session_id == session_id)
        
        sessions = query.all()
        
        if not sessions:
            raise HTTPException(status_code=404, detail="Channel not found")
        
        # Calculate quality metrics
        session_lengths = [s.duration_seconds or 0 for s in sessions]
        avg_user_session_length = sum(session_lengths) / len(session_lengths) / 60.0 if session_lengths else 0
        
        # Session length histogram
        histogram = {
            "0-5s": len([s for s in session_lengths if s < 5]),
            "5-30s": len([s for s in session_lengths if 5 <= s < 30]),
            "30-60s": len([s for s in session_lengths if 30 <= s < 60]),
            "1-5min": len([s for s in session_lengths if 60 <= s < 300]),
            "5-15min": len([s for s in session_lengths if 300 <= s < 900]),
            "15min+": len([s for s in session_lengths if s >= 900])
        }
        
        # Quality indicators based on reason codes
        # Good reasons (normal exits)
        good_exits = len([s for s in sessions if s.reason == 1])  # Normal leave
        
        # Network/connection issues (moderate quality impact)
        network_timeouts = len([s for s in sessions if s.reason == 2])  # Connection timeout
        network_issues = len([s for s in sessions if s.reason == 10])  # Network connection problems
        ip_switching = len([s for s in sessions if s.reason == 9])  # Multiple IP addresses
        
        # Server issues (moderate quality impact)
        server_issues = len([s for s in sessions if s.reason == 4])  # Server load adjustment
        
        # Permission/control issues (low quality impact)
        permission_issues = len([s for s in sessions if s.reason == 3])  # Permissions issue
        device_switches = len([s for s in sessions if s.reason == 5])  # Device switch
        
        # Poor quality indicators
        churn_events = len([s for s in sessions if s.reason == 999])  # Abnormal user
        other_issues = len([s for s in sessions if s.reason == 0])  # Other reasons
        
        # Calculate total problematic exits
        problematic_exits = network_timeouts + network_issues + ip_switching + server_issues + churn_events + other_issues
        
        failed_calls = len([s for s in sessions if (s.duration_seconds or 0) < 5])
        test_channels = 1 if len(set(s.uid for s in sessions)) == 1 else 0
        
        # Calculate max concurrent users from join/leave pairs
        max_concurrent_users, peak_concurrent_time, concurrency_over_time = calculate_max_concurrency(sessions)
        
        # Calculate quality score (0-100) based on reason codes
        quality_score = 100
        
        # High impact: Abnormal users and other issues
        if churn_events > 0:
            quality_score -= min(churn_events * 15, 60)  # High penalty for abnormal users
        if other_issues > 0:
            quality_score -= min(other_issues * 10, 40)  # High penalty for unknown issues
        
        # Medium impact: Network and server issues
        network_issues_total = network_timeouts + network_issues + ip_switching
        if network_issues_total > 0:
            quality_score -= min(network_issues_total * 8, 35)  # Medium penalty for network issues
        if server_issues > 0:
            quality_score -= min(server_issues * 6, 25)  # Medium penalty for server issues
        
        # Low impact: Permission and device issues
        control_issues = permission_issues + device_switches
        if control_issues > 0:
            quality_score -= min(control_issues * 3, 15)  # Low penalty for control issues
        
        # Failed calls (short duration)
        if failed_calls > 0:
            quality_score -= min(failed_calls * 5, 30)
        
        # Session length impact
        if avg_user_session_length < 1:
            quality_score -= 20
        
        # Bonus for good exits (if most exits are normal)
        total_exits = len(sessions)
        if total_exits > 0 and good_exits / total_exits > 0.7:
            quality_score += 5  # Small bonus for mostly normal exits
        
        quality_score = max(0, min(100, quality_score))  # Clamp between 0-100
        
        # Generate insights based on reason codes
        insights = []
        
        # High impact issues
        if churn_events > 0:
            insights.append(f"🔴 {churn_events} abnormal user events (reason=999) - frequent join/leave")
        if other_issues > 0:
            insights.append(f"🔴 {other_issues} unknown issues (reason=0) - investigate further")
        
        # Medium impact issues
        if network_timeouts > 0:
            insights.append(f"🟡 {network_timeouts} connection timeouts (reason=2) - network instability")
        if network_issues > 0:
            insights.append(f"🟡 {network_issues} network connection problems (reason=10) - check connectivity")
        if ip_switching > 0:
            insights.append(f"🟡 {ip_switching} IP switching events (reason=9) - VPN or multiple IPs detected")
        if server_issues > 0:
            insights.append(f"🟡 {server_issues} server load adjustments (reason=4) - Agora server issues")
        
        # Low impact issues
        if permission_issues > 0:
            insights.append(f"🟢 {permission_issues} permission issues (reason=3) - admin actions")
        if device_switches > 0:
            insights.append(f"🟢 {device_switches} device switches (reason=5) - user behavior")
        
        # Good indicators
        if good_exits > 0:
            insights.append(f"✅ {good_exits} normal exits (reason=1) - good user experience")
        
        # Other quality indicators
        if failed_calls > 0:
            insights.append(f"📞 {failed_calls} failed calls (duration < 5s)")
        if test_channels:
            insights.append("🧪 Test channel detected (only 1 user)")
        if avg_user_session_length < 1:
            insights.append(f"⏱️ Short average session length: {avg_user_session_length:.1f} minutes")
        
        # Overall quality assessment
        if quality_score < 50:
            insights.append("🔴 Poor quality indicators detected")
        elif quality_score < 80:
            insights.append("🟡 Moderate quality indicators")
        else:
            insights.append("🟢 Good quality indicators")
        
        # Convert tuples to lists for JSON serialization
        concurrency_data = [[ts, count] for ts, count in concurrency_over_time] if concurrency_over_time else None
        
        return QualityMetricsResponse(
            channel_name=channel_name,
            avg_user_session_length=round(avg_user_session_length, 2),
            avg_join_to_media_time=0.0,  # Would need additional tracking
            max_concurrent_users=max_concurrent_users,
            churn_events=churn_events,
            failed_calls=failed_calls,
            test_channels=test_channels,
            session_length_histogram=histogram,
            peak_concurrent_time=peak_concurrent_time,
            concurrency_over_time=concurrency_data,
            quality_score=round(quality_score, 1),
            insights=insights
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting quality metrics for {app_id}/{channel_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/channel/{app_id}/{channel_name}/multi-user")
def get_channel_multi_user_analytics(app_id: str, channel_name: str, session_id: str = None, db: Session = Depends(get_db)):
    """Get multi-user analytics for a specific channel session"""
    try:
        # Get sessions for this channel, optionally filtered by session_id
        query = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.channel_name == channel_name
        )
        
        if session_id:
            # Filter by specific session if provided
            query = query.filter(ChannelSession.channel_session_id == session_id)
        
        sessions = query.all()
        
        if not sessions:
            raise HTTPException(status_code=404, detail="Channel not found")
        
        # Group sessions by user
        user_sessions = {}
        for session in sessions:
            uid = session.uid
            if uid not in user_sessions:
                user_sessions[uid] = []
            user_sessions[uid].append(session)
        
        # Calculate analytics for each user
        user_analytics = []
        for uid, user_session_list in user_sessions.items():
            total_minutes = sum((s.duration_seconds or 0) for s in user_session_list) / 60.0
            total_channels = len(set(s.channel_name for s in user_session_list))
            total_role_switches = sum(s.role_switches or 0 for s in user_session_list)
            
            # Platform distribution
            platform_dist = {}
            for session in user_session_list:
                platform = session.platform or 'Unknown'
                platform_dist[platform] = platform_dist.get(platform, 0) + 1
            
            # Failed calls (sessions < 5 seconds)
            failed_calls = len([s for s in user_session_list if (s.duration_seconds or 0) < 5])
            
            # Comprehensive reason code analysis per user
            good_exits = len([s for s in user_session_list if s.reason == 1])  # Normal leave
            network_timeouts = len([s for s in user_session_list if s.reason == 2])  # Connection timeout
            permission_issues = len([s for s in user_session_list if s.reason == 3])  # Permissions issue
            server_issues = len([s for s in user_session_list if s.reason == 4])  # Server load adjustment
            device_switches = len([s for s in user_session_list if s.reason == 5])  # Device switch
            ip_switching = len([s for s in user_session_list if s.reason == 9])  # Multiple IP addresses
            network_issues = len([s for s in user_session_list if s.reason == 10])  # Network connection problems
            churn_events = len([s for s in user_session_list if s.reason == 999])  # Abnormal user
            other_issues = len([s for s in user_session_list if s.reason == 0])  # Other reasons
            
            # Analyze reconnection patterns and burst behavior
            reconnection_analysis = analyze_user_reconnection_patterns(user_session_list, uid)
            
            # Calculate user quality score
            user_quality_score = 100
            
            # High impact issues
            if churn_events > 0:
                user_quality_score -= min(churn_events * 15, 60)
            if other_issues > 0:
                user_quality_score -= min(other_issues * 10, 40)
            
            # Medium impact issues
            network_issues_total = network_timeouts + network_issues + ip_switching
            if network_issues_total > 0:
                user_quality_score -= min(network_issues_total * 8, 35)
            if server_issues > 0:
                user_quality_score -= min(server_issues * 6, 25)
            
            # Low impact issues
            control_issues = permission_issues + device_switches
            if control_issues > 0:
                user_quality_score -= min(control_issues * 3, 15)
            
            # Failed calls
            if failed_calls > 0:
                user_quality_score -= min(failed_calls * 5, 30)
            
            # Reconnection pattern impact
            if reconnection_analysis['reconnection_pattern'] == 'unstable':
                user_quality_score -= 25  # High penalty for unstable connections
            elif reconnection_analysis['reconnection_pattern'] == 'moderate':
                user_quality_score -= 15  # Medium penalty for moderate reconnections
            elif reconnection_analysis['rapid_reconnections'] > 0:
                user_quality_score -= 10  # Light penalty for any rapid reconnections
            
            # Burst behavior impact
            if reconnection_analysis['burst_sessions'] > 0:
                user_quality_score -= min(reconnection_analysis['burst_sessions'] * 5, 20)
            
            # Session length impact
            avg_session_length = total_minutes / len(user_session_list) if user_session_list else 0
            if avg_session_length < 1:
                user_quality_score -= 20
            
            # Bonus for good exits
            total_exits = len(user_session_list)
            if total_exits > 0 and good_exits / total_exits > 0.7:
                user_quality_score += 5
            
            user_quality_score = max(0, min(100, user_quality_score))
            
            user_analytics.append({
                'uid': uid,
                'total_channels_joined': total_channels,
                'total_active_minutes': round(total_minutes, 2),
                'total_role_switches': total_role_switches,
                'platform_distribution': platform_dist,
                'failed_calls': failed_calls,
                'churn_events': churn_events,
                'quality_score': round(user_quality_score, 1),
                'reason_breakdown': {
                    'good_exits': good_exits,
                    'network_timeouts': network_timeouts,
                    'permission_issues': permission_issues,
                    'server_issues': server_issues,
                    'device_switches': device_switches,
                    'ip_switching': ip_switching,
                    'network_issues': network_issues,
                    'other_issues': other_issues
                },
                'reconnection_analysis': reconnection_analysis
            })
        
        # Sort by total active minutes (descending)
        user_analytics.sort(key=lambda x: x['total_active_minutes'], reverse=True)
        
        return {
            'channel_name': channel_name,
            'users': user_analytics,  # Return all users, not just top 4
            'total_users': len(user_analytics)
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting multi-user analytics for {app_id}/{channel_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
