"""Minutes analytics and lookup endpoints."""
import logging
from datetime import datetime, timedelta
from fastapi import Request, HTTPException, Depends
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_
from database import get_db, ChannelSession
from models import MinutesAnalyticsRequest, MinutesAnalyticsResponse
from mappings import PLATFORM_MAPPING
from fastapi import APIRouter
from timeutil import utcnow

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/api/analytics/minutes/{app_id}", response_model=MinutesAnalyticsResponse)
async def get_minutes_analytics(app_id: str, request: Request, db: Session = Depends(get_db)):
    """Get total minutes analytics per day or per month with filters"""
    try:
        # Get raw request body to handle None values in client_types
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    return await run_in_threadpool(_get_minutes_analytics_sync, app_id, body, db)


def _get_minutes_analytics_sync(app_id: str, body: dict, db: Session):
    """Blocking part of get_minutes_analytics (runs in the threadpool)"""
    try:
        
        # Parse client_types specially to handle None values
        if 'client_types' in body and body['client_types']:
            # Convert None/null values in the list
            client_types_processed = []
            for ct in body['client_types']:
                if ct is None:
                    client_types_processed.append(None)
                elif isinstance(ct, (int, str)):
                    try:
                        client_types_processed.append(int(ct))
                    except (ValueError, TypeError):
                        client_types_processed.append(None)
                else:
                    client_types_processed.append(ct)
            body['client_types'] = client_types_processed
        
        # Now parse the full request body
        request_body = MinutesAnalyticsRequest(**body)
        
        # Set app_id from URL path
        request_body.app_id = app_id
        
        # Default to last 30 days if no date range provided
        if not request_body.start_date:
            request_body.start_date = utcnow() - timedelta(days=30)
        if not request_body.end_date:
            request_body.end_date = utcnow()
        
        # Normalize dates to full months if period is "month"
        if request_body.period == "month":
            from calendar import monthrange
            # Normalize start_date to first day of the month
            start_date_normalized = request_body.start_date.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            
            # Normalize end_date to last day of the month
            last_day = monthrange(request_body.end_date.year, request_body.end_date.month)[1]
            end_date_normalized = request_body.end_date.replace(day=last_day, hour=23, minute=59, second=59, microsecond=999999)
            
            # Use normalized dates for query
            query_start_date = start_date_normalized
            query_end_date = end_date_normalized
        else:
            # Use dates as-is for daily period
            query_start_date = request_body.start_date
            query_end_date = request_body.end_date
        
        # Build query - include sessions that overlap the date range
        # A session overlaps if: join_time <= query_end_date AND leave_time >= query_start_date
        # For sessions without leave_time (incomplete), include if they started before or during query range
        # (they overlap the query range since they're still active)
        query = db.query(ChannelSession).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.duration_seconds.isnot(None),
            or_(
                # Session overlaps the date range (has leave_time and overlaps)
                and_(
                    ChannelSession.join_time.isnot(None),
                    ChannelSession.leave_time.isnot(None),
                    ChannelSession.join_time <= query_end_date,
                    ChannelSession.leave_time >= query_start_date
                ),
                # Incomplete session overlaps query range (started before or during query range, still active)
                and_(
                    ChannelSession.join_time.isnot(None),
                    ChannelSession.leave_time.is_(None),
                    ChannelSession.join_time <= query_end_date  # Started before or during query range
                )
            )
        )
        
        # Apply client type filter first to determine if we need to adjust platform filter
        # Handle None/null values specially - filter for NULL client_type (only for Linux platform)
        needs_linux_for_none = False
        if request_body.client_types and len(request_body.client_types) > 0:
            # Separate None/null values from regular client types
            none_values = [ct for ct in request_body.client_types if ct is None]
            needs_linux_for_none = len(none_values) > 0
        
        # Apply platform filter (multi-select)
        # If None client type is selected, ensure Linux (platform 6) is included
        platform_filter_list = None
        if request_body.platforms and len(request_body.platforms) > 0:
            platform_filter_list = request_body.platforms.copy()
            if needs_linux_for_none and 6 not in platform_filter_list:
                # Add Linux (platform 6) if None client type is selected but Linux wasn't explicitly selected
                platform_filter_list.append(6)
        elif needs_linux_for_none:
            # If no platforms selected but None client type is selected, only show Linux
            platform_filter_list = [6]
        
        if platform_filter_list:
            query = query.filter(ChannelSession.platform.in_(platform_filter_list))
        
        # Apply client type filter (multi-select)
        if request_body.client_types and len(request_body.client_types) > 0:
            # Separate None/null values from regular client types
            none_values = [ct for ct in request_body.client_types if ct is None]
            regular_values = [ct for ct in request_body.client_types if ct is not None]
            
            logger.debug(f"Client type filter: none_values={none_values}, regular_values={regular_values}, "
                       f"platform_filter_list={platform_filter_list}")
            
            filter_conditions = []
            if none_values:
                # Add condition for NULL client_type - only for Linux (platform 6)
                filter_conditions.append(
                    and_(
                        ChannelSession.client_type.is_(None),
                        ChannelSession.platform == 6  # Only Linux
                    )
                )
            if regular_values:
                # Add condition for specific client types
                filter_conditions.append(ChannelSession.client_type.in_(regular_values))
            
            if filter_conditions:
                query = query.filter(or_(*filter_conditions))
        
        # Apply role filter (multi-select)
        if request_body.role and len(request_body.role) > 0:
            # If roles are specified, filter to only include those roles
            role_filters = []
            if "host" in request_body.role:
                role_filters.append(ChannelSession.is_host == True)
            if "audience" in request_body.role:
                role_filters.append(ChannelSession.is_host == False)
            if role_filters:
                query = query.filter(or_(*role_filters))
        
        sessions = query.all()
        
        # Debug logging for None client type sessions
        none_sessions = [s for s in sessions if s.client_type is None]
        logger.debug(f"Minutes analytics query: Found {len(sessions)} total sessions, {len(none_sessions)} with None client_type")
        if none_sessions:
            sample_dates = {}
            for s in none_sessions[:50]:  # Increased sample size
                date_key = s.join_time.date().strftime("%Y-%m-%d")
                if date_key not in sample_dates:
                    sample_dates[date_key] = {'host': 0, 'audience': 0, 'total_minutes': 0.0, 'count': 0}
                sample_dates[date_key]['count'] += 1
                sample_dates[date_key]['total_minutes'] += (s.duration_seconds or 0) / 60.0
                if s.is_host:
                    sample_dates[date_key]['host'] += 1
                else:
                    sample_dates[date_key]['audience'] += 1
            logger.debug(f"None client_type sessions breakdown by date: {sample_dates}")
        
        # Aggregate by period and breakdown dimension
        period_format = "%Y-%m-%d" if request_body.period == "day" else "%Y-%m"
        
        # Group data by series key based on breakdown_by option
        # If breakdown_by == "role": group by (role, client_type)
        # If breakdown_by == "platform": group by (platform, client_type)
        series_data = {}
        
        # Get all unique combinations
        from mappings import get_client_type_name, get_platform_name
        
        for session in sessions:
            # Get client type
            client_type = session.client_type
            platform = session.platform
            
            # Determine series key based on breakdown_by
            if request_body.breakdown_by == "platform":
                # Group by platform + client_type
                series_key = (platform, client_type)
            else:
                # Default: group by role + client_type
                # This includes None/empty client_type as a separate category
                role = "host" if session.is_host else "audience"
                series_key = (role, client_type)
            
            # Initialize series if needed
            if series_key not in series_data:
                series_data[series_key] = {}
            
            # Split session duration across days if it spans multiple days
            if session.join_time and session.leave_time and session.duration_seconds:
                join_date = session.join_time.date()
                leave_date = session.leave_time.date()
                
                # Only count days that fall within the query date range
                query_start_date_only = query_start_date.date()
                query_end_date_only = query_end_date.date()
                
                if join_date == leave_date:
                    # Session is entirely within one day
                    # Only count if this day overlaps the query range
                    if query_start_date_only <= join_date <= query_end_date_only:
                        # Check if session actually overlaps query time range
                        # For single-day sessions, check if session overlaps query datetime range
                        session_start = session.join_time
                        session_end = session.leave_time
                        
                        # Normalize timezones for comparison
                        # If query dates are naive, make them aware; if session times are naive, make them aware
                        if query_start_date.tzinfo is None and session_start.tzinfo is not None:
                            # Query dates are naive, session is aware - make query dates aware (UTC)
                            from datetime import timezone
                            query_start_normalized = query_start_date.replace(tzinfo=timezone.utc)
                            query_end_normalized = query_end_date.replace(tzinfo=timezone.utc)
                        elif query_start_date.tzinfo is not None and session_start.tzinfo is None:
                            # Query dates are aware, session is naive - make session aware (UTC)
                            from datetime import timezone
                            session_start = session_start.replace(tzinfo=timezone.utc)
                            session_end = session_end.replace(tzinfo=timezone.utc)
                            query_start_normalized = query_start_date
                            query_end_normalized = query_end_date
                        else:
                            # Both are same type (both naive or both aware)
                            query_start_normalized = query_start_date
                            query_end_normalized = query_end_date
                        
                        # Session overlaps if it starts before query ends and ends after query starts
                        if session_start <= query_end_normalized and session_end >= query_start_normalized:
                            date_key = join_date.strftime(period_format)
                            if date_key not in series_data[series_key]:
                                series_data[series_key][date_key] = 0.0
                            series_data[series_key][date_key] += (session.duration_seconds or 0) / 60.0
                else:
                    # Session spans multiple days - split duration proportionally
                    join_datetime = session.join_time
                    leave_datetime = session.leave_time
                    total_duration_seconds = session.duration_seconds
                    
                    # Calculate minutes for each day, but only count days within query range
                    current_date = join_date
                    while current_date <= leave_date:
                        # Skip days outside the query range
                        if current_date < query_start_date_only or current_date > query_end_date_only:
                            current_date += timedelta(days=1)
                            continue
                        
                        # Calculate the start and end of this day (00:00:00 to 23:59:59.999999)
                        from datetime import time as dt_time
                        day_start = datetime.combine(current_date, dt_time(0, 0, 0))
                        day_end = datetime.combine(current_date, dt_time(23, 59, 59, 999999))
                        
                        # Normalize timezones - ensure day_start/day_end match join_datetime timezone
                        if join_datetime.tzinfo:
                            day_start = day_start.replace(tzinfo=join_datetime.tzinfo)
                            day_end = day_end.replace(tzinfo=join_datetime.tzinfo)
                        elif day_start.tzinfo is None:
                            # Both are naive, ensure they stay naive
                            pass
                        
                        # Determine the actual session time range for this day
                        # Use the intersection of session time and day boundaries
                        # Don't clamp to query boundaries here - we've already filtered days
                        session_start = max(join_datetime, day_start)
                        session_end = min(leave_datetime, day_end)
                        
                        # Calculate duration in this day
                        if session_start < session_end:
                            day_duration_seconds = (session_end - session_start).total_seconds()
                            day_minutes = day_duration_seconds / 60.0
                            
                            date_key = current_date.strftime(period_format)
                            if date_key not in series_data[series_key]:
                                series_data[series_key][date_key] = 0.0
                            series_data[series_key][date_key] += day_minutes
                        
                        # Move to next day
                        current_date += timedelta(days=1)
            else:
                # Handle incomplete sessions (no leave_time) - split across days like multi-day sessions
                if session.join_time:
                    join_date = session.join_time.date()
                    join_datetime = session.join_time
                    
                    # Only count days that fall within the query date range
                    query_start_date_only = query_start_date.date()
                    query_end_date_only = query_end_date.date()
                    
                    # For incomplete sessions, use query_end_date as the effective end time
                    # (session is still active, so count up to end of query range or end of day)
                    effective_end_datetime = query_end_date
                    if join_datetime.tzinfo and query_end_date.tzinfo is None:
                        from datetime import timezone
                        effective_end_datetime = query_end_date.replace(tzinfo=timezone.utc)
                    elif join_datetime.tzinfo is None and query_end_date.tzinfo:
                        effective_end_datetime = query_end_date.replace(tzinfo=None)
                    
                    # Calculate minutes for each day from join_date to query_end_date
                    current_date = join_date
                    while current_date <= query_end_date_only:
                        # Skip days outside the query range
                        if current_date < query_start_date_only or current_date > query_end_date_only:
                            current_date += timedelta(days=1)
                            continue
                        
                        # Calculate the start and end of this day
                        from datetime import time as dt_time
                        day_start = datetime.combine(current_date, dt_time(0, 0, 0))
                        day_end = datetime.combine(current_date, dt_time(23, 59, 59, 999999))
                        
                        # Normalize timezones
                        if join_datetime.tzinfo:
                            day_start = day_start.replace(tzinfo=join_datetime.tzinfo)
                            day_end = day_end.replace(tzinfo=join_datetime.tzinfo)
                        
                        # Determine the actual session time range for this day
                        # For incomplete sessions, use join_time to min(day_end, effective_end_datetime)
                        session_start = max(join_datetime, day_start)
                        session_end = min(effective_end_datetime, day_end)
                        
                        # Calculate duration in this day
                        if session_start < session_end:
                            day_duration_seconds = (session_end - session_start).total_seconds()
                            day_minutes = day_duration_seconds / 60.0
                            
                            date_key = current_date.strftime(period_format)
                            if date_key not in series_data[series_key]:
                                series_data[series_key][date_key] = 0.0
                            series_data[series_key][date_key] += day_minutes
                        
                        # Move to next day
                        current_date += timedelta(days=1)
                else:
                    # No join_time either - skip this session
                    pass
        
        # Generate all date keys for the period
        all_date_keys = []
        if request_body.period == "day":
            current_date = request_body.start_date.date()
            end_date = request_body.end_date.date()
            while current_date <= end_date:
                date_key = current_date.strftime(period_format)
                display_date = current_date.strftime("%b %d, %Y")
                all_date_keys.append({"date": date_key, "display_date": display_date})
                current_date += timedelta(days=1)
        else:
            # For monthly, iterate through all months from normalized start to normalized end
            current_date = query_start_date.date().replace(day=1)
            end_date_obj = query_end_date.date()
            
            while current_date <= end_date_obj:
                month_key = current_date.strftime(period_format)
                if month_key not in [d["date"] for d in all_date_keys]:
                    month_name = current_date.strftime("%B %Y")
                    all_date_keys.append({"date": month_key, "display_date": month_name})
                
                # Move to next month
                if current_date.month == 12:
                    current_date = current_date.replace(year=current_date.year + 1, month=1, day=1)
                else:
                    current_date = current_date.replace(month=current_date.month + 1, day=1)
        
        # Sort date keys
        all_date_keys.sort(key=lambda x: x["date"])
        
        # Build series with data points
        series_list = []
        color_palette = [
            '#667eea', '#764ba2', '#f093fb', '#4facfe', '#00f2fe',
            '#43e97b', '#fa709a', '#fee140', '#fa709a', '#30cfd0',
            '#a8edea', '#fed6e3', '#ff9a9e', '#fecfef', '#fecfef'
        ]
        
        # Sort series keys, handling None values
        def sort_key(item):
            key = item[0]
            if request_body.breakdown_by == "platform":
                platform, client_type = key
                return (platform or 0, client_type if client_type is not None else -1)  # Use -1 for None to sort separately from 0
            else:
                role, client_type = key
                return (role, client_type if client_type is not None else -1)  # Use -1 for None to sort separately from 0
        
        sorted_series = sorted(series_data.items(), key=sort_key)
        
        series_index = 0
        for series_key, date_data in sorted_series:
            # Build label based on breakdown_by
            if request_body.breakdown_by == "platform":
                platform, client_type = series_key
                platform_name = get_platform_name(platform) if platform else None
                # Check if client_type is None (not just falsy - 0 is valid!)
                if client_type is not None:
                    client_type_name = get_client_type_name(client_type)
                    if platform_name and client_type_name:
                        label = f"{platform_name} - {client_type_name}"
                    elif platform_name:
                        label = platform_name
                    elif client_type_name:
                        label = f"Unknown Platform - {client_type_name}"
                    else:
                        label = "Unknown"
                else:
                    # Client type is None
                    if platform_name:
                        label = f"{platform_name} - None"
                    else:
                        label = "Unknown Platform - None"
            else:
                # Default: role + client_type
                role, client_type = series_key
                role_label = role.capitalize()
                # Check if client_type is None (not just falsy - 0 is valid!)
                if client_type is not None:
                    client_type_name = get_client_type_name(client_type)
                    label = f"{role_label} - {client_type_name}"
                else:
                    label = f"{role_label} - None"
            
            # Build data points for this series
            data_points = []
            for date_info in all_date_keys:
                date_key = date_info["date"]
                minutes = round(date_data.get(date_key, 0.0), 2)
                data_points.append(minutes)
            
            # Calculate total for this series
            series_total = sum(data_points)
            
            # Debug logging for None client type series
            if request_body.breakdown_by == "platform":
                platform, client_type = series_key
                if client_type is None:
                    logger.debug(f"Series with None client_type (platform breakdown): key={series_key}, label={label}, total={series_total}, "
                              f"sample_dates={[(all_date_keys[i]['date'], dp) for i, dp in enumerate(data_points) if dp > 0][:5]}")
            else:
                role, client_type = series_key
                if client_type is None:
                    logger.debug(f"Series with None client_type (role breakdown): key={series_key}, label={label}, total={series_total}, "
                              f"sample_dates={[(all_date_keys[i]['date'], dp) for i, dp in enumerate(data_points) if dp > 0][:5]}")
            
            # Only include series with data
            if series_total > 0:
                series_info = {
                    "label": label,
                    "data": data_points,
                    "total_minutes": round(series_total, 2),
                    "color": color_palette[series_index % len(color_palette)]
                }
                
                # Add dimension-specific fields
                if request_body.breakdown_by == "platform":
                    platform, client_type = series_key
                    series_info["platform"] = platform
                    series_info["platform_name"] = get_platform_name(platform) if platform else None
                    series_info["client_type"] = client_type
                    series_info["client_type_name"] = get_client_type_name(client_type) if client_type is not None else None
                else:
                    role, client_type = series_key
                    series_info["role"] = role
                    series_info["client_type"] = client_type
                    series_info["client_type_name"] = get_client_type_name(client_type) if client_type is not None else None
                
                series_list.append(series_info)
                series_index += 1
        
        # Calculate total minutes across all series
        total_minutes = sum(s["total_minutes"] for s in series_list)
        
        # Build data_points for backward compatibility (total across all series)
        data_points = []
        for date_info in all_date_keys:
            date_key = date_info["date"]
            total_for_date = sum(
                series_data.get(key, {}).get(date_key, 0.0)
                for key in series_data.keys()
            )
            data_points.append({
                "date": date_key,
                "minutes": round(total_for_date, 2),
                "display_date": date_info["display_date"]
            })
        
        # Build filters dict
        filters = {
            "platforms": request_body.platforms,
            "client_types": request_body.client_types,
            "role": request_body.role,
            "breakdown_by": request_body.breakdown_by
        }
        
        return MinutesAnalyticsResponse(
            app_id=app_id,
            start_date=request_body.start_date,
            end_date=request_body.end_date,
            period=request_body.period,
            total_minutes=round(total_minutes, 2),
            data_points=data_points,
            filters=filters,
            series=series_list
        )
        
    except Exception as e:
        logger.error(f"Error getting minutes analytics for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/mappings/platforms")
