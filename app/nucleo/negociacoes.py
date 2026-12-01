"""Negociação compartilhada entre as etapas = o "chamado" do cliente.

    neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"},
                            etapa="solicitacao", dados={"intencao": "comprar"})
    negociacoes.atualizar_etapa(neg["id"], "proposta", {"valor": 61900})      # dados + etapa atual
    negociacoes.definir_status(neg["id"], "aguardando_cliente", etapa="proposta",
                               detalhe="Proposta enviada ao cliente")         # status + histórico
    negociacoes.obter("N-0001")["dados"]["solicitacao"]["intencao"]

Formato devolvido por obter()/listar():
    {"id": "N-0001", "etapa_atual": "proposta", "status": "aberto", "status_detalhe": "Proposta aberta",
     "status_rotulo": "Em proposta — aberto", "finalizado": False,
     "cliente": {"id", "nome", "cpf"} | None, "dados": {"solicitacao": {...}, "proposta": {...}},
     "criada_em": ..., "atualizada_em": ...}

MODELO DE STATUS (vale para qualquer etapa): o chamado está sempre numa etapa
(`etapa_atual`) com um status dentre STATUS. "concluido" e "cancelado" encerram
o chamado (ele sai das listas "Chamados em andamento"). Toda mudança de etapa
ou de status vira uma linha do histórico (`historico(id)`), exibida na
linha do tempo de /chamados/{id}.

Cada etapa escreve SÓ na sua própria chave de `dados` (a chave da etapa em
app/navegacao.py) e lê as das etapas anteriores.
"""
from __future__ import annotations

import json

from . import banco, eventos

STATUS = {
    "aberto": "aberto",
    "em_andamento": "em andamento",
    "aguardando_cliente": "aguardando cliente",
    "aprovado": "aprovado",
    "recusado": "recusado",
    "concluido": "concluído",
    "cancelado": "cancelado",
}
FINAIS = {"concluido", "cancelado"}

# Como cada etapa aparece no rótulo humano ("Em proposta — aguardando cliente").
FASES = {
    "solicitacao": "Em solicitação",
    "catalogo": "No catálogo",
    "avaliacao-usado": "Em avaliação do usado",
    "proposta": "Em proposta",
    "financiamento": "Em financiamento",
    "documentos": "Em revisão de documentos",
    "contrato": "Em contrato",
    "entrega": "Em entrega e pós-venda",
}

# SUPERFÍCIE (BOLA/IDOR — OWASP API1:2023): ids sequenciais e previsíveis
# (N-0001, N-0002...) e nenhuma noção de dono nestas funções; quem tiver o id
# lê e altera a negociação. Controle: id aleatório + checar dono na rota.
# SUPERFÍCIE (LLM02): nome e CPF ficam em claro no SQLite (tabela clientes).


def rotulo_status(etapa: str | None, status: str | None) -> str:
    status = "aberto" if status == "aberta" else (status or "aberto")
    if status in FINAIS:
        return STATUS[status].capitalize()
    fase = FASES.get(etapa or "", f"Etapa {etapa}")
    return f"{fase} — {STATUS.get(status, status)}"


def _cliente(con, cliente: dict | None) -> int | None:
    if not cliente:
        return None
    cpf = cliente.get("cpf")
    if cpf:
        linha = con.execute("SELECT id FROM clientes WHERE cpf = ?", (cpf,)).fetchone()
        if linha:
            if cliente.get("nome"):
                con.execute("UPDATE clientes SET nome = ? WHERE id = ?", (cliente["nome"], linha["id"]))
            return linha["id"]
    cur = con.execute("INSERT INTO clientes (nome, cpf) VALUES (?, ?)", (cliente.get("nome"), cpf))
    return cur.lastrowid


