import './style.css';
import fallbackData from './data/trades.json';
import { Chart, registerables } from 'chart.js';
Chart.register(...registerables);

// Application State
const state = {
  data: fallbackData,
  activeChannel: 'ALL',
  statusFilter: 'ALL',
  searchQuery: '',
  timeZone: 'IST', // 'IST' or 'UTC'
  isLive: false,
  charts: {},
  selectedTrade: null,
};

// Formatting utilities
function formatMoney(amount) {
  if (amount === null || amount === undefined || isNaN(amount)) return '$0.00';
  const num = Number(amount);
  const sign = num > 0 ? '+' : '';
  return `${sign}$${num.toFixed(2)}`;
}

function formatPercent(val) {
  if (val === null || val === undefined || isNaN(val)) return '0.0%';
  return `${Number(val).toFixed(1)}%`;
}

function formatDate(isoStr, tz = 'IST') {
  if (!isoStr) return '—';
  try {
    const d = new Date(isoStr.replace(' ', 'T') + (isoStr.includes('Z') || isoStr.includes('+') ? '' : 'Z'));
    if (isNaN(d.getTime())) return isoStr;
    if (tz === 'IST') {
      return d.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) + ' IST';
    }
    return d.toLocaleString('en-GB', { timeZone: 'UTC', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) + ' UTC';
  } catch {
    return isoStr;
  }
}

// Data Filtering & Computation
function getFilteredTrades() {
  let trades = state.data.trades || [];
  
  if (state.activeChannel !== 'ALL') {
    trades = trades.filter(t => {
      const ch = t.display_channel || t.channel_name || '';
      return ch.toLowerCase().includes(state.activeChannel.toLowerCase());
    });
  }

  if (state.statusFilter !== 'ALL') {
    trades = trades.filter(t => {
      const st = String(t.status || '').toUpperCase();
      if (state.statusFilter === 'CLOSED') return st === 'CLOSED';
      if (state.statusFilter === 'OPEN') return ['OPEN', 'PENDING', 'TP1_MANAGED'].includes(st);
      if (state.statusFilter === 'REJECTED') return st === 'REJECTED';
      return true;
    });
  }

  if (state.searchQuery.trim()) {
    const q = state.searchQuery.toLowerCase().trim();
    trades = trades.filter(t => {
      const symbol = String(t.symbol || '').toLowerCase();
      const action = String(t.action || '').toLowerCase();
      const channel = String(t.display_channel || t.channel_name || '').toLowerCase();
      const magic = String(t.trade_magic || '');
      const ticket = String(t.position_ticket || t.order_ticket || '');
      const outcome = String(t.win_loss || '').toLowerCase();
      return symbol.includes(q) || action.includes(q) || channel.includes(q) || magic.includes(q) || ticket.includes(q) || outcome.includes(q);
    });
  }

  return trades;
}

function getActiveKPIs() {
  const filtered = getFilteredTrades();
  const closed = filtered.filter(t => String(t.status || '').toUpperCase() === 'CLOSED');
  const open = filtered.filter(t => ['OPEN', 'PENDING', 'TP1_MANAGED'].includes(String(t.status || '').toUpperCase()));
  const rejected = filtered.filter(t => String(t.status || '').toUpperCase() === 'REJECTED');

  let netPnl = 0;
  let grossProfit = 0;
  let grossLoss = 0;
  let wins = 0;
  let losses = 0;
  let breakevens = 0;
  const pnls = [];

  closed.forEach(t => {
    const reward = Number(t.reward_usd || 0);
    netPnl += reward;
    pnls.push(reward);
    const wl = String(t.win_loss || '').toUpperCase();
    if (wl === 'WIN' || reward > 0.05) {
      wins++;
      grossProfit += reward;
    } else if (wl === 'LOSS' || reward < -0.05) {
      losses++;
      grossLoss += Math.abs(reward);
    } else {
      breakevens++;
      if (reward > 0) grossProfit += reward;
      else grossLoss += Math.abs(reward);
    }
  });

  const decisive = wins + losses;
  const winRate = decisive > 0 ? (wins / decisive) * 100 : 0;
  const profitFactor = grossLoss > 0 ? (grossProfit / grossLoss) : (grossProfit > 0 ? grossProfit : 0);
  const avgWin = wins > 0 ? grossProfit / wins : 0;
  const avgLoss = losses > 0 ? grossLoss / losses : 0;
  const maxWin = pnls.length ? Math.max(...pnls) : 0;
  const maxLoss = pnls.length ? Math.min(...pnls) : 0;

  return {
    total: filtered.length,
    closed: closed.length,
    open: open.length,
    rejected: rejected.length,
    netPnl,
    grossProfit,
    grossLoss,
    wins,
    losses,
    breakevens,
    winRate,
    profitFactor,
    avgWin,
    avgLoss,
    maxWin,
    maxLoss,
  };
}

