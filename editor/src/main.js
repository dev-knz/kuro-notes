/*
 * Editor Markdown WYSIWYG do Tae Notes.
 *
 * Usa Milkdown (ProseMirror + remark):
 * - Formatação imediata ao vivo (títulos, listas, tarefas, tabelas, código)
 * - Menu Slash ("/") estilo Notion
 * - Toolbar flutuante ao selecionar texto (Negrito, Itálico, Tachado, Código, Link)
 * - Syntax highlighting em blocos de código (highlight.js) com cache incremental
 * - Controles interativos em blocos de código (seletor de linguagem + copiar)
 * - Toolbar flutuante para manipulação de tabelas GFM
 * - Alternância para modo código-fonte Markdown puro (Ctrl+/)
 * - Estatísticas do documento e sumário (Outline) em tempo real
 * - Colar / arrastar imagens salvando automaticamente em assets/
 */
import {
  Editor,
  rootCtx,
  defaultValueCtx,
  editorViewCtx,
  editorViewOptionsCtx,
  remarkStringifyOptionsCtx,
  commandsCtx,
} from '@milkdown/kit/core';
import {
  commonmark,
  remarkPreserveEmptyLinePlugin,
  wrapInHeadingCommand,
  turnIntoTextCommand,
  wrapInBulletListCommand,
  wrapInOrderedListCommand,
  wrapInBlockquoteCommand,
  createCodeBlockCommand,
  insertHrCommand,
  toggleStrongCommand,
  toggleEmphasisCommand,
  toggleInlineCodeCommand,
} from '@milkdown/kit/preset/commonmark';
import {
  gfm,
  insertTableCommand,
  toggleStrikethroughCommand,
  addRowBeforeCommand,
  addRowAfterCommand,
  addColBeforeCommand,
  addColAfterCommand,
  addRowWithAlignment,
  getCellsInCol,
} from '@milkdown/kit/preset/gfm';
import { history } from '@milkdown/kit/plugin/history';
import { clipboard } from '@milkdown/kit/plugin/clipboard';
import { indent } from '@milkdown/kit/plugin/indent';
import { trailing } from '@milkdown/kit/plugin/trailing';
import { cursor } from '@milkdown/kit/plugin/cursor';
import { $prose, getMarkdown } from '@milkdown/kit/utils';
import { Plugin, PluginKey, TextSelection } from '@milkdown/kit/prose/state';
import { Decoration, DecorationSet } from '@milkdown/kit/prose/view';
import {
  isInTable,
  findTable,
  selectedRect,
  deleteRow,
  deleteColumn,
  deleteTable,
} from '@milkdown/kit/prose/tables';
import { highlightPlugin, toggleHighlightCommand } from './highlight.js';
import {
  createWikilinksPlugin,
  hideWikilinkMenu,
  setWikilinkTargets,
  triggerWikilinkRefresh,
} from './wikilinks.js';
import {
  formattingPlugin,
  normalizeAlignDivMarkdown,
  toggleUnderlineCommand,
  setTextAlignCommand,
} from './formatting.js';

import hljs from 'highlight.js/lib/core';
import python from 'highlight.js/lib/languages/python';
import javascript from 'highlight.js/lib/languages/javascript';
import typescript from 'highlight.js/lib/languages/typescript';
import c from 'highlight.js/lib/languages/c';
import cpp from 'highlight.js/lib/languages/cpp';
import bash from 'highlight.js/lib/languages/bash';
import json from 'highlight.js/lib/languages/json';
import xml from 'highlight.js/lib/languages/xml';
import css from 'highlight.js/lib/languages/css';
import sql from 'highlight.js/lib/languages/sql';
import rust from 'highlight.js/lib/languages/rust';
import go from 'highlight.js/lib/languages/go';
import markdownLang from 'highlight.js/lib/languages/markdown';
import yaml from 'highlight.js/lib/languages/yaml';
import java from 'highlight.js/lib/languages/java';

hljs.registerLanguage('python', python);
hljs.registerLanguage('py', python);
hljs.registerLanguage('javascript', javascript);
hljs.registerLanguage('js', javascript);
hljs.registerLanguage('typescript', typescript);
hljs.registerLanguage('ts', typescript);
hljs.registerLanguage('c', c);
hljs.registerLanguage('cpp', cpp);
hljs.registerLanguage('c++', cpp);
hljs.registerLanguage('bash', bash);
hljs.registerLanguage('sh', bash);
hljs.registerLanguage('shell', bash);
hljs.registerLanguage('json', json);
hljs.registerLanguage('html', xml);
hljs.registerLanguage('xml', xml);
hljs.registerLanguage('css', css);
hljs.registerLanguage('sql', sql);
hljs.registerLanguage('rust', rust);
hljs.registerLanguage('rs', rust);
hljs.registerLanguage('go', go);
hljs.registerLanguage('markdown', markdownLang);
hljs.registerLanguage('md', markdownLang);
hljs.registerLanguage('yaml', yaml);
hljs.registerLanguage('yml', yaml);
hljs.registerLanguage('java', java);

const LANG_ALIASES = {
  py: 'python',
  js: 'javascript',
  ts: 'typescript',
  'c++': 'cpp',
  sh: 'bash',
  shell: 'bash',
  xml: 'html',
  rs: 'rust',
  md: 'markdown',
  yml: 'yaml',
  text: 'plaintext',
  txt: 'plaintext',
};

const PLAIN_LANGS = new Set(['plaintext', 'text', 'txt', 'none']);

// O Milkdown, por padrão, grava parágrafos vazios como "<br />". Removemos esse
// plugin para que o arquivo salvo seja sempre Markdown puro.
const commonmarkPure = commonmark
  .flat(Infinity)
  .filter(
    (p) =>
      p !== remarkPreserveEmptyLinePlugin.plugin &&
      p !== remarkPreserveEmptyLinePlugin.options,
  );

const SAVE_DELAY_MS = 500;

const root = document.getElementById('editor');
const sourceEditor = document.getElementById('source-editor');
const emptyState = document.getElementById('empty-state');
const slashEl = document.getElementById('slash-menu');
const toolbarEl = document.getElementById('selection-toolbar');
const toolbarButtonsEl = document.getElementById('toolbar-buttons');
const toolbarLinkBox = document.getElementById('toolbar-link-box');
const toolbarLinkInput = document.getElementById('toolbar-link-input');
const toolbarLinkApply = document.getElementById('toolbar-link-apply');
const toolbarLinkRemove = document.getElementById('toolbar-link-remove');
const codeToolbarEl = document.getElementById('code-toolbar');
const codeLangSelect = document.getElementById('code-lang-select');
const codeCopyBtn = document.getElementById('code-copy-btn');
const tableToolbarEl = document.getElementById('table-toolbar');

let bridge = null;        // objeto Python (QWebChannel)
let editor = null;        // instância atual do Milkdown
let docId = null;         // identificador do documento aberto (caminho do arquivo)
let dirty = false;        // há alterações ainda não enviadas ao Python?
let sourceMode = false;   // modo código-fonte Markdown puro ativo?
let readOnly = false;     // modo somente leitura (arquivo duplicado no Split View)?
let saveTimer = null;
let metaTimer = null;
let loadToken = 0;        // evita corrida entre carregamentos consecutivos

/* ------------------------------------------------------------------ */
/* Utilidades, salvamento e metadados (palavras, status, sumário)      */
/* ------------------------------------------------------------------ */

