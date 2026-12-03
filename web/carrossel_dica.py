"""
carrossel_dica.py
-----------------
Formatos de CRESCIMENTO da pagina (plano em C:\\Projetos\\clubedoquero\\Plano - crescimento da pagina.md):

- Carrossel de DICA (terca e quinta, 19h): capa com a promessa, 1 dica por lamina (com o produto
  que ajuda naquela dica) e lamina final "salva pra nao perder · manda pra amiga".
- Story "segue pra ver amanha" (terca e quinta, 15h): previa desfocada do proximo achado.

Mesmo estilo aprovado do carrossel (foto de ambiente, letras altas, sem preco e sem selo).
So desenha e escreve: quem publica e' o especialista_ig.py.
"""

from __future__ import annotations

import random

from PIL import Image, ImageDraw, ImageFilter

import robo_whatsapp as rw
from web import carrossel_dia as cd
from web import stories_dia as sd

W, H = cd.W, cd.H
BRANCO, ESC, ROSA = cd.BRANCO, cd.ESC, cd.ROSA
MIN_DICAS, MAX_DICAS = 4, 5

# busca na Shopee -> assunto da dica (o Gemini escreve a promessa da capa a partir disso)
TEMAS_DICA = {
    "organizador geladeira": "geladeira organizada",
    "organizador guarda roupa": "guarda-roupa organizado",
    "organizador banheiro": "banheiro com cara de hotel",
    "organizador cozinha": "cozinha organizada",
    "organizador gaveta": "gavetas organizadas",
    "decoracao natal mesa": "mesa de Natal bonita gastando pouco",
    "organizador lavanderia": "lavanderia organizada",
}
HASHTAGS_DICA = "#dicasdeorganizacao #organizacao #casaorganizada #dicasdecasa"


class DicaError(Exception):
    pass


# ---------------------------------------------------------------- produtos

def escolher(evitar: set | None = None) -> tuple:
    """(termo, assunto, ofertas) de um tema de dica com produtos bons e fotos aprovadas."""
    evitar = set(evitar or ())
    for termo in random.sample(list(TEMAS_DICA), 3):  # no maximo 3 temas por rodada
        ofertas = cd.ofertas_do_tema(termo, evitar)
        if len(ofertas) >= MIN_DICAS:
            return termo, TEMAS_DICA[termo], ofertas[:MAX_DICAS]
    raise DicaError(f"não achei {MIN_DICAS} produtos bons para um carrossel de dica")


# ---------------------------------------------------------------- texto

PROIBIDAS = ("testei", "comprei", "uso em casa", "amei", "acaba hoje", "últimas unidades", "eu fiz", "fiz em casa")


def textos(assunto: str, nomes: list) -> dict | None:
    """Promessa da capa, 1 dica por produto, abertura da legenda. None se o Gemini falhar."""
    prompt = (
        "Voce escreve para o perfil @clube.doquero (Instagram, casa e achadinhos), em portugues do Brasil. "
        "Voz: proxima, leve, frases curtas.\n"
        f"Carrossel de DICAS sobre: {assunto}.\n"
        "Cada lamina tem 1 dica pratica que usa o produto abaixo (na mesma ordem):\n"
        + "\n".join(f"{i + 1}. {n}" for i, n in enumerate(nomes)) + "\n\n"
        "Devolva JSON com:\n"
        f"- titulo: promessa da capa, 3 a 7 palavras (ex.: '{len(nomes)} truques pra geladeira ficar organizada'). Sem emoji.\n"
        "- dicas: uma por produto, na mesma ordem, cada uma com:\n"
        "    dica: a dica em ate 6 palavras, comecando com verbo (ex.: 'Separe por categoria').\n"
        "    detalhe: ate 14 palavras explicando, citando o tipo de produto (ex.: 'cestos transparentes "
        "deixam tudo a vista e acabam com o pote perdido').\n"
        "    nome: nome curto do produto, ate 4 palavras, minusculas.\n"
        "- abertura: 1 ou 2 frases para a legenda, leves, com no maximo 1 emoji.\n"
        "REGRAS OBRIGATORIAS: dica generica e de bom senso. Nunca dizer 'testei', 'comprei', 'uso em casa', "
        "'eu fiz' ou 'amei'. Nunca inventar medida, material, resultado ou beneficio que nao esteja no nome "
        "do produto. Sem preco. Sem urgencia."
    )
    esquema = {"type": "OBJECT", "properties": {
        "titulo": {"type": "STRING"}, "abertura": {"type": "STRING"},
        "dicas": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "dica": {"type": "STRING"}, "detalhe": {"type": "STRING"}, "nome": {"type": "STRING"}},
            "required": ["dica", "detalhe", "nome"]}}},
        "required": ["titulo", "abertura", "dicas"]}
    gerado = cd._gemini([{"text": prompt}], esquema, 0.7)
    if not isinstance(gerado, dict) or len(gerado.get("dicas") or []) != len(nomes):
        return None
    junto = str(gerado).lower()
    if any(p in junto for p in PROIBIDAS):
        return None
    return gerado


