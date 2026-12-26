import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  FileText,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import {
  ApiError,
  deleteKnowledgeDocumentApi,
  fetchKnowledgeDocumentsApi,
  fetchKnowledgeFilesApi,
  uploadKnowledgeDocumentApi,
} from '../lib/api';
import { getFileFormatLabel } from '../lib/columnMap';
import { formatDateTime, formatInteger } from '../lib/format';
import type { AuthUserInfo, IndexedDocumentInfo, UploadedFileInfo } from '../types/api';

interface KnowledgePageProps {
  user: AuthUserInfo;
}

interface MergedDocRow extends IndexedDocumentInfo {
  formatLabel: string;
  updatedAt: string | null;
  sizeKb: number | null;
}

export function KnowledgePage({ user }: KnowledgePageProps) {
  const isAdmin = user.role === 'admin';
  const [docs, setDocs] = useState<IndexedDocumentInfo[]>([]);
  const [filesMap, setFilesMap] = useState<Record<string, UploadedFileInfo>>({});
  const [totalChunks, setTotalChunks] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [keyword, setKeyword] = useState('');

  const [uploading, setUploading] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(
    null,
  );
  const [deleteTarget, setDeleteTarget] = useState<MergedDocRow | null>(null);
  const [deleting, setDeleting] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadKnowledge = useCallback(async (isManual = false) => {
    if (isManual) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    try {
      const [docRes, fileRes] = await Promise.all([
        fetchKnowledgeDocumentsApi(),
        fetchKnowledgeFilesApi().catch(() => ({ total: 0, files: [] })),
      ]);
      setDocs(docRes.documents);
      setTotalChunks(docRes.total_chunks);
      const map: Record<string, UploadedFileInfo> = {};
      for (const f of fileRes.files) {
        map[f.filename] = f;
      }
      setFilesMap(map);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setFeedback({
        type: 'error',
        text: err instanceof Error ? err.message : '加载知识库文档失败',
      });
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadKnowledge(false);
  }, [loadKnowledge]);

  const mergedRows = useMemo<MergedDocRow[]>(() => {
    return docs.map((doc) => {
      const f = filesMap[doc.filename];
      return {
        ...doc,
        formatLabel: getFileFormatLabel(doc.filename),
        updatedAt: f?.updated_at ?? null,
        sizeKb: f?.size_kb ?? null,
      };
    });
  }, [docs, filesMap]);

  const filteredRows = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    if (!q) return mergedRows;
    return mergedRows.filter(
      (row) =>
        row.filename.toLowerCase().includes(q) || row.formatLabel.toLowerCase().includes(q),
    );
  }, [mergedRows, keyword]);

  const handleFileSelected = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;

    setUploading(true);
    setFeedback(null);
    try {
      const res = await uploadKnowledgeDocumentApi(file);
      setFeedback({
        type: 'success',
        text: `已入库「${res.filename}」，生成 ${res.total_chunks} 条切片`,
      });
      await loadKnowledge(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setFeedback({
        type: 'error',
        text: err instanceof Error ? err.message : '上传失败',
      });
    } finally {
      setUploading(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteKnowledgeDocumentApi(deleteTarget.doc_id);
      setFeedback({
        type: 'success',
        text: `已删除文档「${deleteTarget.filename}」`,
      });
      setDeleteTarget(null);
      await loadKnowledge(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setFeedback({
        type: 'error',
        text: err instanceof Error ? err.message : '删除失败',
      });
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="mx-auto max-w-[1200px] px-8 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            知识库
          </h1>
          <span className="text-[13px] text-[#71717A] tabular-nums">
            {formatInteger(docs.length)} 份文档 · {formatInteger(totalChunks)} 条切片
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadKnowledge(true)}
            disabled={loading || refreshing}
            className="inline-flex h-[32px] items-center gap-1.5 rounded-md border border-[#E4E4E7] bg-white px-3 text-[13px] font-normal text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B] disabled:opacity-50"
          >
            <RefreshCw
              size={13}
              strokeWidth={1.7}
              className={refreshing ? 'animate-spin text-[#18181B]' : 'text-[#71717A]'}
            />
            <span>刷新</span>
          </button>

          {isAdmin && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.md,.txt,.docx,.xlsx"
                onChange={(e) => void handleFileSelected(e)}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
                className="inline-flex h-[32px] items-center gap-1.5 rounded-md bg-[#18181B] px-3.5 text-[13px] font-medium text-white transition-colors hover:bg-[#27272A] disabled:opacity-60"
              >
                <Upload size={13.5} strokeWidth={1.75} />
                <span>{uploading ? '上传中…' : '上传文档'}</span>
              </button>
            </>
          )}
        </div>
      </div>

      {feedback && (
        <div
          className={`mt-5 flex items-center gap-2 rounded-lg border px-4 py-2.5 text-[13px] ${
            feedback.type === 'success'
              ? 'border-[#E4E4E7] bg-[#FAFAFA] text-[#18181B]'
              : 'border-[#FECACA] bg-[#FEF2F2] text-[#B91C1C]'
          }`}
        >
          {feedback.type === 'success' ? (
            <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#10B981]" />
          ) : (
            <AlertCircle size={14.5} strokeWidth={1.75} className="shrink-0 text-[#DC2626]" />
          )}
          <span>{feedback.text}</span>
        </div>
      )}

      <div className="mt-6 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#F4F4F5] px-6 py-3.5">
          <div className="relative w-full max-w-[300px]">
            <Search
              size={14}
              strokeWidth={1.7}
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#A1A1AA]"
            />
            <input
              type="text"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="搜索文档名称…"
              className="h-[32px] w-full rounded-md border border-[#E4E4E7] bg-white pl-8 pr-3 text-[13px] text-[#18181B] placeholder:text-[#A1A1AA] focus:border-[#18181B] focus:outline-none"
            />
          </div>

          <span className="text-[12px] text-[#A1A1AA]">
            {isAdmin ? '支持 PDF / Word / Excel / Markdown / TXT' : '只读浏览'}
          </span>
        </div>

        {loading ? (
          <div className="space-y-2.5 p-6">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-[44px] animate-pulse rounded-lg bg-[#FAFAFA]" />
            ))}
          </div>
        ) : filteredRows.length === 0 ? (
          <div className="px-6 py-14 text-center text-[13.5px] text-[#A1A1AA]">
            {keyword.trim() ? '未找到匹配文档' : '暂无已入库文档'}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13.5px] font-normal">
              <thead>
                <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
                  <th className="px-6 py-3">文档名称</th>
                  <th className="px-4 py-3">格式</th>
                  <th className="px-4 py-3 text-right">切片数</th>
                  <th className="px-4 py-3">入库时间</th>
                  {isAdmin && <th className="px-6 py-3 text-right">操作</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
                {filteredRows.map((row) => (
                  <tr key={row.doc_id} className="transition-colors hover:bg-[#FAFAFA]">
                    <td className="px-6 py-3.5">
                      <div className="flex items-center gap-2.5">
                        <FileText size={15} strokeWidth={1.6} className="shrink-0 text-[#71717A]" />
                        <span className="font-medium text-[#18181B]">{row.filename}</span>
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      <span className="inline-flex items-center rounded border border-[#E4E4E7] bg-[#FAFAFA] px-2 py-0.5 text-[11.5px] text-[#52525B]">
                        {row.formatLabel}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-right text-[#18181B] tabular-nums">
                      {formatInteger(row.chunk_count)} 条
                    </td>
                    <td className="px-4 py-3.5 text-[#71717A] tabular-nums">
                      {row.updatedAt ? formatDateTime(row.updatedAt) : '系统预置'}
                      {row.sizeKb !== null && (
                        <span className="ml-2 text-[12px] text-[#A1A1AA]">
                          {row.sizeKb.toFixed(1)} KB
                        </span>
                      )}
                    </td>
                    {isAdmin && (
                      <td className="px-6 py-3.5 text-right">
                        <button
                          type="button"
                          onClick={() => setDeleteTarget(row)}
                          className="inline-flex h-[28px] items-center gap-1 rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12px] text-[#71717A] transition-colors hover:border-[#FECACA] hover:bg-[#FEF2F2] hover:text-[#DC2626]"
                        >
                          <Trash2 size={12.5} strokeWidth={1.65} />
                          <span>删除</span>
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {isAdmin && deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/20 px-4 backdrop-blur-[1px]"
          role="dialog"
          aria-modal="true"
        >
          <div className="w-full max-w-[400px] rounded-xl border border-[#E4E4E7] bg-white p-6 shadow-[0_16px_40px_rgba(0,0,0,0.1)]">
            <h2 className="text-[16px] font-semibold text-[#18181B]">删除文档</h2>
            <p className="mt-2 text-[13.5px] leading-6 text-[#52525B]">
              确认移除「<span className="font-medium text-[#18181B]">{deleteTarget.filename}</span>」及其{' '}
              <span className="tabular-nums">{deleteTarget.chunk_count}</span> 条检索切片？
            </p>
            <div className="mt-6 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                disabled={deleting}
                className="inline-flex h-[32px] items-center rounded-md border border-[#E4E4E7] bg-white px-3.5 text-[13px] text-[#52525B] transition-colors hover:bg-[#F4F4F5] disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmDelete()}
                disabled={deleting}
                className="inline-flex h-[32px] items-center rounded-md bg-[#DC2626] px-3.5 text-[13px] font-medium text-white transition-colors hover:bg-[#B91C1C] disabled:opacity-50"
              >
                {deleting ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
