import { useMemo, useState } from "react";
import { ArrowUpDown, ChevronDown, Copy, Download, Pencil, Save, Search, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { api, downloadFile, errMsg } from "@/lib/api";
import { money } from "@/lib/format";
import { notifyHistoryChanged } from "@/hooks/useReviewCount";

const CATEGORIES = [
  "Software & Subscriptions",
  "Advertising & Marketing",
  "Bank & Merchant Fees",
  "Taxes & HMRC / IRS",
  "Travel & Subsistence",
  "Office & Supplies",
  "Meals & Client Entertaining",
  "Utilities & Telecom",
  "Payroll & Contractors",
  "Sales & Merchant Payouts",
  "Owner's Draw / Director's Loan",
  "Uncategorized - Ask Client",
];

const TRIAGE_META = {
  sure: { label: "Sure", dot: "bg-emerald-400", badge: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" },
  check_it: { label: "Check It", dot: "bg-amber-400", badge: "border-amber-500/30 bg-amber-500/10 text-amber-300" },
  ask_client: { label: "Ask Client", dot: "bg-rose-400", badge: "border-rose-500/30 bg-rose-500/10 text-rose-300" },
};

const COLS = [
  { key: "date", label: "Date" },
  { key: "description", label: "Description" },
  { key: "category", label: "Account Category" },
  { key: "triage", label: "Triage" },
  { key: "withdrawal", label: "Withdrawals", num: true },
  { key: "deposit", label: "Deposits", num: true },
  { key: "balance", label: "Balance", num: true },
];

const sortValue = (row, key) => (key === "date" ? new Date(row.date).getTime() || 0 : row[key] ?? "");

export const StatementGrid = ({ statement, onSaved }) => {
  const [rows, setRows] = useState(statement.rows);
  const [query, setQuery] = useState("");
  const [triageFilter, setTriageFilter] = useState("all");
  const [sort, setSort] = useState(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);

  const counts = useMemo(() => {
    const c = { all: rows.length, sure: 0, check_it: 0, ask_client: 0 };
    rows.forEach((r) => {
      const t = r.triage || "ask_client";
      if (c[t] !== undefined) c[t] += 1;
    });
    return c;
  }, [rows]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    let list = rows.filter((r) => {
      const matchesTriage = triageFilter === "all" || (r.triage || "ask_client") === triageFilter;
      const matchesQuery = !q || `${r.date} ${r.description} ${r.reference} ${r.category || ""}`.toLowerCase().includes(q);
      return matchesTriage && matchesQuery;
    });
    if (sort) {
      list = [...list].sort((a, b) => {
        const av = sortValue(a, sort.key), bv = sortValue(b, sort.key);
        return (av > bv ? 1 : av < bv ? -1 : 0) * sort.dir;
      });
    }
    return list;
  }, [rows, query, triageFilter, sort]);

  const flagged = useMemo(
    () => new Set((statement.summary?.reconciliation?.mismatched_rows || []).map((m) => m.id)),
    [statement.summary]
  );

  const updateCell = (id, key, value, num) =>
    setRows((rs) => rs.map((r) => (r.id === id ? { ...r, [key]: num ? (value === "" ? null : Number(value)) : value } : r)));

  const updateCategory = (id, category) =>
    setRows((rs) =>
      rs.map((r) =>
        r.id === id
          ? { ...r, category, triage: category === "Uncategorized - Ask Client" ? "ask_client" : "sure" }
          : r
      )
    );

  const copyAskClient = () => {
    const askRows = rows.filter((r) => (r.triage || "ask_client") === "ask_client");
    if (!askRows.length) return toast.info("No 'Ask Client' items found on this statement.");
    const lines = askRows.map((r) => {
      const amt = r.withdrawal ? `-${money(r.withdrawal)}` : r.deposit ? `+${money(r.deposit)}` : "$0.00";
      return `• ${r.date} | ${r.description || "Unknown Payee"} | ${amt}`;
    });
    const text = `Hi, could you please clarify the business purpose / provide receipts for these ${askRows.length} statement items?\n\n${lines.join("\n")}`;
    navigator.clipboard.writeText(text);
    toast.success(`Copied ${askRows.length} "Ask Client" item(s) to clipboard`);
  };

  const save = async () => {
    setSaving(true);
    try {
      const { data } = await api.put(`/statements/${statement.id}/rows`, { rows });
      setRows(data.rows);
      onSaved(data);
      notifyHistoryChanged();
      setEditing(false);
      toast.success("Changes saved");
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setSaving(false);
    }
  };

  const cancel = () => { setRows(statement.rows); setEditing(false); };
  const base = statement.filename.replace(/\.pdf$/i, "");
  const exportAs = (fmt) =>
    downloadFile(`/statements/${statement.id}/export?fmt=${fmt}`, `${base}_ledger.${fmt}`).catch((e) => toast.error(errMsg(e)));

  return (
    <div className="surface overflow-hidden" data-testid="statement-data-grid">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3.5 pb-2 border-b border-slate-800/80 bg-slate-950/30">
        <div className="flex flex-wrap items-center gap-1.5" data-testid="triage-filter-pills">
          {[
            { id: "all", label: `All (${counts.all})`, dot: null },
            { id: "sure", label: `Sure (${counts.sure})`, dot: "bg-emerald-400" },
            { id: "check_it", label: `Check It (${counts.check_it})`, dot: "bg-amber-400" },
            { id: "ask_client", label: `Ask Client (${counts.ask_client})`, dot: "bg-rose-400" },
          ].map((pill) => (
            <button
              key={pill.id}
              onClick={() => setTriageFilter(pill.id)}
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                triageFilter === pill.id
                  ? "bg-slate-100 text-slate-900"
                  : "bg-slate-900/80 text-slate-300 border border-slate-800 hover:border-slate-700"
              }`}
            >
              {pill.dot && <span className={`h-2 w-2 rounded-full ${pill.dot}`} />}
              {pill.label}
            </button>
          ))}
        </div>
        {counts.ask_client > 0 && (
          <Button
            variant="outline"
            size="sm"
            onClick={copyAskClient}
            className="h-8 border-rose-500/30 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20 text-xs"
            data-testid="copy-ask-client-button"
          >
            <Copy className="h-3.5 w-3.5 mr-1.5" />Copy "Ask Client" List ({counts.ask_client})
          </Button>
        )}
      </div>

      <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between border-b border-slate-800">
        <div className="relative w-full sm:max-w-xs">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-500" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Filter transactions or categories" className="pl-9 h-10 bg-slate-950/50 border-slate-700" data-testid="grid-search-input" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {editing ? (
            <>
              <Button variant="ghost" onClick={cancel} data-testid="grid-cancel-edit-button" className="text-slate-300"><X className="h-4 w-4 mr-1" />Cancel</Button>
              <Button onClick={save} disabled={saving} data-testid="grid-save-button" className="bg-slate-100 text-slate-900 hover:bg-white"><Save className="h-4 w-4 mr-1" />Save changes</Button>
            </>
          ) : (
            <Button variant="outline" onClick={() => setEditing(true)} data-testid="grid-edit-button" className="border-slate-700 bg-transparent text-slate-200 hover:bg-slate-800"><Pencil className="h-4 w-4 mr-1" />Edit rows</Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button disabled={editing} data-testid="export-accounting-button" className="bg-emerald-500 hover:bg-emerald-400 text-emerald-950 font-semibold">
                <Download className="h-4 w-4 mr-1.5" />Export to Accounting Excel/CSV<ChevronDown className="h-4 w-4 ml-1" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => exportAs("xlsx")} data-testid="export-xlsx-option">Excel workbook (.xlsx)</DropdownMenuItem>
              <DropdownMenuItem onClick={() => exportAs("csv")} data-testid="export-csv-option">CSV file (.csv)</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <div className="overflow-auto max-h-[560px]">
        <table className="w-full text-sm border-collapse min-w-[920px]">
          <thead className="sticky top-0 z-10 bg-[#16203a]">
            <tr>
              {COLS.map((c) => (
                <th key={c.key} className={`px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-slate-400 border-b border-slate-700 ${c.num ? "text-right" : "text-left"}`}>
                  <button
                    onClick={() => setSort((s) => ({ key: c.key, dir: s?.key === c.key ? -s.dir : 1 }))}
                    className="inline-flex items-center gap-1 hover:text-slate-200"
                    data-testid={`grid-sort-${c.key}`}
                  >
                    {c.label}<ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
                        {visible.map((r) => {
              const tMeta = TRIAGE_META[r.triage] || TRIAGE_META.ask_client;
              return (
                <tr
                  key={r.id}
                  className={`border-b border-slate-800/70 transition-colors ${flagged.has(r.id) ? "bg-amber-500/10 hover:bg-amber-500/15 shadow-[inset_3px_0_0_#fbbf24]" : "hover:bg-slate-800/30"}`}
                  data-testid={`grid-row-${r.id}`}
                  data-mismatch={flagged.has(r.id) ? "true" : undefined}
                >
                  {COLS.map((c) => (
                    <td key={c.key} className={`px-4 py-2.5 ${c.num ? "text-right num" : ""} ${c.key === "description" ? "text-slate-100" : "text-slate-300"}`}>
                      {c.key === "triage" ? (
                        <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap ${tMeta.badge}`}>
                          <span className={`h-1.5 w-1.5 rounded-full ${tMeta.dot}`} />
                          {tMeta.label}
                        </span>
                      ) : c.key === "category" ? (
                        editing ? (
                          <select
                            value={r.category || "Uncategorized - Ask Client"}
                            onChange={(e) => updateCategory(r.id, e.target.value)}
                            className="w-full min-w-[180px] bg-slate-950 border border-slate-700 rounded px-2 py-1 text-xs text-slate-100 focus:border-emerald-500 outline-none"
                          >
                            {CATEGORIES.map((cat) => (
                              <option key={cat} value={cat}>{cat}</option>
                            ))}
                          </select>
                        ) : (
                          <span className="text-xs text-slate-200">{r.category || "Uncategorized - Ask Client"}</span>
                        )
                      ) : editing ? (
                        <input
                          value={r[c.key] ?? ""}
                          type={c.num ? "number" : "text"}
                          step="0.01"
                          onChange={(e) => updateCell(r.id, c.key, e.target.value, c.num)}
                          className={`w-full min-w-[80px] bg-slate-950/70 border border-slate-700 rounded px-2 py-1 text-sm focus:border-emerald-500 outline-none ${c.num ? "text-right num" : ""}`}
                          data-testid={`grid-cell-input-${r.id}-${c.key}`}
                        />
                      ) : c.num ? (
                        <span className={c.key === "withdrawal" && r[c.key] ? "text-rose-300" : c.key === "deposit" && r[c.key] ? "text-emerald-300" : ""}>
                          {r[c.key] == null ? "" : money(r[c.key])}
                        </span>
                      ) : (
                        r[c.key] || <span className="text-slate-600">—</span>
                      )}
                    </td>
                  ))}
                </tr>
              );
            })}
            {!visible.length && (
              <tr><td colSpan={7} className="px-4 py-10 text-center text-slate-500">No transactions match your filter.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
