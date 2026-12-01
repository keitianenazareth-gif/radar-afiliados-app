"""
espelho.py
----------
A Curadora "garimpa" outros grupos de ofertas em que o chip do robo esta.
So LE as mensagens (nunca manda nada nesses grupos).

A cada 10 minutos (junto com o robo, no Railway):
    - le as mensagens novas de cada grupo (pela Evolution API);
    - acha os links das ofertas;
    - Shopee: descobre o produto, confere filtros e nota da Curadora e, se for
      boa, guarda como candidata. Na rodada, ela entra junto com as buscas
      e sai com o LINK DA KEITI (o robo gera o link de afiliada dela);
    - Amazon, Mercado Livre, Shein, Temu, Magalu: vao para a lista
      "para converter" do Escritorio (nao tem troca automatica de link).

Nada sai com o link de outra pessoa.

Upstash:
    espelho:grupos       {"quando", "grupos": [{"id", "nome"}]}  (renova a cada 6h)
    espelho:ultimo       {grupo_id: timestamp da ultima mensagem lida}
    espelho:ultimo_leitura {grupo_id: quando o grupo foi lido} (o mais antigo vai primeiro)
    espelho:candidatas   [{"quando", "grupo", "produto": {...}}]   (vale 24h)
    espelho:converter    [{"quando", "loja", "link", "texto", "grupo"}] (vale 48h)
    espelho:resumo       numeros do dia para o Escritorio
"""

from __future__ import annotations

import re
import time

import requests

import whatsapp_dados as dados

CHAVE_GRUPOS = "espelho:grupos"
CHAVE_ULTIMO = "espelho:ultimo"
CHAVE_CANDIDATAS = "espelho:candidatas"
CHAVE_CONVERTER = "espelho:converter"
CHAVE_RESUMO = "espelho:resumo"

VALIDADE_CANDIDATA_S = 24 * 3600
VALIDADE_CONVERTER_S = 48 * 3600
IDADE_MAXIMA_MSG_S = 3 * 3600      # mensagem mais velha que isso nao vale mais (preco muda)
MENSAGENS_POR_GRUPO = 40
MAX_LINKS_POR_EXECUCAO = 30
TEMPO_MAXIMO_S = 4 * 60            # nao pode atrasar a rodada
MAX_CONVERTER = 40

_URL = re.compile(r"https?://[^\s<>\"'*]+", re.I)
LOJAS = [
    ("Shopee", ("shopee.com.br", "s.shopee.com.br", "shp.ee", "shope.ee")),
    ("Amazon", ("amazon.com.br", "amzn.to", "a.co/")),
    ("Mercado Livre", ("mercadolivre.com", "mercadolibre.com", "meli.la", "mlb.")),
    ("Shein", ("shein.com", "onelink.shein")),
    ("Temu", ("temu.com", "temu.to")),
    ("Magalu", ("magazineluiza", "magalu", "divulgador.magalu")),
]


def loja_do_link(link: str) -> str:
    baixo = link.lower()
    for loja, dominios in LOJAS:
        if any(d in baixo for d in dominios):
            return loja
    return ""


def texto_da_mensagem(registro: dict) -> str:
    msg = registro.get("message") or {}
    for caminho in (("conversation",), ("extendedTextMessage", "text"), ("imageMessage", "caption"),
                    ("videoMessage", "caption")):
        valor = msg
        for parte in caminho:
            valor = valor.get(parte) if isinstance(valor, dict) else None
        if isinstance(valor, str) and valor.strip():
            return valor
    return ""


# ------------------------------------------------------------------ Shopee

def ids_shopee(link: str) -> tuple[str, str] | None:
    """(shopId, itemId) de um link da Shopee; abre o link curto se precisar."""
    def achar(url):
        for padrao in (r"-i\.(\d+)\.(\d+)", r"/product/(\d+)/(\d+)", r"shopee\.com\.br/[^/?#]+/(\d+)/(\d+)"):
            m = re.search(padrao, url)
            if m:
                return m.group(1), m.group(2)
        return None

    ids = achar(link)
    if ids:
        return ids
    try:
        resp = requests.get(link, allow_redirects=True, timeout=12,
                            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13)"})
        return achar(resp.url)
    except requests.RequestException:
        return None


