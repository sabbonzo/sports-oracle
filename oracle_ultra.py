# © 2026 Sabino Gervasio · os.getenv("GMAIL_USER", "your@email.com") · ${GUMROAD_USERNAME}.gumroad.com
# Data: 2026-04-07 | Progetto: radiOOracle / SportsOracle_Ultra
# Tutti i diritti riservati — All rights reserved.
"""
oracle_ultra.py — Sports Oracle Ultra: Orchestratore Principale
================================================================
Pipeline completa di analisi e schedulazione scommesse calcistiche.

FLUSSO DI ESECUZIONE:
  1. Carica configurazione tier utente (Basic / Pro / Ultra)
  2. Per ogni partita nella lista:
     a. Calcola probabilità base (Poisson + form + H2H + classifica)
     b. Applica fattore stadio (prossimità, folla, tifosi ospiti)
     c. Applica fattore emotivo (notizie, eventi manuali)
     d. Aggiusta pesi con configurazione utente (solo Pro/Ultra)
     e. Genera segnale Complemento a 1 (se applicabile)
  3. Gaussian Scheduler: seleziona N//2 partite da giocare
  4. Genera report completo con spiegazione narrativa (AI Orchestrator)

MODULI INTEGRATI:
  ├── variables/weights_config.py    → pesi configurabili per tier
  ├── variables/stadium_factor.py    → fattore stadio/tifoseria
  ├── variables/emotional_factor.py  → fattore emotivo giocatori/squadra
  ├── variables/complemento_uno.py   → logica assicurativa anti-favorito
  ├── variables/gauss_scheduler.py   → schedulazione con campana di Gauss
  └── ai_engine/orchestrator.py      → narrazione AI + analisi mercato

TIERS:
  Basic:  pesi fissi, no complemento, report testuale
  Pro:    pesi ±30%, complemento ON, doppie ON, report AI
  Ultra:  pesi liberi 0–5×, eventi emotivi manuali, Kelly stake, backtesting
"""

import os
import sys
import json
import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# Setup path
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "AutoProcessor"))

from variables.weights_config    import get_weights, get_registry_for_ui
from variables.stadium_factor    import compute_stadium_score, STADIUM_DB
from variables.emotional_factor  import (compute_emotional_score, apply_emotional_boost,
                                          emotional_report, EmotionalScore)
from variables.complemento_uno   import (compute_complemento, screen_batch,
                                          MatchProbabilities)
from variables.gauss_scheduler   import schedule_bets, BetCandidate as GaussBetCandidate

sys.stdout.reconfigure(encoding="utf-8")


# ── STRUTTURE DATI ────────────────────────────────────────────────────

@dataclass
class MatchInput:
    """Input completo per l'analisi di una singola partita."""
    match_id:       str
    home_team:      str
    away_team:      str
    competition:    str
    match_date:     str

    # Statistiche base (richieste per calcolo Poisson)
    home_goals_scored_avg:   float    # media gol fatti in casa (ultimi 10)
    home_goals_conceded_avg: float    # media gol subiti in casa
    away_goals_scored_avg:   float    # media gol fatti in trasferta
    away_goals_conceded_avg: float    # media gol subiti in trasferta

    # Form recente (0.0 – 1.0, normalizzato)
    home_form:       float = 0.5      # 1.0 = 5W, 0.0 = 5L
    away_form:       float = 0.5

    # Head to Head (0.0 – 1.0)
    h2h_home_winrate: float = 0.5     # % vittorie casa nei precedenti

    # Classifica
    home_table_rank: int = 10         # posizione in classifica (1=primo)
    away_table_rank: int = 10

    # Stadio
    stadium_name:         str = ""
    away_city_lat:        float = 0.0
    away_city_lon:        float = 0.0
    away_club_members:    int = 0
    is_derby:             bool = False
    expected_attendance:  Optional[float] = None

    # Emotivo
    home_key_players:    list = field(default_factory=list)
    away_key_players:    list = field(default_factory=list)
    manual_emotional:    list = field(default_factory=list)

    # Quote bookmaker (opzionali, per calcolo edge)
    bookie_home_odds:  Optional[float] = None
    bookie_draw_odds:  Optional[float] = None
    bookie_away_odds:  Optional[float] = None


