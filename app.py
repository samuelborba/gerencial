
import os
from typing import Optional, Dict
from datetime import datetime, timedelta, date
import jwt
from fastapi import FastAPI, HTTPException, Depends, Header, Query, Path as FPath
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import psycopg
from psycopg.rows import dict_row

app = FastAPI(title="Financeiro API — DRE TEST v5 (Grupos + Relatório Gerencial)")

DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    raise RuntimeError("Missing env var: DATABASE_URL")

SECRET_KEY = os.getenv("SECRET_KEY", "devsecret")
DEFAULT_USER = os.getenv("DEFAULT_USER", "admin@teste.com")
DEFAULT_PASS = os.getenv("DEFAULT_PASS", "teste123")
TOKEN_TTL_MIN = int(os.getenv("TOKEN_TTL_MIN", "720"))  # 12h

ALLOW_ORIGINS = os.getenv("ALLOW_ORIGINS", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOW_ORIGINS.split(",")] if ALLOW_ORIGINS else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def conn():
    return psycopg.connect(DB_URL, row_factory=dict_row)

# ---------- Auth ----------
class LoginReq(BaseModel):
    username: str
    password: str

class TokenResp(BaseModel):
    access_token: str
    token_type: str = "bearer"

@app.post("/auth/login", response_model=TokenResp)
def login(req: LoginReq):
    if req.username == DEFAULT_USER and req.password == DEFAULT_PASS:
        payload = {"sub": req.username, "exp": datetime.utcnow() + timedelta(minutes=TOKEN_TTL_MIN)}
        token = jwt.encode(payload, SECRET_KEY, algorithm="HS256")
        return {"access_token": token, "token_type": "bearer"}
    raise HTTPException(status_code=401, detail="Credenciais inválidas")

def get_user_id(authorization: Optional[str] = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        return payload.get("sub") or DEFAULT_USER
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token inválido")

@app.get("/health")
def health(): return {"ok": True}

# ---------- Models ----------
ALLOWED_TYPES = "^(vendas|compras|despesa|receita|impostos)$"
class AccountCreate(BaseModel):
    name: str = Field(..., min_length=1)
    type: str = Field(..., pattern=ALLOWED_TYPES)
    group: Optional[str] = Field(None, description="grupo gerencial ex.: pessoal, estrutura, pro_labore, financeiras ...")

class AccountUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1)
    type: Optional[str] = Field(None, pattern=ALLOWED_TYPES)
    group: Optional[str] = Field(None)

class EntryCreate(BaseModel):
    account_id: int
    month: date
    amount: float = Field(..., ge=0)
    notes: Optional[str] = None

class EntryUpdate(BaseModel):
    account_id: Optional[int] = None
    month: Optional[date] = None
    amount: Optional[float] = Field(None, ge=0)
    notes: Optional[str] = None

class InventoryCreate(BaseModel):
    month: date
    estoque_inicial: float = Field(..., ge=0)
    estoque_final: float = Field(..., ge=0)

class InventoryUpdate(BaseModel):
    estoque_inicial: Optional[float] = Field(None, ge=0)
    estoque_final: Optional[float] = Field(None, ge=0)