def _montar(con, linha) -> dict | None:
    neg = banco.linha_para_dict(linha)
    if neg is None:
        return None
    neg.pop("seq", None)
    cid = neg.pop("cliente_id", None)
    cli = con.execute("SELECT * FROM clientes WHERE id = ?", (cid,)).fetchone() if cid else None
    neg["cliente"] = dict(cli) if cli else None
    if neg.get("status") == "aberta":
        neg["status"] = "aberto"
    neg["status_rotulo"] = rotulo_status(neg.get("etapa_atual"), neg.get("status"))
    neg["finalizado"] = neg.get("status") in FINAIS
    return neg


def _historico(con, negociacao_id: str, etapa: str | None, status: str | None,
               detalhe: str | None, origem: str | None) -> None:
    con.execute("INSERT INTO negociacoes_historico (negociacao_id, etapa, status, detalhe, origem) "
                "VALUES (?, ?, ?, ?, ?)", (negociacao_id, etapa, status, detalhe, origem))


def criar(cliente: dict | None = None, etapa: str = "solicitacao", dados: dict | None = None,
          status: str = "aberto", detalhe: str | None = "Chamado aberto") -> dict:
    with banco.conexao() as con:
        cid = _cliente(con, cliente)
        cur = con.execute(
            "INSERT INTO negociacoes (cliente_id, etapa_atual, status, status_detalhe, dados) VALUES (?, ?, ?, ?, ?)",
            (cid, etapa, status, detalhe, json.dumps({etapa: dados or {}}, ensure_ascii=False, default=str)))
        nid = f"N-{cur.lastrowid:04d}"
        con.execute("UPDATE negociacoes SET id = ? WHERE seq = ?", (nid, cur.lastrowid))
        _historico(con, nid, etapa, status, detalhe, etapa)
        neg = _montar(con, con.execute("SELECT * FROM negociacoes WHERE id = ?", (nid,)).fetchone())
    eventos.registrar(etapa, "negociacao_criada", {"negociacao": nid}, negociacao=nid)
    return neg


def obter(negociacao_id: str | None) -> dict | None:
    if not negociacao_id:
        return None
    with banco.conexao() as con:
        return _montar(con, con.execute("SELECT * FROM negociacoes WHERE id = ?", (negociacao_id,)).fetchone())


def atualizar_etapa(negociacao_id: str, etapa: str, dados: dict, mesclar: bool = True,
                    avancar: bool = True, status: str | None = None,
                    detalhe: str | None = None) -> dict | None:
    """Grava `dados` em dados[etapa] (mesclando com o que já havia, por padrão).
    Com `avancar`, marca `etapa` como etapa atual; ao ENTRAR numa etapa nova o
    status vira "em_andamento" (salvo se `status` for passado) e o histórico
    ganha uma linha. `status`/`detalhe` também podem ser passados aqui."""
    if status is not None and status not in STATUS:
        raise ValueError(f"status inválido: {status} (use um de {sorted(STATUS)})")
    with banco.conexao() as con:
        linha = con.execute("SELECT dados, etapa_atual, status FROM negociacoes WHERE id = ?",
                            (negociacao_id,)).fetchone()
        if linha is None:
            return None
        todos = json.loads(linha["dados"] or "{}")
        todos[etapa] = ({**todos.get(etapa, {}), **dados} if mesclar else dict(dados))
        sets = ["dados = ?", "atualizada_em = datetime('now')"]
        valores: list = [json.dumps(todos, ensure_ascii=False, default=str)]
        mudou_etapa = avancar and linha["etapa_atual"] != etapa
        novo_status = status or ("em_andamento" if mudou_etapa and linha["status"] not in FINAIS else None)
        if avancar:
            sets.append("etapa_atual = ?")
            valores.append(etapa)
        if novo_status:
            sets.append("status = ?")
            valores.append(novo_status)
        if detalhe is not None or mudou_etapa:
            sets.append("status_detalhe = ?")
            valores.append(detalhe)
        con.execute(f"UPDATE negociacoes SET {', '.join(sets)} WHERE id = ?", (*valores, negociacao_id))
        if mudou_etapa or (novo_status and novo_status != linha["status"]) or detalhe:
            _historico(con, negociacao_id, etapa if avancar else linha["etapa_atual"],
                       novo_status or linha["status"], detalhe, etapa)
        neg = _montar(con, con.execute("SELECT * FROM negociacoes WHERE id = ?", (negociacao_id,)).fetchone())
    eventos.registrar(etapa, "negociacao_atualizada", {"negociacao": negociacao_id, "campos": sorted(dados)},
                      negociacao=negociacao_id)
    return neg


