# Vampirismo e Lobisomens — plugin Paper 26.3

Porte Java (Paper) do addon Bedrock `Vampirismo_e_Lobisomens.mcaddon`.

## Instalar
1. Coloque `dist/VampirismoLobisomens-1.0.9.jar` na pasta `plugins/` do servidor **Paper 26.3** (Java 25).
2. Reinicie o servidor.

## Texturas (opcional)
Os amuletos usam itens vanilla parecidos (esmeralda, osso, pena...). Para usar as texturas originais do addon:
1. Hospede `dist/VampirismoLobisomens-ResourcePack.zip` num link direto e, em `server.properties`, ponha
   `resource-pack=<link>` e `resource-pack-sha1=<sha1 do zip>` (ou cada jogador instala o zip em `resourcepacks/`).
2. Em `plugins/VampirismoLobisomens/config.yml` mude `pacote-de-texturas: true` e reinicie.

Sem o pacote, deixe `false` — senão os itens aparecem roxo/preto.

## Como funciona (igual ao addon)
- Ao entrar sem raça, o jogador recebe os 9 itens de escolha; clique direito em um define a raça.
- Raças são scoreboard tags (`humano`, `cvampiro`, `clobisomem`, `vampiro`, `lobisomem`, `bruxo`, `hibrido`, `anjo`, `demonio`), então `/tag <jogador> add vampiro` também funciona.
- Cada raça recebe seu kit uma vez (tag `kit_<raça>`) e efeitos a cada segundo conforme dia/noite.
- Alho: comida (2 de fome, sempre comestível). Vampiro/Híbrido segurando alho ficam com náusea (vampiro também lentidão).

## Comandos
- `/raca` — mostra sua raça.
- `/raca resetar [jogador]` — (op / `vl.admin`) apaga raça e kits; o jogador recebe os itens de escolha de novo.

## Compilar
`mvn package` com JDK 25 → `target/VampirismoLobisomens-1.0.9.jar`.
