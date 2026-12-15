// Agora Webhooks dashboard. Mappings come from the server (window.AGORA_MAPPINGS).
// Escape any server- or URL-supplied value before putting it into HTML.
// Channel names, accounts etc. arrive via unauthenticated webhooks.
function esc(value) {
    if (value === null || value === undefined) return '';
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// The server stores UTC timestamps without a timezone suffix; without
// this, browsers would read them as local time.
function parseServerDate(value) {
    if (!value) return null;
    if (typeof value === 'string' && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(value)) {
        return new Date(value + 'Z');
    }
    return new Date(value);
}

// Incremented by each view load; lets slow, superseded responses be ignored
let viewRequestSeq = 0;

// Single source of truth: mappings.py, injected by the server as window.AGORA_MAPPINGS
const AGORA_MAPPINGS = window.AGORA_MAPPINGS || {platforms: {}, client_types: {}, products: {}};
const PLATFORM_NAMES = AGORA_MAPPINGS.platforms;
const CLIENT_TYPE_NAMES = AGORA_MAPPINGS.client_types;

let currentAppId = '';
let currentPage = 1;
let paginationData = null;
let currentChannel = null;
let currentSessionId = null;

// Initialize page from URL parameters
function initializeFromURL() {
    const urlParams = new URLSearchParams(window.location.search);
    const appId = urlParams.get('appId');
    const channel = urlParams.get('channel');
    const sessionId = urlParams.get('sessionId');
    const uid = urlParams.get('uid');
    const view = urlParams.get('view');
    const page = urlParams.get('page') || '1';
    
    if (appId) {
        document.getElementById('appId').value = appId;
        currentAppId = appId;
        
        // Always load the base call first, then optionally load analytics
        if (channel) {
            currentChannel = channel;
            currentSessionId = sessionId;
            // Load channel details first (base call view)
            loadChannelDetails(channel, sessionId).then(() => {
                // After base call is loaded, optionally load analytics on top
                // Add a small delay to ensure the base view is fully rendered
                setTimeout(() => {
                    if (view === 'user-analytics' && uid) {
                        showUserAnalytics(uid);
                    } else if (view === 'role-analytics') {
                        showRoleAnalytics(channel);
                    } else if (view === 'quality-metrics') {
                        showQualityMetrics(channel);
                    } else if (view === 'multi-user') {
                        showMultiUserAnalytics(channel);
                    }
                }, 100);
            });
        } else {
            // Load channels list
            loadChannels(parseInt(page));
        }
    }
}

async function loadChannels(page = 1) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped
    // Hide minutes viewer if shown
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    
    const appId = document.getElementById('appId').value.trim();
    if (!appId) {
        showError('Please enter an App ID');
        return;
    }
    
    currentAppId = appId;
    currentPage = page;
    currentChannel = null;
    currentSessionId = null;
    showLoading();
    hideError();
    
    // Read filter parameters from URL
    const urlParams = new URLSearchParams(window.location.search);
    const filterDate = urlParams.get('filterDate');
    const filterPlatform = urlParams.get('filterPlatform');
    const filterClientType = urlParams.get('filterClientType');
    const filterRole = urlParams.get('filterRole');
    
    // Build query parameters
    let queryParams = [`page=${page}`, `per_page=30`];
    
    if (filterDate) {
        // Convert date string (YYYY-MM-DD) to ISO format for API
        // Use the same date for start and end (single day filter)
        // Start date: beginning of day (00:00:00Z)
        // End date: end of day (23:59:59Z) to cover the full day
        const dateStr = filterDate.includes('T') ? filterDate.split('T')[0] : filterDate;
        const startDate = `${dateStr}T00:00:00Z`;
        const endDate = `${dateStr}T23:59:59Z`;
        queryParams.push(`start_date=${encodeURIComponent(startDate)}`);
        queryParams.push(`end_date=${encodeURIComponent(endDate)}`);
    }
    
    if (filterPlatform) {
        queryParams.push(`platform=${encodeURIComponent(filterPlatform)}`);
    }
    
    if (filterClientType) {
        const clientTypeValue = filterClientType === '-1' ? '-1' : filterClientType;
        queryParams.push(`client_type=${encodeURIComponent(clientTypeValue)}`);
    }
    
    if (filterRole) {
        queryParams.push(`role=${encodeURIComponent(filterRole)}`);
    }
    
    // Update URL without page reload
    updateURL(appId, null, null, page);
    
    try {
        const queryString = queryParams.join('&');
        const response = await fetch(`/api/channels/${encodeURIComponent(appId)}?${queryString}`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const data = await response.json();
        if (seq !== viewRequestSeq) return;
        paginationData = data.pagination;
        displayChannels(data.channels);
        updatePagination();
        
        // Show channels view
        showChannelsView();
        
        // Show filter indicator if filters are active
        if (filterDate || filterPlatform || filterClientType || filterRole) {
            showFilterIndicator(filterDate, filterPlatform, filterClientType, filterRole);
        } else {
            hideFilterIndicator();
        }
        
    } catch (error) {
        showError(`Failed to load channels: ${error.message}`);
    } finally {
        hideLoading();
    }
}

function showFilterIndicator(filterDate, filterPlatform, filterClientType, filterRole) {
    let filterHTML = '<div style="margin-bottom: 15px; padding: 10px; background: #e7f3ff; border-left: 4px solid #2196F3; border-radius: 4px;"><strong>🔄 Active Filters:</strong> ';
    const filters = [];
    
    const clientTypeNames = CLIENT_TYPE_NAMES;
    
    if (filterDate) {
        filters.push(`Date: ${esc(filterDate)}`);
    }
    if (filterPlatform) {
        filters.push(`Platform: ${esc(filterPlatform)}`);
    }
    if (filterClientType) {
        if (filterClientType === '-1') {
            filters.push(`Client Type: NULL`);
        } else {
            const clientTypeName = clientTypeNames[parseInt(filterClientType)] || filterClientType;
            filters.push(`Client Type: ${esc(clientTypeName)}`);
        }
    }
    if (filterRole) {
        filters.push(`Role: ${esc(filterRole)}`);
    }
    
    filterHTML += filters.join(' | ');
    filterHTML += ' <button onclick="clearFilters()" style="margin-left: 10px; padding: 4px 8px; background: #f44336; color: white; border: none; border-radius: 4px; cursor: pointer; font-size: 0.85rem;">Clear Filters</button>';
    filterHTML += '</div>';
    
    const channelsView = document.getElementById('channels-view');
    const existingFilter = channelsView.querySelector('.filter-indicator');
    if (existingFilter) {
        existingFilter.remove();
    }
    
    const filterDiv = document.createElement('div');
    filterDiv.className = 'filter-indicator';
    filterDiv.innerHTML = filterHTML;
    channelsView.insertBefore(filterDiv, channelsView.firstChild);
}

function hideFilterIndicator() {
    const channelsView = document.getElementById('channels-view');
    const existingFilter = channelsView.querySelector('.filter-indicator');
    if (existingFilter) {
        existingFilter.remove();
    }
}

function clearFilters() {
    const url = new URL(window.location);
    url.searchParams.delete('filterDate');
    url.searchParams.delete('filterPlatform');
    url.searchParams.delete('filterClientType');
    url.searchParams.delete('filterRole');
    window.location.href = url.toString();
}

function displayChannels(channels) {
    const grid = document.getElementById('channels-grid');
    
    if (channels.length === 0) {
        grid.innerHTML = '<div class="no-data">No channels found for this App ID</div>';
    } else {
        const channelHTML = channels.map(channel => {
            // Generate flags based on client types
            const flags = generateChannelFlags(channel.client_types || []);
            
            return `
            <div class="channel-card" tabindex="0" role="button" data-channel="${esc(channel.channel_name)}" data-session="${esc(channel.channel_session_id || '')}">
                <div class="channel-name" data-full-name="${esc(channel.display_name)}" title="${esc(channel.display_name)}">${esc(channel.display_name)}</div>
                <div class="channel-stats">
                    <div class="stat">
                        <div class="stat-value">${channel.total_minutes.toFixed(1)}</div>
                        <div class="stat-label">Minutes</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${channel.unique_users}</div>
                        <div class="stat-label">Users</div>
                    </div>
                </div>
                ${flags}
                <div style="font-size: 0.9rem; color: #666; margin-top: 10px;">
                    ${channel.first_activity && channel.last_activity ? 
                        `${parseServerDate(channel.first_activity).toLocaleString()} - ${parseServerDate(channel.last_activity).toLocaleString()}` :
                        channel.first_activity ? 
                            `Started: ${parseServerDate(channel.first_activity).toLocaleString()}` :
                            channel.last_activity ? 
                                `Ended: ${parseServerDate(channel.last_activity).toLocaleString()}` :
                                'No activity data'
                    }
                </div>
            </div>
        `;
        }).join('');
        grid.innerHTML = channelHTML;
        grid.querySelectorAll('.channel-card').forEach(card => {
            const open = () => loadChannelDetails(card.dataset.channel, card.dataset.session);
            card.addEventListener('click', open);
            card.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
        });
    }
    
    showResults();
}

function generateChannelFlags(clientTypes) {
    if (!clientTypes || clientTypes.length === 0) {
        return '';
    }
    
    const flagMappings = {
        3: { class: 'flag-local-recording', text: '📹 Local Recording' },
        8: { class: 'flag-applets', text: '📱 Applets' },
        10: { class: 'flag-cloud-recording', text: '☁️ Cloud Recording' },
        15: { class: 'flag-media-server', text: '🖥️ Media Server' },
        27: { class: 'flag-video-moderation', text: '🔍 Agora Video Moderation' },
        28: { class: 'flag-media-pull', text: '⬇️ Media Pull' },
        30: { class: 'flag-media-push', text: '⬆️ Media Push' },
        31: { class: 'flag-linux-send', text: '🐧 Linux Server SDK Send' },
        32: { class: 'flag-linux-receive', text: '🐧 Linux Server SDK Receive' },
        33: { class: 'flag-server-gateway', text: '🚪 Server Gateway' },
        38: { class: 'flag-transcoder-relay', text: '🔄 Cloud Transcoder Relay' },
        40: { class: 'flag-rtsa-lite', text: '📡 RTSA Lite' },
        41: { class: 'flag-rtsa-pro', text: '📡 RTSA Pro' },
        42: { class: 'flag-web-recording', text: '🌐 Web Recording' },
        43: { class: 'flag-media-relay', text: '🔄 Media Relay' },
        47: { class: 'flag-stt', text: '🎤 STT PubBot' },
        48: { class: 'flag-stt', text: '🎧 STT SubBot' },
        50: { class: 'flag-media-gateway', text: '🌐 Media Gateway' },
        51: { class: 'flag-media-gateway', text: '🌐 Media Gateway Standard Codec' },
        52: { class: 'flag-media-gateway', text: '🌐 Media Gateway Advanced Codec' },
        54: { class: 'flag-transcoder', text: '☁️ Cloud Transcoder Standard' },
        55: { class: 'flag-transcoder', text: '☁️ Cloud Transcoder Advanced' },
        60: { class: 'flag-conversational-ai', text: '🤖 Conversational AI' },
        68: { class: 'flag-stt', text: '🎙️ Real-Time STT' },
        69: { class: 'flag-rtls', text: '📺 RTLS Fallback HLS' },
        70: { class: 'flag-ten-gateway', text: '🔗 TEN Gateway' },
        71: { class: 'flag-sip-gateway', text: '☎️ SIP Gateway' }
    };
    
    const clientTypeNames = CLIENT_TYPE_NAMES;
    
    const flags = clientTypes.map(clientType => {
        const mapping = flagMappings[clientType];
        if (mapping) {
            return `<span class="channel-flag ${mapping.class}">${mapping.text}</span>`;
        }
        // Fallback to client type name if no flag mapping exists
        const clientTypeName = clientTypeNames[clientType] || `Type ${clientType}`;
        return `<span class="channel-flag" style="background: linear-gradient(135deg, #6c757d 0%, #5a6268 100%);">${esc(clientTypeName)}</span>`;
    }).join('');
    
    return `<div class="channel-flags">${flags}</div>`;
}

function updatePagination() {
    const paginationDiv = document.getElementById('pagination');
    const prevButton = document.getElementById('prev-page');
    const nextButton = document.getElementById('next-page');
    const paginationInfo = document.getElementById('pagination-info');
    
    if (!paginationData || paginationData.total_pages <= 1) {
        paginationDiv.style.display = 'none';
        return;
    }
    
    paginationDiv.style.display = 'flex';
    
    // Update button states
    prevButton.disabled = !paginationData.has_prev;
    nextButton.disabled = !paginationData.has_next;
    
    // Update pagination info
    const startItem = (paginationData.page - 1) * paginationData.per_page + 1;
    const endItem = Math.min(paginationData.page * paginationData.per_page, paginationData.total);
    paginationInfo.textContent = `Page ${paginationData.page} of ${paginationData.total_pages} (${startItem}-${endItem} of ${paginationData.total})`;
}

function changePage(direction) {
    if (!paginationData) return;
    
    const newPage = currentPage + direction;
    if (newPage >= 1 && newPage <= paginationData.total_pages) {
        loadChannels(newPage);
    }
}

// Update URL without page reload
function updateURL(appId, channel = null, sessionId = null, page = 1) {
    // Read current URL and preserve filter parameters
    const url = new URL(window.location.href);
    
    // Get filter parameters before modifying URL
    const filterDate = url.searchParams.get('filterDate');
    const filterPlatform = url.searchParams.get('filterPlatform');
    const filterClientType = url.searchParams.get('filterClientType');
    const filterRole = url.searchParams.get('filterRole');
    
    
    // Update main parameters
    url.searchParams.set('appId', appId);
    
    if (channel) {
        url.searchParams.set('channel', channel);
        if (sessionId) {
            url.searchParams.set('sessionId', sessionId);
        } else {
            url.searchParams.delete('sessionId');
        }
    } else {
        url.searchParams.delete('channel');
        url.searchParams.delete('sessionId');
    }
    if (page > 1) {
        url.searchParams.set('page', page);
    } else {
        url.searchParams.delete('page');
    }
    
    // Explicitly preserve filter parameters (they might have been deleted above)
    if (filterDate) {
        url.searchParams.set('filterDate', filterDate);
    }
    if (filterPlatform) {
        url.searchParams.set('filterPlatform', filterPlatform);
    }
    if (filterClientType) {
        url.searchParams.set('filterClientType', filterClientType);
    }
    if (filterRole) {
        url.searchParams.set('filterRole', filterRole);
    }
    
    
    // Update URL without reload
    window.history.pushState({}, '', url.href);
}

// Copy current URL to clipboard
function copyPermalink() {
    // Copy the current URL with all parameters
    // The page will load the base call first, then optionally load analytics
    const url = window.location.href;
    
    const button = event.target;
    const originalText = button.textContent;
    
    // Check if clipboard API is available
    if (!navigator.clipboard) {
        // Fallback for older browsers
        const textArea = document.createElement('textarea');
        textArea.value = url;
        document.body.appendChild(textArea);
        textArea.select();
        try {
            document.execCommand('copy');
            button.textContent = 'Copied!';
            button.style.background = '#28a745';
            setTimeout(() => {
                button.textContent = originalText;
                button.style.background = '';
            }, 2000);
        } catch (err) {
            console.error('Failed to copy URL:', err);
            showError('Failed to copy URL to clipboard');
        }
        document.body.removeChild(textArea);
        return;
    }
    
    navigator.clipboard.writeText(url).then(() => {
        // Show a temporary success message
        button.textContent = 'Copied!';
        button.style.background = '#28a745';
        setTimeout(() => {
            button.textContent = originalText;
            button.style.background = '';
        }, 2000);
    }).catch(err => {
        console.error('Failed to copy URL:', err);
        showError('Failed to copy URL to clipboard');
        // Reset button even on error
        button.textContent = originalText;
        button.style.background = '';
    });
}

async function loadChannelDetails(channelName, sessionId = null) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped
    // Hide minutes viewer and export section if shown
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    document.getElementById('export-section').style.display = 'none';
    
    currentChannel = channelName;
    currentSessionId = sessionId;
    
    showLoading();
    
    // Update URL
    updateURL(currentAppId, channelName, sessionId, currentPage);
    
    try {
        let url = `/api/channel/${currentAppId}/${encodeURIComponent(channelName)}`;
        if (sessionId) {
            url += `?session_id=${encodeURIComponent(sessionId)}`;
        }
        const response = await fetch(url);
        
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const data = await response.json();
        if (seq !== viewRequestSeq) return;

        displayChannelDetails(data);
        
    } catch (error) {
        console.error('Error in loadChannelDetails:', error);
        showError(`Failed to load channel details: ${error.message}`);
    } finally {
        hideLoading();
    }
}

