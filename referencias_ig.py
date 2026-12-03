"""Manda para o site os produtos que bombaram em perfis grandes de achadinhos.

Usado pela tarefa agendada "referencias do Instagram" (Chrome da Keiti): ela
le os perfis, escolhe os posts que foram melhor que o normal e grava
tarefa_ig\\referencias.json assim:

    {"perfis": ["achadinhoschef", "..."],
     "termos": [{"termo": "garrafa termica inox 1l", "perfil": "achadinhoschef",
                 "motivo": "3x mais curtidas que a media do perfil"}]}

Depois roda:
    .\\.venv312\\Scripts\\python.exe referencias_ig.py

A Especialista usa esses termos primeiro ao buscar produtos na Shopee para os
stories e o carrossel (sempre com o link da Keiti). Nada dos outros perfis
(foto, texto, link) e' copiado.
"""

from __future__ import annotations

import json
import os
import sys

import requests

from fila_ml import RADAR_URL, WEB_SENHA, WEB_USUARIO, acordar_site

ARQUIVO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tarefa_ig", "referencias.json")


def main() -> int:
    caminho = sys.argv[1] if len(sys.argv) > 1 else ARQUIVO
    with open(caminho, encoding="utf-8-sig") as arquivo:
        corpo = json.load(arquivo)
    sessao = requests.Session()
    sessao.auth = (WEB_USUARIO, WEB_SENHA)
    acordar_site(sessao)
    resposta = sessao.post(f"{RADAR_URL}/especialista/referencias", json=corpo, timeout=60)
    if resposta.status_code == 401:
        print("Login recusado: confira WEB_USUARIO/WEB_SENHA no credenciais_locais.py.")
        return 1
    print(resposta.status_code, resposta.text[:300])
    return 0 if resposta.ok else 1


if __name__ == "__main__":
    sys.exit(main())
