"""
especialista_ig.py
------------------
A "Especialista do Instagram" da equipe (mesa "Criador" do Escritorio).
Manual completo: C:\\Projetos\\clubedoquero\\Especialista do Instagram - manual.md

Esta parte roda no Railway (chamada a cada 10 min pelo robo_whatsapp.py) e publica
os STORIES DE ACHADINHO sozinha, STORIES_POR_DIA vezes por dia, espalhados entre
INICIO_STORIES e FIM_STORIES (a Keiti pediu 20 por dia em 03/12/2026):
    1. confere as travas (ligada? robo do QUERO ok? ja publicou nesse horario?)
    2. escolhe 1 oferta: Mercado Livre da fila do WhatsApp (link meli.la da Keiti)
       quando tiver uma boa; senao Shopee (garimpo de outros grupos + buscas)
    3. monta a arte v3 (aprovada) com "responde QUERO" no lugar de "link aqui"
    4. publica o story e liga os produtos ao robo do QUERO (Direct)
    5. anota no Diario do Escritorio (Desfazer = pausar a Especialista)

Upstash:
    especialista:config   {"ativo": bool, "stories_por_dia": 20, ...}
    especialista:estado   {"data": "AAAA-MM-DD", "feitos": {"08:45": {...}}, "tentativas": {"08:45": n}}
    especialista:usados   {item_id: timestamp}  (nao repetir produto por DIAS_SEM_REPETIR)

Tambem publica os CARROSSEIS PRONTOS que a Keiti agenda no Escritorio (especialista:agendados).
No dia em que houver um agendado a menos de 3h do carrossel automatico, o automatico e' pulado.
"""

from __future__ import annotations

import os
import tempfile
import time

import whatsapp_dados as dados

CHAVE_CONFIG = "especialista:config"
CHAVE_ESTADO = "especialista:estado"
CHAVE_USADOS = "especialista:usados"
STORIES_POR_DIA = 20
INICIO_STORIES, FIM_STORIES = 8 * 60, 22 * 60   # minutos do dia (8h e 22h)
JANELA_MIN = 40         # passou 40 min do horario sem conseguir: desiste dele (o proximo vem logo)
JANELA_H = 2            # carrossel: se passou 2h do horario sem conseguir, desiste
MAX_TENTATIVAS = 3      # por horario (cada execucao do Railway e' 1 tentativa)
DIAS_SEM_REPETIR = 7    # com 20 stories por dia, 30 dias esgotava as ofertas boas
DESCONTO_MINIMO_ML = 20
CHAMADA = "responde QUERO"
HORA_CARROSSEL_PADRAO = 19
CHAVE_DO_CARROSSEL = "carrossel"   # em estado["feitos"] / estado["tentativas"]


# ------------------------------------------------------------------ config

def ler_config() -> dict:
    config = {"ativo": False, "stories_por_dia": STORIES_POR_DIA,
              # carrossel do feed (arte aprovada pela Keiti em 02/12/2026)
              "carrossel_ativo": True, "carrossel_hora": HORA_CARROSSEL_PADRAO,
              # "classico" (aprovado em 02/12) ou "revista" (capa estilo revista, 13/12)
              "carrossel_estilo": "classico",
              # stories: "classico" (versao 3, aprovada) ou "revista" (creme e vinho, 13/12)
              "stories_estilo": "classico"}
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


def grade_stories(config: dict) -> list:
    """Minutos do dia dos stories: STORIES_POR_DIA espalhados de 8h a 22h (de 5 em 5 min)."""
    n = max(1, min(30, int(config.get("stories_por_dia") or STORIES_POR_DIA)))
    if n == 1:
        return [INICIO_STORIES]
    passo = (FIM_STORIES - INICIO_STORIES) / (n - 1)
    return sorted({int(round((INICIO_STORIES + i * passo) / 5) * 5) for i in range(n)})


def rotulo(minuto: int) -> str:
    return f"{minuto // 60:02d}:{minuto % 60:02d}"


