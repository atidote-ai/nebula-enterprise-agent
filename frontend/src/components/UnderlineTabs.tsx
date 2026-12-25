import React from 'react';

export interface UnderlineTabItem<T extends string> {
  key: T;
  label: string;
  count?: number;
}

interface UnderlineTabsProps<T extends string> {
  items: UnderlineTabItem<T>[];
  activeKey: T;
  onChange: (key: T) => void;
  rightSlot?: React.ReactNode;
}

export function UnderlineTabs<T extends string>({
  items,
  activeKey,
  onChange,
  rightSlot,
}: UnderlineTabsProps<T>) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#E6E8EF]">
      <div className="flex items-center gap-7" role="tablist">
        {items.map((item) => {
          const isActive = item.key === activeKey;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onChange(item.key)}
              className={`relative -mb-px inline-flex items-center gap-2 border-b-2 pb-3 pt-1 text-[14px] transition-colors focus:outline-none ${
                isActive
                  ? 'border-[#111827] font-medium text-[#111827]'
                  : 'border-transparent font-normal text-[#64748B] hover:text-[#111827]'
              }`}
            >
              <span>{item.label}</span>
              {typeof item.count === 'number' && (
                <span
                  className={`tabular-nums text-[12px] ${
                    isActive ? 'text-[#2563EB]' : 'text-[#94A3B8]'
                  }`}
                >
                  {item.count}
                </span>
              )}
            </button>
          );
        })}
      </div>
      {rightSlot && <div className="pb-2">{rightSlot}</div>}
    </div>
  );
}
