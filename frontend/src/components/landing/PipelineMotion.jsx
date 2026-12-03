import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Cpu, Download, FileSpreadsheet, Play, RotateCcw, ShieldCheck, Tags } from "lucide-react";
import { Button } from "@/components/ui/button";

const STAGES = [
  {
    id: 0,
    step: "01",
    title: "Raw Upload",
    sub: "Locked PDFs & Payout CSVs",
    badge: "Zero Bank Logins",
    icon: FileSpreadsheet,
  },
  {
    id: 1,
    step: "02",
    title: "Document AI + Pandas",
    sub: "Column & Currency Extraction",
    badge: "UK · US · CA · AU · EU",
    icon: Cpu,
  },
  {
    id: 2,
    step: "03",
    title: "Smart Coding Triage",
    sub: "Chart of Accounts & VAT/GST",
    badge: "Sure · Check It · Ask Client",
    icon: Tags,
  },
  {
    id: 3,
    step: "04",
    title: "Deterministic Gate",
    sub: "Debits = Credits Tie-Out",
    badge: "$0.00 / £0.00 Check",
    icon: ShieldCheck,
  },
  {
    id: 4,
    step: "05",
    title: "Verified Export",
    sub: "Audit-Ready Ledger CSV/XLSX",
    badge: "QuickBooks & Xero",
    icon: Download,
  },
];

