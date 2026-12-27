/*
 * Plugin ProseMirror/Milkdown para [[wikilinks]] (autocomplete, destaque e clique)
 * e #tags (destaque em pill sutil e clique), preservando 100% do Markdown puro.
 */
import { $prose } from '@milkdown/kit/utils';
import { Plugin, PluginKey } from '@milkdown/kit/prose/state';
import { Decoration, DecorationSet } from '@milkdown/kit/prose/view';

const WIKILINK_KEY = new PluginKey('kuro-wikilinks');
const WIKILINK_RE = /(?<!!)\[\[([^\[\]\n]+)\]\]/g;
const TAG_RE = /(?:^|(?<=[\s(\[,;]))#([A-Za-z\u00C0-\u024F][A-Za-z0-9_\-/\u00C0-\u024F]*)/g;
const HEX_COLOR_RE = /^(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/;
const URL_RE = /(?:https?|file|mailto):[^\s)\]>\"']+/gi;

let linkTargets = [];
let resolvedLookup = new Set();

const menuState = {
  open: false,
  from: 0,
  to: 0,
  items: [],
  selectedIndex: 0,
  view: null,
};

let menuEl = null;

function ensureMenuEl() {
  if (menuEl) return menuEl;
  menuEl = document.createElement('div');
  menuEl.id = 'wikilink-menu';
  menuEl.className = 'kuro-wikilink-menu';
  menuEl.hidden = true;
  document.body.appendChild(menuEl);
  return menuEl;
}

function normalizeTargetKey(raw) {
  let clean = String(raw || '').trim();
  const pipe = clean.indexOf('|');
  if (pipe !== -1) clean = clean.slice(0, pipe).trim();
  const hash = clean.indexOf('#');
  if (hash !== -1) clean = clean.slice(0, hash).trim();
  clean = clean.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  return clean.toLowerCase();
}

export function setWikilinkTargets(targets) {
  linkTargets = Array.isArray(targets) ? targets : [];
  const nextSet = new Set();
  for (const item of linkTargets) {
    if (!item || typeof item !== 'object') continue;
    const id = String(item.id || '').toLowerCase();
    const target = String(item.target || '').toLowerCase();
    const title = String(item.title || '').toLowerCase();
    if (id) nextSet.add(id);
    if (target) nextSet.add(target);
    if (title) nextSet.add(title);
    if (id.endsWith('.md')) nextSet.add(id.slice(0, -3));
  }
  resolvedLookup = nextSet;
}

export function isWikilinkMenuOpen() {
  return menuState.open;
}

export function hideWikilinkMenu() {
  menuState.open = false;
  menuState.items = [];
  menuState.selectedIndex = 0;
  menuState.view = null;
  if (menuEl) {
    menuEl.hidden = true;
    menuEl.innerHTML = '';
  }
}

function isTargetResolved(rawInner) {
  if (resolvedLookup.size === 0) return true;
  const key = normalizeTargetKey(rawInner);
  if (!key) return true;
  if (resolvedLookup.has(key)) return true;
  if (key.endsWith('.md') && resolvedLookup.has(key.slice(0, -3))) return true;
  const slash = key.lastIndexOf('/');
  if (slash !== -1 && resolvedLookup.has(key.slice(slash + 1))) return true;
  return false;
}

function extractTargetHref(rawInner) {
  let clean = String(rawInner || '').trim();
  const pipe = clean.indexOf('|');
  if (pipe !== -1) clean = clean.slice(0, pipe).trim();
  const hash = clean.indexOf('#');
  if (hash !== -1) clean = clean.slice(0, hash).trim();
  return clean;
}

function buildDecorations(doc) {
  const decos = [];
  doc.descendants((node, pos) => {
    if (node.type.name === 'code_block') return false;
    if (!node.isTextblock) return true;
    const isHeading = node.type.name === 'heading';

    // Coleta segmentos de texto sem mark `code`
    let blockText = '';
    const mapPos = [];
    node.forEach((child, offset) => {
      if (child.isText) {
        const hasCode = child.marks && child.marks.some((m) => m.type.name === 'code');
        const txt = child.text || '';
        for (let i = 0; i < txt.length; i += 1) {
          blockText += hasCode ? ' ' : txt[i];
          mapPos.push(pos + 1 + offset + i);
        }
      } else {
        blockText += '\0';
        mapPos.push(-1);
      }
    });

    if (!blockText) return false;

    // 1) [[wikilinks]]
    WIKILINK_RE.lastIndex = 0;
    let m;
    while ((m = WIKILINK_RE.exec(blockText)) !== null) {
      const startIdx = m.index;
      const endIdx = m.index + m[0].length - 1;
      const from = mapPos[startIdx];
      const to = mapPos[endIdx] + 1;
      if (from < 0 || mapPos[endIdx] < 0 || to <= from) continue;
      const href = extractTargetHref(m[1]);
      if (!href) continue;
      const resolved = isTargetResolved(m[1]);
      decos.push(
        Decoration.inline(from, to, {
          class: resolved ? 'kuro-wikilink' : 'kuro-wikilink is-unresolved',
          'data-wikilink-target': href,
          title: href,
        }),
      );
    }

    // 2) #tags (ignora headings, URLs e hex)
    if (!isHeading) {
      const maskedUrls = blockText.replace(URL_RE, (s) => ' '.repeat(s.length));
      TAG_RE.lastIndex = 0;
      while ((m = TAG_RE.exec(maskedUrls)) !== null) {
        const tagBody = m[1];
        if (!tagBody || HEX_COLOR_RE.test(tagBody)) continue;
        const hashIdx = m.index + m[0].indexOf('#');
        const endIdx = hashIdx + tagBody.length;
        const from = mapPos[hashIdx];
        const to = mapPos[endIdx] + 1;
        if (from < 0 || mapPos[endIdx] < 0 || to <= from) continue;
        decos.push(
          Decoration.inline(from, to, {
            class: 'kuro-tag',
            'data-tag': tagBody.toLowerCase(),
          }),
        );
      }
    }
    return false;
  });

  return DecorationSet.create(doc, decos);
}

function insertSelectedWikilink(index) {
  const { view, from, to, items } = menuState;
  const item = items[index];
  if (!view || !item) {
    hideWikilinkMenu();
    return;
  }
  const target = item.target || item.title || '';
  const { state } = view;
  // Verifica se já há "]]" logo após o cursor para não duplicar
  const afterText = state.doc.textBetween(to, Math.min(state.doc.content.size, to + 2), '\n', '\0');
  const suffix = afterText === ']]' ? '' : ']]';
  const insertText = `[[${target}${suffix}`;
  const tr = state.tr.insertText(insertText, from, to);
  view.dispatch(tr);
  view.focus();
  hideWikilinkMenu();
}

function renderWikilinkMenu(coords) {
  const el = ensureMenuEl();
  el.innerHTML = '';
  menuState.items.forEach((item, idx) => {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'kuro-wikilink-item' + (idx === menuState.selectedIndex ? ' is-active' : '');
    const titleSpan = document.createElement('span');
    titleSpan.className = 'kuro-wikilink-item-title';
    titleSpan.textContent = item.title || item.target;
    const metaSpan = document.createElement('span');
    metaSpan.className = 'kuro-wikilink-item-meta';
    metaSpan.textContent = item.type === 'md' ? item.target : `${item.type.toUpperCase()} · ${item.target}`;
    row.appendChild(titleSpan);
    row.appendChild(metaSpan);
    row.addEventListener('mousedown', (ev) => {
      ev.preventDefault();
      insertSelectedWikilink(idx);
    });
    el.appendChild(row);
  });

  el.hidden = false;
  const rect = el.getBoundingClientRect();
  const margin = 8;
  let left = Math.max(margin, Math.min(coords.left, window.innerWidth - rect.width - margin));
  let top = coords.bottom + 6;
  if (top + rect.height > window.innerHeight - margin) {
    top = Math.max(margin, coords.top - rect.height - 6);
  }
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

function checkWikilinkMenu(view, isReadOnly) {
  if (isReadOnly() || linkTargets.length === 0) {
    hideWikilinkMenu();
    return;
  }
  const { state } = view;
  const { selection } = state;
  if (!selection.empty) {
    hideWikilinkMenu();
    return;
  }
  const $from = selection.$from;
  const parent = $from.parent;
  if (!parent || !parent.isTextblock || parent.type.name === 'code_block') {
    hideWikilinkMenu();
    return;
  }
  const textBefore = parent.textBetween(0, $from.parentOffset, '\n', '\0');
  const match = /\[\[([^\[\]\n|]*)$/.exec(textBefore);
  if (!match) {
    hideWikilinkMenu();
    return;
  }

  const query = match[1].trim().toLowerCase();
  const filtered = linkTargets
    .filter((it) => {
      if (!query) return true;
      return (
        String(it.title || '').toLowerCase().includes(query) ||
        String(it.target || '').toLowerCase().includes(query)
      );
    })
    .slice(0, 10);

  if (filtered.length === 0) {
    hideWikilinkMenu();
    return;
  }

  const startOffset = textBefore.lastIndexOf('[[');
  const blockStart = $from.start();
  menuState.open = true;
  menuState.from = blockStart + startOffset;
  menuState.to = selection.from;
  menuState.items = filtered;
  menuState.selectedIndex = Math.min(menuState.selectedIndex, filtered.length - 1);
  menuState.view = view;
  renderWikilinkMenu(view.coordsAtPos(menuState.from));
}

export function createWikilinksPlugin({ onOpenLink, onOpenTag, isReadOnly }) {
  return $prose(
    () =>
      new Plugin({
        key: WIKILINK_KEY,
        state: {
          init(_config, instance) {
            return buildDecorations(instance.doc);
          },
          apply(tr, oldSet) {
            if (tr.docChanged || tr.getMeta(WIKILINK_KEY)) {
              return buildDecorations(tr.doc);
            }
            return oldSet;
          },
        },
        props: {
          decorations(state) {
            return this.getState(state);
          },
          handleKeyDown(view, event) {
            if (!menuState.open) return false;
            if (event.key === 'ArrowDown') {
              event.preventDefault();
              menuState.selectedIndex = (menuState.selectedIndex + 1) % menuState.items.length;
              renderWikilinkMenu(view.coordsAtPos(menuState.from));
              return true;
            }
            if (event.key === 'ArrowUp') {
              event.preventDefault();
              menuState.selectedIndex =
                (menuState.selectedIndex - 1 + menuState.items.length) % menuState.items.length;
              renderWikilinkMenu(view.coordsAtPos(menuState.from));
              return true;
            }
            if (event.key === 'Enter' || event.key === 'Tab') {
              event.preventDefault();
              insertSelectedWikilink(menuState.selectedIndex);
              return true;
            }
            if (event.key === 'Escape') {
              event.preventDefault();
              hideWikilinkMenu();
              return true;
            }
            return false;
          },
          handleDOMEvents: {
            click(_view, event) {
              const targetEl = event.target instanceof Element ? event.target : null;
              if (!targetEl) return false;
              const activate = Boolean(event.ctrlKey || event.metaKey || isReadOnly());
              if (!activate) return false;

              const wl = targetEl.closest('.kuro-wikilink');
              if (wl) {
                const href = wl.getAttribute('data-wikilink-target');
                if (href) {
                  event.preventDefault();
                  event.stopPropagation();
                  onOpenLink(href);
                  return true;
                }
              }
              const tagEl = targetEl.closest('.kuro-tag');
              if (tagEl) {
                const tag = tagEl.getAttribute('data-tag');
                if (tag) {
                  event.preventDefault();
                  event.stopPropagation();
                  onOpenTag(tag);
                  return true;
                }
              }
              return false;
            },
          },
        },
        view: () => ({
          update(view) {
            checkWikilinkMenu(view, isReadOnly);
          },
          destroy() {
            hideWikilinkMenu();
          },
        }),
      }),
  );
}

export function triggerWikilinkRefresh(view) {
  if (!view || !view.state) return;
  try {
    view.dispatch(view.state.tr.setMeta(WIKILINK_KEY, true));
  } catch (_err) {
    // View pode já ter sido destruída durante troca rápida de aba
  }
}
