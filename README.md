# B3Fund

Serviço local/server-side de dados B3 + CVM com API point-in-time.

**Contrato público:** FastAPI `/v1` (não exponha DuckDB/Parquet a consumidores).

## Arquitetura

```text
RAW COTAHIST ZIP (imutável)
        ↓
Brasa (brasa-marketdata==0.3.0)  — parsing only
        ↓
BrasaMarketDataProvider (adapter)
        ↓
Canonical Parquet  data/canonical/market_daily/
        ↓
DuckDB             data/b3fund.duckdb  → view market_daily
```

O restante do projeto **não** importa `brasa` diretamente.

## Requisitos

- Python ≥ 3.11
- Arquivos `data/raw/b3/cotahist/COTAHIST_A*.ZIP` (somente leitura)

## Instalação

```bash
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

## CLI

```bash
b3fund update          # market + CVM + identity + fundamentals latest
b3fund status          # last_trade_date + last update
b3fund serve            # FastAPI  (B3FUND_API_HOST=0.0.0.0 no servidor)

b3fund market ingest | update | status
b3fund cvm ingest | status
b3fund identity ingest
```

Ver:
- `docs/deploy.md` (Windows → Linux amanhã)
- `docs/daily_update.md` (YEARLY × DAILY)
- `docs/cvm_sources.md` (fontes CVM, DT_RECEB = available_at)
- `docs/cvm_accounting_semantics.md`
- `docs/fundamentals_v1.md`

## API

```http
GET /v1/status
GET /v1/instruments/CMIG4
GET /v1/instruments/CMIG4/prices
GET /v1/companies/CMIG4
GET /v1/companies/CMIG4/financials?statement=DRE&as_of=2020-05-15
GET /v1/companies/CMIG4/fundamentals?as_of=2020-05-15
```

## Consulta

```python
import duckdb
con = duckdb.connect("data/b3fund.duckdb", read_only=True)
con.execute("""
  SELECT * FROM market_daily
  WHERE symbol = 'PETR4'
  ORDER BY trade_date
""").df()
```

## Schema canônico `market_daily`

Ver `docs/schema_market_daily.md` (mapping Brasa → B3Fund).

## Testes

```bash
pytest
ruff check src tests
mypy src
```

## Fora de escopo

Frontend, screener, valuation, previsão, ML, recomendação. Docker fica para a migração ao servidor.