def horario_da_vez(config: dict, estado: dict) -> str | None:
    """O horario ("HH:MM") que deve ser publicado agora, ou None."""
    agora = dados.agora_brasil()
    agora_min = agora.hour * 60 + agora.minute
    minutos = set(grade_stories(config))
    teste = config.get("teste") or {}
    if teste.get("data") == estado.get("data"):  # "story de teste agora", pedido no site (vale so no dia)
        if teste.get("minuto") is not None:
            minutos.add(int(teste["minuto"]))
        elif teste.get("hora") is not None:
            minutos.add(int(teste["hora"]) * 60)
    for minuto in sorted(minutos):
        chave = rotulo(minuto)
        if chave in estado["feitos"]:
            continue
        if minuto <= agora_min < minuto + JANELA_MIN and int(estado["tentativas"].get(chave, 0)) < MAX_TENTATIVAS:
            return chave
    return None


# ------------------------------------------------------------------ publicar

CHAVE_REFERENCIAS = "especialista:referencias"
REFERENCIAS_VALEM_S = 48 * 3600


def ler_referencias() -> dict:
    """Produtos que bombaram em perfis grandes de achadinhos (tarefa diaria no Chrome da Keiti).
    {"quando", "termos": [{"termo", "perfil", "motivo"}], "perfis": [...]}"""
    ref = dados._ler_json(CHAVE_REFERENCIAS, {}) or {}
    if time.time() - float(ref.get("quando") or 0) > REFERENCIAS_VALEM_S:
        return {}
    return ref


def _termos_da_curadora() -> list:
    """Buscas a tentar primeiro: ate 3 produtos espelhados dos perfis grandes (sorteados, para
    variar entre os 20 stories) + as buscas em alta da Curadora."""
    import random

    termos = []
    try:
        refs = [str(t.get("termo") or "").strip() for t in ler_referencias().get("termos") or []]
        refs = [t for t in refs if t]
        termos += random.sample(refs, min(3, len(refs)))
    except Exception:  # noqa: BLE001
        pass
    try:
        import curadoria

        escolha = curadoria.escolha_do_dia()
        if not escolha.get("desligada"):
            termos += list(escolha.get("termos") or [])
    except Exception:  # noqa: BLE001 - sem Curadora usa as buscas fixas
        pass
    vistos, saida = set(), []
    for t in termos:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            saida.append(t)
    return saida[:6]


def _subir_arte(arte, nome_arquivo: str) -> str:
    from web import galeria

    caminho = os.path.join(tempfile.gettempdir(), nome_arquivo)
    arte.save(caminho, quality=92)
    try:
        return galeria._upload_cloudinary(caminho, "imagem").get("secure_url", "")
    finally:
        os.remove(caminho)


def ofertas_ml(evitar: set) -> list:
    """Ofertas do Mercado Livre da fila do WhatsApp que servem para story (link meli.la da Keiti)."""
    import robo_whatsapp as rw

    bloqueadas = dados.ler_config().get("palavras_bloqueadas") or []
    boas = []
    for item in dados.listar_fila():
        link = str(item.get("link") or "")
        if (item.get("loja") != "Mercado Livre" or dados.item_vencido(item) or not item.get("imagem")
                or not link.startswith("https://") or f"ml:{link}" in evitar
                or dados.tem_palavra_bloqueada(str(item.get("nome") or ""), bloqueadas)):
            continue
        preco = rw._valor_do_texto(item.get("preco"))
        antigo = rw._valor_do_texto(item.get("preco_antigo"))
        desconto = round((1 - preco / antigo) * 100) if preco > 0 and antigo > preco else 0
        if preco <= 0 or desconto < DESCONTO_MINIMO_ML:
            continue
        boas.append((item, preco, desconto))
    boas.sort(key=lambda b: b[2], reverse=True)  # maior desconto primeiro
    return boas


