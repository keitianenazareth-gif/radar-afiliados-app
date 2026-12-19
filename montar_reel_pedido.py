"""
montar_reel_pedido.py
---------------------
Roda no GitHub Actions (workflow "Montar Reel"): le o pedido mais novo em
pedidos/reel-*.json, monta o video com web/reel_lista.py (o Render gratuito nao
aguenta montar video), sobe no Cloudinary e guarda o link no Upstash
("reel:ultimo"), que a pagina /instagram-robo/reel mostra.

O pedido pode trazer:
  - "artes": links de artes prontas (ex.: as dos stories do dia); ou
  - "buscas": [{"termo": "tapete diatomita", "nome": "tapete que seca na hora"}, ...]
    ("termo" tambem pode ser uma lista: tenta um por um ate achar produto bom)
    Para cada busca, pega na API de afiliados da Shopee o produto mais vendido
    com nota boa, faz a arte no estilo dos stories (preco de HOJE, nota, vendidos,
    "preco visto em DD/MM") e usa no video. Os produtos escolhidos (nome, preco,
    link de afiliada) aparecem no log e ficam em "reel:ultimo".
"""

import glob
import json
import os
import sys
import tempfile

import whatsapp_dados as dados
from web import galeria, reel_lista

NOTA_MINIMA_REEL = 4.6
VENDAS_MINIMAS_REEL = 100


def _escolher_produto(termo: str, evitar: set) -> dict | None:
    import robo_whatsapp as rw
    from shopee import numero

    candidatos = []
    for ordem in (2, 1):  # 2 = mais vendidos, 1 = relevancia
        try:
            candidatos += rw._buscar_lista(ordem, termo, 1)
        except RuntimeError as erro:
            print(f"  Busca '{termo}' (ordem {ordem}) falhou: {erro}")
    bons = [p for p in candidatos
            if str(p.get("itemId")) not in evitar and p.get("imageUrl")
            and (p.get("offerLink") or p.get("productLink"))
            and numero(p.get("ratingStar")) >= NOTA_MINIMA_REEL
            and numero(p.get("sales")) >= VENDAS_MINIMAS_REEL]
    bons.sort(key=lambda p: numero(p.get("sales")), reverse=True)
    return bons[0] if bons else None


def _artes_das_buscas(buscas: list) -> tuple[list, list]:
    from shopee import numero
    from web import stories_dia as sd

    hoje = f"{dados.agora_brasil():%d/%m}"
    pasta = tempfile.mkdtemp(prefix="artes_reel_")
    urls, produtos, usados = [], [], set()
    for n, busca in enumerate(buscas, start=1):
        termos, nome = busca.get("termo", ""), busca.get("nome", "")
        termos = termos if isinstance(termos, list) else [termos]
        p, termo = None, termos[0]
        for termo in termos:  # tenta os termos em ordem ate achar um produto bom
            p = _escolher_produto(termo, usados)
            if p:
                break
        if not p:
            print(f"  {n}. '{termo}': nenhum produto com nota >= {NOTA_MINIMA_REEL} e "
                  f"{VENDAS_MINIMAS_REEL}+ vendas. Pulando.")
            continue
        usados.add(str(p.get("itemId")))
        foto = sd._baixar_foto(p["imageUrl"])
        arte = sd.montar_arte(foto, nome or sd.nome_da_arte(p.get("productName", "")),
                              numero(p.get("priceMin")), numero(p.get("priceDiscountRate")),
                              numero(p.get("ratingStar")), numero(p.get("sales")), hoje,
                              chamada="comenta QUERO")
        foto.close()
        caminho = os.path.join(pasta, f"arte{n}.jpg")
        arte.save(caminho, quality=90)
        arte.close()
        url = galeria._upload_cloudinary(caminho, "imagem").get("secure_url", "")
        if not url:
            print(f"  {n}. Cloudinary nao devolveu o link da arte. Pulando.")
            continue
        urls.append(url)
        item = {"busca": termo, "nome": p.get("productName", ""), "preco": numero(p.get("priceMin")),
                "desconto": numero(p.get("priceDiscountRate")), "nota": numero(p.get("ratingStar")),
                "vendas": numero(p.get("sales")), "link": p.get("offerLink") or p.get("productLink"),
                "arte": url, "conferido": hoje}
        produtos.append(item)
        print(f"  {n}. {item['nome']} | R$ {item['preco']:.2f} | -{int(item['desconto'])}% | "
              f"nota {item['nota']} | {int(item['vendas'])} vendidos | {item['link']} | arte {url}")
    return urls, produtos


def main() -> int:
    pedidos = sorted(glob.glob("pedidos/reel-*.json"))
    if not pedidos:
        print("Nenhum pedido de Reel.")
        return 0
    with open(pedidos[-1], encoding="utf-8") as f:
        pedido = json.load(f)
    print(f"Montando {pedidos[-1]}: {pedido.get('manchete')}")
    artes, produtos = list(pedido.get("artes") or []), []
    if not artes and pedido.get("buscas"):
        artes, produtos = _artes_das_buscas(pedido["buscas"])
    caminho = reel_lista.montar(artes, pedido.get("manchete", ""), pedido.get("pilula", ""),
                                pedido.get("pergunta", ""))
    print(f"Video pronto: {os.path.getsize(caminho) // 1024} KB")
    url = galeria._upload_cloudinary(caminho, "video").get("secure_url", "")
    if not url:
        print("Cloudinary nao devolveu o link.")
        return 1
    dados._gravar_json("reel:ultimo", {"url": url, "pedido": os.path.basename(pedidos[-1]),
                                       "manchete": pedido.get("manchete", ""),
                                       "produtos": produtos,
                                       "quando": f"{dados.agora_brasil():%d/%m %H:%M}"})
    print(f"Reel no Cloudinary: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
