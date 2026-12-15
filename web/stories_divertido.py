"""
stories_divertido.py
--------------------
Stories no estilo "divertido" (pedido da Keiti em 14/12/2026: os stories estavam
"muito sérios"; referência de clima: perfis de achadinhos com cara de amiga
mostrando o que achou — ideia nossa, sem copiar arte de ninguém).

- Cores vivas do Clube (vermelho e amarelo) por cima da própria foto do produto.
- Letra de máquina de escrever (Special Elite) e manuscrita (Caveat).
- Caixinhas de texto coloridas, adesivos desenhados (setinha, coração, "corre ver").
- Frases de amiga, sem inventar nada: preço, desconto, nota e vendas são os que a
  loja informou, com a data.

montar_arte: mesma assinatura de stories_dia.montar_arte (produto único).
montar_listinha: colagem 2x2 com 4 achados do mesmo tema.
montar_capa_fixada: as 3 capas de identidade para os posts fixados (1080x1350).
"""

from __future__ import annotations

import math
import random

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from web import stories_dia as sd

W, H = 1080, 1920
VERMELHO = (226, 35, 42)
VERMELHO_ESC = (150, 16, 24)
AMARELO = (255, 201, 60)
CREME = (255, 248, 236)
BRANCO = (255, 255, 255)
ESCURO = (30, 18, 14)
MAQUINA, MANUSCRITA = "SpecialElite-Regular.ttf", "Caveat-Bold.ttf"

FRASES_AMIGA = ["gente, olha isso", "achei e tive que mostrar", "olha o que eu achei",
                "salva esse achadinho", "não acreditei nesse preço", "achadinho do dia"]


def _f(nome: str, tam: int):
    return sd._fonte(nome, tam)


def _medir(texto: str, fonte) -> int:
    caixa = fonte.getbbox(texto)
    return caixa[2] - caixa[0]


def _quebrar(texto: str, fonte, largura: int, max_linhas: int = 3) -> list:
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = f"{atual} {palavra}".strip()
        if _medir(teste, fonte) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    if len(linhas) > max_linhas:
        linhas = linhas[:max_linhas]
        linhas[-1] = linhas[-1].rstrip(".,") + "…"
    return linhas


def _colar_girado(base: Image.Image, peca: Image.Image, centro: tuple, angulo: float) -> None:
    girada = peca.rotate(angulo, resample=Image.BICUBIC, expand=True)
    x, y = int(centro[0] - girada.width / 2), int(centro[1] - girada.height / 2)
    base.paste(girada, (x, y), girada)


