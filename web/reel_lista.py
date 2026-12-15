"""
reel_lista.py
-------------
Reel de lista ("5 presentes de amigo secreto ate R$ 50"): capa com a manchete,
as artes dos stories do dia (ja com foto, preco e "responde QUERO"), uma por vez,
e o final "Comenta QUERO". Sem musica: a Keiti poe o audio em alta pelo app do
Instagram na hora de postar (audio em alta ajuda o alcance).

Pedido da Keiti em 14/12/2026.
"""

from __future__ import annotations

import os
import tempfile

from PIL import Image, ImageDraw, ImageOps

from web import stories_dia as sd
from web.carrossel_revista import AMARELO, CREME, ESCURO, SERIFA, VINHO, _encaixar_texto, _medir

W, H = 1080, 1920
SEG_CAPA, SEG_ITEM, SEG_FINAL = 2.5, 2.2, 2.5


def _capa(manchete: str, pilula: str) -> Image.Image:
    t = Image.new("RGB", (W, H), CREME)
    d = ImageDraw.Draw(t)
    linhas, fonte, tam = _encaixar_texto(manchete.upper(), SERIFA, (150, 132, 118, 104, 92), 960, 5)
    passo = int(tam * 1.05)
    y = H // 2 - (passo * len(linhas)) // 2 - 60 + passo // 2
    for linha in linhas:
        d.text((W // 2, y), linha, font=fonte, fill=VINHO, anchor="mm")
        y += passo
    if pilula:
        fp = sd._fonte(sd.FORTE, 52)
        larg = int(_medir(pilula, fp)) + 120
        y0 = y + 30
        d.rounded_rectangle(((W - larg) // 2, y0, (W + larg) // 2, y0 + 104), radius=52, fill=VINHO)
        d.ellipse(((W - larg) // 2 + 34, y0 + 44, (W - larg) // 2 + 52, y0 + 62), fill=AMARELO)
        d.text((W // 2 + 12, y0 + 52), pilula, font=fp, fill=CREME, anchor="mm")
    d.text((W // 2, H - 120), "@clube.doquero", font=sd._fonte(sd.FORTE, 40), fill=VINHO, anchor="mm")
    return t


def _final(pergunta: str = "") -> Image.Image:
    """Plano de Reels (dez/2026): pergunta de verdade + convite para seguir e comentar QUERO."""
    t = Image.new("RGB", (W, H), CREME)
    d = ImageDraw.Draw(t)
    y = 640
    if pergunta:
        linhas, fonte, tam = _encaixar_texto(pergunta, SERIFA, (96, 84, 74), 940, 3)
        for linha in linhas:
            d.text((W // 2, y), linha, font=fonte, fill=VINHO, anchor="mm")
            y += int(tam * 1.1)
        y += 60
    d.rounded_rectangle((W // 2 - 90, y, W // 2 + 90, y + 14), radius=7, fill=AMARELO)
    corpo = sd._fonte(sd.TEXTO, 46)
    for n, linha in enumerate(("Segue o @clube.doquero", "pro garimpo da semana",
                               "e comenta QUERO", "que eu te mando os links")):
        d.text((W // 2, y + 110 + n * 70), linha, font=corpo, fill=ESCURO, anchor="mm")
    d.text((W // 2, H - 120), "@clube.doquero", font=sd._fonte(sd.FORTE, 40), fill=VINHO, anchor="mm")
    return t


def montar(urls: list, manchete: str, pilula: str = "", pergunta: str = "") -> str:
    """Baixa as artes, monta o mp4 (1080x1920, 30 fps) e devolve o caminho do arquivo.
    Usa o ffmpeg direto (concat de imagens), sem moviepy: no Render gratuito (512 MB) o
    moviepy estourou a memoria em 14/12."""
    import subprocess

    import imageio_ffmpeg

    pasta = tempfile.mkdtemp(prefix="reel_")
    quadros = []

    def guardar(imagem: Image.Image, segundos: float) -> None:
        caminho = os.path.join(pasta, f"q{len(quadros)}.jpg")
        imagem.save(caminho, quality=90)
        imagem.close()
        quadros.append((caminho, segundos))

    guardar(_capa(manchete, pilula), SEG_CAPA)
    for url in urls[:8]:
        foto = sd._baixar_foto(url)
        guardar(ImageOps.fit(foto, (W, H), Image.LANCZOS), SEG_ITEM)
        foto.close()
    if len(quadros) < 3:
        raise ValueError("Preciso de pelo menos 2 artes.")
    guardar(_final(pergunta), SEG_FINAL)

    lista = os.path.join(pasta, "lista.txt")
    with open(lista, "w", encoding="utf-8") as f:
        for caminho, segundos in quadros:
            f.write(f"file '{caminho}'\nduration {segundos}\n")
        f.write(f"file '{quadros[-1][0]}'\n")  # o concat precisa repetir o ultimo
    saida = os.path.join(pasta, "reel.mp4")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", lista, "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                    "-threads", "1", "-movflags", "+faststart", saida], check=True, timeout=240)
    return saida
