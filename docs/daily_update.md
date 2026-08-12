# Daily market update (Etapa 2)

## Brasa `b3-cotahist-daily` (investigação)

| Item | Comportamento |
|------|----------------|
| Template | `b3-cotahist-daily` |
| Download | HTTP ZIP: `https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_D%d%m%Y.ZIP` |
| Args | `refdate` (datetime) |
| API | `download_marketdata("b3-cotahist-daily", refdate=...)` + `process_marketdata(...)` |
| Schema | Idêntico ao yearly (FWF regtype=01) |
| Cache | `data/brasa/raw/...` + `db/input/b3-cotahist-daily/refdate=YYYY-MM-DD/` |
| Dia sem arquivo | HTTP 404 → `TaskStatus.FAILED` / `DownloadException` (não crasha o batch se tratado) |
| Dia sem pregão | Mesmo 404 se baixarmos; **não baixar** se calendário B3 disser não-sessão |
| Overlap yearly×daily (ETL Brasa) | `b3-cotahist` unifica: yearly + daily **apenas** `refdate > max(yearly)` |

## Regra B3Fund YEARLY × DAILY

1. **Yearly** (via `market ingest`) é canônico definitivo para as datas contidas no ZIP anual.
2. **Daily** (via `market update`) só publica datas **estritamente posteriores** a `MAX(market_daily.trade_date)`.
3. Assim o pipeline B3Fund **nunca** re-insere um pregão já coberto pelo histórico (overlap eliminado na fronteira de datas).
4. Reconciliação futura: re-`ingest` do anual do ano Y **substitui** a partição `year=Y` inteira; em seguida `market update` reextende só o que estiver após o novo max.

## Provenance

| source | origem |
|--------|--------|
| `brasa-cotahist-yearly` | COTAHIST_A*.ZIP |
| `brasa-cotahist-daily` | COTAHIST_Dddmmyyyy.ZIP via B3 |

## Status diários

`processed` | `no_session` | `not_available` | `failed` | `skipped`
