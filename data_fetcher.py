# © 2026 Sabino Gervasio · os.getenv("GMAIL_USER", "your@email.com") · ${GUMROAD_USERNAME}.gumroad.com
# Data: 2026-04-08 | Progetto: radiOOracle / SportsOracle_Ultra
# Tutti i diritti riservati — All rights reserved.
"""
data_fetcher.py — Fetching automatico dati calcistici
=====================================================
Fonte principale: football-data.org (API gratuita, 10 req/min)
  → chiave gratuita: https://www.football-data.org/client/register

Cosa scarica:
  - Partite della giornata corrente (o specifica)
  - Classifica + statistiche squadre (forma, gol medi)
  - Converte in MatchInput pronti per oracle_ultra

Uso:
  fetcher = FootballFetcher(api_key="TUO_KEY")
  matches = fetcher.get_matchday("SA", matchday=32)  # SA = Serie A

Campionati disponibili (tier gratuito):
  PL   = Premier League
  SA   = Serie A
  CL   = Champions League
  BL1  = Bundesliga
  PD   = La Liga
  FL1  = Ligue 1
  PPL  = Primeira Liga (Portogallo)
  DED  = Eredivisie (Olanda)
"""

import os
import sys
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass, asdict

sys.stdout.reconfigure(encoding="utf-8")

ROOT  = Path(__file__).parent
CACHE = ROOT / ".cache"
CACHE.mkdir(exist_ok=True)

BASE_URL = "https://api.football-data.org/v4"
CACHE_TTL_HOURS = 6  # ore prima di riscaricare la stessa risorsa

COMPETITIONS = {
    "SA":  "Serie A (Italia)",
    "PL":  "Premier League (Inghilterra)",
    "CL":  "Champions League",
    "BL1": "Bundesliga (Germania)",
    "PD":  "La Liga (Spagna)",
    "FL1": "Ligue 1 (Francia)",
    "PPL": "Primeira Liga (Portogallo)",
    "DED": "Eredivisie (Olanda)",
}

# Stadi noti (fallback se API non restituisce stadio)
TEAM_STADIUM_MAP = {
    "Inter Milan":          "San Siro",
    "AC Milan":             "San Siro",
    "Juventus FC":          "Allianz Stadium",
    "AS Roma":              "Olimpico Roma",
    "SS Lazio":             "Olimpico Roma",
    "SSC Napoli":           "Diego Armando Maradona",
    "Atalanta BC":          "Gewiss Stadium",
    "Arsenal FC":           "Emirates Stadium",
    "Liverpool FC":         "Anfield",
    "Manchester United FC": "Old Trafford",
    "Real Madrid CF":       "Santiago Bernabeu",
    "FC Barcelona":         "Camp Nou",
    "Borussia Dortmund":    "Signal Iduna Park",
}

# Media gol per campionato (fallback se stats squadra non disponibili)
LEAGUE_AVG_GOALS = {
    "SA": 1.28, "PL": 1.38, "CL": 1.42,
    "BL1": 1.56, "PD": 1.30, "FL1": 1.35,
}