function unescapeWikilinks(md) {
  if (!md || !md.includes('[')) return md;
  const lines = md.split('\n');
  let inFence = false;
  let fenceChar = '';
  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trimStart();
    if (!inFence && (/^```/.test(trimmed) || /^~~~/.test(trimmed))) {
      inFence = true;
      fenceChar = trimmed[0];
      continue;
    }
    if (inFence && trimmed.startsWith(fenceChar.repeat(3))) {
      inFence = false;
      fenceChar = '';
      continue;
    }
    if (inFence || !lines[i].includes('[')) continue;
    // Preserva trechos em código inline (`...`) intactos
    const parts = lines[i].split(/(`+[^`]*`+)/g);
    for (let j = 0; j < parts.length; j += 2) {
      parts[j] = parts[j].replace(
        /(?:\\?\[\\?\[)([^\[\]\r\n]+?)(?:\\?\]\\?\])/g,
        (_full, inner) => {
          const cleanInner = inner.replace(/\\([_*~#|!()\-])/g, '$1');
          return `[[${cleanInner}]]`;
        },
      );
    }
    lines[i] = parts.join('');
  }
  return lines.join('\n');
}

function currentMarkdown() {
  if (sourceMode) return sourceEditor.value;
  if (!editor) return '';
  return unescapeWikilinks(editor.action(getMarkdown()));
}

function isDocEmpty(doc) {
  if (doc.childCount === 0) return true;
  if (doc.childCount > 1) return false;
  const first = doc.firstChild;
  return first.type.name === 'paragraph' && first.content.size === 0;
}

function updatePlaceholder(doc) {
  root.classList.toggle('is-empty', isDocEmpty(doc));
}

function countWordsAndChars(text) {
  const trimmed = (text || '').trim();
  const chars = trimmed.length;
  const words = trimmed ? trimmed.split(/\s+/).length : 0;
  return { words, chars };
}

function extractHeadings() {
  const headings = [];
  if (sourceMode) {
    const lines = sourceEditor.value.split('\n');
    let inFence = false;
    lines.forEach((line, lineIdx) => {
      if (/^```/.test(line.trim())) {
        inFence = !inFence;
        return;
      }
      if (inFence) return;
      const m = /^(#{1,6})\s+(.+?)\s*#*$/.exec(line);
      if (m) {
        headings.push({
          level: m[1].length,
          text: m[2].trim(),
          index: headings.length,
          line: lineIdx,
        });
      }
    });
    return headings;
  }
  if (!editor) return headings;
  editor.action((ctx) => {
    const view = ctx.get(editorViewCtx);
    view.state.doc.descendants((node, pos) => {
      if (node.type.name === 'heading') {
        const text = node.textContent.trim();
        if (text) {
          headings.push({
            level: Number(node.attrs.level) || 1,
            text,
            index: headings.length,
            pos,
          });
        }
      }
    });
  });
  return headings;
}

function emitMeta() {
  clearTimeout(metaTimer);
  metaTimer = null;
  if (!bridge || typeof bridge.updateMeta !== 'function') return;
  if (docId === null) {
    bridge.updateMeta(
      JSON.stringify({
        words: 0,
        chars: 0,
        dirty: false,
        sourceMode,
        headings: [],
      }),
    );
    return;
  }
  let plainText = '';
  if (sourceMode) {
    plainText = sourceEditor.value;
  } else if (editor) {
    editor.action((ctx) => {
      plainText = ctx.get(editorViewCtx).state.doc.textContent || '';
    });
  }
  const { words, chars } = countWordsAndChars(plainText);
  const headings = extractHeadings();
  bridge.updateMeta(
    JSON.stringify({
      words,
      chars,
      dirty,
      sourceMode,
      headings,
    }),
  );
}

function scheduleMeta() {
  clearTimeout(metaTimer);
  metaTimer = setTimeout(emitMeta, 80);
}

function sendSave() {
  clearTimeout(saveTimer);
  saveTimer = null;
  if (readOnly || !dirty || (!editor && !sourceMode) || docId === null) return;
  dirty = false;
  const md = currentMarkdown();
  if (bridge) bridge.save(docId, md);
  emitMeta();
}

function scheduleSave() {
  if (readOnly) return;
  dirty = true;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(sendSave, SAVE_DELAY_MS);
  scheduleMeta();
}

function callCommand(cmdKey, payload) {
  if (!editor || sourceMode) return false;
  return editor.action((ctx) => ctx.get(commandsCtx).call(cmdKey, payload));
}

/* ------------------------------------------------------------------ */
/* 1. Menu Slash ("/") estilo Notion                                   */
/* ------------------------------------------------------------------ */

const SLASH_ITEMS = [
  {
    id: 'h1',
    icon: 'H1',
    label: 'Heading 1',
    desc: 'Main section heading',
    keywords: 'h1 heading 1 title titulo cabecalho large grande',
    run: () => callCommand(wrapInHeadingCommand.key, 1),
  },
  {
    id: 'h2',
    icon: 'H2',
    label: 'Heading 2',
    desc: 'Medium section heading',
    keywords: 'h2 heading 2 title titulo subtitulo medium medio',
    run: () => callCommand(wrapInHeadingCommand.key, 2),
  },
  {
    id: 'h3',
    icon: 'H3',
    label: 'Heading 3',
    desc: 'Compact subheading',
    keywords: 'h3 heading 3 title titulo subtitulo small pequeno',
    run: () => callCommand(wrapInHeadingCommand.key, 3),
  },
  {
    id: 'bullet',
    icon: '•',
    label: 'Bulleted list',
    desc: 'Simple bulleted list',
    keywords: 'ul bullet list lista marcadores pontos',
    run: () => callCommand(wrapInBulletListCommand.key),
  },
  {
    id: 'ordered',
    icon: '1.',
    label: 'Numbered list',
    desc: 'Ordered list with numbers',
    keywords: 'ol ordered numbered list lista numerada numeros',
    run: () => callCommand(wrapInOrderedListCommand.key),
  },
  {
    id: 'task',
    icon: '☑',
    label: 'Task list',
    desc: 'Items with clickable checkboxes',
    keywords: 'todo task checklist checkbox tarefa lista caixa',
    run: (view) => {
      callCommand(wrapInBulletListCommand.key);
      const { state } = view;
      const $from = state.selection.$from;
      for (let d = $from.depth; d > 0; d--) {
        const node = $from.node(d);
        if (node.type.name === 'list_item') {
          const pos = $from.before(d);
          view.dispatch(
            state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, checked: false }),
          );
          break;
        }
      }
    },
  },
  {
    id: 'quote',
    icon: '❝',
    label: 'Quote',
    desc: 'Highlight a phrase or block',
    keywords: 'quote blockquote citacao bloco destaque',
    run: () => callCommand(wrapInBlockquoteCommand.key),
  },
  {
    id: 'code',
    icon: '<>',
    label: 'Code block',
    desc: 'Code with syntax highlighting',
    keywords: 'code codigo block bloco pre python js',
    run: () => callCommand(createCodeBlockCommand.key),
  },
  {
    id: 'table',
    icon: '⊞',
    label: 'Table',
    desc: 'Insert a 3×3 grid',
    keywords: 'table tabela grid grade spreadsheet planilha',
    run: () => callCommand(insertTableCommand.key, { row: 3, col: 3 }),
  },
  {
    id: 'hr',
    icon: '―',
    label: 'Divider',
    desc: 'Horizontal separator between blocks',
    keywords: 'hr divider divisor line linha separator separador',
    run: () => callCommand(insertHrCommand.key),
  },
];

let slashState = {
  open: false,
  from: 0,
  to: 0,
  items: [],
  selectedIndex: 0,
  view: null,
};

function hideSlashMenu() {
  slashState.open = false;
  slashEl.hidden = true;
}

function executeSlashItem(index) {
  const item = slashState.items[index];
  const view = slashState.view;
  if (!item || !view) return;
  const { from, to } = slashState;
  hideSlashMenu();
  view.dispatch(view.state.tr.delete(from, to));
  item.run(view);
  view.focus();
}

function renderSlashMenu(coords) {
  slashEl.innerHTML = '';
  slashState.items.forEach((item, idx) => {
    const row = document.createElement('div');
    row.className = 'slash-item' + (idx === slashState.selectedIndex ? ' is-selected' : '');
    row.innerHTML = `
      <div class="slash-icon">${item.icon}</div>
      <div class="slash-text">
        <span class="slash-label">${item.label}</span>
        <span class="slash-desc">${item.desc}</span>
      </div>
    `;
    row.addEventListener('mouseenter', () => {
      slashState.selectedIndex = idx;
      slashEl.querySelectorAll('.slash-item').forEach((el, i) => {
        el.classList.toggle('is-selected', i === idx);
      });
    });
    row.addEventListener('mousedown', (e) => {
      e.preventDefault();
      executeSlashItem(idx);
    });
    slashEl.appendChild(row);
  });

  slashEl.hidden = false;
  const menuHeight = slashEl.offsetHeight || 240;
  const menuWidth = slashEl.offsetWidth || 248;
  let top = coords.bottom + 6;
  if (top + menuHeight > window.innerHeight - 12) {
    top = Math.max(12, coords.top - menuHeight - 6);
  }
  const left = Math.min(Math.max(12, coords.left), window.innerWidth - menuWidth - 12);
  slashEl.style.top = `${top}px`;
  slashEl.style.left = `${left}px`;

  const activeEl = slashEl.querySelector('.slash-item.is-selected');
  activeEl?.scrollIntoView({ block: 'nearest' });
}

function checkSlashState(view) {
  const { state } = view;
  const { selection } = state;
  if (!selection.empty) {
    hideSlashMenu();
    return;
  }
  const $from = selection.$from;
  const parent = $from.parent;
  if (parent.type.name !== 'paragraph') {
    hideSlashMenu();
    return;
  }
  const textBefore = parent.textBetween(0, $from.parentOffset, '\n', '\0');
  const match = /(?:^|\s)\/([a-zA-Z0-9À-ÿ_-]*)$/.exec(textBefore);
  if (!match || $from.parentOffset !== parent.content.size) {
    hideSlashMenu();
    return;
  }
  const query = match[1].toLowerCase();
  const slashOffsetInParent = textBefore.lastIndexOf('/');
  const blockStart = $from.start();
  const from = blockStart + slashOffsetInParent;
  const to = selection.from;

  const filtered = SLASH_ITEMS.filter(
    (it) =>
      !query ||
      it.label.toLowerCase().includes(query) ||
      it.desc.toLowerCase().includes(query) ||
      it.keywords.toLowerCase().includes(query),
  );
  if (filtered.length === 0) {
    hideSlashMenu();
    return;
  }

  slashState.open = true;
  slashState.from = from;
  slashState.to = to;
  slashState.items = filtered;
  slashState.selectedIndex = Math.min(slashState.selectedIndex, filtered.length - 1);
  slashState.view = view;
  renderSlashMenu(view.coordsAtPos(from));
}

const slashMenuPlugin = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-slash-menu'),
      props: {
        handleKeyDown(view, event) {
          if (!slashState.open) return false;
          if (event.key === 'ArrowDown') {
            event.preventDefault();
            slashState.selectedIndex =
              (slashState.selectedIndex + 1) % slashState.items.length;
            renderSlashMenu(view.coordsAtPos(slashState.from));
            return true;
          }
          if (event.key === 'ArrowUp') {
            event.preventDefault();
            slashState.selectedIndex =
              (slashState.selectedIndex - 1 + slashState.items.length) %
              slashState.items.length;
            renderSlashMenu(view.coordsAtPos(slashState.from));
            return true;
          }
          if (event.key === 'Enter' || event.key === 'Tab') {
            event.preventDefault();
            executeSlashItem(slashState.selectedIndex);
            return true;
          }
          if (event.key === 'Escape') {
            event.preventDefault();
            hideSlashMenu();
            return true;
          }
          return false;
        },
      },
      view: () => ({
        update: (view) => checkSlashState(view),
        destroy: () => hideSlashMenu(),
      }),
    }),
);

/* ------------------------------------------------------------------ */
/* 2. Toolbar flutuante de seleção (Bubble Tooltip) + Atalhos          */
/* ------------------------------------------------------------------ */

let activeToolbarView = null;
let editingLink = false;

function hasMarkInSelection(state, markName) {
  const markType = state.schema.marks[markName];
  if (!markType) return false;
  const { from, to, empty } = state.selection;
  if (empty) return Boolean(markType.isInSet(state.storedMarks || state.selection.$from.marks()));
  return state.doc.rangeHasMark(from, to, markType);
}

function getLinkInSelection(state) {
  const linkType = state.schema.marks.link;
  if (!linkType) return null;
  const { from, to } = state.selection;
  let foundHref = null;
  state.doc.nodesBetween(from, to, (node) => {
    const mark = linkType.isInSet(node.marks);
    if (mark) foundHref = mark.attrs.href;
  });
  return foundHref;
}

function hideSelectionToolbar() {
  editingLink = false;
  toolbarLinkBox.hidden = true;
  toolbarButtonsEl.hidden = false;
  toolbarEl.hidden = true;
}

function positionSelectionToolbar(view) {
  const { selection } = view.state;
  const start = view.coordsAtPos(selection.from);
  const end = view.coordsAtPos(selection.to);
  const rect = toolbarEl.getBoundingClientRect();
  const top = Math.max(8, Math.min(start.top, end.top) - rect.height - 8);
  const centerX = (start.left + end.right) / 2;
  const left = Math.min(
    Math.max(12, centerX - rect.width / 2),
    window.innerWidth - rect.width - 12,
  );
  toolbarEl.style.top = `${top}px`;
  toolbarEl.style.left = `${left}px`;
}

function openLinkEditor(view) {
  activeToolbarView = view;
  const { state } = view;
  const { selection } = state;
  if (selection.empty || selection.$from.parent.type.name === 'code_block') return false;
  const existing = getLinkInSelection(state) || '';
  editingLink = true;
  toolbarButtonsEl.hidden = true;
  toolbarLinkBox.hidden = false;
  toolbarLinkRemove.hidden = !existing;
  toolbarEl.hidden = false;
  toolbarLinkInput.value = existing;
  positionSelectionToolbar(view);
  setTimeout(() => {
    toolbarLinkInput.focus();
    toolbarLinkInput.select();
  }, 0);
  return true;
}

let lastFormatStateJson = '';

function computeFormatState(view) {
  if (!view || !view.state) {
    return {
      bold: false,
      italic: false,
      underline: false,
      strike: false,
      block: 'paragraph',
      list: '',
      align: 'left',
    };
  }
  const { state } = view;
  const { $from } = state.selection;
  let block = 'paragraph';
  if ($from.parent.type.name === 'heading') {
    const lvl = Number($from.parent.attrs.level) || 1;
    if (lvl >= 1 && lvl <= 3) block = `h${lvl}`;
  }

  let list = '';
  let align = 'left';
  for (let d = $from.depth; d > 0; d--) {
    const node = $from.node(d);
    const name = node.type.name;
    if (!list) {
      if (name === 'list_item' && node.attrs.checked != null) {
        list = 'task_list';
      } else if (name === 'bullet_list') {
        list = 'bullet_list';
      } else if (name === 'ordered_list') {
        list = 'ordered_list';
      }
    }
    if (align === 'left' && name === 'align_block') {
      align = node.attrs.align || 'center';
    }
  }

  return {
    bold: hasMarkInSelection(state, 'strong'),
    italic: hasMarkInSelection(state, 'emphasis'),
    underline: hasMarkInSelection(state, 'underline'),
    strike: hasMarkInSelection(state, 'strike_through'),
    block,
    list,
    align,
  };
}

function emitFormatState(view) {
  if (!bridge || typeof bridge.updateFormatState !== 'function') return;
  const json = JSON.stringify(computeFormatState(view));
  if (json === lastFormatStateJson) return;
  lastFormatStateJson = json;
  bridge.updateFormatState(json);
}

function updateSelectionToolbar(view) {
  activeToolbarView = view;
  emitFormatState(view);
  if (readOnly) {
    hideSelectionToolbar();
    return;
  }
  if (editingLink) {
    positionSelectionToolbar(view);
    return;
  }
  const { state } = view;
  const { selection } = state;
  if (
    selection.empty ||
    !(selection instanceof TextSelection) ||
    selection.$from.parent.type.name === 'code_block'
  ) {
    hideSelectionToolbar();
    return;
  }

  const markMap = {
    strong: hasMarkInSelection(state, 'strong'),
    emphasis: hasMarkInSelection(state, 'emphasis'),
    strikethrough: hasMarkInSelection(state, 'strike_through'),
    highlight: hasMarkInSelection(state, 'highlight'),
    code: hasMarkInSelection(state, 'inlineCode'),
    link: hasMarkInSelection(state, 'link'),
  };
  toolbarButtonsEl.querySelectorAll('button[data-cmd]').forEach((btn) => {
    btn.classList.toggle('is-active', Boolean(markMap[btn.dataset.cmd]));
  });

  toolbarLinkBox.hidden = true;
  toolbarButtonsEl.hidden = false;
  toolbarEl.hidden = false;
  positionSelectionToolbar(view);
}

function normalizeLinkHref(raw) {
  if (!raw) return '';
  const cleaned = raw.replace(/[\u0000-\u001F\u007F\s]+/g, '').toLowerCase();
  if (/^(javascript|data|vbscript):/.test(cleaned)) return '';
  if (/^(https?:\/\/|mailto:|\/|#|\.\.?\/)/i.test(raw)) return raw;
  if (/\.md(#.*)?$/i.test(raw) || !raw.includes('.')) return raw;
  return `https://${raw}`;
}

function applyToolbarLink() {
  const view = activeToolbarView;
  if (!view) return;
  const raw = toolbarLinkInput.value.trim();
  const { state } = view;
  const linkType = state.schema.marks.link;
  const { from, to } = state.selection;
  if (linkType && from !== to) {
    let tr = state.tr.removeMark(from, to, linkType);
    if (raw) {
      const href = normalizeLinkHref(raw);
      if (href) {
        tr = tr.addMark(from, to, linkType.create({ href }));
      }
    }
    view.dispatch(tr);
  }
  editingLink = false;
  updateSelectionToolbar(view);
  view.focus();
}

function removeToolbarLink() {
  const view = activeToolbarView;
  if (!view) return;
  const { state } = view;
  const linkType = state.schema.marks.link;
  if (linkType && state.selection.from !== state.selection.to) {
    view.dispatch(state.tr.removeMark(state.selection.from, state.selection.to, linkType));
  }
  editingLink = false;
  updateSelectionToolbar(view);
  view.focus();
}

function getSelectedPlainText() {
  if (sourceMode) {
    const start = sourceEditor.selectionStart || 0;
    const end = sourceEditor.selectionEnd || 0;
    if (end > start) {
      return sourceEditor.value.slice(start, end).trim();
    }
    return '';
  }
  if (editor) {
    let text = '';
    try {
      editor.action((ctx) => {
        const { state } = ctx.get(editorViewCtx);
        const { from, to, empty } = state.selection;
        if (!empty) {
          text = state.doc.textBetween(from, to, '\n').trim();
        }
      });
    } catch (_err) {
      text = '';
    }
    if (text) return text;
  }
  const winSel = window.getSelection ? window.getSelection() : null;
  return winSel ? String(winSel.toString() || '').trim() : '';
}

toolbarButtonsEl.addEventListener('mousedown', (event) => {
  const btn = event.target.closest('button[data-cmd]');
  if (!btn || !activeToolbarView) return;
  event.preventDefault();
  const cmd = btn.dataset.cmd;
  if (cmd === 'strong') callCommand(toggleStrongCommand.key);
  else if (cmd === 'emphasis') callCommand(toggleEmphasisCommand.key);
  else if (cmd === 'strikethrough') callCommand(toggleStrikethroughCommand.key);
  else if (cmd === 'highlight') callCommand(toggleHighlightCommand.key);
  else if (cmd === 'code') callCommand(toggleInlineCodeCommand.key);
  else if (cmd === 'link') {
    openLinkEditor(activeToolbarView);
    return;
  } else if (cmd === 'flashcard') {
    const selectedText = getSelectedPlainText();
    if (bridge && typeof bridge.createFlashcard === 'function') {
      bridge.createFlashcard(selectedText);
    }
    hideSelectionToolbar();
    return;
  }
  updateSelectionToolbar(activeToolbarView);
});

toolbarLinkApply.addEventListener('mousedown', (event) => {
  event.preventDefault();
  applyToolbarLink();
});

toolbarLinkRemove.addEventListener('mousedown', (event) => {
  event.preventDefault();
  removeToolbarLink();
});

toolbarLinkInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    event.preventDefault();
    applyToolbarLink();
  } else if (event.key === 'Escape') {
    event.preventDefault();
    editingLink = false;
    if (activeToolbarView) {
      updateSelectionToolbar(activeToolbarView);
      activeToolbarView.focus();
    }
  }
});

const selectionToolbarPlugin = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-selection-toolbar'),
      props: {
        handleKeyDown(view, event) {
          if (!(event.ctrlKey || event.metaKey) || event.altKey) {
            return false;
          }
          const key = event.key.toLowerCase();
          if (event.shiftKey) {
            if (key === 'h') {
              event.preventDefault();
              callCommand(toggleHighlightCommand.key);
              updateSelectionToolbar(view);
              return true;
            }
            return false;
          }
          if (key === 'u') {
            event.preventDefault();
            callCommand(toggleUnderlineCommand.key);
            updateSelectionToolbar(view);
            return true;
          }
          if (key === 'e') {
            event.preventDefault();
            callCommand(toggleInlineCodeCommand.key);
            updateSelectionToolbar(view);
            return true;
          }
          if (key === 'k') {
            if (openLinkEditor(view)) {
              event.preventDefault();
              return true;
            }
          }
          return false;
        },
      },
      view: () => ({
        update: (view) => updateSelectionToolbar(view),
        destroy: () => hideSelectionToolbar(),
      }),
    }),
);

/* ------------------------------------------------------------------ */
/* 3. Syntax Highlighting com cache + Controles de bloco de código     */
/* ------------------------------------------------------------------ */

const MAX_HL_CACHE = 300;
const highlightCache = new Map();

function collectHighlightNodes(node, relOffset, out, activeScope) {
  if (typeof node === 'string') {
    if (activeScope && node.length > 0) {
      const cls = 'hljs-' + activeScope.split('.')[0];
      out.push({ relFrom: relOffset, relTo: relOffset + node.length, cls });
    }
    return relOffset + node.length;
  }
  const scope = node.scope || activeScope;
  let pos = relOffset;
  if (Array.isArray(node.children)) {
    for (const child of node.children) {
      pos = collectHighlightNodes(child, pos, out, scope);
    }
  }
  return pos;
}

function getCachedHighlight(code, rawLang) {
  const key = `${rawLang}\0${code}`;
  const cached = highlightCache.get(key);
  if (cached) return cached;

  let detectedLang = rawLang;
  const tokens = [];
  if (!PLAIN_LANGS.has(rawLang)) {
    const hasLang = rawLang && hljs.getLanguage(rawLang);
    try {
      const result = hasLang
        ? hljs.highlight(code, { language: rawLang, ignoreIllegals: true })
        : hljs.highlightAuto(code);
      if (!rawLang && result.language) {
        detectedLang = result.language;
      }
      const rootNode = result._emitter?.rootNode;
      if (rootNode) {
        collectHighlightNodes(rootNode, 0, tokens, null);
      }
    } catch (_err) {
      // Ignora erros de tokenização
    }
  }

  const entry = { detectedLang, tokens };
  if (highlightCache.size >= MAX_HL_CACHE) {
    const oldestKey = highlightCache.keys().next().value;
    highlightCache.delete(oldestKey);
  }
  highlightCache.set(key, entry);
  return entry;
}

function buildCodeDecorations(doc) {
  const decos = [];
  doc.descendants((node, pos) => {
    if (node.type.name !== 'code_block') return;
    const code = node.textContent;
    const rawLang = (node.attrs.language || '').trim().toLowerCase();
    if (!code) {
      if (rawLang) {
        decos.push(
          Decoration.node(pos, pos + node.nodeSize, { 'data-lang': rawLang }),
        );
      }
      return;
    }
    const { detectedLang, tokens } = getCachedHighlight(code, rawLang);
    if (detectedLang) {
      decos.push(
        Decoration.node(pos, pos + node.nodeSize, { 'data-lang': detectedLang }),
      );
    }
    const baseOffset = pos + 1;
    for (const tok of tokens) {
      decos.push(
        Decoration.inline(baseOffset + tok.relFrom, baseOffset + tok.relTo, {
          class: tok.cls,
        }),
      );
    }
  });
  return DecorationSet.create(doc, decos);
}

function rangeTouchesCodeBlock(doc, from, to) {
  let touched = false;
  const maxPos = doc.content.size;
  const safeFrom = Math.max(0, Math.min(from, maxPos));
  const safeTo = Math.max(safeFrom, Math.min(to, maxPos));
  const $from = doc.resolve(safeFrom);
  for (let d = $from.depth; d > 0; d--) {
    if ($from.node(d).type.name === 'code_block') {
      return true;
    }
  }
  doc.nodesBetween(safeFrom, safeTo, (node) => {
    if (touched) return false;
    if (node.type.name === 'code_block') {
      touched = true;
      return false;
    }
    return true;
  });
  return touched;
}

function transactionAffectsCodeBlock(tr, oldDoc, newDoc) {
  for (let i = 0; i < tr.steps.length; i++) {
    const step = tr.steps[i];
    const stepMap = tr.mapping.maps[i];
    const docBefore = tr.docs[i] || oldDoc;
    const docAfter = i + 1 < tr.docs.length ? tr.docs[i + 1] : newDoc;
    let affected = false;
    stepMap.forEach((oldStart, oldEnd, newStart, newEnd) => {
      if (affected) return;
      if (
        rangeTouchesCodeBlock(docBefore, oldStart, oldEnd) ||
        rangeTouchesCodeBlock(docAfter, newStart, newEnd)
      ) {
        affected = true;
      }
    });
    if (!affected && typeof step.pos === 'number') {
      if (
        rangeTouchesCodeBlock(docBefore, step.pos, step.pos + 1) ||
        rangeTouchesCodeBlock(docAfter, step.pos, step.pos + 1)
      ) {
        affected = true;
      }
    }
    if (affected) return true;
  }
  return false;
}

const codeHighlightKey = new PluginKey('notas-code-highlight');
const codeHighlightPlugin = $prose(
  () =>
    new Plugin({
      key: codeHighlightKey,
      state: {
        init: (_, { doc }) => buildCodeDecorations(doc),
        apply: (tr, old, oldState, newState) => {
          if (!tr.docChanged) return old;
          if (!transactionAffectsCodeBlock(tr, oldState.doc, newState.doc)) {
            return old.map(tr.mapping, newState.doc);
          }
          return buildCodeDecorations(newState.doc);
        },
      },
      props: {
        decorations(state) {
          return codeHighlightKey.getState(state);
        },
      },
    }),
);

// Controles interativos no bloco de código ativo ou sob o mouse
let activeCodeBlock = {
  view: null,
  pos: null,
  preEl: null,
  hoveredPre: null,
};
let copyResetTimer = null;

function clearCodePreHighlight() {
  root.querySelectorAll('pre.has-code-toolbar').forEach((el) => {
    el.classList.remove('has-code-toolbar');
  });
}

function hideCodeToolbar() {
  clearCodePreHighlight();
  activeCodeBlock.pos = null;
  activeCodeBlock.preEl = null;
  codeToolbarEl.hidden = true;
}

function findCodeBlockAtSelection(state) {
  const { $from } = state.selection;
  for (let d = $from.depth; d > 0; d--) {
    const node = $from.node(d);
    if (node.type.name === 'code_block') {
      return { node, pos: $from.before(d) };
    }
  }
  return null;
}

function findCodeBlockFromPre(view, preEl) {
  if (!preEl || !view.dom.contains(preEl)) return null;
  try {
    const innerPos = view.posAtDOM(preEl, 0);
    const $pos = view.state.doc.resolve(innerPos);
    for (let d = $pos.depth; d > 0; d--) {
      const node = $pos.node(d);
      if (node.type.name === 'code_block') {
        return { node, pos: $pos.before(d) };
      }
    }
  } catch (_err) {
    return null;
  }
  return null;
}

function positionCodeToolbar() {
  const preEl = activeCodeBlock.preEl;
  if (!preEl || !document.body.contains(preEl)) {
    hideCodeToolbar();
    return;
  }
  const rect = preEl.getBoundingClientRect();
  if (rect.bottom < 20 || rect.top > window.innerHeight - 20) {
    codeToolbarEl.hidden = true;
    return;
  }
  codeToolbarEl.hidden = false;
  const tbRect = codeToolbarEl.getBoundingClientRect();
  const top = Math.max(8, rect.top + 6);
  const left = Math.max(12, rect.right - (tbRect.width || 135) - 8);
  codeToolbarEl.style.top = `${top}px`;
  codeToolbarEl.style.left = `${left}px`;
}

function updateCodeToolbar(view) {
  activeCodeBlock.view = view;
  if (sourceMode) {
    hideCodeToolbar();
    return;
  }
  let target = findCodeBlockAtSelection(view.state);
  let preEl = null;
  if (target) {
    const dom = view.nodeDOM(target.pos);
    preEl = dom instanceof HTMLElement ? (dom.tagName === 'PRE' ? dom : dom.closest('pre')) : null;
  } else if (activeCodeBlock.hoveredPre) {
    target = findCodeBlockFromPre(view, activeCodeBlock.hoveredPre);
    preEl = activeCodeBlock.hoveredPre;
  }

  if (!target || !preEl) {
    hideCodeToolbar();
    return;
  }

  clearCodePreHighlight();
  preEl.classList.add('has-code-toolbar');
  activeCodeBlock.pos = target.pos;
  activeCodeBlock.preEl = preEl;

  const rawLang = (target.node.attrs.language || '').trim().toLowerCase();
  const normalized = LANG_ALIASES[rawLang] || rawLang;
  if (document.activeElement !== codeLangSelect) {
    const hasOption = Array.from(codeLangSelect.options).some((o) => o.value === normalized);
    codeLangSelect.value = hasOption ? normalized : '';
  }
  positionCodeToolbar();
}

codeLangSelect.addEventListener('change', () => {
  const { view, pos } = activeCodeBlock;
  if (!view || pos == null) return;
  const node = view.state.doc.nodeAt(pos);
  if (!node || node.type.name !== 'code_block') return;
  const language = codeLangSelect.value;
  view.dispatch(
    view.state.tr.setNodeMarkup(pos, undefined, {
      ...node.attrs,
      language,
    }),
  );
  view.focus();
});

codeCopyBtn.addEventListener('mousedown', (event) => {
  event.preventDefault();
  const { view, pos } = activeCodeBlock;
  if (!view || pos == null) return;
  const node = view.state.doc.nodeAt(pos);
  if (!node) return;
  const text = node.textContent || '';
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).catch(() => {});
  } else {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  codeCopyBtn.textContent = 'Copiado!';
  clearTimeout(copyResetTimer);
  copyResetTimer = setTimeout(() => {
    codeCopyBtn.textContent = 'Copiar';
  }, 1200);
});