def _desenhar_story():
    """Funcao que desenha o story, conforme o estilo escolhido em /instagram-robo."""
    if ler_config().get("stories_estilo") == "revista":
        from web import stories_revista
        return stories_revista.montar_arte
    if ler_config().get("stories_estilo") == "divertido":
        from web import stories_divertido
        return stories_divertido.montar_arte
    from web import stories_dia
    return stories_dia.montar_arte


def _story_ml(evitar: set) -> dict | None:
    import re

    import robo_whatsapp as rw
    from web import stories_dia as sd

    for item, preco, desconto in ofertas_ml(evitar)[:4]:
        try:
            foto = sd._baixar_foto(item["imagem"])
        except Exception:  # noqa: BLE001 - foto que nao baixa: tenta a proxima
            continue
        observacao = str(item.get("observacao") or "")
        nota = re.search(r"(\d)[.,](\d)", observacao)
        nome = sd.nome_da_arte(item.get("nome") or "")
        agora = dados.agora_brasil()
        arte = _desenhar_story()(foto, nome, preco, desconto, float(f"{nota.group(1)}.{nota.group(2)}") if nota else 0,
                              rw._vendas_da_observacao(observacao), f"{agora:%d/%m}", chamada=CHAMADA,
                              loja="Mercado Livre")
        return {
            "item_id": f"ml:{item['link']}", "loja": "Mercado Livre", "nome": nome,
            "titulo": str(item.get("nome") or nome)[:80], "foto": str(item.get("imagem") or ""),
            "link": str(item["link"]), "arte": _subir_arte(arte, f"especialista-ml-{item.get('id')}.jpg"),
            "desconto": int(desconto), "preco": sd._preco(preco),
        }
    return None


def _story_shopee(evitar: set) -> dict:
    import robo_whatsapp as rw
    from shopee import numero
    from web import stories_dia as sd

    try:
        import espelho
        garimpo = espelho.candidatas()  # Shopee boa vista em outros grupos (sai com o link da Keiti)
    except Exception:  # noqa: BLE001
        garimpo = []
    escolhidos = sd.escolher_ofertas(quantidade=1, evitar=evitar, termos=_termos_da_curadora(), extras=garimpo)
    if not escolhidos:
        raise RuntimeError("não achei oferta boa com foto de ambiente agora")
    p, foto = escolhidos[0]
    nome = sd.nome_da_arte(p.get("productName") or "")
    agora = dados.agora_brasil()
    arte = _desenhar_story()(foto, nome, numero(p.get("priceMin")), numero(p.get("priceDiscountRate")),
                          numero(p.get("ratingStar")), numero(p.get("sales")), f"{agora:%d/%m}",
                          chamada=CHAMADA)
    return {
        "item_id": str(p.get("itemId")), "loja": "Shopee", "nome": nome,
        "titulo": str(p.get("productName") or nome)[:80], "foto": str(p.get("imageUrl") or ""),
        "link": rw.link_afiliado_shopee(p) or str(p.get("offerLink") or ""),
        "arte": _subir_arte(arte, f"especialista-{p.get('itemId')}.jpg"),
        "desconto": int(numero(p.get("priceDiscountRate"))), "preco": sd._preco(numero(p.get("priceMin"))),
    }


CHAVE_ULTIMO_TIPO = "especialista:ultimo_tipo_story"