def legenda(txt: dict, assunto: str) -> str:
    return (
        f"{txt['abertura']}\n"
        "Salva esse post pra consultar quando for arrumar ✨\n\n"
        "comenta QUERO 👇 que eu te mando os links dos achados no direct\n"
        "manda pra amiga que vive dizendo que vai organizar 😅\n"
        "👉 achado novo todo dia no grupo do WhatsApp (link na bio)\n\n"
        "#publi link de afiliada: posso ganhar comissão, sem custo extra pra você.\n"
        f"{cd.HASHTAGS_FIXAS} {HASHTAGS_DICA}"
    )


# ---------------------------------------------------------------- arte

def montar_lamina_dica(foto: Image.Image, numero_item: int, dica: str, detalhe: str, nome: str) -> Image.Image:
    t = cd._encaixar(foto)
    cd._degrade(t, 0, 200, 90, para_baixo=False)
    cd._degrade(t, 640, H, 245)
    d = ImageDraw.Draw(t)
    d.ellipse((60, 60, 160, 160), fill=ROSA)
    d.text((110, 112), str(numero_item), font=sd._fonte(sd.ALTA, 76), fill=BRANCO, anchor="mm")
    linhas, tam = cd._quebrar_cabe(dica.upper(), sd.ALTA, (120, 100, 86, 74), 960, 2)
    passo = int(tam * 0.87)
    detalhes = cd._quebrar(detalhe, sd.TEXTO, 38, 900)[:3]
    # de baixo para cima: pilula (H-125), detalhe logo acima dela, dica acima do detalhe
    y = H - 165 - len(detalhes) * 50 - 10 - len(linhas) * passo + passo // 2
    for linha in linhas:
        sd._texto(t, (W // 2, y), linha, cd._caber(linha, sd.ALTA, tam, 980), sombra=8)
        y += passo
    y += 10
    for linha in detalhes:
        sd._texto(t, (W // 2, y), linha, sd._fonte(sd.TEXTO, 38), sombra=5)
        y += 50
    # pilula com o achado daquela dica (sem preco)
    rotulo = f"achado: {nome}"
    fonte = cd._caber(rotulo, sd.FORTE, 30, 760, 22)
    largura = int(ImageDraw.Draw(t).textlength(rotulo, font=fonte)) + 60
    d = ImageDraw.Draw(t)
    d.rounded_rectangle((W // 2 - largura // 2, H - 125, W // 2 + largura // 2, H - 70), 28, fill=ROSA)
    d.text((W // 2, H - 97), rotulo, font=fonte, fill=BRANCO, anchor="mm")
    sd._texto(t, (W // 2, H - 35), "@clube.doquero", sd._fonte(sd.TEXTO, 24), sombra=3)
    return t


def montar_final(foto: Image.Image) -> Image.Image:
    """Ultima lamina: pede para salvar e compartilhar (o que faz a pagina crescer)."""
    t = cd._encaixar(foto).filter(ImageFilter.GaussianBlur(28))
    t.paste(Image.new("RGB", (W, H), ESC), mask=Image.new("L", (W, H), 120))
    sd._texto(t, (W // 2, 430), "GOSTOU?", sd._fonte(sd.ALTA, 120), sombra=8)
    sd._texto(t, (W // 2, 560), "SALVA PRA NÃO PERDER", cd._caber("SALVA PRA NÃO PERDER", sd.ALTA, 130, 980), sombra=8)
    sd._texto(t, (W // 2, 680), "e manda pra amiga que precisa", sd._fonte(sd.TEXTO, 46), sombra=5)
    d = ImageDraw.Draw(t)
    d.rounded_rectangle((170, 820, 910, 940), 60, fill=ROSA)
    d.text((W // 2, 880), "comenta QUERO e recebe os links", font=sd._fonte(sd.FORTE, 38), fill=BRANCO, anchor="mm")
    sd._texto(t, (W // 2, 1030), "segue o @clube.doquero", sd._fonte(sd.FORTE, 40), sombra=4)
    sd._texto(t, (W // 2, 1085), "achado novo todo dia", sd._fonte(sd.TEXTO, 32), sombra=3)
    return t


def montar(evitar: set | None = None) -> dict:
    """Escolhe, escreve e desenha o carrossel de dica. Nao sobe nada e nao publica."""
    cd.iniciar_prazo()
    termo, assunto, ofertas = escolher(evitar)
    nomes_originais = [str(p.get("productName") or "") for p, _ in ofertas]
    txt = textos(assunto, nomes_originais)
    if txt is None:
        raise DicaError("o Gemini não conseguiu escrever as dicas agora (sem texto bom, não publico)")
    laminas = [cd.montar_capa(ofertas[0][1], txt["titulo"], "salva pra não perder")]
    produtos = []
    for n, ((p, foto), dica) in enumerate(zip(ofertas, txt["dicas"]), start=1):
        nome = sd.nome_da_arte(dica.get("nome") or p.get("productName") or "", limite=30)
        laminas.append(montar_lamina_dica(foto, n, dica["dica"], dica["detalhe"], nome))
        produtos.append({
            "item_id": str(p.get("itemId")), "titulo": str(p.get("productName") or nome)[:80], "nome": nome,
            "foto": str(p.get("imageUrl") or ""),
            "link": rw.link_afiliado_shopee(p) or str(p.get("offerLink") or ""),
        })
    laminas.append(montar_final(ofertas[-1][1]))
    return {"termo": termo, "assunto": assunto, "titulo": txt["titulo"], "legenda": legenda(txt, assunto),
            "laminas": laminas, "produtos": produtos}


# ---------------------------------------------------------------- story "segue pra ver amanha"

def story_segue(foto: Image.Image, assunto: str) -> Image.Image:
    """Story 1080x1920: previa desfocada do proximo achado + 'segue pra nao perder'."""
    SW, SH = 1080, 1920
    from PIL import ImageOps

    t = ImageOps.fit(foto, (SW, SH), Image.LANCZOS).filter(ImageFilter.GaussianBlur(38))
    t.paste(Image.new("RGB", (SW, SH), ESC), mask=Image.new("L", (SW, SH), 110))
    # "espiadinha": a foto nitida so num circulo pequeno, meio escondida
    janela = ImageOps.fit(foto, (420, 420), Image.LANCZOS).filter(ImageFilter.GaussianBlur(9))
    mascara = Image.new("L", (420, 420), 0)
    ImageDraw.Draw(mascara).ellipse((0, 0, 419, 419), fill=255)
    t.paste(janela, (SW // 2 - 210, 560), mascara)
    ImageDraw.Draw(t).ellipse((SW // 2 - 214, 556, SW // 2 + 214, 984), outline=BRANCO, width=6)
    # titulo fora dos 200 px de cima (o nome do perfil cobre)
    sd._texto(t, (SW // 2, 330), "AMANHÃ TEM", sd._fonte(sd.ALTA, 150), sombra=8)
    linhas, tam = cd._quebrar_cabe(assunto.upper(), sd.ALTA, (120, 100, 86), 960, 2)
    y = 1110
    for linha in linhas:
        sd._texto(t, (SW // 2, y), linha, cd._caber(linha, sd.ALTA, tam, 980), sombra=8)
        y += int(tam * 0.92)
    d = ImageDraw.Draw(t)
    d.rounded_rectangle((150, 1420, 930, 1540), 60, fill=ROSA)
    d.text((SW // 2, 1480), "segue pra não perder", font=sd._fonte(sd.FORTE, 46), fill=BRANCO, anchor="mm")
    sd._texto(t, (SW // 2, 1620), "@clube.doquero", sd._fonte(sd.FORTE, 40), sombra=4)
    return t