def produto_shopee(shop_id: str, item_id: str) -> dict | None:
    import shopee

    consulta = ("{ productOfferV2(itemId: %d, shopId: %d, limit: 1){ nodes { itemId productName "
                "priceMin priceDiscountRate sales ratingStar imageUrl offerLink productLink shopId "
                "commission } } }" % (int(item_id), int(shop_id)))
    for tentativa in range(3):
        try:
            nodes = shopee._chamar_graphql(consulta)["productOfferV2"]["nodes"] or []
            return nodes[0] if nodes else None
        except Exception:
            time.sleep(1.5 * (tentativa + 1))
    return None


# ------------------------------------------------------------------ Evolution

def grupos_fonte() -> list:
    """Todos os grupos do chip, menos o do Clube (a Keiti escolheu "todos")."""
    import robo_whatsapp as robo

    salvo = dados._ler_json(CHAVE_GRUPOS, {})
    if salvo.get("grupos") and time.time() - float(salvo.get("quando") or 0) < 6 * 3600:
        grupos = salvo["grupos"]
    else:
        grupos = robo.listar_grupos()
        dados._gravar_json(CHAVE_GRUPOS, {"quando": time.time(), "grupos": grupos})
    destino = robo.grupo_destino()
    return [g for g in grupos if g.get("id") and g.get("id") != destino]


def mensagens_do_grupo(grupo_id: str) -> list:
    import robo_whatsapp as robo

    instancia = robo._env("WHATSAPP_INSTANCIA")
    corpo = {"where": {"key": {"remoteJid": grupo_id}}, "page": 1, "offset": MENSAGENS_POR_GRUPO}
    resposta = robo._evolution("POST", f"/chat/findMessages/{instancia}", corpo)
    if isinstance(resposta, dict):
        registros = (resposta.get("messages") or {}).get("records") if isinstance(resposta.get("messages"), dict) \
            else resposta.get("messages")
    else:
        registros = resposta
    return [r for r in (registros or []) if isinstance(r, dict)]


# ------------------------------------------------------------------ coleta

def _guardar_lista(chave: str, novos: list, validade: float, chave_unica: str, maximo: int = 200) -> int:
    agora = time.time()
    lista = [i for i in dados._ler_json(chave, []) if agora - float(i.get("quando") or 0) < validade]
    vistos = {i.get(chave_unica) for i in lista}
    entraram = 0
    for item in novos:
        if item.get(chave_unica) not in vistos:
            vistos.add(item.get(chave_unica))
            lista.insert(0, item)
            entraram += 1
    dados._gravar_json(chave, lista[:maximo])
    return entraram


