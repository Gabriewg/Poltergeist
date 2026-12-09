# Capturas

Prints em resolução cheia, no visual novo (azul-noite + fonte pixel), para
apresentações e vídeos. As versões usadas no site ficam em `docs/assets/img/`.

| Arquivo | O que é |
| --- | --- |
| `janela-pc.png` | Janela do servidor no Windows, só a área útil (1180×658, sem barra de título). |
| `app-inicial.png` | Tela inicial do app no celular (1220×2712, retrato). |
| `app-conectado.png` | App conectado ao PC, tela remota em paisagem (2712×1220). |

Observações:

- O `app-conectado.png` foi feito com a área de trabalho limpa (ícones e barra
  de tarefas escondidos) e um fundo de estrelas com o fantasminha, para ficar
  no clima da marca. Nada foi alterado no app: é o vídeo real do servidor.
- O `janela-pc.png` mostra dados reais de uma sessão de teste (`DESKTOP-HNUJHQV`
  e `moto g86 5G` por USB em `127.0.0.1`). Não há nome, e-mail nem chave privada
  visível; o QR é de uso único e já expirou.
- Para gerar de novo: abra o app no celular e o `Poltergeist.exe` no PC, deixe a
  janela em foco e capture só o cliente (sem a barra de título) para o PC. No
  celular, `adb exec-out screencap -p > arquivo.png` mantém a resolução nativa.
