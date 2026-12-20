# Capturas

Os prints usados no site ficam em `docs/assets/img/` — são as capturas reais
da versão 2.7.0 já limpas dos dados pessoais (nomes, IPs, PIN, chave, QR e
log). Esta pasta guarda as capturas em resolução cheia feitas em 2026-12-08,
no mesmo visual azul-noite, para apresentações e vídeos.

| Arquivo | O que é |
| --- | --- |
| `janela-pc.png` | Janela do servidor no Windows, só a área útil (1180×658, sem barra de título). |
| `app-inicial.png` | Tela inicial do app no celular (1220×2712, retrato). |
| `app-conectado.png` | App conectado ao PC, tela remota em paisagem (2712×1220). |

## Prints publicados no site (2.7.0)

| Arquivo em `docs/assets/img/` | Origem | Tamanho |
| --- | --- | --- |
| `tela-app.jpg` | App Android conectado, sem menu aberto (recorte horizontal) | 1800×849 |
| `tela-recursos.jpg` | App Android conectado com o menu ⋯ aberto | 1800×849 |
| `tela-fora.jpg` | Tela inicial do app com o perfil Fora | 760×1689 |
| `janela-pc.jpg` | Janela do servidor no Windows, só a área útil | 1180×658 |
| `cliente-web.jpg` | Cliente web no navegador (Safari/Edge) | 1440×810 |

Observações:

- Os prints de 2026-12-08 (`app-conectado.png`, `app-inicial.png`,
  `janela-pc.png`) foram feitos com a área de trabalho limpa (ícones e barra
  de tarefas escondidos) e um fundo de estrelas com o fantasminha, para ficar
  no clima da marca. Nada foi alterado no app: é o vídeo real do servidor.
  O `janela-pc.png` mostra dados de uma sessão de teste (computador e celular
  de teste por USB em `127.0.0.1`), sem nome, e-mail nem chave privada; o QR
  é de uso único e já expirou.
- Os prints da 2.7.0 foram capturados em um computador e um celular reais e
  passaram por um script de limpeza antes de virar JPG: textos redesenhados
  por cima dos dados pessoais, papel de parede neutro no lugar do original,
  QR refeito como mosaico falso e log trocado por linhas genéricas. Os
  arquivos brutos, com dados reais, não ficam no repositório.
- Para gerar de novo: abra o app no celular e o `Poltergeist.exe` no PC, deixe
  a janela em foco e capture só o cliente (sem a barra de título) para o PC.
  No celular, `adb exec-out screencap -p > arquivo.png` mantém a resolução
  nativa. Para o cliente web, abra o endereço no navegador em janela de
  1440×810. Limpe os dados pessoais antes de publicar qualquer imagem.
