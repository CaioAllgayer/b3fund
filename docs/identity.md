# Identity

Fonte oficial de ticker: **CVM FCA** `fca_cia_aberta_valor_mobiliario_*.csv`

Join: `Codigo_Negociacao` + `CNPJ_Companhia` + `Codigo_CVM` (arquivo geral).
ISIN é atributo do ticker já mapeado (COTAHIST lote padrão, `instrument_market=10`).

Sem fuzzy de nome. Conflito ticker→dois CNPJs sobrepostos → `mapping_status=conflict` e não resolve.

Capital: `composicao_capital` nos ZIPs DFP/ITR (presente de forma estável a partir de 2020).
`available_at` vem do filing (`DT_RECEB`), nunca de `DT_REFER`.

Escala: CVM não declara UNIDADE/MIL. O fator {1, 1000, 1e6} é o único que faz
`total_issued_CVM × fator` coincidir com `totalNumberShares` oficial da B3
(`GetListedSupplementCompany`, join `codeCVM`, tolerância ±6%). Sem match → `null`.

Proventos: `cashDividends` do mesmo supplement B3 (dividendo e JCP, com `approvedOn` / `lastDatePrior`).
