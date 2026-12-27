import React from "react";

export function BrandLogo({ className = "", size = 28 }) {
  const px = typeof size === "number" ? size : 28;
  return (
    <span
      style={{ width: px, height: px }}
      className={`rounded-lg bg-emerald-500 text-slate-950 font-extrabold text-xs inline-flex items-center justify-center shadow-sm ${className}`}
    >
      LS
    </span>
  );
}

export default BrandLogo;