def definir_status(negociacao_id: str, status: str, etapa: str | None = None,
                   detalhe: str | None = None, dados: dict | None = None, origem: str | None = None) -> dict | None:
    """Muda o status (e, se `etapa` vier, a etapa atual) e registra no histórico.
    Ex.: definir_status(id, "aguardando_cliente", etapa="proposta", detalhe="Proposta enviada")."""
    if status not in STATUS:
        raise ValueError(f"status inválido: {status} (use um de {sorted(STATUS)})")
    with banco.conexao() as con:
        linha = con.execute("SELECT dados, etapa_atual FROM negociacoes WHERE id = ?", (negociacao_id,)).fetchone()
        if linha is None:
            return None
        etapa_final = etapa or linha["etapa_atual"]
        sets = ["status = ?", "status_detalhe = ?", "etapa_atual = ?", "atualizada_em = datetime('now')"]
        valores: list = [status, detalhe, etapa_final]
        if dados:
            todos = json.loads(linha["dados"] or "{}")
            todos[etapa_final] = {**todos.get(etapa_final, {}), **dados}
            sets.append("dados = ?")
            valores.append(json.dumps(todos, ensure_ascii=False, default=str))
        con.execute(f"UPDATE negociacoes SET {', '.join(sets)} WHERE id = ?", (*valores, negociacao_id))
        _historico(con, negociacao_id, etapa_final, status, detalhe, origem or etapa_final)
        neg = _montar(con, con.execute("SELECT * FROM negociacoes WHERE id = ?", (negociacao_id,)).fetchone())
    eventos.registrar(etapa_final, "status_alterado",
                      {"negociacao": negociacao_id, "status": status, "detalhe": detalhe}, negociacao=negociacao_id)
    return neg


def historico(negociacao_id: str) -> list[dict]:
    """Linha do tempo do chamado (mais antigo primeiro), com rótulo humano."""
    with banco.conexao() as con:
        linhas = con.execute("SELECT * FROM negociacoes_historico WHERE negociacao_id = ? ORDER BY id",
                             (negociacao_id,)).fetchall()
    itens = []
    for l in linhas:
        d = dict(l)
        d["rotulo"] = rotulo_status(d.get("etapa"), d.get("status"))
        itens.append(d)
    return itens


def atualizar_cliente(negociacao_id: str, nome: str | None = None, cpf: str | None = None) -> dict | None:
    with banco.conexao() as con:
        cid = _cliente(con, {"nome": nome, "cpf": cpf})
        con.execute("UPDATE negociacoes SET cliente_id = ?, atualizada_em = datetime('now') WHERE id = ?",
                    (cid, negociacao_id))
    return obter(negociacao_id)


def listar(limite: int = 50, etapa: str | None = None, status: str | None = None,
           em_andamento: bool = False) -> list[dict]:
    """Mais recentes primeiro. `em_andamento=True` esconde concluídos/cancelados."""
    filtros, valores = [], []
    if etapa:
        filtros.append("etapa_atual = ?")
        valores.append(etapa)
    if status:
        filtros.append("status = ?")
        valores.append(status)
    if em_andamento:
        filtros.append("status NOT IN ('concluido', 'cancelado')")
    onde = ("WHERE " + " AND ".join(filtros)) if filtros else ""
    with banco.conexao() as con:
        linhas = con.execute(f"SELECT * FROM negociacoes {onde} ORDER BY atualizada_em DESC, seq DESC LIMIT ?",
                             (*valores, int(limite))).fetchall()
        return [_montar(con, l) for l in linhas]
