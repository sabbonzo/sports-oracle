# © 2026 Sabino Gervasio · os.getenv("GMAIL_USER", "your@email.com") · ${GUMROAD_USERNAME}.gumroad.com
# Data: 2026-04-08 | Progetto: radiOOracle / SportsOracle_Ultra
# Tutti i diritti riservati — All rights reserved.
"""
data_fetcher_xg.py — Scarica xG (Expected Goals) da understat.com
==================================================================
Understat pubblica xG per squadra per ogni campionato, senza autenticazione.
I dati sono embedded nella pagina HTML come JSON in var teamsData / playersData.

Campionati disponibili:
  EPL, La_Liga, Bundesliga, Serie_A, Ligue_1, RFPL

Uso:
  from data_fetcher_xg import XGFetcher
  fetcher = XGFetcher()
  stats = fetcher.get_team_stats("Serie_A", 2024)
  # {"Inter": {"xG": 68.2, "xGA": 22.1, "npxG": 62.4, ...}, ...}
"""

import os
import sys, json, re, time, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding="utf-8")

ROOT  = Path(__file__).parent
CACHE = ROOT / ".cache"
CACHE.mkdir(exist_ok=True)

UNDERSTAT_LEAGUES = {
    "SA":   "Serie_A",
    "PL":   "EPL",
    "BL1":  "Bundesliga",
    "PD":   "La_Liga",
    "FL1":  "Ligue_1",
}

# Normalizza nomi squadra understat → football-data.org
TEAM_NAME_MAP = {
    "Internazionale": "Inter Milan",
    "Milan":          "AC Milan",
    "Napoli":         "SSC Napoli",
    "Atalanta":       "Atalanta BC",
    "Juventus":       "Juventus FC",
    "Roma":           "AS Roma",
    "Lazio":          "SS Lazio",
    "Liverpool":      "Liverpool FC",
    "Arsenal":        "Arsenal FC",
    "Chelsea":        "Chelsea FC",
    "Manchester City":"Manchester City FC",
    "Manchester United": "Manchester United FC",
    "Tottenham":      "Tottenham Hotspur FC",
    "Newcastle":      "Newcastle United FC",
    "Aston Villa":    "Aston Villa FC",
    "Real Madrid":    "Real Madrid CF",
    "Barcelona":      "FC Barcelona",
    "Atletico Madrid":"Atletico de Madrid",
    "Bayern Munich":  "FC Bayern München",
    "Dortmund":       "Borussia Dortmund",
    "Leverkusen":     "Bayer 04 Leverkusen",
    "RB Leipzig":     "RB Leipzig",
}


