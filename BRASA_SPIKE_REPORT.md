# BRASA COTAHIST SPIKE REPORT

## 1. Veredito

`GO COM ADAPTAÇÃO`

Confiança:

`alta`

Resumo em no máximo 10 linhas.

O Brasa **processa corretamente** o COTAHIST anual local (`import` → `process` → Parquet), com schema alinhado ao layout oficial B3 e **cross-check 12/12 OK** (ticker, data, OHLC, negócios, quantidade, volume). Contagem de registros tipo 01 no RAW = linhas no dataset (3.174.698). Ingestão de ZIP local é **nativa** (`brasa import` / `import_marketdata`), sem download e sem alterar o arquivo original. API Python existe (`import_marketdata`, `process_marketdata`, `get_dataset`, DuckDB). Output é Parquet particionado por `refdate`, consultável por DuckDB/PyArrow. Adaptações necessárias para o B3Fund: fronteira de storage próprio, orquestração de atualização (anual + diário), filtros de domínio (ex.: mercado à vista), e aceitar acoplamento a um projeto em evolução (v0.3.x). Não cobre fundamentals/CVM/ROE etc.

---

## 2. Ambiente

* OS: Windows 10 Pro 64-bit (NT 10.0.26200)
* Python: 3.11.9 (venv isolado; host também tem 3.13.3)
* Brasa package/version: `brasa-marketdata==0.3.0` (import name: `brasa`)
* Brasa commit/tag: release PyPI **0.3.0** (upload 2026-08-02); `main` HEAD observado no GitHub: `8548944` (2026-08-09, merge cotahist-sql-export) — **não** usado neste spike; instalamos PyPI
* instalação utilizada:
  * `py -3.11 -m venv spikes/brasa_cotahist/.venv`
  * `pip install brasa-marketdata`
  * `BRASA_DATA_PATH=spikes/brasa_cotahist/brasa_home`
  * `brasa init --data-path <BRASA_DATA_PATH>`
* input: `data/raw/b3/cotahist/COTAHIST_A2025.ZIP` (imutável; somente leitura)
* SHA256 do input: `6CC0AD851C8F605CA30418ACAC48BE81F1767F6ED05B4F563772D06AE448047D`

Principais dependências do pipeline (instaladas com o pacote):

| Pacote | Versão no spike |
|--------|-----------------|
| pandas | 2.3.3 |
| pyarrow | 25.0.1 |
| duckdb | 1.5.5 |
| numpy | 2.4.6 |
| bizdays | 1.0.19 |
| lxml | 6.1.1 |
| regexparser | 0.1.0 |
| requests | 2.34.2 |
| pyyaml | 6.0.3 |
| rich | 15.0.0 |
| python-bcb | 0.4.0 |
| openpyxl | 3.1.5 |
| platformdirs | 4.11.2 |

---

## 3. Como o arquivo local foi ingerido

Procedimento oficial suportado pelo Brasa (sem download, sem mover o ZIP original):

```powershell
$env:BRASA_DATA_PATH = "C:\Projetos\B3 Fundamentals\spikes\brasa_cotahist\brasa_home"
brasa init --data-path $env:BRASA_DATA_PATH

brasa import b3-cotahist-yearly `
  --path "C:\Projetos\B3 Fundamentals\data\raw\b3\cotahist\COTAHIST_A2025.ZIP" `
  --arg year=2025 -v --report spikes/brasa_cotahist/logs/import_report.json

brasa process b3-cotahist-yearly -v `
  --report spikes/brasa_cotahist/logs/process_report.json
```

Equivalente Python:

```python
from brasa import import_marketdata, process_marketdata

