# Ydev Pilot

Assistente que usa o computador por você, mostrando o que vai fazer e pedindo permissão antes de cada ação.

> Em desenvolvimento, ainda não publicado. **Não instale por `uvx`, `pip` ou `npx`:** não existe pacote nosso com esse nome.

## Como funciona

- Aponta na tela onde vai agir.
- Pergunta antes de clicar, digitar, teclar, rolar, arrastar ou abrir algo.
- Um "sim" vale para um comando só. Sem resposta, é "não".
- Uma trava final bloqueia qualquer ação sem aprovação.

Detalhes em [docs/safety.md](docs/safety.md) e [docs/configuration.md](docs/configuration.md).

## Desenvolvimento

```sh
uv sync --all-extras --no-extra voxcpm
uv run ydev-pilot --help
uv run pytest
```

## Créditos e licença

Baseado no [localdive](https://github.com/EschatiaLabs/localdive), de Mert Kaya / Eschatia Labs, sob a licença [Apache 2.0](LICENSE). O que mudamos está em [NOTICE](NOTICE). Projeto independente, sem vínculo com os autores originais.

A documentação em `docs/i18n`, `npm`, `benchmarks` e `CHANGELOG.md` ainda é a do projeto original.
