# Schema canônico `market_daily`

## Mapping Brasa → B3Fund

| Brasa (`b3-cotahist-yearly`) | B3Fund | Notas |
|------------------------------|--------|-------|
| `refdate` | `trade_date` | data do pregão |
| `symbol` | `symbol` | `TRIM` aplicado |
| `isin` | `isin` | |
| `instrument_market` | `instrument_market` | TPMERC |
| `bdi_code` | `bdi_code` | |
| `specification_code` | `specification_code` | |
| `corporation_name` | `corporation_name` | `TRIM` |
| `trading_currency` | `currency` | `TRIM` |
| `open` | `open` | DOUBLE (fidelidade ao Brasa) |
| `high` | `high` | DOUBLE |
| `low` | `low` | DOUBLE |
| `average` | `average` | DOUBLE |
| `close` | `close` | DOUBLE |
| `best_bid` | `best_bid` | DOUBLE |
| `best_ask` | `best_ask` | DOUBLE |
| `trade_quantity` | `trade_count` | nº de negócios (TOTNEG) |
| `traded_contracts` | `traded_quantity` | quantidade (QUATOT) |
| `volume` | `volume` | volume financeiro (VOLTOT) |
| `strike_price` | `strike_price` | |
| `maturity_date` | `maturity_date` | |
| `distribution_id` | `distribution_id` | |
| `regtype` | `regtype` | tipicamente `01` |
| `days_to_settlement` | `days_to_settlement` | |
| `strike_price_adjustment_indicator` | `strike_price_adjustment_indicator` | |
| `allocation_lot_size` | `allocation_lot_size` | |
| `strike_price_in_points` | `strike_price_in_points` | |
| *(B3Fund)* | `source` | ex. `brasa-cotahist-yearly` |
| *(B3Fund)* | `source_file` | nome do ZIP |
| *(B3Fund)* | `ingested_at` | timestamp UTC da publicação canônica |
| *(partition)* | `year` | ano civil do arquivo (Hive) |

## Tipos numéricos

Preços e volumes usam **float64 (DOUBLE)** no Parquet/DuckDB, igual à saída do Brasa 0.3.0.
Não convertemos para DECIMAL nesta etapa, para evitar divergência silenciosa em relação ao spike.

## Chave lógica (não única em subset menor)

Não é único: `(trade_date, symbol)`.

Chave lógica de unicidade usada na validação de duplicidades:

```text
(trade_date, symbol, instrument_market, isin, distribution_id,
 open, high, low, close, volume, trade_count, traded_quantity)
```

Para detecção de “mesma linha exata” no DQ.

## Universo

Sem filtro: ações, opções, termo, fracionário, BDRs, ETFs e demais instrumentos do COTAHIST tipo 01.
