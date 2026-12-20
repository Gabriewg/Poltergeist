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
    ├── css/estilo.css      todo o visual (variáveis, componentes, responsivo)
    ├── js/pagina.js        menu, FAQ, revelação ao rolar e release mais recente
    └── img/
        ├── og.jpg            imagem de compartilhamento (1200×630)
        ├── icone.png         favicon e logotipo do topo (256×256)
        ├── icone-180.png     ícone para "Adicionar à tela inicial" (iOS)
        ├── fantasma.png      fantasma do topo e do convite final (640×640)
        ├── tela-app.jpg      app conectado, sem menu aberto (1800×849) — topo
        ├── janela-pc.jpg     janela do PC, só a área útil (1180×658)
        ├── cliente-web.jpg   cliente web aberto no navegador (1440×810)
        ├── tela-fora.jpg     tela inicial do app com o perfil Fora (760×1689)
        └── tela-recursos.jpg app conectado com o menu ⋯ aberto (1800×849)
```

## Como a página está organizada

1. **Topo (`#topo`)**: fantasma em pixel art com o cursor de mouse, título
   “Assombre seu PC.” em fonte pixel, texto curto, botões e a pílula de
   novidades, sobre o fundo azul-noite com granulado.
2. **Destaque (`#capturas`)**: print grande do app conectado, atravessando a
   divisa entre o azul e a faixa clara.
3. **Quatro fatos**: grátis e open source, direto no seu PC, Android e iPhone,
   seguro.
4. **Onda e faixa rolante**: divisor em SVG que volta ao azul-noite, com a
   lista de recursos passando em letras separadas por ✦.
5. **Como funciona (`#como-funciona`)**: três passos e print da janela do PC.
6. **Navegador (`#navegador`)**: iPhone, iPad e qualquer navegador, com print
   do cliente web.
7. **Fora de casa (`#fora-de-casa`)**: resumo do Tailscale em três passos e
   print do perfil Fora; o passo a passo completo fica na FAQ.
8. **Recursos (`#recursos`)**: lista em duas colunas e print do menu ⋯.
9. **Novidades (`#novidades`)**: cartões da versão 2.7.0.
10. **Download (`#download`)**: Windows, Android e o caminho sem instalar
    nada no iPhone/iPad.
11. **Dúvidas (`#duvidas`)**: perguntas frequentes em `<details>/<summary>`.
    `#faq-iphone` e `#faq-tailscale` também são abertas por links de dentro da
    página (veja abaixo).
12. **Convite final e rodapé**: chamada com o fantasminha, botões e links do
    projeto.

O ritmo de cor alterna de propósito: azul-noite → faixa clara → azul-noite →
novidades claras → download escuro → dúvidas claras → convite e rodapé escuros.

### Cores e fontes

As cores ficam em variáveis no começo de `estilo.css` (`--noite`, `--noite-3`,
`--claro`, `--azul-gelo`, `--azul-gelo-claro`, `--azul-fantasma`…). O
azul-noite é a base; o azul-gelo é o destaque; o branco aparece só em botões e
títulos. O granulado do fundo é um SVG com `feTurbulence` embutido como
`data:` no CSS, sem arquivo extra.

As fontes são só duas, carregadas do Google Fonts no `<head>`: **Pixelify
Sans** (título do topo, rótulos em caixa-alta, marca e convite final) e
**Inter** (texto). Sem internet, o navegador usa as fontes de reserva
(`assets/css/estilo.css` define `--pixel`, `--sans` e `--mono`).

As molduras das imagens (`.moldura--hero`, `.moldura--janela`,
`.moldura--paisagem`, `.moldura--celular`) ficam em `estilo.css`, junto com os
brilhos coloridos de cada bloco (`.midia--azul`, `.midia--ciano`,
`.midia--gelo`, `.midia--lilas`).

## O que trocar quando quiser atualizar

### Prints

- **`tela-app.jpg`**: print da tela do app conectado, de preferência na
  horizontal, sem a barra de status. Largura entre 1400 e 1800 px.
- **`janela-pc.jpg`**: print só da área útil da janela do Poltergeist no PC
  (sem a barra de título do Windows). Largura entre 1100 e 1400 px.
- **`cliente-web.jpg`**: print do cliente web (16:9, por volta de 1440×810).
- **`tela-fora.jpg`**: print em retrato da tela inicial do app (por volta de
  760×1689).
- **`tela-recursos.jpg`**: print horizontal do app com o menu aberto, mesma
  proporção de `tela-app.jpg`.

Mantenha a proporção parecida com a atual para o layout não quebrar. Os textos
alternativos das imagens estão no `index.html` (atributo `alt`) — atualize se o
conteúdo mudar. O `?v=3` no fim dos endereços das imagens, do CSS e do JS
serve só para furar o cache do navegador; troque o número quando publicar
arquivos com o mesmo nome.

