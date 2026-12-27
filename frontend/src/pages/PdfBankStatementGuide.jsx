import React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, CheckCircle2, AlertTriangle, FileCheck2 } from "lucide-react";
import { PublicLayout } from "@/components/layout/PublicLayout";
import { Section } from "@/components/common/Section";
import { usePageMeta } from "@/hooks/usePageMeta";

const SAMPLE_STATEMENT_ROWS = [
  { date: "11/03/2026", desc: "CHEVRON 0092841 AUSTIN TX", amount: "-64.20", balance: "14,218.45" },
  { date: "11/04/2026", desc: "STRIPE TRANSFER ST-8841920", amount: "2,480.00", balance: "16,698.45" },
  { date: "11/05/2026", desc: "SYSCO FOOD SERVICES ACH DEBIT", amount: "-1,195.80", balance: "15,502.65" },
  { date: "11/06/2026", desc: "DOORDASH INC PAYOUT DD-90841", amount: "284.00", balance: "15,786.65" },
  { date: "11/07/2026", desc: "ADP PAYROLL FEES 882910", amount: "-118.50", balance: "15,668.15" },
];

export default function PdfBankStatementGuide() {
  usePageMeta({
    title: "How to Convert a PDF Bank Statement to QuickBooks CSV (2026 Guide + OCR Tool)",
    description:
      "Learn how to convert native and scanned multi-page PDF bank statements into clean QuickBooks Online & Xero CSV files with automated balance verification.",
    canonical: "https://ledgerstreamai.com",
  });

  return (
    <PublicLayout>
      {/* Hero */}
      <Section className="border-b border-slate-800/80 pt-14 pb-12">
        <div className="max-w-3xl mx-auto">
          <div className="font-mono text-xs uppercase tracking-wider text-emerald-400 mb-3">
            Catch-Up &amp; Cleanup Bookkeeping • QuickBooks Online &amp; Xero
          </div>
          <h1 className="text-3xl sm:text-4xl font-bold text-white leading-tight">
            How to Convert a Scanned PDF Bank Statement to QuickBooks CSV (Without Manual Typing)
          </h1>
          <p className="mt-4 text-base sm:text-lg text-slate-300 leading-relaxed">
            When a new catch-up client hands you 24 months of locked or scanned PDF bank statements, QuickBooks Online won’t import them directly. Here is how to extract clean dates, payee descriptions, and signed amounts—and verify opening-to-closing balances to the penny before importing.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link
              to="/register"
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-5 py-3 text-sm transition"
            >
              Convert a Bank PDF Free (50 Pages) <ArrowRight className="h-4 w-4" />
            </Link>
            <Link
              to="/how-to-record-doordash-payouts-in-quickbooks"
              className="inline-flex items-center gap-2 rounded-lg border border-slate-700 hover:border-slate-500 text-slate-200 px-5 py-3 text-sm transition"
            >
              DoorDash QBO Guide
            </Link>
          </div>
        </div>
      </Section>

      {/* 3 Steps */}
      <Section
        eyebrow="Step-by-Step Workflow"
        title="How to Clean & Import PDF Bank Statements Into QBO or Xero"
        sub="QuickBooks Online requires a strict 3-column (Date, Description, Amount) or 4-column (Date, Description, Credit, Debit) CSV format."
      >
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 max-w-5xl mx-auto">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 1. Extract Multi-Page Tables
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Upload native digital PDFs or scanned image statements (Chase, Bank of America, Wells Fargo, Capital One, Mercury, Amex). AI OCR strips page headers, footers, and check summary noise automatically.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 2. Verify Running Balance Math
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Before exporting, confirm that <strong className="text-slate-200">Beginning Balance + Deposits − Withdrawals = Ending Balance</strong>. Catching a single missed OCR row up front saves hours during month-end bank reconciliation.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 3. Import via QBO Bank Feeds
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              In QuickBooks Online, go to <strong className="text-slate-200">Transactions → Bank Transactions → Upload from file</strong>, map <code className="text-emerald-300">Date</code>, <code className="text-emerald-300">Description</code>, and <code className="text-emerald-300">Amount</code>, and categorize with bank rules.
            </p>
          </div>
        </div>
      </Section>

      {/* Sample QBO CSV Output */}
      <Section
        className="border-t border-slate-800/80 bg-slate-900/30"
        eyebrow="QuickBooks 3-Column CSV Standard"
        title="Sample Converted Bank Statement Output"
        sub="Clean, QBO-ready CSV rows with standardized MM/DD/YYYY dates, clean merchant descriptions, and signed amounts."
      >
        <div className="max-w-4xl mx-auto">
          <div className="mb-4 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 flex items-center justify-between text-xs sm:text-sm text-emerald-200">
            <span className="inline-flex items-center gap-2 font-medium">
              <FileCheck2 className="h-4 w-4 text-emerald-400" />
              Opening ($14,282.65) + Net Activity (+$1,385.50) = Ending ($15,668.15)
            </span>
            <span className="font-mono text-xs text-emerald-300">$0.00 Variance</span>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="border-b border-slate-800 bg-slate-900/90 text-slate-400 font-mono text-xs">
                <tr>
                  <th className="py-3 px-4">Date</th>
                  <th className="py-3 px-4">Description</th>
                  <th className="py-3 px-4 text-right">Amount (QBO CSV)</th>
                  <th className="py-3 px-4 text-right">Verified Balance</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-200 font-mono text-xs">
                {SAMPLE_STATEMENT_ROWS.map((r, i) => (
                  <tr key={i} className="hover:bg-slate-900/40">
                    <td className="py-3 px-4 text-slate-300">{r.date}</td>
                    <td className="py-3 px-4 text-white">{r.desc}</td>
                    <td className={`py-3 px-4 text-right ${r.amount.startsWith("-") ? "text-rose-300" : "text-emerald-300"}`}>
                      {r.amount}
                    </td>
                    <td className="py-3 px-4 text-right text-slate-400">${r.balance}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-6 rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 flex items-start gap-3 text-xs sm:text-sm text-amber-200">
            <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <strong>Watch Out for Credit Card Sign Flips:</strong> In QuickBooks Online CSV uploads, expenses on a checking account are negative (<code className="text-amber-100">-64.20</code>), whereas some credit card statements list charges as positive numbers. Always verify sign direction on your first 2 rows before bulk-importing.
            </div>
          </div>
        </div>
      </Section>

      {/* Bottom CTA */}
      <Section className="border-t border-slate-800/80 text-center">
        <div className="max-w-2xl mx-auto">
          <h2 className="text-2xl sm:text-3xl font-bold text-white">
            Convert Your Next Client’s PDF Bank Statements in Seconds
          </h2>
          <p className="mt-3 text-sm sm:text-base text-slate-400">
            Built for bookkeeping firms handling multi-month cleanups. Files are encrypted in transit and automatically deleted after 1 hour.
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            <Link
              to="/register"
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-6 py-3 text-sm transition"
            >
              Try Free — 50 Pages Included <ArrowRight className="h-4 w-4" />
            </Link>
            <Link
              to="/"
              className="inline-flex items-center gap-2 rounded-lg border border-slate-700 hover:border-slate-500 text-slate-200 px-6 py-3 text-sm transition"
            >
              Back to Home
            </Link>
          </div>
        </div>
      </Section>
    </PublicLayout>
  );
}
