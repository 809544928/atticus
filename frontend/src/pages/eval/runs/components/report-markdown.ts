/**
 * Markdown renderer for the evaluation report.
 *
 * Mirrors the alert-analysis renderer (``pages/alert-analysis/markdown``)
 * but kept locally to keep that page free of coupling. The report comes
 * from an LLM analyzer, so we leave the default ``marked`` HTML escape
 * behavior on — no raw HTML pass-through.
 */
import { Marked } from 'marked';

import { normalizeThematicBreaks, useDoubleTildeStrikethroughOnly } from '@/utils/markedGfm';

const marked = new Marked({
  breaks: true,
  gfm: true,
});
useDoubleTildeStrikethroughOnly(marked);

export const renderMarkdown = (md: string): string => {
  if (!md) return '';
  const html = marked.parse(normalizeThematicBreaks(md));
  return typeof html === 'string' ? html : '';
};
