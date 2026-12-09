/**
 * Markdown renderer for assistant messages, powered by `marked`.
 */
import { Marked } from 'marked';

import { normalizeThematicBreaks, useDoubleTildeStrikethroughOnly } from '@/utils/markedGfm';

const marked = new Marked({
  breaks: true, // GFM line breaks
  gfm: true,
});
useDoubleTildeStrikethroughOnly(marked);

export const renderMarkdown = (md: string): string => {
  const html = marked.parse(normalizeThematicBreaks(md));
  return typeof html === 'string' ? html : '';
};