import_marketdata(
    "b3-cotahist-yearly",
    path=r"...\COTAHIST_A2025.ZIP",
    year=2025,  # ou year="2025"
)
process_marketdata("b3-cotahist-yearly")
```

**O que o Brasa fez internamente:**

1. Leu o ZIP local (template `format: zip`).
2. Extraiu `COTAHIST_A2025.TXT` e gravou cópia canônica gzip em `raw/b3-cotahist-yearly/<hash>/COTAHIST_A2025.TXT.gz` (origem intocada).
3. Parse FWF (`read_fwf`) com widths do template; manteve apenas `regtype == '01'`.
4. Aplicou tipos (`apply_fields`) e escreveu Parquet particionado por `refdate` em `db/input/b3-cotahist-yearly/`.

**Workaround:** nenhum. O caminho local + `year=2025` é o fluxo documentado (`import` / `import_marketdata`). Adapter extra não foi necessário para o spike.

Artefatos do spike: `spikes/brasa_cotahist/` (venv, logs, results, brasa_home).

---

## 4. Output gerado

* formato: **Parquet** (Hive-style partitions `refdate=YYYY-MM-DD`)
* caminhos:
  * Dataset: `spikes/brasa_cotahist/brasa_home/db/input/b3-cotahist-yearly/`
  * Raw cache (gzip): `spikes/brasa_cotahist/brasa_home/raw/b3-cotahist-yearly/bbe856487d1264e1982e2122594bf2b5/COTAHIST_A2025.TXT.gz`
  * Metadata SQLite: `spikes/brasa_cotahist/brasa_home/meta/meta.db`
* linhas: **3.174.698** (= contagem de registros tipo 01 no TXT original)
* símbolos: **247.484** distintos (inclui opções, BDRs, etc.; mercado à vista `instrument_market=10`: **2.330** símbolos / **335.874** linhas)
* data inicial: **2025-01-02**
* data final: **2025-12-30**
* dias de pregão distintos: **250**
* tamanho:
  * ZIP original: **89,06 MB**
  * Dataset Parquet: **178,32 MB**
  * Raw cache gzip: **84,37 MB**
  * brasa_home total: **262,74 MB**

---

## 5. Schema completo

Tabela: `coluna | tipo | significado`

| coluna | tipo (Parquet/DuckDB) | significado (layout B3) |
|--------|----------------------|-------------------------|
| regtype | string | TIPREG – tipo de registro (`01`) |
| refdate | date32 / DATE | DATA DO PREGÃO |
| bdi_code | int64 / BIGINT | CODBDI – código BDI |
| symbol | string | CODNEG – código de negociação |
| instrument_market | int64 | TPMERC – tipo de mercado |
| corporation_name | string | NOMRES – nome resumido emissora |
| specification_code | string | ESPECI – especificação do papel |
| days_to_settlement | int64 | PRAZOT – prazo mercado a termo |
| trading_currency | string | MODREF – moeda de referência |
| open | double | PREABE – abertura (÷100) |
| high | double | PREMAX – máxima |
| low | double | PREMIN – mínima |
| average | double | PREMED – preço médio |
| close | double | PREULT – fechamento / último |
| best_bid | double | PREOFC – melhor oferta compra |
| best_ask | double | PREOFV – melhor oferta venda |
| trade_quantity | int64 | TOTNEG – número de negócios |
| traded_contracts | int64 | QUATOT – quantidade negociada |
| volume | double | VOLTOT – volume financeiro |
| strike_price | double | PREEXE – preço exercício opções/termo |
| strike_price_adjustment_indicator | string | INDOPC – indicador correção exercício |
| maturity_date | date32 | DATVEN – data vencimento opções/termo |
| allocation_lot_size | int64 | FATCOT – fator de cotação |
| strike_price_in_points | double | PTOEXE – exercício em pontos (÷1e6) |
| isin | string | CODISI – ISIN |
| distribution_id | int64 | DISMES – número de distribuição |

**Campos-chave do checklist do spike:**

| Necessidade | Presente? | Coluna Brasa |
|-------------|-----------|--------------|
| data | sim | `refdate` |
| ticker/symbol | sim | `symbol` |
| ISIN | sim | `isin` |
| tipo de mercado | sim | `instrument_market` |
| tipo/código instrumento | parcial | `bdi_code` + `specification_code` (+ `instrument_market`) |
| moeda | sim | `trading_currency` |
| abertura / máx / mín / fech / médio | sim | `open` `high` `low` `close` `average` |
| nº negócios | sim | `trade_quantity` |
| quantidade | sim | `traded_contracts` |
| volume financeiro | sim | `volume` |

**Descartado do arquivo original (intencional):**

* Registro **00** (header) — 1 linha
* Registro **99** (trailer) — 1 linha  
* Nenhum campo do registro **01** foi omitido pelo template (os 26 campos do layout de cotações estão mapeados).

---

## 6. Validação dos cinco tickers

Filtro: `TRIM(symbol) = <ticker>`. Para estes papéis, apenas `instrument_market=10` (à vista) aparece no ano (250 linhas cada = 250 pregões).

### PETR4

* pregões: **250** | 2025-01-02 → 2025-12-30 | ISIN `BRPETRACNPR6`

| data | open | high | low | close | volume |
|------|------|------|-----|-------|--------|
| 2025-01-02 | 36.42 | 37.09 | 36.19 | 36.77 | 1.103.499.795 |
| 2025-01-03 | 36.88 | 37.04 | 36.32 | 36.38 | 849.389.006 |
| 2025-01-06 | 36.60 | 36.69 | 36.06 | 36.21 | 861.553.161 |

### VALE3

* pregões: **250** | 2025-01-02 → 2025-12-30 | ISIN `BRVALEACNOR0`

| data | open | high | low | close | volume |
|------|------|------|-----|-------|--------|
| 2025-01-02 | 54.71 | 55.10 | 54.23 | 54.25 | 960.890.043 |
| 2025-01-03 | 53.90 | 54.00 | 52.88 | 53.24 | 1.259.091.413 |
| 2025-01-06 | 53.48 | 53.79 | 52.48 | 52.56 | 1.148.126.692 |

### ITUB4

* pregões: **250** | 2025-01-02 → 2025-12-30 | ISIN `BRITUBACNPR1`

| data | open | high | low | close | volume |
|------|------|------|-----|-------|--------|
| 2025-01-02 | 30.65 | 30.85 | 30.24 | 30.57 | 783.618.929 |
| 2025-01-03 | 30.59 | 30.62 | 29.82 | 29.82 | 1.063.490.724 |
| 2025-01-06 | 30.21 | 31.25 | 30.11 | 31.16 | 960.238.681 |

### CMIG4

* pregões: **250** | 2025-01-02 → 2025-12-30 | ISIN `BRCMIGACNPR3`

| data | open | high | low | close | volume |
|------|------|------|-----|-------|--------|
| 2025-01-02 | 11.10 | 11.11 | 10.92 | 11.08 | 155.598.618 |
| 2025-01-03 | 10.99 | 11.01 | 10.60 | 10.84 | 269.000.120 |
| 2025-01-06 | 10.94 | 11.01 | 10.79 | 10.85 | 177.536.634 |

### BBAS3

* pregões: **250** | 2025-01-02 → 2025-12-30 | ISIN `BRBBASACNOR3`

| data | open | high | low | close | volume |
|------|------|------|-----|-------|--------|
| 2025-01-02 | 24.17 | 24.28 | 23.84 | 23.92 | 346.988.222 |
| 2025-01-03 | 23.92 | 24.06 | 23.68 | 23.74 | 327.438.642 |
| 2025-01-06 | 23.98 | 24.05 | 23.81 | 23.96 | 290.023.868 |

Nenhum dos cinco tickers faltou.

---

## 7. Cross-check RAW × Brasa

Parser de validação (somente para o spike): fixed-width conforme `docs/b3/SeriesHistoricas_Layout.pdf` (posições oficiais; preços ÷100). ZIP aberto **somente leitura**.

**12 registros** comparados; **todos OK** em: ticker, data, open, high, low, close, trade_quantity, traded_contracts, volume.

Tabela resumida (`data | ticker | campo | RAW | Brasa | resultado` — uma linha por registro com todos os campos OK):

| data | ticker | campo | RAW | Brasa | resultado |
|------|--------|-------|-----|-------|-----------|
| 2025-01-02 | PETR4 | symbol | PETR4 | PETR4 | OK |
| 2025-01-02 | PETR4 | open | 36.42 | 36.42 | OK |
| 2025-01-02 | PETR4 | high | 37.09 | 37.09 | OK |
| 2025-01-02 | PETR4 | low | 36.19 | 36.19 | OK |
| 2025-01-02 | PETR4 | close | 36.77 | 36.77 | OK |
| 2025-01-02 | PETR4 | trade_quantity | 72178 | 72178 | OK |
| 2025-01-02 | PETR4 | traded_contracts | 30046800 | 30046800 | OK |
| 2025-01-02 | PETR4 | volume | 1103499795.0 | 1103499795.0 | OK |
| 2025-12-30 | PETR4 | open/high/low/close | 30.8 / 30.96 / 30.65 / 30.82 | idêntico | OK |
| 2025-12-30 | PETR4 | trade_quantity / traded_contracts / volume | 20278 / 16880600 / 520806992 | idêntico | OK |
| 2025-01-02 | VALE3 | OHLC + qty + volume | 54.71/55.1/54.23/54.25; 52924; 17623900; 960890043 | idêntico | OK |
| 2025-12-30 | VALE3 | OHLC + qty + volume | 72.5/72.84/71.91/71.96; 27861; 17085400; 1233267162 | idêntico | OK |
| 2025-01-02 | ITUB4 | OHLC + qty + volume | 30.65/30.85/30.24/30.57; 57666; 25643400; 783618929 | idêntico | OK |
| 2025-12-30 | ITUB4 | OHLC + qty + volume | 39.23/39.67/39.15/39.23; 16656; 13764900; 542387576 | idêntico | OK |
| 2025-01-02 | CMIG4 | OHLC + qty + volume | 11.1/11.11/10.92/11.08; 36445; 14137800; 155598618 | idêntico | OK |
| 2025-12-30 | CMIG4 | OHLC + qty + volume | 11.15/11.3/11.15/11.2; 25779; 9433900; 106111590 | idêntico | OK |
| 2025-01-02 | BBAS3 | OHLC + qty + volume | 24.17/24.28/23.84/23.92; 40818; 14492900; 346988222 | idêntico | OK |
| 2025-12-30 | BBAS3 | OHLC + qty + volume | 21.77/22.13/21.77/21.92; 17154; 13121900; 288359163 | idêntico | OK |
| 2025-04-14 | PETR4 | OHLC + qty + volume | 32.6/32.88/31.44/31.73; 72323; 56015200; 1792412086 | idêntico | OK |
| 2025-11-12 | ITUB4 | OHLC + qty + volume | 41.22/41.35/40.13/40.28; 61992; 35717600; 1445149270 | idêntico | OK |

**Divergências:** nenhuma.

**Integridade de contagem:** RAW type01 = **3.174.698** = linhas Brasa.

Detalhe completo: `spikes/brasa_cotahist/results/validation.json`.

---

## 8. Data Quality

| Teste | Ocorrências |
|-------|-------------|
| datas inválidas (`refdate` NULL) | **0** |
| preços negativos (open/high/low/close) | **0** |
| `high < low` | **0** |
| `high < open` | **0** |
| `high < close` | **0** |
| `low > open` | **0** |
| `low > close` | **0** |
| volume negativo | **0** |
| trade_quantity negativo | **0** |
| symbol NULL/vazio | **0** |
| close NULL | **0** |
| duplicidades **exatas** (mesmo refdate+symbol+mercado+isin+OHLCV) | **0** |
| pares (refdate, symbol) com >1 linha | **8.478** — **esperado**: mesmo ticker em mercados diferentes (opções 70/80, termo, etc.), não bug de parser |
| `close=0` com `trade_quantity>0` | **59** (ex.: `ESTR4F`, mercado 20 — fracionário/edge cases do próprio mercado) |
| linhas rejeitadas pelo parser | **0** tipo01; header/trailer filtrados de propósito |
| warnings na ingestão | **0** (`import` e `process`: passed=1, warnings=0) |
| errors | **0** |

---

## 9. Performance

| Métrica | Valor |
|---------|-------|
| import (ZIP → raw gzip + validate) | **~154,8 s** (~2 min 35 s) |
| process (raw → Parquet particionado) | **~89,8 s** (~1 min 30 s) |
| **tempo total pipeline** | **~245 s (~4,1 min)** |
| validação pós-processamento (stats+DQ+cross-check) | ~19 s |
| memória | não instrumentada com profiler; processou ~3,2M linhas em memória via pandas/pipeline sem OOM em máquina desktop Windows 10 — sem indício de problema grosseiro para 1 ano |
| input ZIP | 89,06 MB |
| output Parquet | 178,32 MB |
| raw cache + meta + parquet | 262,74 MB |

Sem otimização (requisito do spike).

---

## 10. Arquitetura do Brasa

### Ingestão
* Templates YAML declarativos (`b3-cotahist-yearly`, `b3-cotahist-daily`, …).
* **Download** HTTP ou **import** de arquivo local (`import_marketdata` / `brasa import`) reutilizam o mesmo engine: validate → gzip → checksum/dedup → reader pipeline → writer.

### Cache / raw
* Home único (`BRASA_DATA_PATH` ou `brasa init`): `raw/`, `db/`, `meta/`.
* Raw canônico é cópia gzip sob `raw/<template>/<hash>/`; arquivo do usuário só é lido.

### Parser / templates
* COTAHIST: FWF com `width` por campo + `filter_rows` regtype=01 + `apply_fields` (preços com decimais implícitos).
* Layout embutido no YAML do pacote (alinhado ao PDF oficial).

### Storage
* Parquet em camadas: `input` / `staging` / `curated`.
* Particionamento por `refdate` (1 pasta por pregão).
* Catálogo SQLite (`meta.db`).

### DuckDB / Parquet
* Views: `create_all_views()` / CLI `brasa create-views` → nomes como `"input.b3-cotahist-yearly"`.
* PyArrow: `get_dataset("b3-cotahist-yearly")`.
* CLI: `brasa query "SELECT ... FROM \"input.b3-cotahist-yearly\""`.

### API Python
* Pública em `brasa`: `import_marketdata`, `download_marketdata`, `process_marketdata`, `process_etl`, `get_marketdata`, `get_dataset`, `get_prices`, `get_returns`, `BrasaDB`, `CacheManager`, etc.
* **Não depende exclusivamente de CLI** — biblioteca utilizável.

### Incremental update
* Anual: `b3-cotahist-yearly` por `year`.
* Diário: `b3-cotahist-daily` por `refdate`.
* ETL `b3-cotahist` unifica: yearly + daily **somente após** o último `refdate` anual (evita duplicar sobreposição) via `sql_export` streaming DuckDB.
* Cache por args + checksum; reprocess com `--force` / `reprocess=True`.
* Adequado em desenho a: histórico anual + atualizações recentes diárias **sem** reprocessar todo o histórico se o cache for respeitado.

---

## 11. O que podemos reutilizar

### Usar diretamente
* Template `b3-cotahist-yearly` e `b3-cotahist-daily` (parser + schema).
* `import_marketdata` / `process_marketdata` para backfill local e pipeline diário.
* Output Parquet particionado por data.
* ETL `b3-cotahist` (série unificada anual+diário) se aceitarmos o modelo de camadas do Brasa.
* Consulta via DuckDB/PyArrow sobre o dataset.

### Usar com adapter nosso
* Orquestração de atualização no servidor B3Fund (scheduler, retries, alertas).
* Cópia seletiva do Parquet Brasa → **storage canônico B3Fund** (controle de schema versioning, multi-tenant, etc.).
* Filtros de domínio: `instrument_market=10`, BDI de ações, universo fundamentalista.
* Normalização de `symbol` (`TRIM`), naming de colunas se quisermos API estável própria.
* Pin de versão (`brasa-marketdata==0.3.x`) + testes de regressão no nosso CI (cross-check amostral).

### Não usar
* Brasa como “fonte da verdade” de fundamentals (ROE, ROIC, P/L, dívida) — **não existe** no escopo COTAHIST/Brasa para isso.
* Depender da home monólito do Brasa como storage de produção sem fronteira (mistura raw gzip + meta + multi-templates B3/ANBIMA/CVM/BCB).
* Assumir API 100% estável em pré-1.0 (projeto ativo, commits frequentes; PyPI 0.1→0.3 em ~2 semanas em 2026).
* `get_prices` / retornos ajustados como substituto de fundamentals (são ETL de preços, não contábeis).

---

## 12. Problemas encontrados

1. **Nenhum bloqueador de parser/correção numérica** no COTAHIST 2025.
2. `BrasaDB.create_views` na doc vs API real: o export público é `create_all_views()`; `create_view` por template. Pequena inconsistência de documentação vs código.
3. View DuckDB usa nome com layer: `"input.b3-cotahist-yearly"` (hífen + ponto exigem aspas em SQL).
4. `brasa init` grava config em `%LOCALAPPDATA%\brasa\brasa\config.toml` mesmo com `BRASA_DATA_PATH` (efeito colateral local do spike).
5. Contagem de linhas na mensagem `create_all_views` mostrou `~250` (parece contagem de partições, não de rows) — confuso, mas `COUNT(*)` real = 3.174.698.
6. Dataset bruto inclui **todo** o mercado (opções ~70/80 dominam volume de linhas); para equities à vista é preciso filtrar — não é bug, é semântica do COTAHIST.
7. Versão PyPI 0.3.0 pode estar **atrás** de `main` (ex.: merge cotahist-sql-export em 2026-08-09).

---

## 13. Trabalho que o B3Fund ainda precisaria fazer

* Definir e implementar **storage canônico** e API do B3Fund (não o home do Brasa).
* Orquestrador autoatualizável: download/import diário + troca de ano + consolidação.
* **Fundamentals** (CVM, balanços, ROE, ROIC, P/L, dívida) — fora do Brasa COTAHIST.
* Universo de tickers / cadastro de empresas / ISIN master.
* Camada de qualidade de dados e alertas de produção.
* Política de versionamento de schema e pin de dependência Brasa.
* Segurança, multi-usuário, auth da API FastAPI.
* Histórico multi-ano (2010–2026) e testes de carga/escala.
* Decisão: copiar Parquet para o nosso lake vs consultar o cache Brasa in-place.
* Ajustes de produto: filtrar mercado à vista, fracionário, opções; metadados BDI.

---

## 14. Recomendação final

> Devemos usar o Brasa como engine de ingestão B3 no B3Fund?

**Sim, com adaptação — como engine de ingestão/parsing COTAHIST (e potencialmente outras fontes B3 do mesmo pacote), não como o core do B3Fund.**

**Por quê:**
* Parser COTAHIST maduro, template oficial, layout completo, validado neste spike com evidência RAW×Brasa.
* Aceita arquivo local sem gambiarra.
* Biblioteca Python + CLI + Parquet + DuckDB.
* Modelo anual + diário com união sem duplicar overlap.
* Custo de reimplementar o FWF e o pipeline seria desperdício frente ao resultado observado.
* Risco residual é de **produto/acoplamento** (projeto externo 0.x, home de cache, escopo amplo), mitigável com adapter e pin de versão — não de **correção dos dados**.

### Fronteira proposta (máx. 15 linhas) — não implementada

```
[B3 / arquivos locais]
        │
        ▼
