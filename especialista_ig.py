"""
especialista_ig.py
------------------
A "Especialista do Instagram" da equipe (mesa "Criador" do Escritorio).
Manual completo: C:\\Projetos\\clubedoquero\\Especialista do Instagram - manual.md

Esta parte roda no Railway (chamada a cada 10 min pelo robo_whatsapp.py) e publica
os STORIES DE ACHADINHO sozinha, nos horarios de HORARIOS:
    1. confere as travas (ligada? robo do QUERO ok? ja publicou nesse horario?)
    2. escolhe 1 oferta da Shopee com foto de ambiente (buscas da Curadora primeiro)
    3. monta a arte v3 (aprovada) com "responde QUERO" no lugar de "link aqui"
    4. publica o story e liga os produtos ao robo do QUERO (Direct)
    5. anota no Diario do Escritorio (Desfazer = pausar a Especialista)

Upstash:
    especialista:config   {"ativo": bool, "horarios": [10, 15]}
    especialista:estado   {"data": "AAAA-MM-DD", "feitos": {"10": {...}}, "tentativas": {"10": n}}
    especialista:usados   {item_id: timestamp}  (nao repetir produto por 30 dias)

O carrossel das 19h (Canva) e o relatorio de domingo sao feitos pelo Claude, fora daqui.
"""

from __future__ import annotations

import os
import tempfile
import time

import whatsapp_dados as dados

CHAVE_CONFIG = "especialista:config"
CHAVE_ESTADO = "especialista:estado"
CHAVE_USADOS = "especialista:usados"
HORARIOS_PADRAO = [10, 15]
JANELA_H = 2            # se passou 2h do horario sem conseguir, desiste daquele horario
MAX_TENTATIVAS = 3      # por horario (cada execucao do Railway e' 1 tentativa)
DIAS_SEM_REPETIR = 30
CHAMADA = "responde QUERO"
HORA_CARROSSEL_PADRAO = 19
CHAVE_DO_CARROSSEL = "carrossel"   # em estado["feitos"] / estado["tentativas"]


# ------------------------------------------------------------------ config

def ler_config() -> dict:
    config = {"ativo": False, "horarios": HORARIOS_PADRAO,
              # carrossel do feed (arte aprovada pela Keiti em 02/12/2026)
              "carrossel_ativo": True, "carrossel_hora": HORA_CARROSSEL_PADRAO}
    config.update(dados._ler_json(CHAVE_CONFIG, {}) or {})
    return config


def salvar_config(novos: dict) -> dict:
    config = ler_config()
    config.update(novos)
    dados._gravar_json(CHAVE_CONFIG, config)
    return config


def ler_estado() -> dict:
    hoje = f"{dados.agora_brasil():%Y-%m-%d}"
    estado = dados._ler_json(CHAVE_ESTADO, {}) or {}
    if estado.get("data") != hoje:
        estado = {"data": hoje, "feitos": {}, "tentativas": {}}
    return estado


def _usados_recentes() -> dict:
    usados = dados._ler_json(CHAVE_USADOS, {}) or {}
    limite = time.time() - DIAS_SEM_REPETIR * 86400
    return {k: v for k, v in usados.items() if float(v) >= limite}


# ------------------------------------------------------------------ travas

def _robo_do_quero_ok() -> str:
    """Devolve "" se o robo do QUERO esta pronto para responder; senao, o motivo."""
    import robo_instagram as ri

    if not ri.ler_config().get("ativo"):
        return "o robô do QUERO está desligado"
    execucao = ri.ler_execucao() or {}
    erro = execucao.get("erro") or execucao.get("erro_direct")
    if erro:
        return f"o robô do QUERO está com erro ({str(erro)[:80]})"
    return ""


def horario_da_vez(config: dict, estado: dict) -> int | None:
    """O horario que deve ser publicado agora, ou None."""
    agora = dados.agora_brasil()
    horas = {int(h) for h in config.get("horarios") or []}
    teste = config.get("teste") or {}
    if teste.get("data") == estado.get("data") and teste.get("hora") is not None:
        horas.add(int(teste["hora"]))  # "story de teste agora", pedido no site (vale so no dia)
    for hora in sorted(horas):
        chave = str(hora)
        if chave in estado["feitos"]:
            continue
        if hora <= agora.hour < hora + JANELA_H and int(estado["tentativas"].get(chave, 0)) < MAX_TENTATIVAS:
            return hora
    return None


# ------------------------------------------------------------------ publicar

def _termos_da_curadora() -> list:
    try:
        import curadoria

        escolha = curadoria.escolha_do_dia()
        return [] if escolha.get("desligada") else list(escolha.get("termos") or [])[:6]
    except Exception:  # noqa: BLE001 - sem Curadora usa as buscas fixas
        return []


