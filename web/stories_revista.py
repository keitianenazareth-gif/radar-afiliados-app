"""
stories_revista.py
------------------
Story de achadinho no estilo "revista" (pedido da Keiti em 13/12/2026), no
mesmo visual do carrossel revista (web/carrossel_revista.py):

fundo creme, manchete curta em letra serifada vinho, foto grande do produto
num cartao, pilula amarela de desconto, preco real numa pilula vinho e o
botao "responde QUERO".

Mesma assinatura de stories_dia.montar_arte, para o especialista_ig.py trocar
de estilo sem mudar mais nada. Preco, nota e vendas sao os que a loja informou
(com a data), nunca inventados.
"""

from __future__ import annotations

import random

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from web import stories_dia as sd
from web.carrossel_revista import AMARELO, CREME, ESCURO, SERIFA, SERIFA_MEDIA, VINHO, _encaixar_texto, _medir

W, H = 1080, 1920
CARTAO = 860


def manchete(desconto: float, vendas: float, loja: str) -> str:
    """Gancho curto e verdadeiro (so usa dado que a loja informou)."""
    opcoes = ["Olha o que eu achei", "Parece caro, mas não é", "Esse vale o clique",
              f"Achadinho {'do' if loja == 'Mercado Livre' else 'da'} {loja}"]
    if desconto >= 30:
        opcoes.append(f"{int(desconto)}% mais barato")
    if vendas >= 1000:
        opcoes.append(f"+{int(vendas // 1000)} mil já levaram")
    return random.choice(opcoes)


def _cartao_foto(t: Image.Image, foto: Image.Image, y: int) -> tuple:
    x = (W - CARTAO) // 2
    caixa = (x, y, x + CARTAO, y + CARTAO)
    sombra = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sombra).rounded_rectangle((x + 6, y + 18, x + CARTAO + 6, y + CARTAO + 18), 40, fill=120)
    t.paste(Image.new("RGB", (W, H), (60, 40, 30)), mask=sombra.filter(ImageFilter.GaussianBlur(28)))
    quadrada = ImageOps.fit(foto.convert("RGB"), (CARTAO, CARTAO), Image.LANCZOS)
    mascara = Image.new("L", (CARTAO, CARTAO), 0)
    ImageDraw.Draw(mascara).rounded_rectangle((0, 0, CARTAO, CARTAO), 40, fill=255)
    t.paste(quadrada, (x, y), mascara)
    return caixa


def _pilula(d: ImageDraw.ImageDraw, centro: tuple, texto: str, fonte, fundo, cor, altura: int) -> None:
    larg = int(_medir(texto, fonte)) + altura
    cx, cy = centro
    d.rounded_rectangle((cx - larg // 2, cy - altura // 2, cx + larg // 2, cy + altura // 2),
                        radius=altura // 2, fill=fundo)
    d.text((cx, cy), texto, font=fonte, fill=cor, anchor="mm")


def montar_arte(foto: Image.Image, nome: str, preco: float, desconto: float,
                nota: float, vendas: float, data: str, chamada: str = "responde QUERO",
                loja: str = "Shopee") -> Image.Image:
    t = Image.new("RGB", (W, H), CREME)
    d = ImageDraw.Draw(t)

    # topo: etiqueta pequena + manchete
    d.text((W // 2, 120), f"achadinho do dia · {data}", font=sd._fonte(sd.FORTE, 34), fill=VINHO, anchor="mm")
    linhas, fonte, tam = _encaixar_texto(manchete(desconto, vendas, loja), SERIFA, (120, 108, 96, 86), 940, 2)
    y = 250 if len(linhas) == 1 else 200
    for linha in linhas:
        d.text((W // 2, y), linha, font=fonte, fill=VINHO, anchor="mm")
        y += int(tam * 1.05)

    # foto grande do produto
    y_cartao = 440
    caixa = _cartao_foto(t, foto, y_cartao)
    d = ImageDraw.Draw(t)
    if desconto:
        _pilula(d, (caixa[2] - 120, caixa[1] + 70), f"-{int(desconto)}% OFF",
                sd._fonte(sd.FORTE, 44), AMARELO, ESCURO, 86)

    # nome do produto
    nome = nome[:1].upper() + nome[1:]
    linhas, fonte, tam = _encaixar_texto(nome, SERIFA_MEDIA, (64, 56, 50, 44), 920, 2)
    y = caixa[3] + 80
    for linha in linhas:
        d.text((W // 2, y), linha, font=fonte, fill=ESCURO, anchor="mm")
        y += int(tam * 1.15)

    # preco real + nota/vendas
    y += 50
    if preco:
        _pilula(d, (W // 2, y), f"a partir de R$ {sd._preco(preco)}", sd._fonte(sd.FORTE, 50), VINHO, CREME, 100)
        y += 85
    partes = ([f"nota {nota:.1f}".replace(".", ",")] if nota else []) + ([sd._mil(vendas)] if vendas else [])
    if partes:
        d.text((W // 2, y), " · ".join(partes), font=sd._fonte(sd.TEXTO, 34), fill=ESCURO, anchor="mm")

    # chamada
    fc = sd._fonte(sd.FORTE, 44)
    larg = int(_medir(chamada, fc)) + 150
    caixa = ((W - larg) // 2, 1690, (W + larg) // 2, 1790)
    d.rounded_rectangle(caixa, radius=50, outline=VINHO, width=5, fill=(255, 255, 255))
    d.ellipse((caixa[0] + 40, 1729, caixa[0] + 62, 1751), fill=AMARELO)
    d.text((W // 2 + 15, 1740), chamada, font=fc, fill=VINHO, anchor="mm")

    d.text((W // 2, 1840), f"preço visto em {data} {'no' if loja == 'Mercado Livre' else 'na'} {loja}, "
           "pode mudar · link de afiliada", font=sd._fonte(sd.TEXTO, 24), fill=(110, 95, 85), anchor="mm")
    d.text((W // 2, 1880), "@clube.doquero", font=sd._fonte(sd.FORTE, 28), fill=VINHO, anchor="mm")
    return t
