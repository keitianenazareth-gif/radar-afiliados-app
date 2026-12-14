"""
carrossel_dia.py
----------------
Carrossel tematico do feed (Especialista do Instagram, 19h). So escolhe as
ofertas, desenha as laminas e escreve a legenda: quem publica e' o
especialista_ig.py.

Estilo aprovado para carrossel (manual da Especialista): foto de ambiente na
tela toda, letras altas na capa, texto curto e elegante, SEM preco e SEM selo.
Formato do feed: 1080x1350 (4:5).
"""

from __future__ import annotations

import json
import random
import time

from PIL import Image, ImageDraw, ImageFilter, ImageOps

import robo_whatsapp as rw
import whatsapp_dados as dados
from shopee import numero
from web import stories_dia as sd

W, H = 1080, 1350
BRANCO, ESC, ROSA = (255, 255, 255), (20, 14, 10), (236, 32, 118)
MIN_PRODUTOS, MAX_PRODUTOS = 4, 6  # minimo era 5: em 12 e 13/12 o carrossel nao saiu por falta de 1 produto
MAX_CANDIDATOS = 14   # quantas fotos o Gemini confere por tema (1 chamada so; com 10 o Gemini aprovava 4)
PRAZO_GEMINI_S = 6 * 60   # tempo maximo de Gemini por montagem (o robo do Railway nao pode ficar preso)
_PRAZO = {"ate": 0.0}


def iniciar_prazo() -> None:
    _PRAZO["ate"] = time.time() + PRAZO_GEMINI_S
# Cada modelo tem a sua cota gratis por dia. O robo do WhatsApp usa o gemini-3.6-flash o dia todo,
# entao o carrossel comeca por OUTROS modelos e so usa o 3.6 por ultimo. Tambem cobre o 503 ("alta demanda").
MODELOS_GEMINI = ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest", "gemini-3.6-flash")
NOTA_MINIMA = 4.6
VENDAS_MINIMAS = 500
DESCONTO_MINIMO = 20

# Temas de reserva (se a Curadora nao der 5 ofertas boas). termo -> titulo da capa.
TEMAS = {
    "organizador": "Casa organizada",
    "cozinha": "Cozinha prática",
    "decoracao casa": "Casa bonita gastando pouco",
    "banheiro": "Banheiro de hotel",
    "quarto": "Quarto aconchegante",
    "lavanderia": "Lavanderia sem bagunça",
    "iluminacao": "Luz que muda a casa",
    "utensilios domesticos": "Achados para o dia a dia",
}


class CarrosselError(Exception):
    pass


# ---------------------------------------------------------------- ofertas

def _bloqueadas() -> list:
    try:
        return dados.ler_config().get("palavras_bloqueadas") or []
    except Exception:  # noqa: BLE001 - sem Upstash (teste local)
        return []


# Palavras que nao dizem O QUE e' o produto: nao servem para dizer que dois produtos sao "iguais".
_GENERICAS = {"organizador", "organizadora", "organizadore", "caixa", "kit", "multiuso", "conjunto",
              "jogo", "porta", "grande", "pequeno", "pequena", "novo", "nova"}


def _sem_plural(palavra: str) -> str:
    return palavra[:-1] if len(palavra) > 3 and palavra.endswith("s") else palavra


def _principais(nome: str, termo: str) -> set:
    """As 2 primeiras palavras que dizem o que e' o produto, sem 'de', 'kit', 'organizadora'
    e sem as palavras do proprio tema (no tema 'organizador guarda roupa' todos tem 'guarda roupa')."""
    do_tema = {_sem_plural(w) for w in dados._palavras(termo)}
    palavras = [_sem_plural(w) for w in dados._palavras(sd.nome_da_arte(nome, limite=200))]
    return set([w for w in palavras if w not in _GENERICAS and w not in do_tema][:2])


def tipos_fortes(escolhidos: list, do_tema: set) -> set:
    """Tipos (nao genericos, fora do tema) dos produtos ja escolhidos."""
    tipos = {_sem_plural(dados.tipo_do_produto(str(p.get("productName") or ""))) for p, _ in escolhidos}
    return tipos - _GENERICAS - do_tema - {""}