def coletar() -> dict:
    """Le as mensagens novas dos grupos e separa as ofertas. Nunca levanta erro."""
    import curadoria
    import robo_whatsapp as robo

    inicio = time.time()
    resumo = {"grupos": 0, "mensagens": 0, "links": 0, "shopee_boas": 0, "shopee_fracas": 0,
              "converter": 0, "erros": []}
    if robo.conexao_configurada():
        resumo["erros"].append("WhatsApp nao configurado aqui.")
        return resumo
    try:
        grupos = grupos_fonte()
    except Exception as erro:
        resumo["erros"].append(f"nao consegui listar os grupos: {erro}")
        return resumo
    ultimo = dados._ler_json(CHAVE_ULTIMO, {})
    # Quem foi lido ha mais tempo vai primeiro: assim o limite de links por vez
    # nao deixa os ultimos grupos da lista sempre de fora.
    lidos = dados._ler_json(CHAVE_ULTIMO + "_leitura", {})
    grupos.sort(key=lambda g: float(lidos.get(g["id"]) or 0))
    config = dados.ler_config()
    bloqueadas = config.get("palavras_bloqueadas") or []
    try:
        em_alta = list(curadoria.escolha_do_dia().get("termos") or [])
    except Exception:
        em_alta = []
    historico = dados.ids_recentes(dados.ler_historico())

    links_vistos, candidatas, converter = set(), [], []
    for grupo in grupos:
        if time.time() - inicio > TEMPO_MAXIMO_S or resumo["links"] >= MAX_LINKS_POR_EXECUCAO:
            break
        try:
            registros = mensagens_do_grupo(grupo["id"])
        except Exception as erro:
            resumo["erros"].append(f"{grupo.get('nome')}: {erro}")
            continue
        resumo["grupos"] += 1
        lidos[grupo["id"]] = time.time()
        limite =max(float(ultimo.get(grupo["id"]) or 0), time.time() - IDADE_MAXIMA_MSG_S)
        mais_nova = float(ultimo.get(grupo["id"]) or 0)
        for registro in registros:
            quando = float(registro.get("messageTimestamp") or 0)
            if quando <= limite or (registro.get("key") or {}).get("fromMe"):
                continue
            mais_nova = max(mais_nova, quando)
            texto = texto_da_mensagem(registro)
            if not texto:
                continue
            resumo["mensagens"] += 1
            for link in _URL.findall(texto):
                link = link.rstrip(").,!;")
                loja = loja_do_link(link)
                if not loja or link in links_vistos or resumo["links"] >= MAX_LINKS_POR_EXECUCAO:
                    continue
                links_vistos.add(link)
                resumo["links"] += 1
                if loja == "Shopee":
                    ids = ids_shopee(link)
                    p = produto_shopee(*ids) if ids else None
                    if not p or str(p.get("itemId")) in historico:
                        continue
                    p["_espelho"] = grupo.get("nome")
                    nota = curadoria.nota_da_oferta(p, em_alta)
                    if robo._passa_no_filtro(p, bloqueadas) and nota >= curadoria.NOTA_MINIMA:
                        resumo["shopee_boas"] += 1
                        candidatas.append({"quando": time.time(), "grupo": grupo.get("nome"),
                                           "item": str(p.get("itemId")), "nota": nota, "produto": p})
                    else:
                        resumo["shopee_fracas"] += 1
                else:
                    primeira_linha = next((l.strip(" *_~") for l in texto.splitlines() if l.strip(" *_~")), "")
                    converter.append({"quando": time.time(), "loja": loja, "link": link,
                                      "texto": primeira_linha[:120], "grupo": grupo.get("nome")})
        if mais_nova:
            ultimo[grupo["id"]] = mais_nova

    dados._gravar_json(CHAVE_ULTIMO, ultimo)
    dados._gravar_json(CHAVE_ULTIMO + "_leitura", lidos)
    if candidatas:
        _guardar_lista(CHAVE_CANDIDATAS, candidatas, VALIDADE_CANDIDATA_S, "item")
    if converter:
        resumo["converter"] = _guardar_lista(CHAVE_CONVERTER, converter, VALIDADE_CONVERTER_S, "link",
                                             MAX_CONVERTER)
    _somar_resumo(resumo)
    print(f"Espelho: {resumo['grupos']} grupos, {resumo['mensagens']} mensagens novas, "
          f"{resumo['shopee_boas']} boas da Shopee, {resumo['converter']} para converter.")
    return resumo


def _somar_resumo(resumo: dict) -> None:
    hoje = dados.agora_brasil().strftime("%Y-%m-%d")
    total = dados._ler_json(CHAVE_RESUMO, {})
    if total.get("data") != hoje:
        total = {"data": hoje, "mensagens": 0, "shopee_boas": 0, "shopee_fracas": 0, "converter": 0}
    for campo in ("mensagens", "shopee_boas", "shopee_fracas", "converter"):
        total[campo] = int(total.get(campo) or 0) + int(resumo.get(campo) or 0)
    total["grupos"] = resumo.get("grupos", 0)
    total["ultima"] = dados.agora_brasil().strftime("%H:%M")
    total["erros"] = resumo.get("erros", [])[:3]
    dados._gravar_json(CHAVE_RESUMO, total)


def candidatas() -> list:
    """Produtos da Shopee vindos de outros grupos, para entrar na rodada."""
    agora = time.time()
    saida = []
    for item in dados._ler_json(CHAVE_CANDIDATAS, []):
        if agora - float(item.get("quando") or 0) < VALIDADE_CANDIDATA_S and item.get("produto"):
            p = dict(item["produto"])
            p["_espelho"] = item.get("grupo") or "outro grupo"
            saida.append(p)
    return saida


def para_converter() -> list:
    agora = time.time()
    return [i for i in dados._ler_json(CHAVE_CONVERTER, [])
            if agora - float(i.get("quando") or 0) < VALIDADE_CONVERTER_S]


def ler_resumo() -> dict:
    return dados._ler_json(CHAVE_RESUMO, {})
