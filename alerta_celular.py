"""
alerta_celular.py
-----------------
Manda um aviso no celular da Keiti pelo app gratuito "ntfy" (Android/iPhone).

Como funciona: o aviso vai para um "canal" (topico) com nome sorteado, guardado
no Upstash (nao fica no GitHub, que e' publico). Quem assina esse canal no app
ntfy recebe a notificacao na hora. O nome do canal aparece na pagina /whatsapp,
com o botao para assinar e o botao de teste.

Nunca derruba quem chamou: se o aviso falhar, so devolve False.
"""

from __future__ import annotations

import secrets

import requests

import whatsapp_dados as dados

SERVIDOR = "https://ntfy.sh"
CHAVE_TOPICO = "alerta:ntfy_topico"
LINK_PAGINA_WHATSAPP = "https://radar-afiliados-web.onrender.com/whatsapp#chip"


def topico() -> str:
    """Nome do canal de avisos; na primeira vez, sorteia um e guarda."""
    nome = dados._ler_json(CHAVE_TOPICO, "")
    if not nome:
        nome = "clubedoquero-" + secrets.token_hex(6)
        dados._gravar_json(CHAVE_TOPICO, nome)
    return nome


def link_assinar() -> str:
    return f"{SERVIDOR}/{topico()}"


def avisar(titulo: str, texto: str, chave: str = "", horas: float = 3,
           urgente: bool = True, link: str = "") -> bool:
    """Manda o aviso. Com `chave`, o mesmo aviso sai no maximo 1 vez a cada
    `horas` (para nao tocar o celular a cada 10 minutos)."""
    try:
        if chave and dados._cmd(["SET", f"alerta:enviado:{chave}", "1", "NX",
                                 "EX", str(int(horas * 3600))]) != "OK":
            return False
        corpo = {
            "topic": topico(),
            "title": titulo,
            "message": texto,
            "priority": 5 if urgente else 3,
            "tags": ["rotating_light"] if urgente else ["white_check_mark"],
        }
        if link:
            corpo["click"] = link
        resp = requests.post(SERVIDOR, json=corpo, timeout=15)
        resp.raise_for_status()
        return True
    except (RuntimeError, requests.RequestException) as erro:
        print(f"Aviso no celular falhou: {erro}")
        return False


def liberar(chave: str) -> None:
    """Esquece que o aviso `chave` ja foi mandado (o proximo sai na hora)."""
    try:
        dados._cmd(["DEL", f"alerta:enviado:{chave}"])
    except RuntimeError:
        pass


def gemini_sem_credito() -> None:
    """Chamado quando o Gemini responde HTTP 402 (credito pre-pago acabou).
    Avisa no maximo 1 vez a cada 12 horas."""
    avisar("Gemini sem crédito",
           "O saldo pré-pago do Gemini acabou: carrossel, conferência de fotos e nomes curtos "
           "param até comprar créditos. Toque para abrir o faturamento do AI Studio.",
           chave="gemini_402", horas=12, link="https://aistudio.google.com/billing")


def conferir_resposta_gemini(resposta) -> None:
    """Use logo depois de cada chamada ao Gemini: se for 402, avisa no celular."""
    try:
        if getattr(resposta, "status_code", 0) == 402:
            gemini_sem_credito()
    except Exception:  # noqa: BLE001 - o aviso nunca atrapalha quem chamou
        pass
