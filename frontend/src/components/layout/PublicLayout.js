import React from "react";
import { Link } from "react-router-dom";

export function PublicLayout({ children }) {
  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur sticky top-0 z-40">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          <Link to="/" className="font-bold text-lg tracking-tight text-white flex items-center gap-2">
            <span>LedgerStream AI</span>
          </Link>
          <nav className="flex items-center gap-4 text-sm">
            <Link to="/login" className="text-slate-300 hover:text-white transition">
              Sign in
            </Link>
            <Link
              to="/register"
              className="px-4 py-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold transition"
            >
              Try Free
            </Link>
          </nav>
        </div>
      </header>

      <main className="flex-1">{children}</main>

      <footer className="border-t border-slate-800/80 py-8 text-center text-xs text-slate-400">
        <div className="max-w-6xl mx-auto px-4">
          © {new Date().getFullYear()} LedgerStream AI — Financial Ingestion Hub for Bookkeepers
        </div>
      </footer>
    </div>
  );
}

export default PublicLayout;