function displayChannelDetails(data) {

    
    document.getElementById('channel-details-title').textContent = `Channel: ${data.channel_name}`;
    
    // Add share button to the channel details header
    const channelDetails = document.getElementById('channel-details');
    const existingShareButton = channelDetails.querySelector('.share-button-container');
    if (!existingShareButton) {
        const shareButtonContainer = document.createElement('div');
        shareButtonContainer.className = 'share-button-container';
        shareButtonContainer.style.cssText = 'display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px;';
        
        const backButton = channelDetails.querySelector('.back-btn');
        const shareButton = document.createElement('button');
        shareButton.className = 'btn';
        shareButton.style.cssText = 'background: linear-gradient(135deg, #17a2b8 0%, #138496 100%); padding: 8px 16px; font-size: 0.9rem;';
        shareButton.textContent = '📋 Share Link';
        shareButton.onclick = copyPermalink;
        
        shareButtonContainer.appendChild(backButton.cloneNode(true));
        shareButtonContainer.appendChild(shareButton);
        backButton.parentNode.replaceChild(shareButtonContainer, backButton);
    }
    
    const content = document.getElementById('channel-details-content');



    
    // Add analytics buttons
    const analyticsButtons = `
        <div style="margin-bottom: 20px; display: flex; gap: 10px; flex-wrap: wrap;">
            <button class="btn analytics-btn" data-action="role" data-channel="${esc(data.channel_name)}" style="background: linear-gradient(135deg, #28a745, #20c997);">👥 Role Analytics
            </button>
            <button class="btn analytics-btn" data-action="quality" data-channel="${esc(data.channel_name)}" style="background: linear-gradient(135deg, #fd7e14, #e83e8c);">📊 Quality Metrics
            </button>
            <button class="btn analytics-btn" data-action="multi-user" data-channel="${esc(data.channel_name)}" style="background: linear-gradient(135deg, #6f42c1, #20c997);">👥👥 Multi-User View
            </button>
        </div>
    `;
    
    if (data.sessions.length === 0) {
        content.innerHTML = analyticsButtons + '<div class="no-data">No sessions found for this channel</div>';
    } else {
        content.innerHTML = analyticsButtons + `
            <div style="margin-bottom: 20px;">
                <div class="channel-stats" style="grid-template-columns: repeat(7, 1fr); gap: 8px;">
                    <div class="stat">
                        <div class="stat-value">${data.total_minutes.toFixed(1)}</div>
                        <div class="stat-label">Total Minutes</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${(data.host_minutes || 0).toFixed(1)}</div>
                        <div class="stat-label">Host Minutes</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${(data.audience_minutes || 0).toFixed(1)}</div>
                        <div class="stat-label">Audience Minutes</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${data.unique_users}</div>
                        <div class="stat-label">Unique Users</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${data.unique_hosts || 0}</div>
                        <div class="stat-label">Unique Hosts</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${data.unique_audiences || 0}</div>
                        <div class="stat-label">Unique Audiences</div>
                    </div>
                    <div class="stat">
                        <div class="stat-value">${data.sessions.length}</div>
                        <div class="stat-label">Sessions</div>
                    </div>
                </div>
            </div>
            
            <table class="sessions-table">
                <thead>
                    <tr>
                        <th style="width: 40px;"></th>
                        <th>User ID</th>
                        <th>Account</th>
                        <th>Platform</th>
                        <th>Product ID</th>
                        <th>Reason</th>
                        <th>Join Time</th>
                        <th>Leave Time</th>
                        <th>Duration</th>
                    </tr>
                </thead>
                <tbody>
                    ${data.sessions.map(session => {
                        // Platform mapping
                        const platformNames = PLATFORM_NAMES;
                        
                        // Product ID mapping
                        const productNames = AGORA_MAPPINGS.products;
                        
                        // Platform mapping with client type for Linux
                        let platformName = 'N/A';
                        if (session.platform) {
                            const platformNames = PLATFORM_NAMES;
                            
                            const clientTypeNames = CLIENT_TYPE_NAMES;
                            
                            platformName = platformNames[session.platform] || session.platform;
                            
                            // If it's Linux (6) and we have a client type, append it
                            if (session.platform === 6 && session.client_type) {
                                const clientName = clientTypeNames[session.client_type] || session.client_type;
                                platformName = `${platformName} (${clientName})`;
                            }
                        }
                        const productName = session.product_id ? 
                            (productNames[session.product_id] || session.product_id) : 'N/A';
                        
                        // Determine role for colored dot
                        // RTC mode (communication_mode=1) is always host
                        // Otherwise check is_host flag
                        const isHost = session.communication_mode === 1 || (session.is_host === true);
                        const roleSwitches = session.role_switches || 0;
                        
                        // Create role indicator with icon
                        // Mic icon (🎤) for Host, Ear icon (👂) for Audience
                        let roleIndicator = '';
                        if (roleSwitches > 0) {
                            // Show transition: initial -> final role
                            const finalIcon = isHost ? '🎤' : '👂';
                            const initialIcon = isHost ? '👂' : '🎤';
                            roleIndicator = `<span aria-label="Role switched ${roleSwitches} time(s)" title="Role switched ${roleSwitches} time(s) - Started as ${isHost ? 'Audience' : 'Host'}, ended as ${isHost ? 'Host' : 'Audience'}" style="display: inline-flex; align-items: center; gap: 4px; margin-right: 6px; vertical-align: middle;">
                                <span style="font-size: 0.85em; opacity: 0.7;">${initialIcon}</span>
                                <span style="font-size: 0.7em; color: #666;">→</span>
                                <span style="font-size: 0.85em;">${finalIcon}</span>
                            </span>`;
                        } else {
                            // Single icon without colored background (no role switches)
                            const icon = isHost ? '🎤' : '👂';
                            roleIndicator = `<span aria-label="${isHost ? 'Host' : 'Audience'}" title="${isHost ? 'Host (Broadcaster)' : 'Audience (Listener)'}" style="display: inline-flex; align-items: center; margin-right: 6px; vertical-align: middle; font-size: 0.85em;">${icon}</span>`;
                        }
                        
                        // Show raw numeric values
                        const platformDisplay = session.platform !== null && session.platform !== undefined ? 
                            `${esc(platformName)} <span style="color: #999; font-size: 0.85em;">(${esc(session.platform)})</span>` : 'N/A';
                        const productDisplay = session.product_id !== null && session.product_id !== undefined ? 
                            `${esc(productName)} <span style="color: #999; font-size: 0.85em;">(${esc(session.product_id)})</span>` : 'N/A';
                        
                        // Handle account display with truncation
                        const accountValue = session.account || '';
                        const accountDisplay = accountValue ? 
                            (accountValue.toString().length > 20 ? 
                                accountValue.toString().substring(0, 20) + '...' : 
                                accountValue.toString()) : '';
                        
                        return `
                        <tr>
                            <td style="text-align: center; padding: 4px;">
                                <button class="btn" onclick="showUserAnalytics(${Number(session.uid)})" style="padding: 2px 6px; font-size: 0.7rem; background: linear-gradient(135deg, #6f42c1, #e83e8c);" title="View user analytics" aria-label="View user analytics">
                                    📊
                                </button>
                            </td>
                            <td>
                                ${roleIndicator}
                                ${esc(session.uid)}
                            </td>
                            <td class="account-cell" data-full-account="${esc(accountValue)}" title="${esc(accountValue)}">
                                ${esc(accountDisplay)}
                            </td>
                            <td>${platformDisplay}</td>
                            <td>${productDisplay}</td>
                            <td>${esc(session.reason || 'N/A')}</td>
                            <td>${parseServerDate(session.join_time).toLocaleString()}</td>
                            <td>${session.leave_time ? parseServerDate(session.leave_time).toLocaleString() : 'Active'}</td>
                            <td>${session.duration_minutes ? session.duration_minutes.toFixed(1) + ' min' : 'N/A'}</td>
                        </tr>
                    `;
                    }).join('')}
                </tbody>
            </table>
        `;
    }
    

    showChannelDetails();
}

