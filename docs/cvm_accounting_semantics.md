# Semântica contábil CVM (para Etapa 4)

## Datas

| Campo canônico | Origem CVM | Significado |
|----------------|------------|-------------|
| `reference_date` | `DT_REFER` | Data de referência do período/exercício |
| `available_at` | `DT_RECEB` (arquivo meta) | Data em que o documento foi **recebido** pela CVM |
| `version` | `VERSAO` | Versão/reapresentação do documento |
| `period_start` | `DT_INI_EXERC` | Início do período (DRE/DFC/etc.) |
| `period_end` | `DT_FIM_EXERC` | Fim do período |

**Regra point-in-time:** em `as_of = T`, só entram linhas com `available_at <= T`.  
Entre versões do mesmo período/conta, fica a **maior `version` já disponível em T**.

Nunca usar `reference_date` como proxy de `available_at`.

## Consolidado × individual

| Arquivo | `scope` |
|---------|---------|
| `*_con_*.csv` | `consolidated` |
| `*_ind_*.csv` | `individual` |

Ambos são preservados. Preferência (ex.: consolidado) é decisão da Etapa 4.

## Statement types

`BPA`, `BPP`, `DRE`, `DFC_MD`, `DFC_MI`, `DRA`, `DMPL`, `DVA` — separados; DFC método direto/indireto **não** se misturam.

## Escala

| `ESCALA_MOEDA` | `scale_factor` | `value` |
|----------------|----------------|---------|
| UNIDADE | 1 | = original |
| MIL | 1000 | original × 1000 |
| MILHÃO | 1e6 | original × 1e6 |

Preservamos `original_value` e `original_scale`. Escala desconhecida → factor 1 + warning (não inventar).

## ITR acumulado (não desacumular na Etapa 3)

Na prática CVM/IFRS, DRE/DFC do ITR costumam ser **year-to-date** até a data de referência:

| Divulgação | `period_start` típico | `period_end` típico | Interpretação |
|------------|----------------------|---------------------|---------------|
| 1T | 01/jan | 31/mar | Jan–Mar |
| 2T | 01/jan | 30/jun | Jan–Jun (acumulado) |
| 3T | 01/jan | 30/set | Jan–Set (acumulado) |
| DFP/4T | 01/jan | 31/dez | Ano cheio |

**Etapa 3:** grava `period_start`/`period_end`/`order_exercise` crus.  
**Etapa 4:** pode derivar trimestre isolado (Q2 = YTD_Q2 − YTD_Q1) e TTM.

Não calcular TTM nem desacumular aqui.

## DFP × ITR

Mesmo exercício pode existir em ambos. Preservar `filing_type`. Sem fusão semântica.

## ORDEM_EXERC

`ÚLTIMO` = período corrente do documento; `PENÚLTIMO` = comparável. Ambos armazenados; o resolver PIT default filtra `ÚLTIMO`.

## Reapresentações nos ZIPs anuais (limitação da fonte)

O arquivo de **metadados** (`dfp_cia_aberta_AAAA.csv` / `itr_…`) lista **todas** as `VERSAO` e `DT_RECEB`.

Já os CSVs de contas (DRE, BPA, …) nos pacotes anuais de Dados Abertos frequentemente trazem **apenas a última versão** das linhas contábeis daquele exercício. Nesse caso:

* `financial_filings` preserva v1, v2, … (via meta);
* `financial_statement_lines` pode ter linhas só da versão presente no ZIP;
* o resolver PIT **não inventa** linhas de versões ausentes e **não** usa `reference_date` como `available_at`.

Quando ambas as versões existem nas linhas (ex.: fixtures / casos reais), o PIT escolhe a maior `version` com `available_at <= as_of`.

## Cadastro de empresas

`cad_cia_aberta.csv` pode conter **mais de uma linha por `CD_CVM`** (situações históricas / registros). Etapa 3 preserva o snapshot da fonte; pode haver `company_id` duplicado no Parquet de companies — tratar como warning de DQ, não deduplicar por fuzzy matching.