class FootballFetcher:

    def __init__(self, api_key: str = ""):
        self.api_key = api_key.strip()
        self._demo_mode = not bool(self.api_key)
        if self._demo_mode:
            print("⚠️  Nessuna API key — modalità demo (dati simulati realistici)")

    # ── HTTP ──────────────────────────────────────────────────────────

    def _get(self, endpoint: str, cache_key: str = None) -> dict:
        """Fetch con cache su disco. Ritorna JSON come dict."""
        if cache_key:
            cache_file = CACHE / f"{cache_key}.json"
            if cache_file.exists():
                age = datetime.now() - datetime.fromtimestamp(cache_file.stat().st_mtime)
                if age < timedelta(hours=CACHE_TTL_HOURS):
                    with open(cache_file, encoding="utf-8") as f:
                        return json.load(f)

        url = f"{BASE_URL}{endpoint}"
        req = urllib.request.Request(url)
        req.add_header("X-Auth-Token", self.api_key)
        req.add_header("Accept", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if cache_key:
                    with open(CACHE / f"{cache_key}.json", "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                return data
        except urllib.error.HTTPError as e:
            if e.code == 429:
                print("  Rate limit API (10 req/min) — attendo 60s...")
                time.sleep(62)
                return self._get(endpoint, cache_key)
            raise

    # ── CURRENT MATCHDAY ─────────────────────────────────────────────

    def get_current_matchday(self, competition: str) -> int:
        """Restituisce il numero della giornata corrente."""
        if self._demo_mode:
            return _demo_current_matchday(competition)
        data = self._get(f"/competitions/{competition}", f"comp_{competition}")
        return data.get("currentSeason", {}).get("currentMatchday", 1)

    # ── STANDINGS ─────────────────────────────────────────────────────

    def get_standings(self, competition: str) -> dict:
        """
        Restituisce dict {team_name: {rank, played, won, drawn, lost, gf, ga, points}}.
        """
        if self._demo_mode:
            return _demo_standings(competition)
        data = self._get(f"/competitions/{competition}/standings", f"standings_{competition}")
        result = {}
        for group in data.get("standings", []):
            if group.get("type") == "TOTAL":
                for row in group.get("table", []):
                    name = row["team"]["name"]
                    result[name] = {
                        "rank":   row["position"],
                        "played": row["playedGames"],
                        "won":    row["won"],
                        "drawn":  row["draw"],
                        "lost":   row["lost"],
                        "gf":     row["goalsFor"],
                        "ga":     row["goalsAgainst"],
                        "points": row["points"],
                    }
        return result

    def _compute_team_stats(self, standings: dict) -> dict:
        """
        Calcola statistiche derivate da classifica:
          - goals_scored_avg
          - goals_conceded_avg
          - form_score (win rate normalizzato)
        """
        stats = {}
        for name, s in standings.items():
            played = max(s["played"], 1)
            stats[name] = {
                "goals_scored_avg":   round(s["gf"] / played, 2),
                "goals_conceded_avg": round(s["ga"] / played, 2),
                "form_score":         round(s["won"] / played, 2),
                "rank":               s["rank"],
            }
        return stats

    # ── MATCHES ───────────────────────────────────────────────────────

    def get_matches(self, competition: str, matchday: int) -> list[dict]:
        """Restituisce lista partite raw dalla API."""
        if self._demo_mode:
            return _demo_matches(competition, matchday)
        data = self._get(
            f"/competitions/{competition}/matches?matchday={matchday}",
            f"matches_{competition}_md{matchday}"
        )
        return data.get("matches", [])

    # ── CONVERSIONE → MatchInput ──────────────────────────────────────

    def get_matchday(self, competition: str, matchday: int = None) -> list:
        """
        Entry point principale.
        Ritorna lista di MatchInput pronti per oracle_ultra.analyze_batch().
        """
        from oracle_ultra import MatchInput

        if matchday is None:
            matchday = self.get_current_matchday(competition)
            print(f"  Giornata corrente: {matchday}")

        print(f"  Scarico partite {competition} GG{matchday}...")
        raw_matches = self.get_matches(competition, matchday)

        print(f"  Scarico classifica {competition}...")
        standings = self.get_standings(competition)
        team_stats = self._compute_team_stats(standings)

        league_avg = LEAGUE_AVG_GOALS.get(competition, 1.35)
        match_inputs = []

        for i, m in enumerate(raw_matches):
            status = m.get("status", "")
            if status in ("FINISHED", "IN_PLAY", "PAUSED"):
                continue  # salta partite già giocate

            home_name = m.get("homeTeam", {}).get("name", f"Team{i*2+1}")
            away_name = m.get("awayTeam", {}).get("name", f"Team{i*2+2}")
            match_date = m.get("utcDate", "")[:10]
            match_id   = f"{competition}_{matchday}_{i+1:02d}"

            # Stats squadre (da classifica; fallback a media campionato)
            h = team_stats.get(home_name, {})
            a = team_stats.get(away_name, {})

            mi = MatchInput(
                match_id    = match_id,
                home_team   = home_name,
                away_team   = away_name,
                competition = competition,
                match_date  = match_date,

                home_goals_scored_avg   = h.get("goals_scored_avg",   league_avg),
                home_goals_conceded_avg = h.get("goals_conceded_avg",  league_avg),
                away_goals_scored_avg   = a.get("goals_scored_avg",   league_avg),
                away_goals_conceded_avg = a.get("goals_conceded_avg",  league_avg),

                home_form        = h.get("form_score", 0.5),
                away_form        = a.get("form_score", 0.5),
                h2h_home_winrate = 0.5,  # H2H non disponibile nel piano gratuito

                home_table_rank  = h.get("rank", 10),
                away_table_rank  = a.get("rank", 10),

                stadium_name     = TEAM_STADIUM_MAP.get(home_name, ""),
            )
            match_inputs.append(mi)

        print(f"  {len(match_inputs)} partite pronte per analisi")
        return match_inputs, matchday


# ── DEMO DATA (senza API key) ──────────────────────────────────────────

def _demo_current_matchday(competition: str) -> int:
    defaults = {"SA": 32, "PL": 33, "CL": "QF", "BL1": 30, "PD": 31}
    v = defaults.get(competition, 30)
    return v if isinstance(v, int) else 1


def _demo_matches(competition: str, matchday: int) -> list:
    """Partite realistiche demo per ogni campionato (dati di esempio stagione 2024/25)."""
    fixtures = {
        "SA": [
            {"homeTeam": {"name": "Inter Milan"},  "awayTeam": {"name": "AC Milan"},       "utcDate": "2025-04-12", "status": "SCHEDULED"},
            {"homeTeam": {"name": "SSC Napoli"},   "awayTeam": {"name": "Atalanta BC"},     "utcDate": "2025-04-12", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Juventus FC"},  "awayTeam": {"name": "AS Roma"},         "utcDate": "2025-04-13", "status": "SCHEDULED"},
            {"homeTeam": {"name": "SS Lazio"},     "awayTeam": {"name": "Fiorentina"},      "utcDate": "2025-04-13", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Bologna FC"},   "awayTeam": {"name": "Torino FC"},       "utcDate": "2025-04-14", "status": "SCHEDULED"},
        ],
        "PL": [
            {"homeTeam": {"name": "Arsenal FC"},          "awayTeam": {"name": "Chelsea FC"},         "utcDate": "2025-04-12", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Liverpool FC"},        "awayTeam": {"name": "Manchester City FC"}, "utcDate": "2025-04-13", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Manchester United FC"},"awayTeam": {"name": "Tottenham Hotspur FC"},"utcDate": "2025-04-13", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Newcastle United FC"}, "awayTeam": {"name": "Aston Villa FC"},     "utcDate": "2025-04-14", "status": "SCHEDULED"},
        ],
        "CL": [
            {"homeTeam": {"name": "Real Madrid CF"},  "awayTeam": {"name": "Arsenal FC"},       "utcDate": "2025-04-15", "status": "SCHEDULED"},
            {"homeTeam": {"name": "FC Barcelona"},    "awayTeam": {"name": "Borussia Dortmund"},"utcDate": "2025-04-16", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Bayern München"},  "awayTeam": {"name": "Inter Milan"},      "utcDate": "2025-04-15", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Paris Saint-Germain FC"},"awayTeam": {"name": "Liverpool FC"},"utcDate": "2025-04-16", "status": "SCHEDULED"},
        ],
        "BL1": [
            {"homeTeam": {"name": "FC Bayern München"},     "awayTeam": {"name": "Borussia Dortmund"}, "utcDate": "2025-04-12", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Bayer 04 Leverkusen"},   "awayTeam": {"name": "RB Leipzig"},        "utcDate": "2025-04-12", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Eintracht Frankfurt"},   "awayTeam": {"name": "VfB Stuttgart"},     "utcDate": "2025-04-13", "status": "SCHEDULED"},
        ],
        "PD": [
            {"homeTeam": {"name": "FC Barcelona"},      "awayTeam": {"name": "Real Madrid CF"},      "utcDate": "2025-04-26", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Atletico de Madrid"},"awayTeam": {"name": "Sevilla FC"},          "utcDate": "2025-04-26", "status": "SCHEDULED"},
            {"homeTeam": {"name": "Real Sociedad"},     "awayTeam": {"name": "Athletic Club Bilbao"},"utcDate": "2025-04-27", "status": "SCHEDULED"},
        ],
    }
    return fixtures.get(competition, fixtures["SA"])


def _demo_standings(competition: str) -> dict:
    """Classifica demo realistica."""
    data = {
        "SA": {
            "Inter Milan":  {"rank":1,"played":30,"won":22,"drawn":5,"lost":3,"gf":68,"ga":22,"points":71},
            "SSC Napoli":   {"rank":2,"played":30,"won":18,"drawn":7,"lost":5,"gf":58,"ga":32,"points":61},
            "Atalanta BC":  {"rank":3,"played":30,"won":19,"drawn":3,"lost":8,"gf":65,"ga":40,"points":60},
            "Juventus FC":  {"rank":4,"played":30,"won":17,"drawn":7,"lost":6,"gf":48,"ga":30,"points":58},
            "AC Milan":     {"rank":5,"played":30,"won":15,"drawn":8,"lost":7,"gf":52,"ga":38,"points":53},
            "AS Roma":      {"rank":6,"played":30,"won":14,"drawn":7,"lost":9,"gf":50,"ga":44,"points":49},
            "SS Lazio":     {"rank":7,"played":30,"won":13,"drawn":8,"lost":9,"gf":48,"ga":43,"points":47},
            "Fiorentina":   {"rank":8,"played":30,"won":12,"drawn":9,"lost":9,"gf":46,"ga":42,"points":45},
            "Bologna FC":   {"rank":9,"played":30,"won":12,"drawn":7,"lost":11,"gf":44,"ga":44,"points":43},
            "Torino FC":    {"rank":10,"played":30,"won":10,"drawn":10,"lost":10,"gf":38,"ga":40,"points":40},
        },
        "PL": {
            "Liverpool FC":         {"rank":1,"played":32,"won":24,"drawn":5,"lost":3,"gf":78,"ga":32,"points":77},
            "Arsenal FC":           {"rank":2,"played":32,"won":21,"drawn":7,"lost":4,"gf":68,"ga":28,"points":70},
            "Nottingham Forest":    {"rank":3,"played":32,"won":18,"drawn":6,"lost":8,"gf":52,"ga":34,"points":60},
            "Chelsea FC":           {"rank":4,"played":32,"won":17,"drawn":7,"lost":8,"gf":64,"ga":48,"points":58},
            "Manchester City FC":   {"rank":5,"played":32,"won":17,"drawn":5,"lost":10,"gf":58,"ga":44,"points":56},
            "Tottenham Hotspur FC": {"rank":6,"played":32,"won":16,"drawn":6,"lost":10,"gf":60,"ga":52,"points":54},
            "Aston Villa FC":       {"rank":7,"played":32,"won":14,"drawn":8,"lost":10,"gf":54,"ga":50,"points":50},
            "Newcastle United FC":  {"rank":8,"played":32,"won":13,"drawn":8,"lost":11,"gf":52,"ga":50,"points":47},
            "Manchester United FC": {"rank":14,"played":32,"won":10,"drawn":6,"lost":16,"gf":38,"ga":56,"points":36},
        },
        "CL": {
            "Real Madrid CF":           {"rank":1,"played":8,"won":6,"drawn":1,"lost":1,"gf":22,"ga":8,"points":19},
            "FC Barcelona":             {"rank":2,"played":8,"won":6,"drawn":0,"lost":2,"gf":24,"ga":10,"points":18},
            "Bayern München":           {"rank":3,"played":8,"won":5,"drawn":2,"lost":1,"gf":18,"ga":10,"points":17},
            "Liverpool FC":             {"rank":4,"played":8,"won":5,"drawn":1,"lost":2,"gf":20,"ga":12,"points":16},
            "Arsenal FC":               {"rank":5,"played":8,"won":4,"drawn":3,"lost":1,"gf":14,"ga":8,"points":15},
            "Inter Milan":              {"rank":6,"played":8,"won":4,"drawn":2,"lost":2,"gf":16,"ga":12,"points":14},
            "Borussia Dortmund":        {"rank":7,"played":8,"won":4,"drawn":1,"lost":3,"gf":14,"ga":14,"points":13},
            "Paris Saint-Germain FC":   {"rank":8,"played":8,"won":3,"drawn":2,"lost":3,"gf":12,"ga":12,"points":11},
        },
        "BL1": {
            "FC Bayern München":    {"rank":1,"played":28,"won":18,"drawn":4,"lost":6,"gf":68,"ga":34,"points":58},
            "Bayer 04 Leverkusen":  {"rank":2,"played":28,"won":17,"drawn":5,"lost":6,"gf":62,"ga":36,"points":56},
            "RB Leipzig":           {"rank":3,"played":28,"won":16,"drawn":5,"lost":7,"gf":58,"ga":38,"points":53},
            "Borussia Dortmund":    {"rank":4,"played":28,"won":15,"drawn":4,"lost":9,"gf":56,"ga":44,"points":49},
            "Eintracht Frankfurt":  {"rank":5,"played":28,"won":14,"drawn":6,"lost":8,"gf":52,"ga":42,"points":48},
            "VfB Stuttgart":        {"rank":6,"played":28,"won":13,"drawn":7,"lost":8,"gf":50,"ga":44,"points":46},
        },
        "PD": {
            "FC Barcelona":         {"rank":1,"played":30,"won":20,"drawn":6,"lost":4,"gf":72,"ga":34,"points":66},
            "Real Madrid CF":       {"rank":2,"played":30,"won":19,"drawn":5,"lost":6,"gf":68,"ga":36,"points":62},
            "Atletico de Madrid":   {"rank":3,"played":30,"won":18,"drawn":5,"lost":7,"gf":58,"ga":32,"points":59},
            "Athletic Club Bilbao": {"rank":4,"played":30,"won":14,"drawn":8,"lost":8,"gf":48,"ga":38,"points":50},
            "Real Sociedad":        {"rank":5,"played":30,"won":13,"drawn":7,"lost":10,"gf":44,"ga":42,"points":46},
            "Sevilla FC":           {"rank":10,"played":30,"won":10,"drawn":7,"lost":13,"gf":38,"ga":52,"points":37},
        },
    }
    return data.get(competition, data["SA"])


# ── CLI TEST ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("Test data_fetcher (modalità demo senza API key)\n")
    fetcher = FootballFetcher()
    inputs, md = fetcher.get_matchday("SA")
    print(f"\nGiornata {md} — {len(inputs)} partite:\n")
    for mi in inputs:
        print(f"  {mi.home_team:30} vs {mi.away_team:30}  [{mi.match_date}]")
        print(f"    Gol medi casa: {mi.home_goals_scored_avg:.2f}/{mi.home_goals_conceded_avg:.2f}  "
              f"forma: {mi.home_form:.0%}  rank #{mi.home_table_rank}")
        print(f"    Gol medi away: {mi.away_goals_scored_avg:.2f}/{mi.away_goals_conceded_avg:.2f}  "
              f"forma: {mi.away_form:.0%}  rank #{mi.away_table_rank}")