def _story_listinha(evitar: set) -> dict | None:
    """Listinha: colagem 2x2 com 4 achados da Shopee (estilo divertido)."""
    import robo_whatsapp as rw
    from shopee import numero
    from web import stories_dia as sd
    from web import stories_divertido as sv

    escolhidos = sd.escolher_ofertas(quantidade=4, evitar=evitar, termos=_termos_da_curadora())
    if len(escolhidos) < 4:
        return None
    agora = dados.agora_brasil()
    arte = sv.montar_listinha([foto for _, foto in escolhidos], "4 achadinhos de hoje", f"{agora:%d/%m}",
                              [numero(p.get("priceMin")) for p, _ in escolhidos])
    produtos = [{"titulo": str(p.get("productName") or "")[:80], "foto": str(p.get("imageUrl") or ""),
                 "link": rw.link_afiliado_shopee(p) or str(p.get("offerLink") or "")} for p, _ in escolhidos]
    if not all(pr["link"].startswith("https://") for pr in produtos):
        return None
    return {"item_id": "listinha:" + ",".join(str(p.get("itemId")) for p, _ in escolhidos),
            "itens": [str(p.get("itemId")) for p, _ in escolhidos], "loja": "Shopee",
            "nome": "Listinha: 4 achadinhos", "titulo": "4 achadinhos de hoje", "foto": "", "link": produtos[0]["link"],
            "produtos": produtos, "arte": _subir_arte(arte, f"especialista-listinha-{int(time.time())}.jpg"),
            "desconto": 0, "preco": ""}


def montar_story(evitar: set) -> dict:
    """Escolhe a oferta (Mercado Livre da fila primeiro, senao Shopee), monta a arte e sobe
    no Cloudinary. Nao publica."""
    return _story_ml(evitar) or _story_shopee(evitar)


def publicar_story_do_horario(hora: str) -> dict:
    import robo_instagram as ri
    from web.instagram_publish import publicar_story

    usados = _usados_recentes()
    config = ler_config()
    story = None
    if config.get("stories_estilo") == "divertido" and config.get("listinha", True):
        # alterna: listinha, produto unico, listinha...
        if dados._ler_json(CHAVE_ULTIMO_TIPO, "") != "listinha":
            try:
                story = _story_listinha(set(usados))
            except Exception:  # noqa: BLE001 - sem listinha, vai o produto unico
                story = None
    story = story or montar_story(set(usados))
    if not story["link"].startswith("https://") or not story["arte"]:
        raise RuntimeError("faltou o link de afiliada ou a arte")
    media_id = publicar_story(story["arte"])
    dados._gravar_json(CHAVE_ULTIMO_TIPO, "listinha" if story.get("produtos") else "produto")
    produtos = story.get("produtos") or [{"titulo": story["titulo"], "foto": story["foto"] or story["arte"],
                                          "link": story["link"]}]
    ri.ligar_story(media_id, f"Especialista {hora}: {story['nome']}", produtos)
    for item_id in story.get("itens") or [story["item_id"]]:
        usados[item_id] = time.time()
    dados._gravar_json(CHAVE_USADOS, usados)
    story["media_id"] = media_id
    return story


def _diario(acao: str, motivo: str, volta: dict | None = None, sem_desfazer: bool = False) -> None:
    try:
        import escritorio_dados

        escritorio_dados.registrar_decisao("criador", acao, motivo,
                                           None if sem_desfazer else (volta or {"tipo": "especialista_pausar"}))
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

    feito = cd.montar(evitar=evitar, termos=_termos_da_curadora(),
                      estilo=ler_config().get("carrossel_estilo") or "classico")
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
    teste = config.get("teste_carrossel") or {}
    if not (teste.get("data") == estado.get("data") and teste.get("hora") is not None):
        hora_auto = int(config.get("carrossel_hora") or HORA_CARROSSEL_PADRAO)
        perto = agendado_perto_de(estado["data"], hora_auto * 60)
        if perto:
            estado["feitos"][chave] = {"pulado": f"carrossel agendado por você às {perto['hora']}"}
            dados._gravar_json(CHAVE_ESTADO, estado)
            _diario("Não publiquei o carrossel automático de hoje",
                    f"Você agendou um carrossel pronto para as {perto['hora']}, a menos de "
                    f"{DISTANCIA_MIN_AGENDADO_H}h das {hora_auto}h. Assim não saem dois carrosséis colados.",
                    sem_desfazer=True)
            return f"carrossel pulado: agendado às {perto['hora']}"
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


# ------------------------------------------------------------------ carrosseis prontos agendados

