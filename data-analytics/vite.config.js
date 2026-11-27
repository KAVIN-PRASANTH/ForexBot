import { defineConfig } from 'vite';
import fs from 'fs';
import path from 'path';

function loadEnv() {
  const currentDir = import.meta.dirname || path.resolve('.');
  const rootEnv = path.resolve(currentDir, '../.env');
  const backendEnv = path.resolve(currentDir, '../backend/.env');
  const env = {};

  [backendEnv, rootEnv].forEach(file => {
    if (fs.existsSync(file)) {
      const lines = fs.readFileSync(file, 'utf-8').split('\n');
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const eqIdx = trimmed.indexOf('=');
        if (eqIdx !== -1) {
          const key = trimmed.slice(0, eqIdx).trim();
          let val = trimmed.slice(eqIdx + 1).trim();
          if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
            val = val.slice(1, -1);
          }
          env[key] = val;
        }
      }
    }
  });

  return {
    accountId: env.CF_ACCOUNT_ID || '',
    databaseId: env.CF_DATABASE_ID || '',
    apiToken: env.CF_API_TOKEN || '',
    tableName: env.D1_TABLE_NAME || 'justmarket',
  };
}

function normalizeChannelName(raw) {
  if (!raw) return 'Unknown Channel';
  const text = String(raw).trim();
  let normalized = '';
  for (const char of text) {
    const cp = char.codePointAt(0);
    if (cp >= 0x1D5D4 && cp <= 0x1D5ED) {
      normalized += String.fromCharCode(65 + cp - 0x1D5D4);
    } else if (cp >= 0x1D5EE && cp <= 0x1D607) {
      normalized += String.fromCharCode(97 + cp - 0x1D5EE);
    } else if (cp >= 0x1D400 && cp <= 0x1D419) {
      normalized += String.fromCharCode(65 + cp - 0x1D400);
    } else if (cp >= 0x1D41A && cp <= 0x1D433) {
      normalized += String.fromCharCode(97 + cp - 0x1D41A);
    } else {
      normalized += char;
    }
  }
  const lower = normalized.toLowerCase();
  if (lower.includes('eliz')) return 'Eliz FX Academy';
  if (lower.includes('wolf')) return 'WOLF TRADING PREMIUM';
  if (lower.includes('tania')) return 'Tania Trading Academy';
  if (lower.includes('billion')) return 'My Billion Premium';
  return normalized;
}

function calcStats(itemList) {
  const closed = itemList.filter(r => String(r.status || '').toUpperCase() === 'CLOSED');
  const openTrades = itemList.filter(r => ['OPEN', 'PENDING', 'TP1_MANAGED'].includes(String(r.status || '').toUpperCase()));
  const rejected = itemList.filter(r => String(r.status || '').toUpperCase() === 'REJECTED');

  let grossProfit = 0.0;
  let grossLoss = 0.0;
  let netPnl = 0.0;
  let wins = 0;
  let losses = 0;
  let breakevens = 0;
  const pnls = [];

  for (const r of closed) {
    const reward = Number(r.reward_usd || 0.0);
    netPnl += reward;
    pnls.push(reward);

    const wl = String(r.win_loss || '').toUpperCase();
    if (wl === 'WIN' || reward > 0.05) {
      wins += 1;
      grossProfit += reward;
    } else if (wl === 'LOSS' || reward < -0.05) {
      losses += 1;
      grossLoss += Math.abs(reward);
    } else {
      breakevens += 1;
      if (reward > 0) grossProfit += reward;
      else grossLoss += Math.abs(reward);
    }
  }

  const decisive = wins + losses;
  const winRate = decisive > 0 ? Number(((wins / decisive) * 100).toFixed(1)) : 0.0;
  const profitFactor = grossLoss > 0 ? Number((grossProfit / grossLoss).toFixed(2)) : (grossProfit > 0 ? Number(grossProfit.toFixed(2)) : 0.0);
  const avgWin = wins > 0 ? Number((grossProfit / wins).toFixed(2)) : 0.0;
  const avgLoss = losses > 0 ? Number((grossLoss / losses).toFixed(2)) : 0.0;
  const maxWin = pnls.length && Math.max(...pnls) > 0 ? Number(Math.max(...pnls).toFixed(2)) : 0.0;
  const maxLoss = pnls.length && Math.min(...pnls) < 0 ? Number(Math.min(...pnls).toFixed(2)) : 0.0;

  return {
    total_trades: itemList.length,
    closed_trades: closed.length,
    open_trades: openTrades.length,
    rejected_trades: rejected.length,
    wins,
    losses,
    breakevens,
    win_rate: winRate,
    net_pnl: Number(netPnl.toFixed(2)),
    gross_profit: Number(grossProfit.toFixed(2)),
    gross_loss: Number(grossLoss.toFixed(2)),
    profit_factor: profitFactor,
    avg_win: avgWin,
    avg_loss: avgLoss,
    max_win: maxWin,
    max_loss: maxLoss,
  };
}

