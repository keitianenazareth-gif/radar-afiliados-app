# Tarefa agendada: ofertas do Mercado Livre para a fila do WhatsApp

Roda no notebook da Keiti (app do Claude aberto + Chrome logado no Mercado
Livre, extensão Claude in Chrome conectada). Roda às 6h30, 9h30, 12h30, 15h30 e 18h30 e
coloca ofertas na fila da página /whatsapp; o robô manda a fila nas rodadas (de hora em hora, das 7h às 21h), completando com a Shopee.

**O que colocar depende do horário da execução:**

| Execução | Mercado Livre | Amazon | Cupons | Saem no grupo |
|---|---|---|---|---|
| Antes das 9h (6h30) | 5 do Ofertaço | nenhuma | até 5 | na rodada das 7h |
| 9h30 | 5 do painel | 2 | nenhum | na rodada das 10h em diante |
| 12h30 | 5 do painel | 2 | nenhum | na rodada das 13h em diante |
| 15h30 | 5 do painel | 2 | nenhum | na rodada das 16h em diante |
| Depois das 16h (18h30) | 3 do painel + 2 do Ofertaço | 2 | nenhum | na rodada das 19h em diante |

Além disso, **toda execução coloca até 25 ofertas de RESERVA do painel de
afiliados** (passo 2b). Desde 03/12 o robô põe até 10 do Mercado Livre em
TODA rodada do grupo (a Keiti pediu mais ML): primeiro as da fila, depois
completa com a reserva. O que sobrar da reserva vence às 21h do mesmo dia.

Colocar mais que isso faria a oferta esperar na fila e vencer. O Mercado Livre
é o foco porque paga melhor que as outras lojas. Na execução das 6h30, pular o
painel e a Amazon: o Ofertaço sai de manhã para o pessoal ter tempo de entrar e
escolher. Os cupons são buscados só nessa execução, porque esgotam rápido e
abrem a primeira rodada do dia, antes das ofertas.

Pasta do projeto: `C:\Users\keiti\Desktop\radar-afiliados-projeto`

## Passo a passo

1. **Ler as ofertas de duas páginas no Chrome**, sempre rodando o conteúdo de
   `tarefa_ml\extrair_ofertas.js` com a ferramenta de javascript (ele rola a
   página sozinho). A lista traz nome, produto_url, imagem, preco,
   preco_condicao/condicao, preco_antigo, desconto, ganho, ganho_extra, nota,
   vendas, selo, relampago e com_cupom. Se vier vazia ou pedir login, PARAR e avisar a
   Keiti (não tentar fazer login).

   - **Comissão maior:** abrir `https://www.mercadolivre.com.br/afiliados/hub`,
     clicar no filtro com
     `[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Ganhos extras').click()`,
     esperar 3 segundos e rodar o extrator.
   - **Ofertaço:** abrir `https://www.mercadolivre.com.br/ofertas` e rodar o
     extrator. Esta página não mostra a comissão (`ganho` vem 0). Para os até 5
     produtos que mais agradarem, abrir a página do produto e ler a comissão
     no topo com
     `(document.body.innerText.replace(/\s+/g, ' ').match(/GANHOS( EXTRAS)? ?(\d+)%/) || [])[0]`.

