"""Trades and analytics API routes backed by Cloudflare D1 realxm table."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Query

from app.repositories import get_default_repository

router = APIRouter()


def _normalize_channel_name(raw: Optional[str]) -> str:
    """Standardize channel names across unicode styles and variants."""
    if not raw:
        return "Unknown Channel"
    text = str(raw).strip()
    
    # Handle bold mathematical alphanumeric characters (e.g. 𝗘𝗹𝗶𝘇 𝗙𝗫 𝗔𝗰𝗮𝗱𝗲𝗺𝘆)
    normalized = ""
    for char in text:
        cp = ord(char)
        # Mathematical Sans-Serif Bold (A-Z: 0x1D5D4-0x1D5ED, a-z: 0x1D5EE-0x1D607)
        if 0x1D5D4 <= cp <= 0x1D5ED:
            normalized += chr(ord('A') + cp - 0x1D5D4)
        elif 0x1D5EE <= cp <= 0x1D607:
            normalized += chr(ord('a') + cp - 0x1D5EE)
        # Mathematical Bold (A-Z: 0x1D400-0x1D419, a-z: 0x1D41A-0x1D433)
        elif 0x1D400 <= cp <= 0x1D419:
            normalized += chr(ord('A') + cp - 0x1D400)
        elif 0x1D41A <= cp <= 0x1D433:
            normalized += chr(ord('a') + cp - 0x1D41A)
        else:
            normalized += char

    lower = normalized.lower()
    if "eliz" in lower:
        return "Eliz FX Academy"
    if "wolf" in lower:
        return "WOLF TRADING PREMIUM"
    if "tania" in lower:
        return "Tania Trading Academy"
    if "billion" in lower:
        return "My Billion Premium"
    return normalized


@router.get("/", summary="List all trades from Cloudflare D1")
def list_trades(
    channel: Optional[str] = None,
    status: Optional[str] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    repo = get_default_repository()
    table_name = getattr(repo, "table_name", None) or "justmarket"
    
    lim_val = None
    if limit is not None and not hasattr(limit, "default"):
        try:
            lim_val = int(limit)
        except (ValueError, TypeError):
            lim_val = None

    if lim_val is not None and lim_val > 0:
        sql = f"SELECT * FROM {table_name} ORDER BY rowid DESC LIMIT ?;"
        rows = repo._execute(sql, [lim_val])
    else:
        sql = f"SELECT * FROM {table_name} ORDER BY rowid DESC;"
        rows = repo._execute(sql)
    
    trades = []
    for r in rows:
        row = dict(r)
        raw_ch = row.get("channel_name") or ""
        norm_ch = _normalize_channel_name(raw_ch)
        row["display_channel"] = norm_ch
        
        # Filter if requested
        if channel and channel.lower() not in norm_ch.lower() and channel.lower() not in raw_ch.lower():
            continue
        if status and str(row.get("status") or "").upper() != status.upper():
            continue
            
        trades.append(row)
        
    return {
        "success": True,
        "count": len(trades),
        "total_available": len(rows),
        "trades": trades,
    }


@router.get("/summary", summary="Aggregated analytics across channels")
def get_analytics_summary() -> Dict[str, Any]:
    repo = get_default_repository()
    table_name = getattr(repo, "table_name", None) or "justmarket"
    rows = repo._execute(f"SELECT * FROM {table_name} ORDER BY rowid DESC;")

    def _calc_stats(item_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        total = len(item_list)
        closed = [r for r in item_list if str(r.get("status") or "").upper() == "CLOSED"]
        open_trades = [r for r in item_list if str(r.get("status") or "").upper() in ("OPEN", "PENDING", "TP1_MANAGED")]
        rejected = [r for r in item_list if str(r.get("status") or "").upper() == "REJECTED"]
        
        gross_profit = 0.0
        gross_loss = 0.0
        net_pnl = 0.0
        wins = 0
        losses = 0
        breakevens = 0
        
        pnls: List[float] = []
        
        for r in closed:
            try:
                reward = float(r.get("reward_usd") or 0.0)
            except (ValueError, TypeError):
                reward = 0.0
                
            net_pnl += reward
            pnls.append(reward)
            
            wl = str(r.get("win_loss") or "").upper()
            if wl == "WIN" or reward > 0.05:
                wins += 1
                gross_profit += reward
            elif wl == "LOSS" or reward < -0.05:
                losses += 1
                gross_loss += abs(reward)
            else:
                breakevens += 1
                if reward > 0:
                    gross_profit += reward
                else:
                    gross_loss += abs(reward)

        decisive = wins + losses
        win_rate = round((wins / decisive * 100), 1) if decisive > 0 else 0.0
        profit_factor = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (round(gross_profit, 2) if gross_profit > 0 else 0.0)
        avg_win = round(gross_profit / wins, 2) if wins > 0 else 0.0
        avg_loss = round(gross_loss / losses, 2) if losses > 0 else 0.0
        max_win = round(max(pnls), 2) if pnls and max(pnls) > 0 else 0.0
        max_loss = round(min(pnls), 2) if pnls and min(pnls) < 0 else 0.0

        return {
            "total_trades": total,
            "closed_trades": len(closed),
            "open_trades": len(open_trades),
            "rejected_trades": len(rejected),
            "wins": wins,
            "losses": losses,
            "breakevens": breakevens,
            "win_rate": win_rate,
            "net_pnl": round(net_pnl, 2),
            "gross_profit": round(gross_profit, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": profit_factor,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "max_win": max_win,
            "max_loss": max_loss,
        }

    overall = _calc_stats(rows)
    
    # Group by normalized channel
    channel_groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        norm = _normalize_channel_name(r.get("channel_name"))
        channel_groups.setdefault(norm, []).append(r)
        
    by_channel = {
        ch: _calc_stats(items)
        for ch, items in channel_groups.items()
    }

    return {
        "success": True,
        "overall": overall,
        "channels": by_channel,
        "channel_list": sorted(list(by_channel.keys())),
    }