def ofertas_do_tema(termo: str, evitar: set) -> list:
    """Ate MAX_PRODUTOS ofertas boas de UM tema, com foto de ambiente, 1 de cada tipo."""
    bloqueadas = _bloqueadas()
    candidatos, vistos = [], set()
    for ordem in (2, 5):
        for pagina in (1, 2, 3):  # 3 paginas: com 2 sobravam so 4 produtos variados em alguns temas
            try:
                lista = rw._buscar_lista(ordem, termo, pagina)
            except RuntimeError:
                time.sleep(2)  # a Shopee as vezes da "System Error" numa pagina: tenta mais uma vez
                try:
                    lista = rw._buscar_lista(ordem, termo, pagina)
                except RuntimeError:
                    continue
            for p in lista:
                k = str(p.get("itemId"))
                if k in vistos or k in evitar or not rw._passa_no_filtro(p, bloqueadas):
                    continue
                if (numero(p.get("priceDiscountRate")) < DESCONTO_MINIMO
                        or numero(p.get("ratingStar")) < NOTA_MINIMA
                        or numero(p.get("sales")) < VENDAS_MINIMAS):
                    continue
                vistos.add(k)
                candidatos.append(p)
    candidatos.sort(key=lambda p: numero(p.get("ratingStar")) * 10 + min(numero(p.get("sales")), 20000) / 500
                    + numero(p.get("priceDiscountRate")) / 4, reverse=True)

    # 1) pre-escolha: ate MAX_CANDIDATOS variados, com foto que nao seja de fundo branco
    do_tema = {_sem_plural(w) for w in dados._palavras(termo)}
    pre, tipos, ja_no_nome = [], set(), set()
    for p in candidatos:
        if len(pre) >= MAX_CANDIDATOS:
            break
        tipo = dados.tipo_do_produto(p.get("productName", ""))
        # Grupo de tipo que e' o proprio tema ("enfeite de natal" num carrossel de "decoracao de natal",
        # "pisca-pisca" no tema "pisca pisca"): ai o tipo nao separa nada, quem decide sao as palavras.
        if {_sem_plural(w) for w in dados._palavras(tipo.replace("-", " "))} & do_tema:
            tipo = ""
        # palavras principais do nome: nada de 2 sapateiras no mesmo carrossel
        principais = _principais(str(p.get("productName") or ""), termo)
        # tipo generico ("organizador") nao conta: ai quem decide sao as palavras principais
        chave = ({_sem_plural(tipo)} - _GENERICAS - {""}) | principais
        forte = chave - principais - do_tema
        # "Tapete de Banheiro" e "Estilo Pedra Tapetes": o tipo de um aparece no meio do nome do outro
        palavras = {_sem_plural(w) for w in dados._palavras(str(p.get("productName") or ""))}
        if chave & tipos or forte & ja_no_nome or palavras & tipos_fortes(pre, do_tema):
            continue
        try:
            foto = sd._baixar_foto(p["imageUrl"])
        except Exception:  # noqa: BLE001 - foto que nao baixa fica de fora
            continue
        if sd.fundo_branco(foto):
            continue
        tipos.update(chave)
        ja_no_nome.update(palavras)
        pre.append((p, foto))
    if len(pre) < MIN_PRODUTOS:
        return pre
    # 2) o Gemini olha as fotos: sem texto do vendedor por cima e combinando com o tema
    aprovadas = fotos_aprovadas(termo, pre)
    if aprovadas is None:
        raise CarrosselError("o Gemini não conseguiu conferir as fotos agora (sem conferir, não publico)")
    return [item for item, ok in zip(pre, aprovadas) if ok][:MAX_PRODUTOS]


