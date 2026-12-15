"""
videomaker_shopee.py
--------------------
Funcionario "Videomaker da Shopee" do Escritorio. Roda no GitHub Actions
(workflow "Videomaker da Shopee"), porque o Render gratuito nao aguenta video.

Faz a leva do dia (5 videos), intercalando:
  1. fotos + texto (sem narracao)
  2. fotos + texto + narracao (edge-tts, gratis)
  3. fotos + texto
  4. fotos + texto + narracao
  5. Maya segurando o produto (foto Kairogen, ~2 creditos) + narracao

Regras do Shopee Video: 9:16, ate 30 s, sem @ / redes sociais / QUERO /
outras lojas, sem musica (a Keiti escolhe a musica no app), em portugues.

Cada video vai para o Cloudinary e entra na lista "videomaker:videos" do
Upstash, que a pagina /escritorio/videomaker mostra (Baixar, nome exato do
produto para marcar e legenda pronta). A Keiti publica pelo app da Shopee:
nao existe API de postagem no Shopee Video.
"""

from __future__ import annotations

import os
import re
import sys
import time

import whatsapp_dados as dados
from campanhas_ia import gerar_roteiro_video
from robo_automatico import _buscar_itens_shopee
from web import galeria
from web.kairogen_media import PERSONAGENS
from web.video_campanha import montar_video

CHAVE_VIDEOS = "videomaker:videos"
CHAVE_USADOS = "videomaker:usados"
MAX_VIDEOS_GUARDADOS = 60
TIPOS_DA_LEVA = ["texto", "narracao", "texto", "narracao", "maya"]
NOMES_DOS_TIPOS = {
    "texto": "Fotos + texto",
    "narracao": "Fotos + texto + narração",
    "maya": "Maya segurando o produto",
}

REGRAS_SHOPEE = (
    "- Este video vai para o Shopee Video. NAO escreva @, nome de perfil, Instagram, "
    "TikTok, WhatsApp, grupo, 'link na bio', 'comenta', 'QUERO', 'segue', nem o nome de "
    "outras lojas (Mercado Livre, Amazon, Shein, Temu).\n"
    "- O CTA final deve mandar comprar ali mesmo, por exemplo: 'Toca no produto aqui "
    "embaixo', 'Ta no carrinho aqui do video', 'Aproveita enquanto ta com desconto'.\n"
    "- Nao fale preco nem desconto (podem mudar).\n"
    "- Video curto: 'cenas' com soma entre 10 e 15 segundos; 'narracao' com 25 a 40 palavras."
)
PROIBIDO = re.compile(
    r"@|instagram|tiktok|whats|grupo|link na bio|comenta|\bquero\b|\bsegu[ei]\b|"
    r"mercado livre|amazon|shein|temu", re.IGNORECASE)


def _texto_do_roteiro(roteiro: dict) -> str:
    partes = [roteiro.get("titulo", ""), roteiro.get("narracao", "")]
    partes += [c.get("texto_tela", "") for c in roteiro.get("cenas") or []]
    return " ".join(partes)


def _roteiro_limpo(produto: dict) -> dict:
    for _ in range(3):
        roteiro = gerar_roteiro_video(plataforma="Shopee", produto=produto["nome"],
                                      vendas=str(produto["vendas"]), regras_extra=REGRAS_SHOPEE)
        if not PROIBIDO.search(_texto_do_roteiro(roteiro)):
            return roteiro
        print(f"  roteiro com palavra proibida no Shopee Video, pedindo outro: {PROIBIDO.search(_texto_do_roteiro(roteiro)).group(0)}")
    raise RuntimeError("o Gemini insistiu em palavra proibida no Shopee Video")


def _legenda(produto: dict, roteiro: dict) -> str:
    beneficio = (roteiro.get("beneficio") or "").strip()
    texto = f"{roteiro.get('titulo', '').strip()} {beneficio}".strip()
    texto = PROIBIDO.sub("", texto)
    return f"{texto[:120]} #achadinhosshopee #shopee #achadinhos".strip()


def _escolher_produtos(quantidade: int, usados: dict) -> list:
    escolhidos, tipos = [], set()
    for item in _buscar_itens_shopee():
        if not item["link"] or not item["imagem"] or item["link"] in usados:
            continue
        if dados.produto_profissional(item["nome"]):
            continue
        tipo = dados.tipo_do_produto(item["nome"])
        if tipo and tipo in tipos:
            continue
        tipos.add(tipo)
        escolhidos.append(item)
        if len(escolhidos) == quantidade:
            break
    return escolhidos


def rodar() -> int:
    usados = dados._ler_json(CHAVE_USADOS, {}) or {}
    limite = time.time() - 30 * 86400
    usados = {k: v for k, v in usados.items() if v > limite}
    produtos = _escolher_produtos(len(TIPOS_DA_LEVA), usados)
    print(f"Produtos escolhidos: {len(produtos)}")
    if not produtos:
        print("A Shopee nao devolveu produtos novos agora.")
        return 1

    lista = dados._ler_json(CHAVE_VIDEOS, []) or []
    hoje = f"{dados.agora_brasil():%d/%m}"
    feitos = 0
    for tipo, produto in zip(TIPOS_DA_LEVA, produtos):
        print(f"[{tipo}] {produto['nome']}")
        try:
            roteiro = _roteiro_limpo(produto)
            caminho, motor = montar_video(
                produto, roteiro, sem_marca=True,
                sem_narracao=(tipo == "texto"),
                modo_ia="personagem" if tipo == "maya" else None,
                personagem_url=PERSONAGENS["maya"] if tipo == "maya" else None,
            )
            url = galeria._upload_cloudinary(caminho, "video").get("secure_url", "")
            if not url:
                raise RuntimeError("o Cloudinary nao devolveu o link")
        except Exception as erro:  # noqa: BLE001 - um video que falha nao derruba a leva
            print(f"  FALHOU: {erro}")
            continue
        lista.append({
            "id": f"{int(time.time())}-{feitos}", "dia": hoje, "tipo": tipo,
            "tipo_nome": NOMES_DOS_TIPOS[tipo], "produto": produto["nome"],
            "link": produto["link"], "url": url, "legenda": _legenda(produto, roteiro),
            "roteiro": roteiro.get("titulo", ""), "motor": motor, "status": "novo",
        })
        usados[produto["link"]] = time.time()
        feitos += 1
        print(f"  pronto: {url}")
        dados._gravar_json(CHAVE_VIDEOS, lista[-MAX_VIDEOS_GUARDADOS:])
        dados._gravar_json(CHAVE_USADOS, usados)

    print(f"Leva do dia: {feitos} de {len(produtos)} videos prontos.")
    try:
        import escritorio_dados

        escritorio_dados.registrar_decisao(
            "videomaker", f"Fiz {feitos} vídeos para o Shopee Video",
            "Estão no Escritório, em Videomaker da Shopee, com o nome do produto e a legenda.", None)
    except Exception as erro:  # noqa: BLE001
        print(f"Aviso: nao anotei no Diario ({erro}).")
    return 0 if feitos else 1


if __name__ == "__main__":
    os.environ.setdefault("TTS_SO_EDGE", "1")
    sys.exit(rodar())
