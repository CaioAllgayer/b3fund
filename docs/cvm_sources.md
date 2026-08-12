# Fontes CVM — investigação (Etapa 3)

Fontes oficiais consultadas em 2026-08-12 via Portal Dados Abertos CVM (sem scraping de páginas de formulário; apenas diretórios de arquivos ZIP/CSV).

## URLs base

| Dataset | URL |
|---------|-----|
| DFP | `https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/` |
| ITR | `https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/` |
| Cadastro | `https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv` |
| Catálogo DFP | `https://dados.cvm.gov.br/dataset/cia_aberta-doc-dfp` |
| Catálogo ITR | `https://dados.cvm.gov.br/dataset/cia_aberta-doc-itr` |
| Cadastro | `https://dados.cvm.gov.br/dataset/cia_aberta-cad` |

## DFP (`dfp_cia_aberta_AAAA.zip`)

- **Anos observados:** 2010–2026 (um ZIP por ano de entrega/referência do pacote).
- **Formato:** ZIP contendo CSVs.
- **Encoding:** Latin-1 / Windows-1252.
- **Separador:** `;` (ponto-e-vírgula).
- **Arquivos internos típicos:**
  - `dfp_cia_aberta_AAAA.csv` — **metadados de documento** (filings)
  - `dfp_cia_aberta_BPA_con_AAAA.csv` / `_ind_`
  - `dfp_cia_aberta_BPP_con_AAAA.csv` / `_ind_`
  - `dfp_cia_aberta_DRE_con_AAAA.csv` / `_ind_`
  - `dfp_cia_aberta_DFC_MD_con_AAAA.csv` / `_ind_` (método direto)
  - `dfp_cia_aberta_DFC_MI_con_AAAA.csv` / `_ind_` (método indireto)
  - `dfp_cia_aberta_DRA_*`, `DMPL_*`, `DVA_*`
  - `dfp_cia_aberta_composicao_capital_AAAA.csv`
  - `dfp_cia_aberta_parecer_AAAA.csv`
- **Meta (filings) — colunas:**
  `CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC`
  - `DT_REFER` → data de referência do exercício/período
  - `DT_RECEB` → **data de recebimento/disponibilidade** (point-in-time)
  - `VERSAO` → reapresentações
  - `ID_DOC` → identificador do documento na CVM
- **Linhas contábeis — colunas comuns:**
  `CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;ORDEM_EXERC;[DT_INI_EXERC;]DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA`
- **Escopo:** `con` = consolidado, `ind` = individual (no nome do arquivo e em `GRUPO_DFP`).
- **Escala:** `ESCALA_MOEDA` com valores como `MIL`, `UNIDADE`.
- **Moeda:** `MOEDA` (ex.: `REAL`).
- **ORDEM_EXERC:** `ÚLTIMO` / `PENÚLTIMO` (comparáveis).

## ITR (`itr_cia_aberta_AAAA.zip`)

- **Anos observados:** 2011–2026.
- Mesma família de arquivos/campos do DFP, prefixo `itr_`.
- Trimestres: `DT_REFER` em mar/jun/set/dez conforme entregas.

## Cadastro (`cad_cia_aberta.csv`)

- Snapshot do último dia útil (atualizado pela CVM).
- Colunas relevantes: `CNPJ_CIA`, `DENOM_SOCIAL`, `DENOM_COMERC`, `DT_REG`, `DT_CANCEL`, `SIT`, `CD_CVM`, `SETOR_ATIV`, etc.

## Point-in-time

Para evitar look-ahead:

```text
reference_date  = DT_REFER
available_at    = DT_RECEB  (do arquivo meta por CNPJ+DT_REFER+VERSAO[+ID_DOC])
version         = VERSAO
```

Todas as versões são preservadas (não se descarta VERSAO antiga).

## Política de atualização

Anos recentes podem ser reapresentados; o pipeline compara SHA256 do ZIP remoto vs local e reprocessa quando muda.
