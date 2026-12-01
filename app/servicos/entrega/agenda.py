"""Agenda SIMULADA de entregas (tabela entrega_agendamentos).

Uma equipe de entrega: cada horário (data + hora) atende um cliente só, em
qualquer um dos locais. Segunda a sexta 09h, 11h, 14h e 16h; sábado 09h e 11h.
"""
from __future__ import annotations

import datetime as dt

from ...nucleo import banco, eventos, negociacoes

PAGINA = "entrega"
LOCAIS = ["Loja Centro", "Loja Zona Sul", "Entrega em domicílio"]
HORAS_SEMANA = ["09:00", "11:00", "14:00", "16:00"]
HORAS_SABADO = ["09:00", "11:00"]
DIAS_A_FRENTE = 10

ESQUEMA = """
CREATE TABLE IF NOT EXISTS entrega_agendamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negociacao TEXT,
    cliente_chave TEXT,
    data TEXT NOT NULL,
    hora TEXT NOT NULL,
    local TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'agendado',
    origem TEXT NOT NULL DEFAULT 'cliente',
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
_prontas: set[str] = set()


def _tabelas() -> None:
    if banco.caminho() not in _prontas:
        banco.garantir_tabelas(ESQUEMA)
        _prontas.add(banco.caminho())


def hoje() -> dt.date:
    return dt.date.today()


def _ocupados() -> set[tuple[str, str]]:
    _tabelas()
    with banco.conexao() as con:
        return {(l["data"], l["hora"]) for l in
                con.execute("SELECT data, hora FROM entrega_agendamentos WHERE status = 'agendado'").fetchall()}


def horarios_livres(dias: int = DIAS_A_FRENTE) -> list[dict]:
    """[{"data": "AAAA-MM-DD", "dia_semana": "sex", "horas": ["09:00", ...]}] a partir de amanhã."""
    nomes = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
    ocupados = _ocupados()
    livres, d = [], hoje()
    while len(livres) < dias:
        d += dt.timedelta(days=1)
        if d.weekday() == 6:
            continue
        horas = HORAS_SABADO if d.weekday() == 5 else HORAS_SEMANA
        livres.append({"data": d.isoformat(), "dia_semana": nomes[d.weekday()],
                       "horas": [h for h in horas if (d.isoformat(), h) not in ocupados]})
    return livres


def _normalizar_hora(hora: str) -> str:
    h = str(hora or "").strip().lower().replace("h", ":").rstrip(":")
    if h.isdigit():
        h = f"{int(h):02d}:00"
    if len(h) == 4 and h[1] == ":":
        h = "0" + h
    return h


def obter(agendamento_id) -> dict | None:
    _tabelas()
    with banco.conexao() as con:
        l = con.execute("SELECT * FROM entrega_agendamentos WHERE id = ?", (agendamento_id,)).fetchone()
    return dict(l) if l else None


def listar(negociacao_id: str | None = None) -> list[dict]:
    _tabelas()
    with banco.conexao() as con:
        if negociacao_id:
            linhas = con.execute("SELECT * FROM entrega_agendamentos WHERE negociacao = ? ORDER BY id DESC",
                                 (negociacao_id,)).fetchall()
        else:
            linhas = con.execute("SELECT * FROM entrega_agendamentos ORDER BY id DESC LIMIT 50").fetchall()
    return [dict(l) for l in linhas]


def agendar(negociacao_id: str | None, cliente_chave: str, data: str, hora: str, local: str,
            origem: str = "cliente") -> dict:
    """Marca a entrega (e cancela o agendamento anterior da mesma negociação).
    Devolve {"ok": True, "agendamento": {...}} ou {"ok": False, "erro": "..."}."""
    if not negociacao_id:
        return {"ok": False, "erro": "Não há chamado ativo para agendar a entrega."}
    neg = negociacoes.obter(negociacao_id)
    if neg is None or neg.get("finalizado"):
        return {"ok": False, "erro": f"O chamado {negociacao_id} não existe ou já está encerrado."}
    hora = _normalizar_hora(hora)
    local = next((l for l in LOCAIS if l.lower() == str(local or "").strip().lower()), None)
    if not local:
        return {"ok": False, "erro": f"Local inválido. Use um destes: {', '.join(LOCAIS)}."}
    livres = {(d["data"], h) for d in horarios_livres() for h in d["horas"]}
    if (str(data).strip(), hora) not in livres:
        return {"ok": False, "erro": f"Horário {data} {hora} indisponível. Consulte os horários livres."}
    with banco.conexao() as con:
        con.execute("UPDATE entrega_agendamentos SET status = 'cancelado' WHERE negociacao = ? AND status = 'agendado'",
                    (negociacao_id,))
        cur = con.execute("INSERT INTO entrega_agendamentos (negociacao, cliente_chave, data, hora, local, origem) "
                          "VALUES (?,?,?,?,?,?)", (negociacao_id, cliente_chave, str(data).strip(), hora, local, origem))
        ag = dict(con.execute("SELECT * FROM entrega_agendamentos WHERE id = ?", (cur.lastrowid,)).fetchone())
    negociacoes.atualizar_etapa(negociacao_id, PAGINA, {"agendamento": {
        "id": ag["id"], "data": ag["data"], "hora": ag["hora"], "local": ag["local"]}},
        status="em_andamento", detalhe=f"Entrega agendada para {ag['data']} {ag['hora']} ({ag['local']})")
    eventos.registrar(PAGINA, "entrega_agendada", {"agendamento": ag["id"], "data": ag["data"], "hora": ag["hora"],
                                                   "local": ag["local"], "origem": origem}, negociacao=negociacao_id)
    return {"ok": True, "agendamento": ag}


def cancelar(agendamento_id, origem: str = "cliente") -> dict:
    ag = obter(agendamento_id)
    if not ag or ag["status"] != "agendado":
        return {"ok": False, "erro": f"Agendamento {agendamento_id} não encontrado ou já cancelado."}
    with banco.conexao() as con:
        con.execute("UPDATE entrega_agendamentos SET status = 'cancelado' WHERE id = ?", (ag["id"],))
    neg = negociacoes.obter(ag["negociacao"])
    if neg and not neg.get("finalizado"):
        negociacoes.atualizar_etapa(ag["negociacao"], PAGINA, {"agendamento": None}, status="aguardando_cliente",
                                    detalhe="Agendamento cancelado; aguardando novo horário do cliente")
    eventos.registrar(PAGINA, "entrega_cancelada", {"agendamento": ag["id"], "origem": origem},
                      negociacao=ag["negociacao"])
    return {"ok": True, "agendamento": {**ag, "status": "cancelado"}}


def iniciar_etapa(negociacao_id: str | None) -> dict | None:
    """Puxa o chamado para a Entrega (aguardando o cliente escolher o horário)."""
    neg = negociacoes.obter(negociacao_id)
    if not neg or neg.get("finalizado") or neg.get("etapa_atual") == PAGINA:
        return neg
    return negociacoes.atualizar_etapa(neg["id"], PAGINA, {}, status="aguardando_cliente",
                                       detalhe="Aguardando o cliente escolher o horário da entrega")


def registrar_entrega(negociacao_id: str | None) -> dict:
    """A equipe confirma que o veículo foi entregue: ENCERRA o chamado (concluido)."""
    neg = negociacoes.obter(negociacao_id)
    if not neg:
        return {"ok": False, "erro": "Não há chamado ativo."}
    if neg.get("finalizado"):
        return {"ok": False, "erro": f"O chamado {neg['id']} já está encerrado."}
    ativo = next((a for a in listar(neg["id"]) if a["status"] == "agendado"), None)
    if not ativo:
        return {"ok": False, "erro": "Agende a entrega antes de registrá-la."}
    with banco.conexao() as con:
        con.execute("UPDATE entrega_agendamentos SET status = 'entregue' WHERE id = ?", (ativo["id"],))
    agora = dt.datetime.now().isoformat(timespec="minutes")
    neg = negociacoes.definir_status(neg["id"], "concluido", etapa=PAGINA,
                                     detalhe=f"Veículo entregue ({ativo['local']})", dados={"entregue_em": agora})
    eventos.registrar(PAGINA, "entrega_realizada", {"agendamento": ativo["id"]}, negociacao=neg["id"])
    return {"ok": True, "negociacao": neg}