Os prints atuais são capturas reais do app, do servidor e do cliente web na
versão 2.7.0, mas com os dados pessoais removidos: nomes do computador e do
celular foram trocados por `MEU-PC`/`Meu celular`, IPs por endereços de
exemplo (`192.168.0.10:8765` e `100.64.0.10`), endereço `.ts.net` por
`meu-pc.minha-rede.ts.net`, chave pública omitida, QR substituído por um
mosaico falso, fundo da área de trabalho trocado por um papel de parede neutro
e log substituído por linhas genéricas. Nenhum nome, e-mail, PIN, chave ou
dado de rede real fica visível nos arquivos publicados. As capturas antigas
em resolução cheia continuam em `../capturas/`, fora do site.

### Fantasma do topo

O `fantasma.png` fica acima do título principal, com uma animação suave de
flutuação. Para trocar, use outro PNG com fundo transparente e mantenha o
mesmo nome. Com `prefers-reduced-motion`, a animação é desligada. O mesmo
arquivo aparece de novo no convite final, antes do rodapé.

### Textos e links

Tudo fica em `index.html`. Os links fixos do projeto são:

- Repositório: `https://github.com/Gabriewg/Poltergeist`
- Releases: `https://github.com/Gabriewg/Poltergeist/releases`
- Documentação: `README.md`, `SECURITY.md` e `LICENSE` na raiz.

A versão citada na seção Novidades (“Versão 2.7.0”, “Tudo o que chegou desde a
2.5.5”) é texto fixo no HTML: atualize à mão quando sair uma versão nova. O
mesmo vale para a pílula “NOVO NA 2.7.0” do topo. Já o botão do Android, o
SHA-256 e o texto “Versão mais recente: v…” são preenchidos pelo `pagina.js`.

## Como o JavaScript funciona

O `pagina.js` não tem dependências e roda depois que o HTML carrega. O texto
da página inteira continua legível com o JavaScript desativado; só ficam sem
funcionar o menu no celular, a abertura por link das perguntas frequentes e a
troca do botão do Android para o APK exato. Nesse caso o botão do Android leva
para a página de releases, e o `<noscript>` do download avisa isso.

- **Menu no celular**: o botão `.menu-btn` abre e fecha `#menu` com
  `aria-expanded`; clicar em um link ou apertar `Esc` fecha.
- **Topo**: a classe `topo--rolado` aparece quando a página desce, para o
  cabeçalho ganhar fundo e sombra.
- **Perguntas frequentes**: abrir uma pergunta fecha as outras. Quando o
  endereço aponta para uma pergunta (por exemplo `#faq-tailscale`, vindo de um
  link da seção Fora de casa), o `pagina.js` abre o `<details>` que a contém e
  rola até ele. Funciona ao carregar a página, ao clicar em links internos e
  em mudanças de `#` (`hashchange`).
- **Revelação ao rolar**: elementos com a classe `.revelar` sobem e aparecem
  quando entram na tela (via `IntersectionObserver`). Se o navegador não tiver
  `IntersectionObserver`, tudo aparece de uma vez. Com `prefers-reduced-motion`,
  o CSS já deixa tudo visível e sem transição, e o marquee vira uma lista
  parada.
- **Ano do rodapé**: o `<span data-ano>` recebe o ano atual.

### Como o botão do Android funciona

O nome do APK muda a cada versão (`Poltergeist-2.7.0.apk`, `Poltergeist-2.7.1.apk`…),
então o `pagina.js` consulta a API pública de releases
(`https://api.github.com/repos/Gabriewg/Poltergeist/releases/latest`), guarda a
resposta no `localStorage` por 2 horas (`poltergeist:release:v2`) e aponta o
botão do Android para o APK daquela versão, além de preencher tamanho e link do
SHA-256. Se a API falhar (sem rede, limite de requisições ou outra resposta
estranha), o botão leva para a página de releases, onde a pessoa escolhe o
arquivo.

O botão do Windows usa um endereço fixo que sempre pega a última versão:

```
https://github.com/Gabriewg/Poltergeist/releases/latest/download/Poltergeist.exe
```

## Testar antes de enviar

Dentro desta pasta:

```powershell
python -m http.server 8000
```

Depois abra `http://localhost:8000`. Não abra o `index.html` direto pelo
explorador de arquivos: alguns navegadores bloqueiam a consulta à API nesse modo.

Vale conferir, no navegador ou nas ferramentas de desenvolvedor:

- a página em ~390 px, ~820 px e ~1440 px de largura, sem rolagem horizontal;
- o menu no celular abrindo, fechando ao clicar em um link e com `Esc`;
- abrir uma pergunta da FAQ, fechar a anterior e chegar em `#faq-tailscale`
  pelo link “veja o passo a passo”;
- o botão do Android apontando para o APK da versão mais recente (ou para a
  página de releases quando a API está bloqueada);
- a preferência “reduzir movimento” do sistema (marquee parado, imagens já
  visíveis, sem a flutuação do fantasma);
- o console sem erros nem avisos.

## Ao mudar de domínio

Se um dia usar um domínio próprio, ajuste em `index.html`:

- `<link rel="canonical">`
- `og:url` e `og:image`
- `robots.txt` e `sitemap.xml`

E, no GitHub, **Settings → Pages → Custom domain**.