# A Keiti sobe um carrossel pronto no Escritorio (2 a 10 imagens + legenda + data e hora).
# As imagens ja ficam no Cloudinary; a Especialista publica quando chega a hora.
# especialista:agendados  [{"id", "data": "AAAA-MM-DD", "hora": "HH:MM", "legenda", "urls": [...],
#                           "status": pendente|publicado|erro|cancelado, "tentativas", "link",
#                           "media_id", "erro", "criado"}]
CHAVE_AGENDADOS = "especialista:agendados"
MIN_IMAGENS_AGENDADO, MAX_IMAGENS_AGENDADO = 2, 10
MAX_LEGENDA = 2200                  # limite do Instagram
DISTANCIA_MIN_AGENDADO_H = 3        # agendado a menos de 3h do automatico: pula o automatico
GUARDAR_DIAS_AGENDADOS = 30         # agendados antigos (publicados/cancelados) somem da lista


def ler_agendados() -> list:
    return dados._ler_json(CHAVE_AGENDADOS, []) or []


def _gravar_agendados(lista: list) -> None:
    from datetime import timedelta

    limite = f"{dados.agora_brasil() - timedelta(days=GUARDAR_DIAS_AGENDADOS):%Y-%m-%d}"
    lista = [a for a in lista if a.get("status") == "pendente" or a.get("data", "") >= limite]
    lista.sort(key=lambda a: (a.get("data", ""), a.get("hora", "")))
    dados._gravar_json(CHAVE_AGENDADOS, lista)


def validar_agendamento(qtd_imagens: int, legenda: str, data: str, hora: str):
    """Levanta ValueError com mensagem amigavel. Devolve o datetime (sem fuso) do agendamento."""
    from datetime import datetime

    if not MIN_IMAGENS_AGENDADO <= qtd_imagens <= MAX_IMAGENS_AGENDADO:
        raise ValueError(f"O carrossel precisa ter de {MIN_IMAGENS_AGENDADO} a {MAX_IMAGENS_AGENDADO} imagens.")
    tamanho = len((legenda or "").strip())
    if tamanho > MAX_LEGENDA:
        raise ValueError(f"A legenda passou do limite do Instagram ({tamanho} de {MAX_LEGENDA} caracteres).")
    try:
        quando = datetime.strptime(f"{data} {hora}", "%Y-%m-%d %H:%M")
    except ValueError as erro:
        raise ValueError("Data ou hora inválida.") from erro
    if quando <= dados.agora_brasil().replace(tzinfo=None):
        raise ValueError("Escolha uma data e hora no futuro.")
    return quando


def agendar_carrossel(urls: list, legenda: str, data: str, hora: str) -> dict:
    """Guarda um carrossel pronto. data "AAAA-MM-DD", hora "HH:MM" (horario de Brasilia)."""
    import uuid

    quando = validar_agendamento(len(urls), legenda, data, hora)
    legenda = (legenda or "").strip()
    agora = dados.agora_brasil()
    item = {"id": uuid.uuid4().hex[:10], "data": data, "hora": f"{quando:%H:%M}", "legenda": legenda,
            "urls": list(urls), "status": "pendente", "tentativas": 0, "link": "", "media_id": "",
            "erro": "", "criado": f"{agora:%d/%m %H:%M}"}
    lista = ler_agendados()
    lista.append(item)
    _gravar_agendados(lista)
    return item


def cancelar_agendado(item_id: str) -> dict:
    lista = ler_agendados()
    for item in lista:
        if item.get("id") == item_id:
            if item.get("status") != "pendente":
                raise ValueError("Esse carrossel não está mais pendente (já foi publicado ou cancelado).")
            item["status"] = "cancelado"
            item["cancelado"] = f"{dados.agora_brasil():%d/%m %H:%M}"
            _gravar_agendados(lista)
            return item
    raise ValueError("Agendamento não encontrado.")


def _minuto(hora: str) -> int:
    h, m = hora.split(":")
    return int(h) * 60 + int(m)