# ---------- Accounts ----------
@app.get("/accounts")
def list_accounts(user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("select * from public.accounts where user_id=%s order by type, name", (user_id,))
        rows = cur.fetchall()
    return {"items": rows}

@app.post("/accounts", status_code=201)
def create_account(payload: AccountCreate, user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("insert into public.accounts (user_id, name, type, \"group\") values (%s,%s,%s,%s) returning *",
                    (user_id, payload.name.strip(), payload.type, (payload.group or None)))
        row = cur.fetchone(); c.commit()
    return {"item": row}

@app.put("/accounts/{acc_id}")
def update_account(acc_id: int = FPath(..., ge=1), payload: AccountUpdate = None, user_id: str = Depends(get_user_id)):
    fields, params = [], []
    if payload.name is not None: fields.append("name=%s"); params.append(payload.name.strip())
    if payload.type is not None: fields.append("type=%s"); params.append(payload.type)
    if payload.group is not None: fields.append("\"group\"=%s"); params.append(payload.group or None)
    if not fields: raise HTTPException(status_code=400, detail="Nenhum campo para atualizar")
    params.extend([user_id, acc_id])
    with conn() as c, c.cursor() as cur:
        cur.execute(f"update public.accounts set {', '.join(fields)} where user_id=%s and id=%s returning *", params)
        row = cur.fetchone()
        if not row: raise HTTPException(status_code=404, detail="Conta não encontrada")
        c.commit()
    return {"item": row}

@app.delete("/accounts/{acc_id}", status_code=204)
def delete_account(acc_id: int = FPath(..., ge=1), user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("delete from public.accounts where user_id=%s and id=%s returning id", (user_id, acc_id))
        row = cur.fetchone()
        if not row: raise HTTPException(status_code=404, detail="Conta não encontrada")
        c.commit()
    return {}

# ---------- Entries ----------
@app.get("/entries")
def list_entries(user_id: str = Depends(get_user_id),
                 month_from: Optional[date] = None,
                 month_to: Optional[date] = None,
                 account_id: Optional[int] = None,
                 type: Optional[str] = Query(None, pattern=ALLOWED_TYPES),
                 group: Optional[str] = None):
    sql = ["e.user_id=%s"]
    params = [user_id]
    if month_from: sql.append("e.month >= %s"); params.append(month_from)
    if month_to: sql.append("e.month <= %s"); params.append(month_to)
    if account_id: sql.append("e.account_id = %s"); params.append(account_id)
    if type: sql.append("a.type = %s"); params.append(type)
    if group: sql.append("a.\"group\" = %s"); params.append(group)
    where = " and ".join(sql)
    with conn() as c, c.cursor() as cur:
        cur.execute(f"""
            select e.*, a.name as account_name, a.type as account_type, a."group" as account_group
            from public.entries e
            join public.accounts a on a.id = e.account_id
            where {where}
            order by e.month desc, a.type, a.name
        """, params)
        rows = cur.fetchall()
    return {"items": rows}

@app.post("/entries", status_code=201)
def create_entry(payload: EntryCreate, user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("select id from public.accounts where id=%s and user_id=%s", (payload.account_id, user_id))
        if not cur.fetchone(): raise HTTPException(status_code=400, detail="Conta inválida")
        cur.execute("""
            insert into public.entries (user_id, account_id, month, amount, notes)
            values (%s,%s,%s,%s,%s) returning *
        """, (user_id, payload.account_id, payload.month, payload.amount, payload.notes))
        row = cur.fetchone(); c.commit()
    return {"item": row}

@app.put("/entries/{entry_id}")
def update_entry(entry_id: int = FPath(..., ge=1), payload: EntryUpdate = None, user_id: str = Depends(get_user_id)):
    fields, params = [], []
    if payload.account_id is not None: fields.append("account_id=%s"); params.append(payload.account_id)
    if payload.month is not None: fields.append("month=%s"); params.append(payload.month)
    if payload.amount is not None: fields.append("amount=%s"); params.append(payload.amount)
    if payload.notes is not None: fields.append("notes=%s"); params.append(payload.notes)
    if not fields: raise HTTPException(status_code=400, detail="Nenhum campo para atualizar")
    with conn() as c, c.cursor() as cur:
        if payload.account_id is not None:
            cur.execute("select id from public.accounts where id=%s and user_id=%s", (payload.account_id, user_id))
            if not cur.fetchone(): raise HTTPException(status_code=400, detail="Conta inválida")
        params.extend([user_id, entry_id])
        cur.execute(f"update public.entries set {', '.join(fields)} where user_id=%s and id=%s returning *", params)
        row = cur.fetchone()
        if not row: raise HTTPException(status_code=404, detail="Lançamento não encontrado")
        c.commit()
    return {"item": row}

@app.delete("/entries/{entry_id}", status_code=204)
def delete_entry(entry_id: int = FPath(..., ge=1), user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("delete from public.entries where user_id=%s and id=%s returning id", (user_id, entry_id))
        row = cur.fetchone()
        if not row: raise HTTPException(status_code=404, detail="Lançamento não encontrado")
        c.commit()
    return {}

# ---------- Inventory (carry-over EF -> EI) ----------
@app.get("/inventory")
def list_inventory(user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("select * from public.inventory_monthly where user_id=%s order by month desc", (user_id,))
        rows = cur.fetchall()
    return {"items": rows}

class InventoryCreate(BaseModel):
    month: date
    estoque_inicial: float = Field(..., ge=0)
    estoque_final: float = Field(..., ge=0)

class InventoryUpdate(BaseModel):
    estoque_inicial: Optional[float] = Field(None, ge=0)
    estoque_final: Optional[float] = Field(None, ge=0)

def next_month(d: date) -> date:
    y = d.year + (1 if d.month == 12 else 0)
    m = 1 if d.month == 12 else d.month + 1
    return date(y, m, 1)

def propagate_to_next_month(c, user_id: str, month: date, estoque_final: float):
    nm = next_month(month)
    with c.cursor() as cur:
        cur.execute("""
            insert into public.inventory_monthly (user_id, month, estoque_inicial, estoque_final)
            values (%s,%s,%s,0)
            on conflict (user_id, month)
            do update set estoque_inicial = EXCLUDED.estoque_inicial
            returning id
        """, (user_id, nm, estoque_final))

@app.post("/inventory", status_code=201)
def create_inventory(payload: InventoryCreate, user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("""
            insert into public.inventory_monthly (user_id, month, estoque_inicial, estoque_final)
            values (%s,%s,%s,%s)
            on conflict (user_id, month)
            do update set estoque_inicial = EXCLUDED.estoque_inicial, estoque_final = EXCLUDED.estoque_final
            returning *
        """, (user_id, payload.month, payload.estoque_inicial, payload.estoque_final))
        row = cur.fetchone()
        propagate_to_next_month(c, user_id, row["month"], float(row["estoque_final"] or 0))
        c.commit()
    return {"item": row}

@app.put("/inventory/{inv_id}")
def update_inventory(inv_id: int = FPath(..., ge=1), payload: InventoryUpdate = None, user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("select * from public.inventory_monthly where user_id=%s and id=%s", (user_id, inv_id))
        base = cur.fetchone()
        if not base: raise HTTPException(status_code=404, detail="Registro de inventário não encontrado")
        fields, params = [], []
        if payload.estoque_inicial is not None: fields.append("estoque_inicial=%s"); params.append(payload.estoque_inicial)
        if payload.estoque_final is not None: fields.append("estoque_final=%s"); params.append(payload.estoque_final)
        if not fields: raise HTTPException(status_code=400, detail="Nenhum campo para atualizar")
        params.extend([user_id, inv_id])
        cur.execute(f"update public.inventory_monthly set {', '.join(fields)} where user_id=%s and id=%s returning *", params)
        row = cur.fetchone()
        propagate_to_next_month(c, user_id, row["month"], float(row["estoque_final"] or 0))
        c.commit()
    return {"item": row}

@app.delete("/inventory/{inv_id}", status_code=204)
def delete_inventory(inv_id: int = FPath(..., ge=1), user_id: str = Depends(get_user_id)):
    with conn() as c, c.cursor() as cur:
        cur.execute("delete from public.inventory_monthly where user_id=%s and id=%s returning id", (user_id, inv_id))
        row = cur.fetchone()
        if not row: raise HTTPException(status_code=404, detail="Registro de inventário não encontrado")
        c.commit()
    return {}

# ---------- DRE summary ----------
@app.get("/dre/summary")
def dre_summary(user_id: str = Depends(get_user_id),
                month_from: Optional[date] = None,
                month_to: Optional[date] = None):
    filters = ["e.user_id=%s"]
    params = [user_id]
    if month_from: filters.append("e.month >= %s"); params.append(month_from)
    if month_to: filters.append("e.month <= %s"); params.append(month_to)
    where = " and ".join(filters)

    with conn() as c, c.cursor() as cur:
        cur.execute(f"""
            select e.month::date as mes,
                   sum(case when a.type='vendas'   then e.amount else 0 end) as vendas,
                   sum(case when a.type='compras'  then e.amount else 0 end) as compras,
                   sum(case when a.type='despesa'  then e.amount else 0 end) as despesas,
                   sum(case when a.type='impostos' then e.amount else 0 end) as impostos,
                   sum(case when a.type='receita'  then e.amount else 0 end) as outras_receitas
            from public.entries e
            join public.accounts a on a.id = e.account_id
            where {where}
            group by e.month
            order by e.month
        """, params)
        rows = cur.fetchall()

        inv_sql = ["user_id=%s"]; inv_params = [user_id]
        if month_from: inv_sql.append("month >= %s"); inv_params.append(month_from)
        if month_to: inv_sql.append("month <= %s"); inv_params.append(month_to)
        inv_where = " and ".join(inv_sql)
        cur.execute(f"select month::date as mes, estoque_inicial, estoque_final from public.inventory_monthly where {inv_where}", inv_params)
        inv = { r["mes"]: {'ei': float(r["estoque_inicial"] or 0), 'ef': float(r["estoque_final"] or 0)} for r in cur.fetchall() }

    items = []
    totals = {"vendas":0.0, "compras":0.0, "cmv":0.0, "despesas":0.0, "impostos":0.0, "lucro_bruto":0.0, "lucro_operacional":0.0, "lucro_liquido":0.0}
    for r in rows:
        mes = r["mes"]
        vendas = float(r["vendas"] or 0)
        compras = float(r["compras"] or 0)
        despesas = float(r["despesas"] or 0)
        impostos = float(r["impostos"] or 0)
        ei = inv.get(mes, {}).get("ei", 0.0)
        ef = inv.get(mes, {}).get("ef", 0.0)
        cmv = ei + compras - ef
        lucro_bruto = vendas - cmv
        lucro_operacional = lucro_bruto - despesas
        lucro_liquido = lucro_operacional - impostos

        def ratio(x, base): return (x / base) if base else 0.0
        indicadores = {
            "cmv_vendas": ratio(cmv, vendas),
            "estoque_final_vendas": ratio(ef, vendas),
            "compras_vendas": ratio(compras, vendas),
            "lucro_bruto_vendas": ratio(lucro_bruto, vendas),
            "lucro_operacional_vendas": ratio(lucro_operacional, vendas),
            "lucro_liquido_vendas": ratio(lucro_liquido, vendas),
        }

        items.append({
            "month": mes,
            "vendas": vendas,
            "compras": compras,
            "estoque_inicial": ei,
            "estoque_final": ef,
            "cmv": cmv,
            "despesas": despesas,
            "impostos": impostos,
            "lucro_bruto": lucro_bruto,
            "lucro_operacional": lucro_operacional,
            "lucro_liquido": lucro_liquido,
            "indicadores": indicadores
        })
        totals["vendas"] += vendas
        totals["compras"] += compras
        totals["cmv"] += cmv
        totals["despesas"] += despesas
        totals["impostos"] += impostos
        totals["lucro_bruto"] += lucro_bruto
        totals["lucro_operacional"] += lucro_operacional
        totals["lucro_liquido"] += lucro_liquido

    return {"items": items, "totais": totals}

# ---------- Gerencial Report (month + YTD + groups) ----------
def safe_div(n, d): return (n / d) if d else 0.0

@app.get("/reports/gerencial")
def report_gerencial(user_id: str = Depends(get_user_id), month: str = Query(..., description="YYYY-MM")):
    ref = date(int(month.split("-")[0]), int(month.split("-")[1]), 1)
    y_start = date(ref.year, 1, 1)
    y_end = ref

    with conn() as c, c.cursor() as cur:
        cur.execute("""
            select a.type, coalesce(a."group",'_sem_grupo') as grp, sum(e.amount)::numeric as total
            from public.entries e
            join public.accounts a on a.id = e.account_id
            where e.user_id=%s and e.month=%s
            group by a.type, grp
        """, (user_id, ref))
        month_rows = cur.fetchall()

        cur.execute("""
            select a.type, coalesce(a."group",'_sem_grupo') as grp, sum(e.amount)::numeric as total
            from public.entries e
            join public.accounts a on a.id = e.account_id
            where e.user_id=%s and e.month between %s and %s
            group by a.type, grp
        """, (user_id, y_start, y_end))
        ytd_rows = cur.fetchall()

        cur.execute("select estoque_inicial, estoque_final from public.inventory_monthly where user_id=%s and month=%s", (user_id, ref))
        inv = cur.fetchone() or {"estoque_inicial": 0, "estoque_final": 0}
        ei, ef = float(inv["estoque_inicial"] or 0), float(inv["estoque_final"] or 0)

        cur.execute("""
            select sum(case when a.type='compras' then e.amount else 0 end) as compras
            from public.entries e
            join public.accounts a on a.id=e.account_id
            where e.user_id=%s and e.month between %s and %s
        """, (user_id, y_start, y_end))
        ytd_comp = cur.fetchone() or {"compras": 0}
        cur.execute("select estoque_inicial from public.inventory_monthly where user_id=%s and month=%s", (user_id, y_start))
        jan = cur.fetchone()
        ei_ytd = float((jan or {"estoque_inicial": 0})["estoque_inicial"] or 0)
        ef_ytd = ef
        compras_ytd = float(ytd_comp["compras"] or 0)

    month_map: Dict[str, Dict[str, float]] = {}
    for r in month_rows:
        month_map.setdefault(r["type"], {}).setdefault(r["grp"], 0.0)
        month_map[r["type"]][r["grp"]] += float(r["total"] or 0)

    ytd_map: Dict[str, Dict[str, float]] = {}
    for r in ytd_rows:
        ytd_map.setdefault(r["type"], {}).setdefault(r["grp"], 0.0)
        ytd_map[r["type"]][r["grp"]] += float(r["total"] or 0)

    vendas_m = sum(month_map.get("vendas", {}).values())
    compras_m = sum(month_map.get("compras", {}).values())
    despesas_m = sum(month_map.get("despesa", {}).values())
    impostos_m = sum(month_map.get("impostos", {}).values())
    cmv_m = ei + compras_m - ef
    lb_m = vendas_m - cmv_m
    lo_m = lb_m - despesas_m
    ll_m = lo_m - impostos_m

    vendas_y = sum(ytd_map.get("vendas", {}).values())
    compras_y = sum(ytd_map.get("compras", {}).values())
    despesas_y = sum(ytd_map.get("despesa", {}).values())
    impostos_y = sum(ytd_map.get("impostos", {}).values())
    cmv_y = ei_ytd + compras_y - ef_ytd
    lb_y = vendas_y - cmv_y
    lo_y = lb_y - despesas_y
    ll_y = lo_y - impostos_y

    pct_m = {
        "cmv_vendas": safe_div(cmv_m, vendas_m),
        "estoque_final_vendas": safe_div(ef, vendas_m),
        "compras_vendas": safe_div(compras_m, vendas_m),
        "lucro_bruto_vendas": safe_div(lb_m, vendas_m),
        "lucro_operacional_vendas": safe_div(lo_m, vendas_m),
        "lucro_liquido_vendas": safe_div(ll_m, vendas_m),
    }
    pct_y = {
        "cmv_vendas": safe_div(cmv_y, vendas_y),
        "estoque_final_vendas": safe_div(ef_ytd, vendas_y),
        "compras_vendas": safe_div(compras_y, vendas_y),
        "lucro_bruto_vendas": safe_div(lb_y, vendas_y),
        "lucro_operacional_vendas": safe_div(lo_y, vendas_y),
        "lucro_liquido_vendas": safe_div(ll_y, vendas_y),
    }

    return {
        "ref_month": ref.isoformat(),
        "inventory": {"estoque_inicial": ei, "estoque_final": ef},
        "by_group_month": month_map.get("despesa", {}),
        "by_group_ytd": ytd_map.get("despesa", {}),
        "month": {
            "vendas": vendas_m, "compras": compras_m, "cmv": cmv_m,
            "despesas": despesas_m, "impostos": impostos_m,
            "lucro_bruto": lb_m, "lucro_operacional": lo_m, "lucro_liquido": ll_m,
            "percent": pct_m
        },
        "ytd": {
            "vendas": vendas_y, "compras": compras_y, "cmv": cmv_y,
            "despesas": despesas_y, "impostos": impostos_y,
            "lucro_bruto": lb_y, "lucro_operacional": lo_y, "lucro_liquido": ll_y,
            "percent": pct_y
        }
    }
