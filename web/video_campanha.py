"""Gera um video vertical curto (15-30s) de divulgacao a partir de:

  - a foto do produto (Shopee API / link manual)
  - o roteiro estruturado do Gemini (campanhas_ia.gerar_roteiro_video)
  - narracao em audio (web.tts.sintetizar)

Uso:
    from web.video_campanha import montar_video
    caminho_mp4, motor_tts = montar_video(produto, roteiro)

'produto' e' o mesmo dicionario que o front manda para /api/campanha
(nome, preco/preco_texto, plataforma, imagem/imageUrl, link).
'roteiro' e' o dict devolvido por gerar_roteiro_video.

'modo_ia' (opcional) liga a geracao por IA (Kairogen, web/kairogen_media.py):
    None      -> padrao: fundo borrado/gradiente, como sempre foi.
    "fundo"   -> a IA gera um CENARIO de fundo; a foto REAL do produto
                 continua sendo colada por cima, sem alteracao (barato).
    "video"   -> a IA anima a FOTO REAL do produto (video de verdade,
                 mais caro - ver DURACAO_VIDEO_MAX/TETO_CREDITOS_VIDEO
                 em kairogen_media.py).
"""

import io
import os
import re
import uuid

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from moviepy import (
    AudioFileClip,
    CompositeVideoClip,
    ImageClip,
    VideoFileClip,
    concatenate_videoclips,
)
from moviepy import vfx

from web.tts import sintetizar

# 1080x1920 (9:16), padrao de Reels / Shopee Video / TikTok.
# Em servidor com pouca RAM (ex.: Render free), definir VIDEO_LARGURA=720
# e VIDEO_ALTURA=1280 para gastar menos memoria no encode.
LARGURA = int(os.environ.get("VIDEO_LARGURA", "1080"))
ALTURA = int(os.environ.get("VIDEO_ALTURA", "1920"))
FPS = 24
FADE = 0.25                  # fade curto entre cenas (transicao simples)
DUR_MIN, DUR_MAX = 15.0, 30.0
PRESET = os.environ.get("VIDEO_PRESET", "ultrafast")  # libx264
# Zoom lento por cena (Ken Burns): deixa o video parecer video de verdade
# em vez de foto parada. Encarece o render (resize a cada frame), entao
# fica DESLIGADO por padrao no Render free (pouca RAM/CPU) e ligado so
# onde tem folga de recurso (ex.: GitHub Actions, via VIDEO_KEN_BURNS=1).
KEN_BURNS = os.environ.get("VIDEO_KEN_BURNS", "0") == "1"
# Selo de preco em cima do video: desligado por padrao (pedido explicito -
# Keiti nao quer o preco aparecendo). Defina VIDEO_MOSTRAR_PRECO=1 se
# mudar de ideia.
MOSTRAR_PRECO = os.environ.get("VIDEO_MOSTRAR_PRECO", "0") == "1"

PASTA_SAIDA = os.path.join(os.path.dirname(__file__), "static", "videos")

_CABECALHOS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


# ---------------------------------------------------------------------------
# Fontes
# ---------------------------------------------------------------------------

_PASTA_FONTES = os.path.join(os.path.dirname(__file__), "static", "fonts")


# ---------------------------------------------------------------------------
# Marca d'agua (@clube.doquero) no canto do video
# ---------------------------------------------------------------------------

def _com_marca(video):
    """Poe a marca d'agua por cima do video inteiro. Se falhar, devolve o
    video sem marca (a marca nunca pode impedir o video de sair)."""
    try:
        import marca_dagua
        if not marca_dagua.ligada():
            return video
        larg, alt = video.size
        marca = ImageClip(np.array(marca_dagua.camada(larg, alt, posicao="superior_esquerdo"))).with_duration(video.duration)
        return CompositeVideoClip([video, marca], size=(larg, alt)).with_audio(video.audio)
    except Exception as erro:  # noqa: BLE001
        print(f"Aviso: marca d'agua no video falhou ({erro}); seguindo sem marca.")
        return video


