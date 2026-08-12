# B3Fund

Serviço local/server-side de dados de mercado da B3 (fundação).

**Etapa 1 (atual):** histórico canônico COTAHIST (2010→último ZIP local) via Brasa como engine de ingestão.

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
b3fund market ingest   # backfill yearly (idempotente)
b3fund market update   # extensão diária incremental via B3/Brasa
b3fund market status   # resumo yearly + daily

b3fund cvm ingest      # DFP/ITR/cadastro CVM → canonical point-in-time
b3fund cvm status
```

```bash
b3fund market update --from 2026-08-12 --to 2026-08-15
b3fund cvm ingest --year 2024 --kind dfp
```

Ver:
- `docs/daily_update.md` (YEARLY × DAILY)
- `docs/cvm_sources.md` (fontes CVM, DT_RECEB = available_at)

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

## Fora de escopo (etapas futuras)

CVM, DFP/ITR, indicadores (ROE, ROIC, P/L…), atualização diária, FastAPI, Docker, scheduler.
