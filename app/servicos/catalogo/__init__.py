"""Etapa 2 — Catálogo e dúvidas (RAG). Ver routers/catalogo.py.

API usada por outras etapas (sem editar arquivos deste módulo):
    from app.servicos.catalogo import indice
    indice.adicionar_documento(titulo, texto, origem="pesquisa")   # entra no índice do RAG
    from app.servicos.catalogo import estoque
    estoque.obter("V-001")
"""
