# Kuro Notes

Aplicativo desktop minimalista e 100% offline em **Python + PySide6** focado em **anotações em Markdown (`.md`)**, integrado a **cadernos de desenho e anotação de PDFs (`.taedraw`)**, **flashcards com repetição espaçada (estilo Anki)**, **calendário com tarefas**, **timer Pomodoro** e **calculadora**.

---

## Principais Recursos

### 1. Anotações em Markdown (`.md`) — `Ctrl+1`
- **Editor Markdown WYSIWYG / Live Preview local (`QWebEngineView` + Milkdown)**:
  - Empacotado localmente em `mdnotes/web/editor.js` (100% offline, sem CDN em tempo de execução).
  - Formatação instantânea ao digitar `# Título`, `## Subtítulo`, listas `- `, listas de tarefas `- [ ] `, `**negrito**`, `*itálico*`, `==destaque==`, `` `código` ``, blocos ```` ``` ````, citações `>` e tabelas GFM.
- **Modo Código-Fonte Markdown Puro (`Ctrl+/`)**:
  - Alterne instantaneamente entre o editor visual WYSIWYG e a edição do Markdown bruto, com sincronização automática e preservação da posição aproximada do cursor e do scroll.
- **Menu `/` (Slash Commands) estilo Notion**:
  - Digite `/` no início de uma linha para abrir o menu flutuante com filtro em tempo real (`Título 1/2/3`, `Lista com marcadores`, `Lista numerada`, `Lista de tarefas`, `Citação`, `Bloco de código`, `Tabela`, `Divisor`).
- **Toolbar flutuante ao selecionar texto (Bubble Tooltip)**:
  - Aplique **Negrito** (`Ctrl+B`), *Itálico* (`Ctrl+I`), ~~Tachado~~, **Grifo `==destaque==`** (`Ctrl+Shift+H`, com paleta dedicada nos temas Claro e Escuro), `Código inline` (`Ctrl+E`) ou insira/edite/remova **Links** (`Ctrl+K`).
- **Links internos entre notas (`.md`)**:
  - Links locais para outras notas (ex.: `[Ideias](ideias.md)` ou `[Projeto](subpasta/projeto.md)`) abrem diretamente no **Kuro Notes** com `Ctrl+Clique` (e oferecem criar a nota caso ainda não exista).
- **Syntax Highlighting interativo e Tabelas GFM**:
  - Realce de sintaxe (`highlight.js`) com seletor de linguagem e botão **Copiar** em cada bloco de código, além de barra flutuante para adicionar/remover linhas, colunas e alinhamento em tabelas.
- **Imagens locais (`Ctrl+V` / Drag & Drop)**:
  - Cole prints ou arraste imagens para o editor: salvas automaticamente em `assets/` com caminho relativo portátil e utilitário para **Limpar imagens órfãs**.
- **Sumário de Cabeçalhos (`Ctrl+Shift+O`) e Exportação (`Ctrl+Shift+E`)**:
  - Navegue por seções `H1`–`H6`, acompanhe contagem de palavras/tempo de leitura e exporte qualquer nota para **PDF** ou **HTML**.

### 2. Cadernos de Desenho à Mão Livre e Anotação de PDFs (`.taedraw`) — `Ctrl+Shift+D`
- **Canvas vetorial com suporte à mesa digitalizadora (`QGraphicsView` + `QOpenGLWidget`)**:
  - Captura de pressão da caneta (`QTabletEvent`) com fallback para mouse, modo paginado (A4/PDF) e modo **tela infinita** com minimapa.
- **Suporte a e-books**: além de `.pdf`, a barra lateral e a CLI abrem `.epub`, `.fb2` e `.cbz` (via PyMuPDF), com os mesmos traços, marca-textos, miniaturas, sumário, busca e salto de página, salvos em um `.taedraw` oculto vinculado.
- **Navegação avançada em PDFs e cadernos longos**:
  - Painel lateral retrátil com **Miniaturas** (renderização *lazy* com indicador visual em páginas anotadas) e **Sumário (TOC)** embutido do PDF.
  - **Salto direto de página** (`Ctrl+G` ou clique em `Página X de Y`, além dos botões `‹` / `›`).
  - **Busca rápida de texto no PDF** (`Ctrl+F`) com destaques na página, contador `atual/total` e navegação `Enter` / `Shift+Enter`.
- **Apontador Laser temporário (`K`)**:
  - Rastro luminoso temporário estilo GoodNotes (ideal para apresentações e estudos) com retenção automática ao soltar, pausa ao pressionar novamente e *fade-out* suave em 60 fps sem poluir o caderno.
- **Barra flutuante minimalista com atalhos rápidos**:
  - Caneta (`P` ou `B`), Borracha de traço (`E`), Laço (`L`), Ponteira laser (`K`), Mão (`H` ou segurar `Espaço`), Selecionar imagem (`V`), Abrir/fechar espaço (`I`) e 6 slots de cor personalizáveis (`1`–`6`), além de exportação de PDF anotado.

### 3. Flashcards com Repetição Espaçada (SM-2) — `Ctrl+3`
- **Baralhos organizados por workspace** (persistência local em SQLite em `.tae-notes/`):
  - Crie, renomeie, revise, resete progresso ou exclua baralhos e cards com navegador/pesquisa de cards integrado e navegação por setas (`↑`/`↓`).
- **Formatação rica, Cloze e Preview (`Ctrl+P`)**:
  - Suporte a `**negrito**`, `*itálico*`, `` `código` ``, `==destaque==` e lacunas **Cloze** (`{{c1::termo}}`) na frente e no verso.
  - Alternância **Editar | Preview (`Ctrl+P`)** no modal de criação/edição para conferir exatamente como o card será exibido antes de salvar.
- **Suporte opcional a imagens (`Ctrl+V` ou arquivo)**:
  - Cole prints diretamente da área de transferência ou anexe imagens `.png`/`.jpg`/`.webp` na frente e/ou no verso (armazenadas em `.tae-notes/media/` com hash SHA-256 e caminhos relativos portáteis).
- **Revisão fluida pelo teclado**:
  - Revele a resposta com `Espaço` e avalie a dificuldade (`1` Errei · `2` Difícil · `3` Bom · `4` Fácil) com agendamento SM-2 automático.

### 4. Calendário, Tarefas, Pomodoro e Calculadora
- **Aba de Calendário (`Ctrl+2` / `Ctrl+Shift+C`)**:
  - Visualize o mês, volte para **Hoje**, clique em qualquer dia para agendar, concluir, editar inline ou reagendar tarefas — tudo sincronizado em tempo real com a barra lateral.
- **Barra Lateral Direita (`Ctrl+Shift+\` ou `Ctrl+Alt+B`)**:
  - **Timer Pomodoro**: modos Foco (25 min), Pausa curta (5 min) e Pausa longa (15 min), ajuste rápido de duração, progresso e contador de ciclos.
  - **Lista de Tarefas (`Ctrl+Shift+T`)**: criação rápida, edição inline (`F2`/duplo-clique), reordenação e limpeza de concluídas.
  - **Calculadora embutida**: modos Padrão, Científica e Programador (HEX/DEC/OCT/BIN).

### 5. Organização, Auto-save e Temas
- **Árvore de diretórios com Drag & Drop**, ordenação **A–Z / Recentes**, fixação no topo e busca instantânea por nome e conteúdo (`Ctrl+P`).
- **Auto-save atômico + monitoramento externo** (compatível com `git` e Syncthing).
- **Temas Claro e Escuro** (`Ctrl+Shift+L`) aplicados de forma consistente em todas as abas e diálogos.

---

## Instalação e Como Executar

### 1. Clonar o repositório e entrar na pasta

```bash
git clone https://github.com/dev-knz/kuro-notes.git
cd kuro-notes
```

### 2. Instalar as dependências

**Opção A — Arch Linux (pacotes do sistema):**

```bash
sudo pacman -S pyside6 qt6-webengine python-pymupdf
```

**Opção B — Qualquer distribuição Linux ou Windows (via `venv` + `pip`, Python 3.10+):**

```bash
python -m venv .venv
source .venv/bin/activate   # No Windows (PowerShell): .venv\Scripts\Activate.ps1
pip install -e .
```

### 3. Executar o aplicativo

Dentro da pasta `kuro-notes`:

```bash
python main.py
```

Você também pode abrir o **caderno de demonstração incluso em `demo/`** (`Welcome.md` e `Sketch.taedraw`) ou qualquer pasta/nota específica:

```bash
python main.py demo
python main.py ~/Notas
python main.py ~/Notas/ideias.md
```

### Instalar no menu de aplicativos do Linux (`.desktop`)

Ainda dentro da pasta `kuro-notes`:

```bash
python main.py --install-desktop
```

Para remover o atalho do sistema:

```bash
python main.py --uninstall-desktop
```

### Executar os Testes Automatizados

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

---

## Atalhos de Teclado

### Editor e Navegação Geral

| Atalho | Ação |
| --- | --- |
| `/` (no editor) | Abrir menu Slash de blocos e comandos |
| `Ctrl+N` | Nova nota (na pasta atual ou subpasta selecionada) |
| `Ctrl+Shift+D` | Novo caderno de desenho à mão livre (`.taedraw`) |
| `Ctrl+Shift+N` | Nova subpasta |
| `Ctrl+P` | Buscar notas por título ou conteúdo |
| `Ctrl+F` | Buscar texto dentro da nota aberta ou no PDF do canvas |
| `Ctrl+Shift+O` | Abrir sumário (Outline) de cabeçalhos da nota |
| `Ctrl+/` | Alternar entre editor WYSIWYG e modo Markdown puro |
| `Ctrl+Shift+E` | Exportar nota ou caderno atual como PDF |
| `Ctrl+B` / `Ctrl+I` / `Ctrl+E` | Negrito / Itálico / Código inline |
| `Ctrl+Shift+H` | Aplicar ou remover grifo de destaque (`==texto==`) |
| `Ctrl+K` | Inserir ou editar link no texto selecionado |
| `Ctrl+O` | Escolher pasta raiz de notas |
| `Ctrl+S` | Forçar salvamento imediato |
| `F2` / Duplo-clique | Renomear nota, desenho, subpasta ou tarefa selecionada |
| `Delete` | Excluir nota, desenho, subpasta ou tarefa selecionada |
| `Ctrl+\` | Alternar Tela Dividida lado a lado (abrir / fechar painel direito) |
| `Ctrl+Shift+B` | Mostrar / ocultar barra lateral esquerda |
| `Ctrl+Shift+\` ou `Ctrl+Alt+B` | Mostrar / ocultar barra lateral direita (Pomodoro, Tarefas e Calculadora) |
| `Ctrl+Shift+T` | Focar campo de nova tarefa na barra lateral direita |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Alternar entre as abas **Notas**, **Calendário** e **Flashcards** |
| `Ctrl+Shift+C` | Alternar entre as abas **Notas** e **Calendário** |
| `Ctrl+Shift+L` | Alternar entre Tema Claro e Tema Escuro |
| `Ctrl++` / `Ctrl+-` / `Ctrl+0` | Ajustar zoom do editor ou canvas |
| `Ctrl+Clique` em link | Abrir nota interna (`.md`) ou link externo no navegador |

### Canvas de Desenho e PDFs (`.taedraw`)

> Os atalhos de tecla única funcionam automaticamente no canvas e são ignorados enquanto um campo de texto (como `Ctrl+G` ou `Ctrl+F`) estiver com foco.

| Atalho | Ação |
| --- | --- |
| `P` ou `B` | Selecionar ferramenta **Caneta** |
| `E` | Selecionar ferramenta **Borracha de traço** |
| `L` | Selecionar ferramenta **Laço** (selecionar, mover e editar traços) |
| `K` | Selecionar **Ponteira laser** (rastro luminoso temporário) |
| `H` | Selecionar ferramenta **Mão** (arrastar a tela) |
| `V` | Selecionar ferramenta **Selecionar / mover imagens** |
| `I` | Selecionar ferramenta **Abrir / fechar espaço vertical** |
| `1` – `6` | Alternar rapidamente entre os **6 slots de cor** da paleta |
| `Espaço + Arrastar` / `Botão do meio` | Mover (pan) o canvas temporariamente |
| `Ctrl + Scroll` / `Ctrl+0` | Zoom suave / resetar visualização da página |
| `Ctrl+G` | Ir diretamente para uma página específica |
| `Ctrl+F` | Buscar texto no PDF aberto (com destaques e navegação `Enter` / `Shift+Enter`) |
| `Ctrl+Z` / `Ctrl+Y` (`Ctrl+Shift+Z`) | Desfazer / refazer ações no canvas |
| `Ctrl+C` / `Ctrl+D` / `Ctrl+V` | Copiar / duplicar seleção ou colar imagem da área de transferência |
| `Delete` / `Esc` | Excluir seleção atual / cancelar seleção ou ferramenta ativa |

### Flashcards (`Ctrl+3`)

| Atalho | Ação |
| --- | --- |
| `Espaço` | Mostrar resposta durante a revisão |
| `1` / `2` / `3` / `4` | Avaliar card (**Errei** / **Difícil** / **Bom** / **Fácil**) |
| `Ctrl+P` (no modal de card) | Alternar entre **Editar** e **Preview** |
| `Ctrl+V` (no modal de card) | Colar imagem da área de transferência na Frente ou Verso |
| `Ctrl+Enter` / `Esc` | Salvar card / fechar modal |