root.addEventListener('mousemove', (event) => {
  if (!activeCodeBlock.view || sourceMode) return;
  const pre = event.target.closest?.('pre');
  if (pre !== activeCodeBlock.hoveredPre) {
    activeCodeBlock.hoveredPre = pre;
    updateCodeToolbar(activeCodeBlock.view);
  }
});

/* ------------------------------------------------------------------ */
/* 4. Toolbar flutuante para manipulação de Tabelas GFM                */
/* ------------------------------------------------------------------ */

let activeTableView = null;
let activeTableEl = null;

function hideTableToolbar() {
  activeTableEl = null;
  tableToolbarEl.hidden = true;
}

function positionTableToolbar() {
  if (!activeTableEl || !document.body.contains(activeTableEl)) {
    hideTableToolbar();
    return;
  }
  const rect = activeTableEl.getBoundingClientRect();
  if (rect.bottom < 30 || rect.top > window.innerHeight - 20) {
    tableToolbarEl.hidden = true;
    return;
  }
  tableToolbarEl.hidden = false;
  const tbRect = tableToolbarEl.getBoundingClientRect();
  let top = rect.top - (tbRect.height || 30) - 6;
  if (top < 8) {
    top = Math.min(window.innerHeight - (tbRect.height || 30) - 8, rect.bottom + 6);
  }
  const left = Math.min(
    Math.max(12, rect.left),
    window.innerWidth - (tbRect.width || 380) - 12,
  );
  tableToolbarEl.style.top = `${top}px`;
  tableToolbarEl.style.left = `${left}px`;
}

