import { Link } from "react-router-dom";
import { ArrowRight, Check, FileSpreadsheet, Lock, Scale, ShieldCheck, Sparkles, Upload } from "lucide-react";
import { PublicLayout } from "@/components/layout/PublicLayout";
import { BrandLogo } from "@/components/layout/BrandLogo";
import { Section } from "@/components/common/Section";
import { PricingMatrix } from "@/components/billing/PricingMatrix";
import { HeroPreview } from "@/components/landing/HeroPreview";
import { PipelineMotion } from "@/components/landing/PipelineMotion";
import { UseCases } from "@/components/landing/UseCases";
import { PlatformLogos, CheckoutTrustBadges, SecurityReassurance } from "@/components/trust/TrustSignals";
import { useAuth } from "@/context/AuthContext";
import { usePageMeta } from "@/hooks/usePageMeta";

const TRUST_STRIP = [
  { icon: Lock, text: "Zero bank logins required" },
  { icon: ShieldCheck, text: "TLS 1.3 encrypted in transit" },
  { icon: Sparkles, text: "Audit-ready QuickBooks & Xero CSV" },
];

const MODULES = [
  { icon: FileSpreadsheet, title: "Bank Statement Converter + Smart Coding", text: "Drop multi-page PDF statements. Our engine extracts transactions, suggests Chart of Accounts categories, and sorts rows into Sure, Check It, and Ask Client.", cols: ["Date", "Description", "Account Category", "Triage (Sure / Ask Client)", "Withdrawals", "Deposits", "Balance"], out: "Pre-coded QuickBooks & Xero CSV/XLSX" },
  { icon: Scale, title: "Merchant Payout Splitter", text: "Upload Toast, DoorDash, UberEats, Shopify or Stripe exports. We split gross sales into net cash and commission expense.", cols: ["Dr Bank Clearing", "Dr Commissions Expense", "Cr Gross Sales Revenue"], out: "Balanced QuickBooks journal entry CSV" },
];

const STEPS = [
  { n: "01", title: "Upload your raw file", text: "Drop a multi-page bank statement PDF or a payout export CSV. Nothing is stored past your workspace session." },
  { n: "02", title: "Verify the guardrail", text: "We check that debits equal credits and opening + deposits − withdrawals equals closing. Any variance is flagged inline." },
  { n: "03", title: "Export to your ledger", text: "Download clean Excel or QuickBooks Online CSVs ready for import, with every run logged in your audit trail." },
];

