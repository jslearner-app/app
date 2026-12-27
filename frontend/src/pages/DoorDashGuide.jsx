import React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, CheckCircle2, AlertTriangle, FileSpreadsheet } from "lucide-react";
import { PublicLayout } from "@/components/layout/PublicLayout";
import { Section } from "@/components/common/Section";
import { usePageMeta } from "@/hooks/usePageMeta";

const JOURNAL_ROWS = [
  { account: "Bank Clearing Account", type: "Other Current Asset", dr: "$284.00", cr: "—", rule: "Matches exact net deposit hitting your bank feed" },
  { account: "Delivery Commissions Expense", type: "Expense / COGS", dr: "$92.50", cr: "—", rule: "Net platform commissions (gross fees minus refund credits)" },
  { account: "Merchant Processing Fees", type: "Expense", dr: "$12.80", cr: "—", rule: "Payment card processing fees separated from commissions" },
  { account: "Merchant-Funded Promotions", type: "Contra-Revenue", dr: "$25.00", cr: "—", rule: "Discounts & marketing promos funded by the restaurant" },
  { account: "Delivery Error Adjustments", type: "Expense / Contra-Rev", dr: "$12.50", cr: "—", rule: "Missing item charges & customer dispute adjustments" },
  { account: "Delivery Refunds & Comps", type: "Contra-Revenue", dr: "$35.00", cr: "—", rule: "Customer refunds tracked separately from gross food sales" },
  { account: "Gross Sales Revenue", type: "Income", dr: "—", cr: "$405.00", rule: "Total gross food & beverage sales before deductions" },
  { account: "Sales Tax Payable", type: "Other Current Liability", dr: "—", cr: "$6.80", rule: "Non-marketplace tax remitted to merchant (excludes marketplace facilitator tax)" },
  { account: "Employee Tips Payable", type: "Other Current Liability", dr: "—", cr: "$50.00", rule: "Customer tips routed to Balance Sheet liability—never P&L revenue" },
];

