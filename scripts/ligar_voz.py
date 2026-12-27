"""Liga a voz do Ydev Pilot com o que o Mac já tem. Não baixa nada.

Uso: .venv/bin/python scripts/ligar_voz.py              (segura Control+Option+Espaço e fala)
     .venv/bin/python scripts/ligar_voz.py --desligar
"""

import argparse

import tomllib

from ydev_pilot.config import config_path, load_config, save_config
from ydev_pilot.voice import apple


def main() -> None:
    parser = argparse.ArgumentParser(description="Liga a voz do Ydev Pilot.")
    parser.add_argument("--desligar", action="store_true", help="volta a ficar sem voz")
    desligar = parser.parse_args().desligar
    if not desligar:
        if not apple.available():
            raise SystemExit("Isto precisa de um Mac com as ferramentas de linha de comando.")
        print("Preparando o programa de voz...", flush=True)
        if not apple.hears_here("pt-BR"):
            raise SystemExit(
                "Este Mac ainda não entende português sem internet. Não mudei nada.\n"
                "Ligue o Ditado em Ajustes > Teclado, em português, e tente de novo."
            )
    caminho = config_path()
    if caminho.exists():
        tomllib.loads(caminho.read_text(encoding="utf-8"))
        copia = caminho.with_suffix(".antes-da-voz.toml")
        copia.write_bytes(caminho.read_bytes())
        copia.chmod(0o600)
    config = load_config(caminho)
    config["voice_engine"] = "" if desligar else "apple"
    config["listen"]["mode"] = "off" if desligar else "push_to_talk"
    config["reply"]["voice"] = not desligar
    if not desligar:
        config["language"] = "pt-BR"
    save_config(config)
    print("Voz desligada." if desligar else "Voz ligada. Segure Control+Option+Espaço e fale.")


if __name__ == "__main__":
    main()
