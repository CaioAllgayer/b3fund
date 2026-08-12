# Deploy (Windows agora, Linux amanhã)

Dados e código são portáteis. Tudo é path + env. Sem Docker nesta etapa.

## Variáveis

| Env | Default | Servidor |
|-----|---------|----------|
| `B3FUND_ROOT` | diretório do repo | `/opt/b3fund` (ou onde clonar) |
| `B3FUND_API_HOST` | `127.0.0.1` | `0.0.0.0` |
| `B3FUND_API_PORT` | `8000` | `8000` |
| `B3FUND_DUCKDB` | `data/b3fund.duckdb` | disco local rápido |
| `B3FUND_RAW_COTAHIST` | `data/raw/b3/cotahist` | volume de RAW |
| `B3FUND_RAW_CVM` | `data/raw/cvm` | volume de RAW |
| `B3FUND_CANONICAL_MARKET` | `data/canonical/market_daily` | volume canônico |
| `B3FUND_CANONICAL_CVM` | `data/canonical/cvm` | |
| `B3FUND_CANONICAL_IDENTITY` | `data/canonical/identity` | |

Copie a pasta `data/` (RAW + canonical + duckdb) para o servidor **ou** rode `b3fund update` lá (baixa CVM/B3 de novo; RAW COTAHIST yearly precisa ir junto).

## Windows (hoje)

```bat
cd /d C:\Projetos\B3 Fundamentals
.venv\Scripts\b3fund.exe update
.venv\Scripts\b3fund.exe serve --host 127.0.0.1 --port 8000
```

Task Scheduler (depois das 20h): o mesmo `b3fund update`. Log em `data/update.log`.

## Linux (amanhã)

```bash
sudo mkdir -p /opt/b3fund
sudo chown "$USER" /opt/b3fund
git clone https://github.com/CaioAllgayer/b3fund.git /opt/b3fund
cd /opt/b3fund
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e .

# copiar data/ do Windows ou apontar os env para o volume
export B3FUND_API_HOST=0.0.0.0
export B3FUND_API_PORT=8000

b3fund status
b3fund serve
```

systemd (esboço):

```ini
[Service]
WorkingDirectory=/opt/b3fund
Environment=B3FUND_API_HOST=0.0.0.0
ExecStart=/opt/b3fund/.venv/bin/b3fund serve
Restart=on-failure
```

Cron / timer: `b3fund update` após o fechamento da B3.

## Contrato que os outros projetos devem usar

```http
GET /v1/status
GET /v1/methodology
GET /v1/instruments/CMIG4
GET /v1/instruments/CMIG4/prices?from=2020-01-01
GET /v1/companies/CMIG4/financials
GET /v1/companies/CMIG4/fundamentals
GET /v1/companies/CMIG4/fundamentals?as_of=2020-05-15
```

Sem `as_of` → último pregão canônico, não “hoje”.
Income/ROE/etc. vêm com `"period": "annual"` (não é TTM).
`null_reason` é dado, não erro.