def _gemini(partes: list, esquema: dict, temperatura: float = 0.2):
    """Chama o Gemini pedindo JSON. Devolve o JSON ou None (sem chave, fora do ar, resposta ruim)."""
    import requests

    import campanhas_ia as ia

    if not ia.GEMINI_API_KEY:
        return None
    corpo = {
        "contents": [{"parts": partes}],
        "generationConfig": {"temperature": temperatura, "maxOutputTokens": 8192,
                             "responseMimeType": "application/json", "responseSchema": esquema},
    }
    # Modelo principal lotado (503) acontece: tenta 2x e passa para o reserva.
    # Tudo dentro do PRAZO da montagem: o robo do Railway nunca fica preso esperando o Gemini.
    for modelo in MODELOS_GEMINI:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        for tentativa in range(2):
            resta = _PRAZO["ate"] - time.time() if _PRAZO["ate"] else 60
            if resta < 10:
                print("  Carrossel: acabou o tempo para o Gemini nesta rodada.")
                return None
            try:
                resp = requests.post(f"{url}?key={ia.GEMINI_API_KEY}", json=corpo, timeout=min(60, resta))
            except requests.RequestException as erro:
                print(f"  Carrossel: {modelo} sem resposta ({type(erro).__name__}).")
                time.sleep(5)
                continue
            if resp.status_code == 402:
                import alerta_celular

                alerta_celular.conferir_resposta_gemini(resp)
                print("  Carrossel: Gemini sem credito (HTTP 402).")
                return None
            if resp.status_code in (429, 500, 503):
                time.sleep(8 * (tentativa + 1))
                continue
            if resp.status_code != 200:
                print(f"  Carrossel: {modelo} recusou (HTTP {resp.status_code}).")
                break
            try:
                texto = "".join(p.get("text", "") for p in resp.json()["candidates"][0]["content"]["parts"])
                return json.loads(texto)
            except (KeyError, IndexError, ValueError):
                print(f"  Carrossel: resposta do {modelo} veio incompleta.")
        print(f"  Carrossel: {modelo} indisponivel, tentando o proximo modelo.")
    return None


def fotos_aprovadas(termo: str, itens: list, so_texto: bool = False) -> list | None:
    """Para cada (produto, foto): True se a foto serve para o carrossel. None se o Gemini falhou.
    so_texto (stories): so barra texto do vendedor; nao exige ambiente nem que combine com um tema."""
    import base64
    import io

    partes = [{"text": (
        f"Carrossel de Instagram com o tema '{termo}'. Para cada foto numerada abaixo, devolva um objeto:\n"
        "- texto_editado: TODO texto, numero, selo, faixa, seta ou logo que foi ADICIONADO por edicao "
        "(montagem do vendedor), transcrito como aparece, por exemplo 'Kit 40pç 20par', '12L Vedação "
        "Antiodor', '158CM'. Nao conte o que esta impresso no proprio produto (rotulo de frasco). "
        "Se nao houver nada, devolva texto vazio.\n"
        "- texto_grande: true se a foto parece ANUNCIO/PANFLETO: algum texto adicionado e' grande "
        "(titulo, faixa, selo grande, 'Kit 2', medidas em letras grandes), cobre parte do produto ou "
        "e' uma lista de recursos/beneficios. false se nao ha texto adicionado ou se e' so um logo ou "
        "marca d'agua PEQUENO num canto.\n"
        "- ambiente: true se e' foto real do produto em um ambiente (casa, uso real), false se e' fundo "
        "de estudio, montagem ou ilustracao.\n"
        "- combina: true se o produto combina com o tema.\n"
        "Um objeto por foto, na mesma ordem."
    )}]
    for n, (p, foto) in enumerate(itens, start=1):
        miniatura = foto.copy()
        miniatura.thumbnail((512, 512))  # 256 era pequeno demais para ler o texto do vendedor
        buf = io.BytesIO()
        miniatura.save(buf, "JPEG", quality=80)
        partes.append({"text": f"Foto {n}: {str(p.get('productName') or '')[:80]}"})
        partes.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}})
    esquema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "texto_editado": {"type": "STRING"}, "texto_grande": {"type": "BOOLEAN"},
        "ambiente": {"type": "BOOLEAN"}, "combina": {"type": "BOOLEAN"}},
        "required": ["texto_editado", "texto_grande", "ambiente", "combina"]}}
    resposta = _gemini(partes, esquema, 0.0)
    if not isinstance(resposta, list) or len(resposta) != len(itens):
        return None
    if so_texto:
        return [foto_serve(dict(r, ambiente=True, combina=True)) if isinstance(r, dict) else False
                for r in resposta]
    return [foto_serve(r) for r in resposta]


def foto_serve(r) -> bool:
    """Equilibrio: barra letreiro/panfleto do vendedor, mas aceita logo ou marca d'agua pequena no canto.
    Transcrever o texto obriga o Gemini a olhar de verdade (so "true/false" deixava selo passar)."""
    if not isinstance(r, dict) or not r.get("ambiente") or not r.get("combina"):
        return False
    texto = str(r.get("texto_editado") or "").strip()
    if not texto:
        return True
    # texto pequeno = no maximo 2 palavras, sem numero (numero costuma ser selo: "Kit 2", "90L", "12L")
    pequeno = len(texto) <= 16 and len(texto.split()) <= 2 and not any(c.isdigit() for c in texto)
    return pequeno and not r.get("texto_grande")


