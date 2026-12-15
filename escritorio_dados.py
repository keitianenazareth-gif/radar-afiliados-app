"""
escritorio_dados.py
-------------------
O "Escritorio" da equipe de robos: o Diario de decisoes e a ultima conferencia
do vigia. Fica no mesmo Upstash dos robos (whatsapp_dados).

    escritorio:diario   decisoes que a equipe tomou sozinha (mais nova primeiro)
    escritorio:vigia    resultado da ultima conferencia do vigia

Cada decisao pode trazer um "desfazer": o que gravar de volta para voltar ao
que era antes. Tipos de desfazer conhecidos:
    {"tipo": "config_whatsapp", "campos": {...}}   -> volta campos da pagina /whatsapp
    {"tipo": "config_instagram", "campos": {...}}  -> volta campos da pagina /instagram-robo
    {"tipo": "curadoria_dia", "data": "AAAA-MM-DD"} -> desliga as buscas da Curadora naquele dia
"""

from __future__ import annotations

import uuid

import whatsapp_dados as dados

CHAVE_DIARIO = "escritorio:diario"
CHAVE_VIGIA = "escritorio:vigia"
MAX_DIARIO = 200

# Quem trabalha no escritorio (a ordem e' a das mesas na sala).
AGENTES = {
    "gerente": "Gerente",
    "garimpeiro": "Garimpeiro",
    "atendente": "Atendente",
    "criador": "Especialista",
    "curadora": "Curadora",
    "convites": "Convites",
    "videomaker": "Videomaker",
}


def registrar_decisao(agente: str, acao: str, motivo: str, desfazer: dict | None = None) -> dict:
    """Anota no Diario uma decisao tomada sozinha por um agente."""
    item = {
        "id": uuid.uuid4().hex[:10],
        "quando": dados.agora_brasil().strftime("%d/%m %H:%M"),
        "agente": agente,
        "acao": acao,
        "motivo": motivo,
        "desfazer": desfazer,
        "desfeito": "",
    }
    diario = dados._ler_json(CHAVE_DIARIO, [])
    diario.insert(0, item)
    dados._gravar_json(CHAVE_DIARIO, diario[:MAX_DIARIO])
    return item


def ler_diario(limite: int = 50) -> list:
    return dados._ler_json(CHAVE_DIARIO, [])[:limite]


def desfazer(item_id: str) -> dict:
    """Volta o que a decisao mudou. Devolve a decisao (ja marcada como desfeita)."""
    diario = dados._ler_json(CHAVE_DIARIO, [])
    item = next((d for d in diario if d.get("id") == item_id), None)
    if not item:
        raise ValueError("Decisao nao encontrada no Diario.")
    if item.get("desfeito"):
        raise ValueError("Essa decisao ja foi desfeita.")
    volta = item.get("desfazer") or {}
    tipo = volta.get("tipo")
    if tipo == "config_whatsapp":
        dados.salvar_config(volta.get("campos") or {})
    elif tipo == "curadoria_dia":
        # Volta para as categorias fixas da pagina /whatsapp so naquele dia.
        import curadoria

        escolha = dados._ler_json(curadoria.CHAVE_DIA, {})
        if escolha.get("data") == volta.get("data"):
            escolha["desligada"] = True
            dados._gravar_json(curadoria.CHAVE_DIA, escolha)
    elif tipo == "config_instagram":
        import robo_instagram

        robo_instagram.salvar_config(volta.get("campos") or {})
    elif tipo == "especialista_pausar":
        # O story ja publicado some sozinho em 24h; aqui a Especialista para de publicar.
        import especialista_ig

        especialista_ig.salvar_config({"ativo": False})
    elif tipo == "especialista_carrossel":
        # A Meta nao deixa robo apagar post: a Keiti apaga no app. Aqui o robo do QUERO
        # para de responder nesse post e o carrossel automatico fica desligado.
        import especialista_ig
        import robo_instagram

        especialista_ig.salvar_config({"carrossel_ativo": False})
        posts = dict(robo_instagram.ler_config().get("posts") or {})
        posts.pop(str(volta.get("codigo") or ""), None)
        robo_instagram.salvar_config({"posts": posts})
    else:
        raise ValueError("Essa decisao nao tem como ser desfeita automaticamente.")
    item["desfeito"] = dados.agora_brasil().strftime("%d/%m %H:%M")
    dados._gravar_json(CHAVE_DIARIO, diario)
    return item


def gravar_vigia(resultado: dict) -> None:
    dados._gravar_json(CHAVE_VIGIA, resultado)


def ler_vigia() -> dict:
    return dados._ler_json(CHAVE_VIGIA, {})