// Jump to Top functionality
function initializeJumpToTop() {
    const jumpToTopButton = document.getElementById('jumpToTop');
    
    if (!jumpToTopButton) {
        return;
    }
    
    // Show/hide button based on scroll position
    window.addEventListener('scroll', function() {
        if (window.pageYOffset > 300) {
            jumpToTopButton.classList.add('visible');
        } else {
            jumpToTopButton.classList.remove('visible');
        }
    });
}

function initializeTooltips() {
    // First, clean up any existing tooltips
    document.querySelectorAll('.temp-tooltip').forEach(el => el.remove());
    
    const tooltips = document.querySelectorAll('.metric-tooltip');
    
    tooltips.forEach(tooltip => {
        // Remove any existing event listeners to prevent duplicates
        tooltip.removeEventListener('mouseenter', tooltip._mouseEnterHandler);
        tooltip.removeEventListener('mouseleave', tooltip._mouseLeaveHandler);
        
        tooltip._mouseEnterHandler = function(e) {
            // Clean up any existing tooltip for this element
            if (e.target._tooltipEl) {
                e.target._tooltipEl.remove();
                e.target._tooltipEl = null;
            }
            
            const rect = e.target.getBoundingClientRect();
            const tooltipText = e.target.getAttribute('data-tooltip');
            
            // Create a temporary tooltip element
            const tooltipEl = document.createElement('div');
            tooltipEl.className = 'temp-tooltip';
            tooltipEl.textContent = tooltipText;
            tooltipEl.style.cssText = `
                position: fixed;
                background: #333;
                color: white;
                padding: 8px 12px;
                border-radius: 6px;
                font-size: 12px;
                z-index: 10000;
                max-width: 300px;
                white-space: normal;
                text-align: left;
                box-shadow: 0 4px 12px rgba(0,0,0,0.3);
                pointer-events: none;
                opacity: 0;
                transition: opacity 0.3s ease;
            `;
            
            document.body.appendChild(tooltipEl);
            
            // Position the tooltip to the left of the text
            const tooltipRect = tooltipEl.getBoundingClientRect();
            let left = rect.left - tooltipRect.width - 10;
            let top = rect.top + (rect.height / 2) - (tooltipRect.height / 2);
            
            // If left side would go off screen, position to the right
            if (left < 10) {
                left = rect.right + 10;
            }
            
            // Keep within viewport vertically
            if (top < 10) {
                top = 10;
            }
            if (top + tooltipRect.height > window.innerHeight - 10) {
                top = window.innerHeight - tooltipRect.height - 10;
            }
            
            tooltipEl.style.left = left + 'px';
            tooltipEl.style.top = top + 'px';
            tooltipEl.style.opacity = '1';
            
            // Store reference for cleanup
            e.target._tooltipEl = tooltipEl;
        };
        
        tooltip._mouseLeaveHandler = function(e) {
            if (e.target._tooltipEl) {
                e.target._tooltipEl.remove();
                e.target._tooltipEl = null;
            }
        };
        
        tooltip.addEventListener('mouseenter', tooltip._mouseEnterHandler);
        tooltip.addEventListener('mouseleave', tooltip._mouseLeaveHandler);
    });
}


function scrollToTop() {
    window.scrollTo({
        top: 0,
        behavior: 'smooth'
    });
}

function showChannelsView() {
    // Hide minutes viewer and export section if they're shown
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    document.getElementById('export-section').style.display = 'none';
    
    currentChannel = null;
    currentSessionId = null;
    
    // Preserve filter parameters when updating URL
    const url = new URL(window.location.href);
    const filterDate = url.searchParams.get('filterDate');
    const filterPlatform = url.searchParams.get('filterPlatform');
    const filterClientType = url.searchParams.get('filterClientType');
    const filterRole = url.searchParams.get('filterRole');
    
    // Clear channel-related params but preserve filters
    url.searchParams.set('appId', currentAppId);
    url.searchParams.delete('channel');
    url.searchParams.delete('sessionId');
    url.searchParams.delete('view');
    url.searchParams.delete('uid');
    
    // Restore filter parameters
    if (filterDate) {
        url.searchParams.set('filterDate', filterDate);
    }
    if (filterPlatform) {
        url.searchParams.set('filterPlatform', filterPlatform);
    }
    if (filterClientType) {
        url.searchParams.set('filterClientType', filterClientType);
    }
    if (filterRole) {
        url.searchParams.set('filterRole', filterRole);
    }
    
    window.history.pushState({}, '', url.href);
    
    // Hide all analytics sections first and remove show class
    const analyticsSections = ['user-analytics', 'role-analytics', 'quality-metrics', 'multi-user-analytics'];
    analyticsSections.forEach(sectionId => {
        const element = document.getElementById(sectionId);
        element.style.display = 'none';
        element.classList.remove('show');
    });
    
    document.getElementById('channel-details').style.display = 'none';
    document.getElementById('channel-details').classList.remove('show');
    
    // Show results container and channels view
    document.getElementById('results').style.display = 'block';
    document.getElementById('channels-view').style.display = 'block';
    
    // Reset statistics and clear content
    resetAnalyticsContent();
}

function resetAnalyticsContent() {
    // Clear all analytics content
    document.getElementById('user-analytics-content').innerHTML = '';
    document.getElementById('role-analytics-content').innerHTML = '';
    document.getElementById('quality-metrics-content').innerHTML = '';
    document.getElementById('multi-user-content').innerHTML = '';
    
    // Reset titles
    document.getElementById('user-analytics-title').textContent = 'User Analytics';
    document.getElementById('role-analytics-title').textContent = 'Role & Product Analytics';
    document.getElementById('quality-metrics-title').textContent = 'Quality & Health Indicators';
    document.getElementById('multi-user-title').textContent = 'Multi-User Analytics';
    
    // Reset breadcrumbs
    document.getElementById('role-analytics-breadcrumb').textContent = '';
    document.getElementById('quality-metrics-breadcrumb').textContent = '';
    document.getElementById('multi-user-breadcrumb').textContent = '';
    
    // Hide all analytics sections completely and remove show class
    const analyticsSections = ['user-analytics', 'role-analytics', 'quality-metrics', 'multi-user-analytics'];
    analyticsSections.forEach(sectionId => {
        const element = document.getElementById(sectionId);
        element.style.display = 'none';
        element.classList.remove('show');
    });
    
    // Reset page title
    document.title = 'Agora Webhooks Dashboard';
}

async function showMultiUserAnalytics(channelName) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped


    
    try {
        showLoading();
        
        // Fetch multi-user analytics data
        const response = await fetch(`/api/channel/${encodeURIComponent(currentAppId)}/${encodeURIComponent(channelName)}/multi-user?session_id=${encodeURIComponent(currentSessionId)}`);
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        
        const data = await response.json();
        if (seq !== viewRequestSeq) return;

        
        displayMultiUserAnalytics(data, channelName);
        hideLoading();
        
        // Show the multi-user analytics section
        document.getElementById('results').style.display = 'block';
        document.getElementById('channels-view').style.display = 'none';
        document.getElementById('channel-details').style.display = 'none';
        document.getElementById('user-analytics').style.display = 'none';
        document.getElementById('role-analytics').style.display = 'none';
        document.getElementById('quality-metrics').style.display = 'none';
        document.getElementById('multi-user-analytics').style.display = 'block';
        
        // Update URL
        const url = `?appId=${encodeURIComponent(currentAppId)}&channel=${encodeURIComponent(channelName)}&view=multi-user&sessionId=${encodeURIComponent(currentSessionId)}`;
        window.history.pushState({}, '', url);
        
        // Auto-scroll to analytics section
        document.getElementById('multi-user-analytics').scrollIntoView({ behavior: 'smooth', block: 'start' });
        
    } catch (error) {
        console.error('Error loading multi-user analytics:', error);
        showError('Failed to load multi-user analytics: ' + error.message);
        hideLoading();
    }
}

