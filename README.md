# Backend — DRE TEST v5 (Grupos + Relatório Gerencial)

API de finanças com:
- Autenticação JWT com usuário/senha padrão via env (`DEFAULT_USER`, `DEFAULT_PASS`)
- Plano de contas com `type` e `group`
- Lançamentos por mês
- Inventário (estoque inicial/final) com **carry-over automático** EF(M) → EI(M+1)
- DRE e **Relatório Gerencial** (Mês/YTD e indicadores % sobre vendas)

## Rodar localmente
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export DATABASE_URL="postgres://user:pass@host:5432/db"
export SECRET_KEY="devsecret"
export DEFAULT_USER="admin@teste.com"
export DEFAULT_PASS="teste123"
export ALLOW_ORIGINS="http://localhost:3000"

uvicorn app:app --reload --port 8000
```

## Endpoints principais
- `POST /auth/login` → retorna JWT
- `GET /accounts`, `POST /accounts` → plano de contas (com `group`)
- `GET/POST/PUT/DELETE /entries` → lançamentos
- `GET/POST/PUT/DELETE /inventory` → inventário mensal (carry-over automático)
- `GET /dre/summary` → DRE mensal (lista por mês)
- `GET /reports/gerencial?month=YYYY-MM` → **relatório gerencial** (mês e YTD, com % e despesas por grupo)

## SQL de criação de tabelas
Veja `sql_migration_add_group.sql` (inclui `group` em accounts e índices).
