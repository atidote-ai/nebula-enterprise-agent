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
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[#E4E4E7]">
      <div className="flex items-center gap-6" role="tablist">
        {items.map((item) => {
          const isActive = item.key === activeKey;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onChange(item.key)}
              className={`relative -mb-px inline-flex items-center gap-1.5 border-b-2 pb-2.5 pt-1 text-[13.5px] transition-colors focus:outline-none ${
                isActive
                  ? 'border-[#18181B] font-medium text-[#18181B]'
                  : 'border-transparent font-normal text-[#71717A] hover:text-[#18181B]'
              }`}
            >
              <span>{item.label}</span>
              {typeof item.count === 'number' && (
                <span
                  className={`tabular-nums text-[12px] ${
                    isActive ? 'text-[#18181B]' : 'text-[#A1A1AA]'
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