function updateTableToolbar(view) {
  activeTableView = view;
  if (sourceMode || !isInTable(view.state)) {
    hideTableToolbar();
    return;
  }
  const tableInfo = findTable(view.state.selection.$from);
  if (!tableInfo) {
    hideTableToolbar();
    return;
  }
  const dom = view.nodeDOM(tableInfo.pos);
  const tableEl =
    dom instanceof HTMLElement
      ? dom.tagName === 'TABLE'
        ? dom
        : dom.querySelector('table') || dom.closest('table')
      : null;
  if (!tableEl) {
    hideTableToolbar();
    return;
  }
  activeTableEl = tableEl;
  positionTableToolbar();
}

function setColumnAlignment(view, alignment) {
  const { state } = view;
  if (!isInTable(state)) return;
  const rect = selectedRect(state);
  const cols = [];
  for (let c = rect.left; c < rect.right; c++) cols.push(c);
  const cells = getCellsInCol(cols, state.selection);
  if (!cells || cells.length === 0) return;
  let tr = state.tr;
  for (const cell of cells) {
    tr = tr.setNodeMarkup(cell.pos, undefined, {
      ...cell.node.attrs,
      alignment,
    });
  }
  view.dispatch(tr);
}

tableToolbarEl.addEventListener('mousedown', (event) => {
  const btn = event.target.closest('button[data-table-cmd]');
  if (!btn || !activeTableView || !editor) return;
  event.preventDefault();
  const view = activeTableView;
  const { state } = view;
  if (!isInTable(state)) return;

  const cmd = btn.dataset.tableCmd;
  const rect = selectedRect(state);

  if (cmd === 'row-before') {
    if (rect.top === 0) {
      // A linha 0 é o cabeçalho (table_header_row); insere logo abaixo dele (linha 1)
      editor.action((ctx) => {
        view.dispatch(addRowWithAlignment(ctx, view.state.tr, rect, 1));
      });
    } else {
      callCommand(addRowBeforeCommand.key);
    }
  } else if (cmd === 'row-after') {
    callCommand(addRowAfterCommand.key);
  } else if (cmd === 'col-before') {
    callCommand(addColBeforeCommand.key);
  } else if (cmd === 'col-after') {
    callCommand(addColAfterCommand.key);
  } else if (cmd === 'align-left') {
    setColumnAlignment(view, 'left');
  } else if (cmd === 'align-center') {
    setColumnAlignment(view, 'center');
  } else if (cmd === 'align-right') {
    setColumnAlignment(view, 'right');
  } else if (cmd === 'del-row') {
    if (rect.top === 0) {
      // Não permite remover a linha de cabeçalho obrigatória do GFM
      return;
    }
    if (rect.map.height <= 2) {
      deleteTable(view.state, view.dispatch);
    } else {
      deleteRow(view.state, view.dispatch);
    }
  } else if (cmd === 'del-col') {
    if (rect.map.width <= 1) {
      deleteTable(view.state, view.dispatch);
    } else {
      deleteColumn(view.state, view.dispatch);
    }
  } else if (cmd === 'del-table') {
    deleteTable(view.state, view.dispatch);
  }

  updateTableToolbar(view);
  view.focus();
});