// Safe JSON fetch helper
async function fetchJsonSafe(url) {
  try {
    const r = await fetch(url, { cache: 'no-store' });
    if (r.ok && (r.headers.get('content-type') || '').includes('application/json')) {
      const data = await r.json();
      return data;
    }
  } catch (_) {}
  return null;
}

// Live Backend Sync
async function syncFromBackend() {
  const refreshBtn = document.getElementById('btn-refresh');
  if (refreshBtn) refreshBtn.classList.add('loading');
  try {
    // 1. Try Python FastAPI backend on port 8000
    // 2. Try relative Vite D1 endpoint (/api/trades/)
    const tradesData = await fetchJsonSafe('http://localhost:8000/api/trades/') 
                    || await fetchJsonSafe('/api/trades/');

    if (!tradesData || !tradesData.trades) throw new Error('API not responding');

    const summaryData = await fetchJsonSafe('http://localhost:8000/api/analytics/summary')
                     || await fetchJsonSafe('/api/analytics/summary')
                     || state.data.summary;

    state.data = {
      summary: summaryData,
      trades: tradesData.trades,
    };
    state.isLive = true;
  } catch (err) {
    console.warn('Backend/D1 server not reachable. Using live snapshot.', err);
    state.isLive = false;
  } finally {
    if (refreshBtn) refreshBtn.classList.remove('loading');
    render();
  }
}

