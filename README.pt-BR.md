<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.es.md">Español</a> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a> · <b>Português (Brasil)</b> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum é um sistema modular para trabalhar com um enxame de agentes de IA.** Conecte um modelo e trabalhe com os agentes na interface web integrada ou incorpore o Intergentum ao seu aplicativo. Para executá-lo, basta a biblioteca padrão do Python.

**Versão alfa**

[**Início rápido**](#início-rápido) · [Trabalho com o enxame](#trabalho-com-o-enxame) · [Multimodalidade](#multimodalidade) · [Segurança](#segurança) · [Depuração](#pausa-depuração-e-retrocesso) · [Integração](#módulos-e-integração)

![Criação de agentes e atribuição de habilidades na área de trabalho](assets/swarm.webp)

## Início rápido

Para iniciar, basta ter **Python 3.11 ou mais recente**. Não é preciso instalar pacotes de terceiros.

Instale o Intergentum pelo PyPI e execute-o no terminal.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Executar a partir do código-fonte</b></summary>

Baixe o repositório.

| Plataforma | Como iniciar a partir da raiz do repositório |
|---|---|
| Windows | Clique duas vezes em `launch.bat` |
| macOS | Abra `launch.command` |
| Linux | Execute `./launch.sh` |

</details>

A interface web será aberta no navegador.

1. Selecione `inference` no painel **Files and settings**. No painel à direita, conecte um modelo local ou um provedor de IA na nuvem.
2. Arraste a área de trabalho com o botão esquerdo ou central do mouse e ajuste o zoom com a roda. No painel **Hello!**, clique em **Create agent** e escreva para o novo agente no chat.

Por padrão, o primeiro agente é um concierge. Ele recebe a tarefa e escolhe subagentes com as funções e habilidades necessárias.

## Trabalho com o enxame

**Cada agente na área de trabalho é um chat.** Enquanto o agente trabalha, seu histórico mostra mensagens, chamadas de ferramentas e resultados. Escreva diretamente no campo de mensagem para conversar com o concierge ou com qualquer subagente.

Quando um agente chama uma ferramenta ou cria um subagente, um novo nó aparece na área de trabalho. Reduza o zoom para ver toda a equipe. Clique duas vezes em um nó para aproximá-lo e ler a conversa, examinar uma imagem ou folhear um documento pronto.

O Intergentum inclui funções e habilidades para pesquisar fontes, preparar documentos e trabalhar com mídia e 3D. Um agente pode reunir material para um relatório enquanto outro diagrama o documento e confere as páginas. Você também pode montar sua própria equipe. Crie os agentes, arraste funções e habilidades da paleta até eles e conecte aqueles que precisam trocar mensagens.

<details>
<summary><b>Conexões entre agentes e salas</b></summary>

A árvore mostra quem criou cada nó. Você pode acrescentar conexões à árvore para permitir a troca de mensagens. Uma conexão concede permissão para chamar `send_message` com um destinatário específico. Uma mesma tarefa pode combinar um grafo definido de antemão com subagentes criados ao longo do trabalho.

Você pode colocar uma equipe em uma sala separada. Vista de fora, a sala funciona como uma única ferramenta com seu próprio histórico de mensagens. Ela tem seus próprios agentes e ferramentas. Uma sala pode conter outras salas.

</details>

## Multimodalidade

O núcleo permite combinar texto e dados binários em uma mesma mensagem. Um documento, uma imagem, um trecho de áudio ou um modelo 3D pode aparecer no histórico junto da tarefa. As ferramentas processam esses dados e retornam os resultados ao chat.

![Um agente renderiza uma cena e recebe a imagem de um rádio](assets/render.webp)

| Dados | O que você pode pedir a um agente |
|---|---|
| Imagens e animação | Recortar uma imagem, conferir a exposição com um histograma ou montar uma animação |
| Documentos e planilhas | Ler um PDF, extrair dados de um XLSX ou diagramar um relatório DOCX ou uma apresentação PPTX |
| Arquivos compactados | Examinar o conteúdo de um ZIP ou RAR e extrair os documentos selecionados |
| Vídeo e áudio | Fazer um storyboard com códigos de tempo, localizar um quadro, gerar um espectrograma ou cortar trechos de silêncio |
| 3D e CAD | Modelar uma peça com as dimensões especificadas, conferir a geometria e renderizar a peça de vários ângulos |

![Espectrograma dos dois canais de uma gravação estéreo](assets/spectrogram.webp)

<details>
<summary><b>Como os dados chegam ao modelo</b></summary>

O núcleo escolhe uma sequência de conversões de acordo com os recursos do modelo. Por exemplo, se uma mensagem contém um arquivo STL, o módulo 3D pode renderizar uma vista da peça e o módulo de imagens pode preparar um PNG para um modelo com suporte a imagens. O áudio pode ser representado como um espectrograma, inclusive em caracteres para um modelo que só processa texto. As ferramentas continuam tendo acesso ao arquivo original.

</details>

## Segurança

As permissões de um agente determinam quais ferramentas ele pode **ver** e chamar. Você pode restringir os valores dos argumentos de cada ferramenta. Por exemplo, um agente pesquisador pode ter acesso à busca, enquanto o editor de um relatório só pode gravar na pasta de trabalho. Se um argumento estiver fora dos limites permitidos, o Intergentum rejeita a chamada antes de executar a ferramenta.

Para executar código, o Intergentum inclui ambientes isolados para o **Typhon**, um subconjunto restrito do Python. O **TyphonLight** permite executar cálculos e processar texto. O **TyphonHeavy** também dá acesso a arquivos e bibliotecas autorizados. O **SafeShell** é um shell virtual para comandos e pipelines, com implementações próprias dos comandos.

![Ambientes isolados, permissões de ferramentas e atos de interação externa](assets/security-en.svg)

O acesso ao mundo externo passa por *atos*. Leitura de arquivos, requisições de rede, inicialização de processos e até a consulta da hora passam por um ponto de acesso comum no núcleo. As ferramentas usam o mesmo mecanismo para trabalhar com discos virtuais e ler os anexos das mensagens como arquivos.

## Pausa, depuração e retrocesso

Na aba **Timeline**, você pode pausar todo o sistema, definir um ponto de interrupção, baixar uma captura de estado ou iniciar uma gravação. Se um agente der um resultado inesperado, mova o controle deslizante até o momento anterior à chamada da ferramenta. A área de trabalho mostra quais mensagens o agente já tinha recebido, o que ele passou à ferramenta e quando a resposta chegou.

![Consulta ao estado dos agentes em uma gravação salva](assets/rewind.webp)

Percorra a gravação para ver o que estava acontecendo no enxame. Para retomar o trabalho a partir do quadro selecionado, clique em **Return here**. O Intergentum restaura seu estado interno. As alterações externas persistem. Por exemplo, uma mensagem já enviada continua com seu destinatário.

O módulo `loop_guard` detecta repetições na geração e no histórico do agente, incluindo chamadas repetidas a ferramentas com o mesmo resultado. Conforme a política selecionada, ele pode remover o fragmento repetido, redirecionar a atenção do agente com um texto curto ou com a imagem de um gato, reiniciar a etapa ou parar o agente.

O módulo `idle_guard` monitora os agentes ociosos. Ele verifica por quem estão esperando e quais podem ter concluído o trabalho sem avisar.

## Módulos e integração

O Intergentum é composto por um micronúcleo e módulos conectáveis. A interface web vem como um módulo e fica ativada por padrão. Também é possível executar o Intergentum como serviço ou incorporá-lo a um aplicativo como uma biblioteca Python.

Os módulos acrescentam ferramentas, funções e habilidades, suporte a formatos, conectores de modelos e elementos da interface. Os módulos incluídos cobrem compactação de contexto multimodal, contagem de tokens e controle de orçamentos, além de gravação e restauração de estado. Você pode escolher os módulos de que seu aplicativo precisa e adicionar os seus.

Você pode configurar o Intergentum pela interface web ou editando os arquivos TOML. Para a configuração inicial, consulte os guias práticos em [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) ou peça ao seu assistente de IA que os leia. Eles mostram como executar o Intergentum sem interface gráfica, alterar os formatos compatíveis, criar um módulo com ferramentas e desativar módulos que você não usa.

Se precisar criar um módulo, uma ferramenta ou uma função de agente, peça ao assistente que leia os arquivos `SKILL.md` correspondentes em [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills). Eles descrevem as convenções de desenvolvimento para estender o Intergentum.

**Uma instância do Intergentum também pode funcionar como ferramenta.** Por exemplo, você pode reunir uma equipe de pesquisa em uma instância separada e chamá-la como uma única ferramenta que recebe uma pergunta e devolve um relatório. A integração MCP funciona nos dois sentidos. O Intergentum pode usar ferramentas externas e disponibilizar as próprias.

[Documentação em russo](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Conceito](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Arquitetura](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Módulos](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Autoria e licença de ИНТЕРГЕНТУМ (INTERGENTUM)

O autor do sistema é Dmitry Moskvin (VBDUnit).

[Artigo sobre o Intergentum no Habr (em russo)](https://habr.com/ru/articles/1105070/)

O código é distribuído sob a licença [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE) e a documentação sob [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