def agendado_perto_de(data: str, minuto_auto: int) -> dict | None:
    """Um agendado (pendente ou publicado) no dia `data` a menos de 3h do carrossel automatico."""
    for item in ler_agendados():
        if item.get("data") != data or item.get("status") not in ("pendente", "publicado"):
            continue
        if abs(_minuto(item["hora"]) - minuto_auto) < DISTANCIA_MIN_AGENDADO_H * 60:
            return item
    return None


def agendado_da_vez(lista: list) -> dict | None:
    """O agendado pendente cuja hora chegou (ate JANELA_H depois), ou None."""
    agora = dados.agora_brasil()
    hoje, agora_min = f"{agora:%Y-%m-%d}", agora.hour * 60 + agora.minute
    for item in lista:
        if item.get("status") != "pendente" or item.get("data") != hoje:
            continue
        if _minuto(item["hora"]) <= agora_min < _minuto(item["hora"]) + JANELA_H * 60:
            return item
    return None


def _vencer_agendados(lista: list) -> bool:
    """Marca como erro os pendentes que passaram da janela sem sair (Railway parado, por exemplo)."""
    agora = dados.agora_brasil()
    hoje, agora_min = f"{agora:%Y-%m-%d}", agora.hour * 60 + agora.minute
    mudou = False
    for item in lista:
        if item.get("status") != "pendente":
            continue
        passou = item["data"] < hoje or (item["data"] == hoje and agora_min >= _minuto(item["hora"]) + JANELA_H * 60)
        if passou:
            item["status"] = "erro"
            item["erro"] = item.get("erro") or "a hora passou e a Especialista não rodou a tempo"
            mudou = True
            _diario(f"Não publiquei o carrossel agendado para {item['data'][8:]}/{item['data'][5:7]} às {item['hora']}",
                    f"Motivo: {item['erro']}. Agende de novo no Escritório.", sem_desfazer=True)
    return mudou


def _rodar_agendados() -> str:
    from web import instagram_publish as ig

    lista = ler_agendados()
    if not lista:
        return ""
    item = agendado_da_vez(lista)
    if not item:
        if _vencer_agendados(lista):
            _gravar_agendados(lista)
        return ""
    item["tentativas"] = int(item.get("tentativas") or 0) + 1
    _gravar_agendados(lista)  # grava antes: se travar, nao repete sem contar
    try:
        media_id = ig.publicar_midias([{"tipo": "imagem", "url": u} for u in item["urls"]], item["legenda"])
    except Exception as erro:  # noqa: BLE001
        item["erro"] = str(erro)[:200]
        if item["tentativas"] >= MAX_TENTATIVAS:
            item["status"] = "erro"
            _diario(f"Não consegui publicar o carrossel agendado das {item['hora']}",
                    f"Tentei {MAX_TENTATIVAS} vezes: {erro}", sem_desfazer=True)
        _gravar_agendados(lista)
        return f"agendado erro: {erro}"
    try:
        link = ig.dados_da_midia(media_id).get("permalink", "")
    except Exception:  # noqa: BLE001 - publicado; so o link que faltou
        link = ""
    item.update({"status": "publicado", "media_id": media_id, "link": link, "erro": "",
                 "publicado": f"{dados.agora_brasil():%d/%m %H:%M}"})
    _gravar_agendados(lista)
    _diario(f"Publiquei o carrossel agendado das {item['hora']} ({len(item['urls'])} imagens)",
            f"Carrossel pronto que você subiu no Escritório. Post: {link or media_id}", sem_desfazer=True)
    return f"agendado publicado {media_id}"


# ------------------------------------------------------------------ posts fixados do perfil

