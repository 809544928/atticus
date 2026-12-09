import type { Marked } from 'marked';
import { Tokenizer } from 'marked';

/**
 * marked 的 GFM 会把单波浪线也当删除线（~text~），报告里时间范围（14:06~14:46）、约数等会误渲染。
 * 仅保留标准 ~~ 删除线，与 alert-analysis 侧原先 escape 单 ~ 的意图一致。
 */
export function useDoubleTildeStrikethroughOnly(marked: Marked): void {
  marked.use({
    tokenizer: {
      del(src, maskedSrc, prevChar) {
        if (!src.startsWith('~~')) return undefined;
        return Tokenizer.prototype.del.call(this, src, maskedSrc, prevChar);
      },
    },
  });
}

/**
 * Ensure thematic breaks (`---`, `***`, `___`) are separated from
 * surrounding text so `marked` doesn't misparse them as setext
 * headings (`text\n---` → `<h2>`) or swallow them into paragraphs
 * (`text。---` rendered as literal dashes).
 */
export function normalizeThematicBreaks(md: string): string {
  return md
    .replace(/([^\n\s])\s*(-{3,}|[*]{3,}|[_]{3,})\s*(\n|$)/g, '$1\n\n$2\n\n')
    .replace(/\n([-*_]{3,})\n/g, '\n\n$1\n\n');
}