@dataclass
class MatchAnalysis:
    """Risultato completo dell'analisi di una partita."""
    match:          MatchInput
    prob_home:      float
    prob_draw:      float
    prob_away:      float
    confidence:     float           # probabilità dell'outcome più probabile
    best_outcome:   str             # "home" | "draw" | "away"
    stadium_score:  dict
    emotional_score: EmotionalScore
    complemento:    Optional[object] = None
    weights_used:   dict = field(default_factory=dict)
    narrative:      str = ""        # spiegazione AI (Pro/Ultra)
    score_breakdown: dict = field(default_factory=dict)


# ── MODELLO POISSON SEMPLIFICATO ─────────────────────────────────────

def _poisson_pmf(k: int, lam: float) -> float:
    """P(X=k) distribuzione di Poisson."""
    import math
    return (lam ** k) * (math.exp(-lam)) / math.factorial(k)


def poisson_probabilities(
    home_attack: float, home_defense: float,
    away_attack: float, away_defense: float,
    league_avg_goals: float = 1.35,
    max_goals: int = 6
) -> tuple[float, float, float]:
    """
    Calcola P(home win), P(draw), P(away win) via Poisson bivariate.

    home_attack:  media gol fatti casa / media campionato
    home_defense: media gol subiti casa / media campionato
    (similarmente per away)
    """
    lam_home = home_attack * away_defense * league_avg_goals
    lam_away = away_attack * home_defense * league_avg_goals

    home_win = draw = away_win = 0.0
    for i in range(max_goals + 1):
        for j in range(max_goals + 1):
            p = _poisson_pmf(i, lam_home) * _poisson_pmf(j, lam_away)
            if i > j:
                home_win += p
            elif i == j:
                draw += p
            else:
                away_win += p

    total = home_win + draw + away_win
    return home_win/total, draw/total, away_win/total


def compute_base_probabilities(match: MatchInput, weights: dict) -> dict:
    """
    Combina Poisson + form + H2H + classifica con i pesi configurati.
    Returns: {"home": float, "draw": float, "away": float, "breakdown": dict}
    """
    # Normalizza per media campionato (assumiamo 2.7 gol/partita, 1.35 per squadra)
    league_avg = 1.35
    home_att = match.home_goals_scored_avg / league_avg
    home_def = match.home_goals_conceded_avg / league_avg
    away_att = match.away_goals_scored_avg / league_avg
    away_def = match.away_goals_conceded_avg / league_avg

    # Probabilità Poisson
    ph, pd, pa = poisson_probabilities(home_att, home_def, away_att, away_def)

    # Fattore form (aggiusta prob in base alla forma recente)
    form_adj = (match.home_form - match.away_form) * weights.get("form_recente", 0.20)
    ph += form_adj
    pa -= form_adj

    # Fattore H2H
    h2h_adj = (match.h2h_home_winrate - 0.5) * weights.get("head_to_head", 0.12)
    ph += h2h_adj
    pa -= h2h_adj

    # Fattore classifica (normalizzato: rank 1=migliore, 20=peggiore → converti a 0-1)
    rank_diff = (match.away_table_rank - match.home_table_rank) / 20.0
    rank_adj  = rank_diff * weights.get("posizione_classifica", 0.10)
    ph += rank_adj
    pa -= rank_adj * 0.6

    # Fattore casa fisso
    casa_bonus = 0.05 * weights.get("fattore_casa", 0.10)
    ph += casa_bonus

    # Clamp a 0 ed normalizza
    ph = max(0.01, ph)
    pd = max(0.01, pd)
    pa = max(0.01, pa)
    total = ph + pd + pa
    ph, pd, pa = ph/total, pd/total, pa/total

    return {
        "home": round(ph, 4),
        "draw": round(pd, 4),
        "away": round(pa, 4),
        "breakdown": {
            "poisson_base":   {"home": round(ph, 4), "away": round(pa, 4)},
            "form_adj":       round(form_adj, 4),
            "h2h_adj":        round(h2h_adj, 4),
            "rank_adj":       round(rank_adj, 4),
        }
    }


