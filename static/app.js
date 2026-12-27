(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const STATUS = {
    normal: { label: 'Normal', rank: 0, icon: '≈', color: '#22d47b' },
    warning: { label: 'Be Careful', rank: 1, icon: '≈', color: '#ffbf18' },
    danger: { label: 'High Risk', rank: 2, icon: '≈', color: '#ff742b' },
    extreme: { label: 'Very High Risk', rank: 3, icon: '≈', color: '#ff3d4d' },
    'no-data': { label: 'No Data', rank: -1, icon: '·', color: '#72879c' }
  };
  const loadFollowed = () => {
    try { return new Set(JSON.parse(localStorage.getItem('floodwatch.followed') || '[]').map(String)); }
    catch { return new Set(); }
  };

  const state = {
    dashboard: null,
    selectedId: '2',
    selectedDetail: null,
    district: 'all',
    status: 'all',
    search: '',
    stationSearch: '',
    refreshSeconds: 180,
    loading: false,
    mapZoom: 1,
    followed: loadFollowed()
  };

  const svgIcon = name => `<svg class="fw-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="/static/icons.svg#${name}"></use></svg>`;

  const safeNumber = (value, fallback = 0) => Number.isFinite(Number(value)) ? Number(value) : fallback;
  const finiteOrNull = value => value == null || value === "" || !Number.isFinite(Number(value)) ? null : Number(value);
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const cleanStatus = status => STATUS[status] ? status : 'no-data';
  const statusInfo = status => STATUS[cleanStatus(status)];
  const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' })[char]);

  function formatDate(value) {
    if (!value) return 'Unknown';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }).format(date);
  }

  function formatTime(value) {
    if (!value) return '--';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }).format(date);
  }

  function ageMinutes(value) {
    if (!value) return null;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return null;
    return Math.max(0, Math.round((Date.now() - date.getTime()) / 60000));
  }

  let selectionVersion = 0;
  let weatherVersion = 0;

  function currentObservation(station) {
    if (!station || station.stale || station.fallback || !station.observed_at) return false;
    const elapsed = (Date.now() - Date.parse(station.observed_at)) / 1000;
    const maxAge = state.dashboard?.data_quality?.max_observation_age_seconds ?? 10800;
    return Number.isFinite(elapsed) && elapsed >= -300 && elapsed <= maxAge;
  }

  function currentStatus(station) {
    return currentObservation(station) && !state.dashboard?.fallback ? cleanStatus(station.status) : 'no-data';
  }

  function formatAge(value) {
    const minutes = ageMinutes(value);
    if (minutes == null) return 'Unknown age';
    if (minutes < 2) return 'Just now';
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.floor(minutes / 60);
    return hours < 24 ? `${hours} hr ago` : `${Math.floor(hours / 24)} days ago`;
  }

  function levelDecimals(unit) { return unit === 'm' ? 3 : 2; }

  function formatLevel(station) {
    if (station.gauge_value != null) return `${Number(station.gauge_value).toFixed(2)} ${station.gauge_unit || ''}`.trim();
    if (station.reduced_level_m != null) return `${Number(station.reduced_level_m).toFixed(3)} m`;
    return '—';
  }

  function showToast(title, message) {
    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.innerHTML = `<b>${escapeHtml(title)}</b><span>${escapeHtml(message)}</span>`;
    $('toastRegion').appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
  }

  async function fetchJson(url) {
    const preview = window.FLOODWATCH_PREVIEW_DATA;
    if (preview) {
      if (url.startsWith('/api/dashboard')) return structuredClone(preview.dashboard);
      if (url.startsWith('/api/weather')) return structuredClone(preview.weather);
      if (url.startsWith('/api/releases')) return structuredClone(preview.releases);
      const stationMatch = url.match(/^\/api\/stations\/([^?]+)/);
      if (stationMatch && preview.details[decodeURIComponent(stationMatch[1])]) return structuredClone(preview.details[decodeURIComponent(stationMatch[1])]);
      const forecastMatch = url.match(/^\/api\/forecast\/([^?]+)/);
      if (forecastMatch && preview.forecasts[decodeURIComponent(forecastMatch[1])]) return structuredClone(preview.forecasts[decodeURIComponent(forecastMatch[1])]);
    }
    const response = await fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `${response.status} ${response.statusText}`);
    return data;
  }

  function filteredStations() {
    if (!state.dashboard) return [];
    const term = state.search.trim().toLowerCase();
    return state.dashboard.stations.filter(station => {
      const status = currentStatus(station);
      if (state.district !== 'all' && station.district !== state.district) return false;
      if (state.status !== 'all' && status !== state.status) return false;
      if (term && !`${station.name} ${station.river} ${station.district}`.toLowerCase().includes(term)) return false;
      return true;
    });
  }

  function renderMetrics() {
    const stations = state.dashboard?.stations || [];
    const counts = stations.reduce((acc, station) => {
      const status = currentStatus(station);
      acc[status] = (acc[status] || 0) + 1;
      return acc;
    }, {});
    const verified = stations.length - (counts['no-data'] || 0);
    const share = count => verified ? `${Math.round((count / verified) * 100)}% of verified stations` : 'No verified current readings';
    const severe = (counts.danger || 0) + (counts.extreme || 0);
    const cards = [
      { cls: '', icon: 'gauge', label: 'Total Stations', value: stations.length, note: 'Across the monitored network' },
      { cls: 'normal', icon: 'check', label: 'Normal', value: verified ? counts.normal || 0 : '—', note: share(counts.normal || 0) },
      { cls: 'warning', icon: 'warning', label: 'Be Careful', value: verified ? counts.warning || 0 : '—', note: share(counts.warning || 0) },
      { cls: 'danger', icon: 'warning', label: 'High / Very High Risk', value: verified ? severe : '—', note: severe ? 'Follow official advice' : verified ? 'None among verified stations' : 'No verified current readings' }
    ];
    $('metricGrid').innerHTML = cards.map(card => `<article class="metric-card ${card.cls}"><div class="metric-icon">${svgIcon(card.icon)}</div><div><span>${card.label}</span><strong>${card.value}</strong><small>${card.note}</small></div></article>`).join('');
  }

  function populateDistricts() {
    const districts = [...new Set((state.dashboard?.stations || []).map(item => item.district).filter(Boolean))].sort();
    $('districtFilter').innerHTML = `<option value="all">All districts</option>${districts.map(district => `<option value="${escapeHtml(district)}">${escapeHtml(district)}</option>`).join('')}`;
  }

  function markerPosition(station) {
    const lat = safeNumber(station.latitude, 34.0);
    const lon = safeNumber(station.longitude, 74.9);
    return {
      x: clamp(12 + ((lon - 74.45) / (75.45 - 74.45)) * 76, 8, 91),
      y: clamp(12 + ((34.55 - lat) / (34.55 - 33.55)) * 76, 8, 89)
    };
  }

  function renderMap() {
    const stations = filteredStations();
    $('stationMarkerLayer').innerHTML = stations.map(station => {
      const { x, y } = markerPosition(station);
      const status = currentStatus(station);
      const selected = String(station.id) === String(state.selectedId) ? 'selected' : '';
      const stale = (!currentObservation(station) || state.dashboard?.fallback) ? 'stale' : '';
      return `<button class="station-marker ${status} ${selected} ${stale}" data-station-id="${escapeHtml(station.id)}" data-status="${status}" style="left:${x}%;top:${y}%;--marker-color:${statusInfo(status).color}" aria-label="${escapeHtml(station.name)}, ${statusInfo(status).label}"><span class="marker-core"></span><span class="marker-label"><b>${escapeHtml(station.name)}</b><small>${statusInfo(status).label} · ${formatLevel(station)}</small></span></button>`;
    }).join('');
    $$('[data-station-id]').forEach(button => button.addEventListener('click', () => selectStation(button.dataset.stationId)));
  }

  function renderStationTable() {
    const term = state.stationSearch.trim().toLowerCase();
    const stations = [...(state.dashboard?.stations || [])]
      .filter(station => !term || `${station.name} ${station.district} ${station.river}`.toLowerCase().includes(term))
      .sort((a, b) => statusInfo(currentStatus(b)).rank - statusInfo(currentStatus(a)).rank || a.name.localeCompare(b.name));
    $('stationTableBody').innerHTML = stations.map(station => {
      const status = currentStatus(station);
      const stale = !currentObservation(station) || state.dashboard?.fallback;
      return `<tr data-table-station="${escapeHtml(station.id)}" class="${String(station.id) === String(state.selectedId) ? 'selected' : ''}"><td><b>${escapeHtml(station.name)}</b></td><td>${escapeHtml(station.district || '—')}</td><td>${escapeHtml(station.river || '—')}</td><td>${formatLevel(station)}</td><td><span class="status-pill ${status}">${statusInfo(status).label}</span></td><td class="${stale ? 'stale-text' : ''}">${formatTime(station.observed_at)}${stale ? ' · stale' : ''}</td></tr>`;
    }).join('') || '<tr><td colspan="6" class="empty-message">No stations match the selected filters.</td></tr>';
    $$('[data-table-station]').forEach(row => row.addEventListener('click', () => selectStation(row.dataset.tableStation)));
  }

  function renderAlerts() {
    const stations = state.dashboard?.stations || [];
    const alerts = stations.filter(station => statusInfo(currentStatus(station)).rank >= 1)
      .sort((a, b) => statusInfo(currentStatus(b)).rank - statusInfo(currentStatus(a)).rank)
      .slice(0, 5);
    const complete = stations.length > 0 && stations.every(station => currentStatus(station) !== 'no-data');
    $('alertList').innerHTML = alerts.length ? alerts.map(station => {
      const status = currentStatus(station);
      return `<article class="alert-item ${status}" data-alert-station="${escapeHtml(station.id)}"><i style="--alert-color:${statusInfo(status).color}"></i><div><b>${escapeHtml(station.name)}</b><small>${statusInfo(status).label} | ${escapeHtml(station.official_status || 'Threshold event')}</small></div><time>${escapeHtml(formatAge(station.observed_at))}</time></article>`;
    }).join('') : complete
      ? '<div class="all-clear">All monitored stations with current readings are below warning thresholds.</div>'
      : '<div class="empty-message">Some or all station readings are unavailable or stale. An all-clear cannot be verified.</div>';
    $$('[data-alert-station]').forEach(item => item.addEventListener('click', () => selectStation(item.dataset.alertStation)));
    $('navAlertCount').textContent = alerts.length;
    $('navAlertCount').classList.toggle('hidden', alerts.length === 0);
  }

  function renderSourceState() {
    const data = state.dashboard;
    const stations = data.stations || [];
    const currentCount = data.fallback ? 0 : stations.filter(station =>
      currentObservation(station) && (finiteOrNull(station.gauge_value) != null || finiteOrNull(station.reduced_level_m) != null)
    ).length;
    const unknown = stations.filter(station => currentStatus(station) === 'no-data').length;
    const feedState = !currentCount ? 'offline' : currentCount < stations.length ? 'partial' : 'live';
    $('riverFeedBadge').dataset.state = feedState;
    $('sidebarRiverFeed').dataset.state = feedState;
    $('riverFeedLabel').textContent = feedState === 'live' ? 'Live' : feedState === 'partial' ? 'Partial feed' : data.source_updated_at ? 'Historical' : 'Unavailable';
    $('sidebarUpdated').textContent = formatDate(data.source_updated_at);
    $('sidebarSource').textContent = data.source_name || 'J&K Flood Early Warning System';
    $('systemStatusText').textContent = currentCount
      ? currentCount + ' of ' + stations.length + ' stations reporting current readings'
      : 'Current river readings unavailable';
    $('headerFreshness').textContent = data.source_updated_at
      ? (currentCount ? 'Latest observation: ' : 'Last recorded: ') + formatAge(data.source_updated_at)
      : 'No observation timestamp';
    $('sourceBanner').classList.toggle('hidden', currentCount > 0 && unknown === 0);
    $('sourceBanner').textContent = !currentCount
      ? (data.source_updated_at ? 'Live river readings are unavailable. Showing historical observations.' : 'No verified river readings are available.')
      : unknown + ' stations have stale, missing, or unverified readings.';
  }

  function statusAdvisory(status) {
    if (status === 'extreme') return 'The station is at or above its highest flood level. Follow evacuation and emergency instructions immediately.';
    if (status === 'danger') return 'The river is above danger level. Avoid low-lying areas and follow local authority instructions.';
    if (status === 'warning') return 'The river has crossed its warning level. Stay alert, avoid the riverbank and monitor official updates.';
    if (status === 'no-data') return 'No verified current reading is available. Use the official source and local authority updates.';
    return 'The river is below its warning level. Continue monitoring during heavy rainfall.';
  }

  function thresholdScale(detail) {
    const current = finiteOrNull(detail.current_value);
    const warning = finiteOrNull(detail.warning);
    const danger = finiteOrNull(detail.danger);
    const hfl = finiteOrNull(detail.hfl);
    const unit = detail.current_unit || detail.threshold_unit || '';
    const compatible = detail.thresholds_verified !== false && current != null && warning != null && danger != null && hfl != null && warning < danger && danger < hfl && (detail.threshold_unit || unit) === unit;
    let min;
    let max;
    if (compatible) {
      if (unit === 'm' && finiteOrNull(detail.gauge_zero_m) != null && detail.gauge_zero_m < Math.min(current, warning)) min = Number(detail.gauge_zero_m);
      else if (unit === 'ft') min = 0;
      else min = Math.min(current, warning) - Math.max(0.5, (hfl - warning) * 0.55);
      min = Math.min(min, current, warning);
      max = Math.max(hfl, current) + Math.max(unit === 'm' ? 0.08 : 0.5, (hfl - min) * 0.06);
    } else {
      const values = [current, ...(detail.history || []).map(item => finiteOrNull(item.value))].filter(value => value != null);
      min = Math.min(...values, 0);
      max = Math.max(...values, min + 1);
      const pad = Math.max((max - min) * 0.35, unit === 'm' ? 0.25 : 1);
      min -= pad;
      max += pad;
    }
    if (!(max > min)) max = min + 1;
    return { current, warning, danger, hfl, unit, compatible, min, max };
  }

  function renderRiverbed(detail) {
    const scale = thresholdScale(detail);
    const top = 34, bottom = 284, height = bottom - top;
    const y = value => top + ((scale.max - value) / (scale.max - scale.min)) * height;
    const currentY = clamp(y(scale.current ?? scale.min), top, bottom);
    const waveAmp = 4;
    $('waterBody').setAttribute('d', `M170 ${currentY} Q215 ${currentY - waveAmp} 260 ${currentY} T350 ${currentY} T440 ${currentY} T530 ${currentY} L530 300 L170 300 Z`);
    $('waveFront').setAttribute('d', `M170 ${currentY} Q193 ${currentY - 6} 216 ${currentY} T262 ${currentY} T308 ${currentY} T354 ${currentY} T400 ${currentY} T446 ${currentY} T492 ${currentY} T530 ${currentY}`);
    $('waveBack').setAttribute('d', `M170 ${currentY + 5} Q193 ${currentY} 216 ${currentY + 5} T262 ${currentY + 5} T308 ${currentY + 5} T354 ${currentY + 5} T400 ${currentY + 5} T446 ${currentY + 5} T492 ${currentY + 5} T530 ${currentY + 5}`);

    const groups = [
      { groupId: 'hflLine', labelId: 'hflLabel', value: scale.hfl },
      { groupId: 'dangerLine', labelId: 'dangerLabel', value: scale.danger },
      { groupId: 'warningLine', labelId: 'warningLabel', value: scale.warning }
    ];
    const visibleThresholds = groups
      .filter(item => scale.compatible && item.value != null)
      .map(item => ({ ...item, lineY: clamp(y(item.value), top, bottom) }))
      .sort((a, b) => a.lineY - b.lineY);
    const labelTop = 48, labelBottom = 232, minimumGap = 54;
    visibleThresholds.forEach((item, index) => {
      item.labelY = index === 0 ? Math.max(labelTop, item.lineY) : Math.max(item.lineY, visibleThresholds[index - 1].labelY + minimumGap);
    });
    if (visibleThresholds.length && visibleThresholds.at(-1).labelY > labelBottom) {
      const shift = visibleThresholds.at(-1).labelY - labelBottom;
      visibleThresholds.forEach(item => { item.labelY -= shift; });
      for (let index = visibleThresholds.length - 2; index >= 0; index -= 1) {
        visibleThresholds[index].labelY = Math.min(visibleThresholds[index].labelY, visibleThresholds[index + 1].labelY - minimumGap);
      }
    }
    const visibleById = Object.fromEntries(visibleThresholds.map(item => [item.groupId, item]));
    groups.forEach(({ groupId, labelId, value }) => {
      const group = $(groupId);
      const item = visibleById[groupId];
      if (!item) {
        group.classList.add('hidden');
        return;
      }
      group.classList.remove('hidden');
      group.querySelector('line').setAttribute('y1', item.lineY);
      group.querySelector('line').setAttribute('y2', item.lineY);
      group.querySelector('.threshold-leader').setAttribute('d', `M138 ${item.labelY} L150 ${item.lineY}`);
      group.querySelector('.threshold-label-bg').setAttribute('y', item.labelY - 27);
      const texts = group.querySelectorAll('text');
      texts[0].setAttribute('y', item.labelY - 7);
      texts[1].setAttribute('y', item.labelY + 15);
      $(labelId).textContent = `${value.toFixed(levelDecimals(scale.unit))} ${scale.unit}`;
    });

    const currentGroup = $('currentLevelTag');
    currentGroup.setAttribute('transform', `translate(530 ${currentY})`);
    currentGroup.querySelector('text').textContent = scale.current == null ? 'No data' : `${scale.current.toFixed(levelDecimals(scale.unit))} ${scale.unit}`;
    $('thresholdWarning').classList.toggle('hidden', scale.compatible);
  }

  function renderLineChart(container, points, options = {}) {
    if (!points || points.length < 2) {
      container.innerHTML = '<div class="chart-placeholder">Not enough data is available to draw this chart.</div>';
      return;
    }
    const width = 480, height = 170, left = 34, right = 18, top = 14, bottom = 27;
    const values = points.map(point => safeNumber(point.value));
    const thresholdValues = (options.thresholds || []).map(item => finiteOrNull(item.value)).filter(value => value != null);
    let min = Math.min(...values, ...thresholdValues), max = Math.max(...values, ...thresholdValues);
    if (max === min) { max += 1; min -= 1; }
    const pad = Math.max((max - min) * .16, options.unit === 'm' ? .03 : .2);
    min -= pad; max += pad;
    const x = index => left + index * ((width - left - right) / (points.length - 1));
    const y = value => top + ((max - value) / (max - min)) * (height - top - bottom);
    const path = values.map((value, index) => `${x(index)},${y(value)}`).join(' ');
    const area = `${left},${height - bottom} ${path} ${x(points.length - 1)},${height - bottom}`;
    const colour = options.colour || '#2385ff';
    container.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(options.label || 'Water level chart')}"><defs><linearGradient id="chartArea-${container.id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${colour}" stop-opacity=".28"/><stop offset="1" stop-color="${colour}" stop-opacity="0"/></linearGradient></defs><g class="chart-grid">${[0,.25,.5,.75,1].map(step => `<line x1="${left}" y1="${top + step * (height - top - bottom)}" x2="${width - right}" y2="${top + step * (height - top - bottom)}"/>`).join('')}</g>${(options.thresholds || []).filter(item => finiteOrNull(item.value) != null).map(item => `<g class="chart-threshold ${item.className || ''}"><line x1="${left}" x2="${width - right}" y1="${y(item.value)}" y2="${y(item.value)}"/><text x="${width - right}" y="${y(item.value) - 4}" text-anchor="end">${escapeHtml(item.label)}</text></g>`).join('')}<polygon points="${area}" fill="url(#chartArea-${container.id})"/><polyline class="trend-line" style="stroke:${colour}" points="${path}"/>${values.map((value, index) => `<circle class="trend-dot" style="fill:${colour}" cx="${x(index)}" cy="${y(value)}" r="3"><title>${formatTime(points[index].time || points[index].observed_at)}: ${value.toFixed(levelDecimals(options.unit))} ${options.unit || ''}</title></circle>`).join('')}${points.map((point, index) => index % Math.max(1, Math.ceil(points.length / 5)) === 0 ? `<text class="chart-label" x="${x(index)}" y="${height - 7}" text-anchor="middle">${formatTime(point.time || point.observed_at)}</text>` : '').join('')}</svg>`;
  }

  function renderTrendChart(detail) {
    const points = (detail.history || []).map(item => ({ time: item.observed_at, value: item.value }));
    const first = points[0]?.value;
    const last = points[points.length - 1]?.value;
    renderLineChart($('trendChart'), points, { unit: detail.current_unit, colour: last >= first ? '#ffbf18' : '#2385ff', label: 'Recent water level trend' });
  }

  function renderForecast(data, detail) {
    $('forecastSource').textContent = data.source || 'Unavailable';
    $('forecastSource').className = `source-pill ${data.official ? 'official' : 'derived'}`;
    $('forecastIssued').textContent = data.issued_at ? `Issued ${formatDate(data.issued_at)}` : 'No issue time available';
    $('forecastMessage').textContent = data.message || '';
    if (!data.available || data.stale || (data.source_type === 'trend' && !currentObservation(detail)) || !(data.points || []).length) {
      $('forecastChart').innerHTML = '<div class="chart-placeholder">No river outlook is available for this station.</div>';
      return;
    }
    const thresholds = data.thresholds_compatible === true && detail.thresholds_verified === true && data.unit === detail.threshold_unit ? [
      { label: 'Warning', value: detail.warning, className: 'warning' },
      { label: 'Danger', value: detail.danger, className: 'danger' },
      { label: 'HFL', value: detail.hfl, className: 'hfl' }
    ] : [];
    renderLineChart($('forecastChart'), data.points, { unit: data.unit || detail.current_unit, colour: data.official ? '#8b6dff' : '#34b6ff', thresholds, label: 'Short-term river outlook' });
  }

  function renderDetail(detail) {
    state.selectedDetail = detail;
    const unit = detail.current_unit || detail.threshold_unit || '';
    const current = finiteOrNull(detail.current_value);
    const verifiedReading = current != null && detail.live === true && currentObservation(detail);
    const status = verifiedReading ? cleanStatus(detail.status) : 'no-data';
    $('riverReadingLabel').textContent = verifiedReading ? 'Current Water Level' : current != null ? 'Last Recorded Water Level' : 'Water Level Unavailable';
    $('riverReadingLabel').parentElement.dataset.state = verifiedReading ? 'current' : current != null ? 'historical' : 'unavailable';
    $('stationName').textContent = `${detail.name} (${detail.river || 'River'})`;
    $('stationUpdated').textContent = detail.observed_at ? `Observed: ${formatDate(detail.observed_at)}${verifiedReading ? '' : ' | Historical'}` : 'Observation time unavailable';
    $('riskBadge').className = `risk-badge ${status}`;
    $('riskBadge').textContent = statusInfo(status).label;
    $('currentLevel').innerHTML = current == null ? '<span>—</span><small></small>' : `<span>${current.toFixed(levelDecimals(unit))}</span><small>${escapeHtml(unit)}</small>`;
    const trend = verifiedReading ? finiteOrNull(detail.trend_1h) : null;
    const directionIcon = trend == null ? 'minus' : trend > .005 ? 'up' : trend < -.005 ? 'fall' : 'minus';
    $('trendText').innerHTML = trend == null ? 'Recent movement unavailable' : `${svgIcon(directionIcon)} ${Math.abs(trend).toFixed(levelDecimals(unit))} ${escapeHtml(unit)} in the last hour`;
    $('trendText').style.color = trend == null ? 'var(--muted)' : trend > .005 ? 'var(--yellow)' : trend < -.005 ? 'var(--green)' : 'var(--muted)';
    $('gaugeContext').textContent = detail.gauge_zero_m != null ? `Gauge zero: ${Number(detail.gauge_zero_m).toFixed(3)} m RL` : 'Gauge datum not published';
    $('advisoryText').textContent = statusAdvisory(status);
    $('movementPill').innerHTML = trend == null ? 'Unknown' : `${svgIcon(directionIcon)} ${trend > .005 ? 'Rising' : trend < -.005 ? 'Falling' : 'Stable'}`;
    $('movementPill').style.color = trend == null ? 'var(--muted)' : trend > .005 ? 'var(--yellow)' : 'var(--green)';
    $('detailDistrict').textContent = detail.district || '—';
    $('detailLongitude').textContent = detail.longitude != null ? `${Number(detail.longitude).toFixed(4)}° E` : '—';
    $('detailRiver').textContent = detail.river || '—';
    $('detailLatitude').textContent = detail.latitude != null ? `${Number(detail.latitude).toFixed(4)}° N` : '—';
    $('detailGaugeZero').textContent = detail.gauge_zero_m != null ? `${Number(detail.gauge_zero_m).toFixed(3)} m RL` : '—';
    $('detailOfficialStatus').textContent = detail.official_status || statusInfo(status).label;
    $('officialSourceLink').href = detail.source_url || '#';
    $('historyList').innerHTML = (detail.history || []).slice().reverse().map((item, index, list) => {
      const previous = list[index + 1];
      const delta = previous ? Number(item.value) - Number(previous.value) : null;
      return `<div class="history-row"><span>${formatDate(item.observed_at)}</span><b>${Number(item.value).toFixed(levelDecimals(item.unit || unit))} ${escapeHtml(item.unit || unit)}</b><i class="${delta == null ? '' : delta > 0 ? 'up' : delta < 0 ? 'down' : ''}">${svgIcon(delta == null || delta === 0 ? 'minus' : delta > 0 ? 'up' : 'fall')}</i></div>`;
    }).join('') || '<div class="empty-message">No observation history is available.</div>';
    $('sourceInfo').innerHTML = `<p><b>Official status:</b> ${escapeHtml(detail.official_status || '—')}</p><p><b>Observation source:</b> ${detail.observation_source === 'river-watch' ? 'Official River Watch listing' : verifiedReading ? 'Live station detail page' : 'Historical observation'}</p><p><b>Observation unit:</b> ${escapeHtml(unit || '—')}</p><p><b>Thresholds:</b> ${detail.thresholds_verified === false ? 'Not verified for this station' : 'Station-specific and compatible with the displayed observation'}</p><p>Never compare values across stations unless their units and gauge datums are known to be compatible.</p>`;
    renderRiverbed(detail);
    renderTrendChart(detail);
    renderMap();
    renderStationTable();
    const isFollowed = state.followed.has(String(detail.id ?? state.selectedId));
    $('followStation').classList.toggle('active', isFollowed);
    $('followStation').setAttribute('aria-pressed', String(isFollowed));
  }

  async function loadForecast(id, detail, version) {
    try {
      const data = await fetchJson(`/api/forecast/${encodeURIComponent(id)}`);
      if (version === selectionVersion) renderForecast(data, detail);
    } catch (error) {
      if (version !== selectionVersion) return;
      $('forecastChart').innerHTML = '<div class="chart-placeholder">River outlook is temporarily unavailable.</div>';
      $('forecastMessage').textContent = error.message;
    }
  }

  async function selectStation(id) {
    const version = ++selectionVersion;
    state.selectedId = String(id);
    const station = state.dashboard?.stations.find(item => String(item.id) === state.selectedId);
    renderDetail({ ...station, name: station?.name || `Station ${id}`, status: 'no-data', stale: true });
    state.selectedDetail = null;
    renderWeather({ unavailable: true }, station?.name || 'Selected station');
    $('forecastSource').textContent = 'Loading';
    $('forecastIssued').textContent = '';
    $('forecastMessage').textContent = '';
    $('forecastChart').innerHTML = '<div class="loading-message">Loading river outlook...</div>';
    try {
      const detail = await fetchJson(`/api/stations/${encodeURIComponent(id)}`);
      if (version !== selectionVersion) return;
      renderDetail(detail);
      await Promise.allSettled([loadWeather(detail.latitude, detail.longitude, detail.name), loadForecast(id, detail, version)]);
    } catch (error) {
      if (version !== selectionVersion) return;
      $('forecastSource').textContent = 'Unavailable';
      $('forecastChart').innerHTML = '<div class="chart-placeholder">Station details are unavailable.</div>';
      showToast('Station unavailable', error.message);
    }
  }

  function weatherDescription(code) {
    if ([0].includes(code)) return 'Clear';
    if ([1,2].includes(code)) return 'Partly cloudy';
    if ([3].includes(code)) return 'Overcast';
    if ([45,48].includes(code)) return 'Fog';
    if ([51,53,55,56,57].includes(code)) return 'Drizzle';
    if ([61,63,65,66,67,80,81,82].includes(code)) return 'Rain';
    if ([71,73,75,77,85,86].includes(code)) return 'Snow';
    if ([95,96,99].includes(code)) return 'Thunderstorm';
    return 'Mixed weather';
  }

  function weatherSymbol(code) {
    if (code == null || !Number.isFinite(code)) return svgIcon('cloud');
    if (code === 0) return svgIcon('sun');
    if ([1, 2].includes(code)) return svgIcon('cloudsun');
    if ([3, 45, 48].includes(code)) return svgIcon('cloud');
    if ([95, 96, 99].includes(code)) return svgIcon('bolt');
    if ([71, 73, 75, 77, 85, 86].includes(code)) return svgIcon('snow');
    return svgIcon('rain');
  }

  function renderWeather(data, place) {
    const current = data.current || {};
    $('weatherTemp').textContent = current.temperature_c != null ? `${Math.round(current.temperature_c)}°C` : '—';
    $('weatherCondition').textContent = data.unavailable || current.weather_code == null ? 'Weather unavailable' : weatherDescription(Number(current.weather_code));
    $('weatherPlace').textContent = place || 'Selected station';
    $('weatherRain').textContent = current.precipitation_mm != null ? `${Number(current.precipitation_mm).toFixed(1)} mm` : '—';
    $('weatherHumidity').textContent = current.humidity != null ? `${Math.round(current.humidity)}%` : '—';
    $('weatherWind').textContent = current.wind_kmh != null ? `${Math.round(current.wind_kmh)} km/h` : '—';
    $('weatherPressure').textContent = current.pressure_hpa != null ? `${Math.round(current.pressure_hpa)} hPa` : '—';
    $('currentWeatherIcon').innerHTML = weatherSymbol(finiteOrNull(current.weather_code));
    $('weatherSourcePill').textContent = data.unavailable ? 'Weather unavailable' : data.stale ? 'Open-Meteo cached weather' : data.fallback ? 'Fixture weather' : 'Open-Meteo';
    $('weatherSourceSide').textContent = $('weatherSourcePill').textContent;
    $('hourlyForecast').innerHTML = (data.hourly || []).map((hour, index) => `<article class="hour-card ${index === 0 ? 'active' : ''}"><time>${formatTime(hour.time)}</time><div class="weather-symbol-static" aria-hidden="true">${weatherSymbol(finiteOrNull(hour.weather_code))}</div><strong>${hour.temperature_c != null ? Math.round(hour.temperature_c) : '—'}°</strong><small>${hour.precipitation_mm != null ? Number(hour.precipitation_mm).toFixed(1) : '0.0'} mm</small><em>${hour.precipitation_probability ?? 0}% chance</em></article>`).join('') || '<div class="empty-message">No hourly weather forecast is available.</div>';
  }

  async function loadWeather(lat = 34.0837, lon = 74.7973, place = 'Srinagar') {
    const selected = selectionVersion;
    const weather = ++weatherVersion;
    $('hourlyForecast').innerHTML = '<div class="loading-message">Loading hourly weather...</div>';
    try {
      const data = await fetchJson(`/api/weather?lat=${encodeURIComponent(lat ?? 34.0837)}&lon=${encodeURIComponent(lon ?? 74.7973)}`);
      if (selected === selectionVersion && weather === weatherVersion) renderWeather(data, place);
    } catch (error) {
      if (selected !== selectionVersion || weather !== weatherVersion) return;
      renderWeather({ unavailable: true }, place);
      showToast('Weather unavailable', error.message);
    }
  }

  function renderReleases(data) {
    $('releaseSourcePill').textContent = data.configured ? (data.live ? 'Verified live feed' : 'Feed unavailable') : 'Not configured';
    if (!data.configured) {
      $('releaseContent').innerHTML = '<div class="release-summary"><strong>No verified release feed configured</strong><small>The app intentionally does not display estimated dam releases. Configure RESERVOIR_FEED_URL only with an authoritative JSON source.</small></div>';
      return;
    }
    if (!(data.items || []).length) {
      $('releaseContent').innerHTML = `<div class="release-summary"><strong>Release data unavailable</strong><small>${escapeHtml(data.error || 'The configured source returned no current records.')}</small></div>`;
      return;
    }
    $('releaseContent').innerHTML = data.items.slice(0, 4).map(item => `<a class="release-row" href="${escapeHtml(item.source_url || '#')}" target="_blank" rel="noopener"><span class="release-icon">${svgIcon('dam')}</span><div><b>${escapeHtml(item.name)}</b><small>${formatDate(item.observed_at)}</small></div><strong>${escapeHtml(item.release)} ${escapeHtml(item.unit)}</strong></a>`).join('');
  }

  async function loadReleases() {
    try { renderReleases(await fetchJson('/api/releases')); }
    catch (error) { renderReleases({ configured: true, live: false, items: [], error: error.message }); }
  }

  async function loadDashboard(force = false) {
    if (state.loading) return;
    state.loading = true;
    $('refreshGlyph').style.animation = 'spin .8s linear infinite';
    try {
      state.dashboard = await fetchJson(`/api/dashboard${force ? '?refresh=1' : ''}`);
      renderMetrics();
      populateDistricts();
      renderMap();
      renderStationTable();
      renderAlerts();
      renderSourceState();
      const preferred = state.dashboard.stations.find(station => String(station.id) === state.selectedId) || state.dashboard.stations.find(station => statusInfo(station.status).rank >= 1) || state.dashboard.stations[0];
      if (preferred) await selectStation(preferred.id);
    } catch (error) {
      if (state.dashboard) {
        state.dashboard = { ...state.dashboard, live: false, fallback: true };
        renderMetrics();
        renderMap();
        renderStationTable();
        renderAlerts();
        renderSourceState();
      }
      showToast('Dashboard unavailable', error.message);
    } finally {
      state.refreshSeconds = 180;
      state.loading = false;
      $('refreshGlyph').style.animation = '';
    }
  }

  function applyMapZoom() {
    const scale = `scale(${state.mapZoom})`;
    const art = document.querySelector('#map .map-art');
    if (art) art.style.transform = scale;
    $('stationMarkerLayer').style.transform = scale;
  }

  function toggleFollowStation() {
    const id = String(state.selectedDetail?.id ?? state.selectedId ?? '');
    if (!id) return;
    const name = state.selectedDetail?.name || 'The station';
    if (state.followed.has(id)) {
      state.followed.delete(id);
      showToast('Station unfollowed', `${name} was removed from your watchlist.`);
    } else {
      state.followed.add(id);
      showToast('Station followed', `${name} was added to your watchlist.`);
    }
    try { localStorage.setItem('floodwatch.followed', JSON.stringify([...state.followed])); } catch {}
    const isFollowed = state.followed.has(id);
    $('followStation').classList.toggle('active', isFollowed);
    $('followStation').setAttribute('aria-pressed', String(isFollowed));
  }

  function bindEvents() {
    $('filterToggle').addEventListener('click', () => $('filterDrawer').classList.toggle('hidden'));
    $('districtFilter').addEventListener('change', event => { state.district = event.target.value; renderMap(); });
    $('statusFilter').addEventListener('change', event => { state.status = event.target.value; renderMap(); });
    $('mapSearch').addEventListener('input', event => { state.search = event.target.value; renderMap(); });
    $('resetFilters').addEventListener('click', () => { state.district = 'all'; state.status = 'all'; state.search = ''; $('districtFilter').value = 'all'; $('statusFilter').value = 'all'; $('mapSearch').value = ''; renderMap(); });
    $('stationSearch').addEventListener('input', event => { state.stationSearch = event.target.value; renderStationTable(); });
    $('refreshButton').addEventListener('click', () => loadDashboard(true));
    $('refreshWeather').addEventListener('click', () => { const detail = state.selectedDetail; if (detail) loadWeather(detail.latitude, detail.longitude, detail.name); });
    $('viewAllAlerts').addEventListener('click', () => { state.status = 'warning'; $('statusFilter').value = 'warning'; renderMap(); $('mapCard').scrollIntoView({ behavior: 'smooth' }); });
    $('followStation').addEventListener('click', toggleFollowStation);
    $('mapZoomIn').addEventListener('click', () => { state.mapZoom = clamp(Number((state.mapZoom + 0.2).toFixed(2)), 1, 2.2); applyMapZoom(); });
    $('mapZoomOut').addEventListener('click', () => { state.mapZoom = clamp(Number((state.mapZoom - 0.2).toFixed(2)), 1, 2.2); applyMapZoom(); });
    $('mapZoomReset').addEventListener('click', () => { state.mapZoom = 1; applyMapZoom(); });
    $('themeButton').addEventListener('click', () => { const root = document.documentElement; root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light'; });
    $('menuButton').addEventListener('click', () => { $('sidebar').classList.add('open'); $('mobileOverlay').classList.add('open'); });
    $('mobileOverlay').addEventListener('click', () => { $('sidebar').classList.remove('open'); $('mobileOverlay').classList.remove('open'); });
    $$('[data-scroll]').forEach(button => button.addEventListener('click', () => { const target = $(button.dataset.scroll); if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' }); $('sidebar').classList.remove('open'); $('mobileOverlay').classList.remove('open'); }));
    $$('.detail-tabs button').forEach(button => button.addEventListener('click', () => { $$('.detail-tabs button').forEach(item => item.classList.remove('active')); $$('.tab-panel').forEach(panel => panel.classList.remove('active')); button.classList.add('active'); document.querySelector(`[data-panel="${button.dataset.tab}"]`)?.classList.add('active'); }));
  }

  function startClock() {
    const tick = () => {
      $('headerTime').textContent = new Intl.DateTimeFormat('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }).format(new Date());
      state.refreshSeconds = Math.max(0, state.refreshSeconds - 1);
      $('refreshCountdown').textContent = `${String(Math.floor(state.refreshSeconds / 60)).padStart(2, '0')}:${String(state.refreshSeconds % 60).padStart(2, '0')}`;
      if (state.refreshSeconds === 0) loadDashboard();
    };
    tick();
    setInterval(tick, 1000);
  }

  window.FloodWatch = {
    setRiverLevel(level, oneHourChange) {
      const base = state.selectedDetail || { id: state.selectedId, name: 'Demo Station', current_unit: 'ft', threshold_unit: 'ft', live: true, observed_at: new Date().toISOString() };
      const value = finiteOrNull(level);
      const updated = {
        ...base,
        current_value: value ?? base.current_value,
        trend_1h: oneHourChange !== undefined ? finiteOrNull(oneHourChange) : base.trend_1h,
        live: true,
        stale: false,
        fallback: false,
        observed_at: new Date().toISOString()
      };
      renderDetail(updated);
    }
  };

  bindEvents();
  startClock();
  Promise.allSettled([loadDashboard(), loadReleases()]);
})();