def escolher(evitar: set | None = None, termos: list | None = None) -> tuple:
    """(termo, ofertas). Tenta os termos da Curadora primeiro, depois os temas fixos."""
    evitar = set(evitar or ())
    fixos = random.sample(list(TEMAS), len(TEMAS))
    # no maximo 4 temas por rodada: cada um e' busca + conferencia de fotos (a rodada nao pode demorar demais)
    for termo in ([t for t in (termos or [])[:2] if t] + fixos)[:4]:
        ofertas = ofertas_do_tema(termo, evitar)
        if len(ofertas) >= MIN_PRODUTOS:
            return termo, ofertas
    raise CarrosselError(f"não achei {MIN_PRODUTOS} ofertas boas do mesmo tema com foto de ambiente")


# ---------------------------------------------------------------- arte

def _encaixar(foto: Image.Image) -> Image.Image:
    """Foto na tela toda (4:5). Foto quadrada pequena: corta as laterais."""
    return ImageOps.fit(foto, (W, H), Image.LANCZOS, centering=(0.5, 0.45))


def _degrade(t: Image.Image, de: int, ate: int, forca: int, para_baixo: bool = True) -> None:
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    for y in range(de, ate):
        frac = (y - de) / max(1, ate - de)
        d.line((0, y, W, y), fill=int(forca * (frac if para_baixo else 1 - frac)))
    t.paste(Image.new("RGB", (W, H), ESC), mask=m)


def _caber(texto: str, fonte_nome: str, tamanho: int, largura: int, minimo: int = 40):
    medir = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    while medir.textlength(texto, font=sd._fonte(fonte_nome, tamanho)) > largura and tamanho > minimo:
        tamanho -= 4
    return sd._fonte(fonte_nome, tamanho)


def _quebrar(texto: str, fonte_nome: str, tamanho: int, largura: int) -> list:
    medir = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    fonte = sd._fonte(fonte_nome, tamanho)
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = f"{atual} {palavra}".strip()
        if atual and medir.textlength(teste, font=fonte) > largura:
            linhas.append(atual)
            atual = palavra
        else:
            atual = teste
    return linhas + ([atual] if atual else [])


def _quebrar_cabe(texto: str, fonte_nome: str, tamanhos: tuple, largura: int, max_linhas: int) -> tuple:
    """(linhas, tamanho): diminui a fonte ate o texto inteiro caber em max_linhas (nunca corta palavras)."""
    for tam in tamanhos:
        linhas = _quebrar(texto, fonte_nome, tam, largura)
        if len(linhas) <= max_linhas:
            return linhas, tam
    return _quebrar(texto, fonte_nome, tamanhos[-1], largura), tamanhos[-1]


