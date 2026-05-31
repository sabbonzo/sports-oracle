# ⚽ sports-oracle

> AI-powered sports predictions with xG analysis, historical backtesting, and automated PDF report generation.

## Features
- Fetches live xG (Expected Goals) data from multiple sources
- Multi-league support: Serie A, Premier League, La Liga, Bundesliga, Champions League
- Historical backtesting with configurable date ranges
- Generates visual graphs (win probability, form curves, H2H)
- Exports PDF reports (sells on Gumroad)
- REST API via Flask

## Setup
```bash
pip install requests pandas matplotlib fpdf2 flask python-dotenv
cp .env.example .env
python oracle_ultra.py
```

## .env
```
FOOTBALL_API_KEY=your_api_key
RAPIDAPI_KEY=your_rapidapi_key
OUTPUT_DIR=./reports
```

## API endpoints
```
GET /predict?home=Juventus&away=Milan&league=serie_a
GET /backtest?team=Juventus&days=90
GET /report?match_id=12345
```

## License
MIT © Sabino Gervasio