class XGFetcher:

    def __init__(self, cache_hours: int = 12):
        self.cache_hours = cache_hours

    def _fetch_html(self, url: str, cache_key: str) -> str:
        cache_file = CACHE / f"{cache_key}.html"
        if cache_file.exists():
            age = datetime.now() - datetime.fromtimestamp(cache_file.stat().st_mtime)
            if age < timedelta(hours=self.cache_hours):
                return cache_file.read_text(encoding="utf-8")

        req = urllib.request.Request(url)
        req.add_header("User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        req.add_header("Accept-Language", "en-US,en;q=0.9")

        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8")
                cache_file.write_text(html, encoding="utf-8")
                return html
        except Exception as e:
            print(f"  ⚠️  understat fetch fallito: {e}")
            return ""

    def _extract_json_var(self, html: str, var_name: str) -> dict | list | None:
        """Estrae una variabile JSON dalla pagina understat (vari formati)."""
        # Formato vecchio: JSON.parse('...')
        pattern1 = rf"var {var_name}\s*=\s*JSON\.parse\('(.+?)'\)"
        m = re.search(pattern1, html)
        if m:
            raw = m.group(1).replace("\\'", "'")
            try:
                return json.loads(raw.encode("utf-8").decode("unicode_escape"))
            except Exception:
                try:
                    return json.loads(raw)
                except Exception:
                    pass

        # Formato nuovo: var teamsData = {...} o [...] diretto
        pattern2 = rf"var {var_name}\s*=\s*(\{{.+?\}}|\[.+?\])\s*;"
        m = re.search(pattern2, html, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                pass

        # Formato inline: window.teamsData = ...
        pattern3 = rf'["\']?{var_name}["\']?\s*:\s*(\{{.+?\}}|\[.+?\])'
        m = re.search(pattern3, html[:50000], re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                pass

        return None

    def _fetch_via_fbref(self, competition_code: str) -> dict:
        """
        Fallback: scarica xG da FBref (struttura più stabile di understat).
        FBref: https://fbref.com/en/comps/11/Serie-A-Stats
        """
        league_map = {
            "SA": ("11", "Serie-A"),
            "PL": ("9",  "Premier-League"),
            "BL1":("20", "Bundesliga"),
            "PD": ("12", "La-Liga"),
        }
        if competition_code not in league_map:
            return {}

        league_id, league_name = league_map[competition_code]
        url = f"https://fbref.com/en/comps/{league_id}/{league_name}-Stats"
        cache_key = f"fbref_{competition_code}"
        print(f"  Fallback FBref ({league_name})...")

        html = self._fetch_html(url, cache_key)
        if not html:
            return {}

        # FBref ha tabella #stats_squads_standard_for con xG
        pattern = r'<td[^>]+data-stat="xg"[^>]*>([0-9.]+)</td>'
        team_pattern = r'<td[^>]+data-stat="team"[^>]*>.*?<a[^>]*>([^<]+)</a>'
        xg_vals = re.findall(pattern, html)
        teams = re.findall(team_pattern, html)

        result = {}
        for i, (team, xg_str) in enumerate(zip(teams, xg_vals)):
            try:
                norm = TEAM_NAME_MAP.get(team, team)
                result[norm] = {
                    "xG": float(xg_str),
                    "xG_per_game": round(float(xg_str) / 30, 3),
                    "xGA": 0.0, "xGA_per_game": 0.0,
                    "scored": 0, "missed": 0, "played": 30,
                    "finishing_delta": 0.0, "defense_delta": 0.0,
                }
            except Exception:
                continue

        if result:
            print(f"  ✓ FBref: {len(result)} squadre")
        return result

    def get_team_stats_from_standings(self, standings: dict) -> dict:
        """
        Usa le statistiche di classifica (da data_fetcher) come proxy xG.
        goals_per_game ≈ xG_per_game con correlazione ~0.87 su 5 stagioni SA.
        """
        result = {}
        for name, s in standings.items():
            played = max(s.get("played", 1), 1)
            gf = s.get("gf", 0)
            ga = s.get("ga", 0)
            result[name] = {
                "xG":            round(gf, 1),
                "xGA":           round(ga, 1),
                "npxG":          round(gf * 0.92, 1),   # stima: 92% gol da azione
                "scored":        gf,
                "missed":        ga,
                "played":        played,
                "xG_per_game":   round(gf / played, 3),
                "xGA_per_game":  round(ga / played, 3),
                "finishing_delta": 0.0,
                "defense_delta":   0.0,
                "source":        "standings_proxy",
            }
        return result

    def get_team_stats(self, competition_code: str, season: int = None) -> dict:
        """
        Ritorna dict {team_name_normalized: {xG, xGA, npxG, scored, missed, ...}}

        competition_code: "SA" | "PL" | "BL1" | "PD" | "FL1"
        season: anno di inizio stagione (2024 = stagione 2024/25). Default = corrente.
        """
        if season is None:
            season = datetime.now().year if datetime.now().month >= 7 else datetime.now().year - 1

        league = UNDERSTAT_LEAGUES.get(competition_code)
        if not league:
            print(f"  ⚠️  Campionato {competition_code} non disponibile su understat")
            return {}

        url = f"https://understat.com/league/{league}/{season}"
        cache_key = f"xg_{league}_{season}"
        print(f"  Scarico xG da understat ({league} {season}/{season+1})...")

        html = self._fetch_html(url, cache_key)
        if not html:
            return {}

        teams_raw = self._extract_json_var(html, "teamsData")
        if not teams_raw:
            print("  ⚠️  teamsData non trovato — provo FBref come fallback...")
            return self._fetch_via_fbref(competition_code)

        result = {}
        for team_id, team_data in teams_raw.items():
            name_raw = team_data.get("title", "")
            name = TEAM_NAME_MAP.get(name_raw, name_raw)

            history = team_data.get("history", [])
            if not history:
                continue

            # Aggrega stagionale
            xg    = sum(float(r.get("xG",  0)) for r in history)
            xga   = sum(float(r.get("xGA", 0)) for r in history)
            npxg  = sum(float(r.get("npxG",0)) for r in history)
            scored= sum(int(r.get("scored", 0)) for r in history)
            missed= sum(int(r.get("missed", 0)) for r in history)
            played= len(history)

            result[name] = {
                "xG":              round(xg,  2),
                "xGA":             round(xga, 2),
                "npxG":            round(npxg,2),
                "scored":          scored,
                "missed":          missed,
                "played":          played,
                "xG_per_game":     round(xg  / max(played,1), 3),
                "xGA_per_game":    round(xga / max(played,1), 3),
                # Overperformance: scored - xG (>0 = fortunata, <0 = sfortunata)
                "finishing_delta": round(scored - xg, 2),
                "defense_delta":   round(xga - missed, 2),
            }

        print(f"  ✓ xG caricati per {len(result)} squadre")
        return result

    def enrich_match_inputs(self, matches: list, competition_code: str,
                             season: int = None) -> list:
        """
        Arricchisce lista MatchInput con dati xG:
        sostituisce goals_scored/conceded_avg con xG_per_game (più predittivo).

        Modifica in-place e ritorna la lista.
        """
        xg_stats = self.get_team_stats(competition_code, season)
        if not xg_stats:
            print("  ⚠️  xG non disponibili — uso dati classifica esistenti")
            return matches

        enriched = 0
        for m in matches:
            h = xg_stats.get(m.home_team)
            a = xg_stats.get(m.away_team)

            if h:
                m.home_goals_scored_avg   = h["xG_per_game"]
                m.home_goals_conceded_avg = h["xGA_per_game"]
                enriched += 1

            if a:
                m.away_goals_scored_avg   = a["xG_per_game"]
                m.away_goals_conceded_avg = a["xGA_per_game"]

        print(f"  ✓ {enriched}/{len(matches)} partite arricchite con xG")
        return matches


# ── CLI TEST ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    fetcher = XGFetcher()
    stats = fetcher.get_team_stats("SA", 2024)
    if stats:
        print(f"\n{'─'*65}")
        print(f"{'Squadra':30} {'xG':>6} {'xGA':>6} {'xG/g':>6} {'xGA/g':>6} {'Fin Δ':>7}")
        print(f"{'─'*65}")
        for team, s in sorted(stats.items(), key=lambda x: -x[1]['xG']):
            print(f"{team:30} {s['xG']:6.1f} {s['xGA']:6.1f} "
                  f"{s['xG_per_game']:6.3f} {s['xGA_per_game']:6.3f} "
                  f"{s['finishing_delta']:+7.1f}")
