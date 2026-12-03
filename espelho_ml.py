"""Busca no site as ofertas do Mercado Livre que o espelho viu em outros grupos.

Usado pela tarefa agendada do Mercado Livre (tarefa_ml/INSTRUCOES.md): ela
abre cada link no Chrome, gera o link de afiliada DA KEITI (meli.la) e poe a
oferta no arquivo de ofertas como reserva. O link de quem postou nunca sai.

    .\\.venv312\\Scripts\\python.exe espelho_ml.py

Grava tarefa_ml\\espelho_ml.json e mostra a lista. So vem oferta vista ha
menos de 4 horas (preco antigo nao vale mais).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

import requests

from fila_ml import FUSO, RADAR_URL, WEB_SENHA, WEB_USUARIO, acordar_site

SAIDA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tarefa_ml", "espelho_ml.json")


def main() -> int:
    sessao = requests.Session()
    sessao.auth = (WEB_USUARIO, WEB_SENHA)
    acordar_site(sessao)
    resposta = sessao.get(f"{RADAR_URL}/espelho/ml.json", timeout=60)
    if resposta.status_code == 401:
        print("Login recusado: confira WEB_USUARIO/WEB_SENHA no credenciais_locais.py.")
        return 1
    dados = resposta.json()
    ofertas = dados.get("ofertas") or []
    with open(SAIDA, "w", encoding="utf-8") as arquivo:
        json.dump(ofertas, arquivo, ensure_ascii=False, indent=2)
    if not dados.get("ok"):
        print("Erro no site:", dados.get("erro"))
        return 1
    print(f"{len(ofertas)} oferta(s) do Mercado Livre vistas em outros grupos:")
    for o in ofertas:
        hora = datetime.fromtimestamp(float(o.get("quando") or 0), FUSO).strftime("%H:%M")
        print(f"- {hora} | {o.get('texto') or '(sem texto)'} | {o.get('link')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