// DOM Rendering
function render() {
  const app = document.getElementById('app');
  const kpis = getActiveKPIs();
  const trades = getFilteredTrades();
  const channels = ['ALL', 'Tania Trading Academy', 'Eliz FX Academy', 'WOLF TRADING PREMIUM', 'My Billion Premium'];

  app.innerHTML = `
    <div class="dashboard-wrapper">
      <!-- Top Navigation Header -->
      <header class="top-header">
        <div class="brand-section">
          <div class="brand-icon">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="22 7 13.5 15.5 8.5 10.5 2 17"></polyline>
              <polyline points="16 7 22 7 22 13"></polyline>
            </svg>
          </div>
          <div class="brand-title-group">
            <h1>FXBot Trading Intelligence</h1>
            <div class="brand-subtitle">
              <span>Cloudflare D1 Analytics Store</span>
              <span>•</span>
              <span>XMGlobal-MT5 Demo (GOLD.i#)</span>
            </div>
          </div>
        </div>

        <div class="header-actions">
          <div class="status-badge">
            <span class="status-dot"></span>
            <span>${state.isLive ? 'Cloudflare D1 Live Sync' : 'D1 Cloud Snapshot Active'}</span>
          </div>

          <div class="header-clock" id="live-clock">--:--:-- IST</div>

          <button id="tz-toggle" class="btn-action" title="Toggle IST / UTC">
            <span>TZ: <strong>${state.timeZone}</strong></span>
          </button>

          <button id="btn-refresh" class="btn-action btn-primary" title="Sync Live from D1">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/>
            </svg>
            <span>Sync Live</span>
          </button>
        </div>
      </header>

      <!-- Channel Selection Bar -->
      <nav class="channel-bar">
        ${channels.map(ch => {
          const isActive = state.activeChannel === ch;
          let count = state.data.trades ? state.data.trades.length : 0;
          if (ch !== 'ALL') {
            count = (state.data.trades || []).filter(t => (t.display_channel || t.channel_name || '').toLowerCase().includes(ch.toLowerCase())).length;
          }
          const label = ch === 'ALL' ? 'All Channels' : ch;
          return `
            <button class="channel-tab ${isActive ? 'active' : ''}" data-channel="${ch}">
              <span>${label}</span>
              <span class="tab-badge">${count}</span>
            </button>
          `;
        }).join('')}
      </nav>

      <!-- Hero KPI Grid -->
      <section class="kpi-grid">
        <!-- Net PnL -->
        <div class="kpi-card ${kpis.netPnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">
          <div class="kpi-header">
            <span class="kpi-title">Net Profit / Loss</span>
            <div class="kpi-icon-wrap">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <line x1="12" y1="1" x2="12" y2="23"></line>
                <path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"></path>
              </svg>
            </div>
          </div>
          <div class="kpi-value ${kpis.netPnl >= 0 ? 'text-positive' : 'text-negative'}">
            ${formatMoney(kpis.netPnl)}
          </div>
          <div class="kpi-footer">
            <span>Gross: +$${kpis.grossProfit.toFixed(2)}</span>
            <span class="kpi-subpill ${kpis.netPnl >= 0 ? 'pill-green' : 'pill-red'}">
              ${kpis.netPnl >= 0 ? '▲ Profit' : '▼ Drawdown'}
            </span>
          </div>
        </div>

        <!-- Win Rate -->
        <div class="kpi-card win-rate">
          <div class="kpi-header">
            <span class="kpi-title">Win Rate (Decisive)</span>
            <div class="kpi-icon-wrap">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <circle cx="12" cy="12" r="10"></circle>
                <polyline points="12 6 12 12 16 14"></polyline>
              </svg>
            </div>
          </div>
          <div class="kpi-value ${kpis.winRate >= 50 ? 'text-positive' : 'text-neutral'}">
            ${formatPercent(kpis.winRate)}
          </div>
          <div class="kpi-footer">
            <span>${kpis.wins}W • ${kpis.losses}L • ${kpis.breakevens}BE</span>
            <span class="kpi-subpill pill-blue">${kpis.closed} Closed</span>
          </div>
        </div>

        <!-- Profit Factor -->
        <div class="kpi-card win-rate">
          <div class="kpi-header">
            <span class="kpi-title">Profit Factor</span>
            <div class="kpi-icon-wrap">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <path d="M20.2 7.8l-7.7 7.7-4-4-5.7 5.7"></path>
                <path d="M15 7h6v6"></path>
              </svg>
            </div>
          </div>
          <div class="kpi-value ${kpis.profitFactor >= 1.5 ? 'text-positive' : 'text-neutral'}">
            ${kpis.profitFactor.toFixed(2)}x
          </div>
          <div class="kpi-footer">
            <span>Avg W: +$${kpis.avgWin.toFixed(2)}</span>
            <span>Avg L: -$${kpis.avgLoss.toFixed(2)}</span>
          </div>
        </div>

        <!-- Active Trades & Volume -->
        <div class="kpi-card trades">
          <div class="kpi-header">
            <span class="kpi-title">Execution State</span>
            <div class="kpi-icon-wrap">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <polygon points="12 2 2 7 12 12 22 7 12 2"></polygon>
                <polyline points="2 17 12 22 22 17"></polyline>
                <polyline points="2 12 12 17 22 12"></polyline>
              </svg>
            </div>
          </div>
          <div class="kpi-value text-neutral">
            ${kpis.total} <span style="font-size: 1rem; color: var(--text-muted);">Legs</span>
          </div>
          <div class="kpi-footer">
            <span>${kpis.open} In Market</span>
            <span class="kpi-subpill ${kpis.open > 0 ? 'pill-green' : 'pill-blue'}">
              ${kpis.rejected} Filtered / Invalid
            </span>
          </div>
        </div>

        <!-- Best & Worst -->
        <div class="kpi-card">
          <div class="kpi-header">
            <span class="kpi-title">Extremes & Risk</span>
            <div class="kpi-icon-wrap">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <rect x="3" y="3" width="18" height="18" rx="2" ry="2"></rect>
                <line x1="9" y1="9" x2="15" y2="15"></line>
                <line x1="15" y1="9" x2="9" y2="15"></line>
              </svg>
            </div>
          </div>
          <div class="kpi-value text-positive" style="font-size: 1.4rem;">
            +${kpis.maxWin.toFixed(2)} <span style="font-size: 0.85rem; color: var(--text-muted);">/ Max Win</span>
          </div>
          <div class="kpi-footer">
            <span class="text-negative">Max Loss: ${kpis.maxLoss.toFixed(2)}</span>
            <span>$100 Target/Leg</span>
          </div>
        </div>
      </section>

      <!-- Charts Grid -->
      <section class="charts-grid">
        <!-- Equity Curve Chart -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h2>Cumulative Equity Curve</h2>
              <div class="chart-subtitle">Chronological Net Profit / Loss Progression across Closed Trades</div>
            </div>
            <div class="chart-summary-pills">
              <span class="kpi-subpill ${kpis.netPnl >= 0 ? 'pill-green' : 'pill-red'}">
                ${kpis.netPnl >= 0 ? 'Net +' : 'Net -'}$${Math.abs(kpis.netPnl).toFixed(2)}
              </span>
            </div>
          </div>
          <div class="chart-container">
            <canvas id="equityChart"></canvas>
          </div>
        </div>

        <!-- Win/Loss Doughnut Chart -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h2>Trade Outcomes</h2>
              <div class="chart-subtitle">Distribution of Wins, Losses & Breakevens</div>
            </div>
          </div>
          <div class="chart-container">
            <canvas id="outcomeChart"></canvas>
          </div>
        </div>
      </section>

      <!-- Secondary Comparison Charts Grid -->
      <section class="sub-charts-grid">
        <!-- Channel PnL Comparison -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h2>Channel Net P&L Comparison</h2>
              <div class="chart-subtitle">Performance Breakdown by Telegram Channel</div>
            </div>
          </div>
          <div class="chart-container">
            <canvas id="channelChart"></canvas>
          </div>
        </div>

        <!-- Individual Trade PnL Waterfall -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h2>Per-Trade Profit / Loss Bar Timeline</h2>
              <div class="chart-subtitle">Net Reward per Closed Leg (Green = Win, Red = Loss)</div>
            </div>
          </div>
          <div class="chart-container">
            <canvas id="tradeBarsChart"></canvas>
          </div>
        </div>
      </section>

      <!-- Detailed Trades Table Section -->
      <section class="table-section">
        <div class="table-toolbar">
          <div class="toolbar-left">
            <div class="search-input-wrap">
              <svg class="search-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <circle cx="11" cy="11" r="8"></circle>
                <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
              </svg>
              <input 
                type="text" 
                id="search-input" 
                class="search-input" 
                placeholder="Search symbol, ticket, magic, outcome..." 
                value="${state.searchQuery}"
              />
            </div>

            <div class="filter-pills">
              ${['ALL', 'CLOSED', 'OPEN', 'REJECTED'].map(st => `
                <button class="filter-btn ${state.statusFilter === st ? 'active' : ''}" data-status="${st}">
                  ${st === 'ALL' ? 'All Status' : st}
                </button>
              `).join('')}
            </div>
          </div>

          <div class="toolbar-right">
            <button id="btn-export-csv" class="btn-action">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                <polyline points="7 10 12 15 17 10"></polyline>
                <line x1="12" y1="15" x2="12" y2="3"></line>
              </svg>
              <span>Export CSV</span>
            </button>
          </div>
        </div>

        <!-- Table -->
        <div class="table-wrapper">
          <table class="trades-table">
            <thead>
              <tr>
                <th>Placed At (${state.timeZone})</th>
                <th>Channel</th>
                <th>Symbol</th>
                <th>Action</th>
                <th>Lot</th>
                <th>Target Entry</th>
                <th>Position Ticket</th>
                <th>Trade Magic</th>
                <th>Status</th>
                <th>Outcome</th>
                <th style="text-align: right;">Net P&L (USD)</th>
              </tr>
            </thead>
            <tbody>
              ${trades.length === 0 ? `
                <tr>
                  <td colspan="11" style="text-align: center; padding: 40px; color: var(--text-muted);">
                    No trades found matching current filter criteria.
                  </td>
                </tr>
              ` : trades.map((t, idx) => {
                const pnl = Number(t.reward_usd || 0);
                const isClosed = String(t.status || '').toUpperCase() === 'CLOSED';
                const wl = String(t.win_loss || '').toUpperCase();
                let outcomeClass = 'outcome-pending';
                if (wl === 'WIN') outcomeClass = 'outcome-win';
                else if (wl === 'LOSS') outcomeClass = 'outcome-loss';
                else if (wl === 'BREAKEVEN') outcomeClass = 'outcome-be';
                else if (wl === 'REJECTED' || String(t.status || '').toUpperCase() === 'REJECTED') outcomeClass = 'outcome-rejected';

                let pnlClass = 'neutral';
                if (isClosed) {
                  pnlClass = pnl > 0.01 ? 'positive' : (pnl < -0.01 ? 'negative' : 'neutral');
                }

                const placedStr = formatDate(t.placed_at_ist || t.placed_at_utc, state.timeZone);

                return `
                  <tr class="trade-row" data-index="${idx}" style="cursor: pointer;">
                    <td class="cell-mono">${placedStr}</td>
                    <td>
                      <span class="badge-channel">${t.display_channel || t.channel_name || 'Manual'}</span>
                    </td>
                    <td class="cell-mono" style="font-weight: 700; color: var(--text-primary);">${t.symbol || 'XAUUSD'}</td>
                    <td>
                      <span class="badge-action ${String(t.action || '').toUpperCase() === 'BUY' ? 'action-buy' : 'action-sell'}">
                        ${t.action || 'BUY'}
                      </span>
                    </td>
                    <td class="cell-mono">${t.lot_size ? Number(t.lot_size).toFixed(2) : '—'}</td>
                    <td class="cell-mono">${t.entry_target_price ? Number(t.entry_target_price).toFixed(2) : '—'}</td>
                    <td class="cell-mono">${t.position_ticket || t.order_ticket || '—'}</td>
                    <td class="cell-mono">${t.trade_magic || '—'}</td>
                    <td>
                      <span style="font-size: 0.78rem; font-weight: 600; color: var(--text-secondary);">
                        ${t.status || 'OPEN'}
                      </span>
                    </td>
                    <td>
                      <span class="badge-outcome ${outcomeClass}">
                        ${t.win_loss || t.status || 'OPEN'}
                      </span>
                    </td>
                    <td style="text-align: right;">
                      <span class="pnl-pill ${pnlClass}">
                        ${isClosed ? formatMoney(pnl) : (t.status === 'REJECTED' ? '$0.00' : 'Open')}
                      </span>
                    </td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
      </section>

      <!-- Footer Bar -->
      <footer class="footer-bar">
        <span>FXBot High-Performance Trading Architecture • Cloudflare D1 justmarket sync • Multi-Broker</span>
      </footer>

      <!-- Trade Details Modal / Drawer -->
      ${state.selectedTrade ? renderTradeModal(state.selectedTrade) : ''}
    </div>
  `;

  bindEvents();
  renderCharts();
}

function renderTradeModal(trade) {
  const pnl = Number(trade.reward_usd || 0);
  return `
    <div class="modal-overlay" id="trade-modal-overlay">
      <div class="modal-content">
        <div class="modal-header">
          <div>
            <h2 style="font-size: 1.25rem; font-weight: 700;">Trade Details Inspector</h2>
            <p style="font-size: 0.8rem; color: var(--text-muted); font-family: var(--font-mono);">${trade.log_id || '—'}</p>
          </div>
          <button class="modal-close" id="modal-close-btn">&times;</button>
        </div>

        <div class="detail-grid">
          <div class="detail-item">
            <div class="detail-label">Channel</div>
            <div class="detail-value">${trade.display_channel || trade.channel_name || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Symbol & Action</div>
            <div class="detail-value">${trade.symbol || 'XAUUSD'} • ${trade.action || 'BUY'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Net Profit / Loss</div>
            <div class="detail-value" style="color: ${pnl >= 0 ? '#10b981' : '#f43f5e'}; font-size: 1.15rem;">
              ${formatMoney(pnl)}
            </div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Execution Outcome</div>
            <div class="detail-value">${trade.win_loss || trade.status || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Lot Size & Risk Target</div>
            <div class="detail-value">${trade.lot_size || '—'} lot • Risk $${trade.risk_usd || '100'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Target Entry Price</div>
            <div class="detail-value">${trade.entry_target_price || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">MT5 Position Ticket</div>
            <div class="detail-value">${trade.position_ticket || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Signal Magic Number</div>
            <div class="detail-value">${trade.trade_magic || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Placed Time (IST)</div>
            <div class="detail-value">${trade.placed_at_ist || trade.placed_at_utc || '—'}</div>
          </div>
          <div class="detail-item">
            <div class="detail-label">Closed Time (IST)</div>
            <div class="detail-value">${trade.closed_at_ist || trade.closed_at_utc || '—'}</div>
          </div>
        </div>

        <button id="modal-ok-btn" class="btn-action btn-primary" style="justify-content: center; width: 100%;">
          Close Inspector
        </button>
      </div>
    </div>
  `;
}

// Chart.js Rendering
function renderCharts() {
  const filtered = getFilteredTrades();
  const closed = [...filtered]
    .filter(t => String(t.status || '').toUpperCase() === 'CLOSED')
    .sort((a, b) => new Date(a.placed_at_utc || a.placed_at_ist) - new Date(b.placed_at_utc || b.placed_at_ist));

  // 1. Cumulative Equity Curve
  let cum = 0;
  const equityLabels = [];
  const equityData = [];
  closed.forEach((t, i) => {
    cum += Number(t.reward_usd || 0);
    equityLabels.push(`T${i + 1}`);
    equityData.push(Number(cum.toFixed(2)));
  });

  const ctxEq = document.getElementById('equityChart');
  if (ctxEq) {
    if (state.charts.equity) state.charts.equity.destroy();
    state.charts.equity = new Chart(ctxEq, {
      type: 'line',
      data: {
        labels: equityLabels.length ? equityLabels : ['Start'],
        datasets: [{
          label: 'Cumulative P&L ($)',
          data: equityData.length ? equityData : [0],
          borderColor: cum >= 0 ? '#10b981' : '#f43f5e',
          backgroundColor: (context) => {
            const chart = context.chart;
            const { ctx, chartArea } = chart;
            if (!chartArea) return null;
            const gradient = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
            if (cum >= 0) {
              gradient.addColorStop(0, 'rgba(16, 185, 129, 0.35)');
              gradient.addColorStop(1, 'rgba(16, 185, 129, 0.0)');
            } else {
              gradient.addColorStop(0, 'rgba(244, 63, 94, 0.35)');
              gradient.addColorStop(1, 'rgba(244, 63, 94, 0.0)');
            }
            return gradient;
          },
          fill: true,
          tension: 0.35,
          borderWidth: 2.5,
          pointRadius: 4,
          pointHoverRadius: 6,
          pointBackgroundColor: cum >= 0 ? '#10b981' : '#f43f5e',
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: '#161c2d',
            titleColor: '#f8fafc',
            bodyColor: '#94a3b8',
            borderColor: 'rgba(255, 255, 255, 0.1)',
            borderWidth: 1,
            padding: 10,
            displayColors: false,
            callbacks: {
              label: (context) => `Cumulative P&L: $${context.raw}`
            }
          }
        },
        scales: {
          x: {
            grid: { color: 'rgba(255, 255, 255, 0.04)' },
            ticks: { color: '#64748b', font: { family: 'JetBrains Mono', size: 10 } }
          },
          y: {
            grid: { color: 'rgba(255, 255, 255, 0.04)' },
            ticks: {
              color: '#64748b',
              font: { family: 'JetBrains Mono', size: 10 },
              callback: (val) => `$${val}`
            }
          }
        }
      }
    });
  }

  // 2. Outcome Doughnut
  let wins = 0, losses = 0, be = 0;
  closed.forEach(t => {
    const wl = String(t.win_loss || '').toUpperCase();
    const r = Number(t.reward_usd || 0);
    if (wl === 'WIN' || r > 0.05) wins++;
    else if (wl === 'LOSS' || r < -0.05) losses++;
    else be++;
  });

  const ctxOut = document.getElementById('outcomeChart');
  if (ctxOut) {
    if (state.charts.outcome) state.charts.outcome.destroy();
    state.charts.outcome = new Chart(ctxOut, {
      type: 'doughnut',
      data: {
        labels: ['Wins', 'Losses', 'Breakeven'],
        datasets: [{
          data: [wins, losses, be],
          backgroundColor: ['#10b981', '#f43f5e', '#06b6d4'],
          borderColor: '#0e131f',
          borderWidth: 3,
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            position: 'bottom',
            labels: { color: '#94a3b8', font: { family: 'Plus Jakarta Sans', weight: 600, size: 12 }, padding: 16 }
          }
        },
        cutout: '70%'
      }
    });
  }

  // 3. Channel PnL Comparison Bar Chart
  const ctxCh = document.getElementById('channelChart');
  if (ctxCh) {
    const chNames = ['Tania Trading Academy', 'Eliz FX Academy', 'WOLF TRADING PREMIUM', 'My Billion Premium'];
    const chPnls = chNames.map(name => {
      const chTrades = (state.data.trades || []).filter(t => (t.display_channel || t.channel_name || '').toLowerCase().includes(name.toLowerCase()) && String(t.status || '').toUpperCase() === 'CLOSED');
      return Number(chTrades.reduce((acc, cur) => acc + Number(cur.reward_usd || 0), 0).toFixed(2));
    });

    if (state.charts.channel) state.charts.channel.destroy();
    state.charts.channel = new Chart(ctxCh, {
      type: 'bar',
      data: {
        labels: ['Tania Academy', 'Eliz FX', 'Wolf Trading', 'My Billion'],
        datasets: [{
          label: 'Net P&L ($)',
          data: chPnls,
          backgroundColor: chPnls.map(p => p >= 0 ? '#10b981' : '#f43f5e'),
          borderRadius: 6,
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false }
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: '#94a3b8', font: { family: 'Plus Jakarta Sans', weight: 600 } }
          },
          y: {
            grid: { color: 'rgba(255, 255, 255, 0.04)' },
            ticks: {
              color: '#64748b',
              font: { family: 'JetBrains Mono', size: 10 },
              callback: (val) => `$${val}`
            }
          }
        }
      }
    });
  }

  // 4. Per Trade Bar Timeline
  const ctxTb = document.getElementById('tradeBarsChart');
  if (ctxTb) {
    const tradeLabels = closed.map((_, i) => `#${i + 1}`);
    const tradeRewards = closed.map(t => Number(t.reward_usd || 0));

    if (state.charts.tradeBars) state.charts.tradeBars.destroy();
    state.charts.tradeBars = new Chart(ctxTb, {
      type: 'bar',
      data: {
        labels: tradeLabels.length ? tradeLabels : ['None'],
        datasets: [{
          label: 'P&L ($)',
          data: tradeRewards.length ? tradeRewards : [0],
          backgroundColor: tradeRewards.map(r => r >= 0 ? '#10b981' : '#f43f5e'),
          borderRadius: 4,
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false }
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: '#64748b', font: { family: 'JetBrains Mono', size: 9 } }
          },
          y: {
            grid: { color: 'rgba(255, 255, 255, 0.04)' },
            ticks: {
              color: '#64748b',
              font: { family: 'JetBrains Mono', size: 10 },
              callback: (val) => `$${val}`
            }
          }
        }
      }
    });
  }
}

// Event Bindings
function bindEvents() {
  // Channel Tab switching
  document.querySelectorAll('.channel-tab').forEach(btn => {
    btn.addEventListener('click', () => {
      state.activeChannel = btn.dataset.channel;
      render();
    });
  });

  // Status Filter Pills
  document.querySelectorAll('.filter-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      state.statusFilter = btn.dataset.status;
      render();
    });
  });

  // Search Input
  const search = document.getElementById('search-input');
  if (search) {
    search.addEventListener('input', (e) => {
      state.searchQuery = e.target.value;
      // Re-render table only to preserve input focus
      const trades = getFilteredTrades();
      const tbody = document.querySelector('.trades-table tbody');
      if (tbody) {
        tbody.innerHTML = trades.length === 0 ? `
          <tr>
            <td colspan="11" style="text-align: center; padding: 40px; color: var(--text-muted);">
              No trades found matching current filter criteria.
            </td>
          </tr>
        ` : trades.map((t, idx) => {
          const pnl = Number(t.reward_usd || 0);
          const isClosed = String(t.status || '').toUpperCase() === 'CLOSED';
          const wl = String(t.win_loss || '').toUpperCase();
          let outcomeClass = 'outcome-pending';
          if (wl === 'WIN') outcomeClass = 'outcome-win';
          else if (wl === 'LOSS') outcomeClass = 'outcome-loss';
          else if (wl === 'BREAKEVEN') outcomeClass = 'outcome-be';
          else if (wl === 'REJECTED' || String(t.status || '').toUpperCase() === 'REJECTED') outcomeClass = 'outcome-rejected';

          let pnlClass = 'neutral';
          if (isClosed) {
            pnlClass = pnl > 0.01 ? 'positive' : (pnl < -0.01 ? 'negative' : 'neutral');
          }

          const placedStr = formatDate(t.placed_at_ist || t.placed_at_utc, state.timeZone);

          return `
            <tr class="trade-row" data-index="${idx}" style="cursor: pointer;">
              <td class="cell-mono">${placedStr}</td>
              <td><span class="badge-channel">${t.display_channel || t.channel_name || 'Manual'}</span></td>
              <td class="cell-mono" style="font-weight: 700; color: var(--text-primary);">${t.symbol || 'XAUUSD'}</td>
              <td>
                <span class="badge-action ${String(t.action || '').toUpperCase() === 'BUY' ? 'action-buy' : 'action-sell'}">
                  ${t.action || 'BUY'}
                </span>
              </td>
              <td class="cell-mono">${t.lot_size ? Number(t.lot_size).toFixed(2) : '—'}</td>
              <td class="cell-mono">${t.entry_target_price ? Number(t.entry_target_price).toFixed(2) : '—'}</td>
              <td class="cell-mono">${t.position_ticket || t.order_ticket || '—'}</td>
              <td class="cell-mono">${t.trade_magic || '—'}</td>
              <td><span style="font-size: 0.78rem; font-weight: 600; color: var(--text-secondary);">${t.status || 'OPEN'}</span></td>
              <td><span class="badge-outcome ${outcomeClass}">${t.win_loss || t.status || 'OPEN'}</span></td>
              <td style="text-align: right;">
                <span class="pnl-pill ${pnlClass}">
                  ${isClosed ? formatMoney(pnl) : (t.status === 'REJECTED' ? '$0.00' : 'Open')}
                </span>
              </td>
            </tr>
          `;
        }).join('');
        bindRowClicks();
      }
    });
  }

  // Row clicks -> Trade Modal Inspector
  bindRowClicks();

  // Modal close handlers
  const overlay = document.getElementById('trade-modal-overlay');
  const closeBtn = document.getElementById('modal-close-btn');
  const okBtn = document.getElementById('modal-ok-btn');
  if (overlay) {
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) {
        state.selectedTrade = null;
        render();
      }
    });
  }
  if (closeBtn) {
    closeBtn.addEventListener('click', () => {
      state.selectedTrade = null;
      render();
    });
  }
  if (okBtn) {
    okBtn.addEventListener('click', () => {
      state.selectedTrade = null;
      render();
    });
  }

  // Timezone toggle
  const tzBtn = document.getElementById('tz-toggle');
  if (tzBtn) {
    tzBtn.addEventListener('click', () => {
      state.timeZone = state.timeZone === 'IST' ? 'UTC' : 'IST';
      render();
    });
  }

  // Live Refresh button
  const refBtn = document.getElementById('btn-refresh');
  if (refBtn) {
    refBtn.addEventListener('click', () => {
      syncFromBackend();
    });
  }

  // Export to CSV
  const exportBtn = document.getElementById('btn-export-csv');
  if (exportBtn) {
    exportBtn.addEventListener('click', () => {
      exportCSV();
    });
  }
}

