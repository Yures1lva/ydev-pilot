"""Cria o Ydev Pilot em Aplicativos, para abrir com dois cliques e sem Terminal.

Uso: .venv/bin/python scripts/criar_app.py            (cria ou troca o de Aplicativos)
     .venv/bin/python scripts/criar_app.py PASTA      (cria em outra pasta)

O código do projeto continua onde está: o aplicativo só abre ele. Mudou o código? Não precisa
criar de novo. Mudou a pasta do projeto de lugar? Aí sim. Ao criar de novo, o macOS pode pedir as
permissões outra vez.
"""

import sys
from pathlib import Path

from ydev_pilot.mac_app import AppError, build


def main() -> None:
    pasta = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/Applications")
    try:
        print(f"Pronto: {build(pasta)}")
    except (AppError, OSError) as erro:
        raise SystemExit(f"Não deu para criar o aplicativo: {erro}") from None


if __name__ == "__main__":
    main()