# ── ORCHESTRATORE PRINCIPALE ─────────────────────────────────────────

class OracleUltra:

    def __init__(self, tier: str = "pro", user_weight_overrides: dict = None,
                 use_ai_narrative: bool = False, use_web_search: bool = False):
        """
        Args:
            tier:                  "basic" | "pro" | "ultra"
            user_weight_overrides: moltiplicatori pesi custom {"variabile": 1.5, ...}
            use_ai_narrative:      genera spiegazione testuale AI (richiede API key)
            use_web_search:        ricerca notizie emotivi online
        """
        self.tier             = tier
        self.weights          = get_weights(tier, user_weight_overrides)
        self.use_ai           = use_ai_narrative
        self.use_web          = use_web_search
        self._ai_available    = False

        if use_ai_narrative:
            try:
                from ai_engine.orchestrator import ask as ai_ask
                self._ai_ask   = ai_ask
                self._ai_available = True
            except Exception:
                pass

    def analyze_match(self, match: MatchInput) -> MatchAnalysis:
        """Analisi completa di una singola partita."""

        # 1. Probabilità base (Poisson + pesi)
        base = compute_base_probabilities(match, self.weights)
        ph, pd, pa = base["home"], base["draw"], base["away"]

        # 2. Fattore stadio
        stadium_score = {}
        if match.stadium_name and match.stadium_name in STADIUM_DB:
            stadium_score = compute_stadium_score(
                home_stadium_name=match.stadium_name,
                away_club_members=match.away_club_members,
                away_city_lat=match.away_city_lat,
                away_city_lon=match.away_city_lon,
                expected_attendance_pct=match.expected_attendance,
                is_derby=match.is_derby,
                competition=match.competition.lower()
            )
            # Applica stadium composite come boost home (già 0-1)
            cs = stadium_score.get("composite_score", 0.5)
            stadium_adj = (cs - 0.5) * self.weights.get("prossimita_stadio", 0.05) * 2
            ph += stadium_adj
            pa -= stadium_adj * 0.5
            # Normalizza
            total = ph + pd + pa
            ph, pd, pa = ph/total, pd/total, pa/total

        # 3. Fattore emotivo
        emotional = compute_emotional_score(
            home_team=match.home_team,
            away_team=match.away_team,
            home_players=match.home_key_players,
            away_players=match.away_key_players,
            manual_events=match.manual_emotional,
            use_web_search=self.use_web and self.tier in ("pro", "ultra"),
        )
        if emotional.has_signal:
            ph, pd, pa = apply_emotional_boost(ph, pd, pa, emotional)

        # 4. Best outcome
        probs = {"home": ph, "draw": pd, "away": pa}
        best  = max(probs, key=probs.get)

        analysis = MatchAnalysis(
            match=match,
            prob_home=round(ph, 4),
            prob_draw=round(pd, 4),
            prob_away=round(pa, 4),
            confidence=round(probs[best], 4),
            best_outcome=best,
            stadium_score=stadium_score,
            emotional_score=emotional,
            weights_used=self.weights,
            score_breakdown=base["breakdown"],
        )

        # 5. Complemento a 1 (Pro/Ultra)
        if self.tier in ("pro", "ultra"):
            match_probs = MatchProbabilities(
                home_win=ph, draw=pd, away_win=pa,
                home_team=match.home_team, away_team=match.away_team,
                competition=match.competition, match_date=match.match_date
            )
            analysis.complemento = compute_complemento(
                match_probs,
                bookie_home_odds=match.bookie_home_odds,
                bookie_away_odds=match.bookie_away_odds,
                tier=self.tier
            )

        # 6. Narrazione AI (opzionale)
        if self.use_ai and self._ai_available:
            try:
                prompt = (
                    f"Spiega in 3 frasi perché {match.home_team} vs {match.away_team} "
                    f"ha probabilità {ph:.0%}/{pd:.0%}/{pa:.0%}. "
                    f"Focus su: forma recente, stadio ({match.stadium_name}), fattori emotivi. "
                    f"Linguaggio: italiano, diretto, da analista calcistico."
                )
                result = self._ai_ask(prompt, max_tokens=200, prefer="gemini")
                analysis.narrative = result.text
            except Exception as e:
                analysis.narrative = f"[AI non disponibile: {e}]"

        return analysis

    def analyze_batch(self, matches: list[MatchInput]) -> dict:
        """
        Analizza un batch di partite e applica Gaussian Scheduler.

        Returns:
            {
              "analyses":    [MatchAnalysis],
              "schedule":    dict da gauss_scheduler.schedule_bets(),
              "complementi": [ComplementoSignal],
              "report":      str
            }
        """
        analyses = []
        for m in matches:
            analyses.append(self.analyze_match(m))

        # Prepara candidati per Gauss Scheduler
        gauss_candidates = []
        complemento_signals = []

        for a in analyses:
            outcome_label = a.best_outcome
            if a.confidence >= 0.55:
                bookie = {
                    "home": a.match.bookie_home_odds,
                    "draw": a.match.bookie_draw_odds,
                    "away": a.match.bookie_away_odds,
                }.get(outcome_label)

                gc = GaussBetCandidate(
                    match_id=a.match.match_id,
                    home_team=a.match.home_team,
                    away_team=a.match.away_team,
                    competition=a.match.competition,
                    match_date=a.match.match_date,
                    outcome=outcome_label,
                    confidence=a.confidence,
                    fair_odds=1.0 / a.confidence,
                    bookie_odds=bookie,
                )
                gauss_candidates.append(gc)

            if a.complemento and a.complemento.play:
                complemento_signals.append(a.complemento)

        # Gauss Scheduler — passa il totale studiato (non solo gli eligibili)
        schedule = schedule_bets(
            gauss_candidates,
            bankroll=100.0,
            tier=self.tier,
            allow_doubles=(self.tier in ("pro", "ultra")),
            n_total_studied=len(analyses),
        )

        report = self._build_report(analyses, schedule, complemento_signals)

        return {
            "analyses":    analyses,
            "schedule":    schedule,
            "complementi": complemento_signals,
            "report":      report,
        }

    def _build_report(self, analyses: list[MatchAnalysis], schedule: dict, complementi: list) -> str:
        lines = [
            "=" * 65,
            f"SPORTS ORACLE ULTRA — Report Analisi",
            f"Tier: {self.tier.upper()} | Partite: {len(analyses)}",
            "=" * 65,
        ]

        for a in analyses:
            m = a.match
            outcome_team = {
                "home": m.home_team, "draw": "PAREGGIO", "away": m.away_team
            }[a.best_outcome]

            lines.append(f"\n{'─'*65}")
            lines.append(f"  {m.home_team:20} vs {m.away_team:20} [{m.competition}]")
            lines.append(f"  {m.match_date}  |  ID: {m.match_id}")
            lines.append(f"  Probabilità:  🏠{a.prob_home:.0%}  —  X:{a.prob_draw:.0%}  —  ✈️{a.prob_away:.0%}")
            lines.append(f"  Pronostico:   ► {outcome_team} ({a.confidence:.0%} confidenza)")

            if a.stadium_score:
                cs = a.stadium_score.get("composite_score", "N/A")
                lines.append(f"  Stadio score: {cs} | {' | '.join(a.stadium_score.get('notes', []))}")

            if a.emotional_score.has_signal:
                lines.append(f"  Emotivo:      🏠+{a.emotional_score.home_boost:.0%}  ✈️+{a.emotional_score.away_boost:.0%}")

            if a.complemento and a.complemento.prob_outcome >= 0.10:
                c = a.complemento
                play_str = f"✅ GIOCA" if c.play else "❌ skip"
                lines.append(f"  Complemento:  {c.outcome.upper()} vince ({c.prob_outcome:.0%}) @ {c.bookie_odds or 'N/A'} → {play_str}")

            if a.narrative:
                lines.append(f"  AI:           {a.narrative[:120]}...")

        lines.append(f"\n{'='*65}")
        lines.append("GAUSSIAN SCHEDULER")
        lines.append(schedule.get("report", "").split("\n")[0])
        lines.append(f"Partite da giocare: {len(schedule.get('selected', []))}")
        for s in schedule.get("selected", []):
            lines.append(f"  {s.describe()}")

        if complementi:
            lines.append(f"\nCOMPLEMENTI DA GIOCARE: {len(complementi)}")
            for c in complementi:
                d = c.to_dict()
                lines.append(f"  {d['match']:35} {d['scommessa']:20} {d['quota_bookie']:>6} {d['GIOCA']}")

        lines.append("=" * 65)
        return "\n".join(lines)

    def get_ui_config(self) -> dict:
        """Restituisce configurazione per il cruscotto UI."""
        return {
            "tier":      self.tier,
            "variables": get_registry_for_ui(self.tier),
            "weights":   self.weights,
        }