def _fonte(tamanho, negrito=True):
    # A fonte embutida (Roboto, licenca Apache 2.0) vai primeiro: garante
    # o mesmo visual em qualquer lugar (PC, Render, GitHub Actions). As
    # fontes do Windows soh entram como opcao extra caso a embutida suma.
    if negrito:
        candidatos = [
            os.path.join(_PASTA_FONTES, "Roboto-Bold.ttf"),
            "arialbd.ttf", "seguisb.ttf", "segoeuib.ttf",
        ]
    else:
        candidatos = [
            os.path.join(_PASTA_FONTES, "Roboto-Regular.ttf"),
            "arial.ttf", "segoeui.ttf",
        ]
    for nome in candidatos:
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Imagem do produto
# ---------------------------------------------------------------------------

def _baixar_imagem(produto):
    url = (
        produto.get("imagem")
        or produto.get("imageUrl")
        or produto.get("image")
        or ""
    ).strip()
    if not url:
        return None
    try:
        resp = requests.get(url, headers=_CABECALHOS, timeout=15)
        if resp.status_code != 200:
            return None
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    except (requests.RequestException, OSError):
        return None


def _cobrir(img, larg, alt):
    """Redimensiona cobrindo larg x alt (crop central), estilo CSS cover."""
    escala = max(larg / img.width, alt / img.height)
    nova = img.resize(
        (max(1, round(img.width * escala)), max(1, round(img.height * escala))),
        Image.LANCZOS,
    )
    esq = (nova.width - larg) // 2
    topo = (nova.height - alt) // 2
    return nova.crop((esq, topo, esq + larg, topo + alt))


def _cobrir_video(clip, larg, alt):
    """Igual a _cobrir, mas para um clipe de video (moviepy): redimensiona
    cobrindo larg x alt e corta o excesso no centro."""
    escala = max(larg / clip.w, alt / clip.h)
    maior = clip.resized(escala)
    return maior.cropped(
        x_center=maior.w / 2, y_center=maior.h / 2, width=larg, height=alt
    )


