"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

type NavItem = { href: string; label: string; icon: React.ReactNode };

const iconProps = {
  width: 16,
  height: 16,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true,
};

const NAV: NavItem[] = [
  {
    href: "/",
    label: "Analyze",
    icon: (
      <svg {...iconProps}>
        <path d="M3 17l5-5 4 4 8-8" />
        <path d="M15 8h5v5" />
      </svg>
    ),
  },
  {
    href: "/history",
    label: "History",
    icon: (
      <svg {...iconProps}>
        <circle cx="12" cy="12" r="8.5" />
        <path d="M12 7.5V12l3 2" />
      </svg>
    ),
  },
  {
    href: "/markets",
    label: "Markets",
    icon: (
      <svg {...iconProps}>
        <path d="M6 4v16M12 7v10M18 5v14" />
        <rect x="4.5" y="8" width="3" height="6" rx="0.5" />
        <rect x="10.5" y="10" width="3" height="4" rx="0.5" />
        <rect x="16.5" y="7" width="3" height="7" rx="0.5" />
      </svg>
    ),
  },
  {
    href: "/settings",
    label: "Settings",
    icon: (
      <svg {...iconProps}>
        <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
        <circle cx="16" cy="7" r="2" />
        <circle cx="10" cy="17" r="2" />
      </svg>
    ),
  },
];

export function Sidebar() {
  const pathname = usePathname();

  return (
    <aside className="flex w-14 shrink-0 flex-col border-r border-line bg-panel md:w-52">
      <div className="flex h-12 items-center gap-2.5 border-b border-line px-4">
        <span
          aria-hidden
          className="grid h-5 w-5 place-items-center rounded-[4px] border border-line-strong bg-panel-raised"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-up" />
        </span>
        <span className="hidden text-sm font-semibold tracking-tight text-ink md:inline">
          Signal<span className="text-ink-muted">IQ</span>
        </span>
      </div>

      <nav aria-label="Main" className="flex flex-col gap-0.5 p-2">
        {NAV.map((item) => {
          const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active ? "page" : undefined}
              title={item.label}
              className={[
                "relative flex h-8 items-center gap-3 rounded-md px-2.5 text-[13px] transition-colors",
                active
                  ? "bg-panel-raised text-ink"
                  : "text-ink-muted hover:bg-panel-raised/60 hover:text-ink",
              ].join(" ")}
            >
              {active && (
                <span aria-hidden className="absolute inset-y-1.5 left-0 w-px bg-ink" />
              )}
              <span className={active ? "text-ink" : "text-ink-faint"}>{item.icon}</span>
              <span className="hidden md:inline">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="mt-auto hidden border-t border-line p-4 text-[11px] leading-relaxed text-ink-faint md:block">
        Analysis only. SignalIQ never places trades or connects to a trading account.
      </div>
    </aside>
  );
}
