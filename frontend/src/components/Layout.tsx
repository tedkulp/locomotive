import { History, Menu, Play, Radio, Settings, TrainFront, CalendarClock, X } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router";

import { PauseBanner } from "@/components/PauseBanner";
import { RecentRuns } from "@/components/RecentRuns";
import { cn } from "@/lib/utils";

const NAV = [
  { to: "/", label: "Launch", icon: Play, end: true },
  { to: "/runs/current", label: "Current Run", icon: Radio },
  { to: "/history", label: "Run history", icon: History },
  { to: "/schedules", label: "Schedules", icon: CalendarClock },
  { to: "/status", label: "Status", icon: Settings },
];

/**
 * The app shell. At `lg` (1024px) and up: nav sidebar, page, Recent Runs sidebar.
 * Below it (the phone layout): a top bar whose hamburger opens a drawer holding both sidebars' contents.
 */
export function Layout() {
  const [drawerOpen, setDrawerOpen] = useState(false);
  return (
    <div className="flex flex-col h-dvh lg:flex-row lg:h-screen">
      <header className="lg:hidden h-12 shrink-0 px-2 flex items-center gap-2 border-b border-border bg-card">
        <button
          type="button"
          onClick={() => setDrawerOpen(true)}
          aria-label="Open menu"
          aria-expanded={drawerOpen}
          className="p-2 rounded-md hover:bg-muted"
        >
          <Menu className="size-5" />
        </button>
        <AppName />
      </header>
      <aside className="hidden lg:flex w-56 shrink-0 border-r border-border bg-card flex-col">
        <div className="px-4 h-14 flex items-center">
          <AppName />
        </div>
        <NavLinks />
      </aside>
      <main className="flex-1 min-w-0 min-h-0 overflow-auto">
        <PauseBanner />
        <Outlet />
      </main>
      <RecentRuns className="hidden lg:flex w-80 shrink-0 border-l border-border" />
      {drawerOpen && <Drawer onClose={() => setDrawerOpen(false)} />}
    </div>
  );
}

function AppName() {
  return (
    <div className="flex items-center gap-2 font-semibold tracking-tight">
      <TrainFront className="size-5" /> locomotive
    </div>
  );
}

function NavLinks() {
  return (
    <nav className="px-2 space-y-0.5 text-sm">
      {NAV.map(({ to, label, icon: Icon, end }) => (
        <NavLink
          key={to}
          to={to}
          end={end}
          className={({ isActive }) =>
            cn(
              "flex items-center gap-2 rounded-md px-3 py-2",
              isActive ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted/60",
            )
          }
        >
          <Icon className="size-4" />
          {label}
        </NavLink>
      ))}
    </nav>
  );
}

/** The phone layout's slide-in menu: closes on following any link in it, on the backdrop, and on Escape. */
function Drawer({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return (
    <div className="lg:hidden fixed inset-0 z-50">
      <div aria-hidden className="absolute inset-0 bg-black/40 animate-fade-in" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Menu"
        // Following a link (a nav link or a Recent Run) closes the drawer, even onto the page already shown.
        onClick={(e) => {
          if ((e.target as Element).closest("a")) onClose();
        }}
        className="absolute inset-y-0 left-0 w-80 max-w-[85vw] bg-card border-r border-border shadow-xl flex flex-col animate-slide-in"
      >
        <div className="px-2 h-12 shrink-0 flex items-center gap-2">
          <button type="button" onClick={onClose} aria-label="Close menu" className="p-2 rounded-md hover:bg-muted">
            <X className="size-5" />
          </button>
          <AppName />
        </div>
        <NavLinks />
        <RecentRuns className="flex flex-1 mt-2 border-t border-border" />
      </div>
    </div>
  );
}