export const PipelineMotion = () => {
  const [mode, setMode] = useState("balanced");
  const [activeStep, setActiveStep] = useState(0);
  const [running, setRunning] = useState(true);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      setActiveStep((prev) => {
        if (mode === "variance" && prev >= 3) return 0;
        return prev >= 4 ? 0 : prev + 1;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, [running, mode]);

  const triggerRun = (nextMode) => {
    setMode(nextMode);
    setActiveStep(0);
    setRunning(true);
  };

  const isFlagged = mode === "variance" && activeStep === 3;
  const progressPct = (activeStep / 4) * 100;

  return (
    <div className="surface p-6 sm:p-8 relative overflow-hidden border border-slate-800/90 bg-[#0b1120]" data-testid="animated-pipeline-section">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between pb-6 border-b border-slate-800/80">
        <div>
          <span className="inline-flex items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-300">
            <span className="relative flex h-2 w-2">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
              <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-400" />
            </span>
            Live Ingestion Architecture · Step {activeStep + 1} of 5
          </span>
          <h3 className="mt-2.5 text-lg sm:text-xl font-semibold text-slate-100">
            Watch how every file passes our deterministic guardrail
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            onClick={() => triggerRun("balanced")}
            className={`text-xs font-semibold ${
              mode === "balanced"
                ? "bg-emerald-500 hover:bg-emerald-400 text-emerald-950"
                : "bg-slate-900 border border-slate-700 text-slate-200 hover:bg-slate-800"
            }`}
          >
            <Play className="h-3.5 w-3.5 mr-1.5" />
            Run Balanced File
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => triggerRun("variance")}
            className={`text-xs ${
              mode === "variance"
                ? "border-amber-500/50 bg-amber-500/15 text-amber-200 hover:bg-amber-500/20"
                : "border-slate-700 bg-slate-900/70 text-slate-300 hover:bg-slate-800"
            }`}
          >
            <AlertTriangle className="h-3.5 w-3.5 mr-1.5 text-amber-400" />
            Simulate Variance Catch
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setRunning((r) => !r)}
            className="text-xs text-slate-400 hover:text-slate-200"
          >
            <RotateCcw className="h-3.5 w-3.5 mr-1" />
            {running ? "Pause" : "Resume"}
          </Button>
        </div>
      </div>

      {/* Animated Conveyor Track + Moving Glowing Data Packet */}
      <div className="relative mt-8">
        <div className="hidden lg:block relative mb-6 mx-10 h-1.5 rounded-full bg-slate-800/90">
          <div
            className={`h-full rounded-full transition-all duration-700 ease-out ${
              isFlagged ? "bg-amber-400" : "bg-emerald-400"
            }`}
            style={{ width: `${progressPct}%` }}
          />
          <div
            className={`absolute top-1/2 -translate-y-1/2 -translate-x-1/2 h-4 w-4 rounded-full border-2 border-[#0b1120] transition-all duration-700 ease-out ${
              isFlagged
                ? "bg-amber-400 shadow-[0_0_16px_4px_rgba(251,191,36,0.85)]"
                : "bg-emerald-400 shadow-[0_0_16px_4px_rgba(16,185,129,0.85)]"
            }`}
            style={{ left: `${progressPct}%` }}
          />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5 relative z-10">
          {STAGES.map((stage) => {
            const Icon = stage.icon;
            const isCurrent = activeStep === stage.id;
            const isPassed = activeStep > stage.id;
            const isBlockedStep = mode === "variance" && stage.id === 4;
            const isWarningCurrent = mode === "variance" && stage.id === 3 && activeStep === 3;

            return (
              <button
                key={stage.id}
                type="button"
                onClick={() => {
                  setRunning(false);
                  setActiveStep(stage.id);
                }}
                className={`text-left rounded-xl border p-4 transition-all duration-500 ${
                  isWarningCurrent
                    ? "border-amber-400 bg-amber-500/15 shadow-[0_0_28px_rgba(251,191,36,0.28)] scale-[1.03]"
                    : isCurrent
                    ? "border-emerald-400 bg-emerald-500/15 shadow-[0_0_28px_rgba(16,185,129,0.28)] scale-[1.03]"
                    : isPassed
                    ? "border-emerald-500/35 bg-slate-900/90"
                    : isBlockedStep
                    ? "border-slate-800/60 bg-slate-950/40 opacity-45"
                    : "border-slate-800 bg-slate-900/50 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span
                    className={`inline-flex h-10 w-10 items-center justify-center rounded-lg border transition-colors ${
                      isWarningCurrent
                        ? "border-amber-400/60 bg-amber-500/20 text-amber-300"
                        : isCurrent || isPassed
                        ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                        : "border-slate-800 bg-slate-950 text-slate-400"
                    }`}
                  >
                    <Icon className={`h-5 w-5 ${isCurrent ? "animate-bounce" : ""}`} />
                  </span>
                  <span className="font-mono text-xs text-slate-400">
                    {isCurrent ? "ACTIVE" : `STEP ${stage.step}`}
                  </span>
                </div>

                <h4 className="mt-4 text-sm font-semibold text-slate-100">{stage.title}</h4>
                <p className="mt-1 text-xs text-slate-400">{stage.sub}</p>

                <div className="mt-3 pt-2.5 border-t border-slate-800/80">
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      isWarningCurrent
                        ? "bg-amber-500/20 text-amber-200"
                        : isCurrent || isPassed
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "bg-slate-800/80 text-slate-400"
                    }`}
                  >
                    {stage.badge}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Live Status Readout Footer */}
      <div
        className={`mt-6 rounded-lg border px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs transition-colors ${
          isFlagged
            ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
            : "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
        }`}
      >
        {isFlagged ? (
          <>
            <span className="inline-flex items-center gap-2 font-medium">
              <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
              Gate Triggered: Row 14 running balance off by -$0.01 — Export blocked & row highlighted for review.
            </span>
            <span className="font-mono text-amber-300 shrink-0">VARIANCE: -$0.01 (BLOCKED)</span>
          </>
        ) : (
          <>
            <span className="inline-flex items-center gap-2 font-medium">
              <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
              {activeStep === 0 && "Ingesting locked PDF bank statement & payout CSV in isolated session..."}
              {activeStep === 1 && "Extracting dates, payees, multi-currency amounts & running balances..."}
              {activeStep === 2 && "Auto-coding Chart of Accounts & triaging into Sure, Check It & Ask Client..."}
              {activeStep === 3 && "Verifying double-entry math: Opening + Deposits - Withdrawals = Closing..."}
              {activeStep === 4 && "Verified $0.00 / £0.00 variance — Clean QuickBooks & Xero CSV ready for export."}
            </span>
            <span className="font-mono text-emerald-300 shrink-0">VARIANCE: $0.00 (BALANCED)</span>
          </>
        )}
      </div>
    </div>
  );
};