# Aprovados pela Keiti em 03/12/2026 ("o robo publica"). Ela fixa no perfil pelo app.
# Saem 1 por hora a partir de FIXOS_DATA, nas horas de FIXOS_HORAS, na ordem da lista
# (3, 2, 1: a Keiti fixa na ordem 3, 2, 1 e o 1 fica em primeiro). Arquivos em web/static/perfil/.
CHAVE_FIXOS = "especialista:fixos"
FIXOS_DATA = "2026-12-04"
FIXOS_HORAS = (9, 10, 11)
POSTS_FIXOS = [
    {"id": "fixado3", "nome": "A gente garimpa, você economiza", "arquivos": ["fixado3-clube.jpg"],
     "legenda": """A gente garimpa, você economiza 💸

✔️ Só oferta com desconto de verdade
✔️ Produtos com nota alta e muitas vendas
✔️ Link oficial das lojas, sem pegadinha

Segue pra não perder nenhum achado ✨

#achadinhos #clubedoquerotudo #economia #comprasonline"""},
    {"id": "fixado2", "nome": "Achado novo todo dia no WhatsApp", "arquivos": ["fixado2-grupo.jpg"],
     "legenda": """Achado novo todo dia no WhatsApp 📲

Das 7h às 21h, as melhores ofertas da Shopee, do Mercado Livre e da Amazon direto no seu celular.
Só oferta, sem conversa paralela.

👉 O link do grupo está na bio

#achadinhos #clubedoquerotudo #grupodeofertas"""},
    {"id": "fixado1", "nome": "Como pedir o link dos achados",
     "arquivos": ["fixado1-1-capa.jpg", "fixado1-2.jpg", "fixado1-3.jpg", "fixado1-4.jpg"],
     "legenda": """Como pedir o link dos achados 👇

1️⃣ Comenta QUERO no post que você gostou (ou responde o story com QUERO)
2️⃣ O link chega no seu direct em até 1 minuto
3️⃣ Toca em "Ver produto" e aproveita antes do preço mudar

É link de afiliada: você não paga nada a mais e ajuda o Clube a continuar garimpando 💛

#achadinhos #clubedoquerotudo #achadosshopee #achadosmercadolivre"""},
]
_PASTA_PERFIL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "static", "perfil")


def fixo_da_vez(fixos: dict) -> dict | None:
    """O proximo post fixado a publicar agora, ou None."""
    agora = dados.agora_brasil()
    if f"{agora:%Y-%m-%d}" < FIXOS_DATA:
        return None
    for n, post in enumerate(POSTS_FIXOS):
        if post["id"] in fixos["feitos"]:
            continue
        if int(fixos["tentativas"].get(post["id"], 0)) >= MAX_TENTATIVAS:
            continue  # desistiu deste (ja anotou no Diario); segue para o proximo
        if f"{agora:%Y-%m-%d}" == FIXOS_DATA and agora.hour < FIXOS_HORAS[min(n, len(FIXOS_HORAS) - 1)]:
            return None
        return post
    return None


def _rodar_fixos(config: dict) -> str:
    if not config.get("ativo"):
        return ""
    fixos = dados._ler_json(CHAVE_FIXOS, {}) or {}
    fixos.setdefault("feitos", {})
    fixos.setdefault("tentativas", {})
    post = fixo_da_vez(fixos)
    if not post:
        return ""
    from web import galeria
    from web import instagram_publish as ig

    fixos["tentativas"][post["id"]] = int(fixos["tentativas"].get(post["id"], 0)) + 1
    dados._gravar_json(CHAVE_FIXOS, fixos)  # grava antes: se travar, nao repete sem contar
    try:
        urls = [galeria._upload_cloudinary(os.path.join(_PASTA_PERFIL, a), "imagem").get("secure_url", "")
                for a in post["arquivos"]]
        if not all(urls):
            raise RuntimeError("não consegui subir as artes no Cloudinary")
        media_id = ig.publicar_midias([{"tipo": "imagem", "url": u} for u in urls], post["legenda"])
        try:
            link = ig.dados_da_midia(media_id).get("permalink", "")
        except Exception:  # noqa: BLE001
            link = ""
    except Exception as erro:  # noqa: BLE001
        if int(fixos["tentativas"][post["id"]]) >= MAX_TENTATIVAS:
            _diario(f"Não consegui publicar o post fixado \"{post['nome']}\"", f"Tentei {MAX_TENTATIVAS} vezes: {erro}")
        return f"post fixado falhou: {erro}"
    fixos["feitos"][post["id"]] = {"media_id": media_id, "link": link, "quando": f"{dados.agora_brasil():%d/%m %H:%M}"}
    dados._gravar_json(CHAVE_FIXOS, fixos)
    _diario(f"Publiquei o post para fixar: \"{post['nome']}\"",
            f"Falta você fixar pelo app (⋯ → Fixar no seu perfil). Link: {link or media_id}")
    return f"post fixado publicado {media_id}"


