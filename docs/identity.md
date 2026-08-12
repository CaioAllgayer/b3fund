# Identity

Fonte oficial de ticker: **CVM FCA** `fca_cia_aberta_valor_mobiliario_*.csv`

Join: `Codigo_Negociacao` + `CNPJ_Companhia` + `Codigo_CVM` (arquivo geral).
ISIN é atributo do ticker já mapeado (COTAHIST lote padrão, `instrument_market=10`).

Sem fuzzy de nome. Conflito ticker→dois CNPJs sobrepostos → `mapping_status=conflict` e não resolve.

Capital: `composicao_capital` nos ZIPs DFP/ITR (presente de forma estável a partir de 2020).
`available_at` vem do filing (`DT_RECEB`), nunca de `DT_REFER`.
CVM não declara escala das quantidades; múltiplos de preço ficam `null` se o P/B implícito for implausível.
