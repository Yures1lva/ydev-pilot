"""Ensaio com uma janela real: o Gemini diz o que faria, e nada é clicado nem digitado.

Fotografa só a janela do programa escolhido, sem o resto da tela. Mostra a foto antes e só envia
para o Google depois de um "s". Não existe mouse nem teclado neste programa.

Uso: .venv/bin/python scripts/ensaio_tela_real.py [--app Calculadora] [--pedido "Some 7 mais 8"]
"""

import argparse
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from teste_gemini import MODELOS, PASTA, chamada, destino, rodar, tentar

from ydev_pilot.grounding.grounder import VLMLocator, adapter_for
from ydev_pilot.interfaces import Point, Shot
from ydev_pilot.perception.windows import Window, make_windows
from ydev_pilot.providers import vision_message

NOMES = {"calculadora": {"calculadora", "calculator"}}
MAIS_PASSOS = 8
PLANO = {
    "type": "function",
    "function": {
        "name": "plan",
        "description": "Say which elements to click, in order. One entry per click.",
        "parameters": {
            "type": "object",
            "properties": {"clicks": {"type": "array", "items": {"type": "string"}}},
            "required": ["clicks"],
        },
    },
}


def achar(janelas: list[Window], app: str) -> Window | None:
    nomes = NOMES.get(app.casefold(), {app.casefold()})
    return next((j for j in janelas if j.app.casefold() in nomes and not j.own), None)


def fotografar(janela: Window) -> Shot:
    """Só esta janela, mesmo que outra esteja na frente dela."""
    with tempfile.TemporaryDirectory() as pasta:
        arquivo = Path(pasta) / "janela.png"
        comando = ["/usr/sbin/screencapture", "-x", "-o", f"-l{janela.id}", str(arquivo)]
        subprocess.run(comando, check=False, capture_output=True, timeout=20)
        if not arquivo.exists():
            raise SystemExit("O macOS não deixou fotografar a janela. Nada foi enviado.")
        imagem = Image.open(arquivo).convert("RGB")
    x, y, largura, _ = janela.box
    escala = imagem.width / largura
    return Shot(imagem, 1, (round(x * escala), round(y * escala)), escala)


def planejar(
    ia, foto: Shot, pedido: str, pasta: Path, pausa=time.sleep
) -> list[tuple[str, Point]]:
    """Os cliques que o Gemini faria, com o lugar de cada um. Aqui nada é clicado."""
    print("\nEtapa 1 de 2: o Gemini olha a janela e monta o plano", flush=True)
    texto = (
        f"This is a screenshot of one window. The user wants: {pedido}\n"
        "Use the tool to list the visible elements to click, in order, from the state shown. "
        "Describe each one so that it can be found in the picture."
    )
    mensagem = vision_message(texto, foto.image, image_first=True)
    resposta = tentar(lambda: ia.step([mensagem], [PLANO]), pausa)
    plano = chamada(resposta)[1].get("clicks")
    passos = [str(passo) for passo in plano][:MAIS_PASSOS] if isinstance(plano, list) else []
    if not passos:
        print("   Ele não montou nenhum plano.")
        return []
    for numero, passo in enumerate(passos, 1):
        print(f"   {numero}. clicaria em: {passo}")

    print("\nEtapa 2 de 2: o Gemini aponta cada lugar", flush=True)
    marcada = foto.image.copy()
    desenho = ImageDraw.Draw(marcada)
    raio = max(10, round(9 * foto.scale))
    letra = ImageFont.load_default(round(raio * 1.3))
    olhos = VLMLocator(ia, adapter_for("generic-json"))
    linhas = [f"Pedido: {pedido}", f"Modelo: {ia.model}"]
    plano_final = []
    for numero, passo in enumerate(passos, 1):
        ponto = tentar(lambda alvo=passo: olhos.locate(foto, alvo), pausa)
        plano_final.append((passo, ponto))
        onde = f"na posição {ponto.x},{ponto.y}" if ponto.found else "não achou"
        linhas.append(f"{numero}. {passo}: {onde}")
        print(f"   {linhas[-1]}", flush=True)
        if ponto.found:
            x = ponto.x * foto.scale - foto.origin[0]
            y = ponto.y * foto.scale - foto.origin[1]
            # Ao lado do ponto, para o número não cobrir o botão.
            desenho.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#dc2626")
            repetido = passos[: numero - 1].count(passo)
            cx, cy = x + raio * 1.6, y - raio * 1.2 + raio * 2 * repetido
            desenho.ellipse((cx - raio, cy - raio, cx + raio, cy + raio), fill="#dc2626")
            desenho.text((cx, cy), str(numero), fill="white", font=letra, anchor="mm")
    linhas.append("Nada foi clicado nem digitado.")
    pasta.mkdir(exist_ok=True)
    marcada.save(pasta / "ensaio-marcado.png")
    (pasta / "ensaio.txt").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    achados = sum(ponto.found for _, ponto in plano_final)
    print(f"\nPlano: achou {achados} de {len(passos)}. Nada foi clicado nem digitado.")
    print(f"Imagem marcada: {pasta / 'ensaio-marcado.png'}")
    return plano_final


