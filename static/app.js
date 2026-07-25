(() => {
  'use strict';

  const STATUS_ORDER = { extreme: 5, danger: 4, warning: 3, normal: 2, 'no-data': 1 };
  const STATUS_LABEL = { normal: 'Normal', warning: 'Be Careful', danger: 'High Risk', extreme: 'Very High Risk', 'no-data': 'No Data' };
  const STATUS_COLOR = { normal: '#2dd27b', warning: '#f5ba22', danger: '#ff7a22', extreme: '#ff3f50', 'no-data': '#8495a8' };
  const REFRESH_INTERVAL = 180;

  const state = {
    dashboard: null,
    detail: null,
    selectedId: null,
    district: 'all',
    status: 'all',
    mapSearch: '',
    stationSearch: '',
    refreshRemaining: REFRESH_INTERVAL,
    loading: false,
    riverY: 308,
    filtersOpen: false,
  };

  const $ = id => document.getElementById(id);
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const isNumber = value => Number.isFinite(Number(value));
  const escapeHtml = value => String(value ?? '').replace(/[&<>'"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));

  function formatNumber(value, digits = 2) {
    if (!isNumber(value)) return '—';
    return Number(value).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function valueDigits(value, unit) {
    if (!isNumber(value)) return 2;
    if (unit === 'm' && Math.abs(Number(value)) > 100) return 3;
    return 2;
  }

  function formatDateTime(value, includeDate = true) {
    if (!value) return 'Time unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('en-IN', {
      day: includeDate ? '2-digit' : undefined,
      month: includeDate ? 'short' : undefined,
      year: includeDate ? 'numeric' : undefined,
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
      timeZone: 'Asia/Kolkata',
    }).format(date).replace(',', '');
  }

  function timeOnly(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '—';
    return new Intl.DateTimeFormat('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' }).format(date);
  }

  function relativeTime(value) {
    if (!value) return 'unknown age';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return 'unknown age';
    const minutes = Math.max(0, Math.round((Date.now() - date.getTime()) / 60000));
    if (minutes < 2) return 'just now';
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} hr ago`;
    return `${Math.floor(hours / 24)} days ago`;
  }

  function statusLabel(status) {
    return STATUS_LABEL[status] || 'No Data';
  }

  function stationValue(station) {
    const value = station.gauge_value ?? station.current_value ?? station.reduced_level_m;
    const unit = station.gauge_unit || station.current_unit || (station.reduced_level_m != null ? 'm RL' : '');
    return { value, unit, text: isNumber(value) ? `${formatNumber(value, valueDigits(value, unit))} ${unit}` : 'No reading' };
  }

  async function fetchJson(url) {
    const response = await fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-store' });
    if (!response.ok) throw new Error(`Request failed with status ${response.status}`);
    return response.json();
  }

  function toast(title, message) {
    const node = document.createElement('div');
    node.className = 'toast';
    node.innerHTML = `<b>${escapeHtml(title)}</b><span>${escapeHtml(message)}</span>`;
    $('toastRegion').appendChild(node);
    setTimeout(() => node.remove(), 4800);
  }

  function setBusy(busy) {
    state.loading = busy;
    $('refreshGlyph').style.animation = busy ? 'spin .8s linear infinite' : '';
    $('refreshButton').disabled = busy;
  }

  function countsByStatus(stations) {
    return stations.reduce((counts, station) => {
      const key = station.status || 'no-data';
      counts[key] = (counts[key] || 0) + 1;
      return counts;
    }, { normal: 0, warning: 0, danger: 0, extreme: 0, 'no-data': 0 });
  }

  function renderMetrics() {
    const stations = state.dashboard?.stations || [];
    const counts = countsByStatus(stations);
    const total = stations.length || 1;
    const high = counts.danger + counts.extreme;
    const metric = (kind, icon, label, value, note) => `
      <article class="metric-card ${kind}">
        <div class="metric-icon ${kind}">${icon}</div>
        <div class="metric-copy"><span>${label}</span><strong>${value}</strong><small>${note}</small></div>
      </article>`;
    $('metricGrid').innerHTML = [
      metric('', '⌁', 'Total Stations', stations.length, 'Across J&K live network'),
      metric('normal', '≋', 'Normal', counts.normal, `${Math.round((counts.normal / total) * 100)}% of stations`),
      metric('warning', '≋', 'Be Careful', counts.warning, `${Math.round((counts.warning / total) * 100)}% of stations`),
      metric('danger', '≋', 'High Risk', high, `${Math.round((high / total) * 100)}% of stations`),
    ].join('');

    $('normalCount').textContent = `${counts.normal} Station${counts.normal === 1 ? '' : 's'}`;
    $('warningCount').textContent = `${counts.warning} Station${counts.warning === 1 ? '' : 's'}`;
    $('dangerCount').textContent = `${counts.danger} Station${counts.danger === 1 ? '' : 's'}`;
    $('extremeCount').textContent = `${counts.extreme} Station${counts.extreme === 1 ? '' : 's'}`;

    const activeAlerts = counts.warning + counts.danger + counts.extreme;
    $('headerAlertCount').textContent = activeAlerts;
    $('navAlertCount').textContent = activeAlerts;
    $('navAlertCount').classList.toggle('hidden', activeAlerts === 0);
  }

  function renderSourceStatus() {
    const dashboard = state.dashboard;
    const banner = $('sourceBanner');
    const system = $('systemStatusText');
    const systemRow = system.closest('.system-ok');
    systemRow.className = 'system-ok';
    banner.classList.add('hidden');

    if (dashboard.fallback) {
      banner.classList.remove('hidden');
      banner.textContent = `Live upstream source is unavailable. Showing a bundled last-known snapshot captured ${formatDateTime(dashboard.snapshot_captured_at)}. Do not treat this snapshot as current.`;
      system.textContent = 'Fallback snapshot active';
      systemRow.classList.add('error');
    } else if (!dashboard.live) {
      banner.classList.remove('hidden');
      banner.textContent = 'Fixture mode is active for testing. Use DATA_MODE=live in Docker for current upstream readings.';
      system.textContent = 'Fixture mode active';
      systemRow.classList.add('warning');
    } else {
      system.textContent = 'All live feeds operational';
      if ((dashboard.source_warnings || []).length) {
        banner.classList.remove('hidden');
        banner.textContent = dashboard.source_warnings.join(' · ');
        system.textContent = 'Optional feed degraded';
        systemRow.classList.add('warning');
      }
    }

    $('sidebarUpdated').textContent = formatDateTime(dashboard.source_updated_at || dashboard.retrieved_at);
    $('sidebarSource').textContent = dashboard.source_name || 'J&K Flood Early Warning System';
  }

  function filterStations(stations, includeStationSearch = false) {
    const mapQuery = state.mapSearch.trim().toLowerCase();
    const stationQuery = includeStationSearch ? state.stationSearch.trim().toLowerCase() : mapQuery;
    return stations.filter(station => {
      if (state.district !== 'all' && station.district !== state.district) return false;
      if (state.status !== 'all' && station.status !== state.status) return false;
      if (stationQuery) {
        const haystack = `${station.name} ${station.river} ${station.district}`.toLowerCase();
        if (!haystack.includes(stationQuery)) return false;
      }
      return true;
    });
  }

  function renderDistrictOptions() {
    const select = $('districtFilter');
    const current = state.district;
    const districts = [...new Set((state.dashboard?.stations || []).map(station => station.district).filter(Boolean))].sort();
    select.innerHTML = '<option value="all">All districts</option>' + districts.map(district => `<option value="${escapeHtml(district)}">${escapeHtml(district)}</option>`).join('');
    select.value = districts.includes(current) ? current : 'all';
  }

  function mapPosition(station, bounds) {
    const lonRange = Math.max(.001, bounds.maxLon - bounds.minLon);
    const latRange = Math.max(.001, bounds.maxLat - bounds.minLat);
    const x = 8 + ((Number(station.longitude) - bounds.minLon) / lonRange) * 84;
    const y = 9 + ((bounds.maxLat - Number(station.latitude)) / latRange) * 82;
    return { x: clamp(x, 5, 95), y: clamp(y, 6, 94) };
  }

  function renderMap() {
    const all = (state.dashboard?.stations || []).filter(station => isNumber(station.latitude) && isNumber(station.longitude));
    const visible = filterStations(all);
    const bounds = all.reduce((acc, station) => ({
      minLat: Math.min(acc.minLat, Number(station.latitude)), maxLat: Math.max(acc.maxLat, Number(station.latitude)),
      minLon: Math.min(acc.minLon, Number(station.longitude)), maxLon: Math.max(acc.maxLon, Number(station.longitude)),
    }), { minLat: Infinity, maxLat: -Infinity, minLon: Infinity, maxLon: -Infinity });

    $('stationMarkerLayer').innerHTML = visible
      .sort((a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status])
      .map(station => {
        const position = mapPosition(station, bounds);
        const selected = String(station.id) === String(state.selectedId) ? ' selected' : '';
        const showLabel = station.status !== 'normal' || selected ? '' : '';
        return `<button class="map-station ${escapeHtml(station.status || 'no-data')}${selected}" style="left:${position.x}%;top:${position.y}%" data-station-id="${escapeHtml(station.id)}" title="${escapeHtml(station.name)}: ${escapeHtml(stationValue(station).text)}">
          <span class="marker-core"></span><span class="marker-label"${showLabel}>${escapeHtml(station.name)}</span>
        </button>`;
      }).join('');

    $('stationMarkerLayer').querySelectorAll('[data-station-id]').forEach(button => button.addEventListener('click', () => selectStation(button.dataset.stationId)));
  }

  function renderRainfall() {
    const rainfall = state.dashboard?.rainfall || [];
    if (!rainfall.length) {
      $('rainfallPrimary').textContent = 'No data';
      $('rainfallPrimaryName').textContent = 'Rainfall source unavailable';
      $('miniRainBars').innerHTML = '';
      return;
    }
    const sorted = rainfall.map(item => ({ ...item, value: Number(item.values_mm?.['24'] ?? item.values_mm?.['24h'] ?? 0) || 0 })).sort((a, b) => b.value - a.value);
    const primary = sorted[0];
    $('rainfallPrimary').textContent = `${formatNumber(primary.value, 1)} mm`;
    $('rainfallPrimaryName').textContent = primary.name;
    const values = sorted.slice(0, 10);
    const max = Math.max(1, ...values.map(item => item.value));
    $('miniRainBars').innerHTML = values.map(item => `<i class="mini-bar" style="height:${Math.max(5, (item.value / max) * 56)}px" title="${escapeHtml(item.name)}: ${formatNumber(item.value, 1)} mm"></i>`).join('');
  }

  function sortedRiskStations() {
    return [...(state.dashboard?.stations || [])].sort((a, b) => {
      const statusDifference = STATUS_ORDER[b.status] - STATUS_ORDER[a.status];
      if (statusDifference) return statusDifference;
      return String(a.name).localeCompare(String(b.name));
    });
  }

  function renderAlerts() {
    const stations = sortedRiskStations().filter(station => station.status !== 'normal' && station.status !== 'no-data');
    const list = $('alertList');
    if (!stations.length) {
      list.innerHTML = '<div class="empty-message">No stations are currently at warning level or higher.</div>';
      return;
    }
    list.innerHTML = stations.slice(0, 3).map(station => `<button class="alert-item ${escapeHtml(station.status)}" data-station-id="${escapeHtml(station.id)}" style="border:0;background:transparent;color:inherit;padding:0;text-align:left;cursor:pointer;width:100%"><i></i><div><b>${escapeHtml(station.name)} (${escapeHtml(station.river)})</b><small style="color:${STATUS_COLOR[station.status]}">${escapeHtml(statusLabel(station.status))}</small></div><span>${escapeHtml(relativeTime(station.observed_at))}</span></button>`).join('');
    list.querySelectorAll('[data-station-id]').forEach(button => button.addEventListener('click', () => selectStation(button.dataset.stationId)));
  }

  function renderStationTable() {
    const stations = filterStations(state.dashboard?.stations || [], true).sort((a, b) => {
      const statusDifference = STATUS_ORDER[b.status] - STATUS_ORDER[a.status];
      return statusDifference || String(a.name).localeCompare(String(b.name));
    });
    const body = $('stationTableBody');
    if (!stations.length) {
      body.innerHTML = '<tr><td colspan="6">No stations match the current search and filters.</td></tr>';
      return;
    }
    body.innerHTML = stations.map(station => {
      const selected = String(station.id) === String(state.selectedId) ? 'selected' : '';
      return `<tr class="${selected}" data-station-id="${escapeHtml(station.id)}">
        <td><div class="table-station"><b>${escapeHtml(station.name)}</b><small>${escapeHtml(station.official_status || '')}</small></div></td>
        <td>${escapeHtml(station.district || '—')}</td><td>${escapeHtml(station.river || '—')}</td>
        <td><b>${escapeHtml(stationValue(station).text)}</b></td>
        <td><span class="status-chip ${escapeHtml(station.status || 'no-data')}"><i class="dot ${escapeHtml(station.status || 'no-data')}"></i>${escapeHtml(statusLabel(station.status))}</span></td>
        <td>${escapeHtml(formatDateTime(station.observed_at, false))}</td>
      </tr>`;
    }).join('');
    body.querySelectorAll('[data-station-id]').forEach(row => row.addEventListener('click', () => selectStation(row.dataset.stationId)));
  }

  function renderDashboard() {
    renderMetrics();
    renderSourceStatus();
    renderDistrictOptions();
    renderMap();
    renderRainfall();
    renderAlerts();
    renderStationTable();
  }

  function setRiskPresentation(detail) {
    const status = detail.status || 'no-data';
    $('riskBadge').className = `risk-badge ${status}`;
    $('riskBadge').textContent = statusLabel(status);
    const reading = document.querySelector('.current-reading');
    reading.className = `current-reading status-${status}`;
    const advisory = $('advisoryCard');
    advisory.className = `advisory-card ${status}`;

    const messages = {
      normal: 'The river is below its local warning level. Conditions can still change during heavy rainfall.',
      warning: 'The river has crossed its warning level. Stay alert, avoid the riverbank and monitor official updates.',
      danger: 'The river is at or above danger level. Low-lying areas may be affected. Avoid riverbanks and prepare to move if instructed.',
      extreme: 'The river is at or above its highest recorded flood level. Move away from riverbanks and follow evacuation instructions immediately.',
      'no-data': 'A reliable current reading is not available. Check the official source and local authority updates.',
    };
    $('advisoryText').textContent = messages[status] || messages['no-data'];
  }

  function computeRiverScale(detail) {
    const current = Number(detail.current_value);
    const warning = Number(detail.warning);
    const danger = Number(detail.danger);
    const hfl = Number(detail.hfl);
    const gaugeZero = Number(detail.gauge_zero_m);
    const absoluteMetric = detail.current_unit === 'm' && current > 100 && Number.isFinite(gaugeZero) && Math.abs(current - gaugeZero) < 60;
    let min = absoluteMetric ? gaugeZero : 0;
    const available = [current, warning, danger, hfl].filter(Number.isFinite);
    let max = Math.max(...available, min + 1);
    let span = Math.max(1, max - min);
    max += span * .11;
    if (!absoluteMetric && min === 0 && max < 10) max = 10;
    span = max - min;
    return { min, max, span, current, warning, danger, hfl, unit: detail.threshold_unit || detail.current_unit || '' };
  }

  function yForValue(value, scale) {
    const fraction = clamp((Number(value) - scale.min) / Math.max(.0001, scale.span), 0, 1);
    return 308 - fraction * 238;
  }

  function wavePath(y, amplitude = 8) {
    return `M0 ${y.toFixed(2)} Q35 ${(y - amplitude).toFixed(2)} 70 ${y.toFixed(2)} T140 ${y.toFixed(2)} T210 ${y.toFixed(2)} T280 ${y.toFixed(2)} T350 ${y.toFixed(2)} T420 ${y.toFixed(2)} T490 ${y.toFixed(2)} T560 ${y.toFixed(2)} T630 ${y.toFixed(2)}`;
  }

  function waterPath(y) {
    return `M0 ${y.toFixed(2)} Q78 ${(y - 8).toFixed(2)} 155 ${y.toFixed(2)} T310 ${y.toFixed(2)} T465 ${y.toFixed(2)} T620 ${y.toFixed(2)} L620 355 L0 355 Z`;
  }

  function animateWater(targetY) {
    const startY = Number.isFinite(state.riverY) ? state.riverY : 308;
    const start = performance.now();
    const duration = 900;
    const body = $('waterBody');
    const front = $('waveFront');
    const back = $('waveBack');
    function frame(now) {
      const raw = clamp((now - start) / duration, 0, 1);
      const eased = 1 - Math.pow(1 - raw, 3);
      const y = startY + (targetY - startY) * eased;
      body.setAttribute('d', waterPath(y));
      front.setAttribute('d', wavePath(y, 8));
      back.setAttribute('d', wavePath(y + 5, 6));
      if (raw < 1) requestAnimationFrame(frame);
      else state.riverY = targetY;
    }
    requestAnimationFrame(frame);
  }

  function setThresholdLine(id, value, scale, labelId) {
    const line = $(id);
    if (!Number.isFinite(value)) {
      line.classList.add('hidden');
      return;
    }
    line.classList.remove('hidden');
    const y = yForValue(value, scale);
    line.style.top = `${(y / 355) * 100}%`;
    $(labelId).textContent = `${formatNumber(value, valueDigits(value, scale.unit))} ${scale.unit}`;
  }

  function renderRiverbed(detail) {
    const scale = computeRiverScale(detail);
    const y = Number.isFinite(scale.current) ? yForValue(scale.current, scale) : 308;
    animateWater(y);
    $('currentLevelTag').style.top = `${(y / 355) * 100}%`;
    $('currentLevelTag').textContent = Number.isFinite(scale.current) ? `${formatNumber(scale.current, valueDigits(scale.current, detail.current_unit))} ${detail.current_unit || ''}` : 'No data';
    setThresholdLine('hflLine', scale.hfl, scale, 'hflLabel');
    setThresholdLine('dangerLine', scale.danger, scale, 'dangerLabel');
    setThresholdLine('warningLine', scale.warning, scale, 'warningLabel');
    $('riverMax').textContent = `${formatNumber(scale.max, valueDigits(scale.max, scale.unit))}`;
    $('riverMidHigh').textContent = `${formatNumber(scale.min + scale.span * .67, valueDigits(scale.max, scale.unit))}`;
    $('riverMidLow').textContent = `${formatNumber(scale.min + scale.span * .33, valueDigits(scale.max, scale.unit))}`;
    $('riverMin').textContent = `${formatNumber(scale.min, valueDigits(scale.min, scale.unit))}`;
  }

  function trendDescriptor(value) {
    if (!isNumber(value) || Math.abs(Number(value)) < .005) return { arrow: '→', label: 'Stable', className: 'stable' };
    return Number(value) > 0 ? { arrow: '↑', label: 'Rising', className: '' } : { arrow: '↓', label: 'Falling', className: 'falling' };
  }

  function renderTrendChart(detail) {
    const history = (detail.history || []).filter(item => isNumber(item.value));
    const chart = $('trendChart');
    if (history.length < 2) {
      chart.innerHTML = '<div class="chart-placeholder">Not enough recent observations are available for a trend chart.</div>';
      return;
    }

    const width = 620, height = 190, left = 38, right = 12, top = 13, bottom = 26;
    const plotWidth = width - left - right, plotHeight = height - top - bottom;
    const thresholds = [detail.warning, detail.danger, detail.hfl].filter(isNumber).map(Number);
    const values = history.map(item => Number(item.value));
    let min = Math.min(...values, ...thresholds);
    let max = Math.max(...values, ...thresholds);
    let span = max - min;
    if (span < .5) { min -= .25; max += .25; span = max - min; }
    min -= span * .08; max += span * .08; span = max - min;
    const x = index => left + (index / Math.max(1, history.length - 1)) * plotWidth;
    const y = value => top + (1 - (Number(value) - min) / span) * plotHeight;
    const points = history.map((item, index) => `${x(index).toFixed(1)},${y(item.value).toFixed(1)}`).join(' ');
    const area = `${left},${top + plotHeight} ${points} ${left + plotWidth},${top + plotHeight}`;
    const color = STATUS_COLOR[detail.status] || '#2b79ff';
    const grid = Array.from({ length: 4 }, (_, index) => {
      const gy = top + (index / 3) * plotHeight;
      const gv = max - (index / 3) * span;
      return `<line x1="${left}" y1="${gy}" x2="${left + plotWidth}" y2="${gy}" stroke="rgba(121,154,192,.14)"/><text x="4" y="${gy + 3}" fill="#70869e" font-size="8">${formatNumber(gv, valueDigits(gv, detail.current_unit))}</text>`;
    }).join('');
    const thresholdLines = [
      ['warning', detail.warning, '#f5ba22'], ['danger', detail.danger, '#ff7a22'], ['hfl', detail.hfl, '#ff3f50'],
    ].filter(([, value]) => isNumber(value)).map(([name, value, lineColor]) => `<line x1="${left}" y1="${y(value)}" x2="${left + plotWidth}" y2="${y(value)}" stroke="${lineColor}" stroke-width="1" stroke-dasharray="5 5" opacity=".55"><title>${name}: ${value}</title></line>`).join('');
    const labels = history.map((item, index) => index === 0 || index === history.length - 1 || index === Math.floor((history.length - 1) / 2) ? `<text x="${x(index)}" y="${height - 7}" text-anchor="middle" fill="#71879f" font-size="8">${escapeHtml(timeOnly(item.observed_at))}</text>` : '').join('');
    const dots = history.map((item, index) => `<circle cx="${x(index)}" cy="${y(item.value)}" r="2.8" fill="${color}" stroke="#dbeaff" stroke-width="1"/>`).join('');
    chart.innerHTML = `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="Recent water level trend">
      <defs><linearGradient id="trendArea" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${color}" stop-opacity=".25"/><stop offset="1" stop-color="${color}" stop-opacity=".015"/></linearGradient></defs>
      ${grid}${thresholdLines}<polygon points="${area}" fill="url(#trendArea)"/><polyline points="${points}" fill="none" stroke="${color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>${dots}${labels}</svg>`;
  }

  function renderHistory(detail) {
    const history = [...(detail.history || [])].reverse();
    if (!history.length) {
      $('historyList').innerHTML = '<div class="empty-message">No recent observations are available.</div>';
      return;
    }
    $('historyList').innerHTML = history.map((item, index) => {
      const next = history[index + 1];
      const delta = next && isNumber(item.value) && isNumber(next.value) ? Number(item.value) - Number(next.value) : null;
      const direction = delta == null || Math.abs(delta) < .005 ? '→' : delta > 0 ? '↑' : '↓';
      return `<div class="history-row"><span>${escapeHtml(formatDateTime(item.observed_at))}</span><b>${formatNumber(item.value, valueDigits(item.value, item.unit))} ${escapeHtml(item.unit || '')}</b><i class="${delta > 0 ? 'up' : ''}">${direction}${delta == null ? '' : ` ${formatNumber(Math.abs(delta), 2)}`}</i></div>`;
    }).join('');
  }

  function renderDetail(detail) {
    state.detail = detail;
    $('stationName').textContent = `${detail.name} (${detail.river || 'River'})`;
    $('stationUpdated').textContent = `Last updated: ${formatDateTime(detail.observed_at)} IST · ${relativeTime(detail.observed_at)}`;
    setRiskPresentation(detail);

    const unit = detail.current_unit || detail.threshold_unit || '';
    const digits = valueDigits(detail.current_value, unit);
    $('currentLevel').innerHTML = isNumber(detail.current_value) ? `<span>${Number(detail.current_value).toFixed(digits)}</span><small>${escapeHtml(unit)}</small>` : '<span>No reading</span><small></small>';
    const trend = trendDescriptor(detail.trend_1h);
    const trendAmount = isNumber(detail.trend_1h) ? `${formatNumber(Math.abs(Number(detail.trend_1h)), 2)} ${unit}` : 'No change data';
    $('trendText').textContent = isNumber(detail.trend_1h) ? `${trend.arrow} ${trendAmount} in the last hour` : 'Insufficient history';
    $('movementPill').textContent = `${trend.arrow} ${trend.label}`;
    $('movementPill').className = `movement-pill ${trend.className}`;
    $('gaugeContext').textContent = isNumber(detail.gauge_zero_m) ? `Gauge zero: ${formatNumber(detail.gauge_zero_m, 3)} m RL` : `Official status: ${detail.official_status || 'Unavailable'}`;

    renderRiverbed(detail);
    renderTrendChart(detail);
    renderHistory(detail);

    $('detailDistrict').textContent = detail.district || '—';
    $('detailLongitude').textContent = isNumber(detail.longitude) ? `${formatNumber(detail.longitude, 4)}° E` : '—';
    $('detailRiver').textContent = detail.river || '—';
    $('detailLatitude').textContent = isNumber(detail.latitude) ? `${formatNumber(detail.latitude, 4)}° N` : '—';
    $('detailGaugeZero').textContent = isNumber(detail.gauge_zero_m) ? `${formatNumber(detail.gauge_zero_m, 3)} m RL` : '—';
    $('detailOfficialStatus').textContent = detail.official_status || '—';
    $('officialSourceLink').href = detail.source_url || '#';
    $('sourceInfo').innerHTML = `<p><b>Data source:</b> ${escapeHtml(detail.source_url || state.dashboard?.source_name || 'Official flood monitoring source')}</p><p><b>Threshold unit:</b> ${escapeHtml(detail.threshold_unit || 'Unavailable')}</p><p><b>Warning:</b> ${isNumber(detail.warning) ? `${formatNumber(detail.warning, valueDigits(detail.warning, detail.threshold_unit))} ${escapeHtml(detail.threshold_unit || '')}` : 'Unavailable'}</p><p><b>Danger:</b> ${isNumber(detail.danger) ? `${formatNumber(detail.danger, valueDigits(detail.danger, detail.threshold_unit))} ${escapeHtml(detail.threshold_unit || '')}` : 'Unavailable'}</p><p><b>Highest flood level:</b> ${isNumber(detail.hfl) ? `${formatNumber(detail.hfl, valueDigits(detail.hfl, detail.threshold_unit))} ${escapeHtml(detail.threshold_unit || '')}` : 'Unavailable'}</p>`;

    renderMap();
    renderStationTable();
  }

  async function selectStation(id, options = {}) {
    if (!id) return;
    state.selectedId = String(id);
    const station = (state.dashboard?.stations || []).find(item => String(item.id) === state.selectedId);
    if (station) {
      $('stationName').textContent = `${station.name} (${station.river || 'River'})`;
      $('stationUpdated').textContent = 'Loading station history and thresholds…';
      $('riskBadge').className = `risk-badge ${station.status || 'no-data'}`;
      $('riskBadge').textContent = statusLabel(station.status);
    }
    renderMap();
    renderStationTable();
    try {
      const detail = await fetchJson(`/api/stations/${encodeURIComponent(id)}${options.force ? '?refresh=1' : ''}`);
      if (String(detail.id) !== state.selectedId) return;
      renderDetail(detail);
      if (options.scroll && window.innerWidth < 1060) $('stationPanel').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
      toast('Station data unavailable', error.message);
      $('stationUpdated').textContent = 'Could not load station detail';
    }
  }

  function chooseDefaultStation() {
    const sorted = sortedRiskStations();
    return sorted[0]?.id || null;
  }

  async function loadDashboard(force = false) {
    if (state.loading) return;
    setBusy(true);
    try {
      const dashboard = await fetchJson(`/api/dashboard${force ? '?refresh=1' : ''}`);
      state.dashboard = dashboard;
      renderDashboard();
      const selectedExists = dashboard.stations.some(station => String(station.id) === String(state.selectedId));
      const stationId = selectedExists ? state.selectedId : chooseDefaultStation();
      if (stationId) await selectStation(stationId, { force });
      state.refreshRemaining = REFRESH_INTERVAL;
      if (force) toast('Dashboard refreshed', `Latest observations retrieved at ${formatDateTime(dashboard.retrieved_at)}.`);
    } catch (error) {
      toast('Dashboard unavailable', error.message);
      $('sourceBanner').classList.remove('hidden');
      $('sourceBanner').textContent = `Could not load dashboard data: ${error.message}`;
      $('systemStatusText').textContent = 'Data connection failed';
      $('systemStatusText').closest('.system-ok').className = 'system-ok error';
    } finally {
      setBusy(false);
    }
  }

  function applyFilters() {
    state.district = $('districtFilter').value;
    state.status = $('statusFilter').value;
    state.mapSearch = $('mapSearch').value;
    renderMap();
    renderStationTable();
  }

  function bindEvents() {
    $('refreshButton').addEventListener('click', () => loadDashboard(true));
    $('filterToggle').addEventListener('click', () => {
      state.filtersOpen = !state.filtersOpen;
      $('filterDrawer').classList.toggle('hidden', !state.filtersOpen);
    });
    ['districtFilter', 'statusFilter'].forEach(id => $(id).addEventListener('change', applyFilters));
    $('mapSearch').addEventListener('input', applyFilters);
    $('resetFilters').addEventListener('click', () => {
      state.district = 'all'; state.status = 'all'; state.mapSearch = '';
      $('districtFilter').value = 'all'; $('statusFilter').value = 'all'; $('mapSearch').value = '';
      renderMap(); renderStationTable();
    });
    $('stationSearch').addEventListener('input', event => { state.stationSearch = event.target.value; renderStationTable(); });
    $('viewAllStations').addEventListener('click', () => $('stationList').scrollIntoView({ behavior: 'smooth' }));
    $('viewAllAlerts').addEventListener('click', () => { state.status = 'danger'; $('statusFilter').value = 'danger'; renderMap(); renderStationTable(); $('mapCard').scrollIntoView({ behavior: 'smooth' }); });
    $('rainfallMore').addEventListener('click', () => toast('Rainfall observations', 'The rainfall card displays the latest 24-hour values published by the connected J&K source.'));
    $('districtViewButton').addEventListener('click', event => {
      document.querySelectorAll('.segmented-control button').forEach(button => button.classList.remove('active'));
      event.currentTarget.classList.add('active');
      $('map').classList.add('district-mode');
      toast('District view', 'District boundaries are emphasized. Select River Map to return to the river network view.');
    });
    document.querySelector('.segmented-control button:first-child').addEventListener('click', event => {
      document.querySelectorAll('.segmented-control button').forEach(button => button.classList.remove('active'));
      event.currentTarget.classList.add('active');
      $('map').classList.remove('district-mode');
    });

    document.querySelectorAll('[data-scroll]').forEach(button => button.addEventListener('click', () => {
      const target = $(button.dataset.scroll);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      document.querySelectorAll('.nav-item').forEach(item => item.classList.toggle('active', item === button));
      closeSidebar();
    }));

    document.querySelectorAll('.detail-tabs button').forEach(button => button.addEventListener('click', () => {
      document.querySelectorAll('.detail-tabs button').forEach(item => item.classList.toggle('active', item === button));
      document.querySelectorAll('.tab-panel').forEach(panel => panel.classList.toggle('active', panel.dataset.panel === button.dataset.tab));
    }));

    document.querySelectorAll('.help-link').forEach(button => button.addEventListener('click', () => toast(button.textContent.trim(), button.classList.contains('purple') ? 'Official bulletin links are available in the station table and source metadata.' : 'This action is represented in the prototype and can be connected to local GIS and emergency-service data.')));
    $('followStation').addEventListener('click', event => { event.currentTarget.textContent = event.currentTarget.textContent === '★' ? '☆' : '★'; toast('Station preference', event.currentTarget.textContent === '★' ? 'Station followed in this browser session.' : 'Station removed from followed list.'); });

    $('menuButton').addEventListener('click', openSidebar);
    $('closeSidebar').addEventListener('click', closeSidebar);
    $('mobileOverlay').addEventListener('click', closeSidebar);
  }

  function openSidebar() { $('sidebar').classList.add('open'); $('mobileOverlay').classList.add('open'); }
  function closeSidebar() { $('sidebar').classList.remove('open'); $('mobileOverlay').classList.remove('open'); }

  function startRefreshClock() {
    setInterval(() => {
      state.refreshRemaining -= 1;
      if (state.refreshRemaining <= 0) {
        state.refreshRemaining = REFRESH_INTERVAL;
        loadDashboard(true);
      }
      const minutes = Math.floor(state.refreshRemaining / 60).toString().padStart(2, '0');
      const seconds = (state.refreshRemaining % 60).toString().padStart(2, '0');
      $('refreshCountdown').textContent = `${minutes}:${seconds}`;
    }, 1000);
  }

  bindEvents();
  startRefreshClock();
  loadDashboard(false);
  window.FloodWatch = { refresh: () => loadDashboard(true), selectStation, setRiverLevel: (level, delta = 0) => {
    if (!state.detail) return;
    renderDetail({ ...state.detail, current_value: Number(level), trend_1h: Number(delta) });
  } };
})();