export default function Landing() {
  const { user } = useAuth();
  const ctaTo = user ? "/dashboard" : "/register";

  usePageMeta({
    title: "LedgerStream AI | The Financial Ingestion Hub for Modern Bookkeepers",
    description: "Convert PDF bank statements to Excel or CSV, clean up multi-year bookkeeping backlogs, and split Toast, DoorDash, Shopify and LawPay payouts into balanced QuickBooks Online journal entries.",
    canonical: "https://ledgerstreamai.com",
  });

  return (
    <PublicLayout>
      <section className="relative overflow-hidden border-b border-slate-800/80">
        <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,_rgba(16,185,129,0.14),_transparent_55%)] pointer-events-none" />
        <div className="mx-auto max-w-6xl px-4 sm:px-6 pt-14 pb-16 sm:pt-20 sm:pb-24 relative">
          <div className="grid grid-cols-1 gap-10 lg:grid-cols-12 lg:items-center">
            <div className="lg:col-span-7">
              <div className="inline-flex items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs text-emerald-300" data-testid="hero-badge">
                <Upload className="h-3.5 w-3.5" /> Built for bookkeepers, CPAs &amp; firm backlogs
              </div>
              <h1 className="mt-5 text-3xl sm:text-5xl font-bold tracking-tight text-slate-100 leading-[1.12]">
                Convert PDF bank statements to Excel or CSV and reconcile merchant payouts.
              </h1>
              <p className="mt-5 text-base sm:text-lg text-slate-300 max-w-xl leading-relaxed">
                LedgerStream AI is a PDF bank statement converter and merchant payout splitter. Turn multi-page statements and Toast, DoorDash, Shopify or LawPay exports into balanced QuickBooks Online journal entries with zero bank logins.
              </p>
              <div className="mt-7 flex flex-wrap items-center gap-3">
                <Link to={ctaTo} className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 hover:bg-emerald-400 text-emerald-950 font-semibold px-5 py-3 transition-colors" data-testid="hero-primary-cta">
                  Start free — 50 pages included <ArrowRight className="h-4 w-4" />
                </Link>
                <a href="#how" className="inline-flex items-center gap-2 rounded-lg border border-slate-700 hover:border-slate-600 text-slate-200 px-5 py-3 text-sm font-medium transition-colors" data-testid="hero-secondary-cta">
                  See how it works
                </a>
              </div>
              <div className="mt-7 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-slate-400">
                {TRUST_STRIP.map(({ icon: Icon, text }) => (
                  <span key={text} className="inline-flex items-center gap-1.5">
                    <Icon className="h-3.5 w-3.5 text-emerald-400" /> {text}
                  </span>
                ))}
              </div>
            </div>
            <div className="lg:col-span-5">
              <HeroPreview />
            </div>
          </div>
        </div>
      </section>

      <PlatformLogos />

      <Section id="how" eyebrow="Workflow" title="Three steps, no onboarding call" testId="landing-how-section">
        <div className="mb-8">
          <PipelineMotion />
        </div>
        <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
          {STEPS.map((s) => (
            <div key={s.n} className="surface p-6">
              <div className="font-mono text-xs text-emerald-400">STEP {s.n}</div>
              <h3 className="mt-2 text-lg font-medium text-slate-100">{s.title}</h3>
              <p className="mt-2 text-sm text-slate-400">{s.text}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section id="features" eyebrow="Two ingestion engines" title="One hub for messy statements and marketplace payouts" sub="Upload a raw document, verify the deterministic math check, and download an import-ready file." testId="landing-features-section">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {MODULES.map(({ icon: Icon, title, text, cols, out }) => (
            <div key={title} className="surface p-6 sm:p-7 flex flex-col justify-between">
              <div>
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                  <Icon className="h-5 w-5" />
                </span>
                <h3 className="mt-4 text-xl font-semibold text-slate-100">{title}</h3>
                <p className="mt-2 text-sm text-slate-300 leading-relaxed">{text}</p>
                <div className="mt-5 flex flex-wrap gap-1.5">
                  {cols.map((c) => (
                    <span key={c} className="rounded bg-slate-950/80 border border-slate-800 px-2.5 py-1 font-mono text-[11px] text-slate-300">{c}</span>
                  ))}
                </div>
              </div>
              <div className="mt-6 pt-4 border-t border-slate-800/80 flex items-center justify-between text-xs text-emerald-300">
                <span>Output</span>
                <span className="font-mono">{out}</span>
              </div>
            </div>
          ))}
        </div>
      </Section>

      <UseCases />

      <Section id="pricing" eyebrow="Pricing" title="Start free. Upgrade when the backlog is real." sub="Your first 50 statement pages are on us — no credit card required." testId="landing-pricing-section">
        <PricingMatrix publicMode />
        <div className="mt-6 flex flex-col items-center gap-3">
          <CheckoutTrustBadges />
          <p className="text-center text-xs text-slate-400 flex items-center justify-center gap-2">
            <Check className="h-3.5 w-3.5 text-emerald-400" /> Cancel any time in one click from the Stripe billing portal.
          </p>
        </div>
      </Section>

      <SecurityReassurance />

      <footer className="border-t border-slate-800/80 py-10">
       <div className="flex flex-wrap items-center justify-center gap-6 text-xs text-slate-400">
            <Link to="/how-to-record-doordash-payouts-in-quickbooks" className="hover:text-white transition">
              DoorDash to QuickBooks Guide
            </Link>
            <Link to="/how-to-convert-pdf-bank-statement-to-quickbooks" className="hover:text-white transition">
              PDF Bank Statement to QBO Guide
            </Link>
            <Link to="/pricing" className="hover:text-white transition">
              Pricing
            </Link>
            <Link to="/contact" className="hover:text-white transition">
              Contact
            </Link>
          </div>

        <div className="mx-auto max-w-6xl px-4 sm:px-6 mb-6 pb-6 border-b border-slate-800/60 flex flex-wrap items-center justify-center gap-6 text-xs text-slate-400">
          <div className="flex items-center gap-2.5 text-slate-300">
            <BrandLogo size={28} />
            <span className="font-medium">LedgerStream AI</span>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-5">
            <Link to="/security" className="hover:text-slate-300">Security &amp; Data Privacy</Link>
            <Link to="/privacy" className="hover:text-slate-300">Privacy Policy</Link>
            <Link to="/terms" className="hover:text-slate-300">Terms of Service</Link>
            <Link to="/login" className="hover:text-slate-300">Sign in</Link>
            <Link to="/register" className="hover:text-slate-300">Create account</Link>
          </div>
        </div>
      </footer>
    </PublicLayout>
  );
}
