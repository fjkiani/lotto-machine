/**
 * PageShell — Sidebar + main content wrapper.
 * Every page composes inside this instead of repeating the flex layout.
 */
import type { ReactNode } from 'react';

interface PageShellProps {
  children: ReactNode;
  className?: string;
}

export function PageShell({ children, className = '' }: PageShellProps) {
  return (
    <div className="ui-page">
      <main className={`ui-page-main w-full ${className}`}>
        {children}
      </main>
    </div>
  );
}