def _fundo(img_produto, fundo_extra=None):
    """Fundo da tela: uma imagem gerada por IA (fundo_extra, modo "fundo"),
    a foto do produto borrada e escurecida, ou um gradiente."""
    if fundo_extra is not None:
        return _cobrir(fundo_extra, LARGURA, ALTURA)

    if img_produto is not None:
        fundo = _cobrir(img_produto, LARGURA, ALTURA).filter(
            ImageFilter.GaussianBlur(40)
        )
        escuro = Image.new("RGB", (LARGURA, ALTURA), (0, 0, 0))
        return Image.blend(fundo, escuro, 0.55)

    base = Image.new("RGB", (LARGURA, ALTURA), (24, 24, 40))
    top = np.linspace(30, 12, ALTURA).astype("uint8")
    arr = np.stack(
        [np.tile(c[:, None], (1, LARGURA)) for c in (top, top // 2, top + 20)],
        axis=-1,
    )
    return Image.fromarray(arr, "RGB")


# ---------------------------------------------------------------------------
# Texto
# ---------------------------------------------------------------------------

def _quebrar(draw, texto, fonte, larg_max):
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = (atual + " " + palavra).strip()
        if draw.textlength(teste, font=fonte) <= larg_max or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def _bloco_texto(draw, texto, fonte, larg_max, y, cor=(255, 255, 255), centro=True):
    linhas = _quebrar(draw, texto, fonte, larg_max)
    altura_linha = int(fonte.size * 1.25)
    for linha in linhas:
        larg = draw.textlength(linha, font=fonte)
        x = (LARGURA - larg) / 2 if centro else (LARGURA - larg_max) / 2
        # sombra para leitura sobre qualquer fundo
        draw.text((x + 3, y + 3), linha, font=fonte, fill=(0, 0, 0))
        draw.text((x, y), linha, font=fonte, fill=cor)
        y += altura_linha
    return y


def _texto_preco(produto):
    preco = produto.get("preco")
    if isinstance(preco, (int, float)) and preco > 0:
        return f"R$ {preco:.2f}".replace(".", ",")
    bruto = str(produto.get("preco_texto") or produto.get("priceMin") or "").strip()
    if not bruto:
        return ""
    if bruto.replace(".", "").replace(",", "").isdigit():
        try:
            return f"R$ {float(bruto.replace(',', '.')):.2f}".replace(".", ",")
        except ValueError:
            pass
    return bruto if bruto.upper().startswith("R$") else f"R$ {bruto}"


def _badge_preco(draw, texto, y):
    if not texto:
        return
    fonte = _fonte(64)
    larg = draw.textlength(texto, font=fonte)
    pad_x, pad_y = 40, 22
    x0 = (LARGURA - larg) / 2 - pad_x
    x1 = (LARGURA + larg) / 2 + pad_x
    draw.rounded_rectangle(
        [x0, y, x1, y + fonte.size + 2 * pad_y], radius=28, fill=(255, 78, 0)
    )
    draw.text(
        ((LARGURA - larg) / 2, y + pad_y - 4), texto, font=fonte, fill=(255, 255, 255)
    )


# ---------------------------------------------------------------------------
# Composicao de uma cena (frame estatico, PNG -> array)
# ---------------------------------------------------------------------------

def _frame_cena(fundo, img_produto, titulo, texto_cena, preco, mostrar_titulo):
    quadro = fundo.copy()

    # foto do produto em destaque, contida numa area central
    if img_produto is not None:
        area_l, area_a = int(LARGURA * 0.82), int(ALTURA * 0.46)
        prod = img_produto.copy()
        prod.thumbnail((area_l, area_a), Image.LANCZOS)
        px = (LARGURA - prod.width) // 2
        py = int(ALTURA * 0.20)
        moldura = Image.new("RGB", (prod.width + 24, prod.height + 24), (255, 255, 255))
        quadro.paste(moldura, (px - 12, py - 12))
        quadro.paste(prod, (px, py))

    draw = ImageDraw.Draw(quadro)
    larg_max = int(LARGURA * 0.86)

    if mostrar_titulo and titulo:
        _bloco_texto(draw, titulo.upper(), _fonte(76), larg_max, int(ALTURA * 0.055))

    _badge_preco(draw, preco, int(ALTURA * 0.70))

    if texto_cena:
        _bloco_texto(
            draw, texto_cena, _fonte(66), larg_max, int(ALTURA * 0.80),
            cor=(255, 255, 255),
        )

    return np.array(quadro)


# ---------------------------------------------------------------------------
# Ken Burns (zoom lento)
# ---------------------------------------------------------------------------

def _ken_burns(clip, dur, aproximar=True):
    z0, z1 = (1.0, 1.08) if aproximar else (1.08, 1.0)

    def escala(t):
        return z0 + (z1 - z0) * (t / dur if dur else 0)

    ampliado = clip.resized(escala).with_position(("center", "center"))
    return CompositeVideoClip([ampliado], size=(LARGURA, ALTURA)).with_duration(dur)


# ---------------------------------------------------------------------------
# Montagem
# ---------------------------------------------------------------------------

def _slug(texto, limite=40):
    base = re.sub(r"[^a-z0-9]+", "-", (texto or "video").lower()).strip("-")
    return (base[:limite] or "video")


def _duracoes(cenas, dur_audio):
    """Distribui a duracao total (casada com o audio) entre as cenas,
    proporcional aos 'segundos' sugeridos pelo Gemini."""
    alvo = min(DUR_MAX, max(DUR_MIN, dur_audio + 1.0))
    pesos = [max(0.1, float(c.get("segundos", 4))) for c in cenas]
    soma = sum(pesos)
    return [alvo * p / soma for p in pesos]


def _prompt_fundo_ia(produto, roteiro):
    """Prompt do 'Jeito A': so o cenario, sem produto nem texto - quem
    cola o produto de verdade por cima e' o _fundo()/_frame_cena().

    Em ingles e bem explicito ("NO objects...") porque testamos e, sem
    isso, o modelo tende a "inventar" um produto na cena (ex.: um outro
    produto qualquer aparecendo do nada) em vez de so um fundo vazio."""
    return (
        "Empty minimalist studio backdrop for product photography. Smooth "
        "seamless surface fading into a soft gradient wall, professional "
        "studio lighting, soft shadows, shallow depth of field, subtle "
        "bokeh, negative space in the center. Mood and color palette only "
        f"(no objects) inspired by: {produto.get('nome', '')} - "
        f"{roteiro.get('beneficio', '')}. Absolutely NO objects, NO "
        "products, NO people, NO text, NO logos, NO bottles, NO "
        "electronics, NO furniture in the frame - just empty background "
        "texture and light."
    ).strip()


def _prompt_personagem_ia(produto, roteiro):
    """Prompt do 'Jeito C': a personagem fixa segurando/usando o
    produto real. As duas fotos (personagem + produto) vao como
    referencia - aqui so descrevemos a cena/pose."""
    return (
        "A smiling young woman influencer presenting and holding the "
        "real product from the second reference photo, looking at the "
        "camera, natural candid lifestyle photo, bright soft lighting, "
        "vertical 9:16 composition, realistic photography style, "
        "product clearly visible in her hands. "
        f"Product: {produto.get('nome', '')}. "
        f"Mood: {roteiro.get('beneficio', '')}. "
        "Keep her face and identity exactly as in the first reference "
        "photo. Keep the product exactly as in the second reference "
        "photo - same shape, same color, same branding, do not invent "
        "a different product."
    ).strip()


def montar_prompt_video_ia(roteiro):
    """Prompt do 'Jeito B': anima a foto real do produto (first_frame).

    Publica (sem "_") porque a rota /api/campanha/video/prompt devolve
    esse texto pra Keiti revisar/editar antes de confirmar a geracao
    (que ai sim gasta credito)."""
    cenas_texto = " ".join(
        c.get("texto_tela", "") for c in (roteiro.get("cenas") or [])
    ).strip()
    return (
        "Video de demonstracao de produto para redes sociais, estilo "
        "profissional de e-commerce, camera se movendo suavemente, "
        f"iluminacao realista, foco nitido no produto. {roteiro.get('titulo', '')}. "
        f"{roteiro.get('beneficio', '')} {cenas_texto}"
    ).strip()


def _montar_video_ia(produto, roteiro, nome_id, prompt_video=None):
    """'Jeito B': baixa o video que o Kairogen gerou animando a FOTO REAL
    do produto, corta/redimensiona pro formato vertical, sobrepoe o selo
    de preco e troca o audio pela narracao (web.tts).

    'prompt_video': se vier preenchido (a Keiti editou na tela antes de
    confirmar), usa ele; senao monta o padrao a partir do roteiro."""
    from web import kairogen_media

    url_produto = (
        produto.get("imagem") or produto.get("imageUrl") or produto.get("image") or ""
    ).strip()

    caminho_mp4 = os.path.join(PASTA_SAIDA, f"{nome_id}.mp4")
    caminho_audio_base = os.path.join(PASTA_SAIDA, f"_narr-{nome_id}")

    prompt = (prompt_video or "").strip() or montar_prompt_video_ia(roteiro)
    caminho_ia = kairogen_media.video_ia(url_produto, prompt)
    caminho_audio, motor_tts = sintetizar(roteiro["narracao"], caminho_audio_base + ".wav")
    narracao = AudioFileClip(caminho_audio)

    bruto = VideoFileClip(caminho_ia)
    video = _cobrir_video(bruto, LARGURA, ALTURA)

    # Sem selo de preco nem texto por cima neste modo (pedido explicito -
    # o selo estava saindo grande demais e cortando na tela). O video fica
    # so com a animacao do produto + narracao; preco/legenda vao na legenda
    # do post, nao "queimados" no video.

    # narracao nao pode passar do tamanho do video da IA (senao corta
    # feio no meio da fala); se sobrar video, so fica silencio no fim.
    if narracao.duration > video.duration - 0.3:
        narracao = narracao.subclipped(0, max(0.1, video.duration - 0.3))
    video = video.with_audio(narracao.with_start(0.3))

    video = _com_marca(video)
    video.write_videofile(
        caminho_mp4,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        preset=PRESET,
        threads=os.cpu_count() or 2,
        logger=None,
    )

    bruto.close()
    video.close()
    narracao.close()
    for caminho in (caminho_audio, caminho_ia):
        try:
            os.remove(caminho)
        except OSError:
            pass

    return caminho_mp4, f"{motor_tts} + Kairogen ({kairogen_media.MODELO_VIDEO})"


def _montar_video_personagem_animada(produto, roteiro, nome_id, personagem_url):
    """'Jeito C + D': gera a cena (personagem + produto real) e depois
    anima ela com movimento de verdade, em vez de so compor a foto
    parada com zoom. BEM mais caro (~2 + ~54 creditos) - so entra aqui
    quando quem chamou pediu 'animar' explicitamente."""
    from web import kairogen_media

    caminho_mp4 = os.path.join(PASTA_SAIDA, f"{nome_id}.mp4")
    caminho_audio_base = os.path.join(PASTA_SAIDA, f"_narr-{nome_id}")

    _caminho_cena, url_cena = kairogen_media.personagem_com_produto(
        personagem_url, produto.get("imagem", ""), _prompt_personagem_ia(produto, roteiro)
    )
    caminho_ia = kairogen_media.animar_personagem(url_cena)

    caminho_audio, motor_tts = sintetizar(roteiro["narracao"], caminho_audio_base + ".wav")
    narracao = AudioFileClip(caminho_audio)

    bruto = VideoFileClip(caminho_ia)
    video = _cobrir_video(bruto, LARGURA, ALTURA)

    # Narracao nao pode passar do tamanho do video animado (senao corta
    # feio no meio da fala) - mesmo criterio do modo "Vídeo por IA".
    if narracao.duration > video.duration - 0.3:
        narracao = narracao.subclipped(0, max(0.1, video.duration - 0.3))
    video = video.with_audio(narracao.with_start(0.3))

    video = _com_marca(video)
    video.write_videofile(
        caminho_mp4,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        preset=PRESET,
        threads=os.cpu_count() or 2,
        logger=None,
    )

    bruto.close()
    video.close()
    narracao.close()
    for caminho in (caminho_audio, caminho_ia, _caminho_cena):
        try:
            os.remove(caminho)
        except OSError:
            pass

    return caminho_mp4, f"{motor_tts} + Kairogen ({kairogen_media.MODELO_ANIMAR_PERSONAGEM})"


def montar_video(
    produto, roteiro, modo_ia=None, prompt_video=None, personagem_url=None,
    animar_personagem=False, sem_narracao=False, sem_marca=False, dur_sem_narracao=12.0,
):
    """sem_narracao: so fotos + texto, com a duracao dur_sem_narracao (Shopee Video:
    a musica a Keiti escolhe no app). sem_marca: sem @clube.doquero (a Shopee nao aceita @)."""
    os.makedirs(PASTA_SAIDA, exist_ok=True)

    cenas = roteiro.get("cenas") or []
    if not cenas:
        raise RuntimeError("Roteiro sem cenas.")

    nome_id = f"{_slug(produto.get('nome'))}-{uuid.uuid4().hex[:8]}"

    if modo_ia == "video":
        return _montar_video_ia(produto, roteiro, nome_id, prompt_video=prompt_video)

    if modo_ia == "personagem" and animar_personagem:
        if not personagem_url:
            raise RuntimeError("modo_ia='personagem' precisa de personagem_url.")
        return _montar_video_personagem_animada(produto, roteiro, nome_id, personagem_url)

    caminho_audio_base = os.path.join(PASTA_SAIDA, f"_narr-{nome_id}")
    caminho_mp4 = os.path.join(PASTA_SAIDA, f"{nome_id}.mp4")

    # 1) narracao
    if sem_narracao:
        caminho_audio, motor_tts, narracao = "", "sem narracao", None
    else:
        caminho_audio, motor_tts = sintetizar(roteiro["narracao"], caminho_audio_base + ".wav")
        narracao = AudioFileClip(caminho_audio)

    # 2) imagem + fundo
    img_produto = _baixar_imagem(produto)
    fundo_extra = None
    if modo_ia == "personagem":
        # "Jeito C": a foto do produto so serve de REFERENCIA pro
        # Kairogen (pra nao inventar um produto errado) - quem aparece
        # no quadro e' a cena gerada (personagem + produto), sem o
        # recorte branco do produto por cima.
        if not personagem_url:
            raise RuntimeError("modo_ia='personagem' precisa de personagem_url.")
        from web import kairogen_media

        caminho_cena, _url_cena = kairogen_media.personagem_com_produto(
            personagem_url, produto.get("imagem", ""), _prompt_personagem_ia(produto, roteiro)
        )
        fundo_extra = Image.open(caminho_cena).convert("RGB")
        img_produto = None
    elif modo_ia == "fundo":
        from web import kairogen_media

        caminho_fundo = kairogen_media.fundo_ia(_prompt_fundo_ia(produto, roteiro))
        fundo_extra = Image.open(caminho_fundo).convert("RGB")
    fundo = _fundo(img_produto, fundo_extra)
    preco = _texto_preco(produto) if MOSTRAR_PRECO else ""

    # 3) cenas -> clipes
    if narracao is None:
        pesos = [max(0.1, float(c.get("segundos", 4))) for c in cenas]
        duracoes = [dur_sem_narracao * p / sum(pesos) for p in pesos]
    else:
        duracoes = _duracoes(cenas, narracao.duration)
    clipes = []
    for i, (cena, dur) in enumerate(zip(cenas, duracoes)):
        frame = _frame_cena(
            fundo, img_produto, roteiro.get("titulo", ""),
            cena.get("texto_tela", ""), preco, mostrar_titulo=(i == 0),
        )
        clipe = ImageClip(frame).with_duration(dur)
        if KEN_BURNS:
            clipe = _ken_burns(clipe, dur, aproximar=(i % 2 == 0))
        # fade rapido no inicio/fim de cada cena. 'chain' (em vez de
        # 'compose') e' ~6x mais rapido de renderizar.
        clipe = clipe.with_effects([vfx.FadeIn(FADE), vfx.FadeOut(FADE)])
        clipes.append(clipe)

    video = concatenate_videoclips(clipes, method="chain")

    # 4) audio: narracao comeca em ~0.3s; video nao passa de DUR_MAX
    video = video.with_duration(min(video.duration, DUR_MAX))
    if narracao is not None:
        narracao = narracao.with_start(0.3)
        video = video.with_audio(narracao)

    # 5) exporta
    if not sem_marca:
        video = _com_marca(video)
    video.write_videofile(
        caminho_mp4,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        preset=PRESET,
        threads=os.cpu_count() or 2,
        logger=None,
    )

    for c in clipes:
        c.close()
    video.close()
    if narracao is not None:
        narracao.close()
        try:
            os.remove(caminho_audio)
        except OSError:
            pass

    return caminho_mp4, motor_tts