function displayMultiUserAnalytics(data, channelName) {
    document.getElementById('multi-user-title').textContent = `Multi-User Analytics: ${channelName}`;
    document.getElementById('multi-user-breadcrumb').textContent = `Channel: ${channelName} | Session: ${currentSessionId}`;
    
    // Store all users for selection
    window.allUsers = data.users;
    window.selectedUsers = []; // Track selected users to prevent duplicates
    
    const content = document.getElementById('multi-user-content');
    content.innerHTML = `
        <div class="multi-user-grid">
            ${[1, 2, 3, 4].map(panelNum => `
                <div class="user-card" id="user-panel-${panelNum}">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                        <h4>👤 Panel ${panelNum}</h4>
                        <select class="user-selector" data-panel="${panelNum}" onchange="updateUserPanel(${panelNum}, this.value)" style="padding: 4px 8px; font-size: 0.9rem; border: 1px solid #ddd; border-radius: 4px;">
                            <option value="">Select User...</option>
                            ${data.users.map((user, index) => `
                                <option value="${index}" ${index < 4 ? 'selected' : ''}>User ${esc(user.uid)} (${esc(user.total_active_minutes)}min)</option>
                            `).join('')}
                        </select>
                    </div>
                    <div id="user-content-${panelNum}">
                        ${panelNum <= 4 ? generateUserContent(data.users[panelNum - 1]) : '<div style="color: #999; font-style: italic;">No user selected</div>'}
                    </div>
                </div>
            `).join('')}
        </div>
        <p style="text-align: center; color: #666; margin-top: 15px; font-size: 0.9rem;">
            Showing ${data.users.length} users available for selection
        </p>
    `;
    
    // Initialize selected users for first 4 panels (different users)
    window.selectedUsers = [];
    for (let i = 0; i < 4 && i < data.users.length; i++) {
        window.selectedUsers[i] = data.users[i].uid;
    }
    
    // Set the initial dropdown values after DOM is ready
    setTimeout(() => {
        for (let i = 1; i <= 4; i++) {
            const select = document.querySelector(`select[data-panel="${i}"]`);
            if (select && i <= data.users.length) {
                select.value = i - 1; // Set to the user index
                // Also update the content for this panel
                const user = data.users[i - 1];
                const contentDiv = document.getElementById(`user-content-${i}`);
                if (contentDiv && user) {
                    contentDiv.innerHTML = generateUserContent(user);
                }
            }
        }
        
        // Initialize tooltips for the new content
        initializeTooltips();
    }, 100);
}

function generateUserContent(user) {
    if (!user) return '<div style="color: #999; font-style: italic;">No user selected</div>';
    
    // Get the most common platform and convert to readable name
    const platformEntries = Object.entries(user.platform_distribution);
    const mostCommonPlatformId = platformEntries.length > 0 ? 
        platformEntries.reduce((a, b) => a[1] > b[1] ? a : b)[0] : 'Unknown';
    
    // Convert platform ID to readable name
    // Same IDs as mappings.py (served by /api/mappings/platforms)
    const platformMap = PLATFORM_NAMES;
    const mostCommonPlatform = esc(platformMap[mostCommonPlatformId] || mostCommonPlatformId);
    
    return `
        <div class="user-metric">
            <span class="metric-tooltip" data-tooltip="Total number of different channels this user has joined">Channels Joined:</span>
            <span>${user.total_channels_joined}</span>
        </div>
        <div class="user-metric">
            <span class="metric-tooltip" data-tooltip="Total time user spent in active sessions across all channels">Active Minutes:</span>
            <span>${user.total_active_minutes}</span>
        </div>
        <div class="user-metric">
            <span class="metric-tooltip" data-tooltip="Number of times user switched between host and audience roles during sessions">Role Switches:</span>
            <span>${user.total_role_switches}</span>
        </div>
        <div class="user-metric">
            <span>Platform:</span>
            <span>${mostCommonPlatform}</span>
        </div>
        <div class="user-metric">
            <span class="metric-tooltip" data-tooltip="Sessions shorter than 5 seconds - likely failed connection attempts or technical issues">Failed Calls:</span>
            <span>${user.failed_calls}</span>
        </div>
        <div class="user-metric">
            <span class="metric-tooltip" data-tooltip="Users frequently joining/leaving (reason=999) - indicates abnormal user behavior, network issues, or connection problems">Churn Events:</span>
            <span>${user.churn_events}</span>
        </div>
    `;
}

function updateUserPanel(panelNum, userIndex) {
    const contentDiv = document.getElementById(`user-content-${panelNum}`);
    
    if (userIndex === '' || userIndex === null) {
        // Clear selection
        window.selectedUsers[panelNum - 1] = null;
        contentDiv.innerHTML = '<div style="color: #999; font-style: italic;">No user selected</div>';
    } else {
        const user = window.allUsers[parseInt(userIndex)];
        const selectedUid = user.uid;
        
        // Check if user is already selected in another panel
        const existingIndex = window.selectedUsers.indexOf(selectedUid);
        if (existingIndex !== -1 && existingIndex !== panelNum - 1) {
            // User is already selected, swap the panels
            const otherPanelNum = existingIndex + 1;
            const otherUser = window.allUsers.find(u => u.uid === window.selectedUsers[panelNum - 1]);
            
            // Update the other panel
            if (otherUser) {
                document.getElementById(`user-content-${otherPanelNum}`).innerHTML = generateUserContent(otherUser);
                document.querySelector(`select[data-panel="${otherPanelNum}"]`).value = window.allUsers.findIndex(u => u.uid === otherUser.uid);
            } else {
                document.getElementById(`user-content-${otherPanelNum}`).innerHTML = '<div style="color: #999; font-style: italic;">No user selected</div>';
                document.querySelector(`select[data-panel="${otherPanelNum}"]`).value = '';
            }
        }
        
        // Update current panel
        window.selectedUsers[panelNum - 1] = selectedUid;
        contentDiv.innerHTML = generateUserContent(user);
    }
    
    // Update all dropdowns to reflect current selections
    updateAllDropdowns();
    
    // Initialize tooltips for the new content
    setTimeout(() => initializeTooltips(), 50);
}

function updateAllDropdowns() {
    // Update all dropdowns to show available users (not already selected)
    for (let i = 1; i <= 4; i++) {
        const select = document.querySelector(`select[data-panel="${i}"]`);
        if (select) {
            const currentValue = select.value;
            const options = select.querySelectorAll('option');
            
            options.forEach((option, index) => {
                if (index === 0) return; // Skip "Select User..." option
                
                const user = window.allUsers[index - 1];
                const isSelected = window.selectedUsers.includes(user.uid);
                const isCurrentPanel = window.selectedUsers[i - 1] === user.uid;
                
                if (isSelected && !isCurrentPanel) {
                    option.style.display = 'none';
                    option.disabled = true;
                } else {
                    option.style.display = 'block';
                    option.disabled = false;
                }
            });
        }
    }
}

// Handle browser back/forward buttons
window.addEventListener('popstate', function(event) {

    if (event.state) {
        const { appId, channel, sessionId, page, view } = event.state;
        if (view === 'channels') {
            showChannelsView();
        } else if (view === 'channel-details' && channel) {
            loadChannelDetails(appId, channel, sessionId);
        } else if (view === 'user-analytics' && sessionId) {
            // sessionId contains uid for user analytics
            showUserAnalytics(sessionId);
        } else if (view === 'role-analytics' && channel) {
            showRoleAnalytics(channel);
        } else if (view === 'quality-metrics' && channel) {
            showQualityMetrics(channel);
        } else if (channel) {
            // If we have a channel but no specific view, go to channel details
            loadChannelDetails(appId, channel, sessionId);
        } else {
            // Fallback to channels view if state is invalid
            showChannelsView();
        }
    } else {
        showChannelsView();
    }
});

async function showUserAnalytics(uid) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped
    try {
        showLoading();
        const response = await fetch(`/api/user/${encodeURIComponent(currentAppId)}/${encodeURIComponent(uid)}/detailed`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        const data = await response.json();
        if (seq !== viewRequestSeq) return;
        displayUserAnalytics(data, uid);
        hideLoading();
    } catch (error) {
        console.error('Error loading user analytics:', error);
        showError(`Failed to load user analytics: ${error.message}`);
        hideLoading();
        // Don't go back to channels view on error, just show the error
        // showChannelsView();
    }
}