const blockToolbarsPlugin = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-block-toolbars'),
      view: () => ({
        update: (view) => {
          updateCodeToolbar(view);
          updateTableToolbar(view);
        },
        destroy: () => {
          hideCodeToolbar();
          hideTableToolbar();
        },
      }),
    }),
);

/* ------------------------------------------------------------------ */
/* 5. Colar e arrastar imagens (Ctrl+V / Drag & Drop -> assets/)       */
/* ------------------------------------------------------------------ */

function extractImageFiles(dataTransfer) {
  if (!dataTransfer) return [];
  const files = [];
  if (dataTransfer.items) {
    for (const item of dataTransfer.items) {
      if (item.kind === 'file' && item.type.startsWith('image/')) {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
  } else if (dataTransfer.files) {
    for (const f of dataTransfer.files) {
      if (f.type.startsWith('image/')) files.push(f);
    }
  }
  return files;
}

function sendImageToPython(file) {
  const reader = new FileReader();
  reader.onload = () => {
    if (bridge && typeof bridge.saveImage === 'function') {
      bridge.saveImage(reader.result, file.name || 'image.png');
    }
  };
  reader.readAsDataURL(file);
}

const imagePasteDropPlugin = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-image-paste-drop'),
      props: {
        handlePaste(_view, event) {
          if (readOnly) return false;
          const images = extractImageFiles(event.clipboardData);
          if (images.length === 0) return false;
          event.preventDefault();
          images.forEach(sendImageToPython);
          return true;
        },
        handleDrop(_view, event) {
          if (readOnly) return false;
          const images = extractImageFiles(event.dataTransfer);
          if (images.length === 0) return false;
          event.preventDefault();
          images.forEach(sendImageToPython);
          return true;
        },
      },
    }),
);

