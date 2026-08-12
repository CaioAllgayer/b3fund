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

## Regra B3Fund YEARLY × DAILY (definitiva, Etapa 2.1)

1. **Yearly** (`market ingest`) reescreve a partição `year=Y` e é a fonte consolidada preferencial para as datas contidas no ZIP anual.
2. **Daily** (`market update`) estende o canônico **após** `MAX(trade_date)` (ou a partir de `--from`).
3. **Fonte da verdade para skip:** presença da data no **canonical**, não só a metadata.
   - `metadata=processed` **e** data no canonical → `skipped`
   - `metadata=processed` **e** data **ausente** no canonical → **recover/republish** (cache Brasa se existir; senão re-fetch)
4. Se o yearly posterior contiver uma data que era daily, a partição anual substitui as linhas; provenance vira `brasa-cotahist-yearly`; update diário não duplica.
5. Metadata daily é **histórico operacional**; nunca bloqueia recuperação de buracos no canonical.

## Calendário B3

- Classificação: `session` | `no_session` | `calendar_unknown`
- Fora da cobertura do calendário bizdays B3 → `calendar_unknown` (**não** Mon–Fri)
- `not_available` continua válido para sessão conhecida sem arquivo B3 (404)

## Provenance

| source | origem |
|--------|--------|
| `brasa-cotahist-yearly` | COTAHIST_A*.ZIP |
| `brasa-cotahist-daily` | COTAHIST_Dddmmyyyy.ZIP via B3 |

## Status diários

`processed` | `no_session` | `not_available` | `calendar_unknown` | `failed` | `skipped`
