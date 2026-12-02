"""
instagram_token.py
------------------
Guarda e renova sozinho a chave (token) do Instagram do @clube.doquero.

Como funciona:
  1. Na pagina /instagram-robo tem o botao "Conectar Instagram". Ele leva para
     o Instagram, a Keiti autoriza, e o Instagram devolve um "code" para
     /instagram/conectado.
  2. Este modulo troca o code por uma chave de 60 dias e guarda no Upstash
     (chave "instagram:token"). Ninguem precisa copiar/colar nada.
  3. A cada execucao do Railway, renovar_se_preciso() pede uma chave nova
     quando faltam menos de 45 dias para vencer (a Meta deixa renovar uma
     chave valida com mais de 24h). Assim ela nunca vence.

Variaveis de ambiente (so no Render):
    INSTAGRAM_APP_SECRET   -> "Chave secreta do app do Instagram" (Meta for Developers)
    INSTAGRAM_APP_ID       -> opcional (padrao: o ID do app Radar Afiliados-IG)
    INSTAGRAM_REDIRECT_URI -> opcional (padrao: endereco do Render)

O token NUNCA e impresso nem vai para log: so os primeiros caracteres.
"""

from __future__ import annotations

import os
import time
from urllib.parse import urlencode

import requests

import whatsapp_dados as dados

CHAVE = "instagram:token"
CHAVE_TENTATIVA = "instagram:token_tentativa"
APP_ID = os.environ.get("INSTAGRAM_APP_ID", "").strip() or "3154684664922559"
REDIRECT_URI = (os.environ.get("INSTAGRAM_REDIRECT_URI", "").strip()
                or "https://radar-afiliados-web.onrender.com/instagram/conectado")
PERMISSOES = ("instagram_business_basic,instagram_business_content_publish,"
              "instagram_business_manage_comments,instagram_business_manage_messages")
RENOVAR_COM_MENOS_DE_S = 45 * 86400  # renova quando faltar menos que isso
DIA_S = 86400


class ErroToken(Exception):
    pass


def _segredo() -> str:
    segredo = os.environ.get("INSTAGRAM_APP_SECRET", "").strip()
    if not segredo:
        try:
            from credenciais_locais import INSTAGRAM_APP_SECRET as segredo  # type: ignore
        except ImportError:
            segredo = ""
    if not segredo:
        raise ErroToken("Falta a INSTAGRAM_APP_SECRET no Render (chave secreta do app do Instagram).")
    return segredo


def _erro_da_meta(resp) -> str:
    try:
        corpo = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}"
    erro = corpo.get("error")
    if isinstance(erro, dict):
        return f"HTTP {resp.status_code}: {erro.get('message') or erro.get('type')}"
    return f"HTTP {resp.status_code}: {corpo.get('error_message') or erro or 'sem detalhe'}"


# ------------------------------------------------------------------ leitura

def guardado() -> dict:
    """O que esta no cofrinho: {token, expira_em, renovado_em, username, user_id}."""
    try:
        return dados._ler_json(CHAVE, {}) or {}
    except Exception:  # noqa: BLE001 - sem Upstash, cai no token do ambiente
        return {}


