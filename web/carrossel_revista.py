"""
carrossel_revista.py
--------------------
Estilo "revista" do carrossel do feed (pedido da Keiti em 13/12/2026, inspirado
na FORMULA do @ofertasquecompensam.br, sem copiar arte nem texto):

- Capa: foto grande na tela toda, manchete de curiosidade em letra serifada
  grossa (vinho), com brilho creme atras, e uma "pilula" vinho com o fim da frase.
- Laminas: foto do produto na tela toda e uma etiqueta branca simples dizendo o
  que e'. Sem preco, sem selo.
- Ultima lamina: "Comenta QUERO" em fundo creme.
- Legenda curta: gancho, "Comenta QUERO", aviso para seguir e *publicidade.

Paleta do Clube: vinho #7A1F24, creme #F6EFE6, detalhe amarelo #FFC93C.
Fonte: Playfair Display (licenca OFL, em web/static/fonts).

Quem escolhe as ofertas e publica continua sendo carrossel_dia.py /
especialista_ig.py. Este arquivo so desenha e escreve.
"""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from web import stories_dia as sd

W, H = 1080, 1350
VINHO = (122, 31, 36)
CREME = (246, 239, 230)
AMARELO = (255, 201, 60)
ESCURO = (40, 24, 22)
SERIFA, SERIFA_MEDIA = "PlayfairDisplay-Black.ttf", "PlayfairDisplay-Bold.ttf"

PROIBIDAS = ("testei", "comprei", "uso em casa", "amei", "acaba hoje", "últimas unidades",
             "eu uso", "não troco", "meus favoritos", "na minha casa")


# ---------------------------------------------------------------- utilidades

def _encaixar(foto: Image.Image, centro_y: float = 0.42) -> Image.Image:
    return ImageOps.fit(foto.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, centro_y))


def _medir(texto: str, fonte) -> float:
    return ImageDraw.Draw(Image.new("RGB", (10, 10))).textlength(texto, font=fonte)


def _quebrar(texto: str, fonte, largura: int) -> list:
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = f"{atual} {palavra}".strip()
        if atual and _medir(teste, fonte) > largura:
            linhas.append(atual)
            atual = palavra
        else:
            atual = teste
    return linhas + ([atual] if atual else [])


def _encaixar_texto(texto: str, nome_fonte: str, tamanhos: tuple, largura: int, max_linhas: int):
    """(linhas, fonte, tamanho): maior tamanho em que o texto cabe em max_linhas."""
    for tam in tamanhos:
        fonte = sd._fonte(nome_fonte, tam)
        linhas = _quebrar(texto, fonte, largura)
        if len(linhas) <= max_linhas and all(_medir(l, fonte) <= largura for l in linhas):
            return linhas, fonte, tam
    fonte = sd._fonte(nome_fonte, tamanhos[-1])
    return _quebrar(texto, fonte, largura), fonte, tamanhos[-1]


def _brilho(t: Image.Image, caixa: tuple, forca: int = 235, raio: int = 60) -> None:
    """Mancha creme desfocada atras do texto (deixa a manchete legivel em qualquer foto)."""
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle(caixa, radius=80, fill=forca)
    t.paste(Image.new("RGB", (W, H), CREME), mask=m.filter(ImageFilter.GaussianBlur(raio)))


def _texto_com_halo(t: Image.Image, xy: tuple, texto: str, fonte, cor=VINHO, halo=CREME) -> None:
    cam = Image.new("L", (W, H), 0)
    ImageDraw.Draw(cam).text(xy, texto, font=fonte, fill=255, anchor="mm",
                             stroke_width=10, stroke_fill=255)
    t.paste(Image.new("RGB", (W, H), halo), mask=cam.filter(ImageFilter.GaussianBlur(9)))
    ImageDraw.Draw(t).text(xy, texto, font=fonte, fill=cor, anchor="mm")


def _sombra_caixa(t: Image.Image, caixa: tuple, raio: int) -> None:
    m = Image.new("L", (W, H), 0)
    x0, y0, x1, y1 = caixa
    ImageDraw.Draw(m).rounded_rectangle((x0 + 4, y0 + 10, x1 + 4, y1 + 10), radius=raio, fill=110)
    t.paste(Image.new("RGB", (W, H), (0, 0, 0)), mask=m.filter(ImageFilter.GaussianBlur(14)))