def montar_story(evitar: set) -> dict:
    """Escolhe a oferta, monta a arte e sobe no Cloudinary. Nao publica."""
    import robo_whatsapp as rw
    from shopee import numero
    from web import galeria
    from web import stories_dia as sd

    escolhidos = sd.escolher_ofertas(quantidade=1, evitar=evitar, termos=_termos_da_curadora())
    if not escolhidos:
        raise RuntimeError("não achei oferta boa com foto de ambiente agora")
    p, foto = escolhidos[0]
    nome = sd.nome_da_arte(p.get("productName") or "")
    agora = dados.agora_brasil()
    arte = sd.montar_arte(foto, nome, numero(p.get("priceMin")), numero(p.get("priceDiscountRate")),
                          numero(p.get("ratingStar")), numero(p.get("sales")), f"{agora:%d/%m}",
                          chamada=CHAMADA)
    caminho = os.path.join(tempfile.gettempdir(), f"especialista-{p.get('itemId')}.jpg")
    arte.save(caminho, quality=92)
    try:
        enviado = galeria._upload_cloudinary(caminho, "imagem")
    finally:
        os.remove(caminho)
    link = rw.link_afiliado_shopee(p) or str(p.get("offerLink") or "")
    return {
        "item_id": str(p.get("itemId")),
        "nome": nome,
        "titulo": str(p.get("productName") or nome)[:80],
        "foto": str(p.get("imageUrl") or ""),
        "link": link,
        "arte": enviado.get("secure_url", ""),
        "desconto": int(numero(p.get("priceDiscountRate"))),
        "preco": sd._preco(numero(p.get("priceMin"))),
    }


def publicar_story_do_horario(hora: int) -> dict:
    import robo_instagram as ri
    from web.instagram_publish import publicar_story

    usados = _usados_recentes()
    story = montar_story(set(usados))
    if not story["link"].startswith("https://") or not story["arte"]:
        raise RuntimeError("faltou o link de afiliada ou a arte")
    media_id = publicar_story(story["arte"])
    produtos = [{"titulo": story["titulo"], "foto": story["foto"] or story["arte"], "link": story["link"]}]
    ri.ligar_story(media_id, f"Especialista {hora}h: {story['nome']}", produtos)
    usados[story["item_id"]] = time.time()
    dados._gravar_json(CHAVE_USADOS, usados)
    story["media_id"] = media_id
    return story


def _diario(acao: str, motivo: str, volta: dict | None = None) -> None:
    try:
        import escritorio_dados

        escritorio_dados.registrar_decisao("criador", acao, motivo,
                                           volta or {"tipo": "especialista_pausar"})
    except Exception as erro:  # noqa: BLE001
        print(f"  Especialista: nao anotei no Diario ({erro}).")


# ------------------------------------------------------------------ carrossel (19h)

def carrossel_da_vez(config: dict, estado: dict) -> bool:
    """True se e' hora de publicar o carrossel do feed (no maximo 1 por dia)."""
    if CHAVE_DO_CARROSSEL in estado["feitos"]:
        return False
    if int(estado["tentativas"].get(CHAVE_DO_CARROSSEL, 0)) >= MAX_TENTATIVAS:
        return False
    agora = dados.agora_brasil()
    teste = config.get("teste_carrossel") or {}
    if teste.get("data") == estado.get("data") and teste.get("hora") is not None:
        hora = int(teste["hora"])          # "carrossel de teste agora", pedido no site
    elif config.get("carrossel_ativo"):
        hora = int(config.get("carrossel_hora") or HORA_CARROSSEL_PADRAO)
    else:
        return False
    return hora <= agora.hour < hora + JANELA_H


def publicar_carrossel(evitar: set) -> dict:
    """Escolhe, desenha, sobe as laminas, publica e liga ao robo do QUERO."""
    import robo_instagram as ri
    from web import carrossel_dia as cd
    from web import galeria
    from web import instagram_publish as ig

    feito = cd.montar(evitar=evitar, termos=_termos_da_curadora())
    urls = []
    for n, lamina in enumerate(feito["laminas"]):
        caminho = os.path.join(tempfile.gettempdir(), f"carrossel-{int(time.time())}-{n}.jpg")
        lamina.save(caminho, quality=92)
        try:
            urls.append(galeria._upload_cloudinary(caminho, "imagem").get("secure_url", ""))
        finally:
            os.remove(caminho)
    produtos = [{"titulo": p["titulo"], "foto": p["foto"] or urls[i + 1], "link": p["link"]}
                for i, p in enumerate(feito["produtos"]) if p["link"].startswith("https://")]
    if not all(urls) or len(produtos) < cd.MIN_PRODUTOS:
        raise RuntimeError("faltou arte ou link de afiliada de algum produto")
    media_id = ig.publicar_midias([{"tipo": "imagem", "url": u} for u in urls], feito["legenda"])
    try:
        midia = ig.dados_da_midia(media_id)
    except Exception:  # noqa: BLE001 - publicado; so o link que faltou
        midia = {}
    codigo = midia.get("shortcode") or ""
    if codigo:
        ri.ligar_post(codigo, f"Especialista: {feito['titulo']}", produtos)
    return {"media_id": media_id, "codigo": codigo, "link_post": midia.get("permalink", ""),
            "titulo": feito["titulo"], "termo": feito["termo"], "capa": urls[0],
            "itens": [p["item_id"] for p in feito["produtos"]]}