async def get_platform_mapping():
    """Get platform ID to name mapping"""
    return {"platform_mapping": PLATFORM_MAPPING}


@router.get("/api/analytics/platforms/{app_id}")
def get_platforms_for_app(app_id: str, db: Session = Depends(get_db)):
    """Get available platforms for an app"""
    try:
        platforms = db.query(ChannelSession.platform).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.platform.isnot(None)
        ).distinct().all()
        
        platform_list = [p[0] for p in platforms if p[0] is not None]
        platform_list.sort()
        
        # Get names from mappings
        platforms_with_names = [
            {
                "id": pid,
                "name": PLATFORM_MAPPING.get(pid, f"Platform {pid}")
            }
            for pid in platform_list
        ]
        
        return {
            "app_id": app_id,
            "platforms": platforms_with_names
        }
        
    except Exception as e:
        logger.error(f"Error getting platforms for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/api/analytics/client-types/{app_id}")
def get_client_types_for_app(app_id: str, platform_id: int = None, db: Session = Depends(get_db)):
    """Get available client types for an app, optionally filtered by platform"""
    try:
        query = db.query(ChannelSession.client_type).filter(
            ChannelSession.app_id == app_id,
            ChannelSession.client_type.isnot(None)
        )
        
        if platform_id:
            query = query.filter(ChannelSession.platform == platform_id)
        
        client_types = query.distinct().all()
        client_type_list = [ct[0] for ct in client_types if ct[0] is not None]
        client_type_list.sort()
        
        # Get names from mappings
        from mappings import get_client_type_name
        client_types_with_names = [
            {
                "id": ct,
                "name": get_client_type_name(ct)
            }
            for ct in client_type_list
        ]
        
        return {
            "app_id": app_id,
            "platform_id": platform_id,
            "client_types": client_types_with_names
        }
        
    except Exception as e:
        logger.error(f"Error getting client types for app_id {app_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