# ---------------------------------------------------------------- laminas

def montar_capa(foto: Image.Image, manchete: str, pilula: str) -> Image.Image:
    t = _encaixar(foto, 0.30)
    linhas, fonte, tam = _encaixar_texto(manchete.upper(), SERIFA, (132, 118, 104, 92, 82, 74), 940, 4)
    passo = int(tam * 1.04)
    altura = passo * len(linhas)
    base = H - 150                       # a pilula fica embaixo da manchete
    topo = base - 40 - altura
    _brilho(t, (40, topo - 60, W - 40, base + 70))
    y = topo + passo // 2
    for linha in linhas:
        _texto_com_halo(t, (W // 2, y), linha, fonte)
        y += passo

    if pilula:
        fp = sd._fonte(sd.FORTE, 40)
        texto = pilula.strip().lower()
        larg = min(W - 160, int(_medir(texto, fp)) + 90)
        x0, y0 = (W - larg) // 2, base - 6
        caixa = (x0, y0, x0 + larg, y0 + 76)
        _sombra_caixa(t, caixa, 38)
        d = ImageDraw.Draw(t)
        d.rounded_rectangle(caixa, radius=38, fill=VINHO)
        d.text((W // 2, y0 + 38), texto, font=fp, fill=CREME, anchor="mm")
        d.ellipse((x0 + 22, y0 + 32, x0 + 34, y0 + 44), fill=AMARELO)   # detalhe amarelo do Clube

    d = ImageDraw.Draw(t)
    d.text((W // 2, H - 34), "@clube.doquero", font=sd._fonte(sd.TEXTO, 26), fill=VINHO, anchor="mm")
    return t


def montar_lamina(foto: Image.Image, numero_item: int, total: int, nome: str) -> Image.Image:
    t = _encaixar(foto, 0.5)
    fonte_nome = SERIFA_MEDIA
    linhas, fonte, tam = _encaixar_texto(nome[:1].upper() + nome[1:], fonte_nome, (66, 58, 52, 46), 700, 2)
    larg = max(int(_medir(l, fonte)) for l in linhas) + 70
    alt = int(tam * 1.18) * len(linhas) + 40
    x0, y0 = 70, 150
    caixa = (x0, y0, x0 + larg, y0 + alt)
    _sombra_caixa(t, caixa, 10)
    d = ImageDraw.Draw(t)
    d.rounded_rectangle(caixa, radius=10, fill=(255, 255, 255))
    y = y0 + 20 + int(tam * 0.59)
    for linha in linhas:
        d.text((x0 + 35, y), linha, font=fonte, fill=ESCURO, anchor="lm")
        y += int(tam * 1.18)

    # cantinho discreto: numero do item
    fp = sd._fonte(sd.FORTE, 28)
    marca = f"{numero_item}/{total}"
    lx = int(_medir(marca, fp)) + 40
    caixa = (W - 70 - lx, H - 110, W - 70, H - 60)
    d.rounded_rectangle(caixa, radius=25, fill=CREME)
    d.text(((caixa[0] + caixa[2]) // 2, H - 85), marca, font=fp, fill=VINHO, anchor="mm")
    return t


def montar_final(foto: Image.Image | None = None) -> Image.Image:
    """Ultima lamina: chamada para comentar QUERO e entrar no grupo."""
    t = Image.new("RGB", (W, H), CREME)
    if foto is not None:      # foto bem clarinha ao fundo, so de textura
        fundo = _encaixar(foto, 0.5).filter(ImageFilter.GaussianBlur(18))
        t = Image.blend(fundo, t, 0.82)
    d = ImageDraw.Draw(t)
    fonte = sd._fonte(SERIFA, 150)
    d.text((W // 2, 520), "Comenta", font=fonte, fill=VINHO, anchor="mm")
    d.text((W // 2, 690), "QUERO", font=sd._fonte(SERIFA, 190), fill=VINHO, anchor="mm")
    d.rounded_rectangle((W // 2 - 70, 800, W // 2 + 70, 812), radius=6, fill=AMARELO)
    corpo = sd._fonte(sd.TEXTO, 40)
    for n, linha in enumerate(("que eu te mando todos os links", "no seu direct")):
        d.text((W // 2, 900 + n * 58), linha, font=corpo, fill=ESCURO, anchor="mm")
    fp = sd._fonte(sd.FORTE, 36)
    texto = "cupons todo dia no grupo VIP · link na bio"
    larg = int(_medir(texto, fp)) + 80
    caixa = ((W - larg) // 2, 1080, (W + larg) // 2, 1156)
    d.rounded_rectangle(caixa, radius=38, fill=VINHO)
    d.text((W // 2, 1118), texto, font=fp, fill=CREME, anchor="mm")
    d.text((W // 2, H - 60), "@clube.doquero", font=sd._fonte(sd.TEXTO, 30), fill=VINHO, anchor="mm")
    return t


# ---------------------------------------------------------------- texto

def textos_padrao(titulo_tema: str, quantidade: int) -> dict:
    return {
        "manchete": f"{titulo_tema} gastando pouco",
        "pilula": f"{quantidade} achados da Shopee",
        "gancho": f"Separei {quantidade} achadinhos que fazem diferença no dia a dia.",
    }


def textos(gemini, termo: str, titulo_tema: str, nomes: list) -> dict:
    """Manchete, pilula e gancho da legenda pelo Gemini (`gemini` e' carrossel_dia._gemini)."""
    padrao = textos_padrao(titulo_tema, len(nomes))
    prompt = (
        "Voce escreve manchetes de capa para o perfil de achadinhos @clube.doquero (Instagram), "
        "em portugues do Brasil. Estilo: manchete de revista que da curiosidade, falando como amiga, "
        "com uma palavra forte ou engracada. A capa tem a MANCHETE (grande) e uma PILULA (o fim da frase, pequeno).\n"
        "Exemplos do ESTILO (nao repita): 'Achados da Shopee que deixam a cozinha com cara de revista' / "
        "pilula 'sem gastar muito'; 'Coisas que eu não sabia que precisava' / pilula 'até ver isso'; "
        "'O banheiro mais cheiroso da rua' / pilula 'com 5 achadinhos'.\n"
        f"Tema: {termo}\nProdutos:\n" + "\n".join(f"- {n}" for n in nomes) + "\n\n"
        "Devolva JSON com:\n"
        "- manchete: 4 a 8 palavras, sem emoji, sem ponto final.\n"
        "- pilula: 2 a 5 palavras que completam a manchete, sem emoji.\n"
        "- gancho: 1 frase curta para o comeco da legenda (pode ter 1 emoji).\n"
        "REGRAS: nunca dizer que comprou, testou, usa ou ama o produto ('testei', 'comprei', 'uso em casa', "
        "'amei', 'meus favoritos', 'não troco'). Nunca inventar preco, desconto, medida ou beneficio que nao "
        "esteja no nome. Sem urgencia falsa ('acaba hoje', 'ultimas unidades')."
    )
    try:
        gerado = gemini([{"text": prompt}], {"type": "OBJECT", "properties": {
            "manchete": {"type": "STRING"}, "pilula": {"type": "STRING"}, "gancho": {"type": "STRING"}},
            "required": ["manchete", "pilula", "gancho"]}, 0.8)
    except Exception as erro:  # noqa: BLE001 - nunca deixa o carrossel sem texto
        print(f"  Carrossel revista: sem Gemini ({type(erro).__name__}); usando o texto padrao.")
        return padrao
    if not isinstance(gerado, dict):
        return padrao
    junto = " ".join(str(gerado.get(k, "")) for k in ("manchete", "pilula", "gancho")).lower()
    if any(p in junto for p in PROIBIDAS):
        return padrao
    saida = dict(padrao)
    for chave in ("manchete", "pilula", "gancho"):
        valor = str(gerado.get(chave) or "").strip().rstrip(".")
        if valor:
            saida[chave] = valor
    if len(saida["manchete"].split()) > 10:
        saida["manchete"] = padrao["manchete"]
    return saida


def legenda(txt: dict, hashtags: str) -> str:
    return (
        f"{txt['gancho']}\n\n"
        "Comenta QUERO que eu te mando todos os links no direct 💌\n"
        "Segue o @clube.doquero pra mensagem não cair em \"pedidos\".\n\n"
        "Cupons todo dia no grupo VIP do WhatsApp (link na bio).\n\n"
        "*publicidade · link de afiliada: posso ganhar comissão, sem custo extra pra você.\n"
        f"{hashtags}"
    )