def montar_capa(foto: Image.Image, titulo: str, subtitulo: str) -> Image.Image:
    t = _encaixar(foto)
    _degrade(t, 0, 260, 120, para_baixo=False)
    _degrade(t, 560, H, 235)
    sd._texto(t, (W // 2, 90), "achadinhos do clube", sd._fonte(sd.FORTE, 34), sombra=5)
    linhas, tam = _quebrar_cabe(titulo.upper(), sd.ALTA, (190, 150, 125, 105), 960, 3)
    y = H - 330 - (len(linhas) - 1) * int(tam * 0.86)
    for linha in linhas:
        sd._texto(t, (W // 2, y), linha, _caber(linha, sd.ALTA, tam, 980), sombra=9)
        y += int(tam * 0.86)
    sd._texto(t, (W // 2, H - 190), subtitulo, _caber(subtitulo, sd.TEXTO, 42, 900, 30), sombra=5)
    d = ImageDraw.Draw(t)
    d.rounded_rectangle((W // 2 - 200, H - 140, W // 2 + 200, H - 70), 35, fill=ROSA)
    d.text((W // 2 - 30, H - 105), "arrasta pro lado", font=sd._fonte(sd.FORTE, 32), fill=BRANCO, anchor="mm")
    x, y = W // 2 + 150, H - 105  # seta desenhada (a fonte nao tem o caractere)
    d.line((x - 22, y, x + 14, y), fill=BRANCO, width=5)
    d.line((x + 2, y - 12, x + 15, y), fill=BRANCO, width=5)
    d.line((x + 2, y + 12, x + 15, y), fill=BRANCO, width=5)
    return t


def montar_lamina(foto: Image.Image, numero_item: int, total: int, nome: str) -> Image.Image:
    t = _encaixar(foto)
    _degrade(t, 0, 200, 90, para_baixo=False)
    _degrade(t, 780, H, 240)
    d = ImageDraw.Draw(t)
    d.ellipse((60, 60, 160, 160), fill=ROSA)
    d.text((110, 112), str(numero_item), font=sd._fonte(sd.ALTA, 76), fill=BRANCO, anchor="mm")
    linhas = _quebrar(nome, sd.FORTE, 64, 940)[:2]
    y = H - 230 - (len(linhas) - 1) * 74
    for linha in linhas:
        sd._texto(t, (W // 2, y), linha, _caber(linha, sd.FORTE, 64, 960), sombra=6)
        y += 74
    sd._texto(t, (W // 2, H - 110), "comenta QUERO que eu te mando o link", sd._fonte(sd.TEXTO, 34), sombra=4)
    sd._texto(t, (W // 2, H - 55), f"@clube.doquero · {numero_item}/{total}", sd._fonte(sd.TEXTO, 26), sombra=3)
    return t


# ---------------------------------------------------------------- texto

HASHTAGS_FIXAS = "#clubedoquerotudo #achadinhos"
HASHTAGS_TEMA = {
    "organizador": "#organizacao #casaorganizada #organizacaodecasa",
    "cozinha": "#cozinha #utilidadesdomesticas #cozinhaorganizada",
    "banheiro": "#banheiro #decoracaobanheiro #casalimpa",
    "quarto": "#quarto #decoracaodequarto #casaaconchegante",
    "decoracao casa": "#decoracao #decoracaodecasa #casabonita",
    "lavanderia": "#lavanderia #organizacao #casaorganizada",
    "iluminacao": "#iluminacao #decoracao #luminaria",
}


def _hashtags(termo: str) -> str:
    return f"{HASHTAGS_FIXAS} {HASHTAGS_TEMA.get(termo, '#achadosshopee #casa #utilidades')}"


def _textos_padrao(termo: str, quantidade: int) -> dict:
    titulo = TEMAS.get(termo) or termo.capitalize()
    return {
        "titulo": titulo,
        "subtitulo": f"{quantidade} achadinhos que valem o clique",
        "humor": "Tem achado que a gente vê e já imagina a casa mais bonita (e a carteira inteira).",
        "separei": f"Separei {quantidade} achadinhos de {titulo.lower()} com nota alta e muita gente aprovando.",
        "nomes": [],
    }


def textos(termo: str, nomes: list) -> dict:
    """Titulo da capa, subtitulo, humor e nomes curtos, pelo Gemini. Sem Gemini: padrao."""
    padrao = _textos_padrao(termo, len(nomes))
    try:
        prompt = (
            "Voce escreve para o perfil de achadinhos @clube.doquero (Instagram), em portugues do Brasil. "
            "Voz: proxima, bem-humorada, tom de 'achei e vim contar', frases curtas, sem exagero.\n"
            f"Tema do carrossel (busca em alta): {termo}\n"
            "Produtos:\n" + "\n".join(f"{i + 1}. {n}" for i, n in enumerate(nomes)) + "\n\n"
            "Devolva JSON com:\n"
            "- titulo: titulo da capa, 2 a 4 palavras, elegante (ex.: 'Casa organizada', 'Presentes até R$50' "
            "so se for verdade). Sem emoji.\n"
            "- subtitulo: ate 6 palavras para a capa. Sem emoji.\n"
            "- humor: 1 frase curta e engracada ligada ao tema (pode ter 1 emoji).\n"
            f"- separei: 1 frase comecando com 'Separei {len(nomes)} achadinhos' dizendo para que servem.\n"
            "- nomes: um nome curto (ate 4 palavras, minusculas) para cada produto, na mesma ordem.\n"
            "REGRAS OBRIGATORIAS: nunca dizer 'testei', 'comprei', 'uso em casa' ou 'amei'. Nunca inventar "
            "preco, medida, material ou beneficio que nao esteja no nome. Sem urgencia ('acaba hoje')."
        )
        gerado = _gemini([{"text": prompt}], {"type": "OBJECT", "properties": {
            "titulo": {"type": "STRING"}, "subtitulo": {"type": "STRING"},
            "humor": {"type": "STRING"}, "separei": {"type": "STRING"},
            "nomes": {"type": "ARRAY", "items": {"type": "STRING"}}},
            "required": ["titulo", "subtitulo", "humor", "separei", "nomes"]}, 0.7)
        if not isinstance(gerado, dict):
            print("  Carrossel: sem texto do Gemini; usando o texto padrao.")
            return padrao
    except Exception as erro:  # noqa: BLE001 - nunca deixa o carrossel sem texto
        print(f"  Carrossel: sem Gemini ({type(erro).__name__}); usando o texto padrao.")
        return padrao
    proibidas = ("testei", "comprei", "uso em casa", "amei", "acaba hoje", "últimas unidades")
    junto = " ".join(str(gerado.get(k, "")) for k in ("titulo", "subtitulo", "humor", "separei")).lower()
    if any(p in junto for p in proibidas):
        return padrao
    saida = dict(padrao)
    for chave in ("titulo", "subtitulo", "humor", "separei"):
        valor = str(gerado.get(chave) or "").strip()
        if valor:
            saida[chave] = valor
    nomes_ia = [str(n).strip() for n in (gerado.get("nomes") or [])]
    if len(nomes_ia) == len(nomes):
        saida["nomes"] = nomes_ia
    return saida


def legenda(termo: str, txt: dict) -> str:
    return (
        f"{txt['humor']}\n{txt['separei']}\n\n"
        "comenta QUERO 👇 que eu te mando todos os links no direct\n"
        "👉 achado novo todo dia no grupo do WhatsApp (link na bio)\n"
        "segue o @clube.doquero ✨\n\n"
        "#publi link de afiliada: posso ganhar comissão, sem custo extra pra você.\n"
        f"{_hashtags(termo)}"
    )


# ---------------------------------------------------------------- tudo junto

ESTILOS = ("classico", "revista")   # "revista": web/carrossel_revista.py (13/12/2026)


def montar(evitar: set | None = None, termos: list | None = None, estilo: str = "classico") -> dict:
    """Escolhe, desenha e escreve. Devolve {termo, titulo, legenda, laminas: [PIL], produtos: [...]}.
    Nao sobe nada e nao publica."""
    from web import carrossel_revista as cr

    revista = estilo == "revista"
    iniciar_prazo()
    termo, ofertas = escolher(evitar, termos)
    nomes_originais = [str(p.get("productName") or "") for p, _ in ofertas]
    txt = textos(termo, nomes_originais)
    nomes = txt["nomes"] or nomes_originais
    if revista:
        rev = cr.textos(_gemini, termo, TEMAS.get(termo) or txt["titulo"], nomes_originais)
        txt["titulo"] = rev["manchete"]
        laminas = [cr.montar_capa(ofertas[0][1], rev["manchete"], rev["pilula"])]
    else:
        laminas = [montar_capa(ofertas[0][1], txt["titulo"], txt["subtitulo"])]
    produtos = []
    for n, ((p, foto), nome) in enumerate(zip(ofertas, nomes), start=1):
        # "Sapateira 4 ou 5 Andares" sem os numeros vira "sapateira ou andares": tira o "ou" solto
        curto = " ".join(w for w in sd.nome_da_arte(nome, limite=34).split() if w != "ou")
        desenhar = cr.montar_lamina if revista else montar_lamina
        laminas.append(desenhar(foto, n, len(ofertas), curto))
        produtos.append({
            "item_id": str(p.get("itemId")),
            "titulo": str(p.get("productName") or curto)[:80],
            "nome": curto,
            "foto": str(p.get("imageUrl") or ""),
            "link": rw.link_afiliado_shopee(p) or str(p.get("offerLink") or ""),
        })
    if revista:
        laminas.append(cr.montar_final(ofertas[-1][1]))
        texto_legenda = cr.legenda(rev, _hashtags(termo))
    else:
        texto_legenda = legenda(termo, txt)
    return {"termo": termo, "titulo": txt["titulo"], "legenda": texto_legenda,
            "laminas": laminas, "produtos": produtos}