def rodar() -> str:
    """Chamado a cada execucao do Railway. Nunca levanta erro."""
    stories = _rodar_stories()
    try:  # antes do automatico: se o agendado sair, a trava das 19h ja enxerga
        agendado = _rodar_agendados()
    except Exception as erro:  # noqa: BLE001
        agendado = f"agendado falhou: {type(erro).__name__}: {erro}"
    try:
        carrossel = _rodar_carrossel(ler_config(), ler_estado())
    except Exception as erro:  # noqa: BLE001 - a Especialista nunca derruba o robo
        carrossel = f"carrossel falhou: {type(erro).__name__}: {erro}"
    try:
        fixos = _rodar_fixos(ler_config())
    except Exception as erro:  # noqa: BLE001
        fixos = f"post fixado falhou: {type(erro).__name__}: {erro}"
    return " · ".join(r for r in (stories, agendado, carrossel, fixos) if r)


def _rodar_stories() -> str:
    try:
        config = ler_config()
        if not config.get("ativo"):
            return "desligada"
        estado = ler_estado()
        hora = horario_da_vez(config, estado)
        if hora is None:
            return "nada para agora"
        chave = hora
        motivo_trava = _robo_do_quero_ok()
        if motivo_trava:
            estado["feitos"][chave] = {"pulado": motivo_trava}
            dados._gravar_json(CHAVE_ESTADO, estado)
            _diario(f"Não publiquei o story das {hora}",
                    f"Trava de segurança: {motivo_trava}. Story com 'responde QUERO' sem resposta queima a confiança.")
            return f"pulado: {motivo_trava}"

        estado["tentativas"][chave] = int(estado["tentativas"].get(chave, 0)) + 1
        dados._gravar_json(CHAVE_ESTADO, estado)  # grava antes: se travar, nao repete sem contar
        try:
            story = publicar_story_do_horario(hora)
        except Exception as erro:  # noqa: BLE001
            estado["ultimo_erro"] = f"{hora} · {str(erro)[:150]}"
            dados._gravar_json(CHAVE_ESTADO, estado)
            if int(estado["tentativas"][chave]) >= MAX_TENTATIVAS:
                _diario(f"Não consegui publicar o story das {hora}", f"Tentei {MAX_TENTATIVAS} vezes: {erro}")
            return f"erro: {erro}"

        estado["feitos"][chave] = {"media_id": story["media_id"], "nome": story["nome"],
                                   "arte": story["arte"], "link": story["link"],
                                   "quando": f"{dados.agora_brasil():%H:%M}"}
        estado.pop("ultimo_erro", None)  # deu certo: o aviso antigo sai do cartao
        dados._gravar_json(CHAVE_ESTADO, estado)
        _diario(f"Publiquei o story das {hora}: {story['nome']} ({story['loja']})",
                f"-{story['desconto']}% OFF, a partir de R$ {story['preco']}. "
                f"Ligado ao robô do QUERO. Arte: {story['arte']}")
        return f"publicado {story['media_id']}"
    except Exception as erro:  # noqa: BLE001 - a Especialista nunca derruba o robo
        return f"falhou: {type(erro).__name__}: {erro}"