def resumo() -> dict:
    """Para mostrar na tela, sem o token."""
    salvo = guardado()
    expira = float(salvo.get("expira_em") or 0)
    return {
        "conectado": bool(salvo.get("token")),
        "username": salvo.get("username") or "",
        "dias_restantes": int((expira - time.time()) // DIA_S) if expira else None,
        "renovado_em": salvo.get("renovado_em") or "",
        "ultimo_erro": salvo.get("ultimo_erro") or "",
    }


def senha_do_webhook() -> str:
    """Senha de verificacao que a Keiti cola no painel da Meta (Webhooks).
    Derivada da chave secreta do app: nao precisa de variavel nova no Render."""
    import hashlib
    import hmac

    return hmac.new(_segredo().encode(), b"radar-webhook-instagram", hashlib.sha256).hexdigest()[:24]


def assinatura_ok(corpo: bytes, assinatura: str) -> bool:
    """Confere que o aviso veio mesmo da Meta (cabecalho X-Hub-Signature-256)."""
    import hashlib
    import hmac

    esperado = "sha256=" + hmac.new(_segredo().encode(), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, str(assinatura or ""))


def usar_token_atual() -> None:
    """O site fica ligado dias seguidos: antes de responder, pega o token mais novo do cofrinho."""
    token = str(guardado().get("token") or "")
    if token:
        _aplicar(token)


def _aplicar(token: str) -> None:
    """Faz o modulo de publicar usar o token novo ja, sem reiniciar."""
    from web import instagram_publish as ig

    ig.INSTAGRAM_ACCESS_TOKEN = token
    ig._HOST = "graph.instagram.com" if token.startswith("IG") else "graph.facebook.com"
    ig.BASE_URL = f"https://{ig._HOST}/{ig.API_VERSION}"


def _gravar(token: str, expira_em_s: int, extra: dict | None = None) -> dict:
    salvo = guardado()
    salvo.update(extra or {})
    salvo.update({
        "token": token,
        "expira_em": time.time() + int(expira_em_s or 60 * DIA_S),
        "renovado_em": dados.agora_brasil().strftime("%d/%m/%Y %H:%M"),
        "ultimo_erro": "",
    })
    dados._gravar_json(CHAVE, salvo)
    _aplicar(token)
    return salvo


# ------------------------------------------------------------------ conectar (botao)

def url_de_autorizacao(estado: str) -> str:
    return "https://www.instagram.com/oauth/authorize?" + urlencode({
        "enable_fb_login": "0",
        "force_authentication": "1",
        "client_id": APP_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": PERMISSOES,
        "state": estado,
    })


def conectar_com_codigo(code: str) -> dict:
    """Troca o code do Instagram por uma chave de 60 dias e guarda no cofrinho."""
    segredo = _segredo()
    code = (code or "").split("#")[0].strip()
    resp = requests.post("https://api.instagram.com/oauth/access_token", data={
        "client_id": APP_ID,
        "client_secret": segredo,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI,
        "code": code,
    }, timeout=30)
    if resp.status_code >= 400:
        raise ErroToken("O Instagram recusou a autorizacao (" + _erro_da_meta(resp) + ").")
    corpo = resp.json()
    if isinstance(corpo.get("data"), list) and corpo["data"]:
        corpo = corpo["data"][0]
    curto = corpo.get("access_token")
    if not curto:
        raise ErroToken("O Instagram nao devolveu a chave.")

    resp = requests.get("https://graph.instagram.com/access_token", params={
        "grant_type": "ig_exchange_token",
        "client_secret": segredo,
        "access_token": curto,
    }, timeout=30)
    if resp.status_code >= 400:
        raise ErroToken("Nao consegui a chave de 60 dias (" + _erro_da_meta(resp) + ").")
    longo = resp.json()

    resp = requests.get("https://graph.instagram.com/v22.0/me",
                        params={"fields": "user_id,username", "access_token": longo["access_token"]},
                        timeout=30)
    conta = resp.json() if resp.status_code < 400 else {}
    return _gravar(longo["access_token"], longo.get("expires_in"), {
        "username": conta.get("username") or "",
        "user_id": str(conta.get("user_id") or corpo.get("user_id") or ""),
    })


# ------------------------------------------------------------------ renovar (Railway)

def renovar_se_preciso() -> str:
    """Chamado a cada execucao do Railway. Renova perto do vencimento. Nunca levanta erro."""
    salvo = guardado()
    token = salvo.get("token") or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    if not token:
        return "sem chave"
    if salvo.get("token"):
        falta = float(salvo.get("expira_em") or 0) - time.time()
        if falta > RENOVAR_COM_MENOS_DE_S:
            return f"ok ({int(falta // DIA_S)} dias)"
    # Nao insistir mais de uma vez a cada 6h se der erro.
    try:
        ultima = float(dados._ler_json(CHAVE_TENTATIVA, {}).get("quando") or 0)
        if time.time() - ultima < 6 * 3600:
            return "aguardando nova tentativa"
        dados._gravar_json(CHAVE_TENTATIVA, {"quando": time.time()})
    except Exception:  # noqa: BLE001
        pass
    try:
        resp = requests.get("https://graph.instagram.com/refresh_access_token",
                            params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=30)
        if resp.status_code >= 400:
            raise ErroToken(_erro_da_meta(resp))
        novo = resp.json()
        _gravar(novo["access_token"], novo.get("expires_in"))
        return "renovada"
    except Exception as erro:  # noqa: BLE001
        try:
            if salvo:
                salvo["ultimo_erro"] = str(erro)[:200]
                dados._gravar_json(CHAVE, salvo)
        except Exception:  # noqa: BLE001
            pass
        return f"falhou: {str(erro)[:120]}"
