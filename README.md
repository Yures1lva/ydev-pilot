# Ydev Pilot

Assistente que usa o computador por você, por texto ou por voz, mostrando na tela tudo o que faz.

> Em desenvolvimento, ainda não publicado. **Não instale por `uvx`, `pip` ou `npx`:** não existe pacote nosso com esse nome.

## Como funciona

- Aponta na tela onde vai agir.
- Faz sozinho as ações comuns e pergunta antes das arriscadas: enviar, apagar, pagar, instalar, usar o terminal, senhas.
- Sem resposta, é "não". Com `approve_all = true`, pergunta antes de toda ação.
- Por voz no Mac, segure Control + Option + Espaço. Aparecem só o ícone e o que você fala.
- Pode usar o Gemini, com a chave guardada nas Chaves do macOS. Nesse caso, a imagem da janela que você permitir vai para o Google.
- Tem uma ponte MCP para o Claude Desktop e o ChatGPT, ainda não testada nos aplicativos de verdade.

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