def _sombra(peca: Image.Image, deslocar: int = 14, desfoque: int = 18, forca: int = 110) -> Image.Image:
    """Devolve a peça (RGBA) com uma sombra suave embaixo."""
    margem = desfoque * 2 + deslocar
    tela = Image.new("RGBA", (peca.width + margem * 2, peca.height + margem * 2), (0, 0, 0, 0))
    alfa = peca.split()[3].point(lambda a: forca if a > 0 else 0)
    sombra = Image.new("RGBA", peca.size, (40, 10, 10, 255))
    sombra.putalpha(alfa)
    tela.paste(sombra, (margem + deslocar // 2, margem + deslocar), sombra)
    tela = tela.filter(ImageFilter.GaussianBlur(desfoque))
    tela.paste(peca, (margem, margem), peca)
    return tela


def _caixinha(texto: str, fonte, fundo, cor, pad=(34, 18), raio=18, largura_max=None) -> Image.Image:
    linhas = _quebrar(texto, fonte, largura_max) if largura_max else [texto]
    alt_linha = fonte.getbbox("Ág")[3] - fonte.getbbox("Ág")[1]
    larg = max(_medir(l, fonte) for l in linhas) + pad[0] * 2
    alt = alt_linha * len(linhas) + int(alt_linha * 0.35) * (len(linhas) - 1) + pad[1] * 2 + 10
    peca = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(peca)
    d.rounded_rectangle((0, 0, larg - 1, alt - 1), radius=raio, fill=fundo)
    y = pad[1]
    for linha in linhas:
        d.text((larg // 2, y), linha, font=fonte, fill=cor, anchor="ma")
        y += int(alt_linha * 1.35)
    return peca


def _polaroid(foto: Image.Image, lado: int, borda: int = 26, base_extra: int = 70) -> Image.Image:
    quadro = Image.new("RGBA", (lado + borda * 2, lado + borda + base_extra), BRANCO + (255,))
    quadro.paste(ImageOps.fit(foto.convert("RGB"), (lado, lado), Image.LANCZOS), (borda, borda))
    return quadro


def _fita(larg: int = 170, alt: int = 52) -> Image.Image:
    fita = Image.new("RGBA", (larg, alt), (255, 236, 160, 200))
    d = ImageDraw.Draw(fita)
    for x in range(0, larg, 14):  # bordinha serrilhada
        d.polygon([(x, 0), (x + 7, 6), (x + 14, 0)], fill=(0, 0, 0, 0))
        d.polygon([(x, alt), (x + 7, alt - 6), (x + 14, alt)], fill=(0, 0, 0, 0))
    return fita


def _coracao(tam: int, cor=VERMELHO) -> Image.Image:
    peca = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
    d = ImageDraw.Draw(peca)
    pontos = []
    for i in range(200):
        t = math.pi * 2 * i / 200
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pontos.append((tam / 2 + x * tam / 36, tam / 2.2 - y * tam / 36))
    d.polygon(pontos, fill=cor, outline=BRANCO, width=max(3, tam // 18))
    return peca


def _selo(texto_cima: str, texto_baixo: str, tam: int = 250) -> Image.Image:
    """Adesivo redondo amarelo com borda serrilhada (ex.: -46% / OFF)."""
    peca = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
    d = ImageDraw.Draw(peca)
    pontos = []
    for i in range(48):
        r = tam / 2 if i % 2 == 0 else tam / 2 - tam * 0.06
        a = math.pi * 2 * i / 48
        pontos.append((tam / 2 + r * math.cos(a), tam / 2 + r * math.sin(a)))
    d.polygon(pontos, fill=AMARELO)
    d.ellipse((tam * .12, tam * .12, tam * .88, tam * .88), outline=VERMELHO, width=5)
    d.text((tam / 2, tam * .44), texto_cima, font=_f(sd.ALTA, int(tam * .36)), fill=VERMELHO_ESC, anchor="mm")
    d.text((tam / 2, tam * .70), texto_baixo, font=_f(sd.FORTE, int(tam * .13)), fill=VERMELHO_ESC, anchor="mm")
    return peca


def _seta_desenhada(d: ImageDraw.ImageDraw, pontos: list, cor=BRANCO, largura: int = 9) -> None:
    """Setinha 'feita à mão' (curva) terminando numa ponta."""
    d.line(pontos, fill=cor, width=largura, joint="curve")
    (x1, y1), (x2, y2) = pontos[-2], pontos[-1]
    ang = math.atan2(y2 - y1, x2 - x1)
    for lado in (-1, 1):
        a = ang + math.pi + lado * 0.55
        d.line([(x2, y2), (x2 + 46 * math.cos(a), y2 + 46 * math.sin(a))], fill=cor, width=largura)


def _fundo_foto(foto: Image.Image, cor=VERMELHO, forca: float = 0.72) -> Image.Image:
    """A própria foto do produto, desfocada, com uma camada da cor do Clube por cima."""
    fundo = ImageOps.fit(foto.convert("RGB"), (W // 4, H // 4), Image.LANCZOS)
    fundo = fundo.filter(ImageFilter.GaussianBlur(10)).resize((W, H), Image.BICUBIC)
    return Image.blend(fundo, Image.new("RGB", (W, H), cor), forca)


def _rodape(t: Image.Image, data: str, loja: str, cor=BRANCO) -> None:
    d = ImageDraw.Draw(t)
    d.text((W // 2, 1842), f"preço visto em {data} {'no' if loja == 'Mercado Livre' else 'na'} {loja}, "
           "pode mudar · link de afiliada", font=_f(sd.TEXTO, 24), fill=cor, anchor="mm")
    d.text((W // 2, 1882), "@clube.doquero", font=_f(sd.FORTE, 30), fill=cor, anchor="mm")


def _botao_quero(t: Image.Image, y: int, texto: str = "responde QUERO") -> None:
    caixa = _caixinha(texto, _f(sd.FORTE, 54), BRANCO + (255,), VERMELHO, pad=(60, 26), raio=60)
    _colar_girado(t, _sombra(caixa, 10, 12, 90), (W // 2, y), 0)


# ---------------------------------------------------------------- produto único

def montar_arte(foto: Image.Image, nome: str, preco: float, desconto: float,
                nota: float, vendas: float, data: str, chamada: str = "responde QUERO",
                loja: str = "Shopee") -> Image.Image:
    t = _fundo_foto(foto).convert("RGBA")

    # frase de amiga, manuscrita, numa caixinha amarela torta
    frase = random.choice(FRASES_AMIGA)
    topo = _caixinha(frase, _f(MANUSCRITA, 92), AMARELO + (255,), VERMELHO_ESC, pad=(46, 14), raio=22)
    _colar_girado(t, _sombra(topo), (W // 2, 205), -3)

    # foto em polaroid com fitinha
    pola = _polaroid(foto, 700)
    _colar_girado(t, _sombra(pola, 22, 26, 130), (W // 2 - 10, 790), 2.5)
    _colar_girado(t, _fita(), (W // 2 - 10, 400), -6)

    # adesivo de desconto e coraçãozinho
    if desconto >= 5:
        _colar_girado(t, _selo(f"-{int(desconto)}%", "OFF"), (850, 470), 12)
    _colar_girado(t, _coracao(130), (170, 1140), -15)

    # nome na máquina de escrever, em papel creme
    nome = nome[:1].upper() + nome[1:]
    papel = _caixinha(nome, _f(MAQUINA, 54), CREME + (255,), ESCURO, pad=(44, 26), raio=6, largura_max=820)
    _colar_girado(t, _sombra(papel, 10, 14, 90), (W // 2, 1300), -1.5)

    # preço numa pílula vermelha + nota/vendas
    y = 1300 + papel.height // 2 + 90
    if preco:
        pilula = _caixinha(f"a partir de R$ {sd._preco(preco)}", _f(sd.FORTE, 56),
                           VERMELHO + (255,), BRANCO, pad=(48, 18), raio=50)
        _colar_girado(t, _sombra(pilula, 8, 10, 80), (W // 2, y), 1.5)
        y += pilula.height // 2 + 50
    partes = ([f"nota {nota:.1f}".replace(".", ",")] if nota else []) + ([sd._mil(vendas)] if vendas else [])
    d = ImageDraw.Draw(t)
    if partes:
        d.text((W // 2, y), " · ".join(partes), font=_f(sd.FORTE, 36), fill=BRANCO, anchor="mm")

    # "corre ver" + setinha até o botão
    corre = _caixinha("corre ver!", _f(MANUSCRITA, 64), AMARELO + (255,), VERMELHO_ESC, pad=(30, 8), raio=16)
    _colar_girado(t, corre, (905, 1660), -8)
    _seta_desenhada(d, [(880, 1705), (850, 1740), (800, 1752)])
    _botao_quero(t, 1745, chamada)
    _rodape(t, data, loja)
    return t.convert("RGB")


# ---------------------------------------------------------------- listinha 2x2

def montar_listinha(fotos: list, titulo: str, data: str, precos: list | None = None,
                    lojas: str = "Shopee") -> Image.Image:
    """Colagem 2x2 de 4 achados do mesmo tema, faixa no meio com o título numa pílula."""
    if len(fotos) != 4:
        raise ValueError("a listinha precisa de 4 fotos")
    t = Image.new("RGB", (W, H), VERMELHO)
    lado, gap = 520, 14
    for i, foto in enumerate(fotos):
        x = gap + (i % 2) * (lado + gap) + (W - 2 * lado - 3 * gap) // 2
        y = (gap + 40) if i < 2 else 1080
        t.paste(ImageOps.fit(foto.convert("RGB"), (lado, 800 if i < 2 else 760), Image.LANCZOS), (x, y))
        d = ImageDraw.Draw(t)
        num = 62
        d.ellipse((x + 18, y + 18, x + 18 + num, y + 18 + num), fill=AMARELO, outline=BRANCO, width=4)
        d.text((x + 18 + num // 2, y + 18 + num // 2), str(i + 1), font=_f(sd.FORTE, 38),
               fill=VERMELHO_ESC, anchor="mm")
        if precos and precos[i]:
            etiqueta = _caixinha(f"R$ {sd._preco(precos[i])}", _f(sd.FORTE, 36), BRANCO + (255,), VERMELHO,
                                 pad=(22, 10), raio=30)
            alt = 800 if i < 2 else 760
            t.paste(etiqueta, (x + lado - etiqueta.width - 16, y + alt - etiqueta.height - 16), etiqueta)

    t = t.convert("RGBA")
    d = ImageDraw.Draw(t)
    d.rectangle((0, 868, W, 1066), fill=VERMELHO)  # faixa do meio
    pilula = _caixinha(titulo, _f(MANUSCRITA, 88), AMARELO + (255,), VERMELHO_ESC, pad=(50, 8), raio=60)
    _colar_girado(t, _sombra(pilula, 8, 12, 90), (W // 2, 930), -2)
    d = ImageDraw.Draw(t)
    d.text((W // 2, 1030), "responde QUERO pra receber os links", font=_f(sd.FORTE, 40),
           fill=BRANCO, anchor="mm")
    _colar_girado(t, _coracao(110, AMARELO), (960, 1010), 14)

    d.rectangle((0, 1830, W, H), fill=VERMELHO)
    _rodape(t, data, lojas)
    return t.convert("RGB")


# ---------------------------------------------------------------- capas fixadas

CAPAS_FIXADAS = [
    {"manuscrita": "aqui tem", "linhas": ["+ promoções", "+ descontos", "+ cupons"], "rodape": "todo dia, sem enrolação"},
    {"manuscrita": "prazer,", "linhas": ["Clube", "do QUERO"], "rodape": "achados que valem o preço"},
    {"manuscrita": "onde achar", "linhas": ["links na bio", "destaques", "grupo VIP"], "rodape": "é só tocar e chegar junto"},
]


def montar_capa_fixada(indice: int) -> Image.Image:
    """Capa de identidade (1080x1350) para os 3 posts fixados, nas cores do Clube."""
    capa = CAPAS_FIXADAS[indice]
    LW, LH = 1080, 1350
    t = Image.new("RGBA", (LW, LH), VERMELHO + (255,))
    d = ImageDraw.Draw(t)
    for x in range(-LH, LW, 90):  # listras diagonais suaves
        d.line([(x, LH), (x + LH, 0)], fill=(236, 52, 58, 255), width=30)
    d.ellipse((-160, -160, 300, 300), fill=AMARELO + (255,))
    d.ellipse((LW - 260, LH - 260, LW + 180, LH + 180), fill=AMARELO + (255,))

    alto = _caixinha(capa["manuscrita"], _f(MANUSCRITA, 110), BRANCO + (255,), VERMELHO, pad=(46, 6), raio=24)
    _colar_girado(t, _sombra(alto), (LW // 2, 300), -4)
    y = 500
    for linha in capa["linhas"]:
        fonte = _f(sd.ALTA, 170 if len(capa["linhas"]) == 2 else 140)
        d = ImageDraw.Draw(t)
        d.text((LW // 2 + 6, y + 8), linha.upper(), font=fonte, fill=VERMELHO_ESC, anchor="mm")
        d.text((LW // 2, y), linha.upper(), font=fonte, fill=BRANCO, anchor="mm")
        y += 170 if len(capa["linhas"]) == 2 else 150
    papel = _caixinha(capa["rodape"], _f(MAQUINA, 50), CREME + (255,), ESCURO, pad=(40, 20), raio=6)
    _colar_girado(t, _sombra(papel, 10, 14, 90), (LW // 2, y + 90), 1.5)
    _colar_girado(t, _coracao(120, AMARELO), (LW - 170, 230), 12)
    d = ImageDraw.Draw(t)
    d.text((LW // 2, LH - 70), "@clube.doquero", font=_f(sd.FORTE, 40), fill=BRANCO, anchor="mm")
    return t.convert("RGB")
