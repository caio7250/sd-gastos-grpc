# Slides

`apresentacao.tex` gera `apresentacao.pdf`, 24 páginas em 16:9.

O tema é o [UFGTeX-Presentation](https://github.com/deuslirio/UFGTeX-Presentation),
de Altino Dantas e Deuslirio Junior. `beamerthemeUfg.sty` e `lib/` vêm de lá
sem alteração.

## Compilar

Com LaTeX instalado, duas vezes por causa do sumário:

```bash
pdflatex apresentacao.tex && pdflatex apresentacao.tex
```

Sem LaTeX instalado, pelo Docker:

```bash
docker run --rm -v "$PWD":/w -w /w -u "$(id -u):$(id -g)" \
  texlive/texlive:latest-medium \
  sh -c 'tlmgr install roboto fontaxes mweights >/dev/null;
         pdflatex apresentacao.tex && pdflatex apresentacao.tex'
```

Ou suba esta pasta inteira no Overleaf e compile por lá.

## As URLs dos serviços

A tabela da página 23 lê quatro macros definidas no preâmbulo. Depois do
deploy, `bash infra/relatorio.sh` as preenche com as URLs reais lidas do
Cloud Run — é só recompilar.