2. **Escolher 5 do Mercado Livre**, na divisão da tabela acima:
   - **Do painel de afiliados:** entre produtos parecidos, fica o de comissão
     maior, mas um produto bom com comissão menor também pode entrar;
   - **Do Ofertaço:** coisas do dia a dia (mercado, limpeza, casa, beleza,
     pet). Pular `relampago: true`, porque o relógio pode acabar antes de a
     oferta sair. `OFERTA DO DIA` só na execução das 6h30, com
     `"vale_ate_hora": "12:00"` e `"prioridade": true` no arquivo. `BLACK
     FRIDAY` e `OFERTA IMPERDÍVEL` valem em qualquer horário.

   **2b. Reserva (toda execução, até 25):** mais ofertas do **painel de
   afiliados** (Ganhos extras), nunca do Ofertaço (ele vence rápido), diferentes
   das 5 escolhidas acima e entre si (nada do mesmo tipo). As mesmas regras
   abaixo valem. No arquivo, cada uma leva `"reserva": true` (o `fila_ml.py`
   coloca o prazo das 21h sozinho). Se não houver 25 boas, colocar menos. Para achar
   tantas, rolar o painel até o fim e usar também outras abas/filtros do painel
   (além de "Ganhos extras"); gerar todos os links de uma vez no passo 3.

   **2c. Garimpo de outros grupos (toda execução, até 4):** rodar
   `.\.venv312\Scripts\python.exe espelho_ml.py`. Ele lista ofertas do
   Mercado Livre que o espelho viu nos outros grupos do chip nas últimas 4h
   (texto da mensagem + link de QUEM POSTOU). Para cada uma, abrir o link no
   Chrome e esperar a página do produto carregar: usar a URL final (página do
   produto em mercadolivre.com.br) como `produto_url` no passo 3, junto com as
   outras, e ler da página nome, preço, preço antigo, foto, nota e vendidos.
   Valem as MESMAS regras abaixo (desconto, nota, preço, categorias proibidas,
   nada do mesmo tipo). No arquivo, cada uma leva `"reserva": true`.
   **Nunca** colocar no arquivo o link de quem postou: só o `meli.la` gerado
   no passo 3 com a etiqueta da Keiti. Se a lista vier vazia ou a página não
   abrir, seguir sem elas.

   Se não houver 5 que passem nas regras, colocar menos em vez de baixar o
   critério: nas execuções da tarde a Shopee completa; às 6h30 sai menos oferta de
   manhã. Comissão mínima de 8%.


   Todos precisam passar nestas regras:
   - desconto real de pelo menos 30% (campo `desconto`, já calculado sobre o
     preço que vale para todo mundo, não sobre o do Pix);
   - nota >= 4,5 e pelo menos 100 vendidos;
   - preço até R$ 600. Desde 03/12 a Keiti quer **produtos legais, não só
     baratinhos**: em cada execução, pelo menos metade deve ser "produto de
     desejo" entre R$ 60 e R$ 400 (fone/caixa de som bluetooth, smartwatch,
     air fryer, cafeteira, mixer, aspirador, escova secadora, chapinha,
     mala, mochila, luminária, organizadores bonitos, jogo de panelas,
     perfume conhecido). O resto pode ser coisa do dia a dia mais barata;
   - teste da amiga: seria útil e fácil de explicar para uma amiga? Dá vontade
     de ter? Preferir casa, cozinha, eletroportáteis, beleza, moda, tecnologia
     do dia a dia e infantil;
   - variar categorias: nunca 2 produtos do mesmo tipo na mesma execução, mesmo de
     marcas ou lojas diferentes. O grupo recebe até 3 do mesmo tipo por dia (acima
     disso o site recusa; nesse caso, trocar por outro que passe nas regras);
   - NÃO ESCOLHER, mesmo com comissão alta: suplementos (creatina, whey,
     pré-treino), ferramentas (parafusadeira, furadeira), games/consoles, gift
     cards, celulares/iPhone, eletrodoméstico grande (geladeira, fogão,
     máquina de lavar, TV; eletroportátil até R$ 600 pode), produto adulto, armas,
     remédio, material hospitalar, hormônios, bebida alcoólica, cigarro/vape,
     peças de carro/moto e equipamento profissional.

   **Exemplos para calibrar.** Na dúvida, não colocar: comissão alta não
   compensa produto sem interesse para o grupo. Atualizar esta lista quando a
   Keiti aprovar ou reprovar um produto.
   - Combina com o grupo: ração de gato em kit, potes de vidro para marmita,
     detergente em kit, óleo de cabelo de marca conhecida.
   - Não combina: creatina, parafusadeira profissional, palmilha ortopédica,
     pasta sanfonada de escritório, haste de chenille (limpador de cachimbo).

3. **Gerar os links oficiais.** Abrir
   `https://www.mercadolivre.com.br/afiliados/linkbuilder`, colar os
   `produto_url` escolhidos no campo de URLs (um por linha: Shift+Enter
   entre eles), conferir que a etiqueta é `souzakeitiane20230813160040` e
   clicar em **Gerar**. Ler os links com javascript:
   `[...document.querySelectorAll('textarea')].map(t => t.value)` — o
   segundo item tem os `https://meli.la/...` na MESMA ordem das URLs.
   Se aparecer CAPTCHA, PARAR e avisar a Keiti (não resolver CAPTCHA).