# ── DEMO ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 65)
    print("SPORTS ORACLE ULTRA — Demo Completa")
    print("=" * 65)

    oracle = OracleUltra(
        tier="pro",
        user_weight_overrides={"fattore_emotivo_giocatore": 2.0},
        use_ai_narrative=False,   # metti True se hai API key configurata
        use_web_search=False      # metti True per ricerca notizie live
    )

    # 9 partite da analizzare
    matches = [
        MatchInput(
            match_id="SER_2025_001",
            home_team="Inter", away_team="Salernitana",
            competition="Serie A", match_date="2025-04-12",
            home_goals_scored_avg=2.1, home_goals_conceded_avg=0.8,
            away_goals_scored_avg=0.9, away_goals_conceded_avg=1.9,
            home_form=0.85, away_form=0.20,
            h2h_home_winrate=0.72,
            home_table_rank=1, away_table_rank=19,
            stadium_name="San Siro",
            away_city_lat=40.68, away_city_lon=14.77,
            away_club_members=20_000,
            home_key_players=["Lautaro Martinez"],
            manual_emotional=[{
                "entity": "Lautaro Martinez", "side": "home", "is_player": True,
                "boost": 0.15, "note": "Partita del record: 100° gol in Serie A"
            }],
            bookie_home_odds=1.25, bookie_draw_odds=6.50, bookie_away_odds=11.00,
        ),
        MatchInput(
            match_id="SER_2025_002",
            home_team="Milan", away_team="Juventus",
            competition="Serie A", match_date="2025-04-13",
            home_goals_scored_avg=1.5, home_goals_conceded_avg=1.1,
            away_goals_scored_avg=1.6, away_goals_conceded_avg=0.9,
            home_form=0.55, away_form=0.65,
            h2h_home_winrate=0.42,
            home_table_rank=4, away_table_rank=3,
            stadium_name="San Siro",
            away_city_lat=45.11, away_city_lon=7.64,
            away_club_members=115_000,
            bookie_home_odds=2.50, bookie_draw_odds=3.20, bookie_away_odds=2.80,
        ),
        MatchInput(
            match_id="UCL_2025_001",
            home_team="Real Madrid", away_team="Manchester City",
            competition="champions", match_date="2025-04-15",
            home_goals_scored_avg=2.3, home_goals_conceded_avg=0.9,
            away_goals_scored_avg=2.1, away_goals_conceded_avg=1.0,
            home_form=0.80, away_form=0.75,
            h2h_home_winrate=0.55,
            home_table_rank=1, away_table_rank=1,
            stadium_name="Santiago Bernabeu",
            away_city_lat=53.48, away_city_lon=-2.24,
            away_club_members=200_000,
            is_derby=False,
            manual_emotional=[{
                "entity": "Real Madrid", "side": "home", "is_player": False,
                "boost": 0.10, "note": "Rivincita eliminazione 2024 (stesso avversario)"
            }],
            bookie_home_odds=2.20, bookie_draw_odds=3.60, bookie_away_odds=3.10,
        ),
        MatchInput(
            match_id="SER_2025_003",
            home_team="Napoli", away_team="Atalanta",
            competition="Serie A", match_date="2025-04-13",
            home_goals_scored_avg=1.8, home_goals_conceded_avg=1.0,
            away_goals_scored_avg=2.0, away_goals_conceded_avg=0.8,
            home_form=0.60, away_form=0.78,
            h2h_home_winrate=0.48,
            home_table_rank=5, away_table_rank=2,
            bookie_home_odds=2.80, bookie_draw_odds=3.10, bookie_away_odds=2.50,
        ),
        MatchInput(
            match_id="PL_2025_001",
            home_team="Arsenal", away_team="Chelsea",
            competition="Premier", match_date="2025-04-12",
            home_goals_scored_avg=2.0, home_goals_conceded_avg=0.7,
            away_goals_scored_avg=1.6, away_goals_conceded_avg=1.1,
            home_form=0.75, away_form=0.58,
            h2h_home_winrate=0.50,
            home_table_rank=2, away_table_rank=6,
            stadium_name="Old Trafford",  # demo: riusa stadio noto
            bookie_home_odds=1.90, bookie_draw_odds=3.50, bookie_away_odds=4.20,
        ),
        MatchInput(
            match_id="LL_2025_001",
            home_team="Barcellona", away_team="Atletico Madrid",
            competition="La Liga", match_date="2025-04-14",
            home_goals_scored_avg=2.4, home_goals_conceded_avg=0.8,
            away_goals_scored_avg=1.4, away_goals_conceded_avg=0.9,
            home_form=0.82, away_form=0.68,
            h2h_home_winrate=0.60,
            home_table_rank=1, away_table_rank=3,
            bookie_home_odds=1.65, bookie_draw_odds=3.80, bookie_away_odds=5.50,
        ),
        MatchInput(
            match_id="BL_2025_001",
            home_team="Bayern Monaco", away_team="Bayer Leverkusen",
            competition="Bundesliga", match_date="2025-04-12",
            home_goals_scored_avg=2.6, home_goals_conceded_avg=0.9,
            away_goals_scored_avg=2.0, away_goals_conceded_avg=0.7,
            home_form=0.78, away_form=0.80,
            h2h_home_winrate=0.62,
            home_table_rank=2, away_table_rank=1,
            bookie_home_odds=2.00, bookie_draw_odds=3.80, bookie_away_odds=3.50,
        ),
        MatchInput(
            match_id="SER_2025_004",
            home_team="Fiorentina", away_team="Roma",
            competition="Serie A", match_date="2025-04-13",
            home_goals_scored_avg=1.4, home_goals_conceded_avg=1.2,
            away_goals_scored_avg=1.3, away_goals_conceded_avg=1.3,
            home_form=0.52, away_form=0.48,
            h2h_home_winrate=0.44,
            home_table_rank=8, away_table_rank=9,
            bookie_home_odds=2.90, bookie_draw_odds=3.10, bookie_away_odds=2.70,
        ),
        MatchInput(
            match_id="SER_2025_005",
            home_team="Lazio", away_team="Bologna",
            competition="Serie A", match_date="2025-04-14",
            home_goals_scored_avg=1.7, home_goals_conceded_avg=1.3,
            away_goals_scored_avg=1.5, away_goals_conceded_avg=1.1,
            home_form=0.58, away_form=0.64,
            h2h_home_winrate=0.51,
            home_table_rank=7, away_table_rank=6,
            bookie_home_odds=2.40, bookie_draw_odds=3.20, bookie_away_odds=3.00,
        ),
    ]

    # Esegui analisi batch
    result = oracle.analyze_batch(matches)
    print(result["report"])

    print(f"\n{'─'*65}")
    print(f"9 partite studiate → {result['schedule']['max_bets']} max giocabili (regola N//2)")
    print(f"Complementi segnalati: {len(result['complementi'])}")
    print(f"Stake totale suggerito: €{result['schedule']['total_stake']:.2f} (su €100 bankroll)")
    print("\n✅ Oracle Ultra — Analisi completata")