┌───────────────────┐
│  Brasa (engine)   │  import/download + process
│  b3-cotahist-*    │  raw gzip + parquet input
└─────────┬─────────┘
          │  adapter (nosso): filtra mercado, normaliza symbol,
          │  copia/registra partições, checksum, job status
          ▼
┌───────────────────┐
│  B3Fund Storage   │  lake/warehouse canônico (Parquet/DB)
│  Core domain      │  prices, instruments, calendar
└─────────┬─────────┘
          │
          ▼
┌───────────────────┐
│  Fundamentals     │  CVM + calc ROE/ROIC/P-L/dívida (nosso)
└─────────┬─────────┘
          │
          ▼
┌───────────────────┐
│  FastAPI B3Fund   │  endpoints raw + indicadores
└───────────────────┘
```

* Brasa **não** expõe a API pública do B3Fund.
* Brasa **não** guarda o estado de negócio do serviço.
* Podemos trocar o adapter no futuro se o Brasa divergir; o core permanece nosso.

---

## Apêndice A — Artefatos do spike

| Caminho | Conteúdo |
|---------|----------|
| `spikes/brasa_cotahist/.venv/` | ambiente isolado |
| `spikes/brasa_cotahist/brasa_home/` | cache Brasa do experimento |
| `spikes/brasa_cotahist/logs/import_report.json` | relatório import |
| `spikes/brasa_cotahist/logs/process_report.json` | relatório process |
| `spikes/brasa_cotahist/results/validation.json` | stats, DQ, cross-check |
| `spikes/brasa_cotahist/run_validation.py` | script descartável de validação |
| `BRASA_SPIKE_REPORT.md` | este relatório |

## Apêndice B — Comandos de consulta pós-spike

```powershell
$env:BRASA_DATA_PATH = "C:\Projetos\B3 Fundamentals\spikes\brasa_cotahist\brasa_home"
brasa head input.b3-cotahist-yearly -n 5
brasa query "SELECT * FROM \"input.b3-cotahist-yearly\" WHERE TRIM(symbol)='PETR4' LIMIT 5"
```