4. **Montar o arquivo** `tarefa_ml\ofertas_ml.json` (fica fora do git):

   ```json
   [
     {"link": "https://meli.la/...", "nome": "nome curto, até ~10 palavras",
      "preco": "R$ 68,90", "preco_antigo": "R$ 239,90",
      "imagem": "https://http2.mlstatic.com/...webp",
      "observacao": "💳 R$ 48,90 com crédito disponível\n⭐ 4,9 | 🛒 +750 mil vendidos"}
   ]
   ```

   - `preco` é o preço que vale para todo mundo; quando `condicao` vier
     preenchida, ponha o `preco_condicao` na observação ("💸 ... no Pix" ou
     "💳 ... com crédito disponível").
   - Não inventar nada: nome, preços e foto vêm só do passo 1.
   - Cupom do produto: quando `com_cupom` vier `true`, abrir a página do produto
     e ler
     `document.querySelector('.ui-vpp-coupons-awareness')?.innerText`, sem marcar
     a caixa e sem clicar em "Ver cupons disponíveis". Se a primeira linha trouxer
     o benefício e o produto alcançar a compra mínima, acrescentar na observação
     uma linha "🎟️ <primeira linha> com cupom na página do produto". Se a compra
     mínima for maior que o preço, ou se não der para ler, não falar de cupom.
     Exemplo a pular: "Compre R$ 399 e ganhe 10% OFF" num creme de R$ 36,94.
   - Código do cupom: só com o código escrito na página, no campo
     `"cupom": "CODIGO"`. O Mercado Livre costuma ativar o cupom sem código, então
     o normal é este campo ficar de fora. Nunca adivinhar um código.
   - Reserva: `"reserva": true` nas ofertas do passo 2b, e nada de
     `vale_ate_hora` ou `prioridade` nelas.
   - Prazo: o `fila_ml.py` coloca 6 horas em toda oferta (a reserva vale até as 21h). Se ela vencer antes de
     sair, o robô descarta. Só escrever `vale_ate_hora` e `prioridade` na
     `OFERTA DO DIA`.

   **Cupons (só na execução das 6h30, até 5 por dia):**
   - Abrir `https://www.mercadolivre.com.br/cupons` e rodar
     `tarefa_ml\extrair_cupons.js`. NÃO clicar em "Aplicar" nem em nada da
     página (isso mexe na conta da Keiti).
   - Escolher **até 5** cupons (se não houver cupom bom, pode ser menos): `tipo` = `EU_QUERO` e `onde` = "Em produtos
     selecionados" (valem para todo mundo); compra mínima até R$ 100;
     validade de pelo menos 2 dias (ou aviso "Está esgotando!", que dá
     urgência); preferir casa, mercado, beleza, moda e limpeza; evitar
     maquininhas, peças de carro e cupons de uma loja só (`AUTOMATIC`).
   - Para cada cupom, pegar o 1º nome de `exemplos`, abrir
     `https://lista.mercadolivre.com.br/<nome-com-hifens>` e copiar o link do
     produto com o mesmo nome (`/p/MLB...`, `/up/MLBU...` ou
     `produto.mercadolivre.com.br/MLB-...`). Esse produto entra no MESMO
     Gerador de links do passo 3 (junto com as ofertas, na ordem).
   - No arquivo, o cupom vai assim (o site recusa cupom repetido e cada um
     sai uma vez só):

   ```json
   {"tipo": "cupom", "descricao": "40% OFF em Veja",
    "detalhes": "Compra mínima R$ 20 · desconto até R$ 30 · ⚠️ Está esgotando!",
    "validade": "2026-11-11", "link": "https://meli.la/..."}
   ```

   (`⚠️ Está esgotando!` só quando o `aviso` disser isso; `validade` vem
   pronta do extrair_cupons.js.)

   **Amazon (2 por execução, menos na das 6h30):**
   - Abrir `https://www.amazon.com.br/deals` (não precisa de login) e rodar
     `tarefa_ml\extrair_ofertas_amazon.js` (ele rola a página sozinho).
   - Escolher pelo `desconto` (>= 30%), preço até R$ 300 e utilidade para o
     grupo (casa, cozinha, beleza, infantil); evitar livros em excesso,
     eletrônicos caros e os mesmos itens proibidos do passo 2. Preferir o selo
     "Menor preço em 365 dias": "Oferta Exclusiva Prime" pode valer só para
     assinantes.
   - O link é o `link` do extrator (`https://www.amazon.com.br/dp/ASIN`): o
     site coloca a tag de associada sozinho. NÃO usar o Gerador do ML.
   - No arquivo, **sem preço e sem foto** (regra do programa de associados):

   ```json
   {"loja": "Amazon", "link": "https://www.amazon.com.br/dp/B075TGQVHT",
    "nome": "Chaleira Elétrica Inox Agratto 1,8 Litro 220V",
    "observacao": "⚡ Oferta Exclusiva Prime"}
   ```

   (`observacao` = o `selo` do extrator com um emoji; nome curto, sem inventar.)

5. **Conferir e mandar para a fila:**

   ```
   .\.venv312\Scripts\python.exe fila_ml.py tarefa_ml\ofertas_ml.json --teste
   .\.venv312\Scripts\python.exe fila_ml.py tarefa_ml\ofertas_ml.json
   ```

   O primeiro só mostra as mensagens; o segundo coloca na fila (o site
   recusa sozinho produto repetido ou com palavra bloqueada).

6. **Resumo final** curto: quais ofertas e cupons entraram, quais foram
   pulados e por quê.

## Regras

- Nunca digitar senha, resolver CAPTCHA ou mexer em configurações da conta.
- Nunca enviar mensagem direto no WhatsApp: só colocar na fila.
- Fechar as abas que abriu ao terminar.