/* ------------------------------------------------------------------ */
/* Outros plugins ProseMirror (auto-save, checkboxes, links)           */
/* ------------------------------------------------------------------ */

// Observa mudanças no documento -> auto-save com debounce + placeholder + metadados.
const changeWatcher = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-change-watcher'),
      view: (view) => {
        updatePlaceholder(view.state.doc);
        return {
          update: (v, prevState) => {
            if (v.state.doc.eq(prevState.doc)) return;
            updatePlaceholder(v.state.doc);
            scheduleSave();
          },
        };
      },
    }),
);

// Clique restrito à caixinha "::before" de itens de tarefa (- [ ] / - [x]).
const taskToggle = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-task-toggle'),
      props: {
        handleDOMEvents: {
          mousedown: (view, event) => {
            if (readOnly) return false;
            const li = event.target.closest?.('li[data-item-type="task"]');
            if (!li || !view.dom.contains(li)) return false;
            const rect = li.getBoundingClientRect();
            const offsetLeft = rect.left - event.clientX;
            const offsetTop = event.clientY - rect.top;
            // Restringe o clique exatamente à área horizontal e vertical do checkbox ::before
            if (offsetLeft < 2 || offsetLeft > 34 || offsetTop < 0 || offsetTop > 32) {
              return false;
            }
            const inner = view.posAtDOM(li, 0);
            const $pos = view.state.doc.resolve(inner);
            for (let d = $pos.depth; d > 0; d--) {
              const node = $pos.node(d);
              if (node.type.name === 'list_item' && node.attrs.checked != null) {
                const pos = $pos.before(d);
                view.dispatch(
                  view.state.tr.setNodeMarkup(pos, undefined, {
                    ...node.attrs,
                    checked: !node.attrs.checked,
                  }),
                );
                event.preventDefault();
                return true;
              }
            }
            return false;
          },
        },
      },
    }),
);

// Ctrl/Cmd + clique em links abre nota interna (.md) ou navegador do sistema.
const linkOpener = $prose(
  () =>
    new Plugin({
      key: new PluginKey('notas-link-opener'),
      props: {
        handleDOMEvents: {
          click: (_view, event) => {
            const a = event.target.closest?.('a[href]');
            if (!a || !(event.ctrlKey || event.metaKey)) return false;
            event.preventDefault();
            if (bridge) bridge.openLink(a.getAttribute('href'));
            return true;
          },
        },
      },
    }),
);

/* ------------------------------------------------------------------ */
/* Modo Código-Fonte (Markdown puro — Ctrl+/)                          */
/* ------------------------------------------------------------------ */

function resizeSourceEditor() {
  if (sourceEditor.hidden) return;
  sourceEditor.style.height = 'auto';
  sourceEditor.style.height = `${Math.max(sourceEditor.scrollHeight + 24, 480)}px`;
}

sourceEditor.addEventListener('input', () => {
  if (readOnly) return;
  resizeSourceEditor();
  scheduleSave();
});

sourceEditor.addEventListener('keydown', (event) => {
  if (readOnly) return;
  if (event.key === 'Tab' && !event.ctrlKey && !event.metaKey) {
    event.preventDefault();
    const start = sourceEditor.selectionStart;
    const end = sourceEditor.selectionEnd;
    sourceEditor.setRangeText('  ', start, end, 'end');
    resizeSourceEditor();
    scheduleSave();
  }
});

/* ------------------------------------------------------------------ */
/* Criação / destruição do editor                                      */
/* ------------------------------------------------------------------ */

async function createEditor(markdown, editable) {
  const instance = await Editor.make()
    .config((ctx) => {
      ctx.set(rootCtx, root);
      ctx.set(defaultValueCtx, normalizeAlignDivMarkdown(markdown));
      ctx.update(editorViewOptionsCtx, (prev) => ({
        ...prev,
        editable: () => !readOnly && editable,
        attributes: { spellcheck: 'false', class: 'notas-prose' },
      }));
      ctx.update(remarkStringifyOptionsCtx, (prev) => ({
        ...prev,
        bullet: '-',
        emphasis: '*',
        strong: '*',
        rule: '-',
        fence: '`',
        fences: true,
        listItemIndent: 'one',
        incrementListMarker: true,
      }));
    })
    .use(commonmarkPure)
    .use(gfm)
    .use(highlightPlugin)
    .use(formattingPlugin)
    .use(history)
    .use(clipboard)
    .use(indent)
    .use(trailing)
    .use(cursor)
    .use(changeWatcher)
    .use(taskToggle)
    .use(linkOpener)
    .use(slashMenuPlugin)
    .use(
      createWikilinksPlugin({
        onOpenLink: (href) => {
          if (bridge && typeof bridge.openLink === 'function') {
            bridge.openLink(href);
          }
        },
        onOpenTag: (tag) => {
          if (bridge && typeof bridge.openTag === 'function') {
            bridge.openTag(tag);
          }
        },
        isReadOnly: () => readOnly,
      }),
    )
    .use(selectionToolbarPlugin)
    .use(codeHighlightPlugin)
    .use(blockToolbarsPlugin)
    .use(imagePasteDropPlugin)
    .create();
  return instance;
}

async function destroyEditor() {
  clearTimeout(saveTimer);
  saveTimer = null;
  hideWikilinkMenu();
  dirty = false;
  hideSlashMenu();
  hideSelectionToolbar();
  hideCodeToolbar();
  hideTableToolbar();
  if (editor) {
    const old = editor;
    editor = null;
    await old.destroy();
  }
  root.innerHTML = '';
}

/* ------------------------------------------------------------------ */
/* API pública usada pelo Python                                       */
/* ------------------------------------------------------------------ */

