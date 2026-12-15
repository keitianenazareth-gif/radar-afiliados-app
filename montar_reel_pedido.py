"""
montar_reel_pedido.py
---------------------
Roda no GitHub Actions (workflow "Montar Reel"): le o pedido mais novo em
pedidos/reel-*.json, monta o video com web/reel_lista.py (o Render gratuito nao
aguenta montar video), sobe no Cloudinary e guarda o link no Upstash
("reel:ultimo"), que a pagina /instagram-robo/reel mostra.
"""

import glob
import json
import os
import sys

import whatsapp_dados as dados
from web import galeria, reel_lista


def main() -> int:
    pedidos = sorted(glob.glob("pedidos/reel-*.json"))
    if not pedidos:
        print("Nenhum pedido de Reel.")
        return 0
    with open(pedidos[-1], encoding="utf-8") as f:
        pedido = json.load(f)
    print(f"Montando {pedidos[-1]}: {pedido.get('manchete')}")
    caminho = reel_lista.montar(pedido["artes"], pedido.get("manchete", ""), pedido.get("pilula", ""),
                                pedido.get("pergunta", ""))
    print(f"Video pronto: {os.path.getsize(caminho) // 1024} KB")
    url = galeria._upload_cloudinary(caminho, "video").get("secure_url", "")
    if not url:
        print("Cloudinary nao devolveu o link.")
        return 1
    dados._gravar_json("reel:ultimo", {"url": url, "pedido": os.path.basename(pedidos[-1]),
                                       "manchete": pedido.get("manchete", ""),
                                       "quando": f"{dados.agora_brasil():%d/%m %H:%M}"})
    print(f"Reel no Cloudinary: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