def _rodar_carrossel(config: dict, estado: dict) -> str:
    if not carrossel_da_vez(config, estado):
        return ""
    chave = CHAVE_DO_CARROSSEL
    motivo_trava = _robo_do_quero_ok()
    if motivo_trava:
        estado["feitos"][chave] = {"pulado": motivo_trava}
        dados._gravar_json(CHAVE_ESTADO, estado)
        _diario("Não publiquei o carrossel de hoje",
                f"Trava de segurança: {motivo_trava}. Post com 'comenta QUERO' sem resposta queima a confiança.")
        return f"carrossel pulado: {motivo_trava}"
    estado["tentativas"][chave] = int(estado["tentativas"].get(chave, 0)) + 1
    dados._gravar_json(CHAVE_ESTADO, estado)  # grava antes: se travar, nao repete sem contar
    usados = _usados_recentes()
    try:
        post = publicar_carrossel(set(usados))
    except Exception as erro:  # noqa: BLE001
        estado["ultimo_erro"] = f"carrossel: {str(erro)[:150]}"
        dados._gravar_json(CHAVE_ESTADO, estado)
        if int(estado["tentativas"][chave]) >= MAX_TENTATIVAS:
            _diario("Não consegui publicar o carrossel de hoje", f"Tentei {MAX_TENTATIVAS} vezes: {erro}")
        return f"carrossel erro: {erro}"
    for item in post["itens"]:
        usados[item] = time.time()
    dados._gravar_json(CHAVE_USADOS, usados)
    estado["feitos"][chave] = {"media_id": post["media_id"], "nome": post["titulo"], "arte": post["capa"],
                               "link": post["link_post"], "quando": f"{dados.agora_brasil():%H:%M}"}
    estado.pop("ultimo_erro", None)
    dados._gravar_json(CHAVE_ESTADO, estado)
    _diario(f"Publiquei o carrossel '{post['titulo']}' ({len(post['itens'])} produtos)",
            f"Tema em alta: {post['termo']}. Ligado ao robô do QUERO. Post: {post['link_post'] or post['media_id']}",
            {"tipo": "especialista_carrossel", "codigo": post["codigo"]})
    return f"carrossel publicado {post['media_id']}"


def rodar() -> str:
    """Chamado a cada execucao do Railway. Nunca levanta erro."""
    stories = _rodar_stories()
    try:
        carrossel = _rodar_carrossel(ler_config(), ler_estado())
    except Exception as erro:  # noqa: BLE001 - a Especialista nunca derruba o robo
        carrossel = f"carrossel falhou: {type(erro).__name__}: {erro}"
    return " · ".join(r for r in (stories, carrossel) if r)


def _rodar_stories() -> str:
    try:
        config = ler_config()
        if not config.get("ativo"):
            return "desligada"
        estado = ler_estado()
        hora = horario_da_vez(config, estado)
        if hora is None:
            return "nada para agora"
        chave = str(hora)
        motivo_trava = _robo_do_quero_ok()
        if motivo_trava:
            estado["feitos"][chave] = {"pulado": motivo_trava}
            dados._gravar_json(CHAVE_ESTADO, estado)
            _diario(f"Não publiquei o story das {hora}h",
                    f"Trava de segurança: {motivo_trava}. Story com 'responde QUERO' sem resposta queima a confiança.")
            return f"pulado: {motivo_trava}"

        estado["tentativas"][chave] = int(estado["tentativas"].get(chave, 0)) + 1
        dados._gravar_json(CHAVE_ESTADO, estado)  # grava antes: se travar, nao repete sem contar
        try:
            story = publicar_story_do_horario(hora)
        except Exception as erro:  # noqa: BLE001
            estado["ultimo_erro"] = f"{hora}h: {str(erro)[:150]}"
            dados._gravar_json(CHAVE_ESTADO, estado)
            if int(estado["tentativas"][chave]) >= MAX_TENTATIVAS:
                _diario(f"Não consegui publicar o story das {hora}h", f"Tentei {MAX_TENTATIVAS} vezes: {erro}")
            return f"erro: {erro}"

        estado["feitos"][chave] = {"media_id": story["media_id"], "nome": story["nome"],
                                   "arte": story["arte"], "link": story["link"],
                                   "quando": f"{dados.agora_brasil():%H:%M}"}
        estado.pop("ultimo_erro", None)  # deu certo: o aviso antigo sai do cartao
        dados._gravar_json(CHAVE_ESTADO, estado)
        _diario(f"Publiquei o story das {hora}h: {story['nome']}",
                f"-{story['desconto']}% OFF, a partir de R$ {story['preco']}. "
                f"Ligado ao robô do QUERO. Arte: {story['arte']}")
        return f"publicado {story['media_id']}"
    except Exception as erro:  # noqa: BLE001 - a Especialista nunca derruba o robo
        return f"falhou: {type(erro).__name__}: {erro}"
