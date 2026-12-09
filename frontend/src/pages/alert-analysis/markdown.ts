/**
 * Markdown renderer for alert analysis detail, powered by `marked`.
 * 兼容报告中的 JSON/代码块：未用 ``` 包裹的 JSON 会被识别并转为代码块，避免样式错乱与中文截断。
 * 单 ~ 误作删除线的问题见 `@/utils/markedGfm`（与分享页等共用）。
 */
import { Marked } from 'marked';

import { normalizeThematicBreaks, useDoubleTildeStrikethroughOnly } from '@/utils/markedGfm';

const marked = new Marked({
  breaks: true,
  gfm: true,
});
useDoubleTildeStrikethroughOnly(marked);

const FENCE = '```';

/**
 * 将未被围栏包裹的 JSON 块（以 [ 或 { 开头的多行）包裹成 ```json ... ```，便于正确渲染与滚动。
 */
function wrapLooseJsonBlocks(text: string): string {
  if (!text || text.includes(FENCE)) return text;
  const lines = text.split('\n');
  let i = 0;
  const out: string[] = [];
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trimStart();
    const onlyWhitespace = /^\s*$/.test(line);
    if (!onlyWhitespace && (trimmed.startsWith('[') || trimmed.startsWith('{'))) {
      const start = i;
      let depth = 0;
      let inString: string | null = null;
      let j = i;
      for (; j < lines.length; j++) {
        const l = lines[j];
        for (let k = 0; k < l.length; k++) {
          const c = l[k];
          if (inString) {
            if (c === inString && l[k - 1] !== '\\') inString = null;
            continue;
          }
          if (c === '"' || c === "'") inString = c;
          else if (c === '[' || c === '{') depth++;
          else if (c === ']' || c === '}') depth--;
        }
        if (depth === 0) break;
      }
      if (j < lines.length && j > start) {
        const block = lines.slice(start, j + 1).join('\n');
        out.push(FENCE + 'json');
        out.push(block);
        out.push(FENCE);
        i = j + 1;
        continue;
      }
    }
    out.push(line);
    i++;
  }
  return out.join('\n');
}

export const renderMarkdown = (md: string): string => {
  const wrapped = wrapLooseJsonBlocks(md);
  const html = marked.parse(normalizeThematicBreaks(wrapped));
  return typeof html === 'string' ? html : '';
};
