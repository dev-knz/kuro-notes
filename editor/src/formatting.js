/*
 * Extensões de sublinhado (<u>...</u>) e alinhamento (<div align="...">...</div>)
 * para o editor Markdown WYSIWYG (Milkdown).
 *
 * Mantém compatibilidade total com arquivos .md padrão:
 * - Sublinhado: HTML inline leve `<u>texto</u>`
 * - Alinhamento (center, right, justify): `<div align="...">...</div>`
 *   (alinhamento padrão à esquerda remove o wrapper e permanece Markdown puro).
 */
import { toggleMark } from '@milkdown/kit/prose/commands';
import {
  $command,
  $markAttr,
  $markSchema,
  $nodeAttr,
  $nodeSchema,
  $remark,
  $useKeymap,
} from '@milkdown/kit/utils';

const VALID_ALIGNS = new Set(['center', 'right', 'justify']);

const OPEN_U_RE = /^<u(?:\s+[^>]*)?>$/i;
const CLOSE_U_RE = /^<\/u>$/i;
const OPEN_DIV_ALIGN_RE = /^<div\s+[^>]*align=["']?(left|center|right|justify)["']?[^>]*>$/i;
const CLOSE_DIV_RE = /^<\/div>$/i;
const SINGLE_LINE_DIV_ALIGN_RE =
  /^<div\s+[^>]*align=["']?(left|center|right|justify)["']?[^>]*>([\s\S]*?)<\/div>$/i;
const OPEN_DIV_PREFIX_RE =
  /^(\s*)(<div\s+[^>]*align=["']?(?:left|center|right|justify)["']?[^>]*>)(.*)$/i;
const CLOSE_DIV_SUFFIX_RE = /^(.*)(<\/div>)(\s*)$/i;
const FENCE_RE = /^\s*(`{3,}|~{3,})/;

/**
 * Normaliza blocos `<div align="left|center|right|justify">...</div>` no Markdown
 * garantindo linhas em branco ao redor das tags de abertura/fechamento (fora de cercas
 * de código) para que o parser CommonMark/Remark sempre interprete o Markdown interno
 * (listas, negrito, pills de código) em vez de expor HTML literal.
 */
export function normalizeAlignDivMarkdown(markdown) {
  if (typeof markdown !== 'string' || !markdown.includes('<div') && !markdown.includes('<DIV')) {
    return markdown;
  }
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  const out = [];
  let inFence = false;
  let fenceChar = '';
  let fenceLen = 0;
  let divDepth = 0;

  const ensureBlankBefore = () => {
    if (out.length > 0 && out[out.length - 1].trim() !== '') {
      out.push('');
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const fenceMatch = line.match(FENCE_RE);
    if (fenceMatch) {
      const marker = fenceMatch[1];
      if (!inFence) {
        inFence = true;
        fenceChar = marker[0];
        fenceLen = marker.length;
      } else if (marker[0] === fenceChar && marker.length >= fenceLen && line.trim() === marker) {
        inFence = false;
        fenceChar = '';
        fenceLen = 0;
      }
      out.push(line);
      continue;
    }

    if (inFence) {
      out.push(line);
      continue;
    }

    const trimmed = line.trim();

    // Caso 1: `<div align="...">conteúdo</div>` na mesma linha
    const single = trimmed.match(SINGLE_LINE_DIV_ALIGN_RE);
    if (single) {
      const align = single[1].toLowerCase();
      const inner = single[2].trim();
      ensureBlankBefore();
      out.push(`<div align="${align}">`);
      out.push('');
      if (inner) out.push(inner);
      out.push('');
      out.push('</div>');
      out.push('');
      continue;
    }

    // Caso 2: abertura `<div align="...">` (sozinha ou com texto logo após na mesma linha)
    const openPref = line.match(OPEN_DIV_PREFIX_RE);
    if (openPref) {
      const openTag = openPref[2];
      const rest = openPref[3].trim();
      ensureBlankBefore();
      out.push(openTag);
      out.push('');
      divDepth += 1;
      if (rest) {
        const closeInRest = rest.match(CLOSE_DIV_SUFFIX_RE);
        if (closeInRest) {
          const beforeClose = closeInRest[1].trim();
          if (beforeClose) out.push(beforeClose);
          out.push('');
          out.push('</div>');
          out.push('');
          divDepth = Math.max(0, divDepth - 1);
        } else {
          out.push(rest);
        }
      }
      continue;
    }

    // Caso 3: fechamento `</div>` quando dentro de um bloco align aberto
    if (divDepth > 0 && CLOSE_DIV_SUFFIX_RE.test(line)) {
      const closeMatch = line.match(CLOSE_DIV_SUFFIX_RE);
      const beforeClose = (closeMatch ? closeMatch[1] : '').trim();
      if (beforeClose) {
        out.push(beforeClose);
      }
      ensureBlankBefore();
      out.push('</div>');
      out.push('');
      divDepth = Math.max(0, divDepth - 1);
      continue;
    }

    out.push(line);
  }

  return out.join('\n').replace(/\n{3,}/g, '\n\n');
}

/* ------------------------------------------------------------------ */
/* Remark AST transform: <u>...</u> e <div align="...">...</div>      */
/* ------------------------------------------------------------------ */

function transformInlineUnderline(children) {
  if (!Array.isArray(children) || children.length === 0) return children;
  const out = [];
  let i = 0;
  while (i < children.length) {
    const node = children[i];
    if (node && node.type === 'html' && OPEN_U_RE.test((node.value || '').trim())) {
      let closeIdx = -1;
      for (let j = i + 1; j < children.length; j++) {
        const cand = children[j];
        if (cand && cand.type === 'html' && CLOSE_U_RE.test((cand.value || '').trim())) {
          closeIdx = j;
          break;
        }
      }
      if (closeIdx !== -1) {
        const inner = transformInlineUnderline(children.slice(i + 1, closeIdx));
        out.push({ type: 'underline', children: inner });
        i = closeIdx + 1;
        continue;
      }
    }
    if (node && Array.isArray(node.children)) {
      node.children = transformInlineUnderline(node.children);
    }
    out.push(node);
    i += 1;
  }
  return out;
}

function _extractStandaloneHtml(node) {
  if (!node) return null;
  if (node.type === 'html') return (node.value || '').trim();
  if (node.type === 'paragraph' && Array.isArray(node.children)) {
    const meaningful = node.children.filter(
      (c) => !(c && c.type === 'text' && !(c.value || '').trim()),
    );
    if (meaningful.length === 1 && meaningful[0] && meaningful[0].type === 'html') {
      return (meaningful[0].value || '').trim();
    }
  }
  return null;
}

function transformAlignBlocks(children) {
  if (!Array.isArray(children) || children.length === 0) return children;
  const out = [];
  let i = 0;
  while (i < children.length) {
    const node = children[i];
    const htmlVal = _extractStandaloneHtml(node);
    if (htmlVal !== null) {
      const singleMatch = htmlVal.match(SINGLE_LINE_DIV_ALIGN_RE);
      if (singleMatch) {
        const align = singleMatch[1].toLowerCase();
        const innerText = singleMatch[2].trim();
        const para = {
          type: 'paragraph',
          children: innerText ? [{ type: 'text', value: innerText }] : [],
        };
        if (align === 'left') {
          out.push(para);
        } else {
          out.push({
            type: 'alignBlock',
            align,
            children: [para],
          });
        }
        i += 1;
        continue;
      }

      const openMatch = htmlVal.match(OPEN_DIV_ALIGN_RE);
      if (openMatch) {
        const align = openMatch[1].toLowerCase();
        let closeIdx = -1;
        let depth = 1;
        for (let j = i + 1; j < children.length; j++) {
          const ct = _extractStandaloneHtml(children[j]);
          if (ct !== null) {
            if (OPEN_DIV_ALIGN_RE.test(ct)) depth += 1;
            else if (CLOSE_DIV_RE.test(ct)) {
              depth -= 1;
              if (depth === 0) {
                closeIdx = j;
                break;
              }
            }
          }
        }
        if (closeIdx !== -1) {
          const innerBlocks = transformAlignBlocks(children.slice(i + 1, closeIdx));
          const resolvedBlocks =
            innerBlocks.length > 0 ? innerBlocks : [{ type: 'paragraph', children: [] }];
          if (align === 'left') {
            out.push(...resolvedBlocks);
          } else {
            out.push({
              type: 'alignBlock',
              align,
              children: resolvedBlocks,
            });
          }
          i = closeIdx + 1;
          continue;
        }
      }
    }

    // Defesa extra: parágrafo cujo 1º filho é `<div align="...">` e último filho é `</div>`
    if (node && node.type === 'paragraph' && Array.isArray(node.children) && node.children.length >= 2) {
      const first = node.children[0];
      const last = node.children[node.children.length - 1];
      const openMatch =
        first && first.type === 'html' ? (first.value || '').trim().match(OPEN_DIV_ALIGN_RE) : null;
      const hasClose =
        last && last.type === 'html' && CLOSE_DIV_RE.test((last.value || '').trim());
      if (openMatch && hasClose) {
        const align = openMatch[1].toLowerCase();
        const innerInline = transformInlineUnderline(node.children.slice(1, -1));
        const para = { type: 'paragraph', children: innerInline };
        if (align === 'left') {
          out.push(para);
        } else {
          out.push({ type: 'alignBlock', align, children: [para] });
        }
        i += 1;
        continue;
      }
    }

    if (node && Array.isArray(node.children)) {
      if (node.type === 'paragraph' || node.type === 'heading' || node.type === 'tableCell') {
        node.children = transformInlineUnderline(node.children);
      } else {
        node.children = transformAlignBlocks(node.children);
      }
    }
    out.push(node);
    i += 1;
  }
  return out;
}

function handleUnderlineToMarkdown(node, _, state, info) {
  const tracker = state.createTracker(info);
  const exit = state.enter('underline');
  let value = tracker.move('<u>');
  value += state.containerPhrasing(node, {
    ...tracker.current(),
    before: value,
    after: '<',
  });
  value += tracker.move('</u>');
  exit();
  return value;
}

function handleAlignBlockToMarkdown(node, _, state, info) {
  const align = VALID_ALIGNS.has(node.align) ? node.align : 'center';
  const exit = state.enter('alignBlock');
  const inner = state.containerFlow(node, info);
  exit();
  return `<div align="${align}">\n\n${inner}\n\n</div>`;
}

export function remarkFormatting() {
  const data = this.data();
  const toMarkdownExtensions =
    data.toMarkdownExtensions || (data.toMarkdownExtensions = []);
  toMarkdownExtensions.push({
    handlers: {
      underline: handleUnderlineToMarkdown,
      alignBlock: handleAlignBlockToMarkdown,
    },
  });

  return (tree) => {
    if (tree && Array.isArray(tree.children)) {
      tree.children = transformAlignBlocks(tree.children);
    }
  };
}

export const remarkFormattingPlugin = $remark(
  'remarkFormatting',
  () => remarkFormatting,
);

/* ------------------------------------------------------------------ */
/* Mark: underline (<u>)                                              */
/* ------------------------------------------------------------------ */

export const underlineAttr = $markAttr('underline');

export const underlineSchema = $markSchema('underline', (ctx) => ({
  parseDOM: [
    { tag: 'u' },
    {
      style: 'text-decoration',
      getAttrs: (val) => (typeof val === 'string' && val.includes('underline') ? {} : false),
    },
  ],
  toDOM: (mark) => ['u', ctx.get(underlineAttr.key)(mark)],
  parseMarkdown: {
    match: (node) => node.type === 'underline',
    runner: (state, node, markType) => {
      state.openMark(markType);
      state.next(node.children);
      state.closeMark(markType);
    },
  },
  toMarkdown: {
    match: (mark) => mark.type.name === 'underline',
    runner: (state, mark) => {
      state.withMark(mark, 'underline');
    },
  },
}));

export const toggleUnderlineCommand = $command(
  'ToggleUnderline',
  (ctx) => () => toggleMark(underlineSchema.type(ctx)),
);

export const underlineKeymap = $useKeymap('underlineKeymap', {
  ToggleUnderline: {
    shortcuts: 'Mod-u',
    command: (ctx) => {
      const commands = ctx.get('$commandManager') || null;
      return () => {
        if (commands && typeof commands.call === 'function') {
          return commands.call(toggleUnderlineCommand.key);
        }
        return false;
      };
    },
  },
});

/* ------------------------------------------------------------------ */
/* Node: align_block (<div align="center|right|justify">)             */
/* ------------------------------------------------------------------ */

export const alignBlockAttr = $nodeAttr('align_block');

export const alignBlockSchema = $nodeSchema('align_block', (ctx) => ({
  content: 'block+',
  group: 'block',
  defining: true,
  attrs: {
    align: { default: 'center' },
  },
  parseDOM: [
    {
      tag: 'div[align]',
      getAttrs: (dom) => {
        if (!(dom instanceof HTMLElement)) return false;
        const align = (dom.getAttribute('align') || '').toLowerCase();
        return VALID_ALIGNS.has(align) ? { align } : false;
      },
    },
    {
      tag: 'div[data-align]',
      getAttrs: (dom) => {
        if (!(dom instanceof HTMLElement)) return false;
        const align = (dom.getAttribute('data-align') || '').toLowerCase();
        return VALID_ALIGNS.has(align) ? { align } : false;
      },
    },
  ],
  toDOM: (node) => {
    const align = VALID_ALIGNS.has(node.attrs.align) ? node.attrs.align : 'center';
    return [
      'div',
      {
        ...ctx.get(alignBlockAttr.key)(node),
        align,
        'data-align': align,
        style: `text-align: ${align}`,
      },
      0,
    ];
  },
  parseMarkdown: {
    match: (node) => node.type === 'alignBlock',
    runner: (state, node, type) => {
      const align = VALID_ALIGNS.has(node.align) ? node.align : 'center';
      state.openNode(type, { align });
      state.next(node.children);
      state.closeNode();
    },
  },
  toMarkdown: {
    match: (node) => node.type.name === 'align_block',
    runner: (state, node) => {
      const align = VALID_ALIGNS.has(node.attrs.align) ? node.attrs.align : 'center';
      state.openNode('alignBlock', undefined, { align });
      state.next(node.content);
      state.closeNode();
    },
  },
}));

export const setTextAlignCommand = $command(
  'SetTextAlign',
  (ctx) => (align = 'left') => (state, dispatch) => {
    const target = String(align || 'left').toLowerCase();
    const alignType = alignBlockSchema.type(ctx);
    const { $from, $to } = state.selection;

    // Verifica se a seleção já está dentro de um align_block
    let existingDepth = -1;
    for (let d = $from.depth; d > 0; d--) {
      if ($from.node(d).type === alignType) {
        existingDepth = d;
        break;
      }
    }

    if (target === 'left' || !VALID_ALIGNS.has(target)) {
      if (existingDepth < 0) return true;
      const start = $from.before(existingDepth);
      const end = $from.after(existingDepth);
      const node = $from.node(existingDepth);
      if (dispatch) {
        dispatch(state.tr.replaceWith(start, end, node.content).scrollIntoView());
      }
      return true;
    }

    if (existingDepth >= 0) {
      const pos = $from.before(existingDepth);
      const node = $from.node(existingDepth);
      if (node.attrs.align === target) return true;
      if (dispatch) {
        dispatch(state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, align: target }).scrollIntoView());
      }
      return true;
    }

    const range = $from.blockRange($to);
    if (!range) return false;
    if (dispatch) {
      dispatch(state.tr.wrap(range, [{ type: alignType, attrs: { align: target } }]).scrollIntoView());
    }
    return true;
  },
);

export const formattingPlugin = [
  remarkFormattingPlugin,
  underlineAttr,
  underlineSchema,
  toggleUnderlineCommand,
  alignBlockAttr,
  alignBlockSchema,
  setTextAlignCommand,
].flat();