function displayUserAnalytics(data, uid) {
    // Format title with SID like the date formatting
    let titleText = `User Analytics: ${esc(data.uid)}`;
    if (data.sid) {
        titleText += `<span style="font-size: 0.75em; color: #999; margin-left: 8px; font-weight: normal;">${esc(data.sid)}</span>`;
    }
    document.getElementById('user-analytics-title').innerHTML = titleText;
    
    const content = document.getElementById('user-analytics-content');
    content.innerHTML = `
        <div class="analytics-grid">
            <div class="analytics-card">
                <h3>📊 Overview</h3>
                <div class="metric-item">
                    <span class="metric-label">Channels Joined</span>
                    <span class="metric-value">${data.total_channels_joined}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Total Active Minutes</span>
                    <span class="metric-value">${data.total_active_minutes}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Role Switches</span>
                    <span class="metric-value">${data.total_role_switches}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Avg Session Length</span>
                    <span class="metric-value">${data.avg_session_length} min</span>
                </div>
            </div>

            <div class="analytics-card">
                <h3>📱 Platform Distribution</h3>
                ${Object.entries(data.platform_distribution).map(([platform, count]) => `
                    <div class="metric-item">
                        <span class="metric-label">${esc(platform)}</span>
                        <span class="metric-value">${esc(count)} sessions</span>
                    </div>
                `).join('')}
            </div>

            <div class="analytics-card">
                <h3>🔧 Product Usage</h3>
                ${Object.entries(data.product_breakdown).map(([product, minutes]) => `
                    <div class="metric-item">
                        <span class="metric-label">${esc(product)}</span>
                        <span class="metric-value">${esc(minutes)} min</span>
                    </div>
                `).join('')}
            </div>

            <div class="analytics-card">
                <h3>📊 Quality Metrics</h3>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Users frequently joining/leaving (reason=999) - indicates abnormal user behavior, network issues, or connection problems">Churn Events</span>
                    <span class="metric-value">${data.churn_events}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Sessions shorter than 5 seconds - likely failed connection attempts or technical issues">Failed Calls</span>
                    <span class="metric-value">${data.failed_calls}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Score indicating abnormal user behavior patterns (0 = normal, higher = more abnormal)">Spike Score</span>
                    <span class="metric-value">${data.spike_detection_score}</span>
                </div>
            </div>

            <div class="analytics-card">
                <h3>📋 Channels List</h3>
                ${data.channels_list.map(channel => `
                    <div class="metric-item">
                        <span class="metric-label">
                            ${esc(channel.channel_name)}
                            ${channel.is_host ? 
                                (channel.communication_mode === 1 ? '<span class="role-flag rtc">RTC/Host</span>' : '<span class="role-flag host">ILS/Host</span>') : 
                                '<span class="role-flag audience">ILS/Audience</span>'}
                        </span>
                        <span class="metric-value">${channel.total_minutes} min (${channel.session_count} sessions)</span>
                    </div>
                `).join('')}
            </div>

            ${data.quality_insights.length > 0 ? `
            <div class="analytics-card">
                <h3>⚠️ Quality Insights</h3>
                <ul class="insights-list">
                    ${data.quality_insights.map(insight => `<li>${esc(insight)}</li>`).join('')}
                </ul>
            </div>
            ` : ''}
        </div>
    `;

    // Show the analytics section
    document.getElementById('channels-view').style.display = 'none';
    document.getElementById('results').style.display = 'block'; // Make sure results container is visible
    const userAnalyticsSection = document.getElementById('user-analytics');
    userAnalyticsSection.style.display = 'block';
    userAnalyticsSection.classList.add('show');
    
    // Scroll to user analytics section
    setTimeout(() => {
        userAnalyticsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
    
    // Update browser history with session context
    const state = { appId: currentAppId, channel: currentChannel, sessionId: currentSessionId, page: currentPage, view: 'user-analytics' };
    const sessionParam = currentSessionId ? `&sessionId=${encodeURIComponent(currentSessionId)}` : '';
    const channelParam = currentChannel ? `&channel=${encodeURIComponent(currentChannel)}` : '';
    window.history.pushState(state, '', `/?appId=${encodeURIComponent(currentAppId)}${channelParam}${sessionParam}&uid=${encodeURIComponent(uid)}&view=user-analytics`);
    
    // Initialize tooltips for the new content
    setTimeout(() => initializeTooltips(), 100);
    
}

function drawConcurrencyChart(concurrencyData) {
    const canvas = document.getElementById('concurrency-chart');
    if (!canvas) return;
    
    const ctx = canvas.getContext('2d');
    const width = canvas.offsetWidth || 400;
    const height = 200;
    canvas.width = width;
    canvas.height = height;
    
    // Clear canvas
    ctx.clearRect(0, 0, width, height);
    
    if (concurrencyData.length === 0) return;
    
    // Convert timestamps to relative times (minutes from start)
    const startTime = concurrencyData[0][0];
    const endTime = concurrencyData[concurrencyData.length - 1][0];
    const timeRange = endTime - startTime;
    const maxConcurrent = Math.max(...concurrencyData.map(d => d[1]));
    
    // Padding
    const padding = { top: 20, right: 20, bottom: 30, left: 40 };
    const chartWidth = width - padding.left - padding.right;
    const chartHeight = height - padding.top - padding.bottom;
    
    // Draw axes
    ctx.strokeStyle = '#ddd';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padding.left, padding.top);
    ctx.lineTo(padding.left, height - padding.bottom);
    ctx.lineTo(width - padding.right, height - padding.bottom);
    ctx.stroke();
    
    // Draw grid lines and labels
    ctx.fillStyle = '#666';
    ctx.font = '10px sans-serif';
    ctx.textAlign = 'right';
    
    // Y-axis labels
    for (let i = 0; i <= 5; i++) {
        const y = padding.top + (chartHeight / 5) * i;
        const value = Math.round(maxConcurrent * (1 - i / 5));
        ctx.fillText(value.toString(), padding.left - 5, y + 3);
        
        if (i > 0) {
            ctx.strokeStyle = '#eee';
            ctx.beginPath();
            ctx.moveTo(padding.left, y);
            ctx.lineTo(width - padding.right, y);
            ctx.stroke();
        }
    }
    
    // X-axis labels (time)
    ctx.textAlign = 'center';
    ctx.fillStyle = '#666';
    for (let i = 0; i <= 4; i++) {
        const x = padding.left + (chartWidth / 4) * i;
        const timeOffset = (timeRange / 4) * i;
        const minutes = Math.round(timeOffset / 60);
        ctx.fillText(minutes + 'm', x, height - padding.bottom + 15);
    }
    
    // Draw line
    ctx.strokeStyle = '#667eea';
    ctx.lineWidth = 2;
    ctx.beginPath();
    
    for (let i = 0; i < concurrencyData.length; i++) {
        const [timestamp, count] = concurrencyData[i];
        const x = padding.left + ((timestamp - startTime) / timeRange) * chartWidth;
        const y = padding.top + chartHeight - (count / maxConcurrent) * chartHeight;
        
        if (i === 0) {
            ctx.moveTo(x, y);
        } else {
            ctx.lineTo(x, y);
        }
    }
    ctx.stroke();
    
    // Fill area under line
    ctx.fillStyle = 'rgba(102, 126, 234, 0.2)';
    ctx.lineTo(width - padding.right, height - padding.bottom);
    ctx.lineTo(padding.left, height - padding.bottom);
    ctx.closePath();
    ctx.fill();
    
    // Draw points
    ctx.fillStyle = '#667eea';
    for (let i = 0; i < concurrencyData.length; i++) {
        const [timestamp, count] = concurrencyData[i];
        const x = padding.left + ((timestamp - startTime) / timeRange) * chartWidth;
        const y = padding.top + chartHeight - (count / maxConcurrent) * chartHeight;
        
        ctx.beginPath();
        ctx.arc(x, y, 3, 0, Math.PI * 2);
        ctx.fill();
    }
}

async function showRoleAnalytics(channelName) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped


    try {
        showLoading();
        const response = await fetch(`/api/channel/${encodeURIComponent(currentAppId)}/${encodeURIComponent(channelName)}/role-analytics?session_id=${encodeURIComponent(currentSessionId)}`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        const data = await response.json();
        if (seq !== viewRequestSeq) return;
        displayRoleAnalytics(data, channelName);
        hideLoading();
    } catch (error) {
        console.error('Error loading role analytics:', error);
        showError(`Failed to load role analytics: ${error.message}`);
        hideLoading();
        // Show back button on error
        showChannelsView();
    }
}

function displayRoleAnalytics(data, channelName) {


    document.getElementById('role-analytics-title').textContent = `Role & Product Analytics: ${data.channel_name}`;
    
    const content = document.getElementById('role-analytics-content');

    
    const htmlContent = `
        <div class="analytics-grid">
            <div class="analytics-card">
                <h3>👥 Role Breakdown</h3>
                <div class="metric-item">
                    <span class="metric-label">Total Minutes</span>
                    <span class="metric-value">${data.total_minutes}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Host Minutes</span>
                    <span class="metric-value">${data.host_minutes}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Audience Minutes</span>
                    <span class="metric-value">${data.audience_minutes}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label">Role Switches</span>
                    <span class="metric-value">${data.role_switches}</span>
                </div>
                ${data.wall_clock_minutes ? `
                <div class="metric-item">
                    <span class="metric-label">Wall Clock Time</span>
                    <span class="metric-value">${data.wall_clock_minutes} min</span>
                </div>
                ` : ''}
            </div>

            <div class="analytics-card">
                <h3>🔧 Product Usage</h3>
                ${Object.entries(data.product_breakdown).map(([product, minutes]) => `
                    <div class="metric-item">
                        <span class="metric-label">${esc(product)}</span>
                        <span class="metric-value">${esc(minutes)} min</span>
                    </div>
                `).join('')}
            </div>

            <div class="analytics-card">
                <h3>📱 Platform Usage</h3>
                ${Object.entries(data.platform_breakdown).map(([platform, minutes]) => `
                    <div class="metric-item">
                        <span class="metric-label">${esc(platform)}</span>
                        <span class="metric-value">${esc(minutes)} min</span>
                    </div>
                `).join('')}
            </div>
        </div>
    `;
    


    content.innerHTML = htmlContent;

    
    // Test if content is visible




    // Show the analytics section
    document.getElementById('channels-view').style.display = 'none';
    document.getElementById('results').style.display = 'block'; // Make sure results container is visible
    const roleAnalyticsSection = document.getElementById('role-analytics');
    roleAnalyticsSection.style.display = 'block';
    roleAnalyticsSection.classList.add('show');
    



    
    // Analytics section is now visible

    


    
    // Analytics content is now visible
    setTimeout(() => {


        
        // Scroll to analytics section
        roleAnalyticsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
    
    // Update page title to show current channel and session context
    const sessionContext = currentSessionId ? ` (Session: ${currentSessionId})` : '';
    document.title = `Role Analytics - ${channelName}${sessionContext} | Agora Webhooks Dashboard`;
    
    // Update breadcrumb to show session context
    const breadcrumb = currentSessionId ? 
        `Channel: ${channelName} | Session: ${currentSessionId}` : 
        `Channel: ${channelName}`;
    document.getElementById('role-analytics-breadcrumb').textContent = breadcrumb;
    
    // Update browser history with session context
    const state = { appId: currentAppId, channel: channelName, sessionId: currentSessionId, page: currentPage, view: 'role-analytics' };
    const sessionParam = currentSessionId ? `&sessionId=${encodeURIComponent(currentSessionId)}` : '';
    window.history.pushState(state, '', `/?appId=${encodeURIComponent(currentAppId)}&channel=${encodeURIComponent(channelName)}&view=role-analytics${sessionParam}`);
    
    // Initialize tooltips for the new content
    setTimeout(() => initializeTooltips(), 100);
    
}

async function showQualityMetrics(channelName) {
    const seq = ++viewRequestSeq;  // newer navigation wins; stale responses are dropped


    try {
        showLoading();
        const response = await fetch(`/api/channel/${encodeURIComponent(currentAppId)}/${encodeURIComponent(channelName)}/quality-metrics?session_id=${encodeURIComponent(currentSessionId)}`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        const data = await response.json();
        if (seq !== viewRequestSeq) return;
        displayQualityMetrics(data, channelName);
        hideLoading();
    } catch (error) {
        console.error('Error loading quality metrics:', error);
        showError(`Failed to load quality metrics: ${error.message}`);
        hideLoading();
        // Show back button on error
        showChannelsView();
    }
}

function displayQualityMetrics(data, channelName) {
    document.getElementById('quality-metrics-title').textContent = `Quality & Health Indicators: ${data.channel_name}`;
    
    const content = document.getElementById('quality-metrics-content');
    
    // Format peak time if available
    let peakTimeDisplay = '';
    if (data.peak_concurrent_time) {
        const d = parseServerDate(data.peak_concurrent_time);
        const dateStr = `${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')}/${String(d.getFullYear()).slice(-2)}`;
        const timeStr = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true }).replace(/\s/g, '');
        peakTimeDisplay = '<span style=\"font-size: 0.75em; color: #999; margin-left: 8px; font-weight: normal;\">• ' + dateStr + ', ' + timeStr + '</span>';
    }
    
    content.innerHTML = `
        <div class="analytics-grid">
            <div class="analytics-card">
                <h3>📊 Quality Overview</h3>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Overall call quality score based on session duration, churn rate, and connection stability (0-100 scale)">Quality Score</span>
                    <span class="metric-value">${data.quality_score}/100</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Average duration of user sessions in this channel - longer sessions indicate better engagement">Avg Session Length</span>
                    <span class="metric-value">${data.avg_user_session_length} min</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Peak number of users connected simultaneously - shows channel capacity and popularity">Max Concurrent Users</span>
                    <span class="metric-value">${data.max_concurrent_users}${peakTimeDisplay}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Users frequently joining/leaving (reason=999) - indicates abnormal user behavior, network issues, or connection problems">Churn Events</span>
                    <span class="metric-value">${data.churn_events}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Sessions shorter than 5 seconds - likely failed connection attempts or technical issues">Failed Calls</span>
                    <span class="metric-value">${data.failed_calls}</span>
                </div>
                <div class="metric-item">
                    <span class="metric-label metric-tooltip" data-tooltip="Channels with only 1 user - likely test or abandoned channels">Test Channels</span>
                    <span class="metric-value">${data.test_channels}</span>
                </div>
            </div>

            ${data.concurrency_over_time && data.concurrency_over_time.length > 0 ? `
            <div class="analytics-card">
                <h3>📈 Concurrent Users Over Time</h3>
                <div style="margin-top: 15px;">
                    <canvas id="concurrency-chart" style="max-width: 100%; height: 200px;"></canvas>
                </div>
            </div>
            ` : ''}

            <div class="analytics-card">
                <h3>📈 Session Length Distribution</h3>
                ${Object.entries(data.session_length_histogram).map(([range, count]) => `
                    <div class="histogram-bar">
                        <span class="histogram-label">${esc(range)}</span>
                        <div class="histogram-bar-fill" style="width: ${Math.max(20, (count / Math.max(...Object.values(data.session_length_histogram))) * 200)}px">
                            <span style="margin-left: 8px; color: white; font-size: 0.8rem;">${count}</span>
                        </div>
                    </div>
                `).join('')}
            </div>

            ${data.insights.length > 0 ? `
            <div class="analytics-card">
                <h3>⚠️ Quality Insights</h3>
                <ul class="insights-list">
                    ${data.insights.map(insight => `<li>${esc(insight)}</li>`).join('')}
                </ul>
            </div>
            ` : ''}
        </div>
    `;

    // Show the analytics section
    document.getElementById('channels-view').style.display = 'none';
    document.getElementById('results').style.display = 'block'; // Make sure results container is visible
    const qualityMetricsSection = document.getElementById('quality-metrics');
    qualityMetricsSection.style.display = 'block';
    qualityMetricsSection.classList.add('show');
    
    // Scroll to quality metrics section
    setTimeout(() => {
        qualityMetricsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 100);
    
    // Update page title to show current channel and session context
    const sessionContext = currentSessionId ? ` (Session: ${currentSessionId})` : '';
    document.title = `Quality Metrics - ${channelName}${sessionContext} | Agora Webhooks Dashboard`;
    
    // Update breadcrumb to show session context
    const breadcrumb = currentSessionId ? 
        `Channel: ${channelName} | Session: ${currentSessionId}` : 
        `Channel: ${channelName}`;
    document.getElementById('quality-metrics-breadcrumb').textContent = breadcrumb;
    
    // Update browser history with session context
    const state = { appId: currentAppId, channel: channelName, sessionId: currentSessionId, page: currentPage, view: 'quality-metrics' };
    const sessionParam = currentSessionId ? `&sessionId=${encodeURIComponent(currentSessionId)}` : '';
    window.history.pushState(state, '', `/?appId=${encodeURIComponent(currentAppId)}&channel=${encodeURIComponent(channelName)}&view=quality-metrics${sessionParam}`);
    
    // Initialize tooltips for the new content
    setTimeout(() => initializeTooltips(), 100);
    
    // Draw concurrency chart if data available
    if (data.concurrency_over_time && data.concurrency_over_time.length > 0) {
        setTimeout(() => {
            drawConcurrencyChart(data.concurrency_over_time);
        }, 200);
    }
}

function showChannelDetails() {
    // Hide minutes viewer and export section if shown
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    document.getElementById('export-section').style.display = 'none';

    
    // First, ensure the results container is visible
    const results = document.getElementById('results');
    if (results) {
        results.style.display = 'block';

    }
    
    const channelsView = document.getElementById('channels-view');
    const channelDetails = document.getElementById('channel-details');


    
    if (channelsView) {
        channelsView.style.display = 'none';

    }
    if (channelDetails) {
        channelDetails.style.display = 'block';
        channelDetails.classList.add('show');






    }
}

function showLoading() {
    document.getElementById('loading').style.display = 'block';
    document.getElementById('results').style.display = 'none';
}

function hideLoading() {
    document.getElementById('loading').style.display = 'none';
}

function showResults() {
    document.getElementById('results').style.display = 'block';
}

function showError(message) {
    const errorDiv = document.getElementById('error');
    errorDiv.textContent = message;
    errorDiv.style.display = 'block';
    errorDiv.style.color = '#d32f2f';
    errorDiv.style.backgroundColor = '#ffebee';
    errorDiv.style.border = '1px solid #f44336';
}

function showSuccess(message) {
    const errorDiv = document.getElementById('error');
    errorDiv.textContent = message;
    errorDiv.style.display = 'block';
    errorDiv.style.color = '#2e7d32';
    errorDiv.style.backgroundColor = '#e8f5e8';
    errorDiv.style.border = '1px solid #4caf50';
}

function hideError() {
    document.getElementById('error').style.display = 'none';
}

// Allow Enter key to trigger search
document.getElementById('appId').addEventListener('keypress', function(e) {
    if (e.key === 'Enter') {
        loadChannels();
    }
});

// Export functionality
function showExportSection() {
    // Hide all other sections
    document.getElementById('results').style.display = 'none';
    document.getElementById('channels-view').style.display = 'none';
    document.getElementById('channel-details').style.display = 'none';
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    
    // Hide all analytics sections
    document.getElementById('user-analytics').style.display = 'none';
    document.getElementById('role-analytics').style.display = 'none';
    document.getElementById('quality-metrics').style.display = 'none';
    document.getElementById('multi-user-analytics').style.display = 'none';
    
    // Show export section
    document.getElementById('export-section').style.display = 'block';
    
    // Copy current app ID to export form if available
    const currentAppId = document.getElementById('appId').value;
    if (currentAppId) {
        document.getElementById('exportAppId').value = currentAppId;
        loadExportChannels(currentAppId);
    }
    // Set default date range (today)
    const today = new Date();
    document.getElementById('exportEndDate').value = today.toISOString().split('T')[0];
    document.getElementById('exportStartDate').value = today.toISOString().split('T')[0];
}

function hideExportSection() {
    document.getElementById('export-section').style.display = 'none';
    
    // Show results section again if there's an app ID
    if (currentAppId) {
        document.getElementById('results').style.display = 'block';
        showChannelsView();
    }
}

async function loadExportChannels(appId) {
    if (!appId) return;
    
    try {
        const response = await fetch(`/api/export/${encodeURIComponent(appId)}/channels`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${response.statusText}`);
        }
        
        const data = await response.json();
        const channelSelect = document.getElementById('exportChannel');
        channelSelect.innerHTML = '<option value="">All Channels</option>';
        
        data.channels.forEach(channel => {
            const option = document.createElement('option');
            option.value = channel.channel_name;
            option.textContent = channel.channel_name;
            channelSelect.appendChild(option);
        });
        
    } catch (error) {
        console.error('Error loading export channels:', error);
    }
}

async function loadExportData() {
    const appId = document.getElementById('exportAppId').value.trim();
    if (!appId) {
        showError('Please enter an App ID for export');
        return;
    }
    
    const startDate = document.getElementById('exportStartDate').value;
    const endDate = document.getElementById('exportEndDate').value;
    const channelName = document.getElementById('exportChannel').value;
    const format = document.getElementById('exportFormat').value;
    const includeWebhooks = document.getElementById('includeWebhooks').checked;
    const includeSessions = document.getElementById('includeSessions').checked;
    const includeMetrics = document.getElementById('includeMetrics') ? document.getElementById('includeMetrics').checked : true;
    
    if (!startDate || !endDate) {
        showError('Please select both start and end dates');
        return;
    }
    
    // Validate date range (max 30 days)
    const start = new Date(startDate);
    const end = new Date(endDate);
    const diffTime = Math.abs(end - start);
    const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));
    
    if (diffDays > 30) {
        showError('Date range cannot exceed 30 days');
        return;
    }
    
    showLoading();
    hideError();
    
    try {
        const exportRequest = {
            start_date: startDate + 'T00:00:00Z',
            end_date: endDate + 'T23:59:59Z',
            channel_name: channelName && channelName.trim() ? channelName.trim() : null,
            format: format,
            include_webhook_events: includeWebhooks,
            include_sessions: includeSessions,
            include_metrics: includeMetrics
        };
        
        // Remove null values to avoid validation issues
        Object.keys(exportRequest).forEach(key => {
            if (exportRequest[key] === null || exportRequest[key] === undefined) {
                delete exportRequest[key];
            }
        });
        
        const response = await fetch(`/api/export/${encodeURIComponent(appId)}`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(exportRequest)
        });
        
        if (!response.ok) {
            let errorMessage = `HTTP ${response.status}: ${response.statusText}`;
            try {
                const errorData = await response.json();
                // Handle detail as array or string
                if (errorData.detail) {
                    if (Array.isArray(errorData.detail)) {
                        // FastAPI validation errors - extract field names and messages
                        errorMessage = errorData.detail.map(err => {
                            if (typeof err === 'object') {
                                const field = err.loc ? err.loc.join('.') : 'unknown';
                                const msg = err.msg || 'Field required';
                                return `${field}: ${msg}`;
                            }
                            return String(err);
                        }).join(', ');
                    } else if (typeof errorData.detail === 'string') {
                        errorMessage = errorData.detail;
                    } else {
                        errorMessage = JSON.stringify(errorData.detail);
                    }
                } else if (errorData.message) {
                    errorMessage = typeof errorData.message === 'string' ? errorData.message : JSON.stringify(errorData.message);
                }
            } catch (e) {
                // If JSON parsing fails, use the status text
            }
            throw new Error(errorMessage);
        }
        
        if (format === 'csv') {
            // Handle CSV export - download zip file
            const blob = await response.blob();
            const filename = `agora_export_${appId}_${startDate}_to_${endDate}.zip`;
            downloadFile(blob, filename);
            
            // Get record count from response headers or estimate
            const recordCount = response.headers.get('X-Total-Records') || 'multiple files';
            hideExportSection();
            showSuccess(`Export completed! ${recordCount} records exported as ZIP file.`);
        } else {
            // Handle JSON export - download single file
            const data = await response.json();
            downloadJSONFile(data, appId, startDate, endDate);
            
            hideExportSection();
            showSuccess(`Export completed! ${data.export_info ? data.export_info.total_records : 0} records exported.`);
        }
        
    } catch (error) {
        console.error('Export error:', error);
        const errorMessage = error.message || error.toString() || 'Unknown error occurred';
        showError(`Export failed: ${errorMessage}`);
    } finally {
        hideLoading();
    }
}

function downloadJSONFile(data, appId, startDate, endDate) {
    const filename = `agora_export_${appId}_${startDate}_to_${endDate}.json`;
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    downloadFile(blob, filename);
}

// CSV files are now downloaded as a single ZIP file

function downloadFile(blob, filename) {
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.URL.revokeObjectURL(url);
}

// Auto-load channels when app ID changes in export form
document.getElementById('exportAppId').addEventListener('input', function(e) {
    const appId = e.target.value.trim();
    if (appId) {
        loadExportChannels(appId);
    } else {
        // Clear channels if no app ID
        const channelSelect = document.getElementById('exportChannel');
        channelSelect.innerHTML = '<option value="">All Channels</option>';
    }
});

// Minutes Analytics Viewer functions
let minutesChart = null;

function showMinutesViewer() {
    // Hide all channels and analytics sections
    document.getElementById('results').style.display = 'none';
    document.getElementById('channels-view').style.display = 'none';
    document.getElementById('channel-details').style.display = 'none';
    document.getElementById('export-section').style.display = 'none';
    
    // Hide all analytics sections
    document.getElementById('user-analytics').style.display = 'none';
    document.getElementById('role-analytics').style.display = 'none';
    document.getElementById('quality-metrics').style.display = 'none';
    document.getElementById('multi-user-analytics').style.display = 'none';
    
    // Show minutes viewer section
    document.getElementById('minutes-viewer-section').style.display = 'block';
    
    // Copy current app ID to minutes form if available
    if (currentAppId) {
        document.getElementById('minutesAppId').value = currentAppId;
        // Load platforms and client types when app ID is available
        loadPlatformsForMinutes(currentAppId);
        loadClientTypesForMinutes(currentAppId);
    }
    
    // Set default dates (last 30 days)
    const today = new Date();
    const thirtyDaysAgo = new Date(today);
    thirtyDaysAgo.setDate(today.getDate() - 30);
    
    document.getElementById('minutesEndDate').value = today.toISOString().split('T')[0];
    document.getElementById('minutesStartDate').value = thirtyDaysAgo.toISOString().split('T')[0];
    
    // Add event listener for platform change
    document.addEventListener('change', function(e) {
        if (e.target.classList.contains('platform-checkbox')) {
            const appId = document.getElementById('minutesAppId').value.trim();
            const selectedPlatforms = Array.from(document.querySelectorAll('.platform-checkbox:checked')).map(cb => parseInt(cb.value));
            if (appId) {
                loadClientTypesForMinutes(appId, selectedPlatforms);
            } else {
                // Clear client types if no platforms selected
                const container = document.getElementById('minutesClientTypesContainer');
                container.innerHTML = '<small style="color: #666; font-size: 0.75rem;">Select platforms first to see available client types</small>';
            }
        }
    });
}

async function getPlatformMapping() {
    return PLATFORM_NAMES;
}

async function loadPlatformsForMinutes(appId) {
    if (!appId) {
        return;
    }
    
    try {
        const response = await fetch(`/api/analytics/platforms/${encodeURIComponent(appId)}`);
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        
        const data = await response.json();
        const container = document.getElementById('minutesPlatformsContainer');
        
        // Clear existing checkboxes
        container.innerHTML = '';
        
        // Add checkboxes for each platform
        if (data.platforms.length === 0) {
            container.innerHTML = '<small style="color: #666; font-size: 0.75rem;">No platforms available</small>';
        } else {
            data.platforms.forEach(platform => {
                const label = document.createElement('label');
                label.style.cssText = 'display: flex; align-items: center; gap: 6px; margin-bottom: 4px; font-size: 0.85rem;';
                
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.className = 'platform-checkbox';
                checkbox.value = platform.id;
                
                label.appendChild(checkbox);
                label.appendChild(document.createTextNode(platform.name));
                container.appendChild(label);
            });
        }
        
    } catch (error) {
        console.error('Error loading platforms:', error);
        const container = document.getElementById('minutesPlatformsContainer');
        container.innerHTML = '<small style="color: #d32f2f; font-size: 0.75rem;">Error loading platforms</small>';
    }
}

async function loadClientTypesForMinutes(appId, platformIds = null) {
    if (!appId) {
        return;
    }
    
    try {
        let url = `/api/analytics/client-types/${appId}`;
        let clientTypesToShow = [];
        
        // Filter client types by selected platforms if applicable
        if (platformIds && platformIds.length > 0) {
            // Get client types for each selected platform
            const clientTypePromises = platformIds.map(platformId => 
                fetch(`${url}?platform_id=${platformId}`).then(r => r.json())
            );
            const results = await Promise.all(clientTypePromises);
            
            // Combine and deduplicate client types
            const allClientTypes = new Map();
            results.forEach(result => {
                result.client_types.forEach(ct => {
                    if (!allClientTypes.has(ct.id)) {
                        allClientTypes.set(ct.id, ct);
                    }
                });
            });
            clientTypesToShow = Array.from(allClientTypes.values());
        } else {
            // Get all client types
            const response = await fetch(url);
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            const data = await response.json();
            clientTypesToShow = data.client_types;
        }
        
        const container = document.getElementById('minutesClientTypesContainer');
        
        // Clear existing checkboxes
        container.innerHTML = '';
        
        // Sort by ID
        clientTypesToShow.sort((a, b) => a.id - b.id);
        
        // Only add "None" option if Linux (platform 6) is selected
        const selectedPlatforms = Array.from(document.querySelectorAll('.platform-checkbox:checked')).map(cb => parseInt(cb.value));
        const linuxSelected = selectedPlatforms.includes(6);
        
        if (linuxSelected) {
            // Add "None" option for Linux NULL client_type
            const noneLabel = document.createElement('label');
            noneLabel.style.cssText = 'display: flex; align-items: center; gap: 6px; margin-bottom: 4px; font-size: 0.85rem;';
            
            const noneCheckbox = document.createElement('input');
            noneCheckbox.type = 'checkbox';
            noneCheckbox.className = 'client-type-checkbox';
            noneCheckbox.value = 'null';
            noneCheckbox.setAttribute('data-is-none', 'true');
            
            noneLabel.appendChild(noneCheckbox);
            noneLabel.appendChild(document.createTextNode('None'));
            container.appendChild(noneLabel);
        }
        
        // Add checkboxes for each client type
        if (clientTypesToShow.length === 0) {
            if (!linuxSelected) {
                container.innerHTML = '<small style="color: #666; font-size: 0.75rem;">No client types available for selected platforms</small>';
            }
        } else {
            clientTypesToShow.forEach(ct => {
                const label = document.createElement('label');
                label.style.cssText = 'display: flex; align-items: center; gap: 6px; margin-bottom: 4px; font-size: 0.85rem;';
                
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.className = 'client-type-checkbox';
                checkbox.value = ct.id;
                
                label.appendChild(checkbox);
                label.appendChild(document.createTextNode(ct.name));
                container.appendChild(label);
            });
        }
        
    } catch (error) {
        console.error('Error loading client types:', error);
        const container = document.getElementById('minutesClientTypesContainer');
        container.innerHTML = '<small style="color: #d32f2f; font-size: 0.75rem;">Error loading client types</small>';
    }
}

function hideMinutesViewer() {
    document.getElementById('minutes-viewer-section').style.display = 'none';
    document.getElementById('minutes-chart-container').style.display = 'none';
    if (minutesChart) {
        minutesChart.destroy();
        minutesChart = null;
    }
}

async function loadMinutesAnalytics() {
    const appId = document.getElementById('minutesAppId').value.trim();
    if (!appId) {
        showError('Please enter an App ID');
        return;
    }
    
    const startDate = document.getElementById('minutesStartDate').value;
    const endDate = document.getElementById('minutesEndDate').value;
    const period = document.getElementById('minutesPeriod').value;
    
    // Get selected platforms
    const selectedPlatforms = Array.from(document.querySelectorAll('.platform-checkbox:checked')).map(cb => parseInt(cb.value));
    
    // Get selected client types - handle "null" specially
    const selectedClientTypes = Array.from(document.querySelectorAll('.client-type-checkbox:checked')).map(cb => {
        const value = cb.value;
        if (value === 'null' || cb.getAttribute('data-is-none') === 'true') {
            return null; // Send null for None client type
        }
        return parseInt(value);
    });
    
    // Get selected roles
    const selectedRoles = Array.from(document.querySelectorAll('.role-checkbox:checked')).map(cb => cb.value);
    
    // Get breakdown dimension (with fallback to default)
    const breakdownBySelect = document.getElementById('minutesBreakdownBy');
    const breakdownBy = breakdownBySelect ? breakdownBySelect.value : 'role';
    
    // Save timezone preference
    const timezoneSelect = document.getElementById('minutesTimezone');
    if (timezoneSelect) {
        localStorage.setItem('minutesTimezone', timezoneSelect.value);
    }
    
    if (!startDate || !endDate) {
        showError('Please select both start and end dates');
        return;
    }
    
    showLoading();
    
    try {
        const requestBody = {
            app_id: appId,
            start_date: startDate + 'T00:00:00Z',
            end_date: endDate + 'T23:59:59Z',
            period: period,
            platforms: selectedPlatforms.length > 0 ? selectedPlatforms : null,
            client_types: selectedClientTypes.length > 0 ? selectedClientTypes : null,
            role: selectedRoles.length > 0 ? selectedRoles : null,
            breakdown_by: breakdownBy
        };
        
        // Remove null/empty values, but keep arrays that contain null values
        Object.keys(requestBody).forEach(key => {
            const value = requestBody[key];
            // Don't remove client_types if it's an array (even if it contains null)
            if (key === 'client_types' && Array.isArray(value) && value.length > 0) {
                return; // Keep the array
            }
            // Remove null/undefined/empty values for other fields
            if (value === null || value === undefined || value === '') {
                delete requestBody[key];
            }
        });
        
        const response = await fetch(`/api/analytics/minutes/${encodeURIComponent(appId)}`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(requestBody)
        });
        
        if (!response.ok) {
            const errorData = await response.json().catch(() => ({ detail: 'Unknown error' }));
            throw new Error(errorData.detail || `HTTP ${response.status}`);
        }
        
        const data = await response.json();
        
        // Display chart
        displayMinutesChart(data);
        
        // Display summary (async)
        await displayMinutesSummary(data);
        
        document.getElementById('minutes-chart-container').style.display = 'block';
        
    } catch (error) {
        console.error('Minutes analytics error:', error);
        const errorMessage = error.message || error.toString() || 'Unknown error occurred';
        showError(`Failed to load minutes analytics: ${errorMessage}`);
    } finally {
        hideLoading();
    }
}

// Store chart data globally for onClick handler
let currentChartData = null;
let currentChartFilters = null; // Store original filters used to generate chart

function displayMinutesChart(data) {
    const ctx = document.getElementById('minutesChart').getContext('2d');
    
    // Store data globally for onClick handler
    currentChartData = data;
    
    // Store original filters - get from response or from UI
    const selectedRoles = Array.from(document.querySelectorAll('.role-checkbox:checked')).map(cb => cb.value);
    const selectedPlatforms = Array.from(document.querySelectorAll('.platform-checkbox:checked')).map(cb => parseInt(cb.value));
    const selectedClientTypes = Array.from(document.querySelectorAll('.client-type-checkbox:checked')).map(cb => {
        const value = cb.value;
        if (value === 'null' || cb.getAttribute('data-is-none') === 'true') {
            return null;
        }
        return parseInt(value);
    });
    
    currentChartFilters = {
        roles: selectedRoles,
        platforms: selectedPlatforms,
        clientTypes: selectedClientTypes,
        breakdownBy: document.getElementById('minutesBreakdownBy')?.value || 'role'
    };
    
    
    // Destroy existing chart if it exists
    if (minutesChart) {
        minutesChart.destroy();
    }
    
    // Show warning if too many series
    const warningDiv = document.getElementById('chart-warning');
    const seriesCountSpan = document.getElementById('series-count');
    if (data.series.length > 15) {
        warningDiv.style.display = 'block';
        seriesCountSpan.textContent = data.series.length;
    } else {
        warningDiv.style.display = 'none';
    }
    
    // Get timezone preference (default to UTC)
    const timezone = document.getElementById('minutesTimezone').value || localStorage.getItem('minutesTimezone') || 'UTC';
    
    // Convert dates based on selected timezone
    const labels = data.data_points.map(dp => {
        if (timezone === 'UTC') {
            return dp.display_date; // Use UTC display as-is
        } else {
            // Convert UTC date to local timezone
            // Parse the date string (format: "YYYY-MM-DD" or "YYYY-MM")
            const dateStr = dp.date;
            let date;
            if (data.period === 'day') {
                // For daily: date is "YYYY-MM-DD", treat as UTC midnight
                date = new Date(dateStr + 'T00:00:00Z');
            } else {
                // For monthly: date is "YYYY-MM", treat as first day of month UTC
                date = new Date(dateStr + '-01T00:00:00Z');
            }
            // Format in local timezone
            if (data.period === 'day') {
                return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
            } else {
                return date.toLocaleDateString('en-US', { month: 'long', year: 'numeric' });
            }
        }
    });
    
    // Build datasets from series
    const datasets = data.series.map(series => ({
        label: series.label,
        data: series.data,
        borderColor: series.color,
        backgroundColor: series.color + '33', // Add transparency (hex alpha)
        tension: 0.4,
        fill: false,
        pointRadius: data.series.length > 20 ? 2 : 3, // Smaller points if many series
        pointHoverRadius: 5
    }));
    
    // Configure legend based on number of series
    const legendConfig = data.series.length > 10 ? {
        display: true,
        position: 'right',
        align: 'start',
        labels: {
            boxWidth: 10,
            padding: 4,
            font: {
                size: 10
            },
            usePointStyle: true,
            maxWidth: 200
        },
        // Make legend scrollable if too many items
        maxHeight: 350
    } : {
        display: true,
        position: 'top',
        labels: {
            boxWidth: 12,
            padding: 8,
            usePointStyle: true
        }
    };
    
    minutesChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: labels,
            datasets: datasets
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: {
                mode: 'index',
                intersect: false
            },
            onClick: function(event, elements) {
                if (elements.length > 0 && currentChartData) {
                    const element = elements[0];
                    const datasetIndex = element.datasetIndex;
                    const index = element.index;
                    
                    // Get the clicked data point information from chart data
                    const clickedDataset = this.data.datasets[datasetIndex];
                    const clickedDate = currentChartData.data_points[index].date;
                    const clickedLabel = clickedDataset.label;
                    
                    
                    // Extract platform, role, client_type from the dataset label
                    let platform = null;
                    let clientType = null;
                    let role = null;
                    
                    // Find the matching series to get full details
                    const matchingSeries = currentChartData.series.find(s => s.label === clickedLabel);
                    
                    if (matchingSeries) {
                        if (matchingSeries.platform !== undefined) {
                            platform = matchingSeries.platform;
                        }
                        if (matchingSeries.client_type !== undefined && matchingSeries.client_type !== null) {
                            clientType = matchingSeries.client_type;
                        } else if (matchingSeries.client_type === null) {
                            clientType = -1; // Special value for NULL
                        }
                        // Extract role - check both role field and label parsing
                        if (matchingSeries.role) {
                            role = matchingSeries.role;
                        } else if (clickedLabel) {
                            // Fallback: try to extract role from label (e.g., "Host - Browser")
                            const labelLower = clickedLabel.toLowerCase();
                            if (labelLower.startsWith('host')) {
                                role = 'host';
                            } else if (labelLower.startsWith('audience')) {
                                role = 'audience';
                            }
                        }
                    }
                    
                    // Only set role filter if a single role was selected in the original chart
                    // If both roles were selected, don't set role filter (means "all roles")
                    const shouldSetRoleFilter = currentChartFilters && 
                        currentChartFilters.roles && 
                        currentChartFilters.roles.length === 1 &&
                        role === currentChartFilters.roles[0];
                    
                    
                    // Navigate to channels page with filters
                    const appId = document.getElementById('minutesAppId').value.trim();
                    if (appId) {
                        // Construct URL from current location
                        const baseUrl = window.location.origin + (window.location.pathname || '/');
                        const url = new URL(baseUrl);
                        
                        // Clear all filter params first (in case they exist)
                        url.searchParams.delete('filterDate');
                        url.searchParams.delete('filterPlatform');
                        url.searchParams.delete('filterClientType');
                        url.searchParams.delete('filterRole');
                        url.searchParams.delete('channel');
                        url.searchParams.delete('sessionId');
                        url.searchParams.delete('view');
                        url.searchParams.delete('page');
                        
                        // Set appId and date
                        url.searchParams.set('appId', appId);
                        url.searchParams.set('filterDate', clickedDate);
                        
                        // Only set filters that have actual values from the clicked data point
                        if (platform !== null && platform !== undefined) {
                            url.searchParams.set('filterPlatform', platform);
                        }
                        if (clientType !== null && clientType !== undefined) {
                            url.searchParams.set('filterClientType', clientType);
                        }
                        // Only set role filter if a single role was selected (not both)
                        if (shouldSetRoleFilter && role) {
                            url.searchParams.set('filterRole', role);
                        }
                        
                        
                        // Navigate to channels view - use full page reload to ensure URL is set
                        window.location.href = url.href;
                    }
                }
            },
            plugins: {
                title: {
                    display: true,
                    text: `Minutes Usage Over Time (${data.period === 'day' ? 'Daily' : 'Monthly'}) - ${data.series.length} Series${timezone === 'UTC' ? ' (UTC)' : ' (Local Time)'} - Click a data point to view channels`,
                    font: {
                        size: 16,
                        weight: 'bold'
                    }
                },
                legend: legendConfig,
                tooltip: {
                    callbacks: {
                        title: function(context) {
                            return `Date: ${context[0].label}`;
                        },
                        label: function(context) {
                            return `${context.dataset.label}: ${context.parsed.y.toFixed(2)} minutes`;
                        },
                        footer: function(context) {
                            return 'Click to view channels for this date';
                        }
                    }
                },
                zoom: {
                    zoom: {
                        drag: {
                            enabled: true,
                            modifierKey: null,
                            threshold: 0
                        },
                        wheel: {
                            enabled: true,
                            modifierKey: 'ctrl'
                        },
                        pinch: {
                            enabled: true
                        },
                        mode: 'x',
                        onZoomComplete: function({chart}) {
                            // Optional: You can add logic here after zoom completes
                        }
                    },
                    pan: {
                        enabled: true,
                        mode: 'x',
                        modifierKey: 'shift'
                    }
                }
            },
            scales: {
                y: {
                    beginAtZero: true,
                    stacked: false,
                    title: {
                        display: true,
                        text: 'Minutes'
                    },
                    ticks: {
                        callback: function(value) {
                            return value.toFixed(0);
                        }
                    }
                },
                x: {
                    offset: true, // Add padding so first point isn't on the edge
                    title: {
                        display: true,
                        text: data.period === 'day' ? 'Date' : 'Month'
                    }
                }
            }
        }
    });
}

async function displayMinutesSummary(data) {
    const summaryDiv = document.getElementById('minutes-summary-content');
    
    let summaryHTML = `<div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 15px;">`;
    
    // Get timezone preference (default to UTC)
    const timezone = document.getElementById('minutesTimezone').value || localStorage.getItem('minutesTimezone') || 'UTC';
    
    // Format date range based on timezone
    let dateRangeStr;
    if (timezone === 'UTC') {
        // For UTC, parse the ISO string and format as UTC
        const startDate = new Date(data.start_date);
        const endDate = new Date(data.end_date);
        dateRangeStr = `${startDate.toISOString().split('T')[0]} - ${endDate.toISOString().split('T')[0]} (UTC)`;
    } else {
        // For local time, use toLocaleDateString
        dateRangeStr = `${new Date(data.start_date).toLocaleDateString()} - ${new Date(data.end_date).toLocaleDateString()} (Local)`;
    }
    
    summaryHTML += `<div><strong>Total Minutes:</strong><br><span style="font-size: 1.5rem; color: #667eea;">${data.total_minutes.toFixed(2)}</span></div>`;
    summaryHTML += `<div><strong>Period:</strong><br>${data.period === 'day' ? 'Daily' : 'Monthly'}</div>`;
    summaryHTML += `<div><strong>Date Range:</strong><br>${dateRangeStr}</div>`;
    summaryHTML += `<div><strong>Series:</strong><br>${data.series.length} breakdown lines</div>`;
    
    // Add filter info
    if ((data.filters.platforms && data.filters.platforms.length > 0) || (data.filters.client_types && data.filters.client_types.length > 0) || (data.filters.role && data.filters.role.length > 0)) {
        summaryHTML += `<div style="grid-column: 1 / -1; margin-top: 10px; padding-top: 10px; border-top: 1px solid #ddd;"><strong>Applied Filters:</strong><br>`;
        if (data.filters.platforms && data.filters.platforms.length > 0) {
            // Use platform mapping from backend
            const platformMapping = await getPlatformMapping();
            const platformList = data.filters.platforms.map(id => platformMapping[id] || id).join(', ');
            summaryHTML += `Platforms: ${esc(platformList)}<br>`;
        }
        if (data.filters.client_types && data.filters.client_types.length > 0) {
            const clientTypeNames = CLIENT_TYPE_NAMES;
            const clientTypeList = data.filters.client_types.map(id => clientTypeNames[id] || id).join(', ');
            summaryHTML += `Client Types: ${esc(clientTypeList)}<br>`;
        }
        if (data.filters.role && data.filters.role.length > 0) {
            const roleList = data.filters.role.map(r => r.charAt(0).toUpperCase() + r.slice(1)).join(', ');
            summaryHTML += `Roles: ${esc(roleList)}<br>`;
        }
        summaryHTML += `</div>`;
    }
    
    // Add series breakdown with scrollable container if many series
    if (data.series && data.series.length > 0) {
        const maxHeight = data.series.length > 10 ? '300px' : '200px';
        summaryHTML += `<div style="grid-column: 1 / -1; margin-top: 10px; padding-top: 10px; border-top: 1px solid #ddd;"><strong>Breakdown by Series (${data.series.length}):</strong><br><div style="margin-top: 8px; max-height: ${maxHeight}; overflow-y: auto; overflow-x: hidden;">`;
        data.series.forEach(series => {
            summaryHTML += `<div style="margin-bottom: 5px; padding: 5px; background: #f8f9fa; border-radius: 4px; border-left: 3px solid ${series.color};">`;
            summaryHTML += `<strong>${esc(series.label)}</strong>: ${series.total_minutes.toFixed(2)} minutes`;
            summaryHTML += `</div>`;
        });
        summaryHTML += `</div></div>`;
    }
    
    summaryHTML += `</div>`;
    
    summaryDiv.innerHTML = summaryHTML;
}

// Auto-load platforms and client types when app ID changes in minutes form
document.getElementById('minutesAppId').addEventListener('input', function(e) {
    const appId = e.target.value.trim();
    if (appId) {
        // Load platforms and client types when app ID is entered
        loadPlatformsForMinutes(appId);
        loadClientTypesForMinutes(appId);
    } else {
        // Clear platforms and client types if no app ID
        const platformsContainer = document.getElementById('minutesPlatformsContainer');
        const clientTypesContainer = document.getElementById('minutesClientTypesContainer');
        platformsContainer.innerHTML = '<small style="color: #666; font-size: 0.75rem;">Enter App ID to load available platforms</small>';
        clientTypesContainer.innerHTML = '<small style="color: #666; font-size: 0.75rem;">Select platforms first to see available client types</small>';
    }
});

// Initialize page from URL parameters when page loads
document.addEventListener('DOMContentLoaded', function() {
    initializeFromURL();
    
    // Initialize jump-to-top button
    initializeJumpToTop();
    
    // Initialize tooltips
    initializeTooltips();
    
    // Add event delegation for analytics buttons
    document.addEventListener('click', function(event) {

        if (event.target.classList.contains('analytics-btn')) {
            const action = event.target.getAttribute('data-action');
            const channel = event.target.getAttribute('data-channel');

            
            if (action === 'role' && channel) {

                showRoleAnalytics(channel);
            } else if (action === 'quality' && channel) {

                showQualityMetrics(channel);
            } else if (action === 'multi-user' && channel) {

                showMultiUserAnalytics(channel);
            }
        }
    });
});