def ensaiar(ia, foto: Shot, pedido: str, pasta: Path, pausa=time.sleep) -> bool:
    plano = planejar(ia, foto, pedido, pasta, pausa)
    return bool(plano) and all(ponto.found for _, ponto in plano)


def pode_ver_a_tela() -> bool:
    import Quartz

    if Quartz.CGPreflightScreenCaptureAccess():
        return True
    Quartz.CGRequestScreenCaptureAccess()  # abre o pedido do próprio macOS
    return False


def ler_argumentos(descricao: str) -> tuple[str, str]:
    parser = argparse.ArgumentParser(description=descricao)
    parser.add_argument("--app", default="Calculadora")
    parser.add_argument("--pedido", default="Some 7 mais 8")
    argumentos = parser.parse_args()
    return argumentos.app.strip(), argumentos.pedido


def preparar(app: str) -> tuple[Window, Shot]:
    """Fotografa a janela, mostra a foto e só segue com um sim."""
    if not pode_ver_a_tela():
        raise SystemExit(
            "\nFalta a permissão do macOS para gravar a tela. Nada foi fotografado.\n"
            "Libere em Ajustes do Sistema > Privacidade e Segurança > Gravação de Tela,\n"
            "para o programa que abriu este Terminal. Depois feche e abra esse programa."
        )
    while (janela := achar(make_windows().windows(), app)) is None:
        input(f"Não achei a janela de {app}. Abra e aperte Enter: ")
    foto = fotografar(janela)
    PASTA.mkdir(exist_ok=True)
    previa = PASTA / "ensaio-foto.png"
    foto.image.save(previa)
    subprocess.run(["/usr/bin/open", str(previa)], check=False)
    print(f"\nAbri a foto para você ver: {previa}")
    print(f"Se você disser sim, ela vai para o Google ({destino()}).")
    print("No uso grátis, o Google pode usar a imagem para melhorar os produtos dele.")
    if input("Posso enviar esta foto? [s/N]: ").strip().casefold() not in {"s", "sim"}:
        previa.unlink()
        raise SystemExit("Certo. Nada foi enviado, e apaguei a foto.")
    return janela, foto


def main() -> None:
    app, pedido = ler_argumentos("Ensaio com uma janela real, sem clicar.")
    print("ENSAIO: nada será clicado nem digitado.")
    print(f"Vou fotografar só a janela: {app}")
    print(f"Pedido: {pedido}")
    input(f"\nAbra {app} e aperte Enter aqui para tirar a foto: ")
    _, foto = preparar(app)

    def trabalho(ia, pasta: Path, pausa) -> bool:
        return ensaiar(ia, foto, pedido, pasta, pausa)

    certo = rodar(MODELOS, trabalho)
    print(f"\nResultado: o ensaio {'deu certo' if certo else 'ficou incompleto'}.")
    subprocess.run(["/usr/bin/open", str(PASTA / "ensaio-marcado.png")], check=False)
    raise SystemExit(0 if certo else 1)


if __name__ == "__main__":
    main()