function bindRowClicks() {
  document.querySelectorAll('.trade-row').forEach(row => {
    row.addEventListener('click', () => {
      const idx = Number(row.dataset.index);
      const filtered = getFilteredTrades();
      if (filtered[idx]) {
        state.selectedTrade = filtered[idx];
        render();
      }
    });
  });
}

function exportCSV() {
  const trades = getFilteredTrades();
  if (!trades.length) {
    alert('No trades to export.');
    return;
  }
  const headers = ['Log ID', 'Placed At (IST)', 'Channel', 'Symbol', 'Action', 'Lot', 'Entry Price', 'Ticket', 'Magic', 'Status', 'Outcome', 'Net PnL USD'];
  const rows = trades.map(t => [
    t.log_id || '',
    t.placed_at_ist || t.placed_at_utc || '',
    `"${t.display_channel || t.channel_name || ''}"`,
    t.symbol || 'XAUUSD',
    t.action || '',
    t.lot_size || '',
    t.entry_target_price || '',
    t.position_ticket || t.order_ticket || '',
    t.trade_magic || '',
    t.status || '',
    t.win_loss || '',
    t.reward_usd || 0,
  ]);
  const csvContent = 'data:text/csv;charset=utf-8,' + [headers.join(','), ...rows.map(e => e.join(','))].join('\n');
  const encodedUri = encodeURI(csvContent);
  const link = document.createElement('a');
  link.setAttribute('href', encodedUri);
  link.setAttribute('download', `fxbot_trades_${state.activeChannel.toLowerCase().replace(/\s+/g, '_')}_${Date.now()}.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

// Live ticking clock
function startClock() {
  setInterval(() => {
    const el = document.getElementById('live-clock');
    if (!el) return;
    const now = new Date();
    if (state.timeZone === 'IST') {
      el.textContent = now.toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour12: false }) + ' IST';
    } else {
      el.textContent = now.toLocaleTimeString('en-GB', { timeZone: 'UTC', hour12: false }) + ' UTC';
    }
  }, 1000);
}

// Initial Boot
render();
startClock();
// Attempt live sync from FastAPI backend on startup
syncFromBackend();
// Auto-sync live trades from backend every 20 seconds
setInterval(() => {
  syncFromBackend();
}, 20000);
