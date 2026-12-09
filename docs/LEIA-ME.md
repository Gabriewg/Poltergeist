# Página do Poltergeist (GitHub Pages)

Esta pasta é o site publicado em **https://gabriewg.github.io/Poltergeist/**.
É uma página estática: não tem build, framework nem dependência de servidor.
Basta editar os arquivos e enviar para a branch `main`.

## Como publicar (uma vez só)

1. No GitHub, abra **Settings → Pages**.
2. Em **Build and deployment → Source**, escolha **Deploy from a branch**.
3. Em **Branch**, selecione **`main`** e a pasta **`/docs`**. Salve.
4. Em alguns minutos o site fica disponível em
   `https://gabriewg.github.io/Poltergeist/`.

O arquivo `.nojekyll` já está aqui para o GitHub servir os arquivos como estão,
sem passar pelo Jekyll.

## Estrutura

```
docs/
├── index.html              página inteira (uma só)
├── .nojekyll               desliga o Jekyll
├── robots.txt
├── sitemap.xml
└── assets/
    ├── css/estilo.css
    ├── js/pagina.js
    ├── img/
    │   ├── og.jpg            imagem de compartilhamento (1200×630)
    │   ├── icone.png         favicon e logotipo do topo (256×256)
    │   ├── icone-180.png     ícone para "Adicionar à tela inicial" (iOS)
    │   ├── fantasma.png      fantasma do topo (fundo transparente)
    │   ├── janela-pc.jpg     print da janela do PC (1180×658)
    │   └── tela-app.jpg      print do app no celular (1600×720)
```

## O que trocar quando quiser atualizar

### Prints

- **`janela-pc.jpg`**: print só da área útil da janela do Poltergeist no PC
  (sem a barra de título do Windows). Formato JPG, largura entre 1100 e 1400 px.
- **`tela-app.jpg`**: print da tela do app no celular, de preferência na
  horizontal, sem a barra de status. Formato JPG, largura entre 1400 e 1800 px.

Mantenha a proporção parecida com a atual para o layout não quebrar. Os textos
alternativos das imagens estão no `index.html` (atributo `alt`) — atualize se o
conteúdo mudar.

Os prints atuais são capturas reais do app e do servidor, sem nome, e-mail,
chave privada ou outro dado pessoal visível: computador `DESKTOP-HNUJHQV`,
aparelho `moto g86 5G` pareado por USB em `127.0.0.1` e QR do momento. As
originais em resolução cheia ficam em `../capturas/`, fora do site.

### Fantasma do topo

O `fantasma.png` fica acima do título principal, com uma animação suave de
flutuação. Para trocar, use outro PNG com fundo transparente e mantenha o
mesmo nome. Com `prefers-reduced-motion`, a animação é desligada.

### Textos e links

Tudo fica em `index.html`. Os links fixos do projeto são:

- Repositório: `https://github.com/Gabriewg/Poltergeist`
- Releases: `https://github.com/Gabriewg/Poltergeist/releases`
- Documentação: `README.md`, `SECURITY.md` e `LICENSE` na raiz.

## Como o botão do Android funciona

O nome do APK muda a cada versão (`Poltergeist-2.1.0.apk`, `Poltergeist-2.2.0.apk`…),
então o `pagina.js` consulta a API pública de releases e aponta o botão para o
APK mais recente. Se a API falhar (sem rede ou limite de requisições), o botão
leva para a página de releases, onde a pessoa escolhe o arquivo.

O botão do Windows usa um endereço fixo que sempre pega a última versão:

```
https://github.com/Gabriewg/Poltergeist/releases/latest/download/Poltergeist.exe
```

Se quiser um endereço fixo também para o APK, o caminho é publicar uma cópia
com nome estável (`Poltergeist.apk`) no workflow `.github/workflows/release.yml`.
Aí o link pode ser:

```
https://github.com/Gabriewg/Poltergeist/releases/latest/download/Poltergeist.apk
```

## Testar antes de enviar

Dentro desta pasta:

```powershell
python -m http.server 8000
```

Depois abra `http://localhost:8000`. Não abra o `index.html` direto pelo
explorador de arquivos: alguns navegadores bloqueiam a consulta à API nesse modo.

## Ao mudar de domínio

Se um dia usar um domínio próprio, ajuste em `index.html`:

- `<link rel="canonical">`
- `og:url` e `og:image`
- `robots.txt` e `sitemap.xml`

E, no GitHub, **Settings → Pages → Custom domain**.
