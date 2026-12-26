import { useMemo, useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight } from 'lucide-react';
import type { RagSourceItem } from '../types/api';

interface RagSourcesBarProps {
  sources: RagSourceItem[];
}

interface GroupedSourceDoc {
  filename: string;
  displayTitle: string;
  hits: RagSourceItem[];
  pages: number[];
  sheets: string[];
}

function stripExtension(filename: string): string {
  const idx = filename.lastIndexOf('.');
  return idx > 0 ? filename.slice(0, idx) : filename;
}

function extractSheetName(content: string): string | null {
  const match = content.match(/[\[【]?(?:工作表|Sheet)[：:]\s*([^\n\]】]{1,32})[\]】]?/i);
  return match ? match[1].trim() : null;
}

export function RagSourcesBar({ sources }: RagSourcesBarProps) {
  const [expandedDocs, setExpandedDocs] = useState<Record<string, boolean>>({});

  const groupedDocs = useMemo<GroupedSourceDoc[]>(() => {
    const map = new Map<string, GroupedSourceDoc>();
    for (const item of sources) {
      const key = item.filename;
      let existing = map.get(key);
      if (!existing) {
        existing = {
          filename: key,
          displayTitle: `《${stripExtension(key)}》`,
          hits: [],
          pages: [],
          sheets: [],
        };
        map.set(key, existing);
      }
      existing.hits.push(item);
      if (typeof item.page === 'number' && !existing.pages.includes(item.page)) {
        existing.pages.push(item.page);
      }
      const sheet = extractSheetName(item.content || '');
      if (sheet && !existing.sheets.includes(sheet)) {
        existing.sheets.push(sheet);
      }
    }
    return Array.from(map.values()).map((doc) => ({
      ...doc,
      pages: [...doc.pages].sort((a, b) => a - b),
    }));
  }, [sources]);

  if (groupedDocs.length === 0) {
    return null;
  }

  return (
    <div className="mt-3 space-y-1.5">
      {groupedDocs.map((doc) => {
        const isOpen = Boolean(expandedDocs[doc.filename]);
        const locParts: string[] = [];
        if (doc.pages.length > 0) {
          locParts.push(`第 ${doc.pages.join('、')} 页`);
        }
        if (doc.sheets.length > 0) {
          locParts.push(`工作表：${doc.sheets.join('、')}`);
        }
        const locationHint = locParts.length > 0 ? ` · ${locParts.join(' · ')}` : '';

        return (
          <div
            key={doc.filename}
            className="overflow-hidden rounded-lg border border-[#E4E4E7] bg-[#FAFAFA]"
          >
            <button
              type="button"
              onClick={() =>
                setExpandedDocs((prev) => ({ ...prev, [doc.filename]: !prev[doc.filename] }))
              }
              className="flex w-full items-center justify-between gap-3 px-3.5 py-2 text-left text-[12.5px] text-[#52525B] transition-colors hover:bg-[#F4F4F5]"
            >
              <span className="flex min-w-0 items-center gap-2">
                <BookOpen size={13.5} strokeWidth={1.65} className="shrink-0 text-[#71717A]" />
                <span className="truncate">
                  参考文档：<span className="text-[#18181B]">{doc.displayTitle}</span>
                  <span className="text-[#71717A] tabular-nums">
                    （命中 {doc.hits.length} 处{locationHint}）
                  </span>
                </span>
              </span>
              {isOpen ? (
                <ChevronDown size={14} strokeWidth={1.7} className="shrink-0 text-[#A1A1AA]" />
              ) : (
                <ChevronRight size={14} strokeWidth={1.7} className="shrink-0 text-[#A1A1AA]" />
              )}
            </button>

            {isOpen && (
              <div className="divide-y divide-[#F4F4F5] border-t border-[#E4E4E7] bg-white px-3.5 py-2">
                {doc.hits.map((hit, idx) => {
                  const hitSheet = extractSheetName(hit.content || '');
                  return (
                    <div key={`${hit.doc_id}-${hit.chunk_index}-${idx}`} className="py-2">
                      <div className="mb-1 flex items-center gap-2 text-[11.5px] text-[#A1A1AA] tabular-nums">
                        <span>摘录 {idx + 1}</span>
                        {typeof hit.page === 'number' && <span>· 第 {hit.page} 页</span>}
                        {hitSheet && <span>· 工作表：{hitSheet}</span>}
                      </div>
                      <p className="whitespace-pre-wrap text-[12.5px] leading-6 text-[#52525B]">
                        {hit.content.trim()}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
