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
const OPEN_DIV_ALIGN_RE = /^<div\s+[^>]*align=["']?(center|right|justify)["']?[^>]*>$/i;
const CLOSE_DIV_RE = /^<\/div>$/i;
const SINGLE_LINE_DIV_ALIGN_RE =
  /^<div\s+[^>]*align=["']?(center|right|justify)["']?[^>]*>([\s\S]*?)<\/div>$/i;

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

function transformAlignBlocks(children) {
  if (!Array.isArray(children) || children.length === 0) return children;
  const out = [];
  let i = 0;
  while (i < children.length) {
    const node = children[i];
    if (node && node.type === 'html') {
      const trimmed = (node.value || '').trim();
      const singleMatch = trimmed.match(SINGLE_LINE_DIV_ALIGN_RE);
      if (singleMatch) {
        const align = singleMatch[1].toLowerCase();
        const innerText = singleMatch[2].trim();
        out.push({
          type: 'alignBlock',
          align,
          children: [
            {
              type: 'paragraph',
              children: innerText ? [{ type: 'text', value: innerText }] : [],
            },
          ],
        });
        i += 1;
        continue;
      }

      const openMatch = trimmed.match(OPEN_DIV_ALIGN_RE);
      if (openMatch) {
        const align = openMatch[1].toLowerCase();
        let closeIdx = -1;
        let depth = 1;
        for (let j = i + 1; j < children.length; j++) {
          const cand = children[j];
          if (cand && cand.type === 'html') {
            const ct = (cand.value || '').trim();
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
          out.push({
            type: 'alignBlock',
            align,
            children:
              innerBlocks.length > 0
                ? innerBlocks
                : [{ type: 'paragraph', children: [] }],
          });
          i = closeIdx + 1;
          continue;
        }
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