window.editorAPI = {
  /** Abre um documento. O histórico de desfazer é reiniciado. */
  async load(id, markdown, focus = false, preserveScroll = false) {
    const token = ++loadToken;
    const savedScrollX = preserveScroll ? window.scrollX : 0;
    const savedScrollY = preserveScroll ? window.scrollY : 0;
    const wasDirty = dirty;
    await destroyEditor();
    if (token !== loadToken) return;
    docId = id;
    emptyState.hidden = true;
    const text = markdown || '';

    if (sourceMode) {
      root.hidden = true;
      sourceEditor.hidden = false;
      sourceEditor.readOnly = readOnly;
      sourceEditor.value = text;
      resizeSourceEditor();
      dirty = false;
      window.scrollTo(savedScrollX, savedScrollY);
      emitMeta();
      if (focus) sourceEditor.focus();
      return;
    }

    sourceEditor.hidden = true;
    root.hidden = false;
    const instance = await createEditor(text, !readOnly);
    if (token !== loadToken) {
      await instance.destroy();
      return;
    }
    editor = instance;
    dirty = Boolean(wasDirty && false);
    window.scrollTo(savedScrollX, savedScrollY);
    emitMeta();
    if (focus) this.focus();
  },

  /** Alterna o modo somente leitura sem recarregar o documento nem roubar foco. */
  setReadOnly(enabled) {
    readOnly = Boolean(enabled);
    sourceEditor.readOnly = readOnly;
    if (readOnly) {
      clearTimeout(saveTimer);
      saveTimer = null;
      dirty = false;
      hideSlashMenu();
      hideSelectionToolbar();
      hideTableToolbar();
    }
    if (editor && !sourceMode) {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        view.setProps({ editable: () => !readOnly });
      });
    }
    emitMeta();
  },

  /** Mostra o estado vazio (nenhuma nota aberta). */
  async showEmpty(message) {
    ++loadToken;
    await destroyEditor();
    docId = null;
    root.hidden = true;
    sourceEditor.hidden = true;
    emptyState.hidden = false;
    if (message) emptyState.querySelector('.message').textContent = message;
    emitMeta();
  },

  /**
   * Envia imediatamente alterações pendentes. Retorna {id, markdown} se havia
   * algo não salvo, ou null. Usado ao trocar de nota e ao fechar o app.
   */
  flush() {
    clearTimeout(saveTimer);
    saveTimer = null;
    if (readOnly) {
      dirty = false;
      return null;
    }
    if (editor && !sourceMode) {
      editor.action((ctx) => ctx.get(editorViewCtx).domObserver?.flush());
    }
    if (!dirty || (!editor && !sourceMode) || docId === null) return null;
    dirty = false;
    const md = currentMarkdown();
    emitMeta();
    return { id: docId, markdown: md };
  },

  /** Alterna ou define o Modo Código-Fonte (Markdown puro). */
  async setSourceMode(enabled) {
    const next = Boolean(enabled);
    if (next === sourceMode || docId === null) return;
    const token = ++loadToken;
    const wasDirty = dirty;
    const md = currentMarkdown();

    const docEl = document.documentElement;
    const maxScrollBefore = Math.max(0, docEl.scrollHeight - window.innerHeight);
    const scrollRatio =
      maxScrollBefore > 0 ? Math.max(0, Math.min(1, window.scrollY / maxScrollBefore)) : 0;

    let cursorRatio = 0;
    let anchorText = '';
    if (next) {
      // Visual -> Fonte: captura posição aproximada do cursor e texto do bloco atual
      if (editor) {
        try {
          editor.action((ctx) => {
            const view = ctx.get(editorViewCtx);
            const { doc, selection } = view.state;
            const docSize = Math.max(1, doc.content.size);
            cursorRatio = Math.max(0, Math.min(1, selection.from / docSize));
            const parent = selection.$from.parent;
            if (parent && parent.isTextblock) {
              anchorText = parent.textContent.trim().slice(0, 60);
            }
          });
        } catch (_err) {
          cursorRatio = 0;
        }
      }
    } else {
      // Fonte -> Visual: captura offset proporcional e texto da linha atual
      const srcOffset = Math.max(0, Math.min(md.length, sourceEditor.selectionStart || 0));
      cursorRatio = md.length > 0 ? srcOffset / md.length : 0;
      const lineStart = md.lastIndexOf('\n', Math.max(0, srcOffset - 1)) + 1;
      const rawLineEnd = md.indexOf('\n', srcOffset);
      const lineEnd = rawLineEnd === -1 ? md.length : rawLineEnd;
      anchorText = md
        .slice(lineStart, lineEnd)
        .replace(/^\s*(?:[#>*+-]|\d+\.)+\s*/, '')
        .trim()
        .slice(0, 60);
    }

    const restoreScroll = () => {
      const apply = () => {
        const maxAfter = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
        window.scrollTo(0, Math.round(maxAfter * scrollRatio));
      };
      apply();
      requestAnimationFrame(apply);
    };

    sourceMode = next;

    hideSlashMenu();
    hideWikilinkMenu();
    hideSelectionToolbar();
    hideCodeToolbar();
    hideTableToolbar();

    if (sourceMode) {
      if (editor) {
        const old = editor;
        editor = null;
        await old.destroy();
      }
      if (token !== loadToken) return;
      root.innerHTML = '';
      root.hidden = true;
      sourceEditor.hidden = false;
      sourceEditor.readOnly = readOnly;
      sourceEditor.value = md;
      dirty = wasDirty;
      resizeSourceEditor();

      let targetOffset = Math.round(cursorRatio * md.length);
      if (anchorText) {
        let bestIdx = -1;
        let bestDist = Infinity;
        let searchFrom = 0;
        while (searchFrom <= md.length) {
          const found = md.indexOf(anchorText, searchFrom);
          if (found === -1) break;
          const dist = Math.abs(found - targetOffset);
          if (dist < bestDist) {
            bestDist = dist;
            bestIdx = found;
          }
          searchFrom = found + 1;
        }
        if (bestIdx !== -1) {
          targetOffset = bestIdx;
        }
      }
      targetOffset = Math.max(0, Math.min(md.length, targetOffset));
      sourceEditor.focus();
      sourceEditor.setSelectionRange(targetOffset, targetOffset);
      restoreScroll();
      emitMeta();
    } else {
      sourceEditor.hidden = true;
      root.hidden = false;
      const instance = await createEditor(md, !readOnly);
      if (token !== loadToken) {
        await instance.destroy();
        return;
      }
      editor = instance;
      dirty = wasDirty && !readOnly;
      try {
        editor.action((ctx) => {
          const view = ctx.get(editorViewCtx);
          const { doc } = view.state;
          const docSize = doc.content.size;
          let targetPos = Math.max(0, Math.min(docSize, Math.round(cursorRatio * docSize)));
          if (anchorText) {
            let bestPos = -1;
            let bestDist = Infinity;
            doc.descendants((node, pos) => {
              if (!node.isTextblock) return true;
              const idx = node.textContent.indexOf(anchorText);
              if (idx !== -1) {
                const candidate = Math.min(docSize, pos + 1 + idx);
                const dist = Math.abs(candidate - targetPos);
                if (dist < bestDist) {
                  bestDist = dist;
                  bestPos = candidate;
                }
              }
              return false;
            });
            if (bestPos !== -1) {
              targetPos = bestPos;
            }
          }
          const sel = TextSelection.near(doc.resolve(targetPos));
          view.dispatch(view.state.tr.setSelection(sel));
          view.focus();
        });
      } catch (_err) {
        this.focus();
      }
      restoreScroll();
      emitMeta();
    }
  },

  async toggleSourceMode() {
    await this.setSourceMode(!sourceMode);
  },

  /** Rola até o N-ésimo cabeçalho do documento (usado pelo menu Sumário). */
  scrollToHeading(headingIndex) {
    const headings = extractHeadings();
    const target = headings[headingIndex];
    if (!target) return;

    if (sourceMode) {
      const lines = sourceEditor.value.split('\n');
      let charOffset = 0;
      for (let i = 0; i < target.line && i < lines.length; i++) {
        charOffset += lines[i].length + 1;
      }
      sourceEditor.focus();
      sourceEditor.setSelectionRange(charOffset, charOffset);
      return;
    }

    if (!editor || target.pos == null) return;
    editor.action((ctx) => {
      const view = ctx.get(editorViewCtx);
      const { doc } = view.state;
      const safePos = Math.min(Math.max(1, target.pos + 1), doc.content.size);
      const dom = view.nodeDOM(target.pos);
      if (dom instanceof HTMLElement) {
        dom.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      view.dispatch(view.state.tr.setSelection(TextSelection.create(doc, safePos)));
      view.focus();
    });
  },

  /** Retorna o HTML renderizado do documento atual para exportação. */
  getRenderedHtml() {
    if (sourceMode) {
      const escaped = sourceEditor.value
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
      return `<pre>${escaped}</pre>`;
    }
    const pm = root.querySelector('.ProseMirror');
    return pm ? pm.innerHTML : '';
  },

  /** Retorna o texto atualmente selecionado no editor (WYSIWYG ou código-fonte). */
  getSelectedText() {
    return getSelectedPlainText();
  },

  /** Insere uma imagem salva pelo Python na posição atual do cursor. */
  insertImage(src, alt = '') {
    if (readOnly) return;
    if (sourceMode) {
      const snippet = `![${alt}](${src})`;
      const start = sourceEditor.selectionStart;
      const end = sourceEditor.selectionEnd;
      sourceEditor.setRangeText(snippet, start, end, 'end');
      resizeSourceEditor();
      scheduleSave();
      sourceEditor.focus();
      return;
    }
    if (!editor) return;
    editor.action((ctx) => {
      const view = ctx.get(editorViewCtx);
      const { state } = view;
      const imageType = state.schema.nodes.image;
      if (!imageType) return;
      const node = imageType.create({ src, alt });
      view.dispatch(state.tr.replaceSelectionWith(node).scrollIntoView());
      view.focus();
    });
  },

  /** Atualiza o identificador (ex.: depois de renomear o arquivo). */
  setDocId(id) {
    docId = id;
  },

  focus() {
    if (sourceMode) {
      sourceEditor.focus();
      return;
    }
    if (!editor) return;
    editor.action((ctx) => ctx.get(editorViewCtx).focus());
  },

  setTheme(name) {
    document.documentElement.dataset.theme =
      name === 'dark' || name === 'blue' ? name : 'light';
  },

  setSplitMode(enabled) {
    document.body.classList.toggle('split-mode', Boolean(enabled));
  },

  format(cmd, value = null) {
    if (readOnly) return;
    if (sourceMode) {
      const start = sourceEditor.selectionStart ?? 0;
      const end = sourceEditor.selectionEnd ?? start;
      const val = sourceEditor.value;
      const selected = val.slice(start, end);
      const wrapInline = (open, close) => {
        if (
          selected.startsWith(open) &&
          selected.endsWith(close) &&
          selected.length >= open.length + close.length
        ) {
          const inner = selected.slice(open.length, selected.length - close.length);
          sourceEditor.setRangeText(inner, start, end, 'select');
        } else {
          sourceEditor.setRangeText(`${open}${selected}${close}`, start, end, 'select');
        }
      };
      const prefixLine = (prefix) => {
        const lineStart = val.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        let lineEnd = val.indexOf('\n', end);
        if (lineEnd === -1) lineEnd = val.length;
        const line = val.slice(lineStart, lineEnd);
        const stripped = line.replace(/^(#{1,6}\s+|-\s+\[[ xX]\]\s+|[-*+]\s+|\d+\.\s+)/, '');
        const nextLine = line.startsWith(prefix) ? stripped : `${prefix}${stripped}`;
        sourceEditor.setRangeText(nextLine, lineStart, lineEnd, 'end');
      };

      if (cmd === 'strong') wrapInline('**', '**');
      else if (cmd === 'emphasis') wrapInline('*', '*');
      else if (cmd === 'underline') wrapInline('<u>', '</u>');
      else if (cmd === 'strikethrough') wrapInline('~~', '~~');
      else if (cmd === 'paragraph') prefixLine('');
      else if (cmd === 'h1') prefixLine('# ');
      else if (cmd === 'h2') prefixLine('## ');
      else if (cmd === 'h3') prefixLine('### ');
      else if (cmd === 'bullet_list') prefixLine('- ');
      else if (cmd === 'ordered_list') prefixLine('1. ');
      else if (cmd === 'task_list') prefixLine('- [ ] ');
      else if (cmd === 'align') {
        const align = String(value || 'left').toLowerCase();
        const lineStart = val.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        let lineEnd = val.indexOf('\n', end);
        if (lineEnd === -1) lineEnd = val.length;
        const block = val.slice(lineStart, lineEnd);
        const unwrapped = block.replace(
          /^<div\s+align=["']?(?:left|center|right|justify)["']?[^>]*>([\s\S]*?)<\/div>$/i,
          '$1',
        ).trim();
        const nextBlock =
          align === 'center' || align === 'right' || align === 'justify'
            ? `<div align="${align}">\n\n${unwrapped}\n\n</div>`
            : unwrapped;
        sourceEditor.setRangeText(nextBlock, lineStart, lineEnd, 'end');
      }
      sourceEditor.dispatchEvent(new Event('input', { bubbles: true }));
      sourceEditor.focus();
      return;
    }

    if (!editor) return;
    if (cmd === 'strong') callCommand(toggleStrongCommand.key);
    else if (cmd === 'emphasis') callCommand(toggleEmphasisCommand.key);
    else if (cmd === 'underline') callCommand(toggleUnderlineCommand.key);
    else if (cmd === 'strikethrough') callCommand(toggleStrikethroughCommand.key);
    else if (cmd === 'paragraph') callCommand(turnIntoTextCommand.key);
    else if (cmd === 'h1') callCommand(wrapInHeadingCommand.key, 1);
    else if (cmd === 'h2') callCommand(wrapInHeadingCommand.key, 2);
    else if (cmd === 'h3') callCommand(wrapInHeadingCommand.key, 3);
    else if (cmd === 'bullet_list') callCommand(wrapInBulletListCommand.key);
    else if (cmd === 'ordered_list') callCommand(wrapInOrderedListCommand.key);
    else if (cmd === 'task_list') {
      callCommand(wrapInBulletListCommand.key);
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const { state } = view;
        const { $from } = state.selection;
        for (let d = $from.depth; d > 0; d--) {
          const node = $from.node(d);
          if (node.type.name === 'list_item') {
            const pos = $from.before(d);
            view.dispatch(
              state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, checked: false }),
            );
            break;
          }
        }
      });
    } else if (cmd === 'align') {
      callCommand(setTextAlignCommand.key, String(value || 'left'));
    }
    editor.action((ctx) => {
      const view = ctx.get(editorViewCtx);
      view.focus();
      updateSelectionToolbar(view);
    });
  },

  /** Base para resolver caminhos relativos (imagens) a partir da pasta das notas. */
  setBaseUrl(url) {
    let base = document.querySelector('base');
    if (!base) {
      base = document.createElement('base');
      document.head.appendChild(base);
    }
    base.href = url;
  },

  /** Atualiza a lista de notas/PDFs/desenhos disponíveis para autocomplete [[ e status de links. */
  setLinkTargets(targets) {
    setWikilinkTargets(targets);
    if (editor && !sourceMode) {
      try {
        editor.action((ctx) => {
          triggerWikilinkRefresh(ctx.get(editorViewCtx));
        });
      } catch (_err) {
        // Ignora se a view ainda não estiver montada
      }
    }
  },

  /** Atualiza textos localizados (placeholder, empty state e toolbars flutuantes) em tempo real. */
  setI18n(strings) {
    if (!strings || typeof strings !== 'object') return;
    if (strings.lang) {
      document.documentElement.lang = String(strings.lang);
    }
    if (typeof strings.placeholder === 'string' && root) {
      root.style.setProperty('--editor-placeholder', JSON.stringify(strings.placeholder));
      root.dataset.placeholder = strings.placeholder;
    }
    if (typeof strings.sourcePlaceholder === 'string' && sourceEditor) {
      sourceEditor.placeholder = strings.sourcePlaceholder;
    }
    if (emptyState) {
      const msgEl = emptyState.querySelector('.message');
      const hintEl = emptyState.querySelector('.hint');
      if (msgEl && typeof strings.emptyMessage === 'string') {
        msgEl.textContent = strings.emptyMessage;
      }
      if (hintEl && typeof strings.emptyHint === 'string') {
        hintEl.textContent = strings.emptyHint;
      }
    }
    if (toolbarEl && strings.toolbar) {
      const tb = strings.toolbar;
      const setTitle = (sel, val) => {
        const el = toolbarEl.querySelector(sel);
        if (el && typeof val === 'string') el.title = val;
      };
      setTitle('[data-cmd="strong"]', tb.bold);
      setTitle('[data-cmd="emphasis"]', tb.italic);
      setTitle('[data-cmd="strikethrough"]', tb.strike);
      setTitle('[data-cmd="highlight"]', tb.highlight);
      setTitle('[data-cmd="code"]', tb.code);
      setTitle('[data-cmd="link"]', tb.link);
      setTitle('[data-cmd="flashcard"]', tb.flashcard);
      setTitle('#toolbar-link-apply', tb.linkApply);
      setTitle('#toolbar-link-remove', tb.linkRemove);
      const linkInput = toolbarEl.querySelector('#toolbar-link-input');
      if (linkInput && typeof tb.linkPlaceholder === 'string') {
        linkInput.placeholder = tb.linkPlaceholder;
      }
    }
    if (codeToolbarEl && strings.code) {
      const langSel = codeToolbarEl.querySelector('#code-lang-select');
      if (langSel) {
        if (typeof strings.code.langTooltip === 'string') langSel.title = strings.code.langTooltip;
        const plainOpt = langSel.querySelector('option[value="plaintext"]');
        if (plainOpt && typeof strings.code.plaintext === 'string') {
          plainOpt.textContent = strings.code.plaintext;
        }
      }
      const copyBtn = codeToolbarEl.querySelector('#code-copy-btn');
      if (copyBtn) {
        if (typeof strings.code.copy === 'string') copyBtn.textContent = strings.code.copy;
        if (typeof strings.code.copyTooltip === 'string') copyBtn.title = strings.code.copyTooltip;
      }
    }
    if (tableToolbarEl && strings.table) {
      const tt = strings.table;
      const setBtn = (cmd, text, title) => {
        const el = tableToolbarEl.querySelector(`[data-table-cmd="${cmd}"]`);
        if (!el) return;
        if (typeof text === 'string') el.textContent = text;
        if (typeof title === 'string') el.title = title;
      };
      setBtn('row-before', tt.rowBefore, tt.rowBeforeTooltip);
      setBtn('row-after', tt.rowAfter, tt.rowAfterTooltip);
      setBtn('col-before', tt.colBefore, tt.colBeforeTooltip);
      setBtn('col-after', tt.colAfter, tt.colAfterTooltip);
      setBtn('align-left', null, tt.alignLeft);
      setBtn('align-center', null, tt.alignCenter);
      setBtn('align-right', null, tt.alignRight);
      setBtn('del-row', tt.delRow, tt.delRowTooltip);
      setBtn('del-col', tt.delCol, tt.delColTooltip);
      setBtn('del-table', tt.delTable, tt.delTableTooltip);
    }
    if (strings.slash && typeof strings.slash === 'object') {
      SLASH_ITEMS.forEach((item) => {
        const localized = strings.slash[item.id];
        if (!localized || typeof localized !== 'object') return;
        if (typeof localized.label === 'string') item.label = localized.label;
        if (typeof localized.desc === 'string') item.desc = localized.desc;
      });
      if (slashState.open && slashState.view) {
        renderSlashMenu(slashState.view.coordsAtPos(slashState.from));
      }
    }
  },

  getSlashItems() {
    return SLASH_ITEMS.map(({ id, label, desc, keywords }) => ({ id, label, desc, keywords }));
  },
};

/* ------------------------------------------------------------------ */
/* Inicialização                                                       */
/* ------------------------------------------------------------------ */

function connectBridge() {
  if (typeof QWebChannel === 'undefined' || typeof qt === 'undefined') {
    window.editorAPI.load(null, '# Tae Notes\n\nModo de teste fora do app.\n');
    return;
  }
  new QWebChannel(qt.webChannelTransport, (channel) => {
    bridge = channel.objects.bridge;
    bridge.ready();
  });
}

window.addEventListener('scroll', () => {
  if (slashState.open && slashState.view) {
    renderSlashMenu(slashState.view.coordsAtPos(slashState.from));
  }
  if (!toolbarEl.hidden && activeToolbarView) {
    updateSelectionToolbar(activeToolbarView);
  }
  if (!codeToolbarEl.hidden) {
    positionCodeToolbar();
  }
  if (!tableToolbarEl.hidden) {
    positionTableToolbar();
  }
});

window.addEventListener('resize', () => {
  if (!codeToolbarEl.hidden) positionCodeToolbar();
  if (!tableToolbarEl.hidden) positionTableToolbar();
  if (sourceMode) resizeSourceEditor();
});

// Salva o que estiver pendente se a página for descarregada.
window.addEventListener('beforeunload', sendSave);

connectBridge();