export default function DoorDashGuide() {
  usePageMeta({
    title: "How to Record DoorDash Payouts in QuickBooks Online (2026 Guide + CSV Tool)",
    description:
      "Step-by-step restaurant bookkeeping guide on how to record DoorDash payouts in QuickBooks Online. Split gross sales, commissions, promos, tips, and marketplace tax—or automate it in seconds.",
    canonical: "https://ledgerstreamai.com",
  });

  return (
    <PublicLayout>
      {/* Hero */}
      <Section className="border-b border-slate-800/80 pt-14 pb-12">
        <div className="max-w-3xl mx-auto">
          <div className="font-mono text-xs uppercase tracking-wider text-emerald-400 mb-3">
            Restaurant Bookkeeping Guide • QuickBooks Online &amp; Xero
          </div>
          <h1 className="text-3xl sm:text-4xl font-bold text-white leading-tight">
            How to Record DoorDash Payouts in QuickBooks Online (Without Breaking Your P&amp;L)
          </h1>
          <p className="mt-4 text-base sm:text-lg text-slate-300 leading-relaxed">
            When a DoorDash deposit hits your client’s checking account four days late and 25% short, booking the net deposit as{" "}
            <span className="text-white font-semibold">Sales</span> hides delivery commissions, inflates revenue with customer tips, and distorts prime cost margins. Here is the exact journal entry structure restaurant specialists use—and how to automate it from any DoorDash CSV.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link
              to="/register"
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-5 py-3 text-sm transition"
            >
              Convert a DoorDash CSV Free (50 Pages) <ArrowRight className="h-4 w-4" />
            </Link>
            <Link
              to="/pricing"
              className="inline-flex items-center gap-2 rounded-lg border border-slate-700 hover:border-slate-500 text-slate-200 px-5 py-3 text-sm transition"
            >
              View Firm Pricing
            </Link>
          </div>
        </div>
      </Section>

      {/* 4 Core Rules */}
      <Section
        eyebrow="Restaurant Accounting Standards"
        title="4 Rules Every Bookkeeper Must Follow for DoorDash Deposits"
        sub="Applying generic e-commerce rules to third-party delivery payouts leads to messy month-end reconciliations."
      >
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-4xl mx-auto">
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 1. Record Gross Sales, Not Net Cash
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Credit <strong className="text-slate-200">Gross Sales Revenue</strong> for total food and drink orders, and record DoorDash commissions, card processing fees, and merchant-funded promotions on separate debit lines so delivery margins stay visible.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 2. Keep Customer Tips Off the P&amp;L
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Driver and staff tips collected through delivery platforms are not restaurant revenue. Credit{" "}
              <strong className="text-slate-200">Employee Tips Payable</strong> (Other Current Liability) until paid out through payroll.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 3. Separate Marketplace Facilitator Tax
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              In marketplace facilitator states, DoorDash collects and remits sales tax directly. Only book non-marketplace sales tax actually remitted to the merchant into <strong className="text-slate-200">Sales Tax Payable</strong>.
            </p>
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-6">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" /> 4. Bridge Timing Gaps via Clearing
            </h3>
            <p className="mt-2 text-sm text-slate-400 leading-relaxed">
              Debit a <strong className="text-slate-200">DoorDash Clearing Account</strong> for the exact net payout amount, then match the incoming bank feed deposit directly against that clearing balance to zero it out.
            </p>
          </div>
        </div>
      </Section>

      {/* Sample Balanced Journal Entry Table */}
      <Section
        className="border-t border-slate-800/80 bg-slate-900/30"
        eyebrow="Exact QBO Template"
        title="Sample Balanced DoorDash Payout Journal Entry"
        sub="Live output from LedgerStream AI for a 5-row DoorDash payout ($284.00 net bank deposit) with refunds, error charges, funded promos, tips, and mixed sales tax."
      >
        <div className="max-w-5xl mx-auto">
          <div className="mb-4 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 flex items-center justify-between text-xs sm:text-sm text-emerald-200">
            <span className="inline-flex items-center gap-2 font-medium">
              <FileSpreadsheet className="h-4 w-4 text-emerald-400" />
              Net deposit matches the file&apos;s net total of $284.00.
            </span>
            <span className="font-mono text-xs text-emerald-300">Balanced: Ready to Export</span>
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="border-b border-slate-800 bg-slate-900/90 text-slate-400 font-mono text-xs">
                <tr>
                  <th className="py-3 px-4">QuickBooks Account</th>
                  <th className="py-3 px-4">Account Type</th>
                  <th className="py-3 px-4 text-right">Debit</th>
                  <th className="py-3 px-4 text-right">Credit</th>
                  <th className="py-3 px-4">Accounting Rule</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-200">
                {JOURNAL_ROWS.map((row) => (
                  <tr key={row.account} className="hover:bg-slate-900/40">
                    <td className="py-3 px-4 font-medium text-white">{row.account}</td>
                    <td className="py-3 px-4 text-slate-400 text-xs">{row.type}</td>
                    <td className="py-3 px-4 text-right font-mono text-emerald-300">{row.dr}</td>
                    <td className="py-3 px-4 text-right font-mono text-sky-300">{row.cr}</td>
                    <td className="py-3 px-4 text-slate-400 text-xs">{row.rule}</td>
                  </tr>
                ))}
                <tr className="bg-slate-900/80 font-mono font-bold text-white border-t border-slate-700">
                  <td className="py-3 px-4" colSpan={2}>
                    TOTALS ($0.00 Variance — Exact Bank Feed Match)
                  </td>
                  <td className="py-3 px-4 text-right text-emerald-400">$461.80</td>
                  <td className="py-3 px-4 text-right text-sky-400">$461.80</td>
                  <td className="py-3 px-4 text-emerald-400 text-xs">Balanced</td>
                </tr>
              </tbody>
            </table>
          </div>

                    <div className="mt-6 rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 flex items-start gap-3 text-xs sm:text-sm text-amber-200">
            <AlertTriangle className="h-5 w-5 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <strong>Common Audit Trap:</strong> Booking customer tips ($50.00 above) into Food Sales overstates gross revenue and artificially inflates your client&apos;s labor-to-sales ratio.
            </div>
          </div>
        </div>
      </Section>

      {/* Bottom CTA */}
      <Section className="border-t border-slate-800/80 text-center">
        <div className="max-w-2xl mx-auto">
          <h2 className="text-2xl sm:text-3xl font-bold text-white">
            Automate Your DoorDash &amp; Toast Payout Splits in Seconds
          </h2>
          <p className="mt-3 text-sm sm:text-base text-slate-400">
            Upload your raw DoorDash, Toast, or Uber Eats payout CSV into LedgerStream AI and download a balanced, ready-to-import QuickBooks Online or Xero journal entry CSV with $0.00 variance.
          </p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            <Link
              to="/register"
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold px-6 py-3 text-sm transition"
            >
              Start Free (50 Pages Included) <ArrowRight className="h-4 w-4" />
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