async function queryCloudflareD1(sql, params = []) {
  const { accountId, databaseId, apiToken } = loadEnv();
  const endpoint = `https://api.cloudflare.com/client/v4/accounts/${accountId}/d1/database/${databaseId}/query`;

  const resp = await fetch(endpoint, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${apiToken}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ sql, params }),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`Cloudflare D1 HTTP ${resp.status}: ${errText}`);
  }

  const data = await resp.json();
  if (!data.success) {
    throw new Error(`Cloudflare D1 Query Failed: ${JSON.stringify(data.errors)}`);
  }

  return (data.result && data.result[0] && data.result[0].results) || [];
}

export default defineConfig({
  server: {
    port: 5173,
    host: true,
  },
  plugins: [
    {
      name: 'd1-live-api-middleware',
      configureServer(server) {
        // Intercept /api/trades and /api/analytics/summary
        server.middlewares.use(async (req, res, next) => {
          const url = new URL(req.url, `http://${req.headers.host}`);
          
          if (url.pathname === '/api/trades' || url.pathname === '/api/trades/') {
            try {
              // First attempt Python backend if active
              try {
                const pyRes = await fetch('http://127.0.0.1:8000/api/trades/', { signal: AbortSignal.timeout(600) });
                if (pyRes.ok) {
                  const data = await pyRes.json();
                  res.setHeader('Content-Type', 'application/json');
                  res.end(JSON.stringify(data));
                  return;
                }
              } catch (_) {
                // Backend not running, proceed to direct D1 query
              }

              // Direct Cloudflare D1 query
              const { tableName } = loadEnv();
              const rows = await queryCloudflareD1(`SELECT * FROM ${tableName} ORDER BY rowid DESC;`);
              const trades = rows.map(r => ({
                ...r,
                display_channel: normalizeChannelName(r.channel_name),
              }));

              res.setHeader('Content-Type', 'application/json');
              res.setHeader('Cache-Control', 'no-store');
              res.end(JSON.stringify({
                success: true,
                count: trades.length,
                total_available: rows.length,
                trades,
              }));
              return;
            } catch (err) {
              console.error('Vite D1 Middleware Error (/api/trades):', err);
              res.statusCode = 500;
              res.setHeader('Content-Type', 'application/json');
              res.end(JSON.stringify({ success: false, error: String(err) }));
              return;
            }
          }

          if (url.pathname === '/api/analytics/summary' || url.pathname === '/api/analytics/summary/') {
            try {
              // First attempt Python backend if active
              try {
                const pyRes = await fetch('http://127.0.0.1:8000/api/analytics/summary', { signal: AbortSignal.timeout(600) });
                if (pyRes.ok) {
                  const data = await pyRes.json();
                  res.setHeader('Content-Type', 'application/json');
                  res.end(JSON.stringify(data));
                  return;
                }
              } catch (_) {
                // Backend not running, proceed to direct D1 query
              }

              const { tableName } = loadEnv();
              const rows = await queryCloudflareD1(`SELECT * FROM ${tableName} ORDER BY rowid DESC;`);
              const formattedRows = rows.map(r => ({
                ...r,
                display_channel: normalizeChannelName(r.channel_name),
              }));

              const overall = calcStats(formattedRows);

              // Per channel stats
              const channelNames = ['Eliz FX Academy', 'Tania Trading Academy', 'WOLF TRADING PREMIUM', 'My Billion Premium'];
              const channels = {};
              for (const ch of channelNames) {
                const chRows = formattedRows.filter(r => r.display_channel.toLowerCase().includes(ch.toLowerCase()));
                channels[ch] = calcStats(chRows);
              }

              res.setHeader('Content-Type', 'application/json');
              res.setHeader('Cache-Control', 'no-store');
              res.end(JSON.stringify({
                success: true,
                overall,
                channels,
                channel_list: channelNames,
              }));
              return;
            } catch (err) {
              console.error('Vite D1 Middleware Error (/api/analytics/summary):', err);
              res.statusCode = 500;
              res.setHeader('Content-Type', 'application/json');
              res.end(JSON.stringify({ success: false, error: String(err) }));
              return;
            }
          }

          next();
        });
      },
    },
  ],
});
